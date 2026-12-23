import { get, esc, eur, native, hours, plural, shortDate, isoToday } from './util.js';
import { columnChart } from './charts.js';
import { fxNote } from './accounts.js';

const month = (m, opts) => new Date(m + '-01T00:00:00').toLocaleDateString('en-GB', opts);
const thousands = (v, exact) => exact ? eur(v) : v ? `€${v / 1000}k` : '€0';
const load = () => get('/api/data');

function invoices(h) {
  const list = h.invoices || [];
  if (!list.length) return '<p class="empty">No open invoices.</p>';
  return `<table><thead><tr><th>Client</th><th>Due</th><th class="num">Amount</th></tr></thead><tbody>${list.map(i => `<tr><td>${esc(i.client)}<small>Invoice ${esc(i.number)}</small></td>
    <td>${i.due_date ? shortDate(i.due_date) : 'No date'} ${i.due_date && i.due_date < isoToday() ? '<span class="tag bad">Overdue</span>' : ''}</td>
    <td class="num">${native(i.due_amount, i.currency)}${i.currency === 'EUR' ? '' : `<small>${eur(i.due_amount_eur, 2)}</small>`}${i.due_amount !== i.amount ? `<small>of ${native(i.amount, i.currency)}</small>` : ''}</td></tr>`).join('')}
    <tr class="total"><td>Total owed to you</td><td></td><td class="num">${eur(h.invoice_total, 2)}</td></tr></tbody></table>`;
}

function toInvoice(h) {
  const u = h.uninvoiced || {}, rows = [...(u.by_project || []), ...(u.partial || [])];
  if (u.error) return `<p class="bad">Harvest did not return this: ${esc(u.error)}</p>`;
  if (!rows.length) return '<p class="empty">Nothing left to invoice.</p>';
  return `<table><thead><tr><th>Project</th><th class="num">Hours</th><th class="num">Amount</th></tr></thead><tbody>${rows.map(p => `<tr><td>${esc(p.project)} ${p.is_partial ? '<span class="tag">Part invoiced</span>' : '<span class="tag good">Ready</span>'}<small>${esc(p.client)}</small></td><td class="num">${hours(p.uninvoiced_hrs)}</td><td class="num">${native(p.uninvoiced, p.currency)}${p.currency === 'EUR' ? '' : `<small>${eur(p.uninvoiced_eur, 2)}</small>`}</td></tr>`).join('')}
    <tr class="total"><td>Ready now</td><td></td><td class="num">${eur(u.total_eur, 2)}</td></tr></tbody></table>`;
}

function projects(h) {
  const all = h.projects || [], list = all.filter(p => p.is_billable || p.month_hours || p.budget).sort((a, b) => b.month_hours - a.month_hours || a.name.localeCompare(b.name));
  if (!list.length) return '<p class="empty">No active client projects.</p>';
  return `<div class="scroll"><table><thead><tr><th>Project</th><th class="num">Hours this month</th><th>Budget</th></tr></thead><tbody>${list.map(p => {
    const money = /cost|fee/.test(p.budget_by || ''), f = v => money ? native(v, p.client_currency) : hours(v), pct = p.budget_pct || 0;
    return `<tr><td>${esc(p.name)}<small>${esc(p.client)}</small></td><td class="num">${p.month_hours ? hours(p.month_hours) : '<span class="mute">None</span>'}</td>
      <td style="width:38%">${p.budget && p.budget_spent ? `<div class="bar" style="margin:4px 0"><i class="${pct > 90 ? 'bad' : pct > 70 ? 'warn' : ''}" style="width:${Math.min(100, pct)}%"></i></div><small>${f(p.budget_spent)} of ${f(p.budget)}, ${f(p.budget_remaining)} left</small>` : p.budget ? f(p.budget) : '<span class="mute">Not set</span>'}</td></tr>`;
  }).join('')}</tbody></table></div>`;
}

function spending(cats) {
  // Tax and bad debt are left out: they are not running costs and dwarf everything else.
  const rows = Object.entries(cats || {}).filter(([k]) => !['Taxes', 'Bad Debt'].includes(k)).sort((a, b) => b[1] - a[1]);
  const max = rows[0]?.[1] || 1, total = rows.reduce((s, [, v]) => s + v, 0);
  return `<table><tbody>${rows.map(([k, v]) => `<tr><td>${esc(k)}</td><td style="width:45%"><div class="bar" style="margin:0"><i style="width:${v / max * 100}%"></i></div></td><td class="num">${eur(v)}</td><td class="num mute">${Math.round(v / total * 100)}%</td></tr>`).join('')}</tbody></table>`;
}

function render(el, d) {
  const g = d.gnucash || {}, h = d.harvest || {}, pl = g.monthly_pl || [], off = h.configured === false || h.error;
  const why = `<p class="empty">${h.error ? `Harvest did not answer: ${esc(h.error)}` : 'Add HARVEST_TOKEN and HARVEST_ACCOUNT_ID to studio/.env to see this.'}</p>`;
  const over = pl.filter(m => m.income >= g.breakeven_allin).length;
  const recent = pl.filter(m => m.month < isoToday().slice(0, 7)).slice(-3), avg = recent.reduce((s, m) => s + m.income, 0) / (recent.length || 1);
  el.innerHTML = `<div class="stats"><h1>Income and projects</h1>
      <div class="stat"><small>Average income, last 3 full months</small><b>${eur(avg)}</b></div><div class="stat"><small>Break-even a month</small><b>${eur(g.breakeven_allin)}</b></div></div>
    <section class="two"><div><h2>Open invoices</h2>${off ? why : invoices(h)}</div><div><h2>Left to invoice</h2>${off ? why : toInvoice(h)}</div></section>
    <section><h2>Income and outgoings by month</h2><p class="small mute">Income reached break-even in ${plural(over, 'month')} of ${pl.length}. Outgoings include the owner's draw.</p>
      <div class="legend" style="margin-top:8px"><span><i class="key" style="background:var(--s1)"></i>Income</span><span><i class="key" style="background:var(--s2)"></i>Outgoings</span><span>Dashed line: break-even</span></div><div class="chart" id="pl"></div></section>
    <section class="two"><div><h2>Active projects</h2>${off ? why : projects(h)}</div><div><h2>Spending by category, 2025</h2><p class="small mute">Without tax and bad debt</p>${spending(g.cat_exp)}</div></section>
    ${d.fx?.USD_TO_EUR ? fxNote(d.fx) : ''}`;
  if (pl.length) columnChart(el.querySelector('#pl'), {
    groups: pl.map(m => ({ label: month(m.month, { month: 'short' }) + (m.month.endsWith('-01') ? ` ${m.month.slice(0, 4)}` : ''), title: month(m.month, { month: 'long', year: 'numeric' }),
      values: [{ name: 'Income', value: m.income, colour: 'var(--s1)' }, { name: 'Outgoings', value: m.expenses + m.draw, colour: 'var(--s2)' }] })),
    target: { name: 'Break-even', value: g.breakeven_allin }, format: thousands, height: 270,
    summary: `Monthly income and outgoings since ${month(pl[0].month, { month: 'long', year: 'numeric' })}`,
  });
}
export default { load, render };
