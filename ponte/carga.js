// node carga.js plano.json: aplica, uma por vez, as mudanças de etapa do plano na org e imprime cada uma.
// Plano: [{ "id": "006...", "etapa": "Negociação", "espera_ms": 1500 }]. Cada mudança é uma transação.
const fs = require('fs');
const { Org } = require('@salesforce/core');

(async () => {
  const plano = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
  const conn = (await Org.create({ aliasOrUsername: process.env.SF_ALIAS || 'novatech' })).getConnection();
  await conn.refreshAuth();
  for (const p of plano) {
    const enviado = Date.now();
    const r = await conn.sobject('Opportunity').update({ Id: p.id, StageName: p.etapa });
    console.log(JSON.stringify({ id: p.id, etapa: p.etapa, enviado_ms: enviado, resposta_ms: Date.now(), ok: r.success }));
    if (p.espera_ms) await new Promise((ok) => setTimeout(ok, p.espera_ms));
  }
})().catch((e) => { console.error(JSON.stringify({ erro: e.message })); process.exit(1); });
