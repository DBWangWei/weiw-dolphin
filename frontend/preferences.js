'use strict';
// Preference state belongs to the reader service. Keep any open editor independent
// from the lists refreshed by polling, including when another window saves a rule.
function bindReaderPreferences({
  get,
  node,
  btn,
  len,
  online,
  postAction,
  accept,
  schedule,
  getPreferences,
}) {
  const trigger = get('showPrefs'),
    dialog = get('prefsDialog'),
    body = get('prefBody');
  const form = get('prefForm'),
    toggle = get('prefToggle'),
    kind = get('prefKind'),
    scope = get('prefScope');
  const key = get('prefKey'),
    value = get('prefValue'),
    status = get('prefStatus');
  let previous = null,
    editing = null,
    saving = false,
    unread = new Set(),
    scopeChosen = false,
    returnFocus;
  const fingerprint = (p) => JSON.stringify([p.scope, p.kind, p.key, p.value]);
  const identity = (p) => p.id || JSON.stringify([p.scope, p.kind, p.key]);
  const fields = (p) => ({ scope: p.scope, kind: p.kind, key: p.key, value: p.value });
  const message = (text = '', warn = false) => {
    status.hidden = !text;
    status.textContent = text;
    status.classList.toggle('caution', warn);
  };
  trigger.setAttribute('aria-haspopup', 'dialog');
  trigger.setAttribute('aria-controls', dialog.id);
  function badge() {
    const count = unread.size;
    trigger.classList.toggle('prefNew', count > 0);
    trigger.title = count ? '自动学习已更新 ' + count + ' 条偏好，点击查看' : '写作与术语偏好';
    trigger.setAttribute('aria-label', count ? '偏好，自动学习已更新 ' + count + ' 条' : '偏好');
    get('prefAnnouncement').textContent = count ? trigger.title : '';
  }
  function setBusy(on) {
    saving = on;
    dialog.setAttribute('aria-busy', String(on));
    for (const el of dialog.querySelectorAll('input,button,select')) el.disabled = on;
  }
  async function change(operation, success) {
    if (saving) return;
    setBusy(true);
    message();
    try {
      const next = await postAction({ action: 'preferences', rev: getPreferences().rev, ...operation });
      accept(next);
      if (editing) finishEdit();
      message(success);
    } catch (err) {
      message(err instanceof TypeError ? '无法连接本机服务，请检查工作台是否仍在运行。' : err.message, true);
    } finally {
      toggle.checked = !!getPreferences()?.enabled;
      setBusy(false);
      schedule(100);
    }
  }
  function updateFields() {
    const term = kind.value === 'term';
    get('prefKeyLabel').textContent = term ? '原术语' : '偏好名称';
    key.placeholder = term ? '例如 reference' : '例如 回答语言、详略、解释顺序';
    get('prefValueLabel').textContent = term ? '统一写作' : '写作要求';
    value.placeholder = term ? '例如 参考文献' : '例如 先解释直觉，再给出数学定义';
    get('prefLimit').textContent = term
      ? '原术语和指定用语均限 80 字。'
      : '名称限 40 字，写作要求限 180 字。';
  }
  function startEdit(item = null) {
    if (saving) return;
    message();
    returnFocus = document.activeElement;
    editing = { item, scroll: body.scrollTop };
    scopeChosen = !!item;
    get('prefOverview').hidden = true;
    get('prefTitle').textContent = item ? '编辑偏好' : '添加偏好';
    form.hidden = false;
    kind.value = item?.kind || 'style';
    scope.value = item?.scope || 'global';
    key.value = item?.key || '';
    value.value = item?.value || '';
    updateFields();
    body.scrollTop = 0;
    (item ? value : key).focus();
  }
  function finishEdit() {
    const offset = editing.scroll;
    editing = null;
    form.hidden = true;
    form.reset();
    get('prefTitle').textContent = '写作与术语偏好';
    get('prefOverview').hidden = false;
    body.scrollTop = offset;
    if (!saving) (returnFocus?.isConnected ? returnFocus : get('prefAdd')).focus({ preventScroll: true });
    returnFocus = null;
    message();
  }
  function makeRow(p, pending = false) {
    const term = p.kind === 'term',
      row = node('div', pending ? 'prefCandidate' : 'prefItem');
    const copy = node('div', 'prefCopy'),
      labels = node('div', 'prefMeta');
    labels.append(node('span', '', p.scope === 'document' ? '本文档' : '全局'));
    const source = pending
      ? '已观察 ' + p.count + ' 次'
      : p.source === 'explicit'
        ? '明确要求'
        : p.source === 'repeated'
          ? '重复提出 ' + p.count + ' 次'
          : '手动保存';
    labels.append(node('span', '', (term ? '术语' : '写作') + ' · ' + source));
    const line = node('div', 'prefLine');
    line.append(node('strong', '', p.key), node('span', 'prefSep', term ? ' → ' : '　'), p.value);
    copy.append(labels, line);
    if (p.evidence) {
      const evidence = node('details', 'prefEvidence');
      evidence.append(node('summary', '', '查看依据'), node('blockquote', '', p.evidence));
      copy.append(evidence);
    }
    const actions = node('div', 'prefActions');
    function normal() {
      actions.replaceChildren();
      if (pending) {
        actions.append(
          btn('采纳', 'prefAdopt', () =>
            change({ op: 'put', item: { ...fields(p), id: '' } }, '已采纳这条偏好。'),
          ),
          btn('忽略', 'prefDismiss', () => change({ op: 'dismiss', item: fields(p) }, '已忽略这条习惯。')),
        );
      } else {
        actions.append(
          btn('编辑', 'prefEdit', () => startEdit(p)),
          btn('删除', 'prefRemove', () => {
            const undo = btn('取消', 'prefKeep', () => {
              normal();
              actions.querySelector('.prefRemove').focus();
            });
            actions.replaceChildren(
              undo,
              btn('确认删除', 'prefConfirm', () => change({ op: 'remove', id: p.id }, '已删除这条偏好。')),
            );
            undo.focus({ preventScroll: true });
          }),
        );
      }
    }
    normal();
    row.append(copy, actions);
    return row;
  }
  function render(p) {
    toggle.checked = p.enabled;
    get('prefState').textContent = p.enabled ? '已开启' : '已关闭';
    get('prefLearnHelp').textContent = p.enabled
      ? '明确说「以后都用中文回答」可直接保存。在本文档中重复提出 3 次的习惯也可自动保存。临时要求请注明「仅这次」。'
      : '已暂停学习，已保存的偏好仍会生效。需要临时调整时，请在当次提问中说明。';
    get('prefSavedCount').textContent = p.items.length;
    get('prefPendingCount').textContent = p.pending.length;
    get('prefPending').hidden = !p.pending.length;
    const saved = get('prefSavedList');
    saved.replaceChildren(...p.items.map((i) => makeRow(i)));
    if (!p.items.length)
      saved.append(node('div', 'prefEmpty', '还没有保存偏好。可以添加写作要求或术语对照。'));
    get('prefPendingList').replaceChildren(...p.pending.map((i) => makeRow(i, true)));
    if (saving) setBusy(true);
  }
  function sync() {
    const p = getPreferences();
    trigger.hidden = !online || !p;
    if (trigger.hidden || p.rev === previous?.rev) return;
    const learned = p.items.filter(
      (i) =>
        i.source !== 'manual' &&
        previous &&
        !previous.items.some((old) => identity(i) === identity(old) && fingerprint(old) === fingerprint(i)),
    );
    previous = p;
    if (!dialog.open) {
      unread = new Set(
        [...unread].filter((id) => p.items.some((i) => identity(i) === id && i.source !== 'manual')),
      );
      learned.forEach((i) => unread.add(identity(i)));
      badge();
      return;
    }
    render(p);
    if (learned.length && !saving) message('自动学习已更新 ' + learned.length + ' 条偏好。');
  }
  function close() {
    if (saving) return;
    if (editing) {
      finishEdit();
      return;
    }
    dialog.close();
  }
  trigger.onclick = () => {
    if (!online || !getPreferences() || dialog.open) return;
    render(getPreferences());
    message(unread.size ? '自动学习已更新 ' + unread.size + ' 条偏好。' : '');
    unread.clear();
    badge();
    dialog.showModal();
    body.scrollTop = 0;
  };
  dialog.addEventListener('keydown', (e) => e.stopPropagation());
  dialog.oncancel = (e) => {
    e.preventDefault();
    close();
  };
  get('prefClose').onclick = close;
  get('prefAdd').onclick = () => startEdit();
  get('prefCancel').onclick = finishEdit;
  toggle.onchange = () =>
    change(
      { op: 'toggle', enabled: toggle.checked },
      toggle.checked ? '已开启自动学习。' : '已暂停自动学习。',
    );
  scope.onchange = () => {
    scopeChosen = true;
  };
  kind.onchange = () => {
    if (!scopeChosen) scope.value = kind.value === 'term' ? 'document' : 'global';
    updateFields();
  };
  form.onsubmit = (e) => {
    e.preventDefault();
    if (saving || !editing) return;
    const old = editing.item;
    const item = {
      id: old?.id || '',
      kind: kind.value,
      scope: scope.value,
      key: key.value.trim(),
      value: value.value.trim(),
    };
    if (!item.key || !item.value) {
      message('请填写名称和内容。', true);
      return;
    }
    const term = item.kind === 'term';
    if (len(item.key) > (term ? 80 : 40) || len(item.value) > (term ? 80 : 180)) {
      message(get('prefLimit').textContent, true);
      return;
    }
    if (old && !getPreferences().items.some((i) => i.id === old.id && fingerprint(i) === fingerprint(old))) {
      message('这条偏好已更改。请保留需要的文字，取消后重新编辑。', true);
      return;
    }
    change({ op: 'put', item }, '已保存，将用于下一次提问或修订。');
  };
  return sync;
}
