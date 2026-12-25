'use strict';

// One non-modal reader per workspace, shared by all visible PDF pages.
// Keep it outside the text layer so scrolling and copying a note cannot alter
// the document range or the PDF glyph map.
const canvasNoteReader = (() => {
  const popup = document.createElement('section');
  popup.className = 'canvas-mark-tooltip';
  popup.setAttribute('role', 'dialog');
  popup.setAttribute('aria-label', '阅读批注');
  const header = document.createElement('header');
  const hint = document.createElement('small');
  hint.textContent = '滚动阅读';
  const close = document.createElement('button');
  close.type = 'button';
  close.textContent = '×';
  close.title = '关闭批注 (Esc)';
  close.setAttribute('aria-label', '关闭批注');
  header.append('批注', hint, close);
  const body = document.createElement('div');
  body.tabIndex = 0;
  body.setAttribute('role', 'region');
  body.setAttribute('aria-label', '批注全文');
  popup.append(header, body);

  let anchor, timer, manual = false;
  function keepOpen() {
    clearTimeout(timer);
    timer = undefined;
  }
  function dismiss(restore = false) {
    keepOpen();
    const trigger = restore && manual ? anchor : null;
    anchor = null;
    manual = false;
    popup.remove();
    body.textContent = '';
    trigger?.focus({preventScroll:true});
  }
  function leave() {
    if (manual || timer !== undefined) return;
    // Allow travel across the small gap from an underlined word to its note.
    timer = setTimeout(() => {
      timer = undefined;
      if (!popup.contains(document.activeElement)) dismiss();
    }, 350);
  }
  function show(el, text, {fromList = false, x = null} = {}) {
    if (!fromList && (manual || popup.contains(document.activeElement))) return;
    keepOpen();
    if (anchor === el && body.textContent === text) return;
    manual = fromList;
    anchor = el;
    body.textContent = text;
    body.scrollTop = 0;
    const rect = el.getBoundingClientRect();
    const below = innerHeight - rect.bottom, above = rect.top;
    popup.style.maxHeight = Math.max(100, Math.max(above, below) - 16) + 'px';
    document.body.append(popup);
    const {width, height} = popup.getBoundingClientRect();
    const left = (x ?? rect.left + rect.width / 2) - width / 2;
    const top = below >= height + 16 || below >= above ? rect.bottom + 6 : rect.top - height - 6;
    popup.style.left = Math.max(8, Math.min(left, innerWidth - width - 8)) + 'px';
    popup.style.top = Math.max(8, Math.min(top, innerHeight - height - 8)) + 'px';
    hint.hidden = body.scrollHeight <= body.clientHeight;
    if (manual) body.focus({ preventScroll:true });
  }
  close.onclick = () => dismiss(true);
  popup.onpointerenter = keepOpen;
  popup.onpointerleave = leave;
  function outside(e) {
    if (anchor && !popup.contains(e.target)) dismiss();
  }
  document.addEventListener('pointerdown', outside, true);
  document.addEventListener('focusin', outside, true);
  document.addEventListener('keydown', e => {
    if (anchor && e.key === 'Escape' && !e.isComposing) {
      e.preventDefault();
      e.stopPropagation();
      dismiss(true);
    }
  }, true);
  // Scrolling the note itself (or an unrelated pane) must not close it.
  document.addEventListener('scroll', e => {
    if (anchor && e.target instanceof Node && e.target.contains(anchor)) dismiss();
  }, true);
  window.addEventListener('resize', () => dismiss());
  return {
    show,
    leave: host => { if (host.contains(anchor)) leave(); },
    hide: host => { if (host.contains(anchor)) dismiss(); }
  };
})();

