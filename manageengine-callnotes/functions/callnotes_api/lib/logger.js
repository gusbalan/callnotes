'use strict';
/**
 * Logs por usuário e conversa no bucket Stratus "logs-callnotes" (raiz do Stratus do projeto).
 *
 *   logs/<usuario>/<conversa | _app>/<AAAA-MM-DD>/<hora>_<componente>_<evento>_<requestId>.json
 *
 * Cada requisição acumula suas entradas e grava um único objeto no fim
 * (Stratus não faz "append"). Erros são gravados mesmo se a resposta já saiu.
 */
const crypto = require('crypto');

const LOG_BUCKET = process.env.LOG_BUCKET || 'logs-callnotes';
const APP_VERSION = require('../package.json').version;

function safeSegment(value, fallback) {
  const s = String(value || '').trim().toLowerCase().replace(/[^a-z0-9@._-]+/g, '_').slice(0, 120);
  return s || fallback;
}

class RequestLogger {
  constructor({ component = 'api', requestId, method, path, ip, userAgent } = {}) {
    this.component = component;
    this.requestId = requestId || crypto.randomBytes(6).toString('hex');
    this.startedAt = new Date();
    this.context = { method, path, ip, userAgent, appVersion: APP_VERSION };
    this.user = null;          // { id, email }
    this.convId = null;
    this.entries = [];
    this.hasError = false;
    this.event = 'request';
  }

  setUser(user) { this.user = user ? { id: String(user.id), email: user.email || '' } : null; }
  setConversation(convId) { if (convId) this.convId = String(convId); }
  setEvent(event) { this.event = event; }

  _push(level, message, details) {
    const entry = { ts: new Date().toISOString(), level, message };
    if (details !== undefined) entry.details = serialize(details);
    this.entries.push(entry);
    if (level === 'error') this.hasError = true;
    const line = `[${this.requestId}] ${level.toUpperCase()} ${message}`;
    (level === 'error' ? console.error : console.log)(line, details ? JSON.stringify(entry.details).slice(0, 2000) : '');
  }

  info(message, details) { this._push('info', message, details); }
  warn(message, details) { this._push('warn', message, details); }
  error(message, details) { this._push('error', message, details); }

  objectKey() {
    const userSeg = safeSegment(this.user && (this.user.email || this.user.id), '_anonimo');
    const convSeg = safeSegment(this.convId, '_app');
    const day = this.startedAt.toISOString().slice(0, 10);
    const time = this.startedAt.toISOString().slice(11, 23).replace(/[:.]/g, '');
    return `${userSeg}/${convSeg}/${day}/${time}_${this.component}_${safeSegment(this.event, 'evento')}_${this.requestId}.json`;
  }

  document(extra = {}) {
    return {
      app: 'ManageEngine CallNotes',
      app_version: APP_VERSION,
      component: this.component,
      request_id: this.requestId,
      event: this.event,
      user: this.user,
      conversation_id: this.convId,
      started_at: this.startedAt.toISOString(),
      duration_ms: Date.now() - this.startedAt.getTime(),
      context: this.context,
      has_error: this.hasError,
      entries: this.entries,
      ...extra,
    };
  }

  /** Grava o log no Stratus. Nunca lança exceção (log não pode derrubar a API). */
  async flush(catalystApp, extra = {}) {
    if (!catalystApp || this.entries.length === 0) return;
    try {
      const body = Buffer.from(JSON.stringify(this.document(extra), null, 2), 'utf-8');
      await catalystApp.stratus().bucket(LOG_BUCKET).putObject(this.objectKey(), body,
        { contentType: 'application/json', overwrite: 'true' });
    } catch (err) {
      console.error(`[${this.requestId}] Falha ao gravar log no Stratus:`, err && err.message);
    }
  }
}

function serialize(value) {
  if (value instanceof Error) {
    return { name: value.name, message: value.message, code: value.code, stack: value.stack,
             status: value.statusCode || value.status };
  }
  if (value && typeof value === 'object') {
    const out = Array.isArray(value) ? [] : {};
    for (const [k, v] of Object.entries(value)) out[k] = v instanceof Error ? serialize(v) : v;
    return out;
  }
  return value;
}

/** Grava um log enviado por outro componente (agente Windows, navegador). */
async function writeExternalLog(catalystApp, { user, convId, component, event, level, message, details, client }) {
  const log = new RequestLogger({ component: safeSegment(component, 'cliente') });
  log.setUser(user);
  log.setConversation(convId);
  log.setEvent(event || 'evento');
  log._push(['info', 'warn', 'error'].includes(level) ? level : 'info', String(message || '').slice(0, 4000), details);
  await log.flush(catalystApp, { client: client || null });
  return log.objectKey();
}

module.exports = { RequestLogger, writeExternalLog, safeSegment, LOG_BUCKET, APP_VERSION };
