'use strict';
const $ = (s, r = document) => r.querySelector(s);
const h = (tag, props = {}, ...kids) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') e.className = v;
    else if (k === 'text') e.textContent = v;
    else if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v === true ? '' : v);
  }
  for (const c of kids.flat()) if (c != null && c !== false) e.append(c.nodeType ? c : document.createTextNode(c));
  return e;
};

// ---------- утилиты ----------
const fmtSize = (b) => {
  if (!b && b !== 0) return '';
  const u = ['Б', 'КБ', 'МБ', 'ГБ', 'ТБ']; let i = 0;
  while (b >= 1024 && i < u.length - 1) { b /= 1024; i++; }
  return (b >= 100 || i === 0 ? b.toFixed(0) : b.toFixed(1)).replace('.', ',') + ' ' + u[i];
};
const fmtDur = (s) => {
  if (!s) return '';
  s = Math.round(s);
  const hh = Math.floor(s / 3600), mm = Math.floor(s % 3600 / 60), ss = s % 60;
  return (hh ? hh + ':' + String(mm).padStart(2, '0') : mm) + ':' + String(ss).padStart(2, '0');
};
const fmtEta = (s) => (s == null ? '' : s >= 3600 ? Math.floor(s / 3600) + ' ч ' + Math.floor(s % 3600 / 60) + ' мин' : s >= 60 ? Math.floor(s / 60) + ' мин ' + Math.round(s % 60) + ' с' : Math.round(s) + ' с');
const plural = (n, a, b, c) => { n = Math.abs(n) % 100; const m = n % 10; return n > 10 && n < 20 ? c : m > 1 && m < 5 ? b : m === 1 ? a : c; };
const resLabel = (hgt) => hgt >= 4320 ? '8K' : hgt >= 2160 ? '4K' : hgt >= 1440 ? '2K' : hgt >= 1080 ? 'Full HD' : hgt >= 720 ? 'HD' : '';

function toast(msg, kind = '') {
  const t = h('div', { class: 'toast ' + kind, text: msg });
  $('#toasts').append(t);
  setTimeout(() => t.remove(), 5000);
}
async function api(path, opts = {}) {
  const r = await fetch(path, opts);
  let data = null;
  try { data = await r.json(); } catch { /* not json */ }
  if (!r.ok) throw new Error((data && (data.error || (typeof data.detail === 'string' && data.detail))) || 'Ошибка сервера (' + r.status + ')');
  return data;
}
const busy = (btn, on) => { btn.disabled = on; $('.spinner', btn).hidden = !on; };

// ---------- тема ----------
$('#btn-theme').onclick = () => {
  const t = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
  document.documentElement.dataset.theme = t; localStorage.setItem('theme', t);
};

// ---------- поиск ----------
let current = null; // результат /api/info
const ui = { tab: 'video', height: 0, container: 'mp4', audio: 'mp3:320', scope: 'single' };

$('#btn-paste').onclick = async () => {
  try { $('#url').value = (await navigator.clipboard.readText()).trim(); $('#url').focus(); }
  catch { toast('Браузер не разрешил доступ к буферу обмена — вставьте ссылку вручную (Ctrl+V)', 'err'); }
};
$('#search-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const url = $('#url').value.trim();
  const err = $('#search-error'); err.hidden = true;
  if (!url) { err.textContent = 'Вставьте ссылку на видео или файл.'; err.hidden = false; return; }
  const btn = $('#btn-find'); busy(btn, true);
  try {
    current = await api('/api/info', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ url }) });
    Object.assign(ui, { tab: 'video', height: 0, container: 'mp4', audio: 'mp3:320', scope: current.single ? 'single' : (current.kind === 'playlist' ? 'playlist' : 'single') });
    const f = activeFormats();
    if (f && !f.has_video) ui.tab = 'audio';
    renderResult();
  } catch (ex) {
    current = null; $('#result').hidden = true;
    err.textContent = ex.message; err.hidden = false;
  } finally { busy(btn, false); }
});

function activeFormats() {
  if (!current) return null;
  if (current.kind === 'playlist') return ui.scope === 'single' && current.single ? current.single.formats : current.formats;
  return current.formats;
}
function activeCard() {
  return current.kind === 'playlist' && ui.scope === 'single' && current.single ? current.single : current;
}

