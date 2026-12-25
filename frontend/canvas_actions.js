// Mounted file actions. Never retain a mutable reference to the next active tab.
/** @returns {import('./canvas').CanvasActions} */
function createCanvasActions(host) {
  const canvas = host.canvas(), tab = host.tab();
  const { ref } = canvas, { documentId, version:base } = ref;
  const { opened, view } = tab;
  if (tab.present?.version !== base) tab.present = { version:base, hidden:[], focus:null };
  const scene = tab.present;
  function current() {
    const doc = host.doc();
    if (host.canvas() !== canvas || doc?.opened !== opened || doc.version !== base || tab.closing)
      throw new Error('视图或版本已变化，请重新定位。');
    if (tab.draft || tab.saving) throw new Error('请先保存或放弃草稿。');
    if (view === 'original' || !canvas.capabilities.targets.length) throw new Error('当前视图只读。');
    return doc;
  }
  let points;
  const chars = () => points ??= Array.from(current().text);
  const same = r => r?.documentId === documentId && r.version === base && r.adapter === ref.adapter;
  /** @returns {import('./canvas').TextRange} */
  function range(start, end) {
    current();
    if (!Number.isInteger(start) || !Number.isInteger(end) || start < 0 || end <= start || end > chars().length)
      throw new Error('选区超出当前文档。');
    return { kind:'range', ref, opened, anchor:{start,end} };
  }
  function bounds(r) {
    if (r?.kind !== 'range' || !same(r.ref) || r.opened !== opened)
      throw new Error('需要当前文件、当前版本的准确选区。');
    return range(r.anchor.start, r.anchor.end).anchor;
  }
  function quote(r) {
    const {start,end} = bounds(r);
    return {start,end,quote:chars().slice(start,end).join('')};
  }
  function find(query, firstOnly=false) {
    const text = current().text;
    if (typeof query !== 'string' || !query) throw new Error('请输入要查找的文字。');
    const hits = [], width = Array.from(query).length;
    // indexOf counts UTF-16 units. Advance both cursors only once through the source.
    for (let at = 0, offset = 0; at < text.length;) {
      const hit = text.indexOf(query, at);
      if (hit < 0) break;
      offset += Array.from(text.slice(at, hit)).length;
      hits.push(range(offset, offset + width));
      if (firstOnly) break;
      offset += width;
      at = hit + query.length;
    }
    return hits;
  }
  const overlaps = (a,b) => a.start < b.end && b.start < a.end;
  function uncover(part) {
    scene.hidden = scene.hidden.filter(item => !overlaps(item, part));
  }
  async function makeVisible(target) {
    current();
    const obj = typeof target === 'string' ? find(target,true)[0] : target;
    if (!obj) throw new Error('没有找到匹配文字。');
    const part = obj.kind === 'range' ? bounds(obj) : null;
    const loc = part ? {ref,anchor:part.start} : obj;
    if (!same(loc.ref) || !Number.isInteger(loc.anchor) || loc.anchor < 0 || loc.anchor > chars().length)
      throw new Error('定位信息与当前文档不符。');
    if (part && view === 'preview' && !await canvas.canDisplay(part, 'locate')) {
      current();
      // A source match can be a tag, URL or syntax with no rendered glyphs.
      host.activate(documentId, 'source');
      return host.actions().makeVisible(obj);
    }
    current();
    if (!await canvas.reveal(loc)) throw new Error('当前位置无法显示。');
    current();
    uncover(part ?? {start:loc.anchor,end:loc.anchor+1});
    scene.focus = part;
    if (part && view === 'source') {
      const edit = host.root.querySelector('textarea');
      const a = chars().slice(0,part.start).join('').length;
      edit.focus({preventScroll:true});
      edit.setSelectionRange(a, a + chars().slice(part.start,part.end).join('').length);
    }
    host.controls();
  }
  async function hide(r) {
    const part = bounds(r);
    if (view !== 'preview' || !await canvas.canDisplay(part))
      throw new Error('请在阅读视图选择能准确显示的文字。');
    current();
    if (scene.hidden.some(other => overlaps(part,other))) throw new Error('选区与已隐藏的文字重叠。');
    scene.hidden = [...scene.hidden, part];
    scene.focus = null;
    if (tab.quote?.range && overlaps(tab.quote.range.anchor,part)) tab.quote = null;
    getSelection()?.removeAllRanges();
    host.controls();
  }
  async function post(action, data) {
    current();
    await host.post({ ...data, action, documentId, base, opened, view });
  }
  async function markAll(query, kind, color='yellow', note='') {
    const revision = current().annotations.revision;
    const result = await host.post({action:'annotate', op:'addAll', documentId, base, opened,
      view, query, kind, color, note, revision});
    return result.batch;
  }
  function add(r, kind, color='yellow', note='') {
    return post('annotate', {op:'add', ...quote(r), kind, color, note, revision:current().annotations.revision});
  }
  function edit(op, r, options={}) {
    return post('canvasEdit', {op, ...quote(r), ...options});
  }
  return {
    ref, range, find, makeVisible, hide,
    getSelection() {
      current();
      const r = tab.quote?.range;
      return r && same(r.ref) ? range(r.anchor.start,r.anchor.end) : null;
    },
    getLocation() { current(); return canvas.getLocation(); },
    read(scope,format,signal) { current(); return canvas.read(scope,format,signal); },
    show(r) { uncover(bounds(r)); host.controls(); },
    showAll() { current(); scene.hidden = []; host.controls(); },
    revealNext() { current(); scene.hidden = scene.hidden.slice(1); host.controls(); },
    clearFocus() { current(); scene.focus = null; host.controls(); },
    hiddenRanges() { current(); return scene.hidden.map(p => range(p.start,p.end)); },
    listAnnotations() { return current().annotations.items.map(item => ({ ...item })); },
    markAll,
    highlightAll: (query,c,n) => markAll(query,'highlight',c,n),
    highlight: (r,c,n) => add(r,'highlight',c,n),
    underline: (r,c,n) => add(r,'underline',c,n),
    strikeThrough: (r,c,n) => add(r,'strike',c,n),
    annotate: (r,n,c) => add(r,'note',c,n),
    updateAnnotation(id,{kind,color,note},revision=current().annotations.revision) {
      return post('annotate',{op:'update', id, revision, kind, color, note});
    },
    removeAnnotation(id,revision=current().annotations.revision) {
      return post('annotate',{op:'remove',id,revision});
    },
    replace: (r,text) => r === 'document' ? post('canvasEdit',{op:'replace',whole:true,text}) : edit('replace',r,{text}),
    insertBefore: (r,text) => edit('insertBefore',r,{text}),
    insertAfter: (r,text) => edit('insertAfter',r,{text}),
    delete: r => edit('delete',r),
    move: (r,destination) => edit('move',r,{destination}),
    replaceAll: (query,text) => post('canvasEdit',{op:'replaceAll',query,text,whole:true}),
  };
}
