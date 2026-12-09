"""streamlit run painel/app.py: latência e resultado dos cenários; com AWS_ENDPOINT_URL definido, também o estado ao vivo."""
import json
import os
from pathlib import Path

import pandas as pd
import streamlit as st

RES = Path(__file__).resolve().parent.parent / "resultados"
st.set_page_config(page_title="Mudanças do CRM em tempo real", layout="wide")
st.title("Mudanças de oportunidade: Salesforce → AWS")

r = json.loads((RES / "cenarios.json").read_text(encoding="utf-8"))
lat = r["latencia"]["ponta_a_ponta_s"]
c = st.columns(4)
c[0].metric("Ponta a ponta p50", f"{lat['p50']:.1f} s")
c[1].metric("Ponta a ponta p95", f"{lat['p95']:.1f} s")
c[2].metric("Gravados de novo na reentrega", r["repetidos"]["gravados_de_novo"])
c[3].metric("Etapa igual ao Salesforce", f"{r['conciliacao']['etapa_igual']} de {r['conciliacao']['oportunidades']}")

st.subheader("Onde o tempo vai")
trechos = {"Salesforce → ponte": "salesforce_ate_a_ponte_s", "ponte → EventBridge": "ponte_ate_publicar_s",
           "EventBridge → lago": "publicado_ate_o_lago_s"}
st.dataframe(pd.DataFrame({k: r["latencia"][v] for k, v in trechos.items()}).T[["p50", "p95", "max"]], use_container_width=True)

df = pd.read_csv(RES / "latencia.csv")
df["ponta_a_ponta_s"] = (df["gravado_ms"] - df["commit_ms"]) / 1000
st.subheader("Cada mudança, da gravação no Salesforce à gravação no lago")
st.bar_chart(df["ponta_a_ponta_s"], y_label="segundos", x_label="mudança")

st.subheader("Falhas provocadas")
st.json({k: r[k] for k in ("queda_da_ponte", "repetidos", "fora_de_ordem", "dlq")})

if os.environ.get("AWS_ENDPOINT_URL") and os.environ.get("TABELA_ESTADO"):
    import boto3

    itens = boto3.resource("dynamodb").Table(os.environ["TABELA_ESTADO"]).scan()["Items"]
    st.subheader(f"Estado ao vivo ({len(itens)} oportunidades)")
    st.dataframe(pd.DataFrame(itens)[["oportunidade_id", "nome", "etapa", "valor", "atualizado_ms"]], use_container_width=True)
