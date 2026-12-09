// Transforma a mensagem do CDC (CometD) no evento que vai para o EventBridge.
// O formato do campo detail é o contrato com o consumidor: esquema/evento-oportunidade.v1.json.
const VERSAO = 1;

function paraEntrada(mensagem, barramento) {
  const { ChangeEventHeader: cabecalho, ...valores } = mensagem.payload;
  return {
    EventBusName: barramento,
    Source: 'salesforce.cdc',
    DetailType: `${cabecalho.entityName}ChangeEvent`,
    Time: new Date(cabecalho.commitTimestamp),
    Detail: JSON.stringify({ versao: VERSAO, replay_id: mensagem.event.replayId, cabecalho, valores }),
  };
}

module.exports = { paraEntrada, VERSAO };

// node envelope.js < mensagem.json  -> imprime o detail (usado pelo teste de contrato em Python)
if (require.main === module) {
  let texto = '';
  process.stdin.on('data', (c) => (texto += c));
  process.stdin.on('end', () => process.stdout.write(paraEntrada(JSON.parse(texto), 'teste').Detail));
}
