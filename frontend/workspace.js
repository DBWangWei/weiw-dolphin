(() => {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const node = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  };
  const button = (text, cls, click) => {
    const n = node('button', cls, text);
    n.onclick = click;
    return n;
  };
  const boot = JSON.parse($('bootstrap').textContent);
  $('bootstrap').remove();
  const { token, ...initial } = boot;
  const tabs = new Map(), cards = new Map(), pending = new Map();
  let state = initial, current = state.documents[0]?.documentId, canvas, unsubscribe;
  let answer, review, stopped = false;
  const query = $('query');
  const doc = (id = current) => state.documents.find(d => d.documentId === id);
  const tab = (id = current) => tabs.get(id);
  const jobs = () => [...state.chat, ...state.jobs, ...pending.values()];
  const byId = (id) => jobs().find(j => j.id === id);
  const isBusy = (j) => ['running', 'queued', 'preview'].includes(j.status);
  const hasDraft = (id = current) => !!tab(id)?.draft;
  const stamp = (time) => {
    const t = new Date(time);
    return isNaN(t) ? '' : t.toLocaleString('zh-CN', {month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'});
  };
  function notice(text = '') {
    $('alert').hidden = !text;
    $('alert').firstElementChild.textContent = text;
  }
  $('alert').lastElementChild.onclick = () => notice();
  function update(next) {
    if (!next.documents || next.serial <= state.serial) return;
    const previous = doc();
    state = next;
    for (const j of [...state.jobs, ...state.chat]) pending.delete(j.id);
    setupTabs();
    if (!doc()) current = state.documents[0]?.documentId;
    // A repeated phrase at the old offsets could point to a different passage.
    // The service rebases answer references. Local selections are version-bound.
    for (const d of state.documents) {
      const t = tab(d.documentId);
      if (t.quote?.ref && t.quote.ref.version !== d.version) {
        t.quote = null;
        notice(d.name + ' 已更新，请重新选择原文。');
      }
    }
    if (doc()?.version !== previous?.version && !hasDraft()) {
      if (canvas && previous?.documentId === current) tab().location = canvas.getLocation();
      mount();
    }
    refresh();
  }
  async function post(body) {
    const response = await fetch('/action', {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Reader': token },
      body: JSON.stringify(body),
    });
    const next = await response.json();
    if (!response.ok) throw new Error(next.error || '操作失败，请重试。');
    update(next);
    return next;
  }
  async function action(body, control) {
    if (control) control.disabled = true;
    try {
      notice();
      return await post(body);
    } catch (e) {
      notice(e.message);
    } finally {
      if (control) control.disabled = false;
      controls();
    }
  }
  async function poll() {
    try {
      const res = await fetch('/updates?since=' + state.serial,
        { cache: 'no-store', headers: { 'X-Reader': token } });
      if (!res.ok) {
        stopped = res.status === 403;
        throw new Error();
      }
      update(await res.json());
      $('connection').textContent = 'Codex';
      $('connection').classList.remove('lost');
    } catch {
      $('connection').textContent = '已断开';
      $('connection').classList.add('lost');
      if (stopped) notice('连接已更新，请重新启动工作台。');
    } finally {
      if (!stopped) setTimeout(poll, state.jobs.some(isBusy) || pending.size ? 400 : 2200);
    }
  }

  // Each document keeps its input, range, view position and unsaved source separately.
  function setupTabs() {
    for (const d of state.documents) {
      const id = d.documentId;
      if (tabs.has(id)) {
        const { el } = tab(id);
        el.title = el.firstChild.textContent = d.name;
        continue;
      }
      const el = button('', 'file-tab', () => activate(id));
      el.title = d.name;
      el.append(node('span', '', d.name));
      $('tabs').append(el);
      tabs.set(id, { el, view: 'preview', input: '', whole: false, refs: new Set() });
    }
  }
  function mount() {
    unsubscribe?.();
    canvas?.dispose();
    $('canvas').replaceChildren();
    canvas = null;
    const d = doc(), t = tab();
    if (!d) return;
    const display = t.draft ? { ...d, text: t.draft.text, version: t.draft.base } : d;
    canvas = createTextCanvas($('canvas'), display, t.view, (text) => {
      t.draft = !t.saving && text === doc().text ? null : { base: t.draft?.base ?? d.version, text };
      t.quote = null;
      controls();
    });
    unsubscribe = canvas.onSelectionChange(() => {
      const selected = canvas.getSelection();
      if (!selected?.text.trim() || hasDraft() || document.querySelector('dialog[open]')) return;
      t.quote = selected;
      t.whole = false;
      controls();
    });
    if (t.location) canvas.reveal({ ...t.location, ref: canvas.ref });
  }
  function activate(id, view) {
    if (!doc(id)) return;
    if (canvas) tab().location = canvas.getLocation();
    current = id;
    const t = tab();
    if (view && view !== t.view) {
      t.view = view;
      if (!t.quote?.answerId) t.quote = null;
    }
    $('references').open = false;
    query.value = t.input;
    mount();
    refresh();
    t.el.scrollIntoView({ block:'nearest', inline:'nearest' });
  }
  $('previewView').onclick = () => activate(current, 'preview');
  $('sourceView').onclick = () => activate(current, 'source');
  $('openFile').onclick = async () => {
    const known = new Set(state.documents.map(d => d.documentId));
    $('firstOpen').disabled = true;
    const next = await action({ action: 'open' }, $('openFile'));
    $('firstOpen').disabled = false;
    const added = next?.documents.find(d => !known.has(d.documentId));
    if (added) activate(added.documentId);
  };
  $('firstOpen').onclick = () => $('openFile').click();
  $('saveSource').onclick = async () => {
    const t = tab(), id = current, draft = t.draft;
    if (!draft || t.saving || draft.base !== doc().version) return;
    t.saving = true;
    const next = await action({ action: 'edit', documentId: id, ...draft });
    t.saving = false;
    if (next && doc(id).text === draft.text) {
      // Typing can continue even while the previous draft is being saved.
      if (t.draft === draft) t.draft = null;
      else if (t.draft) t.draft.base = doc(id).version;
      // A new saved version needs a new CanvasRef, including in source view.
      if (id === current) {
        t.location = canvas.getLocation();
        const source = $('canvas').querySelector('textarea');
        const focused = source && source === document.activeElement;
        mount();
        if (source) {
          const nextSource = $('canvas').querySelector('textarea');
          if (focused) nextSource.focus({ preventScroll: true });
          nextSource.setSelectionRange(source.selectionStart, source.selectionEnd);
          nextSource.scrollTop = source.scrollTop;
        }
      }
    }
    controls();
  };
  $('discardDraft').onclick = () => {
    if (!confirm('放弃这份文件的未保存修改？')) return;
    tab().draft = null;
    mount();
    controls();
  };
  document.addEventListener('keydown', e => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's' && hasDraft()) {
      e.preventDefault();
      $('saveSource').click();
    }
  });
  window.addEventListener('beforeunload', (e) => {
    if ([...tabs.values()].some(t => t.draft)) {
      e.preventDefault();
      e.returnValue = '';
    }
  });

  function targetFor(q) {
    if (!q) return null;
    if (q.answerId) {
      const target = byId(q.answerId)?.target;
      return target?.whole ? null : target;
    }
    return q.range?.anchor;
  }
  function locked(id) {
    return jobs().filter(j => j.documentId === id && isBusy(j) && j.kind !== 'question' && j.target)
      .map(j => j.target);
  }
  function revisionIssue(id, range) {
    if (hasDraft(id)) return '请先保存源码草稿。';
    if (!range) return '没有可写的原文选区，仍可提问。';
    if (locked(id).some(r => range.whole || r.whole || (r.start < range.end && r.end > range.start)))
      return '选区与未完成的修订重叠，仍可提问。';
    return '';
  }
  function controls() {
    const d = doc(), t = tab(), q = t?.quote;
    for (const [id, item] of tabs) {
      item.el.setAttribute('aria-current', String(current === id));
      item.el.classList.toggle('changed', !!item.draft);
    }
    $('policy').value = state.policy;
    $('docTools').hidden = $('canvas').hidden = $('fileStatus').hidden = !d;
    $('noFile').hidden = !!d;
    $('query').disabled = !d;
    $('whole').disabled = !d || !!q?.answerId;
    $('whole').checked = !!t?.whole;
    $('references').hidden = state.documents.length < 2;
    $('quote').hidden = !q;
    const range = targetFor(q);
    if (d) {
      document.title = d.name + ' · WeiW Reader';
      $('previewView').setAttribute('aria-pressed', String(t.view === 'preview'));
      $('sourceView').setAttribute('aria-pressed', String(t.view === 'source'));
      $('version').textContent = 'v' + d.version;
      $('fileKind').textContent = d.format === 'pdf' ? 'PDF · 提取正文' : d.format.toUpperCase();
      $('saveNote').textContent = d.format === 'pdf' ? '重排另存 · ' + d.output : '修订自动写回 · 保留恢复副本';
      $('saveNote').title = $('saveNote').textContent;
      $('saveSource').hidden = $('discardDraft').hidden = !t.draft;
      const conflict = t.draft && t.draft.base !== d.version;
      $('saveSource').disabled = !!conflict || !!t.saving;
      $('discardDraft').disabled = !!t.saving;
      $('dirtyLabel').textContent = conflict ? '有新版本，请复制草稿后核对' : t.draft ? '未保存' : '';
      $('scope').textContent = d.name + ' · ' + (t.whole ? '全文' : q?.answerId ? '引用回答' :
        q?.range ? '选区及附近' : q ? '只读选区' : '当前可见区域');
      $('scope').title = $('scope').textContent;
      $('references').querySelector('summary').textContent = '＋ 引用文件' + (t.refs.size ? ' ('+t.refs.size+')' : '');
      if (q) {
        $('locate').textContent = q.answerId ? 'Codex 回答 · 定位原文 ↗' : q.location.label + ' ↗';
        $('locate').disabled = q.answerId && !range;
        $('quoteText').textContent = q.text;
      }
      canvas?.highlight?.(range, locked(current));
    } else $('scope').textContent = '尚未打开文件';
    const isRevision = query.value.trimStart().startsWith('Revise:');
    const issue = revisionIssue(current, t?.whole ? { whole: true } : range);
    const canSend = !!d && !hasDraft() && !!query.value.trim().replace(/^Revise:/, '').trim();
    $('submitChat').firstChild.nodeValue = isRevision ? '修订 ' : '提问 ';
    $('submitChat').disabled = !canSend || (isRevision && !!issue);
    $('revMode').disabled = !canSend || !!issue;
    $('revMode').title = issue || '添加 Revise: 并提交';
    $('useAnswer').hidden = !q?.answerId;
    $('useAnswer').disabled = !!issue;
    $('hint').textContent = !d ? '打开文件后即可开始对话。' :
      hasDraft() ? '请先保存或放弃当前文件的草稿。' :
      issue && (q || isRevision) ? issue :
      t.whole ? '已选择全文。修订将以整个文件为目标。' :
      state.policy === 'never' ? '修订无需确认，将自动写入文件。' :
      'Enter 发送，Shift + Enter 换行。';
  }
  function references() {
    const list = $('referenceList');
    list.replaceChildren();
    for (const other of state.documents) {
      if (other.documentId === current) continue;
      const t = tab(), label = node('label'), box = node('input');
      box.type = 'checkbox';
      box.value = other.documentId;
      box.checked = t.refs.has(box.value);
      box.onchange = () => {
        if (box.checked) t.refs.add(box.value);
        else t.refs.delete(box.value);
        controls();
      };
      label.append(box, other.name + ' · v' + other.version);
      list.append(label);
    }
  }
  document.addEventListener('click', e => {
    if (!$('references').contains(e.target)) $('references').open = false;
  });
  $('whole').onchange = () => {
    tab().whole = $('whole').checked;
    tab().quote = null;
    controls();
  };
  $('dropQuote').onclick = () => { tab().quote = null; controls(); };
  $('locate').onclick = () => {
    const q = tab().quote;
    canvas.reveal(q.answerId ? { ref: canvas.ref, anchor:targetFor(q).start } : q.location);
  };
  $('policy').onchange = () => action({ action:'policy', policy:$('policy').value }, $('policy'));
  query.oninput = () => {
    if (tab()) tab().input = query.value;
    controls();
  };
  for (const example of document.querySelectorAll('[data-example]')) {
    example.onclick = () => {
      query.value = example.dataset.example;
      query.oninput();
      query.focus();
    };
  }

  function scrollChat() {
    $('chatScroll').scrollTop = $('chatScroll').scrollHeight;
  }
  function cite(job, text) {
    if (current !== job.documentId) activate(job.documentId);
    tab().quote = { answerId: job.id, text };
    tab().whole = false;
    controls();
  }
  document.addEventListener('selectionchange', () => {
    const selection = getSelection();
    if (!selection?.rangeCount || selection.isCollapsed) return;
    const r = selection.getRangeAt(0);
    const reply = r.startContainer.parentElement?.closest('.reply');
    if (!reply || !reply.contains(r.endContainer) || !r.toString().trim()) return;
    const j = byId(reply.dataset.id);
    if (j) cite(j, r.toString());
  });
  function makeCard(j) {
    const article = node('article'), meta = node('div', 'meta');
    const d = doc(j.documentId);
    const kind = { question:'提问', revision:'修订', replace:'替换' };
    meta.append(button(d.name, 'job-file', () => {
      activate(j.documentId);
      const target = byId(j.id)?.target;
      if (target && !hasDraft()) canvas.reveal({ref:canvas.ref, anchor:target.start});
    }), kind[j.kind], node('time','',stamp(j.time)));
    article.append(meta);
    if (j.refs?.length) article.append(node('small', '', '引用 · ' + j.refs.join('、')));
    if (j.quote) article.append(node('blockquote', '', j.quote));
    article.append(node('div', 'prompt', j.instruction));
    const actions = node('div','actions');
    if (j.status === 'error') {
      article.append(node('div','error',j.error));
      actions.append(button('关闭','',() => action({action:'dismiss', job:j.id})));
    } else if (j.status === 'preview') {
      article.append(node('div','result','等待确认 · 尚未写入'));
      actions.append(button('查看改动','reviewChange', () => showReview(j)));
    } else if (j.status !== 'done') {
      article.append(node('div', 'result', j.status === 'queued' ? '已排队…' : 'Codex 处理中…'));
    } else {
      article.append(node('div','result',j.version != null ? '已写入 · v' + j.version : 'Codex'));
      const reply = node('div', j.kind === 'replace' ? 'prompt' : 'reply', j.answer);
      reply.dataset.id = j.id;
      article.append(reply);
      if (j.warning) article.append(node('div', 'error', j.warning));
      if (j.kind !== 'replace') {
        const use = button('用完整回答替换原文','wholeAnswer', () => editAnswer(byId(j.id),j.answer));
        actions.append(use, button('引用回答','citeAnswer',() => {
          cite(byId(j.id),j.answer);
          query.focus();
        }));
      }
    }
    article.append(actions);
    return article;
  }
  function chat() {
    const messages = $('messages'), scroll = $('chatScroll');
    const nearEnd = scroll.scrollHeight-scroll.scrollTop-scroll.clientHeight < 60;
    const entries = jobs().sort((a,b) => a.time.localeCompare(b.time));
    $('welcome').hidden = !doc() || !!entries.length;
    const seen = new Set();
    let prev = null;
    for (const j of entries) {
      seen.add(j.id);
      let el = cards.get(j.id);
      if (!el || el.dataset.stage !== j.status) {
        const fresh = makeCard(j);
        fresh.dataset.stage = j.status;
        if (el) el.replaceWith(fresh);
        cards.set(j.id,fresh);
        el = fresh;
      }
      el.querySelector('.job-file').textContent = doc(j.documentId).name;
      const use = el.querySelector('.wholeAnswer');
      if (use) {
        const issue = revisionIssue(j.documentId, j.target?.whole ? null : j.target);
        use.disabled = !!issue;
        use.title = issue || '可先编辑回答';
      }
      const next = prev ? prev.nextSibling : messages.firstChild;
      if (next !== el) messages.insertBefore(el,next);
      prev = el;
    }
    for (const [id, el] of cards) if (!seen.has(id)) {
      el.remove();
      cards.delete(id);
    }
    if (nearEnd && !getSelection()?.toString()) scrollChat();
  }
  function refresh() {
    controls();
    references();
    chat();
  }
  async function send(forceRevision) {
    const id = current, t = tab(), d = doc();
    if (!d || hasDraft()) return;
    const q = t.quote;
    if (q && !q.answerId && (q.ref.documentId !== id || q.ref.version !== d.version)) {
      t.quote = null;
      controls();
      return notice('文件已更新，请重新选择原文。');
    }
    let message = query.value.trim();
    if (forceRevision && !message.startsWith('Revise:')) message = 'Revise: ' + message;
    const revise = message.startsWith('Revise:');
    const target = t.whole ? {start:0, end:Array.from(d.text).length, whole:true} : targetFor(q);
    if (revise && revisionIssue(id, target)) return notice(revisionIssue(id, target));
    if (!(revise ? message.slice(7) : message).trim()) return;
    const refs = [...t.refs].map(documentId => ({documentId, version:doc(documentId).version}));
    if (refs.some(r => hasDraft(r.documentId))) return notice('引用文件有草稿，请先保存。');
    const body = {
      action:'send', documentId:id, job:crypto.randomUUID(), base:d.version, message,
      view:t.view, refs, scope:t.whole ? 'document' : q ? 'selection' : 'visible', selection:null,
    };
    if (q?.answerId) {
      body.answerId = q.answerId;
      body.answerQuote = q.text;
    } else if (q) body.selection = { ...q.range?.anchor, text:q.text, surroundings:q.surroundings };
    else if (!t.whole) {
      const visible = await canvas.read('visible','text');
      if (!visible.text.trim()) return notice('请先选中要讨论的正文。');
      if (current !== id || doc().version !== body.base) return;
      body.visible = visible.text;
    }
    const restore = { input:t.input, quote:q, whole:t.whole, refs:t.refs };
    pending.set(body.job, {id:body.job, time:new Date().toISOString(), documentId:id, instruction:message,
      status:'queued', kind:revise ? 'revision':'question', target, quote:q?.text, refs:refs.map(r => doc(r.documentId).name)});
    Object.assign(t,{input:'', quote:null, whole:false, refs:new Set()});
    query.value = '';
    getSelection()?.removeAllRanges();
    refresh();
    scrollChat();
    const accepted = await action(body);
    pending.delete(body.job);
    if (!accepted && !t.input && !t.quote && !t.whole && !t.refs.size) {
      if (hasDraft(id) || (q?.ref && q.ref.version !== doc(id).version)) restore.quote = null;
      Object.assign(t,restore);
      if (current === id) query.value = t.input;
    }
    refresh();
  }
  $('submitChat').onclick = () => send(false);
  $('revMode').onclick = () => send(true);
  query.onkeydown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && e.keyCode !== 229) {
      e.preventDefault();
      $('submitChat').click();
    }
  };

  for (const el of document.querySelectorAll('[data-close]')) el.onclick = () => el.closest('dialog').close();
  function editAnswer(j,text) {
    const d = doc(j.documentId);
    if (!j.target || j.target.whole || hasDraft(j.documentId)) return notice('请先核对原文选区和草稿。');
    answer = j;
    $('answerName').textContent = d.name + ' · v' + d.version;
    $('answerOriginal').textContent = Array.from(d.text).slice(j.target.start, j.target.end).join('');
    $('answerDraft').value = text;
    $('answerDialog').showModal();
  }
  $('useAnswer').onclick = () => editAnswer(byId(tab().quote.answerId),tab().quote.text);
  $('applyAnswer').onclick = async () => {
    const j = answer, text = $('answerDraft').value;
    if (!text.trim()) return $('answerDraft').focus();
    const next = await action({action:'replace', job:crypto.randomUUID(), answerId:j.id,
      documentId:j.documentId, text}, $('applyAnswer'));
    if ($('answerDialog').open) $('answerDialog').close();
    if (next && tab(j.documentId).quote?.answerId === j.id) tab(j.documentId).quote = null;
    controls();
  };

  function showReview(j) {
    review = j;
    const scopes = {selection:'选区', nearby:'含选区外文字',document:'整篇文档'};
    $('reviewName').textContent = doc(j.documentId).name + ' · ' + scopes[j.preview.scope] + ' · 确认后自动保存';
    const a = Array.from(j.preview.before), b = Array.from(j.preview.after);
    let i = 0, k = 0;
    while (i < Math.min(a.length,b.length) && a[i] === b[i]) i++;
    while (k < Math.min(a.length,b.length)-i && a[a.length-1-k] === b[b.length-1-k]) k++;
    for (const [el,words] of [[$('before'),a],[$('after'),b]]) {
      el.replaceChildren(words.slice(0,i).join(''),node('mark','',words.slice(i,words.length-k).join('')),
        words.slice(words.length-k).join(''));
    }
    $('reviewDialog').showModal();
    for (const el of [$('before'),$('after')]) el.querySelector('mark').scrollIntoView({block:'nearest'});
  }
  for (const [id,op] of [['approve','confirm'],['discard','discard']]) {
    $(id).onclick = () => {
      $('reviewDialog').close();
      if (op === 'confirm' && hasDraft(review.documentId)) return notice('请先处理目标文件的源码草稿。');
      action({action:op, job:review.id});
    };
  }
  $('history').onclick = () => {
    const d = doc(), list = $('versionHistory');
    $('historyName').textContent = d.name + ' · 恢复后会生成新版本并自动保存。';
    list.replaceChildren();
    const labels = {initial:'打开文件',edit:'手动编辑',revision:'AI 修订',replace:'回答替换',restore:'恢复'};
    for (const item of [...d.history].reverse()) {
      const row = node('div');
      row.append(node('strong','','v'+item.version),labels[item.kind] || item.kind,node('small','',stamp(item.time)));
      if (d.version !== item.version) {
        const restore = button('恢复此版','',() => {
          if (!confirm('将 ' + d.name + ' 恢复至 v' + item.version + ' 并自动写入？')) return;
          $('historyDialog').close();
          action({action:'restore', documentId:d.documentId, base:d.version, version:item.version});
        });
        restore.dataset.version = item.version;
        restore.disabled = hasDraft();
        row.append(restore);
      }
      list.append(row);
    }
    $('historyDialog').showModal();
  };

  setupTabs();
  mount();
  refresh();
  scrollChat();
  setTimeout(poll, 400);
})();
