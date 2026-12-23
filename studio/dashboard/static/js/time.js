import { get, esc, hours, plural, shortDate, longDate, dataTime } from './util.js';
import { columnChart } from './charts.js';

/* Hours on every retainer: all the clients in one table, and one of them in full below it.
   `#time?c=ID` says which. The three kinds are explained in retainers.py. */
const load = () => get('/api/time');
const MONTHS = [...Array(12)].map((_, i) => String(i + 1).padStart(2, '0'));
const name = (key, style = 'long') => new Date(key + '-01T00:00:00').toLocaleDateString('en-GB', { month: style });
const monthYear = key => `${name(key)} ${key.slice(0, 4)}`;
const dated = iso => `${longDate(iso)} ${iso.slice(0, 4)}`;
const h2 = v => hours(v, 2);   // small retainers are counted in minutes

export const annual = time => (time?.retainers || []).find(r => r.kind === 'annual');
export const overdrawn = r => r.kind !== 'annual' && r.left < 0;

/* KF snapshots written before the paced target existed lack the newer fields. */
function pace(d) {
  const target = d.paced_monthly_target ?? d.monthly_hours_target;
  return { target, left: d.month_hours_remaining ?? Math.max(target - d.month_hours_logged, 0),
    ok: d.month_expected_by_today === undefined ? d.month_variance >= 0 : d.month_hours_logged >= d.month_expected_by_today };
}

/* One line of the table: the period, hours used in it, hours left, and how that stands. */
export function summary(r) {
  if (r.kind === 'annual') {
    const p = pace(r);
    return { period: name(r.current_month), used: hours(r.month_hours_logged), left: `${hours(p.left)} to work`, ok: p.ok, state: p.ok ? 'On pace' : 'Behind pace' };
  }
  const state = overdrawn(r) ? 'Overdrawn' : r.left === 0 ? 'Used up' : 'In credit', ok = r.left >= 0;
  if (r.kind === 'prepaid') return { period: `Since ${dated(r.since)}`, used: h2(r.used), left: h2(r.left), ok, state };
  const c = r.cycles.at(-1);
  if (!c) return { period: `Starts ${longDate(r.next_topup)}`, used: h2(0), left: h2(0), ok: true, state: 'Not started' };
  return { period: `${shortDate(c.start)} to ${shortDate(c.end)}`, used: h2(c.used), left: h2(r.left), ok, state };
}

export function table(list, chosen) {
  return `<table><thead><tr><th>Client</th><th>Period</th><th class="num">Used</th><th class="num">Left</th><th>Status</th></tr></thead><tbody>
    ${list.map(r => { const s = summary(r); return `<tr${r.id === chosen ? ' class="chosen"' : ''}><td><a href="#time?c=${encodeURIComponent(r.id)}"${r.id === chosen ? ' aria-current="true"' : ''}>${esc(r.name)}</a></td><td>${s.period}</td><td class="num">${s.used}</td><td class="num">${s.left}</td><td class="${s.ok ? 'good' : 'bad'}">${s.state}</td></tr>`; }).join('')}</tbody></table>`;
}

const notCounted = r => [r.free ? `${h2(r.free)} of free work` : '', r.before ? `${h2(r.before)} logged before it started` : ''].filter(Boolean).join(' and ');
const extra = r => notCounted(r) ? `<p class="small mute" style="margin-top:8px">Not counted: ${notCounted(r)}.</p>` : '';
const balance = r => `<div class="stat lead"><b class="${r.left < 0 ? 'bad' : ''}">${h2(Math.abs(r.left))}</b> ${r.left < 0 ? 'over' : 'left'}</div>`;
const share = (used, of, over) => `<div class="bar"><i class="${over ? 'bad' : ''}" style="width:${of > 0 ? Math.min(100, used / of * 100) : 100}%"></i></div>`;

