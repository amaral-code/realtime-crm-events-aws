"""Executor e reprocessamento com a fila e a DLQ de verdade (moto): o caminho que o SQS faz entre as tentativas."""
import json

import boto3
from conftest import evento

from eventos.executor import Executor
from eventos.reprocessar import reprocessar


def filas():
    sqs = boto3.client("sqs")
    dlq = sqs.create_queue(QueueName="dlq")["QueueUrl"]
    arn = sqs.get_queue_attributes(QueueUrl=dlq, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    fila = sqs.create_queue(QueueName="fila", Attributes={"VisibilityTimeout": "0", "RedrivePolicy": json.dumps(
        {"deadLetterTargetArn": arn, "maxReceiveCount": "3"})})["QueueUrl"]
    return sqs, fila, dlq


def contar(sqs, url):
    return int(sqs.get_queue_attributes(QueueUrl=url, AttributeNames=["ApproximateNumberOfMessages"])["Attributes"]
               ["ApproximateNumberOfMessages"])


def publicar(sqs, fila, detail):
    sqs.send_message(QueueUrl=fila, MessageBody=json.dumps({"detail": detail}))


def test_a_boa_sai_da_fila_e_a_ruim_vai_para_a_dlq_na_quarta_vez(aws):
    sqs, fila, dlq = filas()
    publicar(sqs, fila, evento())
    publicar(sqs, fila, evento(versao=9, tx="ruim"))
    ex = Executor(fila)
    for _ in range(5):
        ex.uma_volta()
    assert contar(sqs, fila) == 0 and contar(sqs, dlq) == 1
    assert ex.falhas == 3


def test_reprocessar_devolve_a_dlq_e_a_mudanca_e_gravada(aws):
    sqs, fila, dlq = filas()
    aws.bucket = "fora-do-ar"
    publicar(sqs, fila, evento())
    ex = Executor(fila)
    for _ in range(4):
        ex.uma_volta()
    assert contar(sqs, dlq) == 1
    aws.bucket = "lago"
    assert reprocessar(fila, dlq) == 1
    ex.uma_volta()
    assert aws.s3.list_objects_v2(Bucket="lago")["KeyCount"] == 1 and contar(sqs, dlq) == 0
