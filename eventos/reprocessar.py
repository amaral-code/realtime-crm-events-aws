"""python -m eventos.reprocessar FILA DLQ: devolve tudo da DLQ para a fila, depois de corrigida a causa (docs/runbook.md)."""
import sys

import boto3


def reprocessar(fila: str, dlq: str) -> int:
    sqs, movidas = boto3.client("sqs"), 0
    while msgs := sqs.receive_message(QueueUrl=dlq, MaxNumberOfMessages=10, WaitTimeSeconds=1).get("Messages", []):
        sqs.send_message_batch(QueueUrl=fila, Entries=[{"Id": str(i), "MessageBody": m["Body"]} for i, m in enumerate(msgs)])
        sqs.delete_message_batch(QueueUrl=dlq, Entries=[{"Id": str(i), "ReceiptHandle": m["ReceiptHandle"]} for i, m in enumerate(msgs)])
        movidas += len(msgs)
    return movidas


if __name__ == "__main__":
    print(f"{reprocessar(sys.argv[1], sys.argv[2])} mensagens devolvidas à fila")
