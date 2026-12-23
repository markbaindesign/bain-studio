import { get, esc, eur, signed, native, hours, plural, shortDate, longDate, addDays, dayIndex, isoToday,
         accountName, balances, sumSeries, shortfalls, lowest, lowestText, label, isUpside, dataTime } from './util.js';
import { balanceChart } from './charts.js';
import { agentList } from './agents.js';
import { annual, overdrawn } from './time.js';

const SOURCES = { fin: '/api/data', flow: '/api/cashflow', time: '/api/time', ops: '/api/ops', briefs: '/api/pipeline/briefs', claude: '/api/claude' };

/* One source failing must not take the others down: each is a value or an error. */
async function load() {
  const names = Object.keys(SOURCES);
  const res = await Promise.allSettled([...names.map(n => get(SOURCES[n])), agentList()]);
  names.push('agents');
  const d = { failed: {} };
  res.forEach((r, i) => { if (r.status === 'fulfilled') d[names[i]] = r.value; else d.failed[names[i]] = r.reason.message; });
  d.errors = d.fin ? d.fin.errors : [{ source: 'money', message: d.failed.fin }];
  return d;
}

/* What needs attention, most urgent first. act is a red mark, the rest are grey. */
export function attention({ fin, flow, time, ops, briefs, claude, agents, failed }) {
  const items = [];
  const add = (act, title, sub, href, verb) => items.push({ act, title, sub, href, verb });

  (agents?.sessions || []).filter(s => s.status === 'waiting').forEach(s =>
    add(true, `${s.name} is waiting for you`, s.waiting_for === 'permission prompt' ? 'It wants your permission' : 'It asked you a question', `#agents?s=${encodeURIComponent(s.id)}`, 'Answer'));
  if (ops) {
    if (ops.cron !== 'active') add(true, `Cron is ${ops.cron}`, 'No scheduled job will run', '#ops', 'View');
    const bad = ops.jobs.filter(j => j.status === 'missed');
    if (bad.length) add(true, `${plural(bad.length, 'scheduled job')} missed ${bad.length > 1 ? 'their' : 'its'} last run`,
      bad.slice(0, 3).map(j => j.name).join(', ') + (bad.length > 3 ? ` and ${bad.length - 3} more` : ''), '#ops', 'View');
  }
  if (flow) shortfalls(flow).forEach(s =>
    add(true, `${s.name} runs short on ${longDate(s.date)}`, `${eur(s.balance)} after ${s.label}`, '#finance/cashflow', 'Plan'));
  if (fin) {
    const g = fin.gnucash || {}, h = fin.harvest || {}, bf = g.bbva_forecast;
    if (bf?.shortfall) add(true, 'BBVA needs a top-up', `${eur(bf.balance)} now, ${eur(bf.due_30d)} due and ${eur(bf.income_30d)} expected in 30 days, which leaves ${eur(bf.balance_after_30d)}`, '#finance/cashflow', 'Plan');
    (h.invoices || []).filter(i => i.due_date && i.due_date < isoToday()).forEach(i =>
      add(true, `Invoice ${i.number} is overdue`, `${i.client}, ${native(i.due_amount, i.currency)}, due ${longDate(i.due_date)}`, '#finance/income', 'View'));
    const soon = (g.upcoming || []).filter(u => u.type !== 'income' && u.days <= 7);
    if (soon.length) add(false, `${plural(soon.length, 'payment')} in the next 7 days`, `${eur(soon.reduce((s, u) => s + u.amount, 0))} in all`, '#finance/cashflow', 'View');
    const u = h.uninvoiced;
    if (u?.total_eur > 0) add(false, `${eur(u.total_eur)} ready to invoice`, u.by_project.map(p => p.client).filter((c, i, a) => a.indexOf(c) === i).join(', '), '#finance/income', 'View');
  }
  (time?.retainers || []).filter(overdrawn).forEach(r =>
    add(true, `${r.name} has used ${hours(-r.left, 2)} more than was paid for`, 'Bill the extra hours, or write them off', `#time?c=${encodeURIComponent(r.id)}`, 'View'));
  (time?.errors || []).forEach(e => add(false, `${e.source} hours did not load`, e.message, '#time', 'Open'));
  const kf = annual(time);
  if (kf) {
    const owed = kf.owed_at_month_start;
    if (owed === undefined) {
      if (kf.year_variance < 0) add(kf.year_variance < -10, `KF is ${hours(-kf.year_variance)} behind`, `${hours(kf.year_hours_logged)} logged in ${kf.year}`, '#time?c=KF', 'View');
    } else if (owed > 0 && kf.month_hours_remaining > 0) {
      add(owed > 10, `${hours(kf.month_hours_remaining)} left for KF this month`, `Includes ${hours(owed)} of catch-up`, '#time?c=KF', 'View');
    }
  }
  if (briefs) {
    const open = briefs.filter(b => ['pending', 'nudged'].includes(b.status)), hot = open.filter(b => b.score >= 8);
    if (hot.length) add(false, `${plural(hot.length, 'strong brief')} waiting`, `Scored 8 or more, of ${open.length} open`, '#pipeline?score=high', 'Review');
  }
  if (claude) [['weekly_pace', 'weekly_pct', 'Claude weekly quota', true], ['five_pace', 'pct', 'Claude 5-hour window', false]].forEach(([pk, vk, name, urgent]) => {
    const p = claude[pk];
    if (p && p.state !== 'ok') add(urgent && p.state === 'fast', `${name} is burning ${p.state === 'fast' ? 'too fast' : 'slightly fast'}`, `${claude[vk]}% used, ${Math.round(p.expected)}% budgeted by now`, '#home', '');
  });
  Object.entries({ flow: ['Forecast', '#finance/cashflow'], time: ['Time', '#time'], ops: ['Ops', '#ops'], briefs: ['Pipeline', '#pipeline'], claude: ['Claude usage', '#home'], agents: ['Agents', '#agents'] })
    .forEach(([k, [name, href]]) => { if (failed[k]) add(false, `${name} did not load`, failed[k], href, href === '#home' ? '' : 'Open'); });
  return items.sort((a, b) => b.act - a.act);
}

