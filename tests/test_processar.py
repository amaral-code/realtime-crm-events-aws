import json
from pathlib import Path

import boto3
import jsonschema
import pytest
from conftest import evento, mensagem

from eventos.envelope import EventoInvalido, ler
from eventos.processar import handler

ESQUEMA = json.loads((Path(__file__).parent.parent / "esquema" / "evento-oportunidade.v1.json").read_text(encoding="utf-8"))


def objetos(d):
    return d.s3.list_objects_v2(Bucket="lago").get("KeyCount", 0)


def estado(d, i="006A"):
    return d.estado.get_item(Key={"oportunidade_id": i}).get("Item", {})


def test_o_evento_de_teste_segue_o_esquema_publicado():
    jsonschema.validate(evento(), ESQUEMA)


def test_update_so_traz_o_que_mudou():
    (m,) = ler(evento(campos={"StageName": "Proposta", "Probability": 50}))
    assert m.campos == {"etapa": "Proposta"} and m.chave == "tx1:1:006A"


def test_um_evento_com_dois_registros_vira_duas_mudancas():
    assert [m.oportunidade_id for m in ler(evento(ids=("006A", "006B")))] == ["006A", "006B"]


def test_campo_apagado_na_origem_vira_nulo():
    (m,) = ler(evento(campos={}, nulos=("CloseDate",)))
    assert m.campos == {"fechamento": None}


def test_lacuna_do_cdc_pede_foto_nova():
    (m,) = ler(evento(tipo="GAP_UPDATE"))
    assert m.lacuna and m.campos == {}


def test_versao_desconhecida_e_invalida():
    with pytest.raises(EventoInvalido):
        ler(evento(versao=2))


def test_grava_no_lago_e_no_estado(aws):
    assert handler({"Records": [mensagem(evento())]}) == {"batchItemFailures": []}
    assert objetos(aws) == 1 and estado(aws)["etapa"] == "Negociação"


def test_o_mesmo_evento_duas_vezes_grava_uma(aws):
    handler({"Records": [mensagem(evento())]})
    handler({"Records": [mensagem(evento(), "m2")]})
    assert objetos(aws) == 1


def test_etapa_antiga_que_chega_depois_nao_volta_o_estado(aws):
    handler({"Records": [mensagem(evento(campos={"StageName": "Negociação"}, ms=2_000, tx="novo"))]})
    handler({"Records": [mensagem(evento(campos={"StageName": "Proposta"}, ms=1_000, tx="velho"))]})
    assert estado(aws)["etapa"] == "Negociação"


def test_valor_antigo_ainda_vale_se_a_etapa_mais_nova_nao_mexeu_nele(aws):
    handler({"Records": [mensagem(evento(campos={"StageName": "Negociação"}, ms=2_000, tx="b"))]})
    handler({"Records": [mensagem(evento(campos={"Amount": 5000.5}, ms=1_000, tx="a"))]})
    e = estado(aws)
    assert e["etapa"] == "Negociação" and float(e["valor"]) == 5000.5


def test_so_a_mensagem_ruim_volta_para_a_fila(aws):
    r = handler({"Records": [mensagem(evento(versao=9), "ruim"), mensagem(evento(), "boa")]})
    assert r == {"batchItemFailures": [{"itemIdentifier": "ruim"}]} and objetos(aws) == 1


def test_lago_fora_do_ar_nao_marca_como_processado_e_a_nova_tentativa_grava(aws):
    s3 = boto3.client("s3")
    s3.delete_bucket(Bucket="lago")
    assert handler({"Records": [mensagem(evento())]}) == {"batchItemFailures": [{"itemIdentifier": "m1"}]}
    s3.create_bucket(Bucket="lago")
    assert handler({"Records": [mensagem(evento())]}) == {"batchItemFailures": []}
    assert objetos(aws) == 1
