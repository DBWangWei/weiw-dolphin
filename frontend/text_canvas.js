'use strict';

// Source coordinates in the public API count Unicode code points, end exclusive.
// The DOM, textarea, regexes and slices use UTF-16. Convert only at the boundary.
function createTextCanvas(root, doc, view, onDraft = (_text) => {}) {
  const source = view === 'source';
  const ref = Object.freeze({ documentId: doc.documentId, adapter: doc.format + '/v1', version: doc.version });
  const surface = document.createElement(source ? 'textarea' : 'article');
  surface.className = source ? 'text-canvas-source' : 'text-canvas-preview';
  surface.setAttribute('aria-label', doc.name + (source ? ' · 源码' : ' · 阅读'));
  const runs = [];
  const events = new AbortController();
  const { signal } = events;
  let text = doc.text;
  let disposed = false;

  // Each astral code point adds one UTF-16 unit. Cache only these exceptions
  // so that rendering many marks doesn't copy the document for each endpoint.
  let pairs;
  const astral = () => pairs ??= Array.from(text.matchAll(/[\u{10000}-\u{10ffff}]/gu), m => m.index);
  function codePoint(offset) {
    const list = astral();
    return offset - lowerBound(list.length, i => list[i] + 1 >= offset);
  }
  function unit(point) {
    const list = astral();
    return point + lowerBound(list.length, i => list[i] - i >= point);
  }
  const bounds = (start, end) => ({ start: codePoint(start), end: codePoint(end) });
  function locationAt(offset) {
    const line = text.slice(0, offset).split('\n').length;
    return { ref, anchor: codePoint(offset), label: doc.name + ' · 第 ' + line + ' 行' };
  }
  function element(parent, tag) {
    const child = document.createElement(tag);
    parent.append(child);
    return child;
  }
  // Record the original slice while rendering. Never search for the displayed
  // string later: the same word may be present multiple times on one line.
  function add(parent, start, end, value = text.slice(start, end)) {
    if (!value) return;
    const node = document.createTextNode(value);
    parent.append(node);
    runs.push({ node, start, end, exact: value === text.slice(start, end) });
  }

  // A conservative Markdown subset. Link labels are inert, destinations never
  // become DOM attributes, and fenced code is literal (including HTML).
  function inline(parent, start, end) {
    const parts = /\x60([^\x60]+)\x60|\*\*([^*]+)\*\*|__([^_]+)__|\*([^*]+)\*|_([^_]+)_|!?\[([^\[\]]+)\]\([^()\n]*\)/g;
    let pos = start;
    for (const match of text.slice(start, end).matchAll(parts)) {
      const at = start + match.index;
      const i = match.findIndex((value, index) => index > 0 && value !== undefined);
      const tag = ['', 'code', 'strong', 'strong', 'em', 'em', 'a'][i];
      const left = at + (tag === 'strong' || match[0].startsWith('![') ? 2 : 1);
      add(parent, pos, at);
      add(element(parent, tag), left, left + match[i].length);
      pos = at + match[0].length;
    }
    add(parent, pos, end);
  }

  function markdown() {
    let offset = 0;
    let fence, code, list, paragraph;
    for (const line of text.split('\n')) {
      const start = offset, end = start + line.length;
      offset = end + 1;
      if (fence) {
        if (line.trim() === fence) fence = null;
        else add(code, start, Math.min(offset, text.length));
        continue;
      }
      const marker = line.match(/^ {0,3}(\x60{3,}|~{3,})/);
      const bullet = line.match(/^\s*([-*+]|\d+[.)])\s+/);
      const heading = line.match(/^ {0,3}(#{1,6}|>)\s+/);
      if (!bullet) list = null;
      if (!line.trim() || marker || bullet || heading) paragraph = null;
      if (marker) {
        fence = marker[1];
        code = element(surface, 'pre');
      } else if (bullet) {
        const tag = /^\d/.test(bullet[1]) ? 'ol' : 'ul';
        if (list?.localName !== tag) list = element(surface, tag);
        inline(element(list, 'li'), start + bullet[0].length, end);
      } else if (heading) {
        const tag = heading[1] === '>' ? 'blockquote' : 'h' + heading[1].length;
        inline(element(surface, tag), start + heading[0].length, end);
      } else if (line.trim()) {
        if (paragraph) add(paragraph, start - 1, start);
        else paragraph = element(surface, 'p');
        inline(paragraph, start, end);
      }
    }
  }

  function htmlText(parent, start, end) {
    const named = { amp: '&', lt: '<', gt: '>', quot: '"', apos: "'", nbsp: '\u00a0', hellip: '…', mdash: '—', ndash: '–' };
    const entity = /&(amp|lt|gt|quot|apos|nbsp|hellip|mdash|ndash|#\d{1,7}|#[xX][a-f\dA-F]{1,6});/g;
    let pos = start;
    for (const entry of text.slice(start, end).matchAll(entity)) {
      const at = start + entry.index;
      add(parent, pos, at);
      pos = at + entry[0].length;
      const key = entry[1];
      const n = Number('0' + key.slice(1));
      const value = named[key] ?? (n > 0 && n <= 0x10ffff && !(n >= 0xd800 && n <= 0xdfff)
        ? String.fromCodePoint(n) : '�');
      add(parent, at, pos, value);
    }
    add(parent, pos, end);
  }

  // Tokens are inspected as strings, never handed to an HTML parser. Build
  // only allowlisted structural elements with zero imported attributes.
  function html() {
    const allowed = new Set(('h1 h2 h3 h4 h5 h6 p a b i em strong s u small code pre sub sup br hr ' +
      'ul ol li blockquote figure figcaption table thead tbody tr th td div section article span').split(' '));
    const hidden = new Set('head title script style noscript iframe object template svg math textarea'.split(' '));
    const stack = [surface];
    const tag = /<(\/?)\s*([a-zA-Z][\w:-]*)\b(?:[^<>"']|"[^"]*"|'[^']*')*>/y;
    let pos = 0;
    while (pos < text.length) {
      const parent = stack[stack.length - 1];
      const at = text.indexOf('<', pos);
      htmlText(parent, pos, at === -1 ? text.length : at);
      if (at === -1) break;
      if (text.startsWith('<!', at)) {
        const stop = text.startsWith('<!--', at) ? '-->' : '>';
        const end = text.indexOf(stop, at + 2);
        if (end === -1) break;
        pos = end + stop.length;
        continue;
      }
      tag.lastIndex = at;
      const match = tag.exec(text);
      if (!match) {
        add(parent, at, at + 1);
        pos = at + 1;
        continue;
      }
      pos = tag.lastIndex;
      const name = match[2].toLowerCase();
      if (match[1]) {
        for (let i = stack.length - 1; i > 0; --i) {
          if (stack[i].localName === name) {
            stack.length = i;
            break;
          }
        }
      } else if (hidden.has(name)) {
        const close = new RegExp('<\\/\\s*' + name + '\\s*>', 'ig');
        close.lastIndex = pos;
        if (!close.test(text)) break;
        pos = close.lastIndex;
      } else if (allowed.has(name) && stack.length < 100) {
        const el = element(parent, name);
        if (name !== 'br' && name !== 'hr' && !match[0].endsWith('/>')) stack.push(el);
      }
    }
  }

  if (surface instanceof HTMLTextAreaElement) {
    surface.spellcheck = false;
    surface.value = text;
    surface.addEventListener('input', () => {
      text = surface.value;
      pairs = null;
      onDraft(text);
    }, { signal });
  } else {
    surface.tabIndex = 0;
    if (doc.format === 'markdown') markdown();
    else if (doc.format === 'html') html();
    else add(element(surface, 'p'), 0, text.length);
  }
  root.replaceChildren(surface);

  /** @returns {import('./canvas').Selection | null} */
  function selection() {
    if (disposed) return null;
    let start, end, selected, exact, surroundings;
    if (surface instanceof HTMLTextAreaElement) {
      start = surface.selectionStart;
      end = surface.selectionEnd;
      selected = text.slice(start, end);
      exact = true;
    } else {
      const sel = window.getSelection();
      if (!sel?.rangeCount || sel.isCollapsed) return null;
      const range = sel.getRangeAt(0);
      if (!surface.contains(range.commonAncestorContainer)) return null;
      // A browser can return element boundaries when a whole label is selected.
      // Limit write authority to one displayed run even if other runs look alike.
      const first = runs.find((run) => range.intersectsNode(run.node) &&
        !(run.node === range.startContainer && range.startOffset === run.node.length));
      if (!first) return null;
      selected = sel.toString();
      const left = range.startContainer === first.node ? range.startOffset : 0;
      const right = range.endContainer === first.node ? range.endOffset : first.node.length;
      start = first.start + (first.exact ? left : 0);
      end = first.start + right;
      exact = first.exact && text.slice(start, end) === selected && range.toString() === selected;
      if (doc.format === 'html' || !exact) {
        // Read neighbours from inert rendered nodes. Tag attributes, skipped
        // scripts and hidden link destinations must stay out of this context.
        const context = document.createRange();
        context.selectNodeContents(surface);
        context.setEnd(range.startContainer, range.startOffset);
        const before = Array.from(context.toString().slice(-842)).slice(-420).join('');
        context.selectNodeContents(surface);
        context.setStart(range.endContainer, range.endOffset);
        const after = Array.from(context.toString().slice(0, 842)).slice(0, 420).join('');
        surroundings = { before, after };
      }
    }
    if (!selected.trim()) return null;
    return {
      ref, format: 'text', text: selected, surroundings, location: locationAt(start),
      range: exact && text === doc.text ? { kind: 'range', ref, anchor: bounds(start, end) } : null,
    };
  }
  function onSelectionChange(listener) {
    const changed = () => {
      if (!disposed && (!source || document.activeElement === surface) && selection()) listener();
    };
    const target = source ? surface : document;
    const name = source ? 'select' : 'selectionchange';
    target.addEventListener(name, changed, { signal });
    return () => target.removeEventListener(name, changed);
  }

  function span(node, a, b) {
    const r = document.createRange();
    r.setStart(node, a);
    r.setEnd(node, b);
    return r;
  }
  // A textarea has no accessible DOM text nodes. A short-lived layout mirror
  // with the same inner width and font accounts for soft wrapping and CJK.
  function layout(use) {
    const rect = surface.getBoundingClientRect();
    const top = Math.max(0, rect.top);
    const bottom = Math.min(innerHeight, rect.bottom);
    if (!source) return use(runs, top, bottom);
    const mirror = element(root, 'div');
    mirror.className = 'text-canvas-source text-canvas-mirror';
    mirror.style.width = surface.clientWidth + 'px';
    const node = document.createTextNode(text);
    mirror.append(node);
    try {
      const shift = mirror.getBoundingClientRect().top + surface.scrollTop - rect.top;
      return use([{ node, start: 0, end: text.length, exact: true }], top + shift, bottom + shift);
    } finally {
      mirror.remove();
    }
  }
  function lowerBound(size, test) {
    let lo = 0, hi = size;
    while (lo < hi) {
      const mid = Math.floor((lo + hi) / 2);
      if (test(mid)) hi = mid;
      else lo = mid + 1;
    }
    return lo;
  }
  // Clip even within a single long wrapped paragraph. A fully off-screen
  // paragraph must not become implicit model context.
  function visiblePieces() {
    if (disposed) return [];
    return layout((items, top, bottom) => {
      const pieces = [];
      if (top >= bottom) return pieces;
      for (const run of items) {
        const { node } = run;
        const size = node.length;
        const rect = span(node, 0, size).getBoundingClientRect();
        if (!rect.height || !rect.width || rect.bottom <= top || rect.top >= bottom) continue;
        const a = rect.top >= top ? 0 : lowerBound(size,
          (i) => span(node, 0, i + 1).getBoundingClientRect().bottom > top);
        const b = rect.bottom <= bottom ? size : lowerBound(size,
          (i) => span(node, i, size).getBoundingClientRect().top >= bottom);
        if (a < b) pieces.push({ node, value: marks ? marks.read(node, a, b) : node.data.slice(a, b),
          start: run.exact ? run.start + a : run.start, end: run.exact ? run.start + b : run.end });
      }
      return pieces;
    });
  }
  function visibleRange() {
    const pieces = visiblePieces();
    return pieces.length ? bounds(pieces[0].start, pieces[pieces.length - 1].end) : { start: 0, end: 0 };
  }
  function getLocation() {
    const first = visiblePieces()[0];
    return first ? locationAt(first.start) : null;
  }
  function reveal(location) {
    const at = location?.ref;
    if (disposed || at?.documentId !== ref.documentId || at?.adapter !== ref.adapter ||
        at?.version !== ref.version || !Number.isInteger(location.anchor) ||
        location.anchor < 0 || location.anchor > codePoint(text.length)) return false;
    const offset = unit(location.anchor);
    return layout((items, top) => {
      const run = items.find((r) => r.end > offset) ?? items[items.length - 1];
      if (!run?.node.length) return false;
      const a = run.exact ? Math.max(0, Math.min(run.node.length - 1, offset - run.start)) : 0;
      const y = span(run.node, a, a + 1).getBoundingClientRect().top;
      surface.scrollTop += y - top - 12;
      return true;
    });
  }
  /** @type {import('./canvas').Canvas['read']} */
  async function read(scope, format, abort) {
    if (!['document', 'visible'].includes(scope) || !['text', 'markdown'].includes(format))
      throw new TypeError('Unknown projection');
    abort?.throwIfAborted();
    let value = '';
    if (source || (scope === 'document' && doc.format === 'markdown' && format === 'markdown')) {
      const pieces = scope === 'visible' ? visiblePieces() : null;
      value = pieces ? pieces.map((p) => p.value).join('') : text;
    } else {
      const pieces = scope === 'visible' ? visiblePieces() : runs.map((r) => ({ node: r.node, value: r.node.data }));
      let previous;
      for (const piece of pieces) {
        if (!piece.value) continue;
        const block = piece.node.parentElement.closest('p,h1,h2,h3,h4,h5,h6,li,pre,blockquote,td,th,div,article');
        if (block !== previous) {
          if (value) value += '\n';
          if (format === 'markdown') {
            if (/^H[1-6]$/.test(block.tagName)) value += '#'.repeat(Number(block.tagName[1])) + ' ';
            if (block.tagName === 'LI') value += '- ';
          }
        }
        previous = block;
        value += piece.value;
      }
    }
    return { ref, scope, format, text: value, granularity: 'exact' };
  }

  let marks;
  function mappedRanges({start, end}) {
    if (source || disposed || !Number.isInteger(start) || !Number.isInteger(end) ||
        start < 0 || start >= end || end > codePoint(text.length)) return [];
    const a = unit(start), b = unit(end);
    const ranges = [];
    let pos = a;
    // An attribute, Markdown delimiter or decoded entity has no exact glyph
    // range. Don't move its annotation to a nearby run or a repeated phrase.
    for (let i = lowerBound(runs.length, i => runs[i].end > a); i < runs.length; i++) {
      const run = runs[i];
      if (run.start >= b) break;
      if (!run.exact || /\S/.test(text.slice(pos, run.start))) return [];
      const left = Math.max(a, run.start);
      pos = Math.min(b, run.end);
      ranges.push(span(run.node, left - run.start, pos - run.start));
    }
    return /\S/.test(text.slice(pos, b)) ? [] : ranges;
  }
  function canDisplay(range) {
    return mappedRanges(range).some(r => Array.from(r.getClientRects()).some(rect => rect.width && rect.height));
  }
  function decorate(items = [], hidden = [], focus = null) {
    if (source || disposed || (!items.length && !hidden.length && !focus && !marks)) return;
    marks ??= createCanvasMarks(surface, mappedRanges);
    marks.decorate(items, hidden, focus);
  }
  const painted = new Map();
  function highlight(selected, locked = []) {
    if (source || disposed || !window.CSS?.highlights || !window.Highlight) return;
    const colors = { 'text-quote': selected ? [selected] : [], 'text-pending': locked };
    for (const [key, list] of Object.entries(colors)) {
      const ranges = [];
      for (const { start, end } of list) {
        const a = unit(start), b = unit(end);
        for (const run of runs) {
          if (!run.exact || run.start >= b || run.end <= a) continue;
          ranges.push(span(run.node, Math.max(a - run.start, 0), Math.min(b, run.end) - run.start));
        }
      }
      if (ranges.length) {
        const h = new Highlight(...ranges);
        CSS.highlights.set(key, h);
        painted.set(key, h);
      } else CSS.highlights.delete(key);
    }
  }
  function dispose() {
    disposed = true;
    marks?.dispose();
    events.abort();
    for (const [key, value] of painted) if (CSS.highlights.get(key) === value) CSS.highlights.delete(key);
    surface.remove();
  }
  /** @type {import('./canvas').FileCanvas} */
  const canvas = {
    ref, capabilities: { formats: ['text', 'markdown'], targets: ['range', 'document'], saveModes: doc.format === 'pdf' ? ['export'] : ['save'] },
    getSelection: selection, onSelectionChange, read, getLocation, reveal, decorate, canDisplay,
  };
  return { ...canvas, dispose, visibleRange, getText: () => text, highlight };
}
