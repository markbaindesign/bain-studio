import { esc, clock, dataTime, link } from './util.js';
import home from './home.js';
import agents, { agentList } from './agents.js';
import accounts from './accounts.js';
import cashflow from './cashflow.js';
import income from './income.js';
import configs from './configs.js';
import time from './time.js';
import pipeline from './pipeline.js';
import ops from './ops.js';

/* A screen is { load(params), render(el, data, params), key(params)?, asOf(data)?, auto? }.
   key says which params need a new fetch; any other change re-renders what is loaded.
   asOf is when the data was made, where that is not data.generated_at.
   auto: false keeps it out of the five-minute refresh. */
const TABS = {
  home:     { label: 'Home',     icon: 'M3 9l7-6 7 6v8H3z', screens: { overview: ['Home', home] } },
  agents:   { label: 'Agents',   icon: 'M3 4h14v9H9l-4 3v-3H3zM7 8h6', screens: { overview: ['Agents', agents] } },
  finance:  { label: 'Money',    icon: 'M3 15l4-5 4 3 6-8', screens: { accounts: ['Accounts', accounts], cashflow: ['Cashflow', cashflow],
                                            income: ['Income and projects', income], configs: ['Configs', configs] } },
  time:     { label: 'Time',     icon: 'M10 3a7 7 0 100 14 7 7 0 000-14zM10 6v4l3 2', screens: { overview: ['Time', time] } },
  pipeline: { label: 'Pipeline', icon: 'M3 4h14l-5 6v6l-4-2v-4z', screens: { overview: ['Pipeline', pipeline] } },
  ops:      { label: 'Ops',      icon: 'M4 4h12v5H4zM4 11h12v5H4z', screens: { overview: ['Ops', ops] } },
};
// Addresses that have changed, so old bookmarks still land.
const MOVED = { highlights: 'home', kf: 'time', 'kf/overview': 'time', 'finance/overview': 'finance/income' };

// Which monitor this window is on when the dashboard is split, and what each starts with.
const SCREEN = Number((location.pathname.match(/^\/screen\/(\d+)$/) || [])[1]) || null;
const FIRST = { 1: '#home', 2: '#finance/accounts', 3: '#finance/cashflow' };
const store = { get: k => { try { return localStorage.getItem(k); } catch (e) { return null; } },
                set: (k, v) => { try { localStorage.setItem(k, v); } catch (e) { /* storage blocked */ } } };

const $ = id => document.getElementById(id);
const cache = new Map();   // loaded data, by address
let shown = null, turn = 0, waiting = 0;

function route() {
  let [path, qs] = (location.hash.slice(1) || 'home').split('?');
  path = MOVED[path] || path;
  let [tab, screen] = path.split('/');
  if (!TABS[tab]) tab = 'home';
  if (!TABS[tab].screens[screen]) screen = Object.keys(TABS[tab].screens)[0];
  const params = Object.fromEntries(new URLSearchParams(qs || ''));
  const [title, impl] = TABS[tab].screens[screen];
  return { tab, screen, title, impl, params, id: `${tab}/${screen}/${impl.key ? impl.key(params) : ''}` };
}

function navigation(r) {
  $('tabs').innerHTML = Object.entries(TABS).map(([id, t]) => link('#' + id, `<svg width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${t.icon}"/></svg>${t.label}${id === 'agents' ? `<i class="count"${waiting ? '' : ' hidden'}>${waiting}<span class="sr"> waiting for you</span></i>` : ''}`, id === r.tab)).join('');
  const screens = Object.entries(TABS[r.tab].screens);
  $('subnav').hidden = screens.length < 2;
  $('subnav').innerHTML = screens.map(([id, [label]]) => link(`#${r.tab}/${id}`, label, id === r.screen)).join('');
  document.title = `${r.title} | Bain Design`;
}

