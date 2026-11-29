/* ManageEngine CallNotes — janela principal (app local, pywebview + WebView2).
   Adaptado do front-end da versão Catalyst: as chamadas HTTP viraram chamadas à API Python local. */
(function () {
  'use strict';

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
  const STEPS = ['Finalizando a transcrição', 'Carregando o modelo de IA', 'Analisando a conversa',
                 'Identificando as partes envolvidas', 'Identificando quem falou', 'Escrevendo o e-mail'];
  const TABS = ['relevancia', 'transcricao', 'partes', 'email', 'notas'];
  const MONTHS = ['janeiro', 'fevereiro', 'março', 'abril', 'maio', 'junho', 'julho', 'agosto',
                  'setembro', 'outubro', 'novembro', 'dezembro'];
  const STATUS_LABEL = { gravando: 'Gravando', pausada: 'Pausada', processando: 'Processando', pronta: 'Pronta',
                         erro: 'Erro', sem_fala: 'Sem fala' };
  const LIVE = new Set(['gravando', 'pausada', 'processando']);

  const $ = (id) => document.getElementById(id);
  const state = { info: null, list: [], filter: null, selected: null, detail: null, tab: 'relevancia',
                  txQuery: '', status: { state: 'idle', jobs: [] }, levels: [], emailTimer: null, notesTimer: null,
                  dirtyEmail: false, dirtyNotes: false };

  const api = (name, ...args) => window.pywebview.api[name](...args);

  // ------------------------------------------------------------------ utilidades
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }
  function fmtTs(sec) {
    const s = Math.floor(sec || 0);
    const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
    return (h ? `${h}:${String(m).padStart(2, '0')}` : `${m}`) + `:${String(r).padStart(2, '0')}`;
  }
  function fmtClock(sec) {
    const s = Math.floor(sec || 0);
    const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
    return (h ? `${String(h).padStart(2, '0')}:` : '') + `${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}`;
  }
  function parseDate(v) { if (!v) return null; const d = new Date(String(v)); return Number.isNaN(d.getTime()) ? null : d; }
  function fmtDateTime(d) {
    return d ? `${d.getDate()} de ${MONTHS[d.getMonth()]}, ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}` : '';
  }
  function fmtDuration(min) { min = Number(min || 0); if (!min) return ''; return min < 60 ? `${min} min` : `${Math.floor(min / 60)} h ${min % 60} min`; }
  function statusKind(s) {
    if (s === 'gravando') return 'recording';
    if (s === 'pronta') return 'ready';
    if (s === 'erro' || s === 'sem_fala') return 'error';
    if (s === 'pausada') return 'processing';
    return 'processing';
  }
  function initials(name) { return String(name || '?').split(/\s+/).filter(Boolean).slice(0, 2).map((p) => p[0].toUpperCase()).join(''); }
  function tsToSec(t) { const [h, m, s] = String(t || '0:0:0').split(':').map(Number); return (h || 0) * 3600 + (m || 0) * 60 + (s || 0); }

  function toast(msg, isError) {
    const t = $('toast');
    t.textContent = msg;
    t.classList.toggle('error', Boolean(isError));
    t.hidden = false;
    clearTimeout(toast.timer);
    toast.timer = setTimeout(() => { t.hidden = true; }, isError ? 7000 : 3200);
  }
  async function guard(fn, okMsg) {
    try { const r = await fn(); if (okMsg) toast(okMsg); return r; }
    catch (err) { toast(String((err && err.message) || err), true); return null; }
  }

  // ------------------------------------------------------------------ lista
  function renderList() {
    const items = state.filter ? state.list.filter((c) => state.filter.has(c.id)) : state.list;
    const nav = $('convList');
    if (!items.length) {
      nav.innerHTML = `<p class="list-empty">${state.list.length ? 'Nenhuma conversa encontrada.' : 'As conversas gravadas aparecem aqui.'}</p>`;
      return;
    }
    let html = '', last = null;
    for (const c of items) {
      if (c.group !== last) { html += `<p class="group-label">${esc(c.group)}</p>`; last = c.group; }
      const d = parseDate(c.started_at);
      const live = c.status === 'gravando' ? 'gravando agora' : c.status === 'processando' ? (c.stage || 'processando') : '';
      const sub = [d ? `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}` : '',
                   c.platform, live || fmtDuration(c.duration_min)].filter(Boolean).join(' · ');
      html += `<button class="conv" type="button" data-id="${esc(c.id)}" aria-current="${c.id === state.selected}">
        <span class="conv-name">${esc(c.title || 'Conversa sem título')}</span>
        <span class="conv-sub"><span class="dot ${statusKind(c.status)}" title="${esc(STATUS_LABEL[c.status] || c.status)}"></span>${esc(sub)}</span>
      </button>`;
    }
    nav.innerHTML = html;
  }

  async function loadList() {
    state.list = await api('list_conversations');
    if ($('search').value.trim()) await runSearch(); else renderList();
  }

  async function runSearch() {
    const q = $('search').value.trim();
    state.filter = q ? new Set(await api('search', q)) : null;
    renderList();
  }

  // ------------------------------------------------------------------ detalhe
  function speakerName(seg, idx, a) {
    if (seg.channel === 'mic') return { name: state.detail.user_label || 'Você', side: 'ManageEngine' };
    const mapped = a && a.falantes && a.falantes[String(idx)];
    if (mapped) {
      const p = (a.partes || []).find((x) => x.nome === mapped);
      return { name: mapped, side: p ? p.lado : 'Outro' };
    }
    return { name: seg.channel === 'system' ? 'Participantes' : 'Áudio', side: 'Outro' };
  }

  function renderHeader() {
    const { conversation: c } = state.detail;
    const h = $('convTitle');
    if (!h.isContentEditable) h.textContent = c.title || 'Conversa sem título';
    const st = $('convStatus');
    st.className = `status ${statusKind(c.status)}`;
    st.textContent = STATUS_LABEL[c.status] || c.status;
    const meta = [['Início', fmtDateTime(parseDate(c.started_at))], ['Plataforma', c.platform],
                  ['Duração', fmtDuration(c.duration_min)], ['Participantes', c.participants_count ? String(c.participants_count) : '']]
      .filter(([, v]) => v).map(([k, v]) => `<div><dt>${k}</dt><dd>${esc(v)}</dd></div>`).join('');
    $('convMeta').innerHTML = meta;
    const processing = c.status === 'processando';
    $('progress').hidden = !processing;
    $('progressText').textContent = c.stage || 'Processando';
    $('reprocessBtn').hidden = LIVE.has(c.status);
    $('deleteBtn').disabled = LIVE.has(c.status);
    const err = $('errorBox');
    if (c.status === 'erro' || c.status === 'sem_fala') {
      err.hidden = false;
      err.innerHTML = `<span>${esc(c.error || (c.status === 'sem_fala' ? 'Nenhuma fala foi detectada nesta gravação.' : 'O processamento falhou.'))}</span>
        <span class="spacer"></span><button class="btn btn-small btn-ghost" data-act="log" type="button">Ver log</button>`;
    } else err.hidden = true;
    renderLiveBar();
  }

  function renderLiveBar() {
    const s = state.status;
    const mine = state.detail && s.conversation === state.selected && (s.state === 'recording' || s.state === 'paused');
    const bar = $('liveBar');
    bar.hidden = !mine;
    if (!mine) return;
    bar.classList.toggle('paused', s.state === 'paused');
    $('liveLabel').textContent = s.state === 'paused' ? 'Pausado' : `Gravando · ${s.platform || ''}`;
    $('liveTimer').textContent = fmtClock(s.elapsed);
    $('pauseBtn').textContent = s.state === 'paused' ? 'Retomar' : 'Pausar';
    $('liveHint').textContent = s.live_lag > 45 ? `transcrição ${Math.round(s.live_lag)} s atrás` : '';
    drawWave($('liveWave'), state.levels);
  }

  function drawWave(canvas, levels) {
    const ctx = canvas.getContext('2d');
    const w = canvas.width, h = canvas.height, n = 32;
    ctx.clearRect(0, 0, w, h);
    const bw = w / n;
    for (let i = 0; i < n; i++) {
      const v = levels[levels.length - n + i] || 0;
      const bh = Math.max(2, v * h);
      ctx.fillStyle = i > n - 4 ? '#FFCD22' : '#BDBDBD';
      ctx.fillRect(i * bw + 1, (h - bh) / 2, bw - 2, bh);
    }
  }

  function stepsHtml(stage) {
    const idx = STEPS.findIndex((s) => (stage || '').startsWith(s));
    return '<ul class="steps-list">' + STEPS.map((s, i) => {
      const cls = idx < 0 ? 'todo' : i < idx ? 'done' : i === idx ? 'now' : 'todo';
      return `<li class="${cls}">${esc(i === idx ? stage : s)}</li>`;
    }).join('') + '</ul>';
  }

  function renderRelevance() {
    const el = $('panel-relevancia');
    const { conversation: c, analysis: a } = state.detail;
    if (!a) {
      if (c.status === 'processando') {
        el.innerHTML = `<p class="waiting">A IA está montando a ata neste computador. Você pode continuar usando o PC.</p>${stepsHtml(c.stage)}`;
      } else if (c.status === 'gravando' || c.status === 'pausada') {
        el.innerHTML = '<p class="waiting">A transcrição aparece na aba “Transcrição full” enquanto a call acontece. Os tópicos de relevância, as partes envolvidas e o e-mail ficam prontos alguns minutos depois que você encerrar.</p>';
      } else {
        el.innerHTML = '<p class="waiting">Esta conversa ainda não tem análise. Use “Reprocessar” para gerar.</p>';
      }
      return;
    }
    const rel = a.relevancia || {};
    let html = `<p class="overview">${esc(a.visao_geral || '')}</p><div class="rel-grid">`;
    for (const [key, kind, label] of REL_ORDER) {
      const items = rel[key] || [];
      if (!items.length && !['itens_de_acao', 'proximos_passos'].includes(key)) continue;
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
      html += '<section class="subjects"><h2>Assuntos da conversa</h2><p>Cada assunto com os pontos discutidos, classificados por tipo.</p>';
      for (const t of topics) {
        html += `<article class="subject"><div class="subject-head"><h3>${esc(t.titulo)}</h3>
          ${t.inicio ? `<time data-jump="${esc(t.inicio)}" title="Ver na transcrição">${esc(t.inicio)}</time>` : ''}</div>
          ${t.resumo ? `<p>${esc(t.resumo)}</p>` : ''}<ul>` +
          (t.pontos || []).map((p) => `<li class="kind-${esc(p.tipo || 'informacao')}"><span class="tag"><span class="swatch"></span>${esc(p.tipo_label || p.categoria || p.tipo)}</span>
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
    const re = new RegExp(`(${esc(q).replace(/[.*+?^${}()|[\]\\]/g, '\\$&')})`, 'gi');
    return safe.replace(re, '<mark>$1</mark>');
  }

  function renderTranscript() {
    const el = $('panel-transcricao');
    const { conversation: c, segments, analysis } = state.detail;
    const q = state.txQuery.trim();
    const live = c.status === 'gravando' || c.status === 'pausada';
    const atBottom = el.getBoundingClientRect().bottom - window.innerHeight < 120;
    const rows = (segments || []).map((s, i) => ({ s, i })).filter(({ s }) => !q || s.text.toLowerCase().includes(q.toLowerCase()));
    let html = `<div class="tx-tools"><input id="txSearch" type="search" placeholder="Buscar na transcrição" value="${esc(state.txQuery)}">
      <button class="btn btn-small btn-ghost" id="copyTx" type="button">Copiar transcrição</button></div>`;
    if (!segments || !segments.length) {
      html += `<p class="waiting">${live ? 'Os primeiros trechos aparecem cerca de 30 segundos depois do início da gravação.' : 'Nenhuma fala transcrita.'}</p>`;
    } else {
      html += '<div class="tx">' + rows.map(({ s, i }) => {
        const who = speakerName(s, i, analysis);
        return `<div class="tx-row side-${esc(who.side)}" data-t="${Math.floor(s.start)}"><time>${fmtTs(s.start)}</time>
          <div><span class="tx-who">${esc(who.name)}</span><p>${highlight(s.text, q)}</p></div></div>`;
      }).join('') + '</div>';
      if (q && !rows.length) html += '<p class="waiting">Nenhum trecho com esse termo.</p>';
    }
    if (live) html += '<p class="tx-live"><span class="rec-dot blink"></span>Transcrevendo ao vivo</p>';
    const focused = document.activeElement && document.activeElement.id === 'txSearch';
    const pos = focused ? document.activeElement.selectionStart : null;
    el.innerHTML = html;
    if (focused) { const i = $('txSearch'); i.focus(); i.setSelectionRange(pos, pos); }
    if (live && atBottom && state.tab === 'transcricao' && !q) $('content').scrollTop = $('content').scrollHeight;
  }

  function renderParties() {
    const el = $('panel-partes');
    const { analysis: a } = state.detail;
    if (!a) { el.innerHTML = '<p class="waiting">A IA identifica as partes envolvidas quando a análise termina.</p>'; return; }
    const parties = (a.partes || []).slice().sort((x, y) => SIDE_ORDER.indexOf(x.lado) - SIDE_ORDER.indexOf(y.lado));
    if (!parties.length) {
      const names = (a.participantes || []).map(esc).join(', ');
      el.innerHTML = `<p class="waiting">${names ? `Participantes: ${names}.` : 'Nenhum participante foi identificado pelo nome nesta conversa.'}</p>`;
      return;
    }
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

  function renderEmail(force) {
    if (state.dirtyEmail && !force) return;
    const e = state.detail.email || {};
    const ready = Boolean(state.detail.analysis);
    $('emailTo').value = e.para || '';
    $('emailSubject').value = e.assunto || '';
    $('emailBody').value = e.corpo || (ready ? '' : 'O rascunho do e-mail aparece aqui quando a análise terminar.');
    for (const id of ['emailTo', 'emailSubject', 'emailBody', 'copyEmailBtn', 'regenEmailBtn']) $(id).disabled = !ready;
  }

  function renderNotes(force) {
    if (state.dirtyNotes && !force) return;
    if (document.activeElement === $('notesText') && !force) return;
    $('notesText').value = state.detail.notes || '';
  }

  function renderDetail(full) {
    if (!state.detail) return;
    $('emptyState').hidden = true;
    $('detail').hidden = false;
    renderHeader();
    renderRelevance();
    renderTranscript();
    renderParties();
    renderEmail(full);
    renderNotes(full);
  }

  async function openConversation(id, { quiet, tab } = {}) {
    if (!quiet) { await flushEdits(); state.dirtyEmail = state.dirtyNotes = false; }
    state.selected = id;
    renderList();
    const data = await guard(() => api('get_conversation', id));
    if (!data || state.selected !== id) return;
    state.detail = data;
    if (!quiet) {
      state.txQuery = '';
      const live = LIVE.has(data.conversation.status);
      selectTab(tab || (data.conversation.status === 'gravando' || data.conversation.status === 'pausada' ? 'transcricao' : live ? 'relevancia' : state.tab));
      $('content').scrollTop = 0;
    }
    renderDetail(!quiet);
    const i = state.list.findIndex((c) => c.id === id);
    if (i >= 0) { state.list[i] = { ...state.list[i], title: data.conversation.title, status: data.conversation.status, stage: data.conversation.stage }; renderList(); }
  }

  function showEmpty() {
    state.selected = null; state.detail = null;
    $('detail').hidden = true;
    $('emptyState').hidden = false;
    renderList();
  }

  // ------------------------------------------------------------------ abas
  function selectTab(name) {
    if (name === 'notas' && state.info && !state.info.notes_tab) name = 'relevancia';
    state.tab = name;
    for (const t of TABS) {
      $(`tab-${t}`).setAttribute('aria-selected', String(t === name));
      $(`tab-${t}`).tabIndex = t === name ? 0 : -1;
      $(`panel-${t}`).hidden = t !== name;
    }
  }

  // ------------------------------------------------------------------ edição
  function scheduleEmailSave() {
    state.dirtyEmail = true;
    $('emailSaved').textContent = 'Editando…';
    clearTimeout(state.emailTimer);
    state.emailTimer = setTimeout(saveEmail, 800);
  }
  async function saveEmail() {
    clearTimeout(state.emailTimer);
    if (!state.dirtyEmail || !state.selected) return;
    const id = state.selected;
    await guard(() => api('save_email', id, $('emailTo').value, $('emailSubject').value, $('emailBody').value));
    state.dirtyEmail = false;
    if (state.detail && state.detail.conversation.id === id) {
      state.detail.email = { para: $('emailTo').value, assunto: $('emailSubject').value, corpo: $('emailBody').value };
    }
    $('emailSaved').textContent = 'Salvo';
  }
  function scheduleNotesSave() {
    state.dirtyNotes = true;
    $('notesSaved').textContent = 'Editando…';
    clearTimeout(state.notesTimer);
    state.notesTimer = setTimeout(saveNotes, 800);
  }
  async function saveNotes() {
    clearTimeout(state.notesTimer);
    if (!state.dirtyNotes || !state.selected) return;
    await guard(() => api('save_notes', state.selected, $('notesText').value));
    state.dirtyNotes = false;
    if (state.detail) state.detail.notes = $('notesText').value;
    $('notesSaved').textContent = 'Salvo';
  }
  async function flushEdits() { await saveEmail(); await saveNotes(); }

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
      if (await guard(() => api('rename', state.selected, title), 'Título salvo')) {
        state.detail.conversation.title = title;
        const c = state.list.find((x) => x.id === state.selected); if (c) c.title = title;
        renderList();
      } else h.textContent = before;
    };
    const onKey = (e) => { if (e.key === 'Enter') { e.preventDefault(); finish(true); } if (e.key === 'Escape') finish(false); };
    const onBlur = () => finish(true);
    h.addEventListener('keydown', onKey); h.addEventListener('blur', onBlur);
  }

  async function deleteConversation() {
    const c = state.detail && state.detail.conversation;
    if (!c || !confirm(`Excluir “${c.title || 'esta conversa'}”? A pasta vai para a Lixeira do Windows.`)) return;
    if (await guard(() => api('delete', c.id), 'Conversa enviada para a Lixeira')) {
      state.list = state.list.filter((x) => x.id !== c.id);
      if (state.list.length) openConversation(state.list[0].id); else showEmpty();
    }
  }

  // ------------------------------------------------------------------ estado ao vivo
  async function pollStatus() {
    try {
      const s = await api('status');
      const prev = state.status;
      state.status = s;
      if (s.levels) {
        const v = Math.max(...Object.values(s.levels).map((d) => Math.min(1, Math.max(0, (d + 60) / 50))), 0);
        state.levels.push(s.state === 'paused' ? 0 : v);
        if (state.levels.length > 64) state.levels.shift();
      }
      const rec = s.state === 'recording' || s.state === 'paused';
      $('recordBtn').classList.toggle('is-recording', rec);
      $('recordLabel').textContent = rec ? 'Encerrar gravação' : 'Gravar agora';
      const line = rec ? `${s.state === 'paused' ? 'Pausado' : 'Gravando'} ${s.platform || ''} · ${fmtClock(s.elapsed)}`
        : s.jobs.length ? `${s.jobs[0].stage}` : 'Aguardando reuniões';
      $('stateLine').innerHTML = `<span class="dot ${rec ? 'recording' : s.jobs.length ? 'processing' : 'idle'}"></span><span>${esc(line)}</span>`;
      renderLiveBar();
      renderDownloads(s.downloads);
      if (s.update) { $('updateBanner').hidden = false; $('updateText').textContent = `A versão ${s.update} do CallNotes está pronta para instalar.`; }
      if (prev.state !== s.state || JSON.stringify(prev.jobs) !== JSON.stringify(s.jobs)) await loadList();
    } catch (_) { /* tenta de novo */ }
  }

  let lastDetailRefresh = 0;
  async function refreshDetailIfLive() {
    if (!state.selected || !state.detail) return;
    const live = LIVE.has(state.detail.conversation.status);
    if (live && Date.now() - lastDetailRefresh > 3000) {
      lastDetailRefresh = Date.now();
      await openConversation(state.selected, { quiet: true });
    }
  }

  function renderDownloads(d) {
    if (!state.info) return;
    const pending = state.info.models_pending && state.info.models_pending.length;
    $('modelsBanner').hidden = !pending && !(d && d.running);
    if (d && d.running) {
      const pct = d.total ? Math.round(d.done * 100 / d.total) : 0;
      $('modelsBtn').hidden = true;
      $('dlText').textContent = `${d.index || 0}/${d.files || 0} · ${d.label} · ${pct}%`;
    } else if (d && d.error) {
      $('modelsBtn').hidden = false;
      $('dlText').textContent = `Falhou: ${d.error}`;
    }
  }

  // ------------------------------------------------------------------ eventos do Python
  window.cn = {
    onEvent(name, data) {
      if (name === 'open') { openConversation(data.id, { tab: data.tab }); return; }
      if (name === 'recording_started') { loadList().then(() => openConversation(data, { tab: 'transcricao' })); return; }
      if (name === 'conversation_ready') { loadList().then(() => openConversation(data, { tab: 'email' })); return; }
      if (name === 'conversation_changed' || name === 'recording_stopped') {
        loadList();
        if (data === state.selected) openConversation(data, { quiet: true });
        return;
      }
      if (name === 'models_ready') { api('app_info').then((i) => { state.info = i; $('modelsBanner').hidden = true; toast('Modelos de IA prontos'); }); }
      if (name === 'update_ready') pollStatus();
    },
  };

  // ------------------------------------------------------------------ ligações
  function bind() {
    $('convList').addEventListener('click', (e) => { const b = e.target.closest('.conv'); if (b) openConversation(b.dataset.id); });
    let searchTimer;
    $('search').addEventListener('input', () => { clearTimeout(searchTimer); searchTimer = setTimeout(runSearch, 200); });
    for (const t of TABS) $(`tab-${t}`).addEventListener('click', () => { flushEdits(); selectTab(t); });
    document.querySelector('.tabs').addEventListener('keydown', (e) => {
      const order = TABS.filter((t) => !$(`tab-${t}`).hidden);
      const i = order.indexOf(state.tab);
      if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
        const next = order[(i + (e.key === 'ArrowRight' ? 1 : order.length - 1)) % order.length];
        selectTab(next); $(`tab-${next}`).focus();
      }
    });
    $('panel-relevancia').addEventListener('click', (e) => {
      const t = e.target.closest('[data-jump]');
      if (!t) return;
      const target = tsToSec(t.dataset.jump);
      selectTab('transcricao');
      const rows = [...document.querySelectorAll('.tx-row')];
      const row = rows.find((r) => Number(r.dataset.t) >= target) || rows[rows.length - 1];
      if (row) { row.scrollIntoView({ block: 'center' }); row.classList.add('flash'); setTimeout(() => row.classList.remove('flash'), 2000); }
    });
    $('panel-transcricao').addEventListener('input', (e) => { if (e.target.id === 'txSearch') { state.txQuery = e.target.value; renderTranscript(); } });
    $('panel-transcricao').addEventListener('click', (e) => {
      if (e.target.id !== 'copyTx') return;
      const { segments, analysis } = state.detail;
      const text = (segments || []).map((s, i) => `[${fmtTs(s.start)}] ${speakerName(s, i, analysis).name}: ${s.text}`).join('\n');
      guard(() => api('copy_text', text), 'Transcrição copiada');
    });
    $('convTitle').addEventListener('click', startRename);
    $('convTitle').addEventListener('keydown', (e) => { if (e.key === 'Enter' && !$('convTitle').isContentEditable) { e.preventDefault(); startRename(); } });
    $('deleteBtn').addEventListener('click', deleteConversation);
    $('reprocessBtn').addEventListener('click', () => guard(() => api('reprocess', state.selected), 'Reprocessamento iniciado').then(() => loadList()));
    $('folderBtn').addEventListener('click', () => guard(() => api('open_folder', state.selected)));
    $('logBtn').addEventListener('click', () => guard(() => api('open_log', state.selected)));
    $('errorBox').addEventListener('click', (e) => { if (e.target.dataset.act === 'log') guard(() => api('open_log', state.selected)); });
    const toggleRec = async () => {
      const rec = state.status.state === 'recording' || state.status.state === 'paused';
      if (rec) await guard(() => api('stop_recording'), 'Gravação encerrada. A ata fica pronta em alguns minutos.');
      else if (!(await guard(() => api('record_now')))) toast('Não foi possível iniciar a gravação. Veja o log.', true);
      pollStatus();
    };
    $('recordBtn').addEventListener('click', toggleRec);
    $('emptyRecordBtn').addEventListener('click', toggleRec);
    $('stopBtn').addEventListener('click', toggleRec);
    $('pauseBtn').addEventListener('click', () => guard(() => api(state.status.state === 'paused' ? 'resume' : 'pause')).then(pollStatus));
    for (const id of ['emailTo', 'emailSubject', 'emailBody']) $(id).addEventListener('input', scheduleEmailSave);
    $('notesText').addEventListener('input', scheduleNotesSave);
    $('copyEmailBtn').addEventListener('click', async () => {
      await saveEmail();
      const text = `Assunto: ${$('emailSubject').value}\n\n${$('emailBody').value}`;
      guard(() => api('copy_text', text), 'E-mail copiado. Cole no Outlook ou no Zoho Mail.');
    });
    $('regenEmailBtn').addEventListener('click', async () => {
      if (!confirm('Gerar o e-mail de novo? O texto atual será substituído.')) return;
      $('emailSaved').textContent = 'Gerando com a IA local… (pode levar um minuto)';
      $('regenEmailBtn').disabled = true;
      const email = await guard(() => api('regenerate_email', state.selected));
      $('regenEmailBtn').disabled = false;
      if (email) { state.detail.email = email; state.dirtyEmail = false; renderEmail(true); $('emailSaved').textContent = 'Novo rascunho gerado'; }
      else $('emailSaved').textContent = '';
    });
    $('updateBtn').addEventListener('click', () => guard(() => api('install_update')).then((m) => m && toast(m)));
    $('modelsBtn').addEventListener('click', () => guard(() => api('start_downloads')));
    $('logsBtn').addEventListener('click', () => guard(() => api('open_log')));
    $('diagBtn').addEventListener('click', openDiag);
    $('diagAgain').addEventListener('click', openDiag);
    $('settingsBtn').addEventListener('click', openSettings);
    $('editCfgBtn').addEventListener('click', () => guard(() => api('edit_config_file')));
    $('settingsModal').addEventListener('close', () => { if ($('settingsModal').returnValue === 'save') saveSettings(); });
    window.addEventListener('focus', () => api('main_focus', true));
    window.addEventListener('blur', () => api('main_focus', false));
    window.addEventListener('beforeunload', () => { flushEdits(); });
  }

  async function openDiag() {
    $('diagText').textContent = 'Consultando o Windows…';
    if (!$('diagModal').open) $('diagModal').showModal();
    $('diagText').textContent = await guard(() => api('diagnose')) || '';
  }

  async function openSettings() {
    const s = await guard(() => api('get_settings'));
    if (!s) return;
    $('setName').value = s.name; $('setRole').value = s.role; $('setCompany').value = s.company;
    $('setTo').value = s.default_to; $('setSignoff').value = s.email_signoff; $('setVocab').value = s.vocabulary;
    $('setWhisper').value = s.whisper; $('setLlm').value = s.llm;
    $('setAuto').checked = s.auto_start; $('setKeep').checked = s.keep_audio; $('setNotes').checked = s.notes_tab;
    const hw = state.info && state.info.hardware;
    $('hwInfo').textContent = hw && hw.cpu ? `Este PC: ${hw.cpu}, ${hw.ram_gb} GB de RAM${hw.gpus && hw.gpus.length ? `, ${hw.gpus[0].name}` : ''} — perfil “${hw.profile}”. Em uso: ${state.info.whisper} + ${state.info.llm}.` : '';
    $('settingsModal').showModal();
  }

  async function saveSettings() {
    const s = { name: $('setName').value.trim(), role: $('setRole').value.trim(), company: $('setCompany').value.trim(),
                default_to: $('setTo').value.trim(), email_signoff: $('setSignoff').value, vocabulary: $('setVocab').value,
                whisper: $('setWhisper').value, llm: $('setLlm').value, auto_start: $('setAuto').checked,
                keep_audio: $('setKeep').checked, notes_tab: $('setNotes').checked };
    if (await guard(() => api('save_settings', s), 'Configurações salvas')) {
      state.info = await api('app_info');
      $('tab-notas').hidden = !state.info.notes_tab;
    }
  }

  // ------------------------------------------------------------------ início
  async function init() {
    bind();
    selectTab('relevancia');
    state.info = await guard(() => api('app_info'));
    if (state.info) {
      $('appVersion').textContent = `v${state.info.version}`;
      $('tab-notas').hidden = !state.info.notes_tab;
      if (state.info.models_pending.length) {
        $('modelsBanner').hidden = false;
        $('modelsText').textContent = `Faltam ${state.info.models_pending.length} arquivo(s) dos modelos de IA (download único).`;
      }
    }
    await loadList();
    if (state.list.length) openConversation(state.list[0].id); else showEmpty();
    setInterval(pollStatus, 1000);
    setInterval(refreshDetailIfLive, 1000);
    pollStatus();
  }

  if (window.pywebview && window.pywebview.api) init();
  else window.addEventListener('pywebviewready', init);
})();
