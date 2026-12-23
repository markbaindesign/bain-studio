import { get, esc, hours, plural } from './util.js';
import { columnChart } from './charts.js';

const load = () => get('/api/kf');
const MONTHS = [...Array(12)].map((_, i) => String(i + 1).padStart(2, '0'));
const name = (key, style = 'long') => new Date(key + '-01T00:00:00').toLocaleDateString('en-GB', { month: style });

function render(el, d) {
  // Snapshots written before the paced target existed lack the newer fields.
  const target = d.paced_monthly_target ?? d.monthly_hours_target, year = d.adjusted_annual_target ?? d.annual_hours_target;
  const yearLeft = d.year_hours_remaining ?? Math.max(year - d.year_hours_logged, 0), monthLeft = d.month_hours_remaining ?? Math.max(target - d.month_hours_logged, 0);
  const owed = d.owed_at_month_start, carry = d.carry_over_hours ?? 0, mon = name(d.current_month);
  const yearOk = owed === undefined ? d.year_variance >= 0 : owed <= 0;
  const monthOk = d.month_expected_by_today === undefined ? d.month_variance >= 0 : d.month_hours_logged >= d.month_expected_by_today;
  const bar = (v, of, ok, mark, title) => `<div class="bar"><i class="${ok ? 'good' : 'bad'}" style="width:${Math.min(100, v / of * 100)}%"></i>${mark == null ? '' : `<u style="left:${Math.min(100, mark / of * 100)}%" title="${esc(title)}"></u>`}</div>`;
  const rows = MONTHS.map(m => {
    const key = `${d.year}-${m}`, cur = key === d.current_month, future = key > d.current_month;
    return { key, cur, future, logged: d.by_month?.[key] || 0, target: cur || future ? target : d.monthly_hours_target };
  });

  el.innerHTML = `<h1 class="sr">KF hours</h1><section class="two">
    <div><h2>${mon}</h2><div class="stat lead"><b>${hours(monthLeft)}</b> left</div>${bar(d.month_hours_logged, target, monthOk, d.month_expected_by_today, `${hours(d.month_expected_by_today)} expected by today`)}
      <p>${hours(d.month_hours_logged)} logged of ${hours(target)}. <b class="${monthOk ? 'good' : 'bad'}">${monthOk ? 'On pace' : 'Behind pace'}</b>${d.month_expected_by_today === undefined ? '' : `, with ${hours(d.month_expected_by_today)} expected by today`}.</p>
      ${d.month_days_left === undefined ? '' : `<p>${plural(d.month_days_left, 'day')} left, about ${hours(d.month_daily_pace)} a day.</p>`}
      ${d.months_remaining ? `<p class="small mute" style="margin-top:8px">The target is the ${hours(year)} for the year, less ${hours(d.completed_hours)} done before ${mon}, over ${plural(d.months_remaining, 'month')} left. The base rate is ${hours(d.monthly_hours_target)} a month.</p>` : ''}</div>
    <div><h2>${d.year}</h2><div class="stat lead"><b>${hours(yearLeft)}</b> left</div>${bar(d.year_hours_logged, year, yearOk, d.year_target_to_date, `${hours(d.year_target_to_date)} is on track by the end of ${mon}`)}
      <p>${hours(d.year_hours_logged)} logged of ${hours(year)}, worth $${Math.round(d.rate_usd * year).toLocaleString('en-GB')}.</p>
      ${owed === undefined ? '' : `<p><b class="${yearOk ? 'good' : 'bad'}">${owed > 0 ? `${hours(owed)} of catch-up owed` : `${hours(-owed)} ahead`}</b> at the start of ${mon}.</p>`}
      ${carry ? `<p class="small mute" style="margin-top:8px">${hours(Math.abs(carry))} ${carry < 0 ? 'credit' : 'owed'} carried over from ${d.carry_over_from_year}, when ${hours(d.prev_year_logged)} of ${hours(d.prev_year_target)} were logged. That moves the year from ${hours(d.annual_hours_target)} to ${hours(year)}.</p>` : ''}</div></section>
    <section><h2>Hours by month</h2><p class="small mute">Dashed line: base rate of ${hours(d.monthly_hours_target)}</p><div class="chart" id="kfChart"></div></section>
    <section><table><thead><tr><th>Month</th><th class="num">Logged</th><th class="num">Target</th><th class="num">Difference</th></tr></thead><tbody>
      ${rows.map(r => `<tr class="${r.future ? 'mute' : ''}"><td>${name(r.key)}${r.cur ? ' <span class="tag">Now</span>' : ''}</td><td class="num">${r.future ? 'To come' : hours(r.logged)}</td><td class="num">${hours(r.target)}</td><td class="num ${r.future ? '' : r.logged >= r.target ? 'good' : 'bad'}">${r.future ? '' : (r.logged >= r.target ? '+' : '') + hours(r.logged - r.target)}</td></tr>`).join('')}</tbody></table></section>`;
  columnChart(el.querySelector('#kfChart'), {
    groups: rows.map(r => ({ label: name(r.key, 'short'), title: name(r.key), values: [{ name: 'Logged', value: r.logged, colour: r.logged >= d.monthly_hours_target ? 'var(--bar-on)' : 'var(--bar-off)' }] })),
    target: { name: 'Base rate', value: d.monthly_hours_target }, format: (v, exact) => exact ? hours(v) : `${v}h`, summary: `KF hours logged each month of ${d.year}`,
  });
}
export default { load, render };
