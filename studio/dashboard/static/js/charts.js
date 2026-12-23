import { esc, eur, addDays, shortDate, weekdayDate } from './util.js';

/* Draws at the element's real width and again when it changes, so text stays one size. */
function responsive(el, draw) {
  let width = 0;
  new ResizeObserver(() => {
    const w = Math.round(el.clientWidth);
    if (w && w !== width) { width = w; draw(w); }
  }).observe(el);
}

export function niceTicks(lo, hi, count = 5) {
  const raw = (hi - lo || 1) / count, pow = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map(m => m * pow).find(s => s >= raw);
  const out = [];
  for (let v = Math.floor(lo / step) * step; v < hi + step * .999; v += step) out.push(Math.round(v * 100) / 100);
  return out;
}

export const stepPath = (values, x, y) => values.map((v, i) =>
  i ? `H${x(i).toFixed(1)}V${y(v).toFixed(1)}` : `M${x(0).toFixed(1)},${y(v).toFixed(1)}`).join('');

export function spark(values, colour, w = 130, h = 30) {
  const lo = Math.min(0, ...values), hi = Math.max(1, ...values);
  const x = i => i / Math.max(1, values.length - 1) * w, y = v => h - 2 - (v - lo) / (hi - lo) * (h - 4);
  return `<svg width="${w}" height="${h}" aria-hidden="true"><line x2="${w}" y1="${y(0)}" y2="${y(0)}" stroke="var(--bar-off)"/><path d="${stepPath(values, x, y)}" fill="none" stroke="${colour}" stroke-width="1.75"/></svg>`;
}

function placeTip(tip, el, left) {
  tip.hidden = false;
  tip.style.left = Math.max(0, Math.min(left, el.clientWidth - tip.offsetWidth)) + 'px';
}

