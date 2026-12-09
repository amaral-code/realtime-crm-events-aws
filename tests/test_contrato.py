"""O que a ponte (Node) publica é o que o consumidor (Python) lê: roda o envelope.js de verdade sobre uma mensagem do CDC."""
import json
import shutil
import subprocess
from pathlib import Path

import jsonschema
import pytest
from conftest import mensagem

from eventos.envelope import ler
from eventos.processar import handler

RAIZ = Path(__file__).resolve().parent.parent
AMOSTRA = RAIZ / "tests" / "amostras" / "mensagem-cdc.json"
ESQUEMA = json.loads((RAIZ / "esquema" / "evento-oportunidade.v1.json").read_text(encoding="utf-8"))

pytestmark = pytest.mark.skipif(not shutil.which("node") or not AMOSTRA.exists(), reason="precisa de node e da amostra")


def detail_da_ponte() -> dict:
    r = subprocess.run(["node", str(RAIZ / "ponte" / "envelope.js")], input=AMOSTRA.read_text(encoding="utf-8"),
                       capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(r.stdout)


def test_a_ponte_publica_no_esquema_v1():
    jsonschema.validate(detail_da_ponte(), ESQUEMA)


def test_o_consumidor_le_o_que_a_ponte_publica():
    d = detail_da_ponte()
    (m,) = ler(d)
    original = json.loads(AMOSTRA.read_text(encoding="utf-8"))
    assert m.replay_id == original["event"]["replayId"]
    assert m.oportunidade_id == original["payload"]["ChangeEventHeader"]["recordIds"][0]
    assert m.campos["etapa"] == original["payload"]["StageName"]


def test_o_lote_da_ponte_passa_pela_funcao(aws):
    assert handler({"Records": [mensagem(detail_da_ponte())]}) == {"batchItemFailures": []}
