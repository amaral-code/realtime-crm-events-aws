import json
import os

import boto3
import pytest
from moto import mock_aws

import eventos.processar as processar


def evento(tipo="UPDATE", ids=("006A",), campos=None, ms=1_000, tx="tx1", seq=1, versao=1, nulos=()):
    valores = campos if campos is not None else {"StageName": "Negociação"}
    return {"versao": versao, "replay_id": 100 + seq, "cabecalho": {
        "entityName": "Opportunity", "changeType": tipo, "recordIds": list(ids), "transactionKey": tx, "sequenceNumber": seq,
        "commitTimestamp": ms, "changedFields": list(valores), "nulledFields": list(nulos)}, "valores": valores}


def mensagem(detail, mid="m1"):
    return {"messageId": mid, "body": json.dumps({"source": "salesforce.cdc", "detail-type": "OpportunityChangeEvent", "detail": detail})}


@pytest.fixture
def aws(monkeypatch):
    for k, v in {"AWS_ACCESS_KEY_ID": "t", "AWS_SECRET_ACCESS_KEY": "t", "AWS_DEFAULT_REGION": "us-east-1",
                 "BUCKET": "lago", "TABELA_EVENTOS": "eventos", "TABELA_ESTADO": "estado"}.items():
        monkeypatch.setenv(k, v)
    os.environ.pop("AWS_ENDPOINT_URL", None)
    with mock_aws():
        boto3.client("s3").create_bucket(Bucket="lago")
        ddb = boto3.client("dynamodb")
        for t, k in (("eventos", "chave"), ("estado", "oportunidade_id")):
            ddb.create_table(TableName=t, KeySchema=[{"AttributeName": k, "KeyType": "HASH"}],
                             AttributeDefinitions=[{"AttributeName": k, "AttributeType": "S"}], BillingMode="PAY_PER_REQUEST")
        processar._destinos = None
        yield processar.destinos()
        processar._destinos = None