/* Daily balances from today. Hover, or focus and use the arrow keys, to read any day. */
export function balanceChart(el, { series, height = 260, area = false, marker = null, summary }) {
  responsive(el, W => {
    const ends = series.length > 1 && W > 560;
    const L = 58, R = ends ? 110 : 10, T = 26, B = 28, n = series[0].values.length - 1;
    const all = series.flatMap(s => s.values);
    const ticks = niceTicks(Math.min(0, ...all), Math.max(...all, 1));
    const lo = ticks[0], hi = ticks.at(-1);
    const x = i => L + i / Math.max(1, n) * (W - L - R), y = v => T + (hi - v) / (hi - lo) * (height - T - B);
    const every = [1, 2, 7, 14, 28].find(s => (W - L - R) / (n / s) > 74) || 28;
    const labels = [];
    for (let i = 0; i <= n; i += every) labels.push(i);

    const names = series.map(s => ({ ...s, y: y(s.values[n]) })).sort((a, b) => a.y - b.y);
    names.forEach((s, i) => { if (i) s.y = Math.max(s.y, names[i - 1].y + 18); });
    const mx = marker && x(marker.day), anchor = marker && (mx > W * .75 ? 'end' : 'start');

    el.innerHTML = `${series.length > 1 && !ends ? `<div class="legend">${series.map(s => `<span><i class="key" style="background:${s.colour}"></i>${esc(s.name)}</span>`).join('')}</div>` : ''}
      <svg width="${W}" height="${height}" tabindex="0" role="img" aria-label="${esc(summary)}">
      ${lo < 0 ? `<rect x="${L}" y="${y(0)}" width="${W - L - R}" height="${y(lo) - y(0)}" fill="var(--bad)" opacity=".1"/>` : ''}
      ${ticks.map(v => `<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}" stroke="${v ? 'var(--line)' : 'var(--mute)'}"/><text x="${L - 10}" y="${y(v) + 4}" text-anchor="end">${eur(v)}</text>`).join('')}
      ${labels.map(i => `<text x="${x(i)}" y="${height - 6}" text-anchor="${i ? 'middle' : 'start'}">${i ? shortDate(addDays(i)) : 'Today'}</text>`).join('')}
      ${series.map(s => `${area ? `<path d="${stepPath(s.values, x, y)}V${y(0)}H${L}Z" fill="${s.colour}" opacity=".1"/>` : ''}<path d="${stepPath(s.values, x, y)}" fill="none" stroke="${s.colour}" stroke-width="2.25"/>`).join('')}
      ${ends ? names.map(s => `<rect x="${W - R + 8}" y="${s.y - 5}" width="10" height="10" rx="3" fill="${s.colour}"/><text class="ink" x="${W - R + 24}" y="${s.y + 4}">${esc(s.name)}</text>`).join('') : ''}
      ${marker ? `<line x1="${mx}" x2="${mx}" y1="${T - 6}" y2="${y(series[0].values[marker.day])}" stroke="var(--bad)"/><circle cx="${mx}" cy="${y(series[0].values[marker.day])}" r="6" fill="var(--bad)" stroke="var(--panel)" stroke-width="2"/><text x="${mx}" y="${T - 12}" text-anchor="${anchor}" style="fill:var(--bad)">${esc(marker.text)}</text>` : ''}
      <g class="cross" visibility="hidden"><line y1="${T}" y2="${height - B}" stroke="var(--mute)"/>${series.map(s => `<circle r="4.5" fill="${s.colour}" stroke="var(--bg)" stroke-width="2"/>`).join('')}</g>
      </svg><div class="tip" hidden></div>`;

    const svg = el.querySelector('svg'), cross = el.querySelector('.cross'), tip = el.querySelector('.tip');
    let at = 0;
    const show = i => {
      at = Math.max(0, Math.min(n, i));
      cross.setAttribute('visibility', 'visible');
      const line = cross.querySelector('line');
      line.setAttribute('x1', x(at)); line.setAttribute('x2', x(at));
      cross.querySelectorAll('circle').forEach((c, k) => { c.setAttribute('cx', x(at)); c.setAttribute('cy', y(series[k].values[at])); });
      tip.innerHTML = `${weekdayDate(addDays(at))}${series.map(s => `<div><span><i class="key" style="background:${s.colour}"></i>${esc(s.name)}</span><b>${eur(s.values[at], 2)}</b></div>`).join('')}`;
      tip.style.top = T + 'px';
      placeTip(tip, el, x(at) + 14 + 190 > W ? x(at) - 204 : x(at) + 14);
    };
    const hide = () => { cross.setAttribute('visibility', 'hidden'); tip.hidden = true; };
    svg.addEventListener('pointermove', e => show(Math.round((e.clientX - svg.getBoundingClientRect().left - L) / (W - L - R) * n)));
    svg.addEventListener('pointerleave', hide);
    svg.addEventListener('blur', hide);
    svg.addEventListener('keydown', e => {
      const d = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
      if (d) { e.preventDefault(); show(at + d); }
    });
  });
}

/* Columns, one or two per group, against an optional target line.
   groups: [{ label, title, values: [{ name, value, colour }] }] */
export function columnChart(el, { groups, target = null, format, height = 220, summary }) {
  responsive(el, W => {
    const L = 48, T = 22, B = 24, bw = (W - L) / groups.length, k = groups[0].values.length;
    const ticks = niceTicks(0, Math.max(target?.value || 0, ...groups.flatMap(g => g.values.map(v => v.value)), 1), 4);
    const hi = ticks.at(-1), y = v => T + (hi - v) / hi * (height - T - B);
    const gap = Math.max(4, bw * .2), w = (bw - gap - (k - 1) * 2) / k;
    const skip = Math.ceil(46 / bw);
    el.innerHTML = `<svg width="${W}" height="${height}" role="img" aria-label="${esc(summary)}">
      ${ticks.map(v => `<line x1="${L}" x2="${W}" y1="${y(v)}" y2="${y(v)}" stroke="${v ? 'var(--line)' : 'var(--mute)'}"/><text x="${L - 8}" y="${y(v) + 4}" text-anchor="end">${format(v)}</text>`).join('')}
      ${groups.map((g, i) => `${g.values.map((v, j) => v.value > 0 ? `<rect x="${L + i * bw + gap / 2 + j * (w + 2)}" y="${y(v.value)}" width="${w}" height="${y(0) - y(v.value)}" rx="${Math.min(3, w / 3)}" fill="${v.colour}"/>` : '').join('')}
        ${i % skip ? '' : `<text x="${L + i * bw + bw / 2}" y="${height - 6}" text-anchor="middle">${esc(g.label)}</text>`}
        <rect class="hit" data-i="${i}" x="${L + i * bw}" y="${T}" width="${bw}" height="${height - T - B}" fill="transparent"/>`).join('')}
      ${target ? `<line x1="${L}" x2="${W}" y1="${y(target.value)}" y2="${y(target.value)}" stroke="var(--ink)" stroke-dasharray="4 3" pointer-events="none"/>` : ''}
      </svg><div class="tip" hidden></div>`;
    const tip = el.querySelector('.tip');
    el.querySelectorAll('.hit').forEach(r => {
      r.addEventListener('pointerenter', () => {
        const i = +r.dataset.i, g = groups[i];
        tip.innerHTML = `${esc(g.title)}${g.values.map(v => `<div><span>${esc(v.name)}</span><b>${format(v.value, true)}</b></div>`).join('')}${target ? `<div><span>${esc(target.name)}</span><b>${format(target.value, true)}</b></div>` : ''}`;
        tip.style.top = '0px';
        placeTip(tip, el, i > groups.length / 2 ? L + i * bw - 190 : L + (i + 1) * bw + 6);
      });
      r.addEventListener('pointerleave', () => { tip.hidden = true; });
    });
  });
}