function hero(d) {
  const g = d.fin?.gnucash || {};
  let say = '';
  if (d.flow) {
    const s = shortfalls(d.flow)[0];
    say = s ? `Every account is covered until ${longDate(s.date)}, when ${s.name} goes below zero.`
            : `Every account stays above zero to ${longDate(d.flow.window_end)}.`;
    if (d.flow.income_sources_missing.length) say += ` Income is incomplete: ${d.flow.income_sources_missing.join(', ')} did not load.`;
  }
  return `<div class="hero"><div><div>Available now</div><div class="big">${eur(g.liquid_eur, 2)}</div><p>${esc(say)}</p>
    <a class="btn main" href="#finance/cashflow">Cashflow</a> <a class="btn" href="#finance/income">Invoices</a></div>
    <div><div class="small mute">${d.flow ? 'Forecast accounts combined, counting invoices sent, unbilled hours and fixed income' : 'The forecast did not load'}</div><div class="chart" id="homeChart"></div></div></div>`;
}

function accountCards(d) {
  const flow = d.flow ? balances(d.flow, 'base') : [];
  const short = d.flow ? shortfalls(d.flow) : [];
  return `<div class="accts">${(d.fin?.gnucash?.balances || []).filter(b => b.liquid !== false).sort((a, b) => b.eur - a.eur).map(b => {
    const name = accountName(b.name), f = flow.find(a => a.name === name), s = short.find(x => x.name === name);
    const note = s ? `Short from ${longDate(s.date)}` : !f ? 'No bills or income forecast' : lowest(f).day ? `Lowest ${lowestText(f)}` : 'Does not drop below today';
    return `<a class="acct" href="#finance/accounts"><span>${esc(name)}</span><b>${eur(b.eur, 2)}</b><small>${b.currency === 'EUR' ? 'Euro account' : native(b.balance, b.currency)}</small><small class="${s ? 'bad' : ''}">${note}</small></a>`;
  }).join('')}</div>`;
}

const list = items => items.map(i => `<div class="row"><i class="mark ${i.act ? 'act' : ''}"></i><div><b>${i.act ? '<span class="sr">Urgent: </span>' : ''}${esc(i.title)}</b><small>${esc(i.sub)}</small></div>${i.verb ? `<a href="${i.href}" aria-label="${esc(i.verb + ': ' + i.title)}">${i.verb}</a>` : ''}</div>`).join('')
  || '<p class="empty">Nothing needs you right now.</p>';

function comingUp(d) {
  const rows = (d.fin?.gnucash?.upcoming || []).slice(0, 8);
  return rows.map(u => {
    const inn = u.type === 'income', [day, month] = shortDate(u.date).split(' ');
    const maybe = d.flow && isUpside(u, d.flow) ? ', not in the base case' : '';
    return `<div class="row"><span class="day">${day}<small>${month}</small></span><div><b>${esc(label(u))}</b><small>${esc(u.account || 'No account set')}${maybe}</small></div><b class="${inn ? 'good' : ''}">${signed(inn ? u.amount : -u.amount, 2)}</b></div>`;
  }).join('') || '<p class="empty">No bills or income in the forecast.</p>';
}

const meter = (name, value, pct, note, cls = '', budget = null) =>
  `<div class="meter"><p>${name}</p><b>${value}</b><div class="bar"><i class="${cls}" style="width:${Math.max(0, Math.min(100, pct))}%"></i>${budget == null ? '' : `<u style="left:${Math.min(100, budget)}%" title="Budgeted by now"></u>`}</div><p>${note}</p></div>`;