// Render above the original nodes. Splitting text nodes here would invalidate both
// DOM selections and the PDF.js glyph map. Each supplied range spans one text node.
function createCanvasMarks(host, rangesFor, rectsFor = null) {
  const layer = document.createElement('div');
  layer.className = 'canvas-marks';
  layer.setAttribute('aria-hidden', 'true');
  const events = new AbortController();
  const { signal } = events;
  const masks = new Map();
  const notes = [];
  let entries = [], signature;
  const dismiss = () => canvasNoteReader.hide(layer);
  const leave = () => canvasNoteReader.leave(layer);
  function hover(event) {
    if (event.buttons || !notes.length || event.pointerType === 'touch') return;
    const hit = el => {
      const rect = el.getBoundingClientRect();
      return event.clientX >= rect.left && event.clientX <= rect.right &&
        event.clientY >= rect.top && event.clientY <= rect.bottom;
    };
    const hits = notes.filter(({el}) => hit(el));
    if (!hits.length) return leave();
    // Notes behind a covered passage must not give away its contents on hover.
    for (const el of layer.querySelectorAll('[data-kind="hidden"]')) if (hit(el)) return dismiss();
    const texts = new Set(hits.map(item => item.note));
    canvasNoteReader.show(hits[0].el, [...texts].join('\n\n'), {x:event.clientX});
  }

  // Exclude masked characters from the viewport projection. A document read
  // always returns the full document, regardless of presentation effects.
  function read(node, start = 0, end = node.length) {
    const cuts = masks.get(node);
    if (!cuts) return node.data.slice(start, end);
    const parts = [];
    let pos = start;
    for (const cut of cuts) {
      if (cut.start >= end) break;
      if (cut.end <= pos) continue;
      if (cut.start > pos) parts.push(node.data.slice(pos, cut.start));
      pos = Math.max(pos, cut.end);
    }
    if (pos < end) parts.push(node.data.slice(pos, end));
    return parts.join(' … ');
  }

  // PDF glyph boxes can be more accurate than the transparent text layer.
  // Still keep DOM ranges for masking the text returned by visible reads.
  function rectangles(item, origin) {
    const exact = rectsFor?.(item, origin);
    if (exact && item.kind !== 'hidden') return exact;
    const ranges = rangesFor(item);
    if (item.kind === 'hidden') {
      for (const range of ranges) {
        const node = range.startContainer;
        if (!masks.has(node)) masks.set(node, []);
        masks.get(node).push({ start:range.startOffset, end:range.endOffset });
      }
    }
    return exact ?? ranges.flatMap(range => Array.from(range.getClientRects()));
  }

  function paint() {
    if (signal.aborted) return;
    dismiss();
    masks.clear();
    notes.length = 0;
    if (!entries.length) {
      layer.remove();
      layer.replaceChildren();
      return;
    }
    if (!layer.isConnected) host.append(layer);
    const origin = layer.getBoundingClientRect();
    const fragment = document.createDocumentFragment();
    for (const item of entries) {
      let first = true;
      for (const rect of rectangles(item, origin)) {
        if (!rect.width || !rect.height) continue;
        const el = document.createElement('div');
        el.className = 'canvas-mark';
        el.dataset.kind = item.kind;
        if (item.color) el.dataset.color = item.color;
        if (item.id) el.dataset.id = item.id;
        if (first && item.note) el.classList.add('has-note');
        first = false;
        el.style.left = (rect.left - origin.left) + 'px';
        el.style.top = (rect.top - origin.top) + 'px';
        el.style.width = rect.width + 'px';
        el.style.height = rect.height + 'px';
        fragment.append(el);
        if (item.note) notes.push({ el, note:item.note });
      }
    }
    for (const cuts of masks.values()) cuts.sort((a, b) => a.start - b.start);
    layer.replaceChildren(fragment);
  }
  const observer = new ResizeObserver(paint);
  observer.observe(host);
  document.fonts.addEventListener('loadingdone', paint, { signal });
  host.addEventListener('pointermove', hover, { signal });
  host.addEventListener('pointerleave', leave, { signal });
  // The overlay follows its host. Nested horizontal scrolling (code blocks)
  // moves text independently and requires fresh geometry.
  host.addEventListener('scroll', event => event.target === host ? dismiss() : paint(),
    { capture:true, signal });

  function decorate(items, hidden, focus) {
    const next = items.filter(item => !item.orphaned);
    if (focus) next.push({ start:focus.start, end:focus.end, kind:'focus' });
    for (const { start, end } of hidden) next.push({ start, end, kind:'hidden' });
    const key = JSON.stringify(next, ['start', 'end', 'id', 'color', 'kind', 'note']);
    if (key === signature) return;
    signature = key;
    entries = next;
    paint();
  }
  function dispose() {
    events.abort();
    observer.disconnect();
    dismiss();
    layer.remove();
    layer.replaceChildren();
    entries = [];
    notes.length = 0;
    masks.clear();
  }
  return { decorate, read, dispose };
}
