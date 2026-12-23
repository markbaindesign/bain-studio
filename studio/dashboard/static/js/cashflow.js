import { get, esc, eur, signed, shortDate, longDate, addDays, balances, sumSeries, shortfalls, label, isUpside, TIERS } from './util.js';
import { stepPath } from './charts.js';
import { controls, fxNote } from './accounts.js';

const DAYS = 40;
const KIND = { fixed: 'Bill', draw: "Owner's draw", tax: 'Tax', transfer: 'Transfer' };
const TAG = { receivable: 'good', unbilled: 'good', fixed: 'good', expected: 'good', predicted: 'warn', milestone: 'warn' };

async function load() {
  const [fin, flow, fx] = await Promise.all([get('/api/data'), get('/api/cashflow'), get('/api/fx')]);
  return { fin, flow, fx, errors: flow.errors };
}

/* Puts each item on its day, dropping to the next row when it would overlap. Items that
   would run off the right edge sit to the left of their day instead. */
export function placeChips(items, { left, dayWidth, right, measure }) {
  const rows = [];
  return items.map(u => {
    const w = measure(u) + 20, at = left + u.days * dayWidth, flip = at + w > right;
    const x = flip ? at + dayWidth - w : at;
    let row = rows.findIndex(taken => taken.every(([a, b]) => x > b + 4 || x + w < a - 4));
    if (row < 0) row = rows.push([]) - 1;
    rows[row].push([x, x + w]);
    return { u, x, w, row, flip };
  });
}

function timeline(el, upcoming, values, flow, scenario) {
  const n = Math.min(DAYS, values.length);
  const pen = document.createElement('canvas').getContext('2d');
  function draw() {
    const W = Math.max(1040, el.clientWidth - 2), L = 104, dw = (W - L) / n, X = i => L + i * dw, rh = 28;
    pen.font = `500 12.5px ${getComputedStyle(document.body).fontFamily}`;
    const text = u => `${isUpside(u, flow) && scenario === 'base' ? 'If paid: ' : ''}${label(u).replace(/ \(.*?\)/g, '')}  ${eur(u.amount)}`;
    const place = list => placeChips(list, { left: L, dayWidth: dw, right: W, measure: u => pen.measureText(text(u)).width });
    const soon = upcoming.filter(u => u.days >= 0 && u.days < n);
    const inn = place(soon.filter(u => u.type === 'income')), out = place(soon.filter(u => u.type !== 'income'));
    const tall = c => (Math.max(0, ...c.map(q => q.row)) + 1) * rh + 16;
    const y0 = 46, bh = 96, yi = y0 + bh, yo = yi + tall(inn), H = yo + tall(out);
    const s = values.slice(0, n), lo = Math.min(0, ...s), hi = Math.max(1, ...s), y = v => y0 + 26 + (hi - v) / (hi - lo) * (bh - 32);
    const chip = (q, top) => {
      const maybe = isUpside(q.u, flow) && scenario === 'base';
      const [c, bg] = q.u.type === 'income' ? ['var(--good)', 'var(--good-bg)'] : q.u.type === 'tax' ? ['var(--bad)', 'var(--bad-bg)'] : ['var(--ink)', 'var(--plain-bg)'];
      const t = top + 9 + q.row * rh;
      return `<g><title>${esc(`${longDate(q.u.date)}: ${label(q.u)}, ${eur(q.u.amount, 2)}, ${q.u.account || 'no account'}`)}</title>
        <rect x="${q.x + .5}" y="${t}" width="${q.w - 1}" height="23" rx="5" fill="${maybe ? 'var(--bg)' : bg}" ${maybe ? `stroke="${c}" stroke-dasharray="3 3"` : ''}/>
        <rect x="${q.flip ? q.x + q.w - 3 : q.x}" y="${t}" width="3" height="23" fill="${c}"/>
        <text x="${q.x + 10}" y="${t + 16}" font-weight="500" style="fill:${c}" xml:space="preserve">${esc(text(q.u))}</text></g>`;
    };
    const dates = [...Array(n)].map((_, i) => addDays(i));
    const months = dates.map((d, i) => i === 0 || d.getDate() === 1 ? [i, d] : null).filter(Boolean)
      .filter(([i], k, a) => !a[k + 1] || (a[k + 1][0] - i) * dw > 80);
    el.innerHTML = `<svg width="${W}" height="${H}" role="img" aria-label="Money in and out by day to ${longDate(dates.at(-1))}. The tables below give every figure." style="display:block">
      ${dates.map((d, i) => `${d.getDay() % 6 ? '' : `<rect x="${X(i)}" y="${y0}" width="${dw}" height="${H - y0}" fill="var(--weekend)"/>`}${i ? '' : `<circle cx="${X(0) + dw / 2}" cy="32" r="11" fill="var(--accent)"/>`}<text class="dim" x="${X(i) + dw / 2}" y="36.5" text-anchor="middle" ${i ? '' : 'style="fill:var(--on-accent);font-weight:600"'}>${d.getDate()}</text>`).join('')}
      ${months.map(([i, d]) => `<text x="${X(i) + 5}" y="15" font-weight="600">${d.toLocaleDateString('en-GB', { month: 'long' })}</text>`).join('')}
      ${[y0, yi, yo].map(v => `<line x2="${W}" y1="${v}" y2="${v}" stroke="var(--line)"/>`).join('')}
      <text x="16" y="${y0 + 24}" font-weight="600">Balance</text><text class="dim" x="16" y="${y0 + 42}">combined</text>
      <text x="16" y="${yi + 25}" font-weight="600">Money in</text><text x="16" y="${yo + 25}" font-weight="600">Money out</text>
      <path d="${stepPath(s, X, y)}H${W}V${y(0)}H${L}Z" fill="var(--accent)" opacity=".1"/><path d="${stepPath(s, X, y)}H${W}" fill="none" stroke="var(--accent)" stroke-width="2"/>
      <text x="${L + 6}" y="${y(s[0]) - 7}" font-weight="600">${eur(s[0])}</text><text x="${W - 8}" y="${y(Math.max(...s.slice(-3))) - 7}" text-anchor="end" font-weight="600">${eur(s.at(-1))}</text>
      ${inn.map(q => chip(q, yi)).join('')}${out.map(q => chip(q, yo)).join('')}</svg>`;
  }
  let was = 0;
  new ResizeObserver(() => { if (el.clientWidth && el.clientWidth !== was) { was = el.clientWidth; draw(); } }).observe(el);
  document.fonts?.ready.then(() => el.isConnected && draw());   // chip widths depend on the real font
}