function bank(el, r) {
  const c = r.cycles.at(-1);
  if (!c) { el.innerHTML = `<p>The first ${h2(r.hours_month)} are added on ${longDate(r.next_topup)}.</p>${extra(r)}`; return; }
  const total = r.cycles.reduce((s, x) => s + x.used, 0), had = c.opening + c.added;
  el.innerHTML = `<div class="two"><div><h3>Now</h3>${balance(r)}${share(c.used, had, r.left < 0)}
      <p>${h2(c.used)} used of ${h2(had)} since ${longDate(c.start)}: ${h2(c.added)} added that day and ${h2(Math.abs(c.opening))} ${c.opening < 0 ? 'already overdrawn' : 'carried over'}.</p>
      <p>${h2(r.hours_month)} more on ${longDate(r.next_topup)}.</p></div>
    <div><h3>Since ${dated(r.cycles[0].start)}</h3><div class="stat lead"><b>${h2(total)}</b> used</div>
      <p>${h2(r.cycles.length * r.hours_month)} paid for, ${h2(r.hours_month)} a month. Unused hours carry over.</p>${extra(r)}</div></div>
    <section><h3>Hours by cycle</h3><p class="small mute">Dashed line: ${h2(r.hours_month)} added each month</p><div class="chart" id="timeChart"></div></section>
    <section><table><thead><tr><th>Cycle</th><th class="num">Carried over</th><th class="num">Added</th><th class="num">Used</th><th class="num">Left</th></tr></thead><tbody>
      ${[...r.cycles].reverse().map((x, i) => `<tr><td>${shortDate(x.start)} to ${shortDate(x.end)}${i ? '' : ' <span class="tag">Now</span>'}</td><td class="num">${h2(x.opening)}</td><td class="num">${h2(x.added)}</td><td class="num">${h2(x.used)}</td><td class="num ${x.closing < 0 ? 'bad' : ''}">${h2(x.closing)}</td></tr>`).join('')}</tbody></table></section>`;
  const shown = r.cycles.slice(-12), empty = Array(12 - shown.length).fill({ label: '', title: 'To come', values: [{ name: 'Used', value: 0, colour: '' }] });
  columnChart(el.querySelector('#timeChart'), {
    groups: [...shown.map(x => ({ label: shortDate(x.start), title: `${shortDate(x.start)} to ${shortDate(x.end)}`, values: [{ name: 'Used', value: x.used, colour: 'var(--accent)' }] })), ...empty],
    target: { name: 'Added', value: r.hours_month }, format: (v, exact) => exact ? h2(v) : `${v}h`, summary: `Hours used in each cycle for ${r.name}`,
  });
}

function prepaid(el, r) {
  el.innerHTML = `<div class="two"><div><h3>Now</h3>${balance(r)}${share(r.used, r.bought, r.left < 0)}
      <p>${h2(r.used)} used of the ${h2(r.bought)} available on ${dated(r.since)}. Paid for in one go, so nothing is added.</p>${extra(r)}</div>
    <div>${r.months.length ? `<table><thead><tr><th>Month</th><th class="num">Used</th><th class="num">Left</th></tr></thead><tbody>
      ${[...r.months].reverse().map(m => `<tr><td>${monthYear(m.month)}</td><td class="num">${h2(m.used)}</td><td class="num ${m.left < 0 ? 'bad' : ''}">${h2(m.left)}</td></tr>`).join('')}</tbody></table>` : '<p class="empty">Nothing used yet.</p>'}</div></div>`;
}

function render(el, d, params) {
  const r = d.retainers.find(x => x.id === params.c) || d.retainers[0];
  if (!r) { el.innerHTML = '<h1>Time</h1><p class="empty">No retainer could be loaded.</p>'; return; }
  el.innerHTML = `<h1 class="sr">Time</h1>${table(d.retainers, r.id)}<section><h2>${esc(r.name)}</h2><div id="timeDetail"></div></section>`;
  ({ annual: year, bank, prepaid })[r.kind](el.querySelector('#timeDetail'), r);
}

