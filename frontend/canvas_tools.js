// UI commands and Codex suggestions share the same checked action methods.
function createCanvasTools(host) {
  const { $, doc, tab, actions, controls, notice, byId, node, button } = host;
  const colors = { yellow:['黄','#ffda4e'], green:['绿','#52d99a'], blue:['蓝','#75baff'],
    pink:['粉','#ff8da1'], purple:['紫','#c7a2ff'], orange:['橙','#ffac60'] };
  const styles = {highlight:'高亮', underline:'下划线', strike:'删除线', note:'文字批注'};
  const names = { ...styles, find:'查找', makeVisible:'定位', hide:'隐藏', show:'显示',
    showAll:'全部显示', revealNext:'揭示下一处', replace:'替换', insertBefore:'前插',
    insertAfter:'后插', delete:'删除', replaceAll:'全文替换（含源码标记）' };
  let color, painted, search, editing, annotation;
  async function attempt(run, control) {
    if (control) control.disabled = true;
    try {
      notice();
      await run();
      return true;
    } catch (e) {
      notice(e.message);
      return false;
    } finally {
      if (control) control.disabled = false;
      controls();
    }
  }
  async function saveDialog(dialog,run) {
    const message = dialog.querySelector('.save-error');
    message.hidden = true;
    dialog.inert = true;
    try {
      await run();
      dialog.close();
    } catch (e) {
      message.textContent = e.message;
      message.hidden = false;
    } finally {
      dialog.inert = false;
      controls();
    }
  }
  function pick(key) {
    color = key;
    $('highlightText').style.setProperty('--swatch', colors[key][1]);
    for (const el of $('colors').children) el.setAttribute('aria-pressed', String(el.dataset.color === color));
  }
  for (const [key,[label,fill]] of Object.entries(colors)) {
    const swatch = button('', '', () => pick(key));
    swatch.title = label + '色';
    swatch.dataset.color = key;
    swatch.setAttribute('aria-label', swatch.title);
    swatch.style.setProperty('--swatch', fill);
    $('colors').append(swatch);
    $('noteColor').add(new Option(swatch.title,key));
  }
  pick('yellow');
  for (const [kind,label] of Object.entries(styles)) $('noteKind').add(new Option(label,kind));

  function sync() {
    const d = doc(), t = tab(), api = actions();
    const unavailable = !d || t.view === 'original' || !host.canvas().capabilities.targets.length;
    $('canvasTools').hidden = unavailable;
    if (search && (unavailable || search.tab !== t || search.version !== d.version || t.draft)) {
      search = null;
      $('searchBar').hidden = true;
      $('findText').setAttribute('aria-expanded','false');
    }
    if (unavailable) { painted = null; return; }
    const {items, revision, warning} = d.annotations;
    const scene = t.present;
    const blocked = !!(t.draft || t.closing || t.saving);
    const selected = !blocked && !!t.quote?.range && t.quote.ref.version === d.version;
    for (const btn of document.querySelectorAll('[data-mark],#noteText')) btn.disabled = !selected || !!warning;
    $('hideText').hidden = t.view !== 'preview';
    $('hideText').disabled = !selected;
    $('editText').disabled = !selected;
    $('findText').disabled = $('annotationList').disabled = blocked;
    $('annotationList').querySelector('b').textContent = items.length;
    $('markWarning').hidden = !warning;
    $('markWarning').textContent = warning;
    $('showAll').hidden = $('revealNext').hidden = blocked || !scene.hidden.length || t.view !== 'preview';
    $('revealNext').querySelector('b').textContent = scene.hidden.length;
    if (t.draft) {
      if (painted) host.canvas().decorate([],[],null);
      painted = null;
      return;
    }
    if (painted?.api !== api || painted.revision !== revision ||
        painted.hidden !== scene.hidden || painted.focus !== scene.focus) {
      host.canvas().decorate(items,scene.hidden,scene.focus);
      painted = {api,revision,hidden:scene.hidden,focus:scene.focus};
    }
  }
  function addMark(api,r,kind,c,note='') {
    if (kind === 'note') return api.annotate(r,note,c);
    return api[kind === 'strike' ? 'strikeThrough' : kind](r,c,note);
  }
  function release(q) {
    if (q && tab()?.quote === q) {
      tab().quote = null;
      getSelection()?.removeAllRanges();
    }
  }
  for (const btn of document.querySelectorAll('[data-mark]')) {
    btn.onclick = () => attempt(async () => {
      const q = tab().quote;
      await addMark(actions(),actions().getSelection(),btn.dataset.mark,color);
      release(q);
    },btn);
  }
  $('hideText').onclick = () => attempt(() => actions().hide(actions().getSelection()),$('hideText'));
  $('showAll').onclick = () => attempt(() => actions().showAll());
  $('revealNext').onclick = () => attempt(() => actions().revealNext());

  function openNote(api,revision,item) {
    const range = item ? null : api.getSelection();
    annotation = {api,revision,item,range,q:tab()?.quote};
    $('noteTitle').textContent = item ? '编辑批注' : '添加批注';
    $('noteQuote').textContent = item ? item.quote : annotation.q.text;
    $('noteColor').value = item?.color ?? color;
    $('noteKind').value = item?.kind ?? 'note';
    $('noteBody').value = item?.note ?? '';
    $('removeNote').hidden = !item;
    $('noteDialog').querySelector('.save-error').hidden = true;
    $('noteDialog').showModal();
    $('noteBody').focus();
  }
  $('noteText').onclick = () => openNote(actions(),doc().annotations.revision);
  $('saveNoteText').onclick = () => {
    const {api,item,revision,range,q} = annotation;
    const kind = $('noteKind').value, c = $('noteColor').value, note = $('noteBody').value;
    if (kind === 'note' && !note.trim()) return $('noteBody').focus();
    saveDialog($('noteDialog'),async () => {
      if (item) await api.updateAnnotation(item.id,{kind,color:c,note},revision);
      else {
        await addMark(api,range,kind,c,note);
        release(q);
      }
    });
  };
  $('removeNote').onclick = () => {
    const {api,revision,item} = annotation;
    saveDialog($('noteDialog'),() => api.removeAnnotation(item.id,revision));
  };
  $('annotationList').onclick = () => {
    const api = actions(), items = api.listAnnotations(), list = $('marksList');
    const {revision,warning} = doc().annotations;
    $('markPath').textContent = doc().name + '.weiw.json · 与原文件放在一起，重新打开时自动加载。';
    list.replaceChildren();
    if (!items.length) list.append(node('p','',warning || '选中正文后，可添加高亮、下划线、删除线或文字批注。'));
    for (const item of items) {
      const row = node('div','mark-row'), head = node('header');
      row.style.setProperty('--swatch',colors[item.color][1]);
      const go = button(item.orphaned ? '失去定位' : '定位','',() => {
        $('marksDialog').close();
        attempt(() => api.makeVisible(api.range(item.start,item.end)));
      });
      go.disabled = item.orphaned;
      const edit = button('编辑','',() => {
        $('marksDialog').close();
        openNote(api,revision,item);
      });
      edit.disabled = !!warning;
      head.append(node('span','dot'),styles[item.kind],go,edit);
      row.append(head,node('blockquote','',item.quote),node('div','',item.note));
      list.append(row);
    }
    $('marksDialog').showModal();
  };

  function openSearch(value='') {
    search = {tab:tab(),version:doc().version,hits:[],index:-1};
    $('searchBar').hidden = false;
    $('findText').setAttribute('aria-expanded','true');
    $('searchInput').value = value;
    $('searchInput').focus();
    searchChanged();
  }
  function closeSearch() {
    search = null;
    $('searchBar').hidden = true;
    $('findText').setAttribute('aria-expanded','false');
    actions().clearFocus();
  }
  function searchChanged() {
    const value = $('searchInput').value;
    search.hits = value ? actions().find(value) : [];
    search.index = -1;
    $('searchCount').textContent = value ? search.hits.length + ' 处' : '';
    $('searchPrev').disabled = $('searchNext').disabled = $('replaceAll').disabled = !search.hits.length;
    actions().clearFocus();
  }
  async function step(dir) {
    const n = search.hits.length;
    if (!n) return;
    const i = (search.index < 0 ? dir < 0 ? n-1 : 0 : (search.index + dir + n) % n);
    search.index = i;
    $('searchCount').textContent = (i+1) + ' / ' + n;
    await actions().makeVisible(search.hits[i]);
  }
  $('findText').onclick = () => search ? closeSearch() : openSearch();
  $('searchClose').onclick = closeSearch;
  $('searchInput').oninput = searchChanged;
  $('searchPrev').onclick = () => attempt(() => step(-1));
  $('searchNext').onclick = () => attempt(() => step(1));
  $('searchInput').onkeydown = e => {
    if (e.key === 'Escape') closeSearch();
    if (e.key === 'Enter' && !e.isComposing) attempt(() => step(e.shiftKey ? -1 : 1));
  };

  function openEdit(all) {
    const api = actions(), query = all ? $('searchInput').value : null;
    editing = {api,query,range:all ? null : api.getSelection()};
    $('editTitle').textContent = all ? '全部替换 · ' + search.hits.length + ' 处' : '编辑选区';
    $('editQuote').textContent = all ? query : tab().quote.text;
    $('editKind').hidden = all;
    $('editKind').value = 'replace';
    $('editKind').querySelector('[value="move"]').disabled = tab().view !== 'source';
    $('editBody').value = '';
    $('editKind').onchange();
    $('editDialog').querySelector('.save-error').hidden = true;
    $('editDialog').showModal();
  }
  $('editKind').onchange = () => {
    const op = $('editKind').value;
    $('editBody').hidden = op === 'delete';
    $('editBody').placeholder = op === 'move' ? '输入目标文字，选区将移到它前面' : '输入新内容…';
    $('editHelp').textContent = editing.query ? '将替换原始全文中所有匹配项，包括 HTML 标签和链接。留空即删除。' :
      op === 'move' ? '目标文字必须在源码中唯一。此操作按全文修改处理。' :
      op === 'delete' ? '将删除选中文字。可通过版本历史恢复。' : '遵循右侧的修订确认设置，接受后自动保存。';
  };
  $('editText').onclick = () => openEdit(false);
  $('replaceAll').onclick = () => openEdit(true);
  $('applyText').onclick = () => {
    const {api,range,query} = editing, text = $('editBody').value, op = $('editKind').value;
    if (!query && op !== 'delete' && !text) return $('editBody').focus();
    saveDialog($('editDialog'),() => {
      if (query) return api.replaceAll(query,text);
      if (op !== 'move') return api[op](range,text);
      const hits = api.find(text);
      if (hits.length !== 1) throw new Error('目标文字须在文档中出现且只出现一次。');
      return api.move(range,hits[0].anchor.start);
    });
  };

  // A proposal is inert until explicitly adopted. Resolve its original target
  // against current history, never against whatever happens to be selected now.
  async function adopt(j) {
    if (!j || !doc(j.documentId) || tab(j.documentId).draft) throw new Error('请先核对目标文件和草稿。');
    const {op,query} = j.suggestion;
    const needsRange = !['find','makeVisible','showAll','revealNext','replaceAll'].includes(op);
    if ((needsRange && (!j.target || j.target.whole)) || (op === 'replaceAll' && !j.target?.whole))
      throw new Error('原文已变化，请重新选择文字并请求动作。');
    const view = ['hide','show','showAll','revealNext'].includes(op) ? 'preview' : j.view;
    if (doc().documentId !== j.documentId || tab().view !== view) host.activate(j.documentId,view);
    const api = actions();
    if (op === 'find') { openSearch(query); return step(1); }
    if (op === 'makeVisible') return api.makeVisible(query);
    if (op === 'revealNext' || op === 'showAll') return api[op]();
    if (op === 'hide' || op === 'show') return api[op](api.range(j.target.start,j.target.end));
    const d = doc();
    return host.post({action:'adopt', suggestionId:j.id, documentId:d.documentId,
      opened:d.opened, base:d.version, revision:d.annotations.revision});
  }
  function suggestion(article,container,j) {
    const {op,text,query,color:c} = j.suggestion;
    const label = [names[op], c && colors[c][0] + '色', query && '「' + query + '」'].filter(Boolean);
    article.append(node('div','suggestion',label.join(' · ') + (text ? '\n' + text :
      ['replace','replaceAll'].includes(op) ? ' · 替换为空（删除）' : '')));
    const use = button('采用动作','adoptAction',async () => {
      use.dataset.busy = '1';
      use.disabled = true;
      await attempt(() => adopt(byId(j.id)));
      delete use.dataset.busy;
      const fresh = byId(j.id);
      use.disabled = !!(fresh?.adopted || fresh?.reviewing);
    });
    container.append(use);
  }
  return {sync,suggestion};
}
