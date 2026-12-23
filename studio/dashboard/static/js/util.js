export const esc = v => String(v ?? '').replace(/[&<>"']/g, c =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

const num = (n, d) => Math.abs(n).toLocaleString('en-GB', { minimumFractionDigits: d, maximumFractionDigits: d });
// Amounts that round to nothing lose their sign, so −0.001 is not shown as −€0.
const neg = (n, d) => Math.round(n * 10 ** d) < 0;
export const eur = (n, d = 0) => n == null ? 'unknown' : (neg(n, d) ? '−' : '') + '€' + num(n, d);
export const signed = (n, d = 0) => (neg(n, d) ? '−' : '+') + '€' + num(n, d);
export const native = (n, cur) => (neg(n, 2) ? '−' : '') + ({ USD: '$', GBP: '£', EUR: '€' }[cur] || cur + ' ') + num(n, 2);
export const hours = (h, d = 1) => h == null ? 'unknown' : (neg(h, d) ? '−' : '') + num(h, d) + 'h';
export const plural = (n, one, many = one + 's') => `${n} ${n === 1 ? one : many}`;

export const midnight = () => { const d = new Date(); d.setHours(0, 0, 0, 0); return d; };
const parse = iso => new Date(iso.length === 10 ? iso + 'T00:00:00' : iso);
export const addDays = n => { const d = midnight(); d.setDate(d.getDate() + n); return d; };
export const dayIndex = iso => Math.round((parse(iso) - midnight()) / 864e5);
export const isoToday = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`; };
const fmtDate = opts => v => (v instanceof Date ? v : parse(v)).toLocaleDateString('en-GB', opts);
export const shortDate = fmtDate({ day: 'numeric', month: 'short' });
export const longDate = fmtDate({ day: 'numeric', month: 'long' });
export const weekdayDate = fmtDate({ weekday: 'short', day: 'numeric', month: 'short' });
export const when = v => v ? new Date(v).toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }) : 'never';
export const clock = v => new Date(v).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });

/* When the data was made, not when the page fetched it: a snapshot from a collector that
   stopped must look old. The date is added when it is not today. */
export const dataTime = v => new Date(v).toDateString() === new Date().toDateString() ? clock(v) : when(v);

export async function get(url) {
  const r = await fetch(url);
  let body;
  try { body = await r.json(); } catch (e) { throw new Error(`${url} answered ${r.status}`); }
  if (!r.ok || body.error) {
    throw new Error(body.error || (body.errors || []).map(e => `${e.source}: ${e.message}`).join('. ') || `${url} answered ${r.status}`);
  }
  return body;
}

export function accountName(raw) {
  const n = raw.replace(/^.*:/, '').replace(/ \.\.\.\d+$/, '');
  const m = n.match(/^(Wise Business|Wise Main|BBVA|PayPal) \((\w+)\)$/);
  if (!m) return n;
  return { 'Wise Business': `Wise ${m[2]}`, 'Wise Main': `Wise personal ${m[2]}` }[m[1]] || m[1];
}

// Colour belongs to the account, not to its position, so hiding one never recolours the rest.
export const ACCOUNT_COLOURS = { 'Wise USD': 'var(--s1)', BBVA: 'var(--s2)', 'Wise GBP': 'var(--s3)' };

/* End-of-day balance for every day of the forecast, per account. */
export function balances(cashflow, scenario) {
  const last = dayIndex(cashflow.window_end);
  return cashflow[scenario].accounts.map(a => {
    const byDay = new Map(a.rows.map(r => [Math.max(0, dayIndex(r.date)), r.balance]));
    const values = [];
    let bal = a.start;
    for (let i = 0; i <= last; i++) { if (byDay.has(i)) bal = byDay.get(i); values.push(bal); }
    const name = accountName(a.name);
    return { name, raw: a.name, start: a.start, values, rows: a.rows, colour: ACCOUNT_COLOURS[name] || 'var(--dot)' };
  });
}
/* First dip of each account, soonest first. The projection also reports dips after the
   window it draws; those are left out so the words match the chart. */
export const shortfalls = (cashflow, scenario = 'base') => cashflow[scenario].shortfalls
  .filter(s => s.date <= cashflow.window_end)
  .map(s => ({ ...s, name: accountName(s.account) }))
  .sort((a, b) => a.date.localeCompare(b.date));
export const sumSeries = accts => (accts[0]?.values || []).map((_, i) => accts.reduce((s, a) => s + a.values[i], 0));
export const lowest = a => { const v = Math.min(...a.values); return { value: v, day: a.values.indexOf(v) }; };
export const lowestText = a => {
  const l = lowest(a);
  return `${eur(l.value, 2)}, ${l.day ? shortDate(addDays(l.day)) : 'today'}`;
};

export const TIERS = {
  receivable: 'Invoices sent', unbilled: 'Unbilled hours', fixed: 'Fixed recurring',
  expected: 'Expected, entered by hand', predicted: 'Predicted', milestone: 'Milestones',
};
/* Income outside the base case: it only counts "with upside". */
export const isUpside = (u, cashflow) => u.type === 'income' && !!u.tier && !cashflow.base_tiers.includes(u.tier);
export const label = u => u.label.replace(/^AR: /, '').replace(/^Unbilled: /, 'Unbilled, ').replace(/ \| /g, ', ');
export const link = (hash, text, on) => `<a href="${hash}"${on ? ' aria-current="true"' : ''}>${text}</a>`;
