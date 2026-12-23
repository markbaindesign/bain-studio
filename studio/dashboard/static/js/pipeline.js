import { get, esc, shortDate, dayIndex, plural, link } from './util.js';

const STATUS = { pending: 'Pending', nudged: 'Nudged', proposal_sent: 'Sent', waiting: 'Waiting', interview: 'Interview', won: 'Won', lost: 'Lost', rejected: 'Rejected' };
const TONE = { won: 'good', interview: 'good', proposal_sent: 'good', waiting: 'warn', lost: 'bad', rejected: 'bad' };
const SCORES = { all: ['Any score', () => true], high: ['8 and up', s => s >= 8], mid: ['5 to 7', s => s >= 5 && s < 8], low: ['Under 5', s => s < 5] };
const statusOf = b => b.interview && b.applied ? 'interview' : b.status;
const budgetMin = s => parseInt((String(s || '').match(/[\d,]+/) || ['0'])[0].replace(/,/g, ''), 10) || 0;
const day = v => { if (!v) return ''; const d = v.slice(0, 10), n = dayIndex(d); return Number.isNaN(n) ? '' : n === 0 ? 'Today' : n === -1 ? 'Yesterday' : shortDate(d); };
const days = p => p.days === '30' ? '30' : '7';
// Titles and links come from job posts: only a real web address becomes a link.
const title = b => /^https?:\/\//.test(b.url || '') ? `<a href="${esc(b.url)}" target="_blank" rel="noopener">${esc(b.title)}</a>` : esc(b.title);

async function load(p) {
  const [status, briefs] = await Promise.all([get(`/api/pipeline?days=${days(p)}`), get('/api/pipeline/briefs')]);
  return { status, briefs: Array.isArray(briefs) ? briefs : [] };
}