function renderResult() {
  const box = $('#result'); box.replaceChildren(); box.hidden = false;
  if (current.kind === 'direct') {
    const ext = (current.filename.split('.').pop() || 'file').slice(0, 4);
    box.append(h('div', { class: 'card' },
      h('div', { class: 'filecard' },
        h('div', { class: 'fileico', text: ext }),
        h('div', { class: 'fi' },
          h('h2', { text: current.filename }),
          h('div', { class: 'chips' },
            h('span', { class: 'chip', text: 'Прямая ссылка' }),
            h('span', { class: 'chip', text: current.content_type }),
            current.size ? h('span', { class: 'chip', text: fmtSize(current.size) }) : null)),
        h('button', { class: 'primary', onclick: () => startJob({ mode: 'direct', kind: 'direct' }, current.filename) }, '⬇ Скачать файл'))));
    return;
  }
  const card = activeCard();
  const pl = current.kind === 'playlist';
  const thumb = h('div', { class: 'thumb' }, card.thumbnail ? h('img', { src: card.thumbnail, alt: '', referrerpolicy: 'no-referrer', loading: 'lazy', onerror: (e) => e.target.remove() }) : '🎞');
  if (card.duration) thumb.append(h('span', { class: 'badge', text: fmtDur(card.duration) }));
  if (pl && ui.scope === 'playlist') thumb.append(h('span', { class: 'badge left', text: current.count + ' ' + plural(current.count, 'видео', 'видео', 'видео') }));
  const title = pl && ui.scope === 'playlist' ? current.title : card.title;
  const meta = h('div', { class: 'meta' }, thumb,
    h('div', {},
      h('h2', { text: title }),
      h('div', { class: 'muted', text: (pl && ui.scope === 'playlist' ? current.uploader : card.uploader) || '' }),
      h('div', { class: 'chips' },
        current.extractor ? h('span', { class: 'chip', text: current.extractor }) : null,
        pl ? h('span', { class: 'chip', text: 'Плейлист · ' + current.count }) : null,
        card.is_live ? h('span', { class: 'chip live', text: '● Прямой эфир' }) : null)));
  const panel = h('div', { class: 'panel' });
  box.append(h('div', { class: 'card' }, meta, panel));

  if (pl && current.single) {
    panel.append(h('div', { class: 'opts' }, h('div', {}, h('span', { class: 'lbl', text: 'Что скачать:' }),
      seg([['single', 'Только это видео'], ['playlist', 'Весь плейлист (ZIP, ' + current.count + ')']], ui.scope, (v) => { ui.scope = v; ui.height = 0; renderResult(); }))));
  } else if (pl) {
    panel.append(h('p', { class: 'muted note', text: 'Будут скачаны все видео плейлиста (до 200) и упакованы в ZIP-архив.' }));
  }

  const f = activeFormats();
  const tabs = [];
  if (f.has_video) tabs.push(['video', '🎬 Видео']);
  tabs.push(['audio', '🎵 Только аудио']);
  const optsRow = h('div', { class: 'opts' });
  optsRow.append(seg(tabs, ui.tab, (v) => { ui.tab = v; renderResult(); }));
  if (ui.tab === 'video') optsRow.append(h('div', {}, h('span', { class: 'lbl', text: 'Формат файла:' }),
    seg(['mp4', 'mkv', 'webm'].map((c) => [c, c.toUpperCase()]), ui.container, (v) => { ui.container = v; renderResult(); })));
  panel.append(optsRow);

  const tiles = h('div', { class: 'tiles' });
  const scopePl = pl && ui.scope === 'playlist';
  if (ui.tab === 'video') {
    const best = f.videos[0];
    tiles.append(tile(ui.height === 0, () => { ui.height = 0; renderResult(); }, 'Лучшее', '', scopePl ? 'максимальное качество' : sizeText(best && best.size), best ? ((best.height + 'p') + (best.fps > 30 ? ' · ' + best.fps + ' fps' : '')) : ''));
    for (const v of f.videos) {
      const supported = [4320, 2160, 1440, 1080, 720, 480, 360, 240, 144].includes(v.height);
      const hh = supported ? v.height : ([4320, 2160, 1440, 1080, 720, 480, 360, 240, 144].find((x) => x <= v.height) || 144);
      if (v.height !== hh && f.videos.some((o) => o.height === hh)) continue;
      tiles.append(tile(ui.height === hh, () => { ui.height = hh; renderResult(); }, hh + 'p', resLabel(hh), scopePl ? '' : sizeText(v.size), v.codecs.join(' · ') + (v.fps > 30 ? ' · ' + v.fps + ' fps' : '')));
    }
  } else {
    for (const a of f.audio) {
      const key = a.format + ':' + (a.bitrate || '');
      const name = a.format === 'mp3' ? 'MP3 ' + a.bitrate : a.format.toUpperCase();
      const sub = a.format === 'mp3' ? 'кбит/с · совместим везде' : a.format === 'm4a' ? 'AAC · без перекодирования' : 'Opus · лучшее качество на бит';
      tiles.append(tile(ui.audio === key, () => { ui.audio = key; renderResult(); }, name, '', scopePl ? '' : sizeText(a.size), sub));
    }
    tiles.append(tile(ui.audio === 'best:', () => { ui.audio = 'best:'; renderResult(); }, 'Оригинал', '', '', 'как на сайте, без перекодирования'));
  }
  panel.append(tiles);

  const sel = selection();
  panel.append(h('div', { class: 'cta' },
    h('div', { class: 'sel' }, 'Выбрано: ', h('b', { text: sel.label }), sel.size ? ' · ≈ ' + sel.size : ''),
    h('button', { class: 'primary', onclick: () => startJob(sel.req, scopePl ? current.title : card.title) }, '⬇ ' + (scopePl ? 'Скачать плейлист' : 'Скачать'))));
  if (ui.tab === 'video') panel.append(h('p', { class: 'muted note', text: 'Видео и звук скачиваются отдельно и склеиваются ffmpeg. MP4 — самый совместимый; WEBM/MKV могут сохранить исходное качество без потерь. Размер — оценка.' }));
  if (pl) {
    const ol = h('ol');
    for (const e of current.entries) ol.append(h('li', {}, h('span', { text: e.title || '—' }), e.duration ? ' · ' + fmtDur(e.duration) : ''));
    box.querySelector('.panel').append(h('details', { class: 'entries' }, h('summary', { text: 'Состав плейлиста (' + current.count + ')' }), ol));
  }
}
const sizeText = (b) => (b ? '≈ ' + fmtSize(b) : '');
function seg(items, val, on) {
  return h('div', { class: 'seg' }, items.map(([v, label]) => h('button', { type: 'button', class: v === val ? 'on' : '', onclick: () => on(v), text: label })));
}
function tile(on, click, q, tag, size, codecs) {
  return h('button', { type: 'button', class: 'tile' + (on ? ' on' : ''), onclick: click },
    h('span', { class: 'q' }, q, tag ? h('small', { text: tag }) : null),
    size ? h('span', { class: 's', text: size }) : null,
    codecs ? h('span', { class: 'c', text: codecs }) : null);
}
function selection() {
  const f = activeFormats();
  const pl = current.kind === 'playlist' && ui.scope === 'playlist';
  const req = { kind: current.kind === 'playlist' ? 'playlist' : 'video', playlist: pl };
  let label, size = '';
  if (ui.tab === 'video') {
    Object.assign(req, { mode: 'video', height: ui.height || null, container: ui.container });
    label = (ui.height ? ui.height + 'p' : 'Лучшее качество') + ' · ' + ui.container.toUpperCase();
    const v = ui.height ? f.videos.find((x) => x.height === ui.height || x.height > ui.height - 1 && x.height <= ui.height) : f.videos[0];
    if (!pl && v && v.size) size = fmtSize(v.size);
  } else {
    const [fmt, br] = ui.audio.split(':');
    Object.assign(req, { mode: 'audio', audio_format: fmt, bitrate: br ? +br : 320 });
    label = fmt === 'mp3' ? 'MP3 ' + br + ' кбит/с' : fmt === 'best' ? 'Оригинальное аудио' : fmt.toUpperCase();
    const a = f.audio.find((x) => x.format === fmt && String(x.bitrate || '') === br);
    if (!pl && a && a.size) size = fmtSize(a.size);
  }
  return { req, label, size };
}

