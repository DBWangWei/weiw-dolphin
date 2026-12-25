'use strict';

// Each mounted view owns one PDF.js document and releases its worker on disposal.
function createPdfCanvas(root, doc, token, original, settings) {
  const ref = Object.freeze({ documentId: doc.documentId, version: doc.version, adapter: 'pdf/v1' });
  const source = Array.from(/** @type {string} */ (doc.text));
  const readOnly = original || !doc.text.trim();
  const spans = readOnly ? [] : doc.pdfSpans;
  const events = new AbortController();
  const { signal } = events;
  const resource = '/pdf/' + doc.documentId + '/' + doc.opened + '/' + doc.version + '/';
  const pages = [];
  const rendered = new Set();
  const listeners = new Set();
  let lib, loading, pdf, observer, firstView, width, current = 1, frame;
  let selected, locked = [];
  let annotations = [], hidden = [], focus;
  const icons = {
    prev: 'M5 14l7-7 7 7', next: 'M5 10l7 7 7-7',
    minus: 'M4 12h16', plus: 'M4 12h16M12 4v16',
    fit: 'M3 4v16M21 4v16M6 12h12M9 9l-3 3 3 3M15 9l3 3-3 3',
  };
  function add(parent, tag, cls, text = '') {
    const el = document.createElement(tag);
    el.className = cls;
    el.textContent = text;
    parent.append(el);
    return el;
  }
  const host = add(root, 'div', 'pdf-view');
  const tools = add(host, 'div', 'pdf-toolbar');
  function button(cls, title, icon, action) {
    const el = add(tools, 'button', 'pdf-' + cls);
    el.title = title;
    el.setAttribute('aria-label', title);
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('aria-hidden', 'true');
    const path = document.createElementNS(svg.namespaceURI, 'path');
    path.setAttribute('d', icons[icon]);
    svg.append(path);
    el.append(svg);
    el.onclick = action;
    return el;
  }
  const prev = button('prev', '上一页', 'prev', () => go(current - 1));
  const input = add(tools, 'input', 'pdf-page-number');
  input.inputMode = 'numeric';
  input.disabled = true;
  input.placeholder = '–';
  input.setAttribute('aria-label', '跳转至页码');
  const count = add(tools, 'span', 'pdf-count', '/ …');
  const next = button('next', '下一页', 'next', () => go(current + 1));
  add(tools, 'span', 'pdf-divider');
  button('zoom-out', '缩小', 'minus', () => zoom(-1));
  const scaleLabel = add(tools, 'span', 'pdf-scale', '…');
  button('zoom-in', '放大', 'plus', () => zoom(1));
  add(button('fit', '适合宽度', 'fit', () => zoom(0)), 'span', '', '适合宽度');
  for (const button of tools.querySelectorAll('button')) button.disabled = true;
  const scroll = add(host, 'div', 'pdf-scroll');
  scroll.tabIndex = 0;
  scroll.setAttribute('aria-label', doc.name + (original ? ' · 原件对照' : ' · PDF 阅读'));
  const status = add(scroll, 'div', 'pdf-status', '正在打开 PDF…');
  const stack = add(scroll, 'div', 'pdf-stack');
  function indicator(number) {
    current = number;
    if (document.activeElement !== input) input.value = String(current);
    prev.disabled = current <= 1;
    next.disabled = current >= pages.length;
  }
  function go(number, fraction = 0) {
    const p = pages[number - 1];
    if (!p) return;
    scroll.scrollTop = p.el.offsetTop - pages[0].el.offsetTop + fraction * p.el.offsetHeight;
    indicator(number);
    render(p);
  }
  input.onfocus = () => input.select();
  input.onchange = () => {
    const value = Number(input.value);
    if (Number.isInteger(value)) go(Math.max(1, Math.min(value, pages.length)));
    input.value = String(current);
  };
  input.onkeydown = e => {
    if (e.key === 'Enter') input.blur();
    if (e.key === 'Escape') { input.value = String(current); input.blur(); }
  };
  function atTop() {
    if (scroll.scrollHeight <= scroll.clientHeight) return pages[current - 1];
    if (scroll.scrollTop > 0 && scroll.scrollTop + scroll.clientHeight >= scroll.scrollHeight - 1)
      return pages[pages.length - 1];
    let lo = 0, hi = pages.length;
    const threshold = scroll.scrollTop + Math.min(80, scroll.clientHeight / 3);
    while (lo < hi) {
      const i = (lo + hi) >> 1;
      if (pages[i].el.offsetTop - pages[0].el.offsetTop <= threshold) lo = i + 1;
      else hi = i;
    }
    return pages[Math.max(0, lo - 1)];
  }
  scroll.onscroll = () => {
    if (frame) return;
    frame = requestAnimationFrame(() => {
      frame = null;
      if (pages.length) {
        indicator(atTop().number);
        for (const p of visible()) render(p);
      }
    });
  };
  function fitWidth() {
    return Math.max(120, scroll.clientWidth - (innerWidth <= 540 ? 16 : 48));
  }
  function size(p) {
    const scale = settings.scale || fitWidth() / p.view.width;
    p.el.style.width = Math.floor(p.view.width * scale) + 'px';
    p.el.style.height = Math.floor(p.view.height * scale) + 'px';
    return scale;
  }
  function zoom(direction) {
    if (!firstView) return;
    const here = atTop();
    const part = position(here);
    const scale = settings.scale || fitWidth() / here.view.width;
    settings.scale = direction ? Math.max(.25, Math.min(6, scale * 1.2 ** direction)) : null;
    layout();
    go(here.number, part);
  }
  function layout() {
    width = scroll.clientWidth;
    for (const p of pages) {
      evict(p);
      size(p);
    }
    const scale = settings.scale || fitWidth() / firstView.width;
    scaleLabel.textContent = Math.round(scale * 75) + '%';
    for (const p of visible()) render(p);
  }
  const resize = new ResizeObserver(() => {
    if (firstView && !settings.scale && width !== scroll.clientWidth) zoom(0);
  });
  resize.observe(scroll);
  function visible() {
    const viewport = scroll.getBoundingClientRect();
    const result = [];
    let start = (atTop()?.number || 1) - 1;
    while (start > 0 && pages[start - 1].el.getBoundingClientRect().bottom > viewport.top) start--;
    for (let i = start; i < pages.length; i++) {
      const rect = pages[i].el.getBoundingClientRect();
      if (rect.top >= viewport.bottom) break;
      if (rect.bottom > viewport.top) result.push(pages[i]);
    }
    return result;
  }
  function evict(p) {
    if (!rendered.delete(p)) return;
    p.task?.cancel();
    p.layer?.cancel();
    p.marks?.dispose();
    p.marks = null;
    p.el.replaceChildren();
    p.pending = p.task = p.layer = p.measuring = p.boxes = null;
    p.glyphs = undefined;
    p.page?.cleanup();
    p.page = null;
  }

  // Map non-space glyphs only when the entire page matches in reading order.
  // A duplicate phrase on another page can never supply a replacement target.
  const compact = text => text.replace(/[\s\u200b]/gu, '');
  function mapPage(p, layer) {
    const bounds = spans[p.number - 1];
    if (!bounds) return null;
    let [i, end] = bounds;
    const glyphs = [];
    const walker = document.createTreeWalker(layer, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const node = /** @type {Text} */ (walker.currentNode);
      for (const m of node.data.matchAll(/[^\s\u200b]/gu)) {
        while (i < end && !compact(source[i])) i++;
        if (i >= end || source[i] !== m[0]) return null;
        glyphs.push({ node, offset:m.index, length:m[0].length, at:i++ });
      }
    }
    return i === end ? glyphs : null;
  }
  function overlaps(p, item) {
    const bounds = spans[p.number - 1];
    return bounds && item.start < bounds[1] && item.end > bounds[0];
  }

  // Use the same verified glyphs as selection. Keep a separate range per
  // PDF.js text node so that a partial mask can be removed from visible reads.
  function pageRanges(p, {start, end}) {
    const ranges = [];
    const { glyphs } = p;
    if (!glyphs) return ranges;
    let i = glyphs.findIndex(g => g.at >= start);
    while (i >= 0 && i < glyphs.length && glyphs[i].at < end) {
      const first = glyphs[i++];
      while (i < glyphs.length && glyphs[i].node === first.node && glyphs[i].at < end) i++;
      const last = glyphs[i - 1];
      const r = document.createRange();
      r.setStart(first.node, first.offset);
      r.setEnd(last.node, last.offset + last.length);
      ranges.push(r);
    }
    return ranges;
  }
  // TextLayer fits whole spans to the PDF line. Its browser font cannot
  // reproduce per-glyph kerning, word spacing or justified lines. Measure
  // only pages we mark or locate, reusing the normalized boxes across zoom.
  const measurements = new Map();
  function geometry(p) {
    if (p.boxes) return Promise.resolve(p.boxes);
    if (measurements.has(p)) return measurements.get(p);
    const request = fetch(resource + 'geometry/' + p.number,
      { signal, headers:{'X-Reader':token}, cache:'no-store' }).then(async response => {
        if (!response.ok) throw new Error('PDF 坐标不可用');
        const {lines} = await response.json();
        const boxes = new Map();
        for (const [line, row] of lines.entries()) {
          for (const [at,x0,y0,x1,y1] of row) boxes.set(at,{line,x0,y0,x1,y1});
        }
        return boxes;
      }).catch(() => {
        // Retain the original verified DOM fallback for unavailable geometry.
        measurements.delete(p);
        return new Map();
      });
    if (measurements.size >= 6) measurements.delete(measurements.keys().next().value);
    measurements.set(p,request);
    return request;
  }

  // Keep one rectangle per physical line, using only the requested letters.
  // Never transfer a match to another occurrence when a page is ambiguous.
  function lineBoxes(p, boxes, {start, end}) {
    const [a,b] = spans[p.number - 1];
    const result = [];
    let rect;
    for (let at = Math.max(a,start); at < Math.min(b,end); at++) {
      if (!compact(source[at])) continue;
      const glyph = boxes.get(at);
      if (!glyph) return null;
      if (rect?.line !== glyph.line) {
        rect = { ...glyph };
        result.push(rect);
      } else {
        rect.x0 = Math.min(rect.x0,glyph.x0);
        rect.y0 = Math.min(rect.y0,glyph.y0);
        rect.x1 = Math.max(rect.x1,glyph.x1);
        rect.y1 = Math.max(rect.y1,glyph.y1);
      }
    }
    return result;
  }
  function displayRect({x0,y0,x1,y1}, page) {
    return new DOMRect(page.left + x0 * page.width, page.top + y0 * page.height,
      (x1-x0) * page.width, (y1-y0) * page.height);
  }
  function pageRects(p, item, origin) {
    return lineBoxes(p,p.boxes,item)?.map(box => displayRect(box, origin));
  }
  function decoratePage(p) {
    if (readOnly || p.glyphs === undefined) return;
    const here = item => overlaps(p, item);
    const items = annotations.filter(here);
    if (selected && here(selected)) items.push({...selected,kind:'quote'});
    for (const item of locked) if (here(item)) items.push({...item,kind:'pending'});
    const masks = hidden.filter(here);
    const match = focus && here(focus) ? focus : null;
    if (!items.length && !masks.length && !match && !p.marks) return;
    if (!p.boxes) {
      const layer = p.layer;
      p.measuring ??= geometry(p).then(boxes => {
        if (signal.aborted || p.layer !== layer) return;
        p.boxes = boxes;
        // Re-read the current marks, including removals while measuring.
        decoratePage(p);
      });
      return p.measuring;
    }
    p.marks ??= createCanvasMarks(p.el, item => pageRanges(p, item),
      (item, origin) => pageRects(p,item,origin));
    p.marks.decorate(items, masks, match);
  }
  function decorate(items = [], masks = [], match = null) {
    if (readOnly || signal.aborted) return;
    annotations = items;
    hidden = masks;
    focus = match;
    for (const p of rendered) decoratePage(p);
  }
  async function canDisplay({start, end}, purpose = 'mask') {
    if (readOnly || !Number.isInteger(start) || !Number.isInteger(end) || start < 0 ||
        start >= end || end > source.length || !compact(source.slice(start, end).join(''))) return false;
    await ready;
    if (signal.aborted || !pages.length || spans.length !== pages.length) return false;
    const targets = pages.filter(p => overlaps(p, {start, end}));
    for (const p of targets) {
      // Location can use a unique line even if the text layer's page order
      // differs. Keep the stricter whole-page verification for masks and edits.
      if (purpose === 'locate' && lineBoxes(p,await geometry(p),{start,end})?.length) continue;
      if (p.pending) await p.pending;
      if (signal.aborted) return false;
      if (p.pending) {
        if (!p.glyphs) return false;
      } else {
        // Avoid mounting offscreen canvases for a search or a saved location.
        const page = await pdf.getPage(p.number);
        const content = await page.getTextContent();
        const [a, b] = spans[p.number - 1];
        if (signal.aborted || compact(content.items.map(i => i.str).join('')) !==
            compact(source.slice(a, b).join(''))) return false;
      }
    }
    return targets.length > 0;
  }
  function render(p) {
    if (p.pending || signal.aborted) return p.pending;
    rendered.add(p);
    const active = () => !signal.aborted && p.pending === work;
    const work = (async () => {
      const page = await pdf.getPage(p.number);
      if (!active()) return;
      p.page = page;
      p.view = page.getViewport({ scale:1 });
      const viewport = page.getViewport({ scale:size(p) });
      const canvas = add(p.el, 'canvas', '');
      canvas.setAttribute('aria-hidden','true');
      // Wait for the masking layer before displaying a re-rendered page.
      if (hidden.some(item => overlaps(p, item))) canvas.style.visibility = 'hidden';
      // Cap raster memory for oversized paper and high-DPI displays.
      const ratio = Math.min(devicePixelRatio || 1, Math.sqrt(12e6 / (viewport.width * viewport.height)),
        8192 / Math.max(viewport.width, viewport.height));
      canvas.width = Math.max(1, Math.floor(viewport.width * ratio));
      canvas.height = Math.max(1, Math.floor(viewport.height * ratio));
      p.task = page.render({ canvas, viewport, transform:[ratio,0,0,ratio,0,0] });
      const [, content] = await Promise.all([p.task.promise, page.getTextContent()]);
      if (!active()) return;
      const layer = add(p.el, 'div', 'textLayer');
      layer.style.setProperty('--total-scale-factor', String(viewport.scale * viewport.userUnit));
      p.layer = new lib.TextLayer({ container:layer, textContentSource:content, viewport });
      await p.layer.render();
      if (active()) {
        p.glyphs = mapPage(p, layer);
        await decoratePage(p);
        if (active()) canvas.style.visibility = '';
      }
    })().catch(() => {
      if (!active()) return;
      p.el.replaceChildren();
      add(p.el, 'div', 'pdf-status', '此页无法显示。可切换到「编辑正文」核对提取的文字。');
    });
    p.pending = work;
    return work;
  }

  async function open() {
    const url = resource + (original ? 'original' : 'current');
    const assets = location.origin + '/pdfjs/';
    const [module, response] = await Promise.all([
      import(assets + 'pdf.min.mjs'),
      fetch(url, { signal, headers:{'X-Reader':token}, cache:'no-store' }),
    ]);
    if (!response.ok) {
      status.textContent = (await response.json()).error || 'PDF 不可用，请重新打开。';
      return;
    }
    const data = await response.arrayBuffer();
    if (signal.aborted) return;
    lib = module;
    lib.GlobalWorkerOptions.workerSrc = assets + 'pdf.worker.min.mjs';
    loading = lib.getDocument({ data, cMapUrl:assets + 'cmaps/', standardFontDataUrl:assets + 'standard_fonts/',
      wasmUrl:assets + 'wasm/', iccUrl:assets + 'iccs/', isEvalSupported:false, enableXfa:false });
    pdf = await loading.promise;
    const first = await pdf.getPage(1);
    if (signal.aborted) return;
    firstView = first.getViewport({ scale:1 });
    status.remove();
    count.textContent = '/ ' + pdf.numPages;
    for (let number = 1; number <= pdf.numPages; number++) {
      const el = add(stack, 'section', 'pdf-page');
      el.dataset.page = String(number);
      el.setAttribute('aria-label', '第 ' + number + ' 页');
      pages.push({ el, number, view:firstView });
    }
    layout();
    input.disabled = false;
    for (const button of tools.querySelectorAll('button')) button.disabled = false;
    indicator(1);
    observer = new IntersectionObserver(entries => {
      if (signal.aborted) return;
      for (const entry of entries) {
        const p = pages[Number(entry.target.getAttribute("data-page")) - 1];
        if (entry.isIntersecting) render(p);
        else evict(p);
      }
    }, {root:scroll, rootMargin:'400px 0px'});
    for (const p of pages) observer.observe(p.el);
  }
  const ready = open().catch(() => {
    if (!signal.aborted) status.textContent = 'PDF 阅读器加载失败。请用新版浏览器打开，或切换到「编辑正文」。';
  });

  /** @returns {import('./canvas').Selection | null} */
  function getSelection() {
    const sel = window.getSelection();
    if (signal.aborted || !sel?.rangeCount || sel.isCollapsed) return null;
    const r = sel.getRangeAt(0);
    if (!stack.contains(r.commonAncestorContainer)) return null;
    const start = r.startContainer.parentElement?.closest('.pdf-page');
    const p = pages[Number(start?.getAttribute('data-page')) - 1];
    if (!p) return null;
    const layer = p.el.querySelector('.textLayer');
    if (!layer?.contains(r.startContainer)) return null;
    const prefix = document.createRange();
    prefix.selectNodeContents(layer);
    prefix.setEnd(r.startContainer,r.startOffset);
    const index = Array.from(compact(prefix.toString())).length;
    const value = r.toString();
    const length = Array.from(compact(value)).length;
    if (!length) return null;
    const first = p.glyphs?.[index], last = p.glyphs?.[index + length - 1];
    const target = first && last && layer.contains(r.endContainer)
      ? {start:first.at, end:last.at + 1} : null;
    const text = target ? source.slice(target.start,target.end).join('') : sel.toString().trim();
    if (!text || (target && compact(value) !== compact(text))) return null;
    const loc = locationFor(p, target?.start, 0);
    let surroundings;
    if (!target && layer.contains(r.endContainer)) {
      const before = Array.from(prefix.toString()).slice(-420).join('');
      prefix.selectNodeContents(layer);
      prefix.setStart(r.endContainer,r.endOffset);
      surroundings = {before, after:Array.from(prefix.toString()).slice(0,420).join('')};
    }
    return { ref, location:loc, text, surroundings, format:'text',
      range:target ? {ref,kind:'range',anchor:target} : null };
  }
  document.addEventListener('selectionchange', () => {
    if (getSelection()) for (const listener of listeners) listener();
  }, { signal });
  function position(p) {
    return Math.max(0, (scroll.scrollTop - p.el.offsetTop + pages[0].el.offsetTop) / p.el.offsetHeight);
  }
  function locationFor(p, offset, fraction) {
    return { ref, anchor:offset ?? spans[p.number - 1]?.[0] ?? 0,
      label:(original ? '原件 · ' : '') + '第 ' + p.number + ' 页',
      pdfPage:p.number, fraction, original };
  }
  function getLocation() {
    if (!pages.length) return null;
    const p = atTop();
    const top = scroll.getBoundingClientRect().top;
    const first = p.glyphs?.find(g => g.node.parentElement.getBoundingClientRect().bottom > top);
    return locationFor(p, first?.at, position(p));
  }
  async function reveal(loc) {
    if (loc?.ref?.documentId !== ref.documentId || loc.ref.version !== ref.version ||
        loc.ref.adapter !== ref.adapter) return false;
    await ready;
    if (signal.aborted || !pages.length) return false;
    const same = loc.original === original && loc.pdfPage && pages[loc.pdfPage - 1];
    const number = same ? loc.pdfPage : Math.max(1, spans.findIndex(([,end]) => end > loc.anchor) + 1);
    const p = pages[number - 1];
    if (!p) return false;
    go(number, same ? loc.fraction : 0);
    if (!same || !loc.fraction) {
      await render(p);
      if (signal.aborted || !p.layer) return true;
      let rect;
      if (!same && !readOnly && spans[number - 1]) {
        const boxes = await geometry(p);
        if (signal.aborted || !p.layer) return true;
        const box = boxes.get(loc.anchor);
        if (box) rect = displayRect(box,p.el.getBoundingClientRect());
      }
      const g = p.glyphs?.find(g => g.at >= loc.anchor);
      if (!rect && g) {
        const glyph = document.createRange();
        glyph.setStart(g.node, g.offset);
        glyph.setEnd(g.node, g.offset + g.length);
        rect = glyph.getBoundingClientRect();
      }
      if (rect) {
        const view = scroll.getBoundingClientRect();
        if (rect.top < view.top || rect.bottom > view.bottom)
          scroll.scrollTop += rect.top - view.top - 32;
        if (rect.left < view.left || rect.right > view.right)
          scroll.scrollLeft += rect.left - view.left - 32;
      }
    }
    return true;
  }
  /** @type {import('./canvas').Canvas['read']} */
  async function read(scope, format, abort) {
    if (!['visible','document'].includes(scope) || !['text','markdown'].includes(format))
      throw new TypeError('Unknown projection');
    abort?.throwIfAborted();
    if (scope === 'document' && !original) return {ref,scope,format,text:doc.text,granularity:'exact'};
    await ready;
    let text = '';
    if (scope === 'document') {
      for (const p of pages) {
        abort?.throwIfAborted();
        if (signal.aborted) break;
        const page = await pdf.getPage(p.number);
        const content = await page.getTextContent();
        text += content.items.map(i => i.str + (i.hasEOL ? '\n' : '')).join('') + '\n';
      }
    } else {
      const showing = visible();
      await Promise.all(showing.map(render));
      // A newly hidden range can still be waiting for its first geometry
      // request even when this page finished rendering earlier.
      await Promise.all(showing.map(p => p.measuring));
      const view = scroll.getBoundingClientRect();
      for (const p of showing) {
        if (!p.glyphs && hidden.some(item => overlaps(p, item))) continue;
        for (const el of p.el.querySelectorAll('.textLayer span')) {
          const rect = el.getBoundingClientRect();
          if (rect.top >= view.bottom || rect.bottom <= view.top || rect.left >= view.right || rect.right <= view.left)
            continue;
          const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
          let part = '';
          while (walker.nextNode()) {
            const node = /** @type {Text} */ (walker.currentNode);
            part += p.marks ? p.marks.read(node) : node.data;
          }
          if (part.trim()) text += part + '\n';
        }
      }
    }
    abort?.throwIfAborted();
    return {ref,scope,format,text,granularity:'block'};
  }
  function dispose() {
    events.abort();
    cancelAnimationFrame(frame);
    resize.disconnect();
    observer?.disconnect();
    for (const p of rendered) evict(p);
    listeners.clear();
    measurements.clear();
    loading?.destroy().catch(() => {});
    host.remove();
  }
  /** @type {import('./canvas').FileCanvas} */
  const canvas = {ref, capabilities:{formats:['text','markdown'], targets:readOnly ? [] : ['range','document'],
    saveModes:readOnly ? [] : ['export']}, getSelection, getLocation, read, reveal, decorate, canDisplay,
    onSelectionChange(listener) { listeners.add(listener); return () => listeners.delete(listener); }};
  return { ...canvas, dispose, highlight(range, busy) {
    selected = range;
    locked = busy;
    for (const p of rendered) decoratePage(p);
  }};
}