function verdict(flow, scenario) {
  const short = shortfalls(flow, scenario), other = shortfalls(flow, scenario === 'base' ? 'all' : 'base');
  // The first dip can be cents and the low much deeper, so give both.
  const rows = short.map(f => {
    const a = flow[scenario].accounts.find(x => x.name === f.account);
    const low = a?.rows.reduce((m, r) => r.balance < m.balance ? r : m, a.rows[0]);
    const deeper = low && low.balance < f.balance - .005 ? ` Its lowest point is ${eur(low.balance, 2)} on ${shortDate(low.date)}, after ${esc(low.label)}.` : '';
    return `<p><b class="bad">${esc(f.name)} goes below zero on ${longDate(f.date)}</b><br>${eur(f.balance, 2)} after ${esc(f.label)}.${deeper}</p>`;
  }).join('') || `<p><b class="good">Every account stays above zero to ${longDate(flow.window_end)}.</b></p>`;
  const note = scenario === 'base'
    ? (other.length ? 'It is still short even if predicted income and milestones are paid.' : short.length ? 'It is covered if predicted income and milestones are paid.' : '')
    : (other.length ? 'This depends on predicted income and milestones. The base case alone runs short.' : 'The base case alone also stays above zero.');
  const missing = flow.income_sources_missing.length ? `<p class="bad">Income is incomplete: ${esc(flow.income_sources_missing.join(', '))} did not load.</p>` : '';
  return `${rows}<p style="margin-top:8px">${note}</p>${missing}<p class="small mute" style="margin-top:12px">BBVA and Wise EUR are topped up from Wise USD on the day. You make the BBVA transfer; Wise converts to EUR by itself.</p>`;
}

