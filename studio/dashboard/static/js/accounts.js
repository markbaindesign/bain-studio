import { get, esc, eur, signed, native, shortDate, addDays, dayIndex, accountName, balances, lowest, lowestText, sumSeries, label, isUpside, link } from './util.js';
import { balanceChart, spark } from './charts.js';

async function load() {
  const [fin, flow, fx] = await Promise.all([get('/api/data'), get('/api/cashflow'), get('/api/fx')]);
  return { fin, flow, fx, errors: fin.errors };
}

export function controls(base, params, withRange) {
  const href = ch => { const p = new URLSearchParams(Object.entries({ ...params, ...ch }).filter(([k, v]) => v !== { days: '90', scenario: 'base' }[k])); return base + (p.size ? '?' + p : ''); };
  const all = params.scenario === 'all', short = params.days === '30';
  return `<div class="segs">${withRange ? `<div class="seg">${link(href({ days: '30' }), '30 days', short)}${link(href({ days: '90' }), '90 days', !short)}</div>` : ''}
    <div class="seg">${link(href({ scenario: 'base' }), 'Base', !all)}${link(href({ scenario: 'all' }), 'With upside', all)}</div></div>`;
}

export function fxNote(fx) {
  const live = /^frankfurter/.test(fx.source || '');
  return `<p class="small mute" style="margin-top:28px">$1 = €${fx.USD_TO_EUR.toFixed(4)}, £1 = €${fx.GBP_TO_EUR.toFixed(4)}. <span class="${live ? '' : 'bad'}">Rates from ${esc(fx.source)}</span></p>`;
}

function ledger(upcoming) {
  const rows = upcoming.filter(u => u.days <= 30), inn = rows.filter(u => u.type === 'income'), out = rows.filter(u => u.type !== 'income');
  const sum = a => a.reduce((s, u) => s + u.amount, 0), max = Math.max(1, ...rows.map(u => u.amount));
  // Square root keeps small bills visible beside the owner's draw.
  const row = u => { const i = u.type === 'income'; return `<div class="ob" title="${esc(label(u))}"><i class="${i ? 'in' : ''}" style="width:${Math.sqrt(u.amount / max) * 90}%"></i><time>${shortDate(u.date)}</time><em>${esc(label(u))}</em><span class="${i ? 'good' : 'bad'}">${signed(i ? u.amount : -u.amount)}</span></div>`; };
  return `<aside class="side"><h2>Next 30 days</h2>${inn.map(row).join('') || '<p class="empty" style="padding-left:8px">No income expected</p>'}
    <div class="net"><b>${signed(sum(inn) - sum(out))} <span class="small mute">net</span></b><span class="small mute">${eur(sum(inn))} in, ${eur(sum(out))} out</span></div>${out.map(row).join('')}</aside>`;
}

function render(el, { fin, flow, fx }, params) {
  const g = fin.gnucash, scenario = params.scenario === 'all' ? 'all' : 'base', range = params.days === '30' ? 30 : Infinity;
  const accts = balances(flow, scenario).map(a => ({ ...a, values: a.values.slice(0, range + 1) }));
  const total = sumSeries(accts), low = [...accts].sort((a, b) => lowest(a).value - lowest(b).value)[0];
  // Wise fills an empty EUR balance from USD by itself, so that line would lie along zero.
  const lines = accts.filter(a => a.values.some(v => Math.abs(v) >= 1));
  const flat = accts.filter(a => !lines.includes(a));
  const inForecast = new Set(accts.map(a => a.name));
  const other = g.balances.filter(b => !inForecast.has(accountName(b.name)));
  const day = accts.length ? Math.min(30, total.length - 1) : 0;

  el.innerHTML = `<h1 class="sr">Accounts</h1><div class="stats">
      <div class="stat lead"><small>Available now</small><b>${eur(g.liquid_eur, 2)}</b></div>
      ${accts.length ? `<div class="stat"><small>Forecast accounts in 30 days</small><b>${eur(total[day])}</b></div>
      <div class="stat"><small>Lowest point, ${esc(low.name)}</small><b class="${lowest(low).value < -.01 ? 'bad' : ''}">${lowestText(low)}</b></div>` : ''}
      ${controls('#finance/accounts', params, true)}</div>
    <div class="with-side"><div><div class="chart" id="acctChart"></div>
      <section><div class="scroll"><table><thead><tr><th>Account</th><th>Forecast</th><th class="num">Now</th><th class="num">In 30 days</th><th class="num">Lowest</th></tr></thead><tbody>
      ${accts.map(a => `<tr><td style="white-space:nowrap"><i class="key" style="background:${lines.includes(a) ? a.colour : 'transparent'}"></i><b>${esc(a.name)}</b></td><td style="padding-block:3px">${spark(a.values, a.colour)}</td><td class="num"><b>${eur(a.start, 2)}</b></td><td class="num">${eur(a.values[day], 2)}</td><td class="num ${lowest(a).value < -.01 ? 'bad' : ''}">${lowestText(a)}</td></tr>`).join('')}
      </tbody></table></div>${flat.length ? `<p class="small mute" style="margin-top:8px">${flat.map(a => esc(a.name)).join(' and ')} stays at zero, so it has no line on the chart.</p>` : ''}</section>
      ${other.length ? `<section><h2>Other balances</h2><table><thead><tr><th>Account</th><th class="num">Own currency</th><th class="num">EUR</th></tr></thead><tbody>
      ${other.map(b => `<tr><td>${esc(accountName(b.name))}${b.liquid === false ? '<small>Not counted as available</small>' : ''}</td><td class="num">${native(b.balance, b.currency)}</td><td class="num">${eur(b.eur, 2)}</td></tr>`).join('')}
      <tr class="total"><td>Everything, forecast accounts included</td><td></td><td class="num">${eur(g.total_eur, 2)}</td></tr></tbody></table></section>` : ''}
      ${fxNote(fx)}</div>
      ${ledger(g.upcoming.filter(u => scenario === 'all' || !isUpside(u, flow)))}</div>`;
  if (lines.length) balanceChart(el.querySelector('#acctChart'), { series: lines, height: 340, summary: `Forecast balance of ${lines.map(a => a.name).join(', ')} to ${shortDate(addDays(total.length - 1))}. The table below gives each account's figures.` });
}
export default { load, render };
