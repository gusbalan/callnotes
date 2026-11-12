'use strict';
/**
 * Acesso a dados: Datastore (metadados) + Stratus (áudio, transcrição, análise).
 *
 * Stratus, bucket DATA_BUCKET:
 *   <owner_id>/<conv_id>/audio/<seq>_<mic|system>.wav   blocos de 30 s (apagados após transcrever)
 *   <owner_id>/<conv_id>/segments/<seq>.json            transcrição de cada bloco (worker)
 *   <owner_id>/<conv_id>/analysis.json                  análise final da IA (worker)
 */
const crypto = require('crypto');

const DATA_BUCKET = process.env.DATA_BUCKET || 'callnotes-data';
const T_CONV = 'Conversations';
const T_KEYS = 'AgentKeys';

const sha256 = (s) => crypto.createHash('sha256').update(String(s)).digest('hex');
const q = (s) => String(s).replace(/'/g, "''");

function catalystDate(d = new Date()) {
  // Datastore espera "YYYY-MM-DD HH:mm:ss" no fuso do projeto (America/Sao_Paulo)
  const parts = new Intl.DateTimeFormat('sv-SE', {
    timeZone: 'America/Sao_Paulo', year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
  }).format(new Date(d));
  return parts.replace('T', ' ');
}

function rows(result, table) {
  return (result || []).map((r) => r[table] || r);
}

async function zcql(app, query) {
  return app.zcql().executeZCQLQuery(query);
}

// ------------------------------------------------------------ conversas
async function listConversations(app, ownerId, { limit = 200 } = {}) {
  const res = await zcql(app, `SELECT * FROM ${T_CONV} WHERE owner_id = '${q(ownerId)}' ORDER BY started_at DESC LIMIT 0, ${Number(limit)}`);
  return rows(res, T_CONV);
}

async function listPending(app) {
  const res = await zcql(app, `SELECT * FROM ${T_CONV} WHERE status = 'transcribing' OR status = 'analyzing' LIMIT 0, 50`);
  return (res || []).map((r) => r[T_CONV] || r);
}

async function getConversation(app, ownerId, convId) {
  const res = await zcql(app, `SELECT * FROM ${T_CONV} WHERE conv_id = '${q(convId)}' AND owner_id = '${q(ownerId)}'`);
  return rows(res, T_CONV)[0] || null;
}

async function createConversation(app, owner, { title, platform, startedAt, appVersion }) {
  const convId = `${Date.now().toString(36)}-${crypto.randomBytes(4).toString('hex')}`;
  const row = await app.datastore().table(T_CONV).insertRow({
    conv_id: convId,
    owner_id: String(owner.id),
    owner_email: owner.email || '',
    title: (title || '').slice(0, 250) || null,
    platform: (platform || '').slice(0, 99) || null,
    status: 'recording',
    stage: 'Gravando',
    started_at: catalystDate(startedAt || new Date()),
    duration_sec: 0,
    chunks: 0,
    participants_count: 0,
    app_version: appVersion || null,
  });
  return row;
}

async function updateConversation(app, rowId, fields) {
  return app.datastore().table(T_CONV).updateRow({ ROWID: rowId, ...fields });
}

async function deleteConversation(app, conv) {
  await app.datastore().table(T_CONV).deleteRow(conv.ROWID);
  try {
    await app.stratus().bucket(DATA_BUCKET).deletePath(`${conv.owner_id}/${conv.conv_id}/`);
  } catch (err) {
    if (!/not.?found|NO_SUCH/i.test(String(err && err.message))) throw err;
  }
}

// ------------------------------------------------------------ Stratus
async function readStream(stream) {
  if (Buffer.isBuffer(stream)) return stream;
  if (typeof stream === 'string') return Buffer.from(stream);
  const chunks = [];
  for await (const c of stream) chunks.push(Buffer.isBuffer(c) ? c : Buffer.from(c));
  return Buffer.concat(chunks);
}

async function putAudio(app, conv, seq, channel, buffer) {
  const key = `${conv.owner_id}/${conv.conv_id}/audio/${String(seq).padStart(5, '0')}_${channel}.wav`;
  await app.stratus().bucket(DATA_BUCKET).putObject(key, buffer, { contentType: 'audio/wav', overwrite: 'true' });
  return key;
}

async function getJson(app, key) {
  try {
    const obj = await app.stratus().bucket(DATA_BUCKET).getObject(key);
    return JSON.parse((await readStream(obj)).toString('utf-8'));
  } catch (err) {
    const msg = String(err && (err.message || err.code));
    if (/not.?found|NO_SUCH|404|does not exist/i.test(msg)) return null;
    throw err;
  }
}

async function listKeys(app, prefix) {
  const keys = [];
  let token;
  do {
    const page = await app.stratus().bucket(DATA_BUCKET).listPagedObjects({ prefix, maxKeys: 1000, continuationToken: token });
    for (const o of (page && page.contents) || []) keys.push((o.keyDetails && o.keyDetails.key) || o.key);
    token = page && page.next_continuation_token;
  } while (token);
  return keys.filter(Boolean);
}

/** Junta os segmentos de todos os blocos já transcritos (ordem do tempo). */
async function loadTranscript(app, conv) {
  const keys = (await listKeys(app, `${conv.owner_id}/${conv.conv_id}/segments/`)).sort();
  const all = [];
  for (const key of keys) {
    const doc = await getJson(app, key);
    if (doc && Array.isArray(doc.segments)) all.push(...doc.segments);
  }
  all.sort((a, b) => a.start - b.start || a.end - b.end);
  return all;
}

async function loadAnalysis(app, conv) {
  return getJson(app, `${conv.owner_id}/${conv.conv_id}/analysis.json`);
}

// ------------------------------------------------------------ chaves do agente
async function createAgentKey(app, owner, label) {
  const key = `mecn_${crypto.randomBytes(24).toString('base64url')}`;
  const row = await app.datastore().table(T_KEYS).insertRow({
    owner_id: String(owner.id), owner_email: owner.email || '', key_hash: sha256(key),
    label: (label || 'Agente Windows').slice(0, 110), revoked: false,
  });
  return { key, row };
}

async function listAgentKeys(app, ownerId) {
  const res = await zcql(app, `SELECT ROWID, label, last_used, revoked, CREATEDTIME FROM ${T_KEYS} WHERE owner_id = '${q(ownerId)}'`);
  return rows(res, T_KEYS).filter((r) => String(r.revoked) !== 'true');
}

async function revokeAgentKey(app, ownerId, rowId) {
  const res = await zcql(app, `SELECT ROWID FROM ${T_KEYS} WHERE ROWID = '${q(rowId)}' AND owner_id = '${q(ownerId)}'`);
  if (!rows(res, T_KEYS).length) return false;
  await app.datastore().table(T_KEYS).updateRow({ ROWID: rowId, revoked: true });
  return true;
}

async function findAgentKey(app, plainKey) {
  const res = await zcql(app, `SELECT * FROM ${T_KEYS} WHERE key_hash = '${q(sha256(plainKey))}'`);
  const row = rows(res, T_KEYS)[0];
  if (!row || String(row.revoked) === 'true') return null;
  // "último uso" é gravado no máximo a cada 6 h: cada UPDATE conta na cota do Datastore
  const last = row.last_used ? Date.parse(String(row.last_used).replace(' ', 'T') + '-03:00') : 0;
  if (!last || Date.now() - last > 6 * 3600 * 1000) {
    app.datastore().table(T_KEYS).updateRow({ ROWID: row.ROWID, last_used: catalystDate() }).catch(() => {});
  }
  return row;
}

module.exports = {
  DATA_BUCKET, catalystDate, sha256,
  listConversations, listPending, getConversation, createConversation, updateConversation, deleteConversation,
  putAudio, getJson, listKeys, loadTranscript, loadAnalysis,
  createAgentKey, listAgentKeys, revokeAgentKey, findAgentKey,
};