/* Hours owed over a year, with last year's difference carried over. */
function year(el, d) {
  const { target, left: monthLeft, ok: monthOk } = pace(d), yearHours = d.adjusted_annual_target ?? d.annual_hours_target;
  const yearLeft = d.year_hours_remaining ?? Math.max(yearHours - d.year_hours_logged, 0);
  const owed = d.owed_at_month_start, carry = d.carry_over_hours ?? 0, mon = name(d.current_month);
  const yearOk = owed === undefined ? d.year_variance >= 0 : owed <= 0;
  const bar = (v, of, ok, mark, title) => `<div class="bar"><i class="${ok ? 'good' : 'bad'}" style="width:${Math.min(100, v / of * 100)}%"></i>${mark == null ? '' : `<u style="left:${Math.min(100, mark / of * 100)}%" title="${esc(title)}"></u>`}</div>`;
  const rows = MONTHS.map(m => {
    const key = `${d.year}-${m}`, cur = key === d.current_month, future = key > d.current_month;
    return { key, cur, future, logged: d.by_month?.[key] || 0, target: cur || future ? target : d.monthly_hours_target };
  });

  el.innerHTML = `<div class="two">
    <div><h3>${mon}</h3><div class="stat lead"><b>${hours(monthLeft)}</b> left</div>${bar(d.month_hours_logged, target, monthOk, d.month_expected_by_today, `${hours(d.month_expected_by_today)} expected by today`)}
      <p>${hours(d.month_hours_logged)} logged of ${hours(target)}. <b class="${monthOk ? 'good' : 'bad'}">${monthOk ? 'On pace' : 'Behind pace'}</b>${d.month_expected_by_today === undefined ? '' : `, with ${hours(d.month_expected_by_today)} expected by today`}.</p>
      ${d.month_days_left === undefined ? '' : `<p>${plural(d.month_days_left, 'day')} left, about ${hours(d.month_daily_pace)} a day.</p>`}
      ${d.months_remaining ? `<p class="small mute" style="margin-top:8px">The target is the ${hours(yearHours)} for the year, less ${hours(d.completed_hours)} done before ${mon}, over ${plural(d.months_remaining, 'month')} left. The base rate is ${hours(d.monthly_hours_target)} a month.</p>` : ''}</div>
    <div><h3>${d.year}</h3><div class="stat lead"><b>${hours(yearLeft)}</b> left</div>${bar(d.year_hours_logged, yearHours, yearOk, d.year_target_to_date, `${hours(d.year_target_to_date)} is on track by the end of ${mon}`)}
      <p>${hours(d.year_hours_logged)} logged of ${hours(yearHours)}, worth $${Math.round(d.rate_usd * yearHours).toLocaleString('en-GB')}.</p>
      ${owed === undefined ? '' : `<p><b class="${yearOk ? 'good' : 'bad'}">${owed > 0 ? `${hours(owed)} of catch-up owed` : `${hours(-owed)} ahead`}</b> at the start of ${mon}.</p>`}
      ${carry ? `<p class="small mute" style="margin-top:8px">${hours(Math.abs(carry))} ${carry < 0 ? 'credit' : 'owed'} carried over from ${d.carry_over_from_year}, when ${hours(d.prev_year_logged)} of ${hours(d.prev_year_target)} were logged. That moves the year from ${hours(d.annual_hours_target)} to ${hours(yearHours)}.</p>` : ''}</div></div>
    <section><h3>Hours by month</h3><p class="small mute">Dashed line: base rate of ${hours(d.monthly_hours_target)}</p><div class="chart" id="timeChart"></div></section>
    <section><table><thead><tr><th>Month</th><th class="num">Logged</th><th class="num">Target</th><th class="num">Difference</th></tr></thead><tbody>
      ${rows.map(r => `<tr class="${r.future ? 'mute' : ''}"><td>${name(r.key)}${r.cur ? ' <span class="tag">Now</span>' : ''}</td><td class="num">${r.future ? 'To come' : hours(r.logged)}</td><td class="num">${hours(r.target)}</td><td class="num ${r.future ? '' : r.logged >= r.target ? 'good' : 'bad'}">${r.future ? '' : (r.logged >= r.target ? '+' : '') + hours(r.logged - r.target)}</td></tr>`).join('')}</tbody></table>${d.generated_at ? `<p class="small mute" style="margin-top:8px">Collected once a day, last ${dataTime(d.generated_at)}.</p>` : ''}</section>`;
  columnChart(el.querySelector('#timeChart'), {
    groups: rows.map(r => ({ label: name(r.key, 'short'), title: name(r.key), values: [{ name: 'Logged', value: r.logged, colour: r.logged >= d.monthly_hours_target ? 'var(--bar-on)' : 'var(--bar-off)' }] })),
    target: { name: 'Base rate', value: d.monthly_hours_target }, format: (v, exact) => exact ? hours(v) : `${v}h`, summary: `Hours logged each month of ${d.year}`,
  });
}
export default { load, render };
