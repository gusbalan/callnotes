/* ManageEngine CallNotes — app web (Catalyst Web Client Hosting). */
(function () {
  'use strict';

  const API = '/server/callnotes_api';
  const APP_VERSION = '0.1.0';
  const AGENT_DOWNLOAD_URL = 'https://github.com/gusbalan/callnotes/releases/tag/me-callnotes-agent-v0.1.0';
  const POLL_MS = 15000;   // cada consulta conta na cota de leituras do Datastore
  const LIVE = new Set(['recording', 'transcribing', 'analyzing', 'uploaded']);
  const SIDE_ORDER = ['ManageEngine', 'Parceiro', 'Cliente', 'Outro'];
  const REL_ORDER = [
    ['itens_de_acao', 'acao', 'Itens de ação'],
    ['dores', 'dor', 'Dores mencionadas'],
    ['insights', 'insight', 'Insights'],
    ['proximos_passos', 'proximo_passo', 'Próximos passos'],
    ['decisoes', 'decisao', 'Decisões'],
    ['riscos_objecoes', 'risco', 'Riscos e objeções'],
    ['perguntas_em_aberto', 'pergunta', 'Perguntas em aberto'],
  ];
  const MONTHS = ['janeiro', 'fevereiro', 'março', 'abril', 'maio', 'junho', 'julho', 'agosto',
                  'setembro', 'outubro', 'novembro', 'dezembro'];

  const $ = (id) => document.getElementById(id);
  const state = { user: null, list: [], selected: null, detail: null, tab: 'relevancia', recorder: null,
                  recordingConv: null, pollTimer: null, txQuery: '' };

  // ------------------------------------------------------------------ utilidades
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }
  function fmtTs(sec) {
    const s = Math.floor(sec || 0);
    const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
    return (h ? `${h}:${String(m).padStart(2, '0')}` : `${m}`) + `:${String(r).padStart(2, '0')}`;
  }
  function parseDate(v) {
    if (!v) return null;
    const d = new Date(String(v).replace(' ', 'T'));
    return Number.isNaN(d.getTime()) ? null : d;
  }
  function fmtDateTime(d) {
    return d ? `${d.getDate()} de ${MONTHS[d.getMonth()]}, ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}` : '';
  }
  function fmtDuration(sec) {
    sec = Number(sec || 0);
    if (!sec) return '';
    const m = Math.round(sec / 60);
    return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${m % 60} min`;
  }
  function statusKind(s) {
    if (s === 'recording') return 'recording';
    if (s === 'ready') return 'ready';
    if (s === 'error') return 'error';
    return 'processing';
  }
  const STATUS_LABEL = { recording: 'Gravando', uploaded: 'Na fila', transcribing: 'Transcrevendo',
                         analyzing: 'Analisando', ready: 'Pronta', error: 'Erro' };
  function initials(name) {
    return String(name || '?').split(/\s+/).filter(Boolean).slice(0, 2).map((p) => p[0].toUpperCase()).join('');
  }
  function cookie(name) {
    const m = document.cookie.match(new RegExp('(?:^|; )' + name + '=([^;]*)'));
    return m ? decodeURIComponent(m[1]) : '';
  }

  function toast(msg, isError) {
    const t = $('toast');
    t.textContent = msg;
    t.classList.toggle('error', Boolean(isError));
    t.hidden = false;
    clearTimeout(toast.timer);
    toast.timer = setTimeout(() => { t.hidden = true; }, isError ? 7000 : 3500);
  }

  // ------------------------------------------------------------------ API
  async function api(path, { method = 'GET', body, raw, headers = {} } = {}) {
    const h = { ...headers };
    if (method !== 'GET') {
      const csrf = cookie('ZD_CSRPARAM');
      if (csrf) h['X-ZCSRF-TOKEN'] = `zd_csrparam=${csrf}`;
    }
    let payload;
    if (raw !== undefined) { payload = raw; h['Content-Type'] = 'audio/wav'; }
    else if (body !== undefined) { payload = JSON.stringify(body); h['Content-Type'] = 'application/json'; }
    const resp = await fetch(API + path, { method, headers: h, body: payload, credentials: 'include' });
    if (resp.status === 401) { goLogin(); throw new Error('Sessão expirada'); }
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      const e = new Error((data.error && data.error.message) || `Erro ${resp.status}`);
      e.requestId = data.error && data.error.request_id;
      e.status = resp.status;
      throw e;
    }
    return data;
  }

  function goLogin() {
    const back = encodeURIComponent(location.pathname + location.search);
    location.href = `/__catalyst/auth/login?redirect=${back}`;
  }

  /** Registra no bucket "logs-callnotes" (pasta do usuário/conversa) erros vistos no navegador. */
  function reportError(event, err, details) {
    const payload = {
      component: 'web', event, level: 'error', conversation_id: (details && details.conversation_id) || state.selected || null,
      message: err && err.message ? err.message : String(err),
      details: { ...(details || {}), stack: err && err.stack, request_id: err && err.requestId },
      client: { app_version: APP_VERSION, user_agent: navigator.userAgent, url: location.href, language: navigator.language },
    };
    api('/logs', { method: 'POST', body: payload }).catch(() => {});
  }
  window.addEventListener('error', (e) => reportError('js_error', e.error || e.message));
  window.addEventListener('unhandledrejection', (e) => reportError('js_promise', e.reason));

  // ------------------------------------------------------------------ lista
  function groupLabel(d) {
    if (!d) return 'Sem data';
    const today = new Date(); today.setHours(0, 0, 0, 0);
    const day = new Date(d); day.setHours(0, 0, 0, 0);
    const diff = Math.round((today - day) / 86400000);
    if (diff === 0) return 'Hoje';
    if (diff === 1) return 'Ontem';
    if (diff < 7) return 'Últimos 7 dias';
    if (d.getFullYear() === today.getFullYear() && d.getMonth() === today.getMonth()) return 'Este mês';
    return `${MONTHS[d.getMonth()][0].toUpperCase()}${MONTHS[d.getMonth()].slice(1)} de ${d.getFullYear()}`;
  }

  function matches(c, q) {
    if (!q) return true;
    const d = parseDate(c.started_at);
    const hay = [c.title, c.platform, c.summary, d && `${d.getDate()}/${d.getMonth() + 1}/${d.getFullYear()}`]
      .join(' ').toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '');
    return q.toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '').split(/\s+/).every((t) => hay.includes(t));
  }

  function renderList() {
    const q = $('search').value.trim();
    const items = state.list.filter((c) => matches(c, q));
    const nav = $('convList');
    if (!items.length) {
      nav.innerHTML = `<p class="list-empty">${state.list.length ? 'Nenhuma conversa encontrada.' : 'As conversas gravadas aparecem aqui.'}</p>`;
      return;
    }
    let html = '', last = null;
    for (const c of items) {
      const d = parseDate(c.started_at);
      const label = groupLabel(d);
      if (label !== last) { html += `<p class="group-label">${esc(label)}</p>`; last = label; }
      const sub = [d ? `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}` : '',
                   c.platform, fmtDuration(c.duration_sec)].filter(Boolean).join(', ');
      html += `<button class="conv" type="button" data-id="${esc(c.id)}" aria-current="${c.id === state.selected}">
        <span class="conv-name">${esc(c.title || 'Conversa sem título')}</span>
        <span class="conv-sub"><span class="dot ${statusKind(c.status)}" title="${esc(STATUS_LABEL[c.status] || c.status)}"></span>${esc(sub)}</span>
      </button>`;
    }
    nav.innerHTML = html;
  }

  async function loadList() {
    const data = await api('/conversations');
    state.list = data.conversations || [];
    renderList();
  }

  // ------------------------------------------------------------------ detalhe
  function speakerName(seg, idx, analysis) {
    if (seg.channel === 'mic') return { name: (analysis && analysis.usuario_rotulo) || userLabel(), side: 'ManageEngine' };
    const mapped = analysis && analysis.falantes && analysis.falantes[String(idx)];
    if (mapped) {
      const p = (analysis.partes || []).find((x) => x.nome === mapped);
      return { name: mapped, side: p ? p.lado : 'Outro' };
    }
    return { name: seg.channel === 'system' ? 'Participantes' : 'Áudio', side: 'Outro' };
  }
  function userLabel() {
    return (state.user && (state.user.name || (state.user.email || '').split('@')[0])) || 'Você';
  }

  function renderHeader() {
    const { conversation: c, analysis } = state.detail;
    $('convTitle').textContent = c.title || (analysis && analysis.titulo) || 'Conversa sem título';
    const kind = statusKind(c.status);
    const st = $('convStatus');
    st.className = `status ${kind}`;
    st.textContent = STATUS_LABEL[c.status] || c.status;
    const d = parseDate(c.started_at);
    const meta = [['Início', fmtDateTime(d)], ['Plataforma', c.platform], ['Duração', fmtDuration(c.duration_sec)],
                  ['Participantes', c.participants_count ? String(c.participants_count) : '']]
      .filter(([, v]) => v).map(([k, v]) => `<div><dt>${k}</dt><dd>${esc(v)}</dd></div>`).join('');
    $('convMeta').innerHTML = meta;
    const busy = LIVE.has(c.status);
    $('progress').hidden = !busy;
    $('progressText').textContent = c.stage || STATUS_LABEL[c.status] || '';
    $('reprocessBtn').hidden = busy && c.status !== 'error';
    $('reprocessBtn').disabled = c.status === 'recording';
  }

  function renderRelevance() {
    const el = $('panel-relevancia');
    const { conversation: c, analysis: a } = state.detail;
    if (!a) {
      el.innerHTML = c.status === 'error'
        ? `<div class="error-box">${esc(c.error || 'O processamento falhou.')} Use “Reprocessar” para tentar de novo.</div>`
        : `<p class="waiting">${c.status === 'recording'
            ? 'A transcrição aparece na aba “Transcrição full” enquanto a call acontece. Os tópicos de relevância ficam prontos alguns minutos depois que a gravação terminar.'
            : 'A IA está analisando a conversa. Esta página atualiza sozinha.'}</p>`;
      return;
    }
    const rel = a.relevancia || {};
    let html = `<p class="overview">${esc(a.visao_geral || '')}</p><div class="rel-grid">`;
    for (const [key, kind, label] of REL_ORDER) {
      const items = rel[key] || [];
      html += `<section class="rel-group kind-${kind}"><h2><span class="swatch"></span>${label}<span class="count">${items.length}</span></h2>`;
      if (!items.length) html += '<p class="rel-none">Nada identificado.</p>';
      else {
        html += '<ul>' + items.map((it) => {
          const who = [it.responsavel && `<b>${esc(it.responsavel)}</b>`, it.prazo && `prazo: ${esc(it.prazo)}`].filter(Boolean).join(', ');
          return `<li class="rel-item kind-${kind}"><p>${esc(it.descricao)}</p>
            ${who ? `<div class="who">${who}</div>` : ''}
            ${it.topico ? `<div class="from">em ${esc(it.topico)}</div>` : ''}</li>`;
        }).join('') + '</ul>';
      }
      html += '</section>';
    }
    html += '</div>';

    const topics = a.topicos || [];
    if (topics.length) {
      html += `<section class="subjects"><h2>Assuntos da conversa</h2>
        <p>Cada assunto com os pontos discutidos, classificados por tipo.</p>`;
      for (const t of topics) {
        html += `<article class="subject"><div class="subject-head"><h3>${esc(t.titulo)}</h3>
          ${t.inicio ? `<time data-jump="${esc(t.inicio)}" title="Ver na transcrição">${esc(t.inicio)}</time>` : ''}</div>
          ${t.resumo ? `<p>${esc(t.resumo)}</p>` : ''}<ul>` +
          (t.pontos || []).map((p) => `<li class="kind-${esc(p.tipo)}"><span class="tag"><span class="swatch"></span>${esc(p.tipo_label || p.tipo)}</span>
            <span>${esc(p.descricao)}${p.responsavel ? ` — <b>${esc(p.responsavel)}</b>` : ''}${p.prazo ? `, prazo: ${esc(p.prazo)}` : ''}</span></li>`).join('') +
          '</ul></article>';
      }
      html += '</section>';
    }
    if ((a.assuntos_descartados || []).length) {
      html += `<p class="discarded">Conversas paralelas que a IA deixou de fora: ${a.assuntos_descartados.map(esc).join('; ')}.</p>`;
    }
    el.innerHTML = html;
  }

  function highlight(text, q) {
    const safe = esc(text);
    if (!q) return safe;
    const re = new RegExp(`(${q.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')})`, 'gi');
    return safe.replace(re, '<mark>$1</mark>');
  }

  function renderTranscript() {
    const el = $('panel-transcricao');
    const { conversation: c, segments, analysis } = state.detail;
    const q = state.txQuery.trim();
    const rows = (segments || []).map((s, i) => ({ s, i })).filter(({ s }) => !q || s.text.toLowerCase().includes(q.toLowerCase()));
    let html = `<div class="tx-tools"><input id="txSearch" type="search" placeholder="Buscar na transcrição" value="${esc(state.txQuery)}">
      <button class="btn btn-small btn-ghost" id="copyTx" type="button">Copiar transcrição</button></div>`;
    if (!segments || !segments.length) {
      html += `<p class="waiting">${c.status === 'recording' ? 'Os primeiros trechos aparecem cerca de um minuto depois do início da gravação.' : 'Nenhuma fala transcrita ainda.'}</p>`;
    } else {
      html += '<div class="tx">' + rows.map(({ s, i }) => {
        const who = speakerName(s, i, analysis);
        return `<div class="tx-row side-${esc(who.side)}" id="t-${Math.floor(s.start)}"><time>${fmtTs(s.start)}</time>
          <div><span class="tx-who">${esc(who.name)}</span><p>${highlight(s.text, q)}</p></div></div>`;
      }).join('') + '</div>';
      if (q && !rows.length) html += '<p class="waiting">Nenhum trecho com esse termo.</p>';
    }
    if (c.status === 'recording') html += '<p class="tx-live"><span class="rec-dot"></span>Transcrevendo ao vivo</p>';
    el.innerHTML = html;
    const input = $('txSearch');
    input.addEventListener('input', () => {
      state.txQuery = input.value;
      const pos = input.selectionStart;
      renderTranscript();
      const again = $('txSearch'); again.focus(); again.setSelectionRange(pos, pos);
    });
    $('copyTx').addEventListener('click', () => {
      const text = (segments || []).map((s, i) => `[${fmtTs(s.start)}] ${speakerName(s, i, analysis).name}: ${s.text}`).join('\n');
      navigator.clipboard.writeText(text).then(() => toast('Transcrição copiada'));
    });
  }

  function renderParties() {
    const el = $('panel-partes');
    const { analysis: a } = state.detail;
    if (!a) { el.innerHTML = '<p class="waiting">A IA identifica as partes envolvidas quando a análise termina.</p>'; return; }
    const parties = (a.partes || []).slice().sort((x, y) => SIDE_ORDER.indexOf(x.lado) - SIDE_ORDER.indexOf(y.lado));
    if (!parties.length) { el.innerHTML = '<p class="waiting">Nenhum participante foi identificado pelo nome nesta conversa.</p>'; return; }
    const sides = SIDE_ORDER.filter((s) => parties.some((p) => p.lado === s));
    let html = '<div class="legend">' + sides.map((s) => `<span class="side-${s}"><i></i>${s}</span>`).join('') + '</div><div class="parties">';
    for (const p of parties) {
      const role = [p.papel, p.empresa].filter(Boolean).join(', ');
      html += `<article class="party side-${esc(p.lado)}">
        <div class="party-head"><span class="avatar" aria-hidden="true">${esc(initials(p.nome))}</span>
          <div><h3>${esc(p.nome)}${p.e_usuario ? ' (você)' : ''}</h3>
          ${role ? `<div class="role">${esc(role)}</div>` : ''}<span class="side-badge">${esc(p.lado)}</span></div></div>
        ${(p.interesses || []).length ? `<h4>O que buscou na call</h4><ul>${p.interesses.map((x) => `<li>${esc(x)}</li>`).join('')}</ul>` : ''}
        ${(p.contribuicoes || []).length ? `<h4>Principais falas e compromissos</h4><ul>${p.contribuicoes.map((x) => `<li>${esc(x)}</li>`).join('')}</ul>` : ''}
        ${p.evidencia ? `<p class="evidence">Identificado por: ${esc(p.evidencia)}</p>` : ''}
      </article>`;
    }
    el.innerHTML = html + '</div>';
  }

  function renderDetail() {
    if (!state.detail) return;
    $('emptyState').hidden = true;
    $('detail').hidden = false;
    renderHeader();
    renderRelevance();
    renderTranscript();
    renderParties();
  }

  async function openConversation(id, { quiet } = {}) {
    state.selected = id;
    renderList();
    closeNav();
    try {
      const data = await api(`/conversations/${encodeURIComponent(id)}`);
      if (state.selected !== id) return;
      state.detail = data;
      if (!quiet) {
        state.txQuery = '';
        history.replaceState(null, '', `#${id}`);
        selectTab(data.analysis ? 'relevancia' : 'transcricao');   // em gravação: transcrição ao vivo
      }
      renderDetail();
      const idx = state.list.findIndex((c) => c.id === id);
      if (idx >= 0) { state.list[idx] = data.conversation; renderList(); }
    } catch (err) {
      if (!quiet) toast(err.message, true);
    }
    schedulePoll();
  }

  function showEmpty() {
    state.selected = null; state.detail = null;
    $('detail').hidden = true;
    $('emptyState').hidden = false;
    renderList();
  }

  function schedulePoll() {
    clearTimeout(state.pollTimer);
    const live = state.detail && LIVE.has(state.detail.conversation.status);
    const anyLive = state.list.some((c) => LIVE.has(c.status));
    if (!live && !anyLive) return;
    state.pollTimer = setTimeout(async () => {
      if (state.selected) {
        // só a conversa aberta é consultada; ela mesma atualiza o item na lista
        await openConversation(state.selected, { quiet: true });
      } else {
        try { await loadList(); } catch (_) { /* tenta de novo no próximo ciclo */ }
        schedulePoll();
      }
    }, POLL_MS);
  }

  // ------------------------------------------------------------------ abas
  function selectTab(name) {
    state.tab = name;
    for (const t of ['relevancia', 'transcricao', 'partes']) {
      $(`tab-${t}`).setAttribute('aria-selected', String(t === name));
      $(`tab-${t}`).tabIndex = t === name ? 0 : -1;
      $(`panel-${t}`).hidden = t !== name;
    }
  }

  // ------------------------------------------------------------------ ações
  function startRename() {
    const h = $('convTitle');
    if (!state.detail || h.isContentEditable) return;
    const before = h.textContent;
    h.contentEditable = 'true'; h.focus();
    document.getSelection().selectAllChildren(h);
    const finish = async (save) => {
      h.contentEditable = 'false';
      h.removeEventListener('keydown', onKey); h.removeEventListener('blur', onBlur);
      const title = h.textContent.trim();
      if (!save || !title || title === before) { h.textContent = before; return; }
      try {
        await api(`/conversations/${state.selected}`, { method: 'PATCH', body: { title } });
        state.detail.conversation.title = title;
        const c = state.list.find((x) => x.id === state.selected); if (c) c.title = title;
        renderList(); toast('Título salvo');
      } catch (err) { h.textContent = before; toast(err.message, true); }
    };
    const onKey = (e) => { if (e.key === 'Enter') { e.preventDefault(); finish(true); } if (e.key === 'Escape') finish(false); };
    const onBlur = () => finish(true);
    h.addEventListener('keydown', onKey); h.addEventListener('blur', onBlur);
  }

  async function deleteConversation() {
    const c = state.detail && state.detail.conversation;
    if (!c || !confirm(`Excluir “${c.title || 'esta conversa'}”? A transcrição e a análise serão apagadas.`)) return;
    try {
      await api(`/conversations/${c.id}`, { method: 'DELETE' });
      state.list = state.list.filter((x) => x.id !== c.id);
      toast('Conversa excluída');
      if (state.list.length) openConversation(state.list[0].id); else showEmpty();
    } catch (err) { toast(err.message, true); }
  }

  async function reprocess() {
    try {
      await api(`/conversations/${state.selected}/reprocess`, { method: 'POST', body: {} });
      toast('Reprocessamento iniciado');
      openConversation(state.selected, { quiet: true });
    } catch (err) { toast(err.message, true); }
  }

  // --- chaves do agente
  async function openAgentModal() {
    $('agentDownload').href = AGENT_DOWNLOAD_URL;
    $('keyReveal').hidden = true;
    $('agentModal').showModal();
    await refreshKeys();
  }
  async function refreshKeys() {
    try {
      const { keys } = await api('/agent-keys');
      $('keyList').innerHTML = keys.length ? keys.map((k) => `<li><span>${esc(k.label || 'Agente')}
        <small>${k.last_used ? `usado em ${esc(fmtDateTime(parseDate(k.last_used)))}` : 'ainda não usado'}</small></span>
        <button class="btn btn-small btn-danger-ghost" data-revoke="${esc(k.id)}" type="button">Revogar</button></li>`).join('')
        : '<li><small>Nenhum agente conectado.</small></li>';
    } catch (err) { toast(err.message, true); }
  }
  async function createKey() {
    try {
      const { key } = await api('/agent-keys', { method: 'POST', body: { label: $('keyLabel').value.trim() } });
      $('keyValue').textContent = key;
      $('keyReveal').hidden = false;
      $('keyLabel').value = '';
      refreshKeys();
    } catch (err) { toast(err.message, true); }
  }

  // --- gravação pelo navegador
  async function startBrowserRecording(title) {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getDisplayMedia) {
      toast('Este navegador não grava áudio de tela. Use o Chrome ou o Edge, ou o agente do Windows.', true);
      return;
    }
    let conv;
    try {
      conv = (await api('/conversations', { method: 'POST', body: { title, platform: 'Navegador', client: 'web', client_version: APP_VERSION } })).conversation;
    } catch (err) { toast(err.message, true); return; }
    const rec = new window.CallNotesRecorder({
      upload: (seq, channel, blob, expect) => api(`/conversations/${conv.id}/chunks/${seq}?channel=${channel}&expect=${expect.join(',')}`,
        { method: 'PUT', raw: blob }),
      onState: (s) => { if (s.ended) stopBrowserRecording(); },
      onError: (err, ctx) => { reportError('browser_recording', err, { ...ctx, conversation_id: conv.id }); if (ctx.step === 'microfone') toast('Microfone indisponível: gravando só o áudio da reunião.', true); },
    });
    try {
      await rec.start();
    } catch (err) {
      reportError('browser_recording_start', err, { conversation_id: conv.id });
      toast(err.name === 'NotAllowedError' ? 'A gravação foi cancelada: o compartilhamento não foi permitido.' : err.message, true);
      api(`/conversations/${conv.id}/finish`, { method: 'POST', body: { chunks: 0 } }).catch(() => {});
      return;
    }
    state.recorder = rec; state.recordingConv = conv.id;
    setRecordingUi(true);
    state.list.unshift(conv);
    openConversation(conv.id);
    toast('Gravando. Clique em “Encerrar gravação” quando a call terminar.');
  }

  async function stopBrowserRecording() {
    const rec = state.recorder, convId = state.recordingConv;
    if (!rec) return;
    state.recorder = null; state.recordingConv = null;
    $('recordLabel').textContent = 'Enviando o final…';
    try {
      const r = await rec.stop();
      await api(`/conversations/${convId}/finish`, { method: 'POST', body: { chunks: r.chunks, duration_sec: r.durationSec, channels: r.channels } });
      if (r.failed) toast(`${r.failed} trecho(s) não foram enviados. A análise usa o restante.`, true);
      else toast('Gravação encerrada. A análise fica pronta em alguns minutos.');
    } catch (err) {
      reportError('browser_recording_stop', err, { conversation_id: convId });
      toast(err.message, true);
    }
    setRecordingUi(false);
    loadList().then(() => openConversation(convId, { quiet: true }));
  }

  function setRecordingUi(on) {
    $('recordBtn').classList.toggle('is-recording', on);
    $('recordLabel').textContent = on ? 'Encerrar gravação' : 'Gravar no navegador';
  }
  window.addEventListener('beforeunload', (e) => { if (state.recorder) { e.preventDefault(); e.returnValue = ''; } });

  // ------------------------------------------------------------------ navegação móvel
  function closeNav() { $('shell').classList.remove('nav-open'); $('menuBtn').setAttribute('aria-expanded', 'false'); }

  // ------------------------------------------------------------------ eventos
  function bind() {
    $('convList').addEventListener('click', (e) => { const b = e.target.closest('.conv'); if (b) openConversation(b.dataset.id); });
    $('search').addEventListener('input', renderList);
    for (const t of ['relevancia', 'transcricao', 'partes']) $(`tab-${t}`).addEventListener('click', () => selectTab(t));
    document.querySelector('.tabs').addEventListener('keydown', (e) => {
      const order = ['relevancia', 'transcricao', 'partes'];
      const i = order.indexOf(state.tab);
      if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
        const next = order[(i + (e.key === 'ArrowRight' ? 1 : order.length - 1)) % order.length];
        selectTab(next); $(`tab-${next}`).focus();
      }
    });
    $('panel-relevancia').addEventListener('click', (e) => {
      const t = e.target.closest('[data-jump]');
      if (!t) return;
      const [h, m, s] = t.dataset.jump.split(':').map(Number);
      const target = (h || 0) * 3600 + (m || 0) * 60 + (s || 0);
      selectTab('transcricao');
      const rows = [...document.querySelectorAll('.tx-row')];
      const row = rows.find((r) => Number(r.id.slice(2)) >= target) || rows[rows.length - 1];
      if (row) { row.scrollIntoView({ block: 'center' }); row.classList.add('flash'); setTimeout(() => row.classList.remove('flash'), 2000); }
    });
    $('convTitle').addEventListener('click', startRename);
    $('convTitle').addEventListener('keydown', (e) => { if (e.key === 'Enter' && !$('convTitle').isContentEditable) { e.preventDefault(); startRename(); } });
    $('deleteBtn').addEventListener('click', deleteConversation);
    $('reprocessBtn').addEventListener('click', reprocess);
    $('agentBtn').addEventListener('click', openAgentModal);
    $('emptyAgentBtn').addEventListener('click', openAgentModal);
    $('createKeyBtn').addEventListener('click', createKey);
    $('copyKeyBtn').addEventListener('click', () => navigator.clipboard.writeText($('keyValue').textContent).then(() => toast('Chave copiada')));
    $('keyList').addEventListener('click', async (e) => {
      const b = e.target.closest('[data-revoke]');
      if (!b || !confirm('Revogar esta chave? O agente desse computador para de enviar áudio.')) return;
      try { await api(`/agent-keys/${b.dataset.revoke}`, { method: 'DELETE' }); refreshKeys(); toast('Chave revogada'); }
      catch (err) { toast(err.message, true); }
    });
    const openRecord = () => { if (state.recorder) stopBrowserRecording(); else { $('recTitle').value = ''; $('recordModal').showModal(); } };
    $('recordBtn').addEventListener('click', openRecord);
    $('emptyRecordBtn').addEventListener('click', openRecord);
    $('recordModal').addEventListener('close', () => {
      if ($('recordModal').returnValue === 'start') startBrowserRecording($('recTitle').value.trim());
    });
    $('logoutBtn').addEventListener('click', logout);
    $('menuBtn').addEventListener('click', () => {
      const open = !$('shell').classList.contains('nav-open');
      $('shell').classList.toggle('nav-open', open); $('menuBtn').setAttribute('aria-expanded', String(open));
    });
    document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeNav(); });
  }

  function logout() {
    const done = () => { location.href = '/__catalyst/auth/login'; };
    const s = document.createElement('script');
    s.src = '/__catalyst/sdk/init.js';
    s.onload = () => {
      try { window.catalyst.auth.signOut(location.origin + '/app/index.html'); } catch (_) { done(); }
    };
    s.onerror = done;
    const sdk = document.createElement('script');
    sdk.src = 'https://static.zohocdn.com/catalyst/sdk/js/4.5.0/catalystWebSdk.js';
    sdk.onload = () => document.head.appendChild(s);
    sdk.onerror = done;
    document.head.appendChild(sdk);
  }

  // ------------------------------------------------------------------ início
  async function init() {
    bind();
    selectTab('relevancia');
    try {
      const me = await api('/me');
      state.user = me.user;
      $('appVersion').textContent = `v${String(me.version || APP_VERSION).replace(/\.0$/, '')}`;
      $('userBox').innerHTML = `<strong>${esc(me.user.name || me.user.email)}</strong>${esc(me.user.email || '')}`;
      await loadList();
    } catch (err) {
      if (err.message !== 'Sessão expirada') { toast(`Não foi possível carregar: ${err.message}`, true); reportError('init', err); }
      return;
    }
    const wanted = location.hash.slice(1);
    if (wanted && state.list.some((c) => c.id === wanted)) openConversation(wanted);
    else if (state.list.length) openConversation(state.list[0].id);
    else showEmpty();
  }

  document.addEventListener('DOMContentLoaded', init);
})();
