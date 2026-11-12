'use strict';
/* Testes da API com um Catalyst simulado (node --test). */
const test = require('node:test');
const assert = require('node:assert');
const path = require('path');
const http = require('http');
const crypto = require('crypto');

const FN = path.resolve(__dirname, '../functions/callnotes_api');
const sdkPath = require.resolve('zcatalyst-sdk-node', { paths: [FN] });

// ---------------------------------------------------------------- Catalyst falso
const db = { Conversations: [], AgentKeys: [] };
const objects = {};            // "bucket/key" -> Buffer
let rowSeq = 1;
const KEY = 'mecn_test';
db.AgentKeys.push({ ROWID: 'k1', owner_id: 'u1', owner_email: 'gustavo@me.com',
  key_hash: crypto.createHash('sha256').update(KEY).digest('hex'), revoked: false });

function fakeApp() {
  return {
    zcql: () => ({
      executeZCQLQuery: async (sql) => {
        const table = /FROM (\w+)/.exec(sql)[1];
        const conds = [...sql.matchAll(/(\w+) = '([^']*)'/g)].map((m) => [m[1], m[2]]);
        return db[table].filter((r) => conds.every(([k, v]) => String(r[k]) === v)).map((r) => ({ [table]: r }));
      },
    }),
    datastore: () => ({
      table: (t) => ({
        insertRow: async (row) => { const r = { ROWID: String(rowSeq++), CREATEDTIME: 'now', ...row }; db[t].push(r); return r; },
        updateRow: async (row) => { const r = db[t].find((x) => x.ROWID === row.ROWID); Object.assign(r, row); return r; },
        deleteRow: async (id) => { db[t] = db[t].filter((x) => x.ROWID !== id); },
      }),
    }),
    stratus: () => ({
      bucket: (b) => ({
        putObject: async (key, body) => { objects[`${b}/${key}`] = Buffer.from(body); },
        getObject: async (key) => { if (!objects[`${b}/${key}`]) throw new Error('NO_SUCH_KEY not found'); return objects[`${b}/${key}`]; },
        listPagedObjects: async ({ prefix }) => ({ contents: Object.keys(objects).filter((k) => k.startsWith(`${b}/${prefix}`))
          .map((k) => ({ keyDetails: { key: k.slice(b.length + 1) } })) }),
        deletePath: async (p) => { for (const k of Object.keys(objects)) if (k.startsWith(`${b}/${p}`)) delete objects[k]; },
      }),
    }),
    userManagement: () => ({ getCurrentUser: async () => { throw new Error('sem sessão'); } }),
  };
}
require.cache[sdkPath] = { id: sdkPath, filename: sdkPath, loaded: true, exports: { initialize: () => fakeApp() } };

process.env.WORKER_URL = '';
const app = require(FN);
let server, base;

test.before(async () => {
  server = http.createServer(app).listen(0);
  base = `http://127.0.0.1:${server.address().port}`;
});
test.after(() => server.close());

const call = (method, p, { body, raw, key = KEY } = {}) => fetch(base + p, {
  method,
  headers: { ...(key ? { 'X-CallNotes-Agent-Key': key } : {}), ...(raw ? { 'Content-Type': 'audio/wav' } : body ? { 'Content-Type': 'application/json' } : {}) },
  body: raw || (body ? JSON.stringify(body) : undefined),
});

function wav(seconds = 1) {
  const n = 16000 * seconds; const b = Buffer.alloc(44 + n * 2);
  b.write('RIFF', 0); b.writeUInt32LE(36 + n * 2, 4); b.write('WAVEfmt ', 8); b.writeUInt32LE(16, 16);
  b.writeUInt16LE(1, 20); b.writeUInt16LE(1, 22); b.writeUInt32LE(16000, 24); b.writeUInt32LE(32000, 28);
  b.writeUInt16LE(2, 32); b.writeUInt16LE(16, 34); b.write('data', 36); b.writeUInt32LE(n * 2, 40);
  return b;
}

test('sem chave nem sessão: 401 e log gravado em logs/_anonimo', async () => {
  const r = await call('GET', '/conversations', { key: null });
  assert.equal(r.status, 401);
  assert.ok(Object.keys(objects).some((k) => /^logs-callnotes\/_anonimo\/_app\/\d{4}-\d{2}-\d{2}\/.+_api_request_.+\.json$/.test(k)));
});

