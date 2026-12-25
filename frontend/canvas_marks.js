'use strict';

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
  let entries = [], signature, tooltip;

  function dismiss() {
    tooltip?.remove();
    tooltip = null;
  }
  function hover(event) {
    if (event.buttons || !notes.length || event.pointerType === 'touch') return dismiss();
    const hit = el => {
      const rect = el.getBoundingClientRect();
      return event.clientX >= rect.left && event.clientX <= rect.right &&
        event.clientY >= rect.top && event.clientY <= rect.bottom;
    };
    const texts = new Set();
    for (const { el, note } of notes) if (hit(el)) texts.add(note);
    if (!texts.size) return dismiss();
    // Notes behind a covered passage must not give away its contents on hover.
    for (const el of layer.querySelectorAll('[data-kind="hidden"]')) if (hit(el)) return dismiss();
    if (!tooltip) {
      tooltip = document.createElement('div');
      tooltip.className = 'canvas-mark-tooltip';
      tooltip.setAttribute('role', 'tooltip');
      document.body.append(tooltip);
    }
    const value = [...texts].join('\n');
    if (value !== tooltip.textContent) tooltip.textContent = value;
    const { width, height } = tooltip.getBoundingClientRect();
    tooltip.style.left = Math.max(8, Math.min(event.clientX + 8, innerWidth - width - 8)) + 'px';
    tooltip.style.top = Math.max(8, event.clientY + height + 20 > innerHeight
      ? event.clientY - height - 12 : event.clientY + 12) + 'px';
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
  host.addEventListener('pointerleave', dismiss, { signal });
  host.addEventListener('pointerdown', dismiss, { signal });
  // The overlay follows its host. Nested horizontal scrolling (code blocks)
  // moves text independently and requires fresh geometry.
  host.addEventListener('scroll', event => event.target === host ? dismiss() : paint(),
    { capture:true, signal });
  document.addEventListener('scroll', dismiss, { capture:true, signal });
  document.addEventListener('keydown', event => { if (event.key === 'Escape') dismiss(); }, { signal });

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