async function startJob(req, title) {
  const card = current.kind === 'direct' ? {} : activeCard();
  const body = { url: current.kind === 'playlist' && !req.playlist && current.single ? (current.single.webpage_url || current.url) : current.url,
    title, uploader: card.uploader || current.uploader || '', thumbnail: card.thumbnail || current.thumbnail || null, ...req };
  try {
    await api('/api/jobs', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    toast('Загрузка добавлена в очередь', 'ok');
    $('.jobs-section').scrollIntoView({ behavior: 'smooth', block: 'start' });
  } catch (ex) { toast(ex.message, 'err'); }
}

// ---------- задачи ----------
const jobs = new Map();
const STATUS = { queued: 'В очереди', downloading: 'Загрузка', processing: 'Обработка ffmpeg…', done: 'Готово', error: 'Ошибка', canceled: 'Отменено' };

function renderJobs() {
  const list = [...jobs.values()].sort((a, b) => b.created - a.created);
  const box = $('#jobs');
  const seen = new Set();
  list.forEach((j) => { seen.add(j.id); upsertJob(box, j); });
  [...box.children].forEach((el) => { if (!seen.has(el.dataset.id)) el.remove(); });
  // порядок
  list.forEach((j, i) => { const el = box.querySelector(`[data-id="${j.id}"]`); if (box.children[i] !== el) box.insertBefore(el, box.children[i] || null); });
  $('#jobs-empty').hidden = list.length > 0;
  $('#jobs-count').textContent = list.length ? '· ' + list.length : '';
  $('#btn-clear').hidden = !list.some((j) => ['done', 'error', 'canceled'].includes(j.status));
}
function upsertJob(box, j) {
  let el = box.querySelector(`[data-id="${j.id}"]`);
  if (!el) {
    el = h('div', { class: 'job', 'data-id': j.id },
      h('div', { class: 'jt' }), h('div', { class: 'jm' }), h('div', { class: 'jact' }));
    box.append(el);
    const jt = $('.jt', el);
    if (j.thumbnail) jt.append(h('img', { src: j.thumbnail, alt: '', referrerpolicy: 'no-referrer', loading: 'lazy', onerror: (e) => e.target.replaceWith(document.createTextNode(j.mode === 'audio' ? '🎵' : '🎞')) }));
    else jt.textContent = j.mode === 'audio' ? '🎵' : j.mode === 'direct' ? '📄' : '🎞';
  }
  const jm = $('.jm', el);
  const running = j.status === 'downloading' || j.status === 'processing';
  const pct = j.status === 'done' ? 100 : (j.percent || 0);
  const parts = [];
  if (j.status === 'downloading') {
    if (j.percent != null) parts.push(j.percent.toFixed(1).replace('.', ',') + '%');
    if (j.downloaded) parts.push(fmtSize(j.downloaded) + (j.total ? ' / ' + fmtSize(j.total) : ''));
    if (j.speed) parts.push(fmtSize(j.speed) + '/с');
    if (j.eta != null) parts.push('осталось ' + fmtEta(j.eta));
    if (j.item_total > 1) parts.unshift('видео ' + j.item + ' из ' + j.item_total);
  } else if (j.status === 'queued' && j.queue_pos) parts.push('место в очереди: ' + j.queue_pos);
  else if (j.status === 'done' && j.size) parts.push(fmtSize(j.size));
  const indet = j.status === 'processing' || (j.status === 'downloading' && j.percent == null);
  jm.replaceChildren(...[
    h('div', { class: 'jn', title: j.title, text: j.title }),
    h('div', { class: 'jl' }, h('span', { class: 'st ' + j.status, text: STATUS[j.status] || j.status }), h('span', { text: j.label })),
    (running || j.status === 'queued') ? h('div', { class: 'bar' + (running ? ' busy' : '') }, h('i', { style: `width:${indet ? 100 : pct}%` })) : null,
    parts.length ? h('div', { class: 'jstats', text: parts.join(' · ') }) : null,
    j.status === 'error' ? h('div', { class: 'jerr', text: j.error }) : null,
    j.status === 'done' && j.filename ? h('div', { class: 'jstats', text: j.filename }) : null].filter(Boolean));
  const act = $('.jact', el);
  act.replaceChildren(...[
    j.status === 'done' ? h('a', { class: 'dl', href: j.download_url, download: j.filename || '' }, '⬇ Скачать') : null,
    h('button', { class: 'x', title: running || j.status === 'queued' ? 'Отменить' : 'Удалить', 'aria-label': 'Удалить', onclick: () => delJob(j.id), text: '✕' })].filter(Boolean));
}
async function delJob(id) {
  try { await api('/api/jobs/' + id, { method: 'DELETE' }); jobs.delete(id); renderJobs(); }
  catch (ex) { toast(ex.message, 'err'); }
}
$('#btn-clear').onclick = async () => {
  try { await api('/api/jobs', { method: 'DELETE' }); await loadJobs(); } catch (ex) { toast(ex.message, 'err'); }
};
async function loadJobs() {
  const l = await api('/api/jobs'); jobs.clear(); l.forEach((j) => jobs.set(j.id, j)); renderJobs();
}
let es = null, poll = null;
function connect() {
  if (!window.EventSource) return startPoll();
  es = new EventSource('/api/events');
  es.addEventListener('snapshot', (e) => { stopPoll(); jobs.clear(); JSON.parse(e.data).forEach((j) => jobs.set(j.id, j)); renderJobs(); });
  es.addEventListener('job', (e) => { const j = JSON.parse(e.data); jobs.set(j.id, j); renderJobs(); });
  es.addEventListener('remove', (e) => { jobs.delete(JSON.parse(e.data).id); renderJobs(); });
  es.onerror = () => { startPoll(); };
}
function startPoll() { if (!poll) poll = setInterval(() => loadJobs().catch(() => {}), 2000); }
function stopPoll() { if (poll) { clearInterval(poll); poll = null; } }

// ---------- настройки ----------
const dlg = $('#settings');
async function refreshSettings() {
  try {
    const hl = await api('/api/health');
    $('#ver').textContent = 'yt-dlp ' + hl.yt_dlp; $('#ver2').textContent = 'yt-dlp ' + hl.yt_dlp;
    $('#server-info').textContent = `Параллельных загрузок: ${hl.max_concurrent} · свободно на диске: ${fmtSize(hl.free_bytes)} · хранение файлов: ${hl.retention_hours} ч · ffmpeg: ${hl.ffmpeg ? 'есть' : 'не найден'}`;
  } catch { /* ignore */ }
  try {
    const c = await api('/api/cookies');
    $('#cookies-state').textContent = c.present ? `cookies загружены (${c.entries})` : 'cookies не загружены';
    $('#cookies-del').hidden = !c.present;
  } catch { /* ignore */ }
}
$('#btn-settings').onclick = () => { dlg.showModal(); refreshSettings(); };
dlg.addEventListener('click', (e) => { if (e.target === dlg) dlg.close(); });
$('#cookies-file').onchange = async (e) => {
  const f = e.target.files[0]; e.target.value = ''; if (!f) return;
  const fd = new FormData(); fd.append('file', f);
  try { await api('/api/cookies', { method: 'POST', body: fd }); toast('cookies.txt загружен', 'ok'); } catch (ex) { toast(ex.message, 'err'); }
  refreshSettings();
};
$('#cookies-del').onclick = async () => { await api('/api/cookies', { method: 'DELETE' }); toast('cookies удалены', 'ok'); refreshSettings(); };
$('#btn-update').onclick = async () => {
  const btn = $('#btn-update'); busy(btn, true); $('#update-msg').textContent = 'Обновляем… это может занять до минуты.';
  try {
    const r = await api('/api/update-ytdlp', { method: 'POST' });
    $('#update-msg').textContent = r.updated ? `Обновлено: ${r.old} → ${r.new}` : `Уже установлена последняя версия (${r.new}).`;
    toast(r.updated ? 'yt-dlp обновлён' : 'Версия yt-dlp актуальна', 'ok');
  } catch (ex) { $('#update-msg').textContent = ex.message; toast(ex.message, 'err'); }
  busy(btn, false); refreshSettings();
};

refreshSettings(); loadJobs().catch(() => {}); connect();