test('chave revogada/errada é recusada', async () => {
  const r = await call('GET', '/me', { key: 'mecn_errada' });
  assert.equal(r.status, 401);
  assert.equal((await r.json()).error.code, 'INVALID_AGENT_KEY');
});

test('fluxo do agente: cria conversa, envia blocos, finaliza; logs por usuário/conversa', async () => {
  let r = await call('POST', '/conversations', { body: { platform: 'Microsoft Teams', client: 'agent' } });
  assert.equal(r.status, 201);
  const conv = (await r.json()).conversation;
  assert.equal(conv.status, 'recording');

  r = await call('PUT', `/conversations/${conv.id}/chunks/0?channel=mic&expect=mic,system`, { raw: wav() });
  assert.equal(r.status, 202);
  r = await call('PUT', `/conversations/${conv.id}/chunks/0?channel=system&expect=mic,system`, { raw: wav() });
  assert.equal(r.status, 202);
  assert.ok(objects[`callnotes-data/u1/${conv.id}/audio/00000_mic.wav`]);
  assert.ok(objects[`callnotes-data/u1/${conv.id}/audio/00000_system.wav`]);

  r = await call('PUT', `/conversations/${conv.id}/chunks/1?channel=xyz`, { raw: wav() });
  assert.equal(r.status, 400);
  r = await call('PUT', `/conversations/${conv.id}/chunks/1?channel=mic`, { raw: Buffer.from('nao e wav nao e wav nao e wav nao e wav nao e wav') });
  assert.equal(r.status, 415);

  r = await call('POST', `/conversations/${conv.id}/finish`, { body: { chunks: 1, duration_sec: 31 } });
  assert.equal(r.status, 200);
  const row = db.Conversations.find((c) => c.conv_id === conv.id);
  assert.equal(row.status, 'transcribing');
  assert.equal(row.duration_sec, 31);

  // log de finalização na pasta do usuário e da conversa; inclui o erro "WORKER_URL não configurada"
  const logKey = Object.keys(objects).find((k) => k.startsWith(`logs-callnotes/gustavo@me.com/${conv.id}/`) && k.includes('_api_finish_'));
  assert.ok(logKey, 'log de finish não encontrado');
  const doc = JSON.parse(objects[logKey].toString());
  assert.equal(doc.user.email, 'gustavo@me.com');
  assert.equal(doc.conversation_id, conv.id);
  assert.ok(doc.entries.some((e) => e.level === 'error' && /WORKER_URL/.test(e.message)));

  // transcrição + análise já gravadas pelo worker aparecem no GET
  objects[`callnotes-data/u1/${conv.id}/segments/00000.json`] = Buffer.from(JSON.stringify({ segments: [{ start: 2, end: 3, channel: 'mic', text: 'oi' }] }));
  objects[`callnotes-data/u1/${conv.id}/analysis.json`] = Buffer.from(JSON.stringify({ titulo: 'T' }));
  r = await call('GET', `/conversations/${conv.id}`);
  const full = await r.json();
  assert.equal(full.segments.length, 1);
  assert.equal(full.analysis.titulo, 'T');

  // o agente não pode excluir (só pelo navegador)
  r = await call('DELETE', `/conversations/${conv.id}`);
  assert.equal(r.status, 401);
});

test('logs enviados pelo agente vão para logs/<usuario>/<conversa>', async () => {
  const r = await call('POST', '/logs', { body: { component: 'agent', event: 'agent_recording_failed', level: 'error', message: 'sem loopback', conversation_id: 'abc', details: { traceback: 'x' } } });
  assert.equal(r.status, 201);
  const { key } = await r.json();
  assert.match(key, /^gustavo@me\.com\/abc\/\d{4}-\d{2}-\d{2}\/.+_agent_agent_recording_failed_.+\.json$/);
  assert.ok(objects[`logs-callnotes/${key}`]);
});

test('conversa de outro usuário não aparece', async () => {
  db.Conversations.push({ ROWID: '999', conv_id: 'alheia', owner_id: 'u2', status: 'ready' });
  const r = await call('GET', '/conversations/alheia');
  assert.equal(r.status, 404);
});
