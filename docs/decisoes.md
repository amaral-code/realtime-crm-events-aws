# Decisões do projeto 22

Escritas antes do código, no formato de ADR curto: contexto, opções, escolha e o custo da escolha. O que desviar fica registrado no fim.

## Contexto

- O projeto 05 copia o Salesforce para o S3 uma vez por dia. Uma mudança de etapa feita às 9h só aparece no lago na madrugada seguinte, até 18 h depois.
- O objetivo é ter a mudança no lago em segundos, sem perder evento, sem gravar evento repetido e sem deixar um evento ruim travar os outros.
- **Ambiente:**
  - Salesforce: a org de desenvolvimento real (`novatech`, API 68).
  - AWS: a conta não está ativada (ativar pede cartão), então os serviços AWS rodam no [moto](https://github.com/getmoto/moto), como no projeto 23.
  - A prova antes das decisões funcionou: o CDC de Opportunity foi ligado por metadata e uma mudança de etapa chegou como evento.

## ADR 1. Change Data Capture, e não Platform Event

| | CDC | Platform Event |
| --- | --- | --- |
| quem publica | a plataforma, em toda gravação | código nosso (trigger ou Flow) |
| mudança feita por carga, integração ou API | chega | só se o código estiver em todo caminho |
| conteúdo | campos alterados, mais cabeçalho com `transactionKey`, `commitTimestamp` e `recordIds` | o que definirmos |
| retenção para reprocessar | 72 h por `replayId` | 72 h |

**Escolha: CDC.** O ponto é não depender de lembrarem de publicar.

**Custo:** o evento de UPDATE traz só os campos que mudaram. Por isso o estado completo precisa de uma foto inicial (ADR 6).

## ADR 2. Como o evento sai do Salesforce

- **Em produção, o caminho é o Event Relay:** o Salesforce entrega o CDC direto num barramento do EventBridge, sem servidor nosso. Ele exige uma conta AWS ativa para receber a fonte de eventos do parceiro, e por isso não serve aqui.
- **Aqui: uma ponte** ([`ponte/`](../ponte)) assina `/data/OpportunityChangeEvent` com a biblioteca oficial `@salesforce/core`. A sessão fica com o `sf` CLI, e o token não passa pelo código.
- A ponte publica no EventBridge e **só grava o `replayId` depois que o `PutEvents` confirma**. Se cair, recomeça do último confirmado: pode entregar repetido, nunca perde. Os repetidos são resolvidos no ADR 5.

## ADR 3. EventBridge, e não Kinesis

| | EventBridge | Kinesis Data Streams |
| --- | --- | --- |
| volume esperado | centenas de mudanças por dia | feito para milhares por segundo |
| ordem | não garante | garante por shard |
| custo parado | zero | shard cobrado por hora |
| roteamento por conteúdo | regra com padrão (ex.: só se `StageName` mudou) | código no consumidor |

**Escolha: EventBridge,** com uma regra por objeto (`OpportunityChangeEvent`). A Lambda recebe toda mudança de oportunidade, e não só a de etapa, porque o painel também precisa do valor. A regra por conteúdo fica disponível para um consumidor que queira só a etapa.

**Custo:** sem ordem garantida. O ADR 5 resolve sem precisar dela.

## ADR 4. Uma fila SQS entre o EventBridge e a Lambda

O EventBridge poderia chamar a Lambda direto. A fila foi posta no meio para:
- **segurar o pico:** a Lambda consome em lotes de até 10 mensagens;
- **reportar falha por mensagem** (`ReportBatchItemFailures`): um evento ruim não faz o lote inteiro voltar;
- **ter uma DLQ com redrive:** depois de 3 tentativas, o evento vai para a DLQ, e o comando de reprocessar devolve à fila quando a causa for corrigida.

## ADR 5. Idempotência e ordem

- **Chave do evento:** `transactionKey:sequenceNumber:recordId`. Um evento de CDC pode trazer vários `recordIds`, quando a mesma mudança vale para vários registros; cada registro vira uma gravação.
- **Gravação no lago:** antes de gravar, um registro condicional no DynamoDB (`attribute_not_exists`). Se a chave já existe, o evento é descartado e contado como repetido.
- **Estado atual:** a atualização só vale se o `commitTimestamp` do evento for maior que o do estado guardado. Assim, um evento antigo que chega depois de um novo não volta a etapa.

## ADR 6. Foto inicial mais mudanças

O painel precisa de valor e etapa de todas as oportunidades, e não só das que mudaram.
- Uma foto inicial, lida do Salesforce pelo CLI, preenche o estado com a hora da foto.
- Os eventos com `commitTimestamp` posterior a essa hora valem por cima.
- Um evento `GAP_*` ou de overflow do CDC avisa que mudanças foram perdidas. Ele dispara uma nova foto daquela oportunidade, em vez de ser aplicado.

## ADR 7. Onde a Lambda roda

- A infra (barramento, regra, fila, DLQ, tabelas, bucket, função e mapeamento fila → função) é Terraform, aplicado no moto.
- Executar a Lambda no moto exige Docker e mede a subida do contêiner, não o código. Por isso um **executor local** faz o papel do mapeamento: lê a fila em lotes, chama o mesmo `handler` com o evento no formato SQS e apaga só o que deu certo.

## Medidas

1. **Latência ponta a ponta,** do `commitTimestamp` no Salesforce até a gravação no lago, em p50, p95 e máximo, com mudanças de verdade na org. A diferença de relógio entre a máquina e o Salesforce é estimada pelo cabeçalho `Date` e registrada.
2. **Repetidos:** a ponte é reiniciada de um `replayId` antigo; conta-se quantos eventos chegaram de novo e quantos foram gravados de novo (meta: 0).
3. **Fora de ordem:** um evento antigo é publicado depois do novo; a etapa não pode voltar.
4. **Queda da ponte:** a ponte é derrubada no meio de uma rodada de mudanças e religada; nenhuma mudança pode faltar.
5. **DLQ:** o lago fica fora do ar; os eventos vão para a DLQ depois de 3 tentativas e, depois do reprocessamento, nada pode faltar.
6. **Conciliação final:** a etapa de cada oportunidade no estado é igual à do Salesforce (meta: 100%).

**Toda mudança feita na org é desfeita no fim** (as etapas originais são guardadas antes).
