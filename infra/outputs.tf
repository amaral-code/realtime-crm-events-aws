output "barramento" { value = aws_cloudwatch_event_bus.crm.name }
output "fila" { value = aws_sqs_queue.mudancas.url }
output "dlq" { value = aws_sqs_queue.dlq.url }
output "bucket" { value = aws_s3_bucket.lago.bucket }
output "tabela_eventos" { value = aws_dynamodb_table.eventos.name }
output "tabela_estado" { value = aws_dynamodb_table.estado.name }
output "funcao" { value = aws_lambda_function.processar.function_name }