function paint(r, data, at) {
  const el = $('screen');
  // A redraw must not close what is open or lose the keyboard's place.
  const same = shown === `${r.tab}/${r.screen}`;
  const open = same ? [...el.querySelectorAll('details[open]')].map(d => d.id) : [];
  const focused = same && el.contains(document.activeElement) && document.activeElement.getAttribute('href');
  const page = document.createElement('div');
  page.className = 'page';
  el.replaceChildren(page);
  r.impl.render(page, data, r.params);
  open.forEach(id => { const d = id && document.getElementById(id); if (d) d.open = true; });
  if (focused) [...el.querySelectorAll('a')].find(a => a.getAttribute('href') === focused)?.focus();
  if (shown && !same) scrollTo(0, 0);
  shown = `${r.tab}/${r.screen}`;

  const errors = data.errors || [];
  $('banner').hidden = !errors.length;
  $('banner').textContent = errors.map(e => `${e.source}: ${e.message}`).join('. ');
  $('status').textContent = `Updated ${dataTime(r.impl.asOf?.(data) || data.generated_at || at)}`;
}

async function show(fresh = false) {
  const r = route(), mine = ++turn, had = cache.get(r.id);
  navigation(r);
  if (had) paint(r, had.data, had.at);
  if (had && !fresh && Date.now() - had.at < 60e3) { document.body.classList.remove('busy'); return; }

  if (!had) {
    $('banner').hidden = true;
    $('status').textContent = 'Loading';
    if (shown !== `${r.tab}/${r.screen}`) { $('screen').innerHTML = '<div class="page"><p class="empty">Loading</p></div>'; shown = null; }
    else $('screen').firstElementChild?.classList.add('loading');
  }
  document.body.classList.add('busy');
  try {
    const data = await r.impl.load(r.params), at = Date.now();
    cache.set(r.id, { data, at });
    if (mine === turn && !editing()) paint(r, data, at);
  } catch (err) {
    if (mine !== turn) return;
    if (had) {
      $('banner').hidden = false;
      $('banner').textContent = `Could not refresh: ${err.message}. These figures are from ${clock(had.at)}.`;
    } else {
      $('screen').innerHTML = `<div class="page"><div class="fail"><h2>${esc(r.title)} did not load</h2><p>${esc(err.message)}</p><button class="btn main" type="button" id="retry" style="border:0">Try again</button></div></div>`;
      $('retry').onclick = () => show(true);
      $('status').textContent = 'Not loaded';
      shown = null;
    }
  } finally {
    if (mine === turn) document.body.classList.remove('busy');
  }
}

const editing = () => document.activeElement?.matches('#screen input');

const remember = () => { if (SCREEN && location.hash) store.set(`bd-screen-${SCREEN}`, location.hash); };
addEventListener('hashchange', () => { remember(); show(); });

$('windows').title = SCREEN ? 'Back to one window' : 'Split across monitors';
$('windows').setAttribute('aria-label', $('windows').title);
$('windows').addEventListener('click', async () => {
  $('windows').disabled = true;
  try {
    const r = await fetch(`/api/windows/${SCREEN ? 'join' : 'split'}`, { method: 'POST', headers: { 'X-Dashboard': '1' } });
    if (!r.ok) throw new Error((await r.json()).error);
  } catch (err) {
    $('banner').hidden = false;
    $('banner').textContent = `The windows did not change: ${err.message}`;
  }
  $('windows').disabled = false;
});
// How many sessions wait for an answer, on the menu whatever screen is open.
const count = list => { const n = list.filter(s => s.status === 'waiting').length; if (n !== waiting) { waiting = n; navigation(route()); } };
addEventListener('agents', e => count(e.detail));
const tally = () => { if (!document.hidden && route().tab !== 'agents') agentList().then(d => count(d.sessions), () => count([])); };
setInterval(tally, 15e3);
tally();

$('refresh').addEventListener('click', () => show(true));
setInterval(() => { if (!document.hidden && !editing() && route().impl.auto !== false) show(true); }, 5 * 60e3);
if (SCREEN && !location.hash) history.replaceState(null, '', store.get(`bd-screen-${SCREEN}`) || FIRST[SCREEN] || '#home');
show();
