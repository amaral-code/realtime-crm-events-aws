data "aws_caller_identity" "atual" {}

locals {
  nome = var.prefixo
}

# ------------------------------------------------------------ entrada: barramento e regra

resource "aws_cloudwatch_event_bus" "crm" {
  name = "${local.nome}-crm"
}

resource "aws_cloudwatch_event_rule" "oportunidade" {
  name           = "${local.nome}-oportunidade"
  event_bus_name = aws_cloudwatch_event_bus.crm.name
  description    = "Toda mudança de oportunidade publicada pela ponte do CDC."
  event_pattern  = jsonencode({ source = ["salesforce.cdc"], detail-type = ["OpportunityChangeEvent"] })
}

resource "aws_cloudwatch_event_target" "fila" {
  rule           = aws_cloudwatch_event_rule.oportunidade.name
  event_bus_name = aws_cloudwatch_event_bus.crm.name
  arn            = aws_sqs_queue.mudancas.arn
}

# ------------------------------------------------------------ fila, DLQ e quem pode publicar

resource "aws_sqs_queue" "dlq" {
  name                      = "${local.nome}-mudancas-dlq"
  message_retention_seconds = 1209600 # 14 dias para corrigir e reprocessar
  sqs_managed_sse_enabled   = true
}

resource "aws_sqs_queue" "mudancas" {
  name                       = "${local.nome}-mudancas"
  visibility_timeout_seconds = var.visibilidade_s
  sqs_managed_sse_enabled    = true
  redrive_policy             = jsonencode({ deadLetterTargetArn = aws_sqs_queue.dlq.arn, maxReceiveCount = var.tentativas })
}

# o moto 5.2.7 não devolve este atributo e o provider fica esperando: só na AWS
resource "aws_sqs_queue_redrive_allow_policy" "dlq" {
  count                = local.emulador ? 0 : 1
  queue_url            = aws_sqs_queue.dlq.id
  redrive_allow_policy = jsonencode({ redrivePermission = "byQueue", sourceQueueArns = [aws_sqs_queue.mudancas.arn] })
}

data "aws_iam_policy_document" "fila" {
  statement {
    sid       = "SoARegraDoBarramento"
    actions   = ["sqs:SendMessage"]
    resources = [aws_sqs_queue.mudancas.arn]
    principals {
      type        = "Service"
      identifiers = ["events.amazonaws.com"]
    }
    condition {
      test     = "ArnEquals"
      variable = "aws:SourceArn"
      values   = [aws_cloudwatch_event_rule.oportunidade.arn]
    }
  }
}

resource "aws_sqs_queue_policy" "fila" {
  queue_url = aws_sqs_queue.mudancas.id
  policy    = data.aws_iam_policy_document.fila.json
}

# ------------------------------------------------------------ destinos: lago e estado

resource "aws_s3_bucket" "lago" {
  bucket        = "${local.nome}-eventos-${data.aws_caller_identity.atual.account_id}"
  force_destroy = true
}

resource "aws_s3_bucket_public_access_block" "lago" {
  bucket                  = aws_s3_bucket.lago.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_dynamodb_table" "eventos" {
  name         = "${local.nome}-eventos-processados"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "chave"
  attribute {
    name = "chave"
    type = "S"
  }
  ttl {
    attribute_name = "expira_em" # 7 dias: mais que os 3 dias que o Salesforce guarda para replay
    enabled        = true
  }
}

resource "aws_dynamodb_table" "estado" {
  name         = "${local.nome}-oportunidades"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "oportunidade_id"
  attribute {
    name = "oportunidade_id"
    type = "S"
  }
}

# ------------------------------------------------------------ a função

data "archive_file" "funcao" {
  type        = "zip"
  source_dir  = "${path.module}/../eventos"
  output_path = "${path.module}/build/eventos.zip"
}

data "aws_iam_policy_document" "confia_lambda" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

data "aws_iam_policy_document" "funcao" {
  statement {
    sid       = "ConsumirAFila"
    actions   = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"]
    resources = [aws_sqs_queue.mudancas.arn]
  }
  statement {
    sid       = "MarcasDeProcessado"
    actions   = ["dynamodb:GetItem", "dynamodb:PutItem"]
    resources = [aws_dynamodb_table.eventos.arn]
  }
  statement {
    sid       = "Estado"
    actions   = ["dynamodb:UpdateItem"]
    resources = [aws_dynamodb_table.estado.arn]
  }
  statement {
    sid       = "GravarNoLago"
    actions   = ["s3:PutObject"]
    resources = ["${aws_s3_bucket.lago.arn}/bronze/eventos/*"]
  }
  statement {
    sid       = "Registrar"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.funcao.arn}:*"]
  }
}

resource "aws_iam_role" "funcao" {
  name               = "${local.nome}-processar-mudancas"
  assume_role_policy = data.aws_iam_policy_document.confia_lambda.json
}

resource "aws_iam_role_policy" "funcao" {
  name   = "processar"
  role   = aws_iam_role.funcao.id
  policy = data.aws_iam_policy_document.funcao.json
}

resource "aws_cloudwatch_log_group" "funcao" {
  name              = "/aws/lambda/${local.nome}-processar-mudancas"
  retention_in_days = 14
}

resource "aws_lambda_function" "processar" {
  function_name    = "${local.nome}-processar-mudancas"
  role             = aws_iam_role.funcao.arn
  runtime          = "python3.13"
  handler          = "eventos.processar.handler"
  filename         = data.archive_file.funcao.output_path
  source_code_hash = data.archive_file.funcao.output_base64sha256
  timeout          = 5
  memory_size      = 256
  environment {
    variables = {
      BUCKET         = aws_s3_bucket.lago.bucket
      TABELA_EVENTOS = aws_dynamodb_table.eventos.name
      TABELA_ESTADO  = aws_dynamodb_table.estado.name
    }
  }
  depends_on = [aws_iam_role_policy.funcao]
}

resource "aws_lambda_event_source_mapping" "fila" {
  count                              = var.com_mapeamento ? 1 : 0
  event_source_arn                   = aws_sqs_queue.mudancas.arn
  function_name                      = aws_lambda_function.processar.arn
  batch_size                         = 10
  maximum_batching_window_in_seconds = 1
  function_response_types            = ["ReportBatchItemFailures"]
}

# ------------------------------------------------------------ alarmes

resource "aws_cloudwatch_metric_alarm" "dlq_com_mensagem" {
  alarm_name          = "${local.nome}-dlq-com-mensagem"
  alarm_description   = "Há mudança que falhou 3 vezes: ver o runbook (docs/runbook.md) e reprocessar."
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  dimensions          = { QueueName = aws_sqs_queue.dlq.name }
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
}

resource "aws_cloudwatch_metric_alarm" "fila_atrasada" {
  alarm_name          = "${local.nome}-fila-atrasada"
  alarm_description   = "Mensagem esperando mais de 60 s: a função parou ou não dá conta."
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateAgeOfOldestMessage"
  dimensions          = { QueueName = aws_sqs_queue.mudancas.name }
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 3
  threshold           = 60
  comparison_operator = "GreaterThanThreshold"
}
