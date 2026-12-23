// Loaded before the stylesheet so the page never flashes the wrong colours.
// The choice is remembered; until one is made, the computer's own setting decides.
(function () {
  const root = document.documentElement;
  const system = matchMedia('(prefers-color-scheme: dark)');
  let saved = null;
  try { saved = localStorage.getItem('bd-theme'); } catch (e) { /* storage blocked */ }
  const current = () => saved || (system.matches ? 'night' : 'day');

  function apply() {
    root.dataset.theme = current();
    const btn = document.getElementById('themeSwitch');
    if (btn) btn.setAttribute('aria-checked', String(current() === 'night'));
  }
  apply();
  system.addEventListener('change', apply);
  // Another window of the dashboard was switched: follow it.
  addEventListener('storage', e => { if (e.key === 'bd-theme') { saved = e.newValue; apply(); } });
  addEventListener('DOMContentLoaded', () => {
    apply();
    document.getElementById('themeSwitch').addEventListener('click', () => {
      saved = current() === 'night' ? 'day' : 'night';
      try { localStorage.setItem('bd-theme', saved); } catch (e) { /* storage blocked */ }
      apply();
    });
  });
})();
