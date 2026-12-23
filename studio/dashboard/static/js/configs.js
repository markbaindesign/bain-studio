/* The finance YAML files as tables, in the files' own key order. Read-only. */
import { get, esc, when } from './util.js';
import { fxNote } from './accounts.js';

const scalar = v => v === null || typeof v !== 'object';
const record = v => v && typeof v === 'object' && !Array.isArray(v);
const columns = rows => [...new Set(rows.flatMap(Object.keys))];
const table = (head, rows) => `<div class="scroll"><table><thead><tr>${head.map(h => `<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>${rows.map(r => `<tr>${r.map(c => `<td>${c}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
const cell = v => scalar(v) ? esc(v) : Array.isArray(v) && v.every(scalar) ? v.map(esc).join(', ') : block(v);

function block(v) {
  if (scalar(v)) return `<p>${esc(v)}</p>`;
  if (Array.isArray(v)) {
    if (!v.length) return '<p class="mute">None</p>';
    if (v.every(record)) { const c = columns(v); return table(c, v.map(o => c.map(k => cell(o[k])))); }
    return table(['value'], v.map(x => [cell(x)]));
  }
  const entries = Object.entries(v);
  if (!entries.length) return '<p class="mute">None</p>';
  // A map of records, such as overheads by name, reads best as one table.
  if (entries.every(([, x]) => record(x))) { const c = columns(entries.map(([, x]) => x)); return table(['name', ...c], entries.map(([k, x]) => [esc(k), ...c.map(q => cell(x[q]))])); }
  return table(['setting', 'value'], entries.map(([k, x]) => [esc(k), cell(x)]));
}

function file(f) {
  const id = `cfg-${esc(f.file.replace(/\W/g, '-'))}`;
  if (f.error) return `<details id="${id}" open><summary>${esc(f.file)}<span class="bad">Could not be read</span></summary><div class="bad">${esc(f.error)}</div></details>`;
  const { description, name, ...data } = f.data, all = Object.entries(data);
  const plain = all.filter(([, v]) => scalar(v)), nested = all.filter(([, v]) => !scalar(v));
  return `<details id="${id}"><summary>${esc(f.file)}<span>Changed ${when(f.modified)}</span></summary><div><p class="small mute"><code>${esc(f.path)}</code></p>
    ${description ? `<p style="max-width:75ch;margin-top:8px">${esc(description)}</p>` : ''}
    ${plain.length ? `<h3>Settings</h3>${table(['setting', 'value'], plain.map(([k, v]) => [esc(k), cell(v)]))}` : ''}
    ${nested.map(([k, v]) => `<h3>${esc(k)}</h3>${block(v)}`).join('')}</div></details>`;
}

export default {
  auto: false,
  async load() {
    const [d, fx] = await Promise.all([get('/api/configs'), get('/api/fx').catch(() => null)]);   // the files show without the rates
    return { ...d, fx };
  },
  render(el, d) {
    el.innerHTML = `<h1>Configs</h1><p class="mute" style="margin:6px 0 20px">The files behind the forecast, to read here. To change one, edit it in <code>${esc(d.dir)}</code>.</p>${d.files.map(file).join('')}${d.fx ? fxNote(d.fx) : ''}`;
  },
};