// The server's note: the amount in its own currency, a changed price, or nothing.
export const noted = r => esc(r.label) + (r.note ? `<small>${esc(r.note[0].toUpperCase() + r.note.slice(1))}</small>` : '');

function render(el, { fin, flow, fx }, params) {
  const scenario = params.scenario === 'all' ? 'all' : 'base', sc = flow[scenario];
  const accts = balances(flow, scenario), total = sumSeries(accts), upcoming = fin.gnucash.upcoming;
  const span = Math.min(DAYS, total.length || DAYS), end = shortDate(addDays(span - 1));
  const soon = upcoming.filter(u => u.days < span), sum = a => a.reduce((s, u) => s + u.amount, 0);
  const tiers = Object.keys(TIERS).filter(t => flow.income_by_tier[t] !== undefined);
  el.innerHTML = `<div class="stats"><h1>Cashflow</h1>
      <div class="stat"><small>In by ${end}</small><b class="good">${eur(sum(soon.filter(u => u.type === 'income' && (scenario === 'all' || !isUpside(u, flow)))))}</b></div>
      <div class="stat"><small>Out by ${end}</small><b>${eur(sum(soon.filter(u => u.type !== 'income')))}</b></div>
      ${controls('#finance/cashflow', params, false)}</div>
    ${total.length ? '<div class="timeline" id="timeline" tabindex="0" role="region" aria-label="Timeline"></div>' : '<p class="empty">No bills or income in the forecast.</p>'}
    <section class="two"><div><h2>To ${longDate(flow.window_end)}</h2>${verdict(flow, scenario)}</div>
      <div><h2>Expected income</h2><table><thead><tr><th>Kind</th><th>Counts in</th><th class="num">Total</th></tr></thead><tbody>
      ${tiers.map(t => `<tr><td><span class="tag ${TAG[t]}">${TIERS[t]}</span></td><td>${t === 'expected' || flow.base_tiers.includes(t) ? 'Base' : 'Upside only'}</td><td class="num">${eur(flow.income_by_tier[t], 2)}</td></tr>`).join('') || '<tr><td colspan="3" class="mute">No income expected</td></tr>'}</tbody></table></div></section>
    <section><h2>Every movement, by account</h2>${accts.map((a, i) => `<details id="acct-${esc(a.name.replace(/\W/g, '-'))}"><summary>${esc(a.name)}<span>${eur(a.start, 2)} now</span><span>${eur(a.values.at(-1), 2)} at the end</span></summary><div class="scroll"><table>
      <thead><tr><th>Date</th><th>What</th><th>Kind</th><th class="num">Amount</th><th class="num">Balance</th></tr></thead><tbody>
      ${a.rows.map(r => `<tr class="${r.shortfall ? 'short' : ''}"><td>${shortDate(r.date)}</td><td>${noted(r)}</td><td>${esc((r.amount > 0 && TIERS[r.type]) || KIND[r.type] || r.type)}</td><td class="num ${r.amount > 0 ? 'good' : ''}">${signed(r.amount, 2)}</td><td class="num ${r.balance < -.005 ? 'bad' : ''}">${eur(r.balance, 2)}${r.shortfall ? ', first dip' : ''}</td></tr>`).join('')}</tbody></table></div></details>`).join('')}</section>
    ${sc.unassigned.length ? `<section><h2>No account set</h2><table><thead><tr><th>Date</th><th>What</th><th>Kind</th><th class="num">Amount</th></tr></thead><tbody>${sc.unassigned.map(u => `<tr><td>${shortDate(u.date)}</td><td>${noted(u)}</td><td>${esc(TIERS[u.type] || KIND[u.type] || u.type)}</td><td class="num">${eur(u.amount, 2)}</td></tr>`).join('')}</tbody></table></section>` : ''}
    ${fxNote(fx)}`;
  if (total.length) timeline(el.querySelector('#timeline'), upcoming, total, flow, scenario);
}
export default { load, render };
