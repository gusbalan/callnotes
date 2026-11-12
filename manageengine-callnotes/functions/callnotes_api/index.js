'use strict';
/**
 * ManageEngine CallNotes — API (Catalyst Advanced I/O, Node.js)
 * Base: https://<dominio-do-projeto>/server/callnotes_api
 *
 * Autenticação:
 *  - Navegador: sessão do Catalyst (login hospedado do projeto).
 *  - Agente Windows: cabeçalho X-CallNotes-Agent-Key (chave criada no app web).
 *
 * Toda requisição grava um log no bucket Stratus "logs-callnotes", em
 * <usuario>/<conversa>/<data>/... (ver lib/logger.js).
 */
const express = require('express');
const catalyst = require('zcatalyst-sdk-node');
const { RequestLogger, writeExternalLog, APP_VERSION } = require('./lib/logger');
const store = require('./lib/store');
const { triggerWorker, pingWorker } = require('./lib/worker');

const app = express();
app.use(express.json({ limit: '2mb' }));

const MAX_CHUNK_BYTES = 12 * 1024 * 1024;   // 30 s de áudio 16 kHz mono ≈ 1 MB
const CHANNELS = new Set(['mic', 'system', 'mixed']);

class HttpError extends Error {
  constructor(status, code, message) { super(message); this.status = status; this.code = code; }
}

// ------------------------------------------------------------ infraestrutura
app.use((req, res, next) => {
  req.log = new RequestLogger({
    component: 'api', method: req.method, path: req.path,
    ip: req.headers['x-forwarded-for'] || req.ip, userAgent: req.headers['user-agent'],
  });
  res.setHeader('X-Request-Id', req.log.requestId);
  req.catalyst = catalyst.initialize(req, { scope: 'admin' });
  // O log é gravado ANTES de responder: depois da resposta o Catalyst pode
  // congelar a função e o log se perderia. Só eventos importantes e erros
  // geram arquivo (os blocos de áudio de 30 s não poluem a pasta).
  const sendJson = res.json.bind(res);
  res.json = (body) => {
    const status = res.statusCode;
    if (!(req.log.hasError || status >= 400 || req.log.important)) return sendJson(body);
    req.log.info(`HTTP ${status}`);
    req.log.flush(req.catalyst).finally(() => sendJson(body));
    return res;
  };
  next();
});

const wrap = (fn) => (req, res, next) => Promise.resolve(fn(req, res, next)).catch(next);

async function authenticate(req, { allowAgent = true } = {}) {
  const agentKey = req.headers['x-callnotes-agent-key'];
  if (agentKey && allowAgent) {
    const row = await store.findAgentKey(req.catalyst, agentKey);
    if (!row) throw new HttpError(401, 'INVALID_AGENT_KEY', 'Chave do agente inválida ou revogada.');
    req.user = { id: row.owner_id, email: row.owner_email, via: 'agent' };
  } else {
    let current;
    try {
      const userApp = catalyst.initialize(req, { scope: 'user' });
      current = await userApp.userManagement().getCurrentUser();
    } catch (err) {
      throw new HttpError(401, 'NOT_AUTHENTICATED', 'Faça login para continuar.');
    }
    if (!current || !current.user_id) throw new HttpError(401, 'NOT_AUTHENTICATED', 'Faça login para continuar.');
    req.user = {
      id: String(current.user_id), email: current.email_id,
      name: [current.first_name, current.last_name].filter(Boolean).join(' '), via: 'web',
    };
  }
  req.log.setUser(req.user);
  return req.user;
}

const auth = (opts) => wrap(async (req, _res, next) => { await authenticate(req, opts); next(); });

async function loadConv(req) {
  req.log.setConversation(req.params.id);
  const conv = await store.getConversation(req.catalyst, req.user.id, req.params.id);
  if (!conv) throw new HttpError(404, 'NOT_FOUND', 'Conversa não encontrada.');
  return conv;
}

function publicConv(c) {
  return {
    id: c.conv_id, title: c.title || null, platform: c.platform || null, status: c.status,
    stage: c.stage || null, started_at: c.started_at, duration_sec: Number(c.duration_sec || 0),
    chunks: Number(c.chunks || 0), summary: c.summary || null,
    participants_count: Number(c.participants_count || 0), error: c.error || null,
    created_time: c.CREATEDTIME, modified_time: c.MODIFIEDTIME,
  };
}

// ------------------------------------------------------------------ rotas
app.get('/health', (req, res) => res.json({ ok: true, app: 'ManageEngine CallNotes', version: APP_VERSION }));

app.get('/me', auth({ allowAgent: true }), (req, res) => {
  res.json({ user: req.user, version: APP_VERSION });
});

