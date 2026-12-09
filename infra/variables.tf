variable "prefixo" {
  description = "Começo dos nomes."
  type        = string
  default     = "novatech-dev"
}

variable "tentativas" {
  description = "Recebimentos de uma mensagem antes de ir para a DLQ."
  type        = number
  default     = 3
}

variable "visibilidade_s" {
  description = "Segundos que a mensagem some da fila enquanto é processada; volta se não for apagada. Pelo menos 6x o tempo da função."
  type        = number
  default     = 30
}

variable "com_mapeamento" {
  description = "Mapeamento fila -> Lambda. Desligado no emulador, onde o executor local faz esse papel."
  type        = bool
  default     = true
}
