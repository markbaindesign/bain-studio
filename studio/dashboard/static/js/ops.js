import { get, esc, when, plural } from './util.js';

const JOB = { ok: ['Ran', 'good'], missed: ['Missed', 'bad'], 'no-log': ['No log', 'warn'], unknown: ['Unknown', 'warn'] };
const ORDER = ['missed', 'no-log', 'unknown', 'ok'];

function devices(t) {
  if (!t || t.error) return `<section><h2>Devices</h2><p class="bad">Tailscale did not answer: ${esc(t?.error || 'no data')}</p></section>`;
  // Tailscale lists its own Funnel relays as peers; they are not machines to reach.
  const mine = t.peers.filter(p => !p.name.startsWith('funnel-ingress-node')), relays = t.peers.length - mine.length;
  return `<section><h2>Devices</h2><p class="small mute">This machine is ${esc(t.self.name)}, <code>${esc(t.self.ip)}</code>.${relays ? ` ${plural(relays, 'Tailscale relay')} not listed.` : ''} ${mine.filter(p => p.online).length} of ${plural(mine.length, 'other device')} online.</p>
    <div class="scroll"><table><thead><tr><th>Device</th><th>Address</th><th>System</th><th>Status</th><th>Last seen</th></tr></thead><tbody>
    ${mine.map(p => `<tr><td><b>${esc(p.name)}</b></td><td><code>${esc(p.ip)}</code></td><td>${esc(p.os)}</td><td><span class="tag ${p.online ? 'good' : ''}">${p.online ? 'Online' : 'Offline'}</span></td><td>${p.online ? 'Now' : when(p.last_seen)}</td></tr>`).join('') || '<tr><td colspan="5" class="mute">No other devices</td></tr>'}</tbody></table></div></section>`;
}

function render(el, d) {
  const jobs = [...d.jobs].sort((a, b) => ORDER.indexOf(a.status) - ORDER.indexOf(b.status)), ok = jobs.filter(j => j.status === 'ok').length;
  const t = d.tailscale || {}, stat = (name, value, good) => `<div class="stat"><small>${name}</small><b class="${good ? '' : 'bad'}">${esc(value)}</b></div>`;
  el.innerHTML = `<div class="stats"><h1>Ops</h1>${stat('Jobs that ran on time', `${ok} of ${jobs.length}`, ok === jobs.length)}${stat('Cron', d.cron, d.cron === 'active')}
      ${stat('Tailscale', t.state || 'No answer', t.state === 'Running')}${stat('SSH', t.ssh || 'Unknown', t.ssh === 'active')}${stat('Live version', d.ops_tag || 'No tag', true)}</div>
    <p class="small mute">Started ${when(d.booted)}. Scheduled jobs run from commit <code>${esc(d.ops_head)}</code>.</p>
    <section><h2>Scheduled jobs</h2><div class="scroll"><table><thead><tr><th>Job</th><th>Status</th><th>Due</th><th>Log last written</th><th>Schedule</th><th>Last log line</th></tr></thead><tbody>
    ${jobs.map(j => { const [text, tone] = JOB[j.status] || [j.status, '']; return `<tr><td><b>${j.log ? `<a href="/ops/log/${encodeURIComponent(j.name)}" target="_blank" rel="noopener">${esc(j.name)}</a>` : esc(j.name)}</b></td><td><span class="tag ${tone}">${esc(text)}</span></td><td style="white-space:nowrap">${when(j.expected)}</td><td style="white-space:nowrap">${when(j.last_activity)}</td><td style="white-space:nowrap"><code>${esc(j.schedule)}</code></td><td class="clip" title="${esc(j.last_line)}">${esc(j.last_line)}</td></tr>`; }).join('')}</tbody></table></div>
    <p class="small mute" style="margin-top:10px;max-width:80ch">A job counts as run when its log file changed, so one that writes nothing shows as missed. Cron does not catch up on runs missed while the machine was off.</p></section>${devices(d.tailscale)}`;
}
export default { load: () => get('/api/ops'), render };
