# Real-time CRM events on AWS · NovaTech

[![CI](https://github.com/amaral-code/realtime-crm-events-aws/actions/workflows/ci.yml/badge.svg)](https://github.com/amaral-code/realtime-crm-events-aws/actions/workflows/ci.yml) [![Release](https://img.shields.io/github/v/release/amaral-code/realtime-crm-events-aws)](https://github.com/amaral-code/realtime-crm-events-aws/releases)

[Português](README.md)

Every Opportunity change in NovaTech's Salesforce reaches AWS within seconds, with no duplicate writes, no going back in time and no loss when a component fails. The flow is Change Data Capture → EventBridge → SQS → Lambda → S3 and DynamoDB. Everything was measured with real changes in a Salesforce org, with AWS running on the **moto** emulator (see Limits).

## Explain it in 1 minute

1. **Problem:** batch ingestion (project 05) shows the funnel hours late. Moving to events raises four questions:
   - What if an event arrives twice?
   - What if events arrive out of order?
   - What if the bridge crashes?
   - What if the destination is down?
2. **Decision:**
   - Change Data Capture → EventBridge → SQS with a DLQ → Lambda;
   - the `replayId` checkpoint is saved only after EventBridge confirms;
   - an idempotency key, plus per-field versions.
3. **Engineering:**
   - Terraform with 16 resources and IAM scoped to each one;
   - a versioned contract, tested from Node to Python;
   - a script that triggers each failure with real org changes, then restores the stages.
4. **Proof:**
   - p50 of 1.7 s end to end.
   - With the bridge killed mid-run, 20 of 20 changes landed.
   - 60 replayed events caused 0 rewrites.
   - 1,894 of 1,894 opportunities reconciled.
5. **What went wrong:**
   - Latency may be up to 1 s high, because timestamps came in whole seconds.
   - 94% of the time is Salesforce → bridge, so AWS is not the lever.

## What ran where

| Piece | Tool | Where |
| --- | --- | --- |
| Source | Opportunity CDC | real Salesforce org |
| Bridge | Node, CometD | local machine |
| Bus, queue, state, lake | EventBridge, SQS + DLQ, DynamoDB, S3 | moto emulator |
| Processing | Python Lambda handler | local executor (moto cannot run Lambda) |
| Infrastructure | Terraform, 16 resources | moto; validated in CI |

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

## License

MIT
