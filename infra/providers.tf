terraform {
  required_version = ">= 1.10"
  required_providers {
    aws     = { source = "hashicorp/aws", version = "~> 6.0" }
    archive = { source = "hashicorp/archive", version = "~> 2.7" }
  }
}

variable "endpoint" {
  description = "Endereço do emulador (http://127.0.0.1:4566). null usa a AWS de verdade."
  type        = string
  default     = null
}

locals {
  emulador = var.endpoint != null
}

provider "aws" {
  region                      = "us-east-1"
  access_key                  = local.emulador ? "emulador" : null
  secret_key                  = local.emulador ? "emulador" : null
  skip_credentials_validation = local.emulador
  skip_metadata_api_check     = local.emulador
  s3_use_path_style           = local.emulador

  dynamic "endpoints" {
    for_each = local.emulador ? [1] : []
    content {
      s3         = var.endpoint
      iam        = var.endpoint
      sts        = var.endpoint
      sqs        = var.endpoint
      events     = var.endpoint
      dynamodb   = var.endpoint
      lambda     = var.endpoint
      cloudwatch = var.endpoint
      logs       = var.endpoint
    }
  }
}
