/* The open Claude sessions: a list, and one of them to read and answer. It polls for itself
   instead of waiting for the five-minute refresh, and changes only the part that is new, so
   a half-written message and the reading position survive. */
import { clock, esc, plural } from './util.js';

const LIST_MS = 4000, TALK_MS = 2000;
const GROUPS = [['Waiting for you', ['waiting']], ['Finished, your turn', ['done']], ['Working', ['working']], ['Idle', ['idle', 'shell']]];
const drafts = new Map();   // unsent messages, by session
let key = null;

async function call(path, body) {
  for (let tries = 0; ; tries++) {
    key ||= (await (await fetch('/api/agents/key', { headers: { 'X-Dashboard': '1' } })).json()).key;
    const r = await fetch('/api/agents' + path, body === undefined ? { headers: { 'X-Agents-Key': key } }
      : { method: 'POST', headers: { 'X-Agents-Key': key, 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const out = await r.json().catch(() => ({ error: `The dashboard answered ${r.status}` }));
    // The key is new each time the server starts, so a page that was open has the old one.
    if (r.status === 403 && !tries) { key = null; continue; }
    if (!r.ok) throw Object.assign(new Error(out.error), { gone: r.status === 404 });
    return out;
  }
}
export const agentList = () => call('');

export const ago = s => s < 60 ? 'now' : s < 3600 ? `${Math.floor(s / 60)} min` : s < 86400 ? `${Math.floor(s / 3600)} h` : plural(Math.floor(s / 86400), 'day');
const asks = s => s.waiting_for === 'permission prompt' ? 'Wants your permission' : 'Asked you a question';
export function state(s) {
  if (s.status === 'waiting') return asks(s);
  if (s.status === 'working') return 'Working';
  if (s.status === 'shell') return 'A background command is still running';
  return `${s.status === 'done' ? 'Finished' : 'Idle'}${s.seconds < 60 ? '' : ` for ${ago(s.seconds)}`}`;
}

/* The little Markdown that answers use. Everything is escaped first. */
export function prose(text) {
  const inline = t => t.replace(/`([^`\n]+)`/g, '<code>$1</code>').replace(/\*\*([^*\n]+)\*\*/g, '<b>$1</b>');
  return esc(text).split(/^```[^\n]*\n([\s\S]*?)^```[ \t]*$/m).map((part, i) => {
    if (i % 2) return `<pre>${part.replace(/\n$/, '')}</pre>`;
    return part.split(/\n{2,}/).filter(p => p.trim()).map(p => {
      const lines = p.trim().split('\n');
      if (lines.every(l => /^\s*\|/.test(l))) return `<pre>${lines.join('\n')}</pre>`;
      let html = '', list = null, para = [];
      const end = () => { if (para.length) html += `<p>${inline(para.join('\n')).replace(/\n/g, '<br>')}</p>`; para = []; };
      const close = () => { if (list) html += `</${list}>`; list = null; };
      lines.forEach(l => {
        const b = l.match(/^\s*(?:([-*])|\d+\.)\s+(.*)$/), h = l.match(/^#{1,4}\s+(.*)$/);
        if (b) { end(); const tag = b[1] ? 'ul' : 'ol'; if (list !== tag) { close(); html += `<${tag}>`; list = tag; } html += `<li>${inline(b[2])}</li>`; }
        else if (h) { end(); close(); html += `<p><b>${inline(h[1])}</b></p>`; }
        else { close(); para.push(l); }
      });
      end(); close();
      return html;
    }).join('');
  }).join('');
}

const item = (i, n) => i.who === 'you' ? `<div class="you">${esc(i.text).replace(/\n/g, '<br>')}</div>`
  : i.who === 'steps' && i.steps.length < 2 ? `<p class="did">${esc(i.text)}</p>`
  : i.who === 'steps' ? `<details class="did" id="step-${n}"><summary>${esc(i.text)}</summary><ul>${i.steps.map(s => `<li>${esc(s)}</li>`).join('')}</ul></details>`
  : i.who === 'other' ? `<p class="did">${esc(i.text)}</p>` : `<div class="said">${prose(i.text)}</div>`;

export function ask(s) {
  if (s.status !== 'waiting' || !s.can_type) return '';
  const p = s.prompt;
  if (!p) return `<div class="ask-card"><b>${asks(s)}</b><p class="small mute">This one can only be answered in the terminal.</p></div>`;
  const deny = o => /^No\b/.test(o.label), short = !p.multi && s.waiting_for === 'permission prompt';
  // A permission request has a plain yes and no, and between them longer answers that allow more.
  const pill = o => short && o.label.length < 20, first = p.options[0];
  const button = o => `<button type="button" class="${!pill(o) ? 'opt' : o === first ? 'go' : 'quiet'}" data-choice="${o.key}"${o.on === null ? '' : ` aria-pressed="${o.on}"`}>${o.on === null ? '' : `<i class="tick">${o.on ? '✓' : ''}</i>`}${esc(short ? [o.label, o.note].filter(Boolean).join(' ') : o.label)}${!short && o.note ? `<small>${esc(o.note)}</small>` : ''}</button>`;
  return `<div class="ask-card" role="group" aria-label="${esc(p.title)}"><b>${esc(p.title)}</b>${p.detail ? `<pre>${esc(p.detail)}</pre>` : ''}
    <div class="acts">${p.options.filter(pill).map(button).join('')}${short && !p.options.some(deny) ? '<button type="button" class="quiet" data-choice="cancel">Cancel</button>' : ''}</div>${p.options.filter(o => !pill(o)).map(button).join('')}${p.multi ? '<div class="acts"><button type="button" class="go" data-choice="next">Next</button></div>' : ''}</div>`;
}

const row = (s, on) => `<a class="sess" href="#agents?s=${encodeURIComponent(s.id)}"${on ? ' aria-current="true"' : ''}><b>${esc(s.name)}</b><time>${ago(s.seconds)}</time><small>${esc(s.project)}</small><small class="${s.status === 'waiting' ? 'ask' : ''}">${esc(s.status === 'waiting' ? asks(s) : s.last || state(s))}</small></a>`;
export const groups = (list, chosen) => GROUPS.map(([name, of]) => { const some = list.filter(s => of.includes(s.status)); return some.length ? `<h2>${name}</h2>${some.map(s => row(s, s.id === chosen)).join('')}` : ''; }).join('') || '<p class="empty">No Claude sessions are open.</p>';

/* Replace the contents only when they differ, and keep the keyboard where it was. */
function put(el, html) {
  if (el.dataset.html === html) return false;
  const f = el.contains(document.activeElement) && document.activeElement, at = f && (f.getAttribute('href') || f.dataset.choice);
  const open = [...el.querySelectorAll('details[open]')].map(d => d.id);
  el.innerHTML = html; el.dataset.html = html;
  open.forEach(id => { const d = document.getElementById(id); if (d) d.open = true; });
  if (at) [...el.querySelectorAll('a, button')].find(x => (x.getAttribute('href') || x.dataset.choice) === at)?.focus();
  return true;
}

function render(page, first, params) {
  page.classList.add('full');
  const id = params.s || (matchMedia('(min-width: 901px)').matches ? first.sessions[0]?.id : null);
  page.innerHTML = `<div class="agents${params.s ? ' open' : ''}"><div class="list"><h1>Agents</h1><p class="bad small" id="agProblem" hidden></p><nav id="agList" aria-label="Sessions"></nav></div>
    <section class="chat" aria-label="Session">${id ? `<header><a class="quiet back" href="#agents">All agents</a><div><h2 id="agName"></h2><small id="agState"></small></div><button type="button" class="quiet" id="agStop" hidden>Interrupt</button><button type="button" class="quiet term" id="agTerm" hidden>Show in terminal</button></header>
      <div class="talk" id="agTalk" tabindex="0" role="log" aria-label="Conversation"></div>
      <div class="foot"><div id="agAsk"></div><p class="bad small" id="agError" role="alert" hidden></p>
        <form class="reply" id="agForm" hidden><textarea id="agText" rows="1"></textarea><button class="go" type="submit">Send</button></form><p class="hint" id="agHint" hidden></p></div>` : '<p class="empty">Choose a session to read it.</p>'}</section></div>`;
  const $ = x => page.querySelector('#' + x);
  let cur = null, busy = false;
  const fit = () => { const box = $('agText'); box.style.height = 'auto'; box.style.height = Math.min(box.scrollHeight, 200) + 'px'; };

  const listed = d => { put($('agList'), groups(d.sessions, id)); $('agProblem').hidden = !d.problem; $('agProblem').textContent = d.problem; document.getElementById('status').textContent = `Updated ${clock(Date.now())}`; dispatchEvent(new CustomEvent('agents', { detail: d.sessions })); };
  const every = (ms, fn) => { const go = async () => { if (!page.isConnected) return; if (!document.hidden) await fn(); setTimeout(go, ms); }; return go; };
  const fail = m => { $('agError').hidden = !m; $('agError').textContent = m || ''; };

  function show(s) {
    cur = s;
    $('agName').textContent = s.name;
    $('agStop').hidden = !(s.can_type && s.status === 'working');
    $('agTerm').hidden = !s.can_type;
    const talk = $('agTalk'), foot = talk.scrollHeight - talk.scrollTop - talk.clientHeight < 60;
    const now = s.status === 'working' ? '<div class="now"><i></i>Working</div>' : '';
    if (put(talk, (s.items.map(item).join('') || '<p class="empty">Nothing said yet.</p>') + now) && foot) talk.scrollTop = talk.scrollHeight;
    if (put($('agAsk'), ask(s)) && foot) talk.scrollTop = talk.scrollHeight;
    const p = s.status === 'waiting' ? s.prompt : null, blocked = s.status === 'waiting' && (!p || p.multi);
    const was = $('agForm').hidden;
    $('agForm').hidden = !s.can_type || blocked;
    if (was && !$('agForm').hidden) fit();   // it has no height to measure while hidden
    $('agText').placeholder = !p ? `Message ${s.name}` : p.own ? 'Or answer in your own words' : 'Or say no, and tell it what to do instead';
    $('agText').setAttribute('aria-label', $('agText').placeholder);
    const hint = !s.can_type ? 'You can read this session but not reply here, because it is not in front in a tmux terminal.' : s.status === 'working' ? 'It reads your message at its next step.' : '';
    $('agHint').hidden = !hint; $('agHint').textContent = hint;
  }
  const label = s => { $('agState').textContent = `${s.project}${s.account && s.account !== 'bain' ? `, ${s.account} account` : ''}. ${state(s)}`; };

  async function talk() {
    if (busy) return;
    try {
      const s = await call(`/${encodeURIComponent(id)}?version=${cur?.version || ''}`);
      if (!page.isConnected || busy) return;
      if (s.same) cur.seconds = s.seconds; else show(s);
      label(cur);
      if (lost) { lost = false; fail(''); }
    } catch (e) {
      lost = true;
      fail(e.message);
      if (e.gone) { $('agForm').hidden = $('agStop').hidden = $('agTerm').hidden = true; put($('agAsk'), ''); }
    }
  }
  let lost = false;

  async function act(action, body = {}) {
    if (busy) return false;
    busy = true; fail('');
    page.querySelectorAll('.chat button').forEach(b => { b.disabled = true; });
    let ok = false;
    try { await call(`/${encodeURIComponent(id)}/${action}`, body); ok = true; } catch (e) { fail(e.message); }
    page.querySelectorAll('.chat button').forEach(b => { b.disabled = false; });
    busy = false;
    setTimeout(talk, 300);
    return ok;
  }

  listed(first);
  every(LIST_MS, async () => { try { listed(await agentList()); } catch (e) { $('agProblem').hidden = false; $('agProblem').textContent = `The list is not up to date: ${e.message}`; } })();
  if (!id) return;
  const box = $('agText');
  box.value = drafts.get(id) || '';
  box.addEventListener('input', () => { drafts.set(id, box.value); fit(); });
  box.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); $('agForm').requestSubmit(); } });
  $('agForm').addEventListener('submit', async e => {
    e.preventDefault();
    const text = box.value.trim();
    if (text && await act('send', { text, token: cur?.prompt?.token })) { box.value = ''; drafts.delete(id); fit(); $('agTalk').scrollTop = $('agTalk').scrollHeight; }
  });
  $('agAsk').addEventListener('click', e => { const b = e.target.closest('[data-choice]'); if (b) act('answer', { token: cur.prompt.token, choice: b.dataset.choice }); });
  $('agStop').addEventListener('click', () => act('interrupt'));
  $('agTerm').addEventListener('click', () => act('terminal'));
  every(TALK_MS, talk)();
}

export default { auto: false, load: agentList, render };