export function thisMonth(d) {
  const out = [], g = d.fin?.gnucash, h = d.fin?.harvest;
  if (g?.monthly_pl) {
    const inn = g.monthly_pl.find(m => m.month === isoToday().slice(0, 7))?.income || 0, gap = g.breakeven_allin - inn;
    out.push(meter('Money in', eur(inn), inn / g.breakeven_allin * 100, gap > 0 ? `${eur(gap)} under break-even of ${eur(g.breakeven_allin)}` : `${eur(-gap)} over break-even of ${eur(g.breakeven_allin)}`, gap > 0 ? '' : 'good'));
    const now = new Date(), end = n => dayIndexOfMonthEnd(now, n);
    const bills = g.upcoming.filter(u => u.type !== 'income'), sum = (a, b) => bills.filter(u => u.days > a && u.days <= b).reduce((s, u) => s + u.amount, 0);
    const due = sum(-1, end(1)), left = g.liquid_eur - due;
    out.push(`<div class="meter"><p>Still to pay</p><b>${eur(due)}</b><p><span class="${left < 0 ? 'bad' : ''}">${eur(left)} left after that</span>, then ${eur(sum(end(1), end(2)))} next month</p></div>`);
  }
  if (h?.earnings && !h.error) {
    const e = h.earnings;
    out.push(`<div class="meter"><p>Hours tracked</p><b>${hours(e.this_month.hours)}</b><p>${hours(e.this_week.hours)} this week, ${hours(e.today.hours)} today. Earned by the hour: ${eur(e.this_month.eur)} this month, ${eur(e.this_week.eur)} this week, ${eur(e.today.eur)} today</p></div>`);
  }
  const k = annual(d.time);
  if (k) {
    const target = k.paced_monthly_target ?? k.monthly_hours_target;
    const pace = k.month_expected_by_today === undefined ? k.month_variance >= 0 : k.month_hours_logged >= k.month_expected_by_today;
    out.push(meter('KF hours', `${k.month_hours_logged.toFixed(1)} of ${target.toFixed(1)}`, k.month_hours_logged / target * 100, `${pace ? 'On pace' : 'Behind pace'}${k.month_days_left === undefined ? '' : `, ${plural(k.month_days_left, 'day')} left`}${k.generated_at ? `. Updated ${dataTime(k.generated_at)}` : ''}`, pace ? '' : 'bad'));
  }
  if (d.claude) {
    const when = ts => ts ? `, resets ${new Date(ts * 1000).toLocaleString('en-GB', { weekday: 'short', hour: '2-digit', minute: '2-digit' })}` : '';
    [['Claude, this week', 'weekly_pct', 'weekly_pace', 'weekly_reset_ts'], ['Claude, 5-hour window', 'pct', 'five_pace', 'reset_ts']].forEach(([name, v, p, r]) => {
      const c = d.claude, pace = c[p];
      if (c[v] == null) return;
      const state = pace?.colour_state || pace?.state;
      out.push(meter(name, c[v] + '%', c[v], `${pace ? `${Math.round(pace.expected)}% budgeted by now` : 'No budget to compare'}${when(c[r])}`, { fast: 'bad', 'slightly-fast': 'warn' }[state] || '', pace?.expected));
    });
  }
  return out.join('') || '<p class="empty">Nothing loaded for this month.</p>';
}
const dayIndexOfMonthEnd = (now, n) => { const e = new Date(now.getFullYear(), now.getMonth() + n, 0); return dayIndex(`${e.getFullYear()}-${String(e.getMonth() + 1).padStart(2, '0')}-${String(e.getDate()).padStart(2, '0')}`); };

function render(el, d) {
  el.innerHTML = `<h1 class="sr">Home</h1>${hero(d)}${accountCards(d)}<div class="cols">
    <section><h2>Needs you</h2>${list(attention(d))}</section>
    <section><h2>Coming up</h2>${comingUp(d)}</section>
    <section><h2>This month</h2>${thisMonth(d)}</section></div>`;
  if (!d.flow) return;
  const total = sumSeries(balances(d.flow, 'base')), s = shortfalls(d.flow)[0];
  if (!total.length) return;
  balanceChart(el.querySelector('#homeChart'), {
    series: [{ name: 'Combined', values: total, colour: 'var(--accent)' }], area: true, height: 250,
    marker: s && dayIndex(s.date) < total.length ? { day: Math.max(0, dayIndex(s.date)), text: `${shortDate(s.date)}, ${s.name} short by ${eur(-s.balance)}` } : null,
    summary: `Combined balance falls from ${eur(total[0])} today to ${eur(total.at(-1))} on ${shortDate(addDays(total.length - 1))}`.replace('falls', total.at(-1) < total[0] ? 'falls' : 'moves'),
  });
}
export default { load, render };
