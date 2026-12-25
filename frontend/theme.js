// Applied in the head before first paint. Store a browser preference, not a document edit.
(() => {
  'use strict';
  const themes = new Map([
    ['sepia', '暖纸'], ['light', '浅色'], ['dark', '深色'], ['system', '跟随系统'],
    ['catppuccin-mocha', 'Catppuccin Mocha'], ['dracula', 'Dracula'], ['nord', 'Nord'],
    ['gruvbox-dark', 'Gruvbox Dark'], ['one-dark', 'One Dark'], ['rose-pine', 'Rosé Pine'],
    ['tokyo-midnight', 'Tokyo Midnight']
  ]);
  const compactNames = { 'catppuccin-mocha':'Mocha', 'gruvbox-dark':'Gruvbox', 'tokyo-midnight':'Tokyo' };
  const key = 'tm-theme', previousKey = 'weiw-reader.theme';
  const dark = matchMedia('(prefers-color-scheme: dark)');
  const root = document.documentElement;
  const resolve = id => id === 'system' ? (dark.matches ? 'dark' : 'light') : id;
  let choice, picker, group;
  function render() {
    picker.value = choice;
    picker.title = '阅读主题 · ' + themes.get(choice);
    picker.firstElementChild.textContent = compactNames[choice] || themes.get(choice);
    for (const button of group.children) {
      const selected = button.dataset.themeId === choice;
      button.setAttribute('aria-checked', String(selected));
      button.tabIndex = selected ? 0 : -1;
      // Preview palettes reuse the very same CSS roles as the main reader.
      button.firstElementChild.dataset.theme = resolve(button.dataset.themeId);
    }
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.content = getComputedStyle(root).getPropertyValue('--tm-bg').trim();
  }
  function apply(value, persist = false) {
    choice = themes.has(value) ? value : 'sepia';
    root.dataset.theme = resolve(choice);
    if (persist) {
      try { localStorage.setItem(key, choice); }
      catch { /* Private or offline pages can still switch locally. */ }
    }
    if (picker) render();
    document.dispatchEvent(new Event('reader-theme'));
    window.dispatchEvent(new CustomEvent('tm:themechange', { detail:{ id:root.dataset.theme } }));
  }
  function load() {
    let saved;
    try { saved = localStorage.getItem(key) ?? localStorage.getItem(previousKey); }
    catch { /* Use the default. */ }
    apply(saved);
  }
  load();
  dark.addEventListener('change', () => {
    if (choice === 'system') apply(choice);
    else if (picker) render();
  });
  window.addEventListener('storage', e => { if ([key, previousKey, null].includes(e.key)) load(); });
  window.addEventListener('pageshow', e => { if (e.persisted) load(); });
  document.addEventListener('DOMContentLoaded', () => {
    picker = document.getElementById('theme');
    group = document.getElementById('themeOptions');
    for (const [id, name] of themes) {
      const button = document.createElement('button');
      button.type = 'button';
      button.setAttribute('role', 'radio');
      button.dataset.themeId = id;
      const swatch = document.createElement('span');
      swatch.setAttribute('aria-hidden', 'true');
      swatch.className = 'tm-swatch';
      for (let n = 0; n < 5; n++) swatch.append(document.createElement('i'));
      const label = document.createElement('span');
      label.className = 'tm-name';
      label.textContent = name;
      button.append(swatch, label);
      button.onclick = () => { apply(id, true); toggle(false); };
      group.append(button);
    }
    render();
    function toggle(open, restore = true) {
      group.hidden = !open;
      picker.setAttribute('aria-expanded', String(open));
      if (open) {
        const {right, bottom} = picker.getBoundingClientRect();
        group.style.left = Math.max(10, right - group.offsetWidth) + 'px';
        group.style.top = bottom + 6 + 'px';
        group.style.maxHeight = (innerHeight - bottom - 16) + 'px';
        group.querySelector('[aria-checked=true]').focus();
      } else if (restore) picker.focus({preventScroll:true});
    }
    picker.onclick = () => toggle(group.hidden);
    const dismiss = e => {
      if (!group.hidden && !picker.parentElement.contains(e.target)) toggle(false, false);
    };
    document.addEventListener('pointerdown', dismiss);
    document.addEventListener('focusin', dismiss);
    window.addEventListener('resize', () => { if (!group.hidden) toggle(true); });
    group.onkeydown = e => {
      const buttons = Array.from(group.children);
      const i = buttons.indexOf(e.target), count = buttons.length;
      const next = {ArrowRight:i+1, ArrowDown:i+1, ArrowLeft:i-1, ArrowUp:i-1, Home:0, End:count-1};
      if (e.key === 'Escape') { e.preventDefault(); toggle(false); return; }
      if (!Object.hasOwn(next, e.key)) return;
      e.preventDefault();
      const button = buttons[(next[e.key] + count) % count];
      apply(button.dataset.themeId, true);
      button.focus();
    };
  });
})();
