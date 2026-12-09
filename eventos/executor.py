"""Faz o papel do mapeamento fila -> Lambda: lê em lotes, chama o mesmo handler e apaga só o que deu certo.

O que falha fica na fila até a visibilidade vencer; no 4º recebimento o próprio SQS manda para a DLQ.
"""
import threading
import time

import boto3

from eventos.processar import handler


class Executor(threading.Thread):
    def __init__(self, fila: str, lote: int = 10):
        super().__init__(daemon=True)
        self.fila, self.lote = fila, lote
        self.sqs = boto3.client("sqs")
        self.parar = threading.Event()
        self.lotes = self.mensagens = self.falhas = 0

    def uma_volta(self) -> int:
        r = self.sqs.receive_message(QueueUrl=self.fila, MaxNumberOfMessages=self.lote, WaitTimeSeconds=1)
        msgs = r.get("Messages", [])
        if not msgs:
            return 0
        evento = {"Records": [{"messageId": m["MessageId"], "receiptHandle": m["ReceiptHandle"], "body": m["Body"]} for m in msgs]}
        falharam = {f["itemIdentifier"] for f in handler(evento)["batchItemFailures"]}
        apagar = [{"Id": str(i), "ReceiptHandle": m["ReceiptHandle"]} for i, m in enumerate(msgs) if m["MessageId"] not in falharam]
        if apagar:
            self.sqs.delete_message_batch(QueueUrl=self.fila, Entries=apagar)
        self.lotes, self.mensagens, self.falhas = self.lotes + 1, self.mensagens + len(msgs), self.falhas + len(falharam)
        return len(msgs)

    def run(self):
        while not self.parar.is_set():
            try:
                self.uma_volta()
            except Exception as e:  # noqa: BLE001 - o executor não pode morrer; a mensagem volta sozinha
                print("executor:", type(e).__name__, e)
                time.sleep(1)