function render(el, d, params) {
  const f = d.status.funnel || {}, o = d.status.outcomes || {}, c = d.status.connects || {};
  const st = STATUS[params.status] ? params.status : 'all', sc = SCORES[params.score] ? params.score : 'all';
  const href = ch => { const q = new URLSearchParams(Object.entries({ ...params, ...ch }).filter(([k, v]) => v !== { status: 'all', score: 'all', days: '7' }[k])); return '#pipeline' + (q.size ? '?' + q : ''); };
  const rows = d.briefs.filter(b => (st === 'all' || statusOf(b) === st) && SCORES[sc][1](b.score))
    .sort((a, b) => b.score - a.score || budgetMin(b.budget) - budgetMin(a.budget) || a.hours - b.hours);
  const inPlay = d.briefs.filter(b => ['pending', 'nudged', 'proposal_sent'].includes(b.status));
  const sent = c.count ?? (c.per_proposal || []).length, spent = c.total_spent ?? 0;
  const n = v => v ?? 0;

  el.innerHTML = `<div class="stats"><h1>Pipeline</h1>
      <div class="stat"><small>In play</small><b>${inPlay.length}</b><small>${inPlay.filter(b => b.score >= 8).length} scored 8 or more, ${inPlay.filter(b => b.status === 'proposal_sent').length} sent, ${inPlay.filter(b => b.status === 'nudged').length} nudged</small></div>
      <div class="stat"><small>Won, of ${n(o.applied)} applied</small><b>${n(o.won)}</b><small>${o.applied > 0 ? `${Math.round(n(o.won) / o.applied * 100)}% win rate` : 'No applications yet'}</small></div>
      <div class="stat"><small>Connects spent</small><b>${spent}</b></div>
      <div class="segs"><div class="seg">${link(href({ days: '7' }), '7 days', days(params) === '7')}${link(href({ days: '30' }), '30 days', days(params) === '30')}</div></div></div>
    <section class="two"><div><h2>Last ${days(params)} days</h2><table><tbody>
        <tr><td>Jobs seen</td><td class="num">${n(f.seen)}</td></tr><tr><td>Passed triage</td><td class="num">${n(f.passed)}</td></tr><tr><td>Proposals sent</td><td class="num">${n(f.proposals)}</td></tr>
        <tr class="total"><td>Pass rate</td><td class="num">${n(f.pass_rate)}%</td></tr></tbody></table></div>
      <div><h2>All outcomes</h2><table><tbody>${['won', 'interview', 'waiting', 'lost', 'rejected'].map(k => `<tr><td>${STATUS[k]}</td><td class="num">${n(o[k])}</td></tr>`).join('')}</tbody></table>
        <p class="small mute" style="margin-top:8px">${sent ? `${plural(sent, 'proposal')} used connects, ${Math.round(spent / sent)} each on average.` : 'No connects recorded yet.'}</p></div></section>
    <section><div class="stats" style="margin-bottom:12px"><h2 style="margin:0">Briefs</h2><span class="mute">${rows.length} of ${d.briefs.length}</span></div>
      <div class="segs"><div class="seg">${[['all', 'All'], ...Object.entries(STATUS)].map(([k, l]) => link(href({ status: k }), l, k === st)).join('')}</div>
      <div class="seg">${Object.entries(SCORES).map(([k, [l]]) => link(href({ score: k }), l, k === sc)).join('')}</div></div>
      ${rows.length ? `<div class="scroll" style="margin-top:12px"><table><thead><tr><th>Job</th><th>Budget</th><th class="num">Score</th><th>Status</th><th class="num">Connects</th><th class="num">Applied</th><th class="num">Seen</th></tr></thead><tbody>
      ${rows.map(b => { const s = statusOf(b); return `<tr><td>${title(b)}</td><td>${!b.budget || b.budget === '—' ? '<span class="mute">Not given</span>' : esc(b.budget)}</td><td class="num"><span class="tag ${b.score >= 8 ? 'good' : b.score >= 5 ? 'warn' : 'bad'}">${esc(b.score)}</span></td><td><span class="tag ${TONE[s] || ''}">${esc(STATUS[s] || s)}</span></td>
        <td class="num" data-thread="${esc(b.thread_id)}">${b.applied ? connects(b) : ''}</td><td class="num">${day(b.applied_at)}</td><td class="num">${day(b.sent_at)}</td></tr>`; }).join('')}</tbody></table></div>`
      : `<p class="empty">No briefs match. <a href="#pipeline">Show them all</a></p>`}</section>`;

  el.addEventListener('click', e => {
    const btn = e.target.closest('.connects');
    if (btn) edit(btn.closest('td'), d.briefs.find(b => String(b.thread_id) === btn.closest('td').dataset.thread));
  });
}

// Every brief starts at 6 connects, so any other number was corrected by hand.
export const connects = b => { const set = b.connects !== 6; return `<button class="connects${set ? ' set' : ''}" type="button" title="${set ? 'Corrected by hand' : 'Default'}" aria-label="Change connects, now ${esc(b.connects)}, ${set ? 'corrected by hand' : 'the default'}">${esc(b.connects)}</button>`; };

export function edit(cell, brief) {
  cell.innerHTML = `<form class="edit"><input type="number" min="1" max="100" required value="${esc(brief.connects)}" aria-label="Connects"><button type="submit">Save</button><button type="button">Cancel</button></form>`;
  const form = cell.firstChild, input = form.querySelector('input');
  const close = () => { cell.innerHTML = connects(brief); cell.firstChild.focus(); };
  input.select();
  form.querySelector('[type=button]').onclick = close;
  // Or the last failure blocks saving the same number again. Enter clicks this too.
  form.querySelector('[type=submit]').onclick = () => input.setCustomValidity('');
  form.onkeydown = e => { if (e.key === 'Escape') close(); };
  form.onsubmit = async e => {
    e.preventDefault();
    const value = parseInt(input.value, 10);
    try {
      const r = await fetch(`/api/pipeline/connects/${encodeURIComponent(brief.thread_id)}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ connects: value }) });
      if (!r.ok) throw new Error();
      brief.connects = value;
      close();
    } catch (err) {
      input.setCustomValidity('Not saved. Check that the pipeline service is running, then save again.');
      input.reportValidity();
      input.oninput = () => input.setCustomValidity('');
    }
  };
}
export default { load, render, key: days, asOf: d => d.status.updated_at };
