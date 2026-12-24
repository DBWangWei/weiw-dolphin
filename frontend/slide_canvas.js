'use strict';

// The DOM counts UTF-16 code units. Reader's offsets count Unicode code points.
function textOffsets(element, range) {
  const prefix = document.createRange();
  prefix.selectNodeContents(element);
  prefix.setEnd(range.startContainer, range.startOffset);
  const start = Array.from(prefix.toString()).length;
  return { start, end: start + Array.from(range.toString()).length };
}

function textRange(element, part) {
  if (!element) return null;
  const range = document.createRange();
  const walk = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
  let offset = 0;
  while (walk.nextNode()) {
    const n = /** @type {Text} */ (walk.currentNode);
    const chars = Array.from(n.data), end = offset + chars.length;
    if (offset <= part.start && part.start < end)
      range.setStart(n, chars.slice(0, part.start - offset).join('').length);
    if (offset < part.end && part.end <= end) {
      range.setEnd(n, chars.slice(0, part.end - offset).join('').length);
      return range;
    }
    offset = end;
  }
  return null;
}

// Presentation adapter and compatibility bridge for the existing /action wire format.
// Only the adapter knows about page numbers, block IDs and code-point offsets.
function createSlideCanvas({ state, info, elements, root, menu, toolbar, show, exportDocument }) {
  const adapter = 'slides/v1';
  const documentId = state.documentId ?? crypto.randomUUID(); // Offline copy, valid for this opening only.
  const ref = () => Object.freeze({ documentId, adapter, version: state.version });
  const owns = (value) => value?.documentId === documentId && value.adapter === adapter;
  const value = (id) => Object.hasOwn(state.blocks, id) ? state.blocks[id] : info[id].text;
  const pageLabel = (page) => '第 ' + page + ' 页';
  const locationOf = (id, at = ref()) => {
    if (!elements.has(id)) return null;
    return { ref: at, anchor: id, label: pageLabel(info[id].page) + ' · ' + info[id].label };
  };
  const label = (parts) =>
    (locationOf(parts[0]?.id)?.label ?? '') + (parts.length > 1 ? ' · ' + parts.length + ' 段' : '');

  function* visibleBlocks() {
    const top = Math.max(0, toolbar.getBoundingClientRect().bottom);
    for (const [id, el] of elements) {
      if (!value(id) || el.checkVisibility?.({ visibilityProperty: true }) === false) continue;
      const rect = el.getBoundingClientRect();
      if (rect.height > 0 && rect.width > 0 && rect.bottom > top && rect.top < innerHeight &&
          rect.right > 0 && rect.left < innerWidth) yield id;
    }
  }

  function getLocation() {
    const first = visibleBlocks().next();
    if (!first.done) return locationOf(first.value);
    const page = Number(menu.value) + 1;
    for (const id of elements.keys()) if (info[id].page === page) return locationOf(id);
    return null;
  }

  function reveal(location, { flash = false } = {}) {
    if (!owns(location?.ref) || location.ref.version > state.version) return false;
    const el = elements.get(location.anchor);
    if (!el) return false;
    const details = el.closest('details');
    if (details) details.open = true;
    const target = el.textContent ? el : el.parentElement;
    target.scrollIntoView({ block: 'center', behavior: 'instant' });
    if (flash) {
      target.classList.remove('justChanged');
      void target.offsetWidth;
      target.classList.add('justChanged');
    }
    return true;
  }

  /** @returns {import('./canvas').Selection} */
  function quote(parts, text, base) {
    const at = Object.freeze({ documentId, adapter, version: base });
    return {
      ref: at, format: 'text', text, location: locationOf(parts[0].id, at),
      range: { kind: 'range', ref: at, anchor: parts },
    };
  }

  function selectedRange() {
    const selection = window.getSelection();
    if (!selection?.rangeCount || selection.isCollapsed) return null;
    const r = selection.getRangeAt(0);
    return root.contains(r.startContainer) && root.contains(r.endContainer) ? r : null;
  }

  // Notify the host synchronously so it can snapshot before focus moves to chat.
  function onSelectionChange(listener) {
    const changed = () => {
      if (selectedRange()) listener();
    };
    document.addEventListener('selectionchange', changed);
    return () => document.removeEventListener('selectionchange', changed);
  }

  function getSelection() {
    const r = selectedRange();
    if (!r) return null;
    const parts = [], values = [];
    for (const [id, el] of elements) {
      if (!r.intersectsNode(el) || !el.getClientRects().length) continue;
      const sub = document.createRange();
      sub.selectNodeContents(el);
      if (el.contains(r.startContainer)) sub.setStart(r.startContainer, r.startOffset);
      if (el.contains(r.endContainer)) sub.setEnd(r.endContainer, r.endOffset);
      const text = sub.toString();
      if (!text.trim()) continue;
      parts.push({ id, ...textOffsets(el, sub) });
      values.push(text);
    }
    return parts.length ? quote(parts, values.join('\n'), state.version) : null;
  }

  /** @type {import('./canvas').Canvas['read']} */
  async function read(scope, format, signal) {
    if (scope !== 'visible' && scope !== 'document') throw new TypeError('Unknown read scope');
    if (format !== 'markdown' && format !== 'text') throw new TypeError('Unknown read format');
    signal?.throwIfAborted();
    const lines = [];
    const escaped = (s) => s.replace(/[\\\x60*_[\]<>#~|]/g, '\\$&');
    for (const id of scope === 'visible' ? visibleBlocks() : elements.keys()) {
      const text = value(id);
      if (!text) continue;
      // This is a projection for reading. Its offsets are never source offsets.
      const heading = info[id].group.endsWith('heading');
      lines.push(format === 'text' ? text : (heading ? '## ' : '') + escaped(text));
    }
    return { ref: ref(), scope, format, granularity: scope === 'visible' ? 'block' : 'exact',
             text: lines.join(format === 'text' ? '\n' : '\n\n') };
  }

  const hits = (a, b) => a.id === b.id && a.start < b.end && a.end > b.start;
  // Rebase a draft for local highlighting. The server rechecks every range before writing.
  function resolve(selection) {
    if (!selection) return [];
    const target = selection.range;
    if (!owns(target?.ref) || target.ref.version > state.version) return null;
    const parts = target.anchor.map((p) => ({ ...p }));
    for (const v of (state.history || []).slice(target.ref.version + 1)) {
      for (const p of parts) {
        let delta = 0;
        for (const e of v.request.patches || []) {
          if (p.id !== e.id) continue;
          if (hits(p, e)) return null;
          if (e.end <= p.start) delta += Array.from(e.text).length - (e.end - e.start);
        }
        p.start += delta;
        p.end += delta;
      }
    }
    const actual = parts.map((p) => Array.from(value(p.id)).slice(p.start, p.end).join('')).join('\n');
    return actual === selection.text ? parts : null;
  }

  function targetProblem(target, locks) {
    if (!target) return '原文已改动，请重新选取原文。';
    if (!target.length) return '提问时未引用正文，无法替换原文。';
    if (target.some((a) => locks.some((b) => hits(a, b)))) return '选区与进行中的修订重叠，暂时只能提问。';
    if (target.some((p) => info[p.id].page !== info[target[0].id].page))
      return '跨页选区只能提问。请在同一页内修订。';
    return '';
  }

  /** @type {import('./canvas').Canvas} */
  const canvas = {
    get ref() { return ref(); },
    capabilities: {
      formats: ['text', 'markdown'],
      targets: state.token ? ['range'] : [],
      saveModes: ['export'],
    },
    getSelection, onSelectionChange, read, getLocation, reveal,
  };

  // Temporary transport adapter for the slide service. Not part of the Canvas API.
  const bridge = {
    contains: (node) => root.contains(node),
    hasSelection: () => !!selectedRange(),
    quoteRect: () => selectedRange()?.getBoundingClientRect(),
    resolve, targetProblem, label, exportDocument,
    selectionLabel: (selection) => selection.range ? label(selection.range.anchor) : selection.location.label,
    original: () => Object.fromEntries(Object.entries(info).map(([k, v]) => [k, v.text])),
    changeLocation: (change) => locationOf(change.id),
    targetLocation: (parts) => locationOf(parts?.[0]?.id),
    highlightRanges: (parts) => parts.map((p) => textRange(elements.get(p.id), p)).filter(Boolean),
    requestLabel: (request) => request.page ? pageLabel(request.page) : '',
    restore(request) {
      const src = request.origin;
      return src?.parts?.length ? quote(src.parts, src.quote, src.version) : null;
    },
    fields(selection) {
      if (selection?.answerRef) {
        return { page: state.chat[selection.answerRef.index].request.page, base: state.version, parts: [] };
      }
      if (!selection) return { page: Number(menu.value) + 1, base: state.version, parts: [] };
      if (!owns(selection.range?.ref)) throw new Error('选区不属于当前文档。');
      const parts = selection.range.anchor;
      return { page: info[parts[0].id].page, base: selection.range.ref.version, parts };
    },
    accept(next) {
      if (next.documentId !== documentId || next.version < state.version) return false;
      if (next.version !== state.version) show(next.blocks);
      state = next;
      return true;
    },
  };
  return { canvas, bridge };
}
