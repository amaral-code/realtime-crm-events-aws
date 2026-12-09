"""Foto inicial do estado: todas as oportunidades lidas pelo sf CLI (a sessão fica com a CLI).

Cada campo entra com a versão do SystemModstamp da oportunidade, pela mesma regra dos eventos:
a foto nunca apaga uma mudança mais nova que já tenha chegado por evento.
"""
import json
import subprocess
from datetime import datetime

from eventos.envelope import Mudanca
from eventos.processar import _aplicar_no_estado, destinos

SOQL = "SELECT Id, Name, StageName, Amount, CloseDate, SystemModstamp FROM Opportunity"


def ler_org(alias: str = "novatech", where: str = "") -> list[dict]:
    r = subprocess.run(f'sf data query -o {alias} -q "{SOQL} {where}" --json', check=False, shell=True, capture_output=True, text=True,
                       encoding="utf-8", stdin=subprocess.DEVNULL)
    d = json.loads(r.stdout)
    if d.get("status"):
        raise RuntimeError(d.get("message"))
    return d["result"]["records"]


def _ms(texto: str) -> int:
    return int(datetime.strptime(texto.replace("+0000", "+00:00"), "%Y-%m-%dT%H:%M:%S.%f%z").timestamp() * 1000)


def carregar(registros: list[dict]) -> int:
    d = destinos()
    for r in registros:
        campos = {"etapa": r["StageName"], "valor": r["Amount"], "fechamento": r["CloseDate"], "nome": r["Name"]}
        _aplicar_no_estado(d, Mudanca(chave="foto", oportunidade_id=r["Id"], tipo="FOTO", commit_ms=_ms(r["SystemModstamp"]),
                                      replay_id=0, campos=campos, lacuna=False))
    return len(registros)
