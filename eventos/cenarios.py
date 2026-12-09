"""python -m eventos.cenarios: o pipeline inteiro contra a org de verdade e a AWS no emulador.

Mede latência e prova, com mudanças reais de etapa, o que acontece quando a ponte cai, quando o evento chega
repetido ou fora de ordem e quando o lago sai do ar. No fim devolve as etapas originais e concilia com o Salesforce.
"""
import json
import os
import shutil
import socket
import statistics
import subprocess
import threading
import time
from pathlib import Path

import boto3
from moto.server import ThreadedMotoServer

from eventos import foto, processar
from eventos.executor import Executor
from eventos.reprocessar import reprocessar

RAIZ = Path(__file__).resolve().parent.parent
ESTADO = RAIZ / ".estado"
SAIDA = RAIZ / "resultados"
TF = os.environ.get("TERRAFORM") or shutil.which("terraform") or "terraform"
CICLO = ["Qualificação", "Descoberta", "Proposta", "Negociação"]


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


class Ponte:
    def __init__(self, replay_inicial: int | None = None):
        env = os.environ | {"ESTADO_DIR": str(ESTADO), "BARRAMENTO": os.environ["BARRAMENTO"]}
        if replay_inicial is not None:
            env["REPLAY_INICIAL"] = str(replay_inicial)
        self.linhas: list[dict] = []
        self.proc = subprocess.Popen(["node", str(RAIZ / "ponte" / "ponte.js")], env=env, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True, encoding="utf-8")
        threading.Thread(target=self._ler, daemon=True).start()
        self._esperar(lambda: any(x.get("pronto") for x in self.linhas), 90, "ponte não ficou pronta")
        time.sleep(3)  # a assinatura do CometD termina depois do handshake

    def _ler(self):
        for linha in self.proc.stdout:
            try:
                self.linhas.append(json.loads(linha))
            except json.JSONDecodeError:
                self.linhas.append({"texto": linha.strip()})

    @staticmethod
    def _esperar(cond, segundos, erro):
        fim = time.time() + segundos
        while not cond():
            if time.time() > fim:
                raise TimeoutError(erro)
            time.sleep(0.2)

    def publicados(self) -> list[dict]:
        return [x for x in self.linhas if "evento" in x]

    def derrubar(self):
        self.proc.kill()  # queda de verdade: sem tempo de esvaziar a fila nem de gravar a marca
        self.proc.wait()


def mudar(plano: list[dict]) -> list[dict]:
    arq = ESTADO / "plano.json"
    arq.write_text(json.dumps(plano, ensure_ascii=False), encoding="utf-8")
    r = subprocess.run(["node", str(RAIZ / "ponte" / "carga.js"), str(arq)], capture_output=True, text=True, encoding="utf-8", check=True)
    return [json.loads(x) for x in r.stdout.splitlines() if x.strip()]


def eventos_no_lago() -> list[dict]:
    d = processar.destinos()
    s3, objs = boto3.client("s3"), []
    for p in s3.get_paginator("list_objects_v2").paginate(Bucket=d.bucket, Prefix="bronze/eventos/"):
        objs += [json.loads(s3.get_object(Bucket=d.bucket, Key=o["Key"])["Body"].read()) for o in p.get("Contents", [])]
    return objs


def fila_vazia(url: str) -> bool:
    a = boto3.client("sqs").get_queue_attributes(QueueUrl=url, AttributeNames=["ApproximateNumberOfMessages",
                                                                                "ApproximateNumberOfMessagesNotVisible"])["Attributes"]
    return a["ApproximateNumberOfMessages"] == "0" and a["ApproximateNumberOfMessagesNotVisible"] == "0"


def esperar_no_lago(feitas: list[dict], segundos: int = 120) -> list[dict]:
    """Espera cada mudança feita na org aparecer no lago (mesma oportunidade, mesma etapa, depois do envio)."""
    fim = time.time() + segundos
    while True:
        lago = eventos_no_lago()
        achadas = [_achar(f, lago) for f in feitas]
        if all(achadas) or time.time() > fim:
            return achadas
        time.sleep(1)


