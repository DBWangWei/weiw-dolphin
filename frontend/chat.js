(() => {
  'use strict';
  const { info, elements, updateText } = window.workshop;
  let data = window.workshop.state;
  const token = data.token,
    online = Boolean(token && ['http:', 'https:'].includes(location.protocol));
  const get = (id) => document.getElementById(id),
    doc = document.documentElement,
    box = get('query'),
    reader = get('readerContent');
  const mobile = matchMedia('(max-width:850px)');
  const btn = (txt, cls, run) => {
    const b = node('button', cls, txt);
    b.type = 'button';
    b.onclick = run;
    return b;
  };
  function node(tag, cls, text) {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text !== undefined) el.textContent = text;
    return el;
  }
  const pressed = (key, value) => get(key).setAttribute('aria-pressed', String(value));
  const mode = () => box.value.trimStart().startsWith('Revise:');
  const ptitle = (id) => (info[id] ? '第 ' + info[id].page + ' 页 · ' + info[id].label : '');
  const nowPage = () => Number(get('pageMenu').value) + 1;
  const fmt = (stamp) =>
    new Date(stamp).toLocaleString('zh-CN', {
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hour12: false,
    });
  const active = () => doc.classList.contains('dockOn');
  let quote = null,
    history = false;
  const notify = (msg) => {
    get('chatError').textContent = msg;
    get('chatError').hidden = !msg;
  };
  function setDock(open) {
    doc.classList.toggle('dockOn', open);
    pressed('openDock', open);
    get('quickQuote').hidden = true;
    dispatchEvent(new Event('resize'));
  }
  function tab(toHistory) {
    history = toHistory;
    get('revisions').hidden = !history;
    get('conversation').hidden = history;
    get('compose').hidden = history || !online;
    pressed('chatTab', !history);
    pressed('historyTab', history);
    if (!history) get('conversation').scrollTop = get('conversation').scrollHeight;
  }
  // Pending jobs lock their original spans even before the first server response.
  const outgoing = new Map(),
    cards = new Map();
  let scheduled,
    polling = false,
    detached = false,
    drag = null,
    deferred = null;
  // The API uses Unicode code points. DOM Range offsets use UTF-16 code units.
  const len = (s) => Array.from(s).length;
  const excerpt = (s, p) => Array.from(s).slice(p.start, p.end).join('');
  const hits = (a, b) => a.id === b.id && a.start < b.end && a.end > b.start;
  // Rebase an unsent quote through non-overlapping edits and verify the text again.
  function mapped(q) {
    if (!q) return [];
    if (q.answerRef) return data.chat[q.answerRef.index]?.target ?? null;
    const parts = q.parts.map((p) => ({ ...p }));
    for (const v of (data.history || []).slice(q.base + 1)) {
      for (const p of parts) {
        let delta = 0;
        for (const e of v.request.patches || []) {
          if (p.id !== e.id) continue;
          if (hits(p, e)) return null;
          if (e.end <= p.start) delta += len(e.text) - (e.end - e.start);
        }
        p.start += delta;
        p.end += delta;
      }
    }
    return parts.map((p) => excerpt(data.blocks[p.id] ?? info[p.id].text, p)).join('\n') === q.text
      ? parts
      : null;
  }
  function allJobs() {
    const seen = new Set([...(data.chat || []), ...(data.jobs || [])].map((j) => j.request.job));
    const jobs = [...(data.jobs || [])];
    for (const [id, j] of outgoing) if (!seen.has(id)) jobs.push(j);
    return jobs;
  }
  const activeJobs = () => allJobs().filter((j) => j.status !== 'error');
  const locks = () =>
    activeJobs()
      .filter((j) => j.kind === 'revision')
      .flatMap((j) => j.locked ?? mapped(j.source) ?? []);
  function targetProblem(target, page, locked) {
    if (!target) return '原文已改动，请重新选取原文。';
    if (!target.length) return '提问时未引用正文，无法替换原文。';
    if (target.some((a) => locked.some((b) => hits(a, b)))) return '选区与进行中的修订重叠，暂时只能提问。';
    if (target.some((p) => info[p.id].page !== page)) return '跨页选区只能提问。请在同一页内修订。';
    return '';
  }
  function controls() {
    const rev = mode(),
      msg = box.value.trim(),
      fromReply = !!quote?.answerRef;
    const problem = quote ? targetProblem(mapped(quote), quote.page, locks()) : '请先选中需要修订的原文。';
    const blocked = !!(quote && problem);
    get('submitChat').disabled = !online || !msg || (rev && (!msg.slice(7).trim() || !!problem));
    get('revMode').disabled = blocked;
    get('revMode').title = blocked ? problem : '加上 Revise: 并立即提交修订';
    get('useAnswer').hidden = !fromReply;
    get('useAnswer').disabled = !!problem;
    get('useAnswer').title = problem || '将所选回答原样写入正文，可撤销';
    get('docUndo').disabled = !data.canUndo;
    get('docRedo').disabled = !data.canRedo;
    get('version').textContent = 'v' + data.version;
    get('footHint').textContent =
      blocked || (rev && !quote)
        ? problem
        : rev
          ? '按 Enter 提交修订，Shift + Enter 换行。'
          : fromReply
            ? '输入问题追问，或直接用选段替换原文。'
            : quote
              ? 'Enter 提问，点击「修订」直接提交修改。'
              : '可选取正文或回答中的文字。Shift + Enter 换行。';
    get('footHint').classList.toggle('caution', blocked);
    pressed('askMode', !rev);
    pressed('revMode', rev);
    get('submitChat').title = rev ? '提交修订 (Enter)' : '发送问题 (Enter)';
    const count = activeJobs().length;
    get('working').hidden = !count;
    if (count) get('working').textContent = count + ' 项处理中 · 可继续提问或修订其他选段';
  }
  function makeRange(el, p) {
    if (!el) return null;
    const r = document.createRange(),
      walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    let i = 0;
    while (walk.nextNode()) {
      const n = walk.currentNode,
        chars = Array.from(n.data),
        end = i + chars.length;
      if (i <= p.start && p.start < end) r.setStart(n, chars.slice(0, p.start - i).join('').length);
      if (i < p.end && p.end <= end) {
        r.setEnd(n, chars.slice(0, p.end - i).join('').length);
        return r;
      }
      i = end;
    }
    return null;
  }
  function paint() {
    if (!window.CSS?.highlights || !window.Highlight) return;
    const ranges = (parts) => parts.map((p) => makeRange(elements.get(p.id), p)).filter(Boolean);
    function set(name, arr) {
      if (arr.length) CSS.highlights.set(name, new Highlight(...arr));
      else CSS.highlights.delete(name);
    }
    const target = ranges(mapped(quote) || []);
    set('pending-revisions', ranges(locks()));
    if (quote?.answerRef) {
      const a = quote.answerRef,
        reply = get('messages').querySelector('.reply[data-index="' + a.index + '"]');
      const range = makeRange(reply, a);
      if (range) target.push(range);
    }
    set('quoted-passage', target);
  }
  function displayQuote(q) {
    quote = q;
    get('quickQuote').hidden = true;
    get('quotation').hidden = !q;
    if (q) {
      const ans = q.answerRef && data.chat[q.answerRef.index];
      get('locate').textContent = ans
        ? '第 ' + q.page + ' 页 · Codex 回答'
        : ptitle(q.parts[0].id) + (q.parts.length > 1 ? ' · ' + q.parts.length + ' 段' : '');
      get('quoteText').textContent = q.text;
      get('quoteText').scrollTop = 0;
      const original = get('originalQuote');
      original.hidden = !ans?.sourceText;
      original.textContent = ans?.sourceText ? '原文　' + ans.sourceText : '';
      original.title = ans?.sourceText || '';
    }
    controls();
    paint();
  }
  function clear() {
    displayQuote(null);
    getSelection()?.removeAllRanges();
  }
  function offsets(el, r) {
    const pref = document.createRange();
    pref.selectNodeContents(el);
    pref.setEnd(r.startContainer, r.startOffset);
    const start = len(pref.toString());
    return { start, end: start + len(r.toString()) };
  }
  function selection() {
    if (!online || drag !== null || answerDialog.open || get('prefsDialog').open) return;
    const s = getSelection();
    if (!s?.rangeCount || s.isCollapsed) {
      get('quickQuote').hidden = true;
      return;
    }
    const r = s.getRangeAt(0);
    const parent = (n) => (n.nodeType === 1 ? n : n.parentElement);
    const reply = parent(r.startContainer)?.closest('.reply[data-index]');
    if (reply && reply.contains(r.endContainer)) {
      const text = r.toString();
      if (!text.trim()) return;
      const index = Number(reply.dataset.index),
        item = data.chat[index];
      displayQuote({
        text,
        answerRef: { index, ...offsets(reply, r) },
        parts: [],
        page: item.request.page,
        base: data.version,
      });
      const pane = get('conversation'),
        bounds = pane.getBoundingClientRect(),
        rect = r.getBoundingClientRect();
      if (rect.bottom > bounds.bottom)
        pane.scrollTop += Math.min(rect.bottom - bounds.bottom + 10, Math.max(0, rect.top - bounds.top - 8));
      notify('');
      return;
    }
    if (!reader.contains(r.startContainer) || !reader.contains(r.endContainer)) {
      if (!get('copilot').contains(r.startContainer) && !get('copilot').contains(r.endContainer))
        displayQuote(null);
      else if (reply || parent(r.endContainer)?.closest('.reply[data-index]')) {
        displayQuote(null);
        notify('请在同一条回答内选择文字。');
      }
      return;
    }
    const parts = [],
      values = [];
    for (const [id, el] of elements) {
      if (!r.intersectsNode(el) || !el.getClientRects().length) continue;
      const sub = document.createRange();
      sub.selectNodeContents(el);
      if (el.contains(r.startContainer)) sub.setStart(r.startContainer, r.startOffset);
      if (el.contains(r.endContainer)) sub.setEnd(r.endContainer, r.endOffset);
      const value = sub.toString();
      if (!value.trim()) continue;
      parts.push({ id, ...offsets(el, sub) });
      values.push(value);
    }
    if (!parts.length) {
      displayQuote(null);
      if (active()) notify('请选中可修订的标题或正文。');
      return;
    }
    displayQuote({ parts, text: values.join('\n'), page: info[parts[0].id].page, base: data.version });
    if (active()) {
      if (history) tab(false);
      notify('');
    } else {
      const rect = r.getBoundingClientRect(),
        button = get('quickQuote');
      button.hidden = false;
      button.style.top = Math.max(6, Math.min(innerHeight - 54, rect.bottom + 10)) + 'px';
      button.style.left = Math.max(8, Math.min(innerWidth - 140, rect.left)) + 'px';
    }
  }
  document.addEventListener('selectionchange', selection);
  // Avoid shrinking the chat viewport or replacing nodes during a mouse drag.
  document.addEventListener(
    'pointerdown',
    (e) => {
      if (e.button === 0 && e.target.closest('#readerContent,#messages .reply')) drag = e.pointerId;
    },
    true,
  );
  function release(e) {
    if (drag === null || (e.pointerId != null && drag !== e.pointerId)) return;
    drag = null;
    if (e.type === 'pointerup') selection();
    const next = deferred;
    deferred = null;
    if (next) accept(next);
  }
  for (const name of ['pointerup', 'pointercancel', 'blur']) window.addEventListener(name, release);

  function focus(id, flash = true) {
    const el = elements.get(id);
    if (!el) return;
    const tech = el.closest('details');
    if (tech) tech.open = true;
    const target = el.textContent ? el : el.parentElement;
    target.scrollIntoView({ block: 'center', behavior: 'instant' });
    if (flash) {
      target.classList.remove('justChanged');
      void target.offsetWidth;
      target.classList.add('justChanged');
    }
  }
  function diff(before, after) {
    const a = Array.from(before),
      b = Array.from(after);
    let i = 0,
      k = 0;
    while (i < Math.min(a.length, b.length) && a[i] === b[i]) i++;
    while (k < Math.min(a.length, b.length) - i && a[a.length - k - 1] === b[b.length - k - 1]) k++;
    const div = node('div');
    for (const [words, label, tag] of [
      [a, '原文', 'del'],
      [b, '改后', 'ins'],
    ]) {
      const line = node('div', 'line');
      line.append(
        words.slice(0, i).join(''),
        node(tag, '', words.slice(i, words.length - k).join('') || (!words.length ? '（空）' : '')),
        words.slice(words.length - k).join(''),
      );
      div.append(node('div', 'diffTitle', label), line);
    }
    return div;
  }
  function changes(v, open = false) {
    const d = node('details', 'diff');
    d.open = open;
    d.append(node('summary', '', '查看改动 · ' + v.changes.length + ' 处'));
    for (const c of v.changes) {
      d.append(
        btn(ptitle(c.id) + ' ↗', 'loc', () => {
          if (mobile.matches) setDock(false);
          focus(c.id);
        }),
        diff(c.before, c.after),
      );
    }
    return d;
  }
  // The editor uses a separate draft. The composer and quoted text can belong to another question.
  const answerDialog = get('answerDialog'),
    answerDraft = get('answerDraft');
  let editingAnswer = null;
  function fullReference(index) {
    const item = data.chat[index];
    return {
      answerRef: { index, start: 0, end: len(item.answer) },
      text: item.answer,
      parts: [],
      page: item.request.page,
      base: data.version,
    };
  }
  function answerActions(index) {
    const area = node('div', 'answerActions'),
      note = node('div', 'answerReason quiet');
    note.id = 'answerReason' + index;
    const use = btn('用完整回答替换原文', 'wholeAnswer', () => openAnswer(index));
    use.dataset.index = index;
    use.setAttribute('aria-haspopup', 'dialog');
    use.setAttribute('aria-describedby', note.id);
    const cite = btn('引用全文', 'citeAnswer', () => {
      getSelection()?.removeAllRanges();
      displayQuote(fullReference(index));
      notify('');
      box.focus({ preventScroll: true });
    });
    cite.title = '将完整回答引用到输入框，继续追问或请 Codex 修订';
    area.append(use, cite, note);
    return area;
  }
  function syncAnswerActions() {
    const pending = locks(),
      last = data.history?.[data.version];
    for (const button of get('messages').querySelectorAll('.wholeAnswer')) {
      const index = Number(button.dataset.index),
        item = data.chat[index];
      const note = get('answerReason' + index),
        problem = targetProblem(item.target, item.request.page, pending);
      const applied = !item.target && last?.request.direct && last.request.answerRef?.index === index;
      const status = applied ? '已替换原文 · v' + last.version : problem;
      button.disabled = !!problem;
      button.title = status || '可先编辑回答，再确认替换';
      note.hidden = !status;
      if (note.textContent !== status) note.textContent = status;
    }
    updateAnswerEditor();
  }
  function openAnswer(index) {
    const item = data.chat[index];
    if (!online || answerDialog.open || targetProblem(item.target, item.request.page, locks())) return;
    editingAnswer = { index, saving: false, error: '' };
    get('answerPage').textContent =
      ptitle(item.target[0].id) + (item.target.length > 1 ? ' · ' + item.target.length + ' 段' : '');
    get('answerOriginal').textContent = item.sourceText;
    answerDraft.value = item.answer;
    editingAnswer.initial = answerDraft.value;
    updateAnswerEditor();
    answerDialog.showModal();
    answerDraft.focus({ preventScroll: true });
    answerDraft.setSelectionRange(0, 0);
    get('answerOriginal').scrollTop = answerDraft.scrollTop = answerDialog.scrollTop = 0;
  }
  function updateAnswerEditor() {
    if (!editingAnswer) return;
    const { index, initial, saving, error } = editingAnswer,
      item = data.chat[index],
      value = answerDraft.value;
    const size = len(value);
    const issue =
      targetProblem(item.target, item.request.page, locks()) ||
      (!value.trim()
        ? '请输入替换内容。'
        : size > 18000
          ? '替换内容不能超过 18,000 字。'
          : value === item.sourceText
            ? '替换内容与原文相同。'
            : '');
    get('answerCount').textContent = size.toLocaleString('zh-CN') + ' 字';
    get('answerNotice').textContent = issue || error;
    get('answerNotice').hidden = !(issue || error);
    get('resetAnswer').disabled = saving || value === initial;
    get('cancelAnswer').disabled = saving;
    get('applyAnswer').disabled = saving || !!issue;
    get('applyAnswer').textContent = saving ? '正在保存…' : '确认替换';
    answerDraft.readOnly = saving;
  }
  function closeAnswer() {
    editingAnswer = null;
    answerDialog.close();
    answerDraft.value = '';
    get('answerOriginal').textContent = '';
  }
  async function applyAnswer() {
    updateAnswerEditor();
    if (!editingAnswer || get('applyAnswer').disabled) return;
    const edit = editingAnswer,
      source = fullReference(edit.index);
    const replacementText = answerDraft.value === edit.initial ? source.text : answerDraft.value;
    edit.saving = true;
    edit.error = '';
    updateAnswerEditor();
    try {
      const next = await postAction({
        action: 'replace',
        job: crypto.randomUUID(),
        answerRef: source.answerRef,
        selectedAnswer: source.text,
        replacementText,
      });
      notify('');
      closeAnswer();
      accept(next);
    } catch (err) {
      edit.saving = false;
      edit.error = err instanceof TypeError ? offlineMsg : err.message;
      updateAnswerEditor();
    } finally {
      schedule(80);
    }
  }
  answerDraft.oninput = () => {
    editingAnswer.error = '';
    updateAnswerEditor();
  };
  get('resetAnswer').onclick = () => {
    answerDraft.value = editingAnswer.initial;
    answerDraft.scrollTop = 0;
    answerDraft.focus();
    answerDraft.setSelectionRange(0, 0);
    answerDraft.oninput();
  };
  get('cancelAnswer').onclick = closeAnswer;
  get('applyAnswer').onclick = applyAnswer;
  answerDialog.oncancel = (e) => {
    e.preventDefault();
    if (!editingAnswer?.saving) closeAnswer();
  };
  answerDialog.addEventListener('keydown', (e) => {
    e.stopPropagation();
    if (!e.isComposing && e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
      e.preventDefault();
      applyAnswer();
    }
  });

  const syncPrefs = bindReaderPreferences({
    get,
    node,
    btn,
    len,
    online,
    postAction,
    accept,
    schedule,
    getPreferences: () => data.preferences,
  });

  function createCard(item) {
    const ask = node('div', 'bubble'),
      pair = node('div', 'pair'),
      r = item.request;
    ask.append(
      node(
        'div',
        'who',
        '第 ' +
          r.page +
          ' 页 · ' +
          (r.direct
            ? '替换原文'
            : r.answerRef
              ? '引用回答 · ' + (item.kind === 'question' ? '追问' : '修订')
              : item.kind === 'question'
                ? '提问'
                : '修订') +
          '　' +
          fmt(r.sent || item.time),
      ),
    );
    if (r.quote) ask.append(node('blockquote', '', r.quote));
    ask.append(r.message);
    pair.append(ask);
    if (item.status === 'error') {
      pair.append(node('div', 'failure', item.error));
      if (!r.direct)
        pair.append(
          btn('取回指令', 'restore', () => {
            if (box.value.trim() && !confirm('用这条指令替换当前草稿？')) return;
            const src = r.origin;
            const old =
              item.source ||
              (r.answerRef
                ? { answerRef: r.answerRef, parts: [], text: r.answerQuote, page: r.page, base: data.version }
                : src?.parts?.length
                  ? { parts: src.parts, text: src.quote, base: src.version, page: r.page }
                  : null);
            displayQuote(old);
            write(r.message);
          }),
        );
      pair.append(
        btn('关闭', 'restore', () => {
          if (outgoing.delete(r.job)) {
            refresh();
            return;
          }
          run({ action: 'dismiss', job: r.job });
        }),
      );
    } else if (item.status) {
      pair.append(
        node(
          'div',
          'who inProgress',
          item.status === 'queued'
            ? '已排队…'
            : r.direct
              ? '正在替换…'
              : item.kind === 'question'
                ? '正在回答…'
                : '正在修订…',
        ),
      );
    } else {
      const v = data.history[item.version];
      const revised =
        item.kind === 'revision' &&
        v?.kind === 'revision' &&
        (r.job ? v.request.job === r.job : item.time === v.time);
      pair.append(
        node(
          'div',
          'who',
          (r.direct ? '已替换原文' : 'Codex') +
            (revised ? '　已保存 · v' + item.version : item.kind === 'revision' ? '　未改动' : '　回答'),
        ),
      );
      const reply = node('div', r.direct ? 'inserted' : 'reply', item.answer);
      if (!r.direct) reply.dataset.index = item.index;
      pair.append(reply);
      if (item.kind === 'question') pair.append(answerActions(item.index));
      if (revised) pair.append(changes(v));
    }
    return pair;
  }
  function conversation(scroll = false) {
    const log = get('messages'),
      pane = get('conversation');
    const follow =
      scroll ||
      (!answerDialog.open &&
        !quote?.answerRef &&
        pane.scrollHeight - pane.clientHeight - pane.scrollTop < 60);
    const entries = [...(data.chat || []).map((j, index) => ({ ...j, index })), ...allJobs()];
    entries.sort(
      (a, b) =>
        (a.request.order ?? (a.index != null ? 0 : Infinity)) -
        (b.request.order ?? (b.index != null ? 0 : Infinity)),
    );
    get('welcome').hidden = !online || !!entries.length;
    const keep = new Set();
    let prev = null;
    for (const item of entries) {
      const id = item.request.job || 'legacy' + item.index,
        stage = item.status || 'done';
      keep.add(id);
      let card = cards.get(id);
      if (!card || card.dataset.stage !== stage) {
        const fresh = createCard(item);
        fresh.dataset.stage = stage;
        if (card) card.replaceWith(fresh);
        cards.set(id, fresh);
        card = fresh;
      }
      const next = prev ? prev.nextSibling : log.firstChild;
      if (next !== card) log.insertBefore(card, next);
      prev = card;
    }
    for (const [id, card] of cards)
      if (!keep.has(id)) {
        card.remove();
        cards.delete(id);
      }
    syncAnswerActions();
    if (follow && !history) {
      pane.scrollTop = pane.scrollHeight;
      const last = log.lastElementChild;
      if (last && last.offsetHeight > pane.clientHeight)
        pane.scrollTop += last.getBoundingClientRect().top - pane.getBoundingClientRect().top - 12;
    }
  }
  function archive() {
    const list = get('versions');
    list.replaceChildren();
    const names = { initial: '原始文档', revision: '修订', undo: '撤销', redo: '重做', restore: '恢复' };
    for (const v of [...(data.history || [])].reverse()) {
      const current = v.version === data.version,
        r = v.request,
        card = node('div', 'record'),
        top = node('div', 'vTop');
      top.append(
        node(
          'span',
          'vTitle',
          'v' + v.version + '　' + names[v.kind] + (v.target != null ? '至 v' + v.target : ''),
        ),
      );
      if (current) top.append(node('span', 'who', '当前版本'));
      else
        top.append(
          btn('恢复此版', 'restore', () => {
            if (confirm('将整份文档恢复到 v' + v.version + '？当前版本仍会保留，可撤销本次操作。'))
              run({ action: 'restore', target: v.version });
          }),
        );
      card.append(top, node('div', 'quiet', fmt(v.time) + (r.page ? '　·　第 ' + r.page + ' 页' : '')));
      if (r.quote) card.append(node('blockquote', '', r.quote));
      if (r.message) card.append(node('p', '', r.message));
      if (v.changes.length) card.append(changes(v, current));
      list.append(card);
    }
    get('revisions').scrollTop = 0;
  }
  function refresh(scroll = false) {
    controls();
    conversation(scroll);
    paint();
    syncPrefs();
  }
  function accept(next) {
    if (!next.blocks || next.serial <= data.serial) return;
    if (drag !== null) {
      if (!deferred || deferred.serial < next.serial) deferred = next;
      return;
    }
    const changed = next.version !== data.version;
    if (changed) updateText(next.blocks);
    data = next;
    window.workshop.state = next;
    for (const item of [...data.chat, ...data.jobs]) outgoing.delete(item.request.job);
    if (changed) archive();
    refresh();
    if (next.warning) notify(next.warning);
  }
  function schedule(delay) {
    if (!online || detached) return;
    clearTimeout(scheduled);
    scheduled = setTimeout(poll, delay ?? (activeJobs().length ? 360 : document.hidden ? 12000 : 3000));
  }
  const offlineMsg = '本机服务已断开，请重新启动 WeiW Reader 并打开新生成的链接。';
  async function poll() {
    if (polling || detached) return;
    polling = true;
    try {
      const res = await fetch('/updates?since=' + data.serial, { cache: 'no-store', headers: { 'X-Reader': token } });
      if (!res.ok) {
        if (res.status === 403 || res.status === 404) detached = true;
        throw Error('disconnected');
      }
      const next = await res.json();
      if (get('chatError').textContent === offlineMsg) notify('');
      get('connection').textContent = '本机已连接';
      get('connection').classList.add('ready');
      accept(next);
    } catch (e) {
      get('connection').textContent = '连接中断';
      get('connection').classList.remove('ready');
      notify(offlineMsg);
    } finally {
      polling = false;
      schedule();
    }
  }
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) schedule(0);
  });
  async function postAction(body) {
    const res = await fetch('/action', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Reader': token },
      cache: 'no-store',
      body: JSON.stringify({ base: data.version, ...body }),
    });
    const next = await res.json();
    if (!res.ok) throw Error(next.error || '操作未完成。');
    return next;
  }
  async function run(body) {
    if (!online) return;
    notify('');
    const local = outgoing.get(body.job);
    try {
      const next = await postAction(body);
      if (local) outgoing.delete(body.job);
      accept(next);
    } catch (e) {
      const error = e instanceof TypeError ? offlineMsg : e.message;
      if (local && outgoing.has(body.job)) {
        local.status = 'error';
        local.error = error;
      }
      notify(error);
    } finally {
      refresh();
      schedule(120);
    }
  }
  function send(direct = false) {
    if (!online || (direct ? !quote?.answerRef || get('useAnswer').disabled : get('submitChat').disabled))
      return;
    const source = quote,
      kind = direct || mode() ? 'revision' : 'question';
    const job = crypto.randomUUID(),
      message = direct ? '用回答选段替换原文' : box.value.trim(),
      page = source?.page || nowPage();
    const body = {
      action: direct ? 'replace' : 'send',
      job,
      message,
      page,
      base: source?.base ?? data.version,
      parts: source?.parts || [],
    };
    if (source?.answerRef) {
      body.answerRef = source.answerRef;
      body.selectedAnswer = source.text;
    }
    outgoing.set(job, {
      kind,
      source,
      status: 'queued',
      request: {
        ...body,
        direct,
        quote: direct ? data.chat[source.answerRef.index].sourceText : source?.text || '',
        sent: new Date().toISOString(),
      },
    });
    if (!direct) {
      box.value = '';
      box.style.height = '';
    }
    clear();
    refresh(true);
    run(body);
    if (!mobile.matches && active()) box.focus({ preventScroll: true });
  }
  function write(txt) {
    box.value = txt;
    box.focus({ preventScroll: true });
    box.setSelectionRange(txt.length, txt.length);
    box.dispatchEvent(new Event('input'));
  }
  get('dropQuote').onclick = clear;
  get('locate').onclick = () => {
    if (!quote) return;
    const id = mapped(quote)?.[0]?.id;
    if (id) {
      if (mobile.matches) setDock(false);
      focus(id, false);
    } else if (quote.answerRef)
      get('messages')
        .querySelector('.reply[data-index="' + quote.answerRef.index + '"]')
        ?.scrollIntoView({ block: 'center' });
  };
  get('quickQuote').onclick = () => {
    setDock(true);
    tab(false);
    if (online) box.focus({ preventScroll: true });
  };
  get('egAsk').onclick = () => write('这段话的核心结论是什么？');
  get('egRev').onclick = () => write('Revise: 把这段改得更口语化，保留关键数字。');
  get('submitChat').onclick = () => send();
  get('askMode').onclick = () => write(box.value.replace(/^\s*Revise:\s*/, ''));
  get('revMode').onclick = () => {
    if (!mode()) write('Revise: ' + box.value.trimStart());
    if (!box.value.trim().slice(7).trim()) box.focus({ preventScroll: true });
    else if (!quote) notify('请在正文中选中要修订的文字，再提交。');
    else send();
  };
  get('useAnswer').onclick = () => send(true);
  get('docUndo').onclick = () => run({ action: 'undo' });
  get('docRedo').onclick = () => run({ action: 'redo' });
  get('chatTab').onclick = () => tab(false);
  get('historyTab').onclick = () => tab(true);
  get('exportDoc').onclick = () => get('annotationSave').click();
  get('exportLog').onclick = () => {
    const { version, history, chat } = data;
    const payload = {
      document: document.title,
      version,
      original: Object.fromEntries(Object.entries(info).map(([k, v]) => [k, v.text])),
      history,
      chat,
    };
    const url = URL.createObjectURL(
      new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' }),
    );
    const a = node('a');
    a.href = url;
    a.download = 'weiw-reader-history-v' + version + '.json';
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 3000);
  };
  box.oninput = () => {
    box.style.height = 'auto';
    box.style.height = Math.max(65, Math.min(170, box.scrollHeight)) + 'px';
    controls();
  };
  box.onkeydown = (e) => {
    if (e.isComposing || e.keyCode === 229) return;
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      send();
    }
  };
  get('copilot').addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !e.isComposing) setDock(false);
    e.stopPropagation();
  });
  get('hideDock').onclick = () => setDock(false);
  get('openDock').onclick = () => {
    setDock(!active());
    if (quote) tab(false);
  };
  get('connection').classList.toggle('ready', online);
  get('connection').textContent = online ? '本机已连接' : '离线阅读';
  get('promptLink').hidden = !online;
  get('historyTab').disabled = !online;
  get('offlineInfo').hidden = online;
  if (!online) {
    get('openDock').title = '查看启动说明';
    get('openDock').setAttribute('aria-label', '查看启动说明');
  }
  setDock(online && !mobile.matches);
  tab(false);
  archive();
  refresh(true);
  schedule();
})();