// --- chaves do agente (só pelo navegador)
app.get('/agent-keys', auth({ allowAgent: false }), wrap(async (req, res) => {
  const keys = await store.listAgentKeys(req.catalyst, req.user.id);
  res.json({ keys: keys.map((k) => ({ id: k.ROWID, label: k.label, last_used: k.last_used, created: k.CREATEDTIME })) });
}));

app.post('/agent-keys', auth({ allowAgent: false }), wrap(async (req, res) => {
  req.log.setEvent('agent_key_created');
  req.log.important = true;
  const { key, row } = await store.createAgentKey(req.catalyst, req.user, req.body && req.body.label);
  req.log.info('Chave de agente criada', { id: row.ROWID, label: row.label });
  res.status(201).json({ id: row.ROWID, key, label: row.label });
}));

app.delete('/agent-keys/:keyId', auth({ allowAgent: false }), wrap(async (req, res) => {
  req.log.setEvent('agent_key_revoked');
  req.log.important = true;
  const ok = await store.revokeAgentKey(req.catalyst, req.user.id, req.params.keyId);
  if (!ok) throw new HttpError(404, 'NOT_FOUND', 'Chave não encontrada.');
  res.json({ ok: true });
}));

// --- conversas
const PENDING = new Set(['transcribing', 'analyzing']);

app.get('/conversations', auth(), wrap(async (req, res) => {
  const list = await store.listConversations(req.catalyst, req.user.id);
  if (list.some((c) => PENDING.has(c.status))) await pingWorker();
  res.json({ conversations: list.map(publicConv) });
}));

app.post('/conversations', auth(), wrap(async (req, res) => {
  req.log.setEvent('conversation_created');
  req.log.important = true;
  const b = req.body || {};
  const row = await store.createConversation(req.catalyst, req.user, {
    title: b.title, platform: b.platform || (req.user.via === 'agent' ? 'Agente Windows' : 'Navegador'),
    startedAt: b.started_at ? new Date(b.started_at) : new Date(), appVersion: b.client_version || APP_VERSION,
  });
  req.log.setConversation(row.conv_id);
  req.log.info('Conversa criada', { platform: row.platform, source: req.user.via, client: b.client || null });
  res.status(201).json({ conversation: publicConv(row) });
}));

app.get('/conversations/:id', auth(), wrap(async (req, res) => {
  const conv = await loadConv(req);
  if (PENDING.has(conv.status)) await pingWorker();
  const [segments, analysis] = await Promise.all([
    store.loadTranscript(req.catalyst, conv), store.loadAnalysis(req.catalyst, conv),
  ]);
  res.json({ conversation: publicConv(conv), segments, analysis });
}));

app.patch('/conversations/:id', auth(), wrap(async (req, res) => {
  const conv = await loadConv(req);
  const title = String((req.body && req.body.title) || '').trim().slice(0, 250);
  if (!title) throw new HttpError(400, 'INVALID', 'Informe um título.');
  await store.updateConversation(req.catalyst, conv.ROWID, { title });
  res.json({ conversation: publicConv({ ...conv, title }) });
}));

app.delete('/conversations/:id', auth({ allowAgent: false }), wrap(async (req, res) => {
  req.log.setEvent('conversation_deleted');
  req.log.important = true;
  const conv = await loadConv(req);
  await store.deleteConversation(req.catalyst, conv);
  req.log.info('Conversa excluída (os logs são mantidos)');
  res.json({ ok: true });
}));

// --- áudio: blocos de ~30 s, um arquivo por canal
app.put('/conversations/:id/chunks/:seq',
  auth(),
  express.raw({ type: () => true, limit: MAX_CHUNK_BYTES }),
  wrap(async (req, res) => {
    req.log.setEvent('chunk');
    const conv = await loadConv(req);
    const seq = Number.parseInt(req.params.seq, 10);
    const channel = String(req.query.channel || 'mixed');
    if (!Number.isInteger(seq) || seq < 0 || seq > 99999) throw new HttpError(400, 'INVALID', 'Número do bloco inválido.');
    if (!CHANNELS.has(channel)) throw new HttpError(400, 'INVALID', 'Canal inválido (mic, system ou mixed).');
    if (!Buffer.isBuffer(req.body) || req.body.length < 44) throw new HttpError(400, 'INVALID', 'Áudio vazio.');
    if (req.body.slice(0, 4).toString() !== 'RIFF') throw new HttpError(415, 'INVALID_AUDIO', 'Envie WAV PCM 16 bits.');
    if (['ready', 'analyzing'].includes(conv.status)) throw new HttpError(409, 'CLOSED', 'A conversa já foi finalizada.');

    const key = await store.putAudio(req.catalyst, conv, seq, channel, req.body);
    // Só grava no Datastore quando algo muda de verdade (cada UPDATE conta na cota);
    // o total de blocos é gravado no /finish.
    if (conv.status === 'error' || (conv.status === 'recording' && conv.stage !== 'Transcrevendo ao vivo')) {
      await store.updateConversation(req.catalyst, conv.ROWID, { status: 'recording', stage: 'Transcrevendo ao vivo', error: null });
    }
    // O worker só transcreve quando os canais esperados do bloco chegaram
    const expect = String(req.query.expect || channel).split(',').filter((c) => CHANNELS.has(c));
    await triggerWorker(req, { action: 'chunk', conv, seq, channels: expect });
    res.status(202).json({ ok: true, key, seq, channel });
  }));

