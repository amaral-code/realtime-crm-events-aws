// Ponte Salesforce CDC -> EventBridge.
// Garantia: pelo menos uma vez. O replayId só é gravado depois que o EventBridge confirma o lote;
// se a ponte cair, recomeça do último confirmado e o consumidor descarta o que vier repetido.
const fs = require('fs');
const path = require('path');
const { Org } = require('@salesforce/core');
const { StreamingExtension } = require('@jsforce/jsforce-node/lib/api/streaming');
const { EventBridgeClient, PutEventsCommand } = require('@aws-sdk/client-eventbridge');
const { paraEntrada } = require('./envelope');

const CANAL = process.env.CANAL || '/data/OpportunityChangeEvent';
const ALIAS = process.env.SF_ALIAS || 'novatech';
const BARRAMENTO = process.env.BARRAMENTO || 'novatech-crm';
const PASTA = process.env.ESTADO_DIR || path.join(__dirname, '..', '.estado');
const MARCA = path.join(PASTA, 'replay.json');
const LOTE = 10; // limite do PutEvents
const ESPERA_MS = 200;

const log = (o) => console.log(JSON.stringify({ t: Date.now(), ...o }));
const eventbridge = new EventBridgeClient({ region: process.env.AWS_REGION || 'us-east-1' });

function lerMarca() {
  if (process.env.REPLAY_INICIAL) return Number(process.env.REPLAY_INICIAL);
  try { return JSON.parse(fs.readFileSync(MARCA, 'utf8')).replay_id; } catch { return -1; } // -1: só o que vier depois
}

function gravarMarca(replayId) {
  fs.mkdirSync(PASTA, { recursive: true });
  const tmp = MARCA + '.tmp';
  fs.writeFileSync(tmp, JSON.stringify({ replay_id: replayId, gravado_em: new Date().toISOString() }));
  fs.renameSync(tmp, MARCA); // troca atômica: queda no meio não deixa marca pela metade
}

let fila = [];
let enviando = false;
let paradaPedida = false;

async function publicar(lote) {
  let pendentes = lote;
  for (let tentativa = 0; pendentes.length; tentativa++) {
    try {
      const r = await eventbridge.send(new PutEventsCommand({ Entries: pendentes.map((p) => p.entrada) }));
      pendentes = pendentes.filter((_, i) => r.Entries[i].ErrorCode);
      if (pendentes.length) log({ nivel: 'aviso', falharam: pendentes.length, motivo: r.Entries.find((e) => e.ErrorCode).ErrorCode });
    } catch (e) {
      log({ nivel: 'aviso', erro: e.name, tentativa });
    }
    if (pendentes.length) await new Promise((ok) => setTimeout(ok, Math.min(30000, 200 * 2 ** tentativa)));
  }
}

async function esvaziar() {
  if (enviando || !fila.length) return;
  enviando = true;
  try {
    while (fila.length) {
      const lote = fila.splice(0, LOTE);
      await publicar(lote);
      const agora = Date.now();
      for (const p of lote) log({ evento: p.replayId, commit_ms: p.commitMs, recebido_ms: p.recebidoMs, publicado_ms: agora });
      gravarMarca(lote[lote.length - 1].replayId);
    }
  } finally {
    enviando = false;
  }
}

async function principal() {
  const org = await Org.create({ aliasOrUsername: ALIAS });
  const conn = org.getConnection();
  await conn.refreshAuth();
  const desde = lerMarca();
  const cliente = conn.streaming.createClient([
    new StreamingExtension.Replay(CANAL, desde),
    new StreamingExtension.AuthFailure(() => { log({ nivel: 'erro', motivo: 'sessão expirada' }); process.exit(2); }),
  ]);
  cliente.subscribe(CANAL, (m) => {
    if (paradaPedida) return;
    if (process.env.GRAVAR_AMOSTRA && !fs.existsSync(process.env.GRAVAR_AMOSTRA)) fs.writeFileSync(process.env.GRAVAR_AMOSTRA, JSON.stringify(m, null, 2));
    fila.push({ entrada: paraEntrada(m, BARRAMENTO), replayId: m.event.replayId, commitMs: m.payload.ChangeEventHeader.commitTimestamp, recebidoMs: Date.now() });
  });
  setInterval(() => esvaziar().catch((e) => log({ nivel: 'erro', erro: e.message })), ESPERA_MS);
  log({ nivel: 'info', pronto: true, canal: CANAL, desde });
}

async function parar() {
  paradaPedida = true;
  while (enviando || fila.length) { await esvaziar(); await new Promise((ok) => setTimeout(ok, 50)); }
  log({ nivel: 'info', parou: true });
  process.exit(0);
}
process.on('SIGTERM', parar);
process.on('SIGINT', parar);

principal().catch((e) => { log({ nivel: 'erro', erro: e.message }); process.exit(1); });
