'use strict';
/**
 * Aciona o worker de IA (AppSail "callnotes-worker").
 *
 * O worker roda a transcrição (Whisper) e a análise (LLM do QuickML) no próprio
 * Catalyst. Junto com o pedido vão os cabeçalhos de credencial que o Catalyst
 * injeta nesta função (x-zc-*), para o SDK do worker acessar Stratus, Datastore
 * e QuickML com o escopo do projeto; e um segredo compartilhado (WORKER_SECRET)
 * que impede chamadas de fora.
 */
const WORKER_URL = (process.env.WORKER_URL || '').replace(/\/+$/, '');
const WORKER_SECRET = process.env.WORKER_SECRET || '';
const TIMEOUT_MS = 10000;

// O gateway do AppSail descarta/reescreve cabeçalhos x-zc-* vindos de fora, então
// eles viajam com outro prefixo (x-cn-fwd-*) e o worker restaura os nomes originais.
const FORWARD_PREFIX = 'x-cn-fwd-';

function catalystHeaders(req) {
  const out = {};
  for (const [k, v] of Object.entries(req.headers)) {
    const key = k.toLowerCase();
    if (key.startsWith('x-zc-') && key !== 'x-zc-cookie' && typeof v === 'string') out[FORWARD_PREFIX + key.slice(5)] = v;
  }
  return out;
}

async function triggerWorker(req, { action, conv, seq, channels, force }) {
  const payload = {
    action, seq, channels, force: Boolean(force),
    conv_id: conv.conv_id, owner_id: String(conv.owner_id), owner_email: conv.owner_email || '',
    chunks: Number(conv.chunks || 0), request_id: req.log.requestId,
  };
  if (!WORKER_URL) {
    req.log.error('WORKER_URL não configurada: o processamento não foi acionado', payload);
    return false;
  }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);
  try {
    const resp = await fetch(`${WORKER_URL}/jobs`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Worker-Secret': WORKER_SECRET, ...catalystHeaders(req) },
      body: JSON.stringify(payload),
      signal: controller.signal,
    });
    if (!resp.ok) {
      req.log.error(`Worker respondeu HTTP ${resp.status}`, { payload, body: (await resp.text()).slice(0, 1000) });
      return false;
    }
    req.log.info(`Worker acionado (${action})`, { seq, channels });
    return true;
  } catch (err) {
    req.log.error('Falha ao acionar o worker', { payload, error: err });
    return false;
  } finally {
    clearTimeout(timer);
  }
}

module.exports = { triggerWorker, catalystHeaders, FORWARD_PREFIX };