app.post('/conversations/:id/finish', auth(), wrap(async (req, res) => {
  req.log.setEvent('finish');
  req.log.important = true;
  const conv = await loadConv(req);
  const b = req.body || {};
  const total = Number.isInteger(b.chunks) ? b.chunks : Number(conv.chunks || 0);
  await store.updateConversation(req.catalyst, conv.ROWID, {
    status: total > 0 ? 'transcribing' : 'error', chunks: total,
    duration_sec: Math.round(Number(b.duration_sec || 0)),
    stage: total > 0 ? 'Finalizando a transcrição' : 'Nenhum áudio recebido',
    error: total > 0 ? null : 'Nenhum bloco de áudio foi enviado para esta conversa.',
  });
  req.log.info('Gravação encerrada', { chunks: total, duration_sec: b.duration_sec, channels: b.channels });
  if (total > 0) await triggerWorker(req, { action: 'finalize', conv: { ...conv, chunks: total } });
  res.json({ ok: true });
}));

app.post('/conversations/:id/reprocess', auth({ allowAgent: false }), wrap(async (req, res) => {
  req.log.setEvent('reprocess');
  req.log.important = true;
  const conv = await loadConv(req);
  await store.updateConversation(req.catalyst, conv.ROWID, { status: 'transcribing', stage: 'Reprocessando', error: null });
  await triggerWorker(req, { action: 'finalize', conv, force: true });
  res.json({ ok: true });
}));

// --- mantém o worker acordado e retoma processamentos perdidos (chamado pelo cron a cada minuto)
app.get('/keepalive', wrap(async (req, res) => {
  const pending = await store.listPending(req.catalyst);
  if (!pending.length) return res.json({ pending: 0 });
  const worker = await pingWorker(8000);
  let resumed = 0;
  // worker ocioso com conversa pendente = o job se perdeu (instância reiniciada): aciona de novo
  if (worker && !worker.current && !worker.queue) {
    req.log.important = true;
    req.log.setEvent('keepalive_resume');
    for (const conv of pending) {
      req.log.warn('Retomando processamento de conversa pendente', { conv_id: conv.conv_id, status: conv.status });
      if (await triggerWorker(req, { action: 'finalize', conv, force: false })) resumed += 1;
    }
  }
  res.json({ pending: pending.length, worker: worker ? 'ok' : 'sem resposta', resumed });
}));

// --- diagnóstico: mede a latência do LLM no worker (resultado nos logs do AppSail e do Stratus)
app.post('/diag/llm', auth(), wrap(async (req, res) => {
  req.log.setEvent('diag_llm');
  req.log.important = true;
  const ok = await triggerWorker(req, { action: 'diag_llm',
    conv: { conv_id: '_diag', owner_id: req.user.id, owner_email: req.user.email, chunks: 0 } });
  res.status(ok ? 202 : 502).json({ ok });
}));

// --- logs vindos do navegador e do agente
app.post('/logs', auth(), wrap(async (req, res) => {
  const b = req.body || {};
  const key = await writeExternalLog(req.catalyst, {
    user: req.user, convId: b.conversation_id, component: b.component || req.user.via,
    event: b.event, level: b.level, message: b.message, details: b.details, client: b.client,
  });
  res.status(201).json({ ok: true, key });
}));

// ------------------------------------------------------------ erros
app.use((req, res) => res.status(404).json({ error: { code: 'NOT_FOUND', message: 'Rota não encontrada.' } }));

// eslint-disable-next-line no-unused-vars
app.use((err, req, res, _next) => {
  const status = err.status || (err.type === 'entity.too.large' ? 413 : 500);
  const code = err.code || (status === 413 ? 'TOO_LARGE' : 'INTERNAL');
  if (status >= 500) req.log.error('Erro não tratado', err);
  else req.log.warn(err.message, { code });
  res.status(status).json({
    error: { code, message: status >= 500 ? 'Erro interno. Informe o código da requisição ao suporte.' : err.message,
             request_id: req.log.requestId },
  });
});

module.exports = app;