def _achar(feita: dict, lago: list[dict]) -> dict | None:
    c = [e for e in lago if e["oportunidade_id"] == feita["id"] and e["campos"].get("etapa") == feita["etapa"]
         and e["commit_ms"] >= feita["enviado_ms"] - 5000]
    return min(c, key=lambda e: e["commit_ms"]) if c else None


def plano(ids: list[str], atual: dict[str, str], espera_ms: int) -> list[dict]:
    p = []
    for i in ids:
        atual[i] = CICLO[(CICLO.index(atual[i]) + 1) % len(CICLO)]
        p.append({"id": i, "etapa": atual[i], "espera_ms": espera_ms})
    return p


def percentis(v: list[float]) -> dict:
    v = sorted(v)
    q = statistics.quantiles(v, n=100, method="inclusive")
    return {"n": len(v), "p50": round(q[49], 2), "p95": round(q[94], 2), "max": round(v[-1], 2), "media": round(statistics.mean(v), 2)}


def subir_aws() -> tuple[ThreadedMotoServer, dict]:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        porta = s.getsockname()[1]
    servidor = ThreadedMotoServer(ip_address="127.0.0.1", port=porta, verbose=False)
    servidor.start()
    url = f"http://127.0.0.1:{porta}"
    os.environ |= {"AWS_ENDPOINT_URL": url, "AWS_ACCESS_KEY_ID": "emulador", "AWS_SECRET_ACCESS_KEY": "emulador",
                   "AWS_DEFAULT_REGION": "us-east-1", "AWS_REGION": "us-east-1"}
    infra = RAIZ / "infra"
    for f in infra.glob("terraform.tfstate*"):
        f.unlink()
    var = [f"-var=endpoint={url}", "-var=com_mapeamento=false", "-var=visibilidade_s=3"]
    subprocess.run([TF, "init", "-input=false", "-no-color"], cwd=infra, capture_output=True, check=True)
    inicio = time.perf_counter()
    env_tf = {k: v for k, v in os.environ.items() if k != "AWS_ENDPOINT_URL"}
    for tentativa in range(3):  # a política da fila no moto às vezes não responde; o apply seguinte termina o que faltou
        ap = subprocess.run([TF, "apply", "-auto-approve", "-input=false", "-no-color", *var], cwd=infra, env=env_tf, capture_output=True, text=True, check=False)
        if ap.returncode == 0:
            break
        log(f"apply {tentativa + 1} falhou:", ap.stderr.strip().splitlines()[:3])
    else:
        raise RuntimeError("infra não subiu no emulador")
    saida = {k: v["value"] for k, v in json.loads(subprocess.run([TF, "output", "-json"], cwd=infra, capture_output=True, text=True,
                                                                  check=True).stdout).items()}
    saida["segundos_apply"] = round(time.perf_counter() - inicio, 1)
    os.environ |= {"BUCKET": saida["bucket"], "TABELA_EVENTOS": saida["tabela_eventos"], "TABELA_ESTADO": saida["tabela_estado"],
                   "BARRAMENTO": saida["barramento"]}
    processar._destinos = None
    return servidor, saida


