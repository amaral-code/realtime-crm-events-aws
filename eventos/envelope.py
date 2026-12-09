"""Lê o evento que a ponte publica (esquema/evento-oportunidade.v1.json) e devolve uma mudança por oportunidade."""
from dataclasses import dataclass

VERSAO = 1
# campos que o estado guarda; o resto do evento vai para o lago, mas não para o painel
CAMPOS = {"StageName": "etapa", "Amount": "valor", "CloseDate": "fechamento", "Name": "nome"}
OBRIGATORIOS = ("entityName", "changeType", "recordIds", "transactionKey", "sequenceNumber", "commitTimestamp")


class EventoInvalido(ValueError):
    """Evento que nunca vai dar certo, por mais que se tente: vai para a DLQ e espera correção."""


@dataclass(frozen=True)
class Mudanca:
    chave: str
    oportunidade_id: str
    tipo: str
    commit_ms: int
    replay_id: int
    campos: dict  # só os de CAMPOS que mudaram, já com o nome em português; None = apagado na origem
    lacuna: bool  # GAP_* ou overflow: o CDC avisa que perdeu mudanças, e a oportunidade precisa de foto nova


def ler(detail: dict) -> list[Mudanca]:
    if detail.get("versao") != VERSAO:
        raise EventoInvalido(f"versão {detail.get('versao')!r} desconhecida")
    c = detail.get("cabecalho") or {}
    falta = [k for k in OBRIGATORIOS if k not in c]
    if falta:
        raise EventoInvalido(f"cabeçalho sem {falta}")
    if c["entityName"] != "Opportunity":
        raise EventoInvalido(f"objeto {c['entityName']} não é deste consumidor")
    tipo = c["changeType"]
    lacuna = tipo.startswith("GAP_") or tipo == "GAP_OVERFLOW"
    valores = detail.get("valores") or {}
    nulos = set(c.get("nulledFields") or [])
    # CREATE traz tudo; UPDATE traz só o que mudou
    mudaram = set(CAMPOS) if tipo == "CREATE" else set(c.get("changedFields") or []) | nulos
    campos = {CAMPOS[f]: (None if f in nulos else valores.get(f)) for f in CAMPOS if f in mudaram}
    if tipo == "DELETE":
        campos = {"apagada": True}
    elif tipo == "UNDELETE":
        campos = {"apagada": False}
    return [Mudanca(chave=f"{c['transactionKey']}:{c['sequenceNumber']}:{rid}", oportunidade_id=rid, tipo=tipo,
                    commit_ms=int(c["commitTimestamp"]), replay_id=int(detail["replay_id"]), campos={} if lacuna else campos,
                    lacuna=lacuna)
            for rid in c["recordIds"]]
