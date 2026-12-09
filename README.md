# realtime-crm-events-aws

[![CI](https://github.com/amaral-code/realtime-crm-events-aws/actions/workflows/ci.yml/badge.svg)](https://github.com/amaral-code/realtime-crm-events-aws/actions/workflows/ci.yml)

**PT** · [EN](#english)

Cada mudança de oportunidade no Salesforce da NovaTech chega à AWS em segundos, sem gravar duas vezes, sem voltar no tempo e sem perder nada quando uma peça cai. Usa Change Data Capture → EventBridge → SQS → Lambda → S3 e DynamoDB. Tudo foi medido com mudanças reais numa org Salesforce, com a AWS no emulador **moto** (veja [Limites](#limites)).

## Problema

- A [ingestão em lote](https://github.com/amaral-code/aws-salesforce-ingestion) (projeto 05) copia o Salesforce para o S3 de tempos em tempos.
- Quem olha o funil vê a etapa de horas atrás. Um negócio que avançou de manhã só aparece no lago no próximo ciclo.

Trocar o lote por eventos traz quatro perguntas difíceis:

- o que acontece se o mesmo evento chegar duas vezes?
- e se chegar fora de ordem?
- e se a ponte cair?
- e se o destino sair do ar?

## Solução

```mermaid
flowchart LR
    SF[Salesforce<br/>CDC de Opportunity] -->|replayId| P[ponte Node<br/>marca só depois de confirmar]
    P --> EB[EventBridge<br/>barramento novatech-crm]
    EB -->|regra| Q[SQS] --> L[Lambda Python<br/>falha por mensagem]
    Q -->|3 tentativas| DLQ[DLQ<br/>alarme + reprocessar]
    L --> S3[S3 bronze<br/>1 objeto por evento]
    L --> DDB[DynamoDB<br/>estado por oportunidade]
```

| Garantia | Como |
| --- | --- |
| **Nada se perde** se a ponte cair | O `replayId` só é gravado depois que o EventBridge confirma o lote. Religada, a ponte continua de onde parou; o Salesforce guarda 72 h de eventos. |
| **Nada se grava duas vezes** | Cada mudança tem a chave `transactionKey:sequenceNumber:recordId`, marcada no DynamoDB por último. O objeto no S3 tem essa mesma chave, então regravar é sobrescrever igual. |
| **O estado não volta no tempo** | Cada campo guarda a versão (`commitTimestamp`) e só muda se o evento for mais novo. O valor antigo de um campo não apaga o novo de outro. |
| **Uma mensagem ruim não trava a fila** | `ReportBatchItemFailures`: só a que falhou volta. Na 4ª vez vai para a DLQ, com alarme e [runbook](docs/runbook.md). |
| **O contrato não quebra sem aviso** | O evento tem [esquema versionado](esquema/evento-oportunidade.v1.json). Um teste roda o `envelope.js` da ponte sobre uma mensagem real do CDC e passa o resultado pela função Python. |

As 7 decisões, com as alternativas descartadas (Platform Event, Kinesis, Lambda direto no EventBridge…), estão em [docs/decisoes.md](docs/decisoes.md). A infra está em [Terraform](infra/main.tf): 16 recursos, IAM com cada permissão presa a um recurso (sem `*` em ação nem em recurso inteiro) e 2 alarmes.

## Resultado

O roteiro [`eventos/cenarios.py`](eventos/cenarios.py):

1. sobe a infra no emulador;
2. tira a foto das 1.894 oportunidades da org;
3. faz 80 mudanças reais de etapa em 20 oportunidades abertas;
4. provoca cada falha;
5. devolve as etapas originais e concilia.

Números em [`resultados/cenarios.json`](resultados/cenarios.json) e, mudança a mudança, em [`resultados/latencia.csv`](resultados/latencia.csv).

| Medida | Resultado |
| --- | --- |
| Latência ponta a ponta (40 mudanças, do commit no Salesforce à gravação no lago) | **p50 1,7 s · p95 6,4 s** · máx. 10,5 s |
| ... dessa latência, Salesforce até a ponte | p50 1,5 s · p95 6,3 s: **94% da média** |
| ... ponte até o EventBridge / EventBridge até o lago | p50 0,12 s / 0,02 s |
| Ponte derrubada (`kill`) no meio de 20 mudanças, 17 feitas com ela fora | **20 de 20** no lago depois de religar |
| Ponte religada de um `replayId` antigo: 60 eventos reentregues | **0** gravados de novo |
| Evento antigo publicado depois do novo | a etapa **não voltou** |
| Lago fora do ar durante 10 mudanças | 10 na DLQ → reprocessadas → **10 de 10** no lago |
| Conciliação final | **1.894 de 1.894** oportunidades com a etapa igual ao Salesforce; etapas originais devolvidas |

**Onde está o gargalo:** quase todo o tempo é do Salesforce até a ponte, na entrega do CDC por CometD. A parte da AWS leva menos de 0,3 s no p95. Baixar a latência passa pelo Salesforce (Pub/Sub API em gRPC, ou Event Relay), não pela AWS.

**Testes:** 17 em pytest:
- 12 da função: idempotência, ordem por campo, lacuna do CDC e lago fora do ar;
- 2 da fila com DLQ: a 4ª entrega vai para a DLQ, e reprocessar grava;
- 3 de contrato Node → Python.

O CI roda ruff, pytest, `terraform fmt` e `validate`.

## Como rodar

```bash
python -m venv .venv && .venv/Scripts/pip install -r requirements.txt   # Linux/macOS: .venv/bin/pip
npm ci --prefix ponte
pytest -q                                   # 17 testes, sem rede
# roteiro completo: precisa de uma org com o CDC de Opportunity ligado (salesforce/) e do sf CLI logado como "novatech"
TERRAFORM=/caminho/terraform python -m eventos.cenarios
streamlit run painel/app.py                 # latência e cenários
```

Na AWS de verdade: `terraform -chdir=infra apply` sem a variável `endpoint`. Isso liga o mapeamento fila → Lambda no lugar do executor local.

## Limites

- **A AWS é o emulador moto, não a AWS de verdade.** A conta AWS não foi ativada porque exige cartão de crédito.
  - Barramento, regra, fila, DLQ, tabelas e bucket são criados pelo mesmo Terraform e se comportam como na AWS no que foi testado: filtro da regra, redrive na 4ª entrega, put condicional.
  - A Lambda não roda dentro do emulador. Um executor local ([`eventos/executor.py`](eventos/executor.py)) faz o papel do mapeamento SQS → Lambda e chama o mesmo `handler`.
  - Cold start, concorrência e o atraso real do EventBridge na AWS **não foram medidos**.
- **A latência pode estar até 1 s acima da real.** Os 40 `commitTimestamp` vieram em segundo cheio, sem milissegundos. Para saber se o relógio local batia com o do Salesforce, conferiu-se que cada commit caiu entre o envio e a resposta da chamada à API: 40 de 40.
- **A ponte roda numa máquina, com a sessão do `sf` CLI.** Em produção seria o Event Relay do Salesforce direto para o EventBridge, ou a ponte num container com OAuth de servidor (JWT). A marca de `replayId` fica num arquivo local.
- **Volume pequeno:** 80 mudanças numa org de desenvolvimento, uma por vez. Carga em massa (lacunas `GAP_*`, overflow) foi tratada no código e nos testes, mas não provocada na org.
- **Só Opportunity e 4 campos** (etapa, valor, fechamento, nome) no estado. O evento inteiro vai para o lago.

---

## English

Every Opportunity change in NovaTech's Salesforce reaches AWS within seconds, with no duplicate writes, no going back in time and no loss when a component fails. The flow is Change Data Capture → EventBridge → SQS → Lambda → S3 and DynamoDB. Everything was measured with real changes in a Salesforce org, with AWS running on the **moto** emulator (see Limits).

**Problem.** The [batch ingestion](https://github.com/amaral-code/aws-salesforce-ingestion) (project 05) copies Salesforce to S3 periodically, so the funnel shows hours-old stages. Moving to events raises four hard questions: duplicates, out-of-order delivery, a bridge crash and a destination outage.

**Solution.**

| Guarantee | How |
| --- | --- |
| No loss | The bridge saves the `replayId` checkpoint only after EventBridge confirms the batch. |
| No duplicates | Idempotency key `transactionKey:sequenceNumber:recordId`, marked last. The S3 key is derived from it. |
| No going back in time | Per-field versioning by `commitTimestamp`. |
| One bad message never blocks the queue | Partial batch failures, a DLQ on the 4th receive, an alarm, a [runbook](docs/runbook.md) and a redrive command. |
| Contract | [Versioned schema](esquema/evento-oportunidade.v1.json), plus a test that runs the bridge's `envelope.js` on a real CDC message and feeds the result to the Python function. |

There are 7 ADRs in [docs/decisoes.md](docs/decisoes.md). The [Terraform](infra/main.tf) infra has 16 resources, IAM scoped to each resource (no `*` actions or account-wide resources) and 2 alarms.

**Results** (80 real stage changes, original stages restored afterwards):

- **end-to-end latency:** p50 1.7 s, p95 6.4 s, max 10.5 s;
- **where the time goes:** 94% of the mean is Salesforce → bridge, and the AWS side takes under 0.3 s at p95;
- **bridge killed** mid-run: 20/20 changes landed;
- **replay of 60 events:** 0 rewritten;
- **out-of-order event:** the state did not regress;
- **lake down for 10 changes:** all 10 went to the DLQ and 10/10 landed after the redrive;
- **final reconciliation:** 1,894/1,894 opportunities match Salesforce.

There are 17 pytest tests, and CI runs ruff, pytest and `terraform validate`.

**Limits.**
- AWS is emulated with moto. The account was not activated because it requires a credit card.
  - A local executor stands in for the SQS → Lambda mapping.
  - Lambda cold start and real EventBridge delay were not measured.
- Latency may be up to 1 s high because `commitTimestamp` came in whole seconds. Clock agreement was checked: each commit fell within its API call window, 40 out of 40.
- The bridge uses the local `sf` CLI session. In production this would be Event Relay, or a containerized bridge with JWT OAuth.
- Small volume. `GAP_*` events are handled in code and tests but were not triggered in the org.