def main():
    shutil.rmtree(ESTADO, ignore_errors=True)
    ESTADO.mkdir()
    SAIDA.mkdir(exist_ok=True)
    servidor, aws = subir_aws()
    r = {"infra": {"segundos_apply": aws["segundos_apply"]}}
    log("infra no emulador em", aws["segundos_apply"], "s")

    inicio = time.perf_counter()
    org = foto.ler_org()
    r["foto"] = {"oportunidades": foto.carregar(org), "segundos": round(time.perf_counter() - inicio, 1)}
    log("foto:", r["foto"])
    abertas = sorted([o for o in org if o["StageName"] in CICLO], key=lambda o: o["Id"])[:20]
    originais = {o["Id"]: o["StageName"] for o in abertas}
    (ESTADO / "originais.json").write_text(json.dumps(originais, ensure_ascii=False), encoding="utf-8")
    atual, ids = dict(originais), list(originais)

    executor = Executor(aws["fila"])
    executor.start()
    ponte = Ponte(replay_inicial=-1)
    todas_feitas = []
    try:
        # 1. latência: 40 mudanças, uma a cada 1,5 s
        feitas = mudar(plano(ids, atual, 1500) + plano(ids, atual, 1500))
        todas_feitas += feitas
        achadas = esperar_no_lago(feitas)
        marca_inicial = min(e["replay_id"] for e in achadas if e) - 1
        pub = {x["evento"]: x for x in ponte.publicados()}
        lat = [{"id": f["id"], "etapa": f["etapa"], "commit_ms": e["commit_ms"], "na_ponte_ms": pub[e["replay_id"]]["recebido_ms"],
                "publicado_ms": pub[e["replay_id"]]["publicado_ms"], "gravado_ms": e["gravado_ms"],
                "resposta_api_ms": f["resposta_ms"], "enviado_ms": f["enviado_ms"]} for f, e in zip(feitas, achadas, strict=True) if e]
        dentro = sum(x["enviado_ms"] - 1000 <= x["commit_ms"] <= x["resposta_api_ms"] + 1000 for x in lat)
        r["latencia"] = {
            "mudancas": len(feitas), "no_lago": len(lat),
            "ponta_a_ponta_s": percentis([(x["gravado_ms"] - x["commit_ms"]) / 1000 for x in lat]),
            "salesforce_ate_a_ponte_s": percentis([(x["na_ponte_ms"] - x["commit_ms"]) / 1000 for x in lat]),
            "ponte_ate_publicar_s": percentis([(x["publicado_ms"] - x["na_ponte_ms"]) / 1000 for x in lat]),
            "publicado_ate_o_lago_s": percentis([(x["gravado_ms"] - x["publicado_ms"]) / 1000 for x in lat]),
            "commit_dentro_da_chamada_api": f"{dentro} de {len(lat)}",
        }
        with open(SAIDA / "latencia.csv", "w", encoding="utf-8", newline="\n") as arq:
            arq.write(",".join(lat[0]) + "\n" + "\n".join(",".join(str(v) for v in x.values()) for x in lat) + "\n")
        log("latência:", r["latencia"]["ponta_a_ponta_s"])

        # 2. queda da ponte no meio de 20 mudanças
        p = plano(ids, atual, 1000)
        t = threading.Thread(target=lambda: todas_feitas.extend(feitas_b := mudar(p)) or r.setdefault("_b", feitas_b))
        t.start()
        time.sleep(8)
        ponte.derrubar()
        derrubada_ms = int(time.time() * 1000)
        time.sleep(8)
        ponte = Ponte()  # volta da marca gravada
        t.join()
        feitas_b = r.pop("_b")
        achadas = esperar_no_lago(feitas_b)
        r["queda_da_ponte"] = {"mudancas": len(feitas_b), "feitas_com_a_ponte_fora": sum(x["enviado_ms"] > derrubada_ms for x in feitas_b),
                               "no_lago_depois_de_religar": sum(bool(e) for e in achadas)}
        log("queda:", r["queda_da_ponte"])

        # 3. reentrega: a ponte volta para antes da rodada 1 e manda tudo de novo
        while not fila_vazia(aws["fila"]):
            time.sleep(1)
        antes = len(eventos_no_lago())
        ponte.derrubar()
        ponte = Ponte(replay_inicial=marca_inicial)
        Ponte._esperar(lambda: len(ponte.publicados()) >= len(todas_feitas), 120, "reentrega incompleta")
        time.sleep(3)
        while not fila_vazia(aws["fila"]):
            time.sleep(1)
        r["repetidos"] = {"reentregues_pela_ponte": len(ponte.publicados()), "gravados_de_novo": len(eventos_no_lago()) - antes}
        log("repetidos:", r["repetidos"])

        # 4. fora de ordem: um evento antigo de outra transação chega depois do novo
        alvo = ids[0]
        mais_antigo = min((e for e in eventos_no_lago() if e["oportunidade_id"] == alvo), key=lambda e: e["commit_ms"])
        detail = {"versao": 1, "replay_id": 0, "valores": {"StageName": "Qualificação" if atual[alvo] != "Qualificação" else "Proposta"},
                  "cabecalho": {"entityName": "Opportunity", "changeType": "UPDATE", "recordIds": [alvo], "transactionKey": "atrasado",
                                "sequenceNumber": 1, "commitTimestamp": mais_antigo["commit_ms"] - 1, "changedFields": ["StageName"]}}
        boto3.client("events").put_events(Entries=[{"EventBusName": aws["barramento"], "Source": "salesforce.cdc",
                                                    "DetailType": "OpportunityChangeEvent", "Detail": json.dumps(detail)}])
        time.sleep(3)
        while not fila_vazia(aws["fila"]):
            time.sleep(1)
        etapa = processar.destinos().estado.get_item(Key={"oportunidade_id": alvo})["Item"]["etapa"]
        r["fora_de_ordem"] = {"etapa_atrasada_publicada": detail["valores"]["StageName"], "etapa_no_estado": etapa,
                              "etapa_no_salesforce": atual[alvo], "estado_voltou": etapa != atual[alvo]}
        log("fora de ordem:", r["fora_de_ordem"])

        # 5. lago fora do ar: 10 mudanças vão para a DLQ; corrigido, o reprocessamento grava todas
        processar.destinos().bucket = "lago-fora-do-ar"
        feitas_c = mudar(plano(ids[:10], atual, 500))
        todas_feitas += feitas_c
        sqs = boto3.client("sqs")
        Ponte._esperar(lambda: int(sqs.get_queue_attributes(QueueUrl=aws["dlq"], AttributeNames=["ApproximateNumberOfMessages"])
                                   ["Attributes"]["ApproximateNumberOfMessages"]) >= len(feitas_c), 180, "DLQ não encheu")
        processar.destinos().bucket = aws["bucket"]
        movidas = reprocessar(aws["fila"], aws["dlq"])
        achadas = esperar_no_lago(feitas_c)
        r["dlq"] = {"mudancas_com_o_lago_fora": len(feitas_c), "na_dlq": movidas, "no_lago_depois_de_reprocessar": sum(bool(e) for e in achadas)}
        log("dlq:", r["dlq"])
    finally:
        # 6. devolve as etapas originais, mesmo se algo acima falhou
        volta = [{"id": i, "etapa": originais[i], "espera_ms": 300} for i in ids if atual[i] != originais[i]]
        if volta:
            feitas_volta = mudar(volta)
            todas_feitas += feitas_volta
            esperar_no_lago(feitas_volta)
        time.sleep(5)
        while not fila_vazia(aws["fila"]):
            time.sleep(1)

    # 7. conciliação: a etapa de cada oportunidade no estado contra o Salesforce
    org = {o["Id"]: o for o in foto.ler_org()}
    estado = {}
    for pagina in boto3.client("dynamodb").get_paginator("scan").paginate(TableName=aws["tabela_estado"]):
        estado |= {i["oportunidade_id"]["S"]: i.get("etapa", {}).get("S") for i in pagina["Items"]}
    iguais = sum(estado.get(i) == o["StageName"] for i, o in org.items())
    r["conciliacao"] = {"oportunidades": len(org), "etapa_igual": iguais, "originais_devolvidas": all(
        org[i]["StageName"] == originais[i] for i in ids)}
    r["totais"] = {"mudancas_na_org": len(todas_feitas), "eventos_no_lago": len(eventos_no_lago()),
                   "lotes_do_executor": executor.lotes, "mensagens": executor.mensagens, "falhas_tratadas": executor.falhas}
    log("conciliação:", r["conciliacao"])
    ponte.derrubar()
    executor.parar.set()
    (SAIDA / "cenarios.json").write_text(json.dumps(r, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    servidor.stop()


if __name__ == "__main__":
    main()
