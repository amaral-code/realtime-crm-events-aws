"""A Lambda: lê o lote da fila, grava cada mudança no lago e atualiza o estado, sem repetir e sem voltar no tempo.

Ordem das escritas, pensada para a falha no meio:
  1. lago (S3): a chave do objeto sai da chave do evento, então gravar de novo é sobrescrever igual;
  2. estado (DynamoDB): cada campo só muda se o evento for mais novo que o que está lá;
  3. marca de processado: por último. Se 1 ou 2 falharem, a nova tentativa refaz tudo.
"""
import json
import os
import time
from decimal import Decimal

import boto3
from botocore.exceptions import ClientError

from eventos.envelope import EventoInvalido, Mudanca, ler

DIAS_DA_MARCA = 7


class Destinos:
    def __init__(self):
        self.bucket = os.environ["BUCKET"]
        self.s3 = boto3.client("s3")
        ddb = boto3.resource("dynamodb")
        self.marcas = ddb.Table(os.environ["TABELA_EVENTOS"])
        self.estado = ddb.Table(os.environ["TABELA_ESTADO"])


_destinos: Destinos | None = None


def destinos() -> Destinos:
    global _destinos  # reaproveitado entre chamadas da mesma Lambda
    if _destinos is None:
        _destinos = Destinos()
    return _destinos


def _ja_processado(d: Destinos, chave: str) -> bool:
    return "Item" in d.marcas.get_item(Key={"chave": chave}, ProjectionExpression="chave")


def _gravar_no_lago(d: Destinos, m: Mudanca, recebido_ms: int) -> int:
    dia = time.strftime("%Y-%m-%d", time.gmtime(m.commit_ms / 1000))
    gravado_ms = int(time.time() * 1000)
    corpo = {"chave": m.chave, "oportunidade_id": m.oportunidade_id, "tipo": m.tipo, "replay_id": m.replay_id,
             "commit_ms": m.commit_ms, "recebido_ms": recebido_ms, "gravado_ms": gravado_ms, "campos": m.campos, "lacuna": m.lacuna}
    d.s3.put_object(Bucket=d.bucket, Key=f"bronze/eventos/oportunidade/dia={dia}/{m.chave.replace(':', '_')}.json",
                    Body=json.dumps(corpo, ensure_ascii=False).encode(), ContentType="application/json")
    return gravado_ms


def _decimal(v):
    return Decimal(str(v)) if isinstance(v, float) else v


def _aplicar_no_estado(d: Destinos, m: Mudanca) -> dict[str, bool]:
    """Um update por campo, cada um com a própria versão: o valor antigo de um campo não apaga o novo de outro."""
    campos = dict(m.campos)
    if m.lacuna:
        campos = {"precisa_foto": True}
    aplicado = {}
    for campo, valor in campos.items():
        try:
            d.estado.update_item(
                Key={"oportunidade_id": m.oportunidade_id},
                UpdateExpression="SET #c = :v, #ms = :ms, atualizado_ms = :ms",
                ConditionExpression="attribute_not_exists(#ms) OR #ms < :ms",
                ExpressionAttributeNames={"#c": campo, "#ms": f"ms_{campo}"},
                ExpressionAttributeValues={":v": _decimal(valor), ":ms": m.commit_ms},
            )
            aplicado[campo] = True
        except ClientError as e:
            if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
            aplicado[campo] = False  # já havia valor mais novo: chegou fora de ordem
    return aplicado


def processar_mensagem(corpo: str, d: Destinos, recebido_ms: int) -> dict:
    evento = json.loads(corpo)
    mudancas = ler(evento.get("detail") or {})
    r = {"novas": 0, "repetidas": 0, "campos_antigos": 0, "lacunas": 0}
    for m in mudancas:
        if _ja_processado(d, m.chave):
            r["repetidas"] += 1
            continue
        _gravar_no_lago(d, m, recebido_ms)
        r["campos_antigos"] += sum(not v for v in _aplicar_no_estado(d, m).values())
        r["lacunas"] += m.lacuna
        d.marcas.put_item(Item={"chave": m.chave, "expira_em": int(time.time()) + DIAS_DA_MARCA * 86400})
        r["novas"] += 1
    return r


def handler(event, context=None):
    """Falha por mensagem (ReportBatchItemFailures): só a que deu errado volta para a fila."""
    d, falhas, total = destinos(), [], {"novas": 0, "repetidas": 0, "campos_antigos": 0, "lacunas": 0, "invalidas": 0, "erros": 0}
    recebido_ms = int(time.time() * 1000)
    for rec in event.get("Records", []):
        try:
            for k, v in processar_mensagem(rec["body"], d, recebido_ms).items():
                total[k] += v
        except EventoInvalido as e:
            total["invalidas"] += 1
            print(json.dumps({"nivel": "erro", "mensagem": rec["messageId"], "motivo": str(e)}))
            falhas.append({"itemIdentifier": rec["messageId"]})
        except Exception as e:  # noqa: BLE001 - qualquer outra falha também tem de voltar para a fila
            total["erros"] += 1
            print(json.dumps({"nivel": "erro", "mensagem": rec["messageId"], "motivo": f"{type(e).__name__}: {e}"}))
            falhas.append({"itemIdentifier": rec["messageId"]})
    print(json.dumps({"nivel": "info", "lote": len(event.get("Records", [])), **total}))
    return {"batchItemFailures": falhas}
