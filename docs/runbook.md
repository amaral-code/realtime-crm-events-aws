# Runbook

O que fazer quando algo toca. Os comandos supõem as variáveis da AWS do ambiente (ou do emulador) já definidas.

## Alarme `dlq-com-mensagem`

Uma mudança falhou 3 vezes e está parada na DLQ. As outras continuam passando: uma mensagem ruim não trava a fila.

1. **Ler o motivo** no registro da função: procurar `"nivel": "erro"` com o `messageId`.
2. **Separar o tipo de falha:**
   - `EventoInvalido` (versão desconhecida, cabeçalho incompleto): o evento nunca vai dar certo do jeito que está. Corrigir o consumidor (aceitar a versão nova) ou a ponte, publicar e só então reprocessar.
   - Qualquer outro erro (S3, DynamoDB, permissão): a infraestrutura falhou. Corrigir a causa.
3. **Reprocessar:**
   ```bash
   python -m eventos.reprocessar <url-da-fila> <url-da-dlq>
   ```
   Reprocessar é seguro: a chave do evento impede gravar duas vezes, e a versão por campo impede voltar o estado.
4. **Conferir** que a DLQ ficou vazia e que o alarme voltou ao normal.

## Alarme `fila-atrasada`

Há mensagem esperando mais de 60 s. A função parou de consumir ou não está dando conta.

1. Ver se o mapeamento fila → função está ativo e se a função está sendo limitada (throttling).
2. Se o volume subiu de verdade, aumentar a concorrência da função. O lote de 10 com janela de 1 s já agrupa.
3. Nada se perde enquanto isso: a mensagem fica na fila por 4 dias.

## A ponte parou

- **Sintoma:** nenhuma mensagem nova na fila, e a org continua mudando.
- **O que fazer:**
  1. Religar a ponte. Ela continua do último `replayId` confirmado, gravado em `.estado/replay.json`.
  2. Se ela ficou parada **mais de 72 h**, o Salesforce já descartou os eventos. Nesse caso, tirar uma foto nova antes de religar com `-1`:
     ```bash
     python -c "from eventos import foto; foto.carregar(foto.ler_org())"
     ```
     A foto respeita a versão por campo e não desfaz nada mais novo.
- **Sessão expirada** (a ponte sai com código 2): renovar o login do `sf` CLI e religar.

## Evento de lacuna (`GAP_*`) no estado

O Salesforce avisa que perdeu o detalhe de algumas mudanças (por exemplo, numa carga em massa). A oportunidade fica com `precisa_foto = true`.

Tirar foto só dessas oportunidades:

```bash
python -c "from eventos import foto; foto.carregar(foto.ler_org(where=\"WHERE Id IN ('006...')\"))"
```
