'use strict';

// Agent options and log pages belong to one open file, even in the shared chat.
function createAgentPanel({ $, doc, tab, post, notice, token }) {
  const settings = $('agentSettingsDialog'), warning = $('agentNetworkDialog');
  const network = {
    pythonNetwork:{program:'python', label:'Python 使用 requests'},
    bashNetwork:{program:'bash', label:'Bash 使用 curl'}
  };
  const fields = {session:'agentSession', python:'agentPython', bash:'agentBash', autoMarks:'agentAuto',
    shared:'agentShared', web:'agentWeb', pythonNetwork:'agentPythonNetwork', bashNetwork:'agentBashNetwork'};
  const modes = cfg => [
    cfg.session ? '持续会话' : '独立会话',
    cfg.shared && '共享文件夹', cfg.web && '联网',
    [cfg.python && (cfg.pythonNetwork ? 'Python (requests)' : 'Python'),
      cfg.bash && (cfg.bashNetwork ? 'Bash (curl)' : 'Bash')].filter(Boolean).join('+') ||
      (!cfg.shared && !cfg.web && '工具关闭'),
    cfg.autoMarks && '自动批注'
  ].filter(Boolean).join(' · ');
  let editing;

  function checkSettings() {
    const cfg = doc(editing.id)?.agent;
    if (!cfg) return;
    const stale = cfg.revision !== editing.revision && !editing.saving;
    const blocked = editing.saving || editing.picking || cfg.busy || stale;
    const shared = $('agentShared').checked, web = $('agentWeb').checked;
    const sharingOnline = shared && (web || Object.keys(network).some(k => $(fields[k]).checked));
    const accessChanged = shared !== cfg.shared || web !== cfg.web || (shared && editing.path !== cfg.sharedPath) ||
      Object.keys(network).some(k => $(fields[k]).checked !== !!cfg[k]);
    const newSession = cfg.connected && $('agentSession').checked && accessChanged;
    $('agentSharedFolder').hidden = !shared;
    const path = $('agentSharedPath');
    if (path.textContent !== editing.path) path.textContent = editing.path;
    $('agentPickShared').disabled = blocked;
    $('agentRevealShared').hidden = !cfg.shared || cfg.sharedPath !== editing.path;
    $('agentRevealShared').disabled = editing.saving || editing.picking || stale;
    $('agentPickShared').textContent = editing.picking ? '选择中…' : '选择文件夹…';
    $('agentDefaultShared').disabled = blocked || editing.path === cfg.defaultSharedPath;
    $('agentCombinedWarning').hidden = !sharingOnline;
    $('agentSessionWarning').hidden = !newSession;
    $('agentAccessWarnings').hidden = !sharingOnline && !newSession;
    for (const [key, id] of Object.entries(fields)) {
      const unavailable = !cfg.backend && (key === 'python' || key === 'bash');
      const program = network[key]?.program;
      $(id).disabled = blocked || (unavailable && !cfg[key]) ||
        !!(program && (!$(fields[program]).checked || (!cfg.backend && !cfg[key])));
    }
    const reset = newSession || editing.reset || !$('agentSession').checked;
    $('agentSessionState').textContent = cfg.connected ?
      (reset ? '保存后不再接续旧会话。已有记录会保留。' : '已连接本文件的 Codex 会话。') :
      ($('agentSession').checked ? '下次发送时创建新会话。' : '每次请求独立运行。');
    $('agentReset').disabled = blocked || newSession || !cfg.connected || !$('agentSession').checked;
    $('agentReset').textContent = editing.reset ? '取消重置' : '重置会话';
    $('agentReset').setAttribute('aria-pressed', String(editing.reset));
    $('agentBackend').textContent = cfg.backend || '本机隔离环境不可用';
    $('agentNetworkConfirm').disabled = blocked;
    $('agentSave').disabled = blocked || warning.open;
    $('agentSave').textContent = editing.saving ? '保存中…' : '保存设置';
    settings.querySelector('[data-close]').textContent = editing.saving ? '关闭' : '取消';
    const msg = stale ? '设置已在其他窗口更新，请关闭后重试。' :
      cfg.busy ? '当前文件有任务正在处理，结束后可修改设置。' : editing.error;
    $('agentSettingsStatus').textContent = msg;
    $('agentSettingsStatus').hidden = !msg;
  }
  $('agentSettings').onclick = () => {
    const d = doc();
    editing = { id:d.documentId, opened:d.opened, revision:d.agent.revision, path:d.agent.sharedPath, confirmed:new Set(), reset:false, error:'' };
    $('agentSettingsName').textContent = '仅对当前文件生效 · ' + d.name;
    for (const [key, id] of Object.entries(fields)) $(id).checked = d.agent[key];
    checkSettings();
    settings.showModal();
    settings.scrollTop = 0;
  };
  for (const key of ['session','shared','web']) $(fields[key]).onchange = checkSettings;
  // A pending permission belongs to this edit only. Disabling the interpreter
  // revokes its network switch, and re-enabling either always requires consent.
  for (const [key, {program,label}] of Object.entries(network)) {
    const control = $(fields[key]);
    $(fields[program]).onchange = () => {
      if (!$(fields[program]).checked) {
        control.checked = false;
        editing.confirmed.delete(key);
      }
      checkSettings();
    };
    control.onchange = () => {
      editing.confirmed.delete(key);
      if (control.checked) {
        editing.pendingNetwork = key;
        $('agentNetworkTitle').textContent = '允许 ' + label + ' 联网？';
        warning.showModal();
      }
      checkSettings();
    };
  }
  function decideNetwork(accept) {
    const key = editing.pendingNetwork;
    if (!key) return;
    if (accept && !$('agentNetworkConfirm').disabled) editing.confirmed.add(key);
    else $(fields[key]).checked = false;
    editing.pendingNetwork = null;
    warning.close();
    checkSettings();
  }
  $('agentNetworkCancel').onclick = () => decideNetwork(false);
  $('agentNetworkConfirm').onclick = () => decideNetwork(true);
  warning.oncancel = e => { e.preventDefault(); decideNetwork(false); };
  $('agentPickShared').onclick = async () => {
    const here = editing;
    here.picking = true;
    here.error = '';
    checkSettings();
    try {
      const result = await post({action:'pickShared', documentId:here.id, opened:here.opened});
      if (result.pickedSharedPath) here.path = result.pickedSharedPath;
    } catch (err) {
      here.error = err.message;
    } finally {
      here.picking = false;
      if (editing === here && settings.open) checkSettings();
    }
  };
  $('agentDefaultShared').onclick = () => {
    editing.path = doc(editing.id).agent.defaultSharedPath;
    editing.error = '';
    checkSettings();
  };
  $('agentRevealShared').onclick = async () => {
    const here = editing;
    here.error = '';
    try {
      await post({action:'revealShared', documentId:here.id, opened:here.opened, sharedPath:here.path});
    } catch (err) { here.error = err.message; }
    if (editing === here && settings.open) checkSettings();
  };
  $('agentCopyShared').onclick = () => journal.copyText(
    $('agentCopyShared'),editing.path,() => $('agentSharedPath')
  );
  $('agentReset').onclick = () => {
    editing.reset = !editing.reset;
    checkSettings();
  };
  $('agentSave').onclick = async () => {
    const here = editing;
    const body = {action:'agentSettings', documentId:here.id, opened:here.opened,
      revision:here.revision, reset:here.reset, sharedPath:here.path, networkConfirmed:[...here.confirmed]};
    for (const [key, id] of Object.entries(fields)) body[key] = $(id).checked;
    here.saving = true;
    checkSettings();
    try {
      await post(body);
      if (editing === here) settings.close();
    } catch (err) {
      here.saving = false;
      here.error = err.message;
      if (editing === here) checkSettings();
    }
  };

  const journal = createAgentLog({ $, doc, notice, token, modes });
  // Usage comes from recorded events. Merely granting a capability must not
  // look like a request has already gone out.
  function showUsage(container, used = [], job = '', docId) {
    const signature = used.join(',');
    if (container.dataset.used === signature) return;
    container.dataset.used = signature;
    container.replaceChildren();
    if (!job) {
      const caption = document.createElement('small');
      caption.textContent = '本文件';
      container.append(caption);
    }
    function badge(filter, label) {
      const button = document.createElement('button');
      button.dataset.network = filter;
      button.textContent = label;
      button.title = label + ' · 查看' + (job ? '本次任务' : '本文件') + '的联网日志';
      button.setAttribute('aria-label',button.title);
      button.onclick = () => journal.openLog(job,docId ?? doc()?.documentId,false,filter);
      container.append(button);
    }
    const programs = [used.includes('python') && 'Python',used.includes('bash') && 'Bash'].filter(Boolean);
    if (programs.length) badge('network', programs.join(' / ') + ' 已联网');
    if (used.includes('web')) badge('web','已用网页搜索');
    container.hidden = !container.querySelector('button');
  }
  function sync() {
    const d = doc(), cfg = d?.agent;
    const disabled = !d || !!tab()?.closing;
    $('agentSettings').disabled = disabled || !cfg;
    $('agentLog').disabled = disabled;
    showUsage($('agentUsage'), cfg?.networkUsed);
    $('agentSummary').textContent = !cfg ? '未打开文件' :
      tab()?.view === 'original' ? '原件对照 · 独立会话 · 工具关闭' :
      !cfg.backend && (cfg.python || cfg.bash) ? '工具不可用，请检查设置' : modes(cfg);
    $('agentSummary').title = $('agentSummary').textContent;
    for (const key of ['agentSettings','agentSummary']) {
      $(key).classList.toggle('enabled', !!cfg && Object.keys(fields).some(k => cfg[k]));
    }
    if (settings.open) {
      if (doc(editing.id)?.opened !== editing.opened) {
        if (warning.open) warning.close();
        settings.close();
      } else checkSettings();
    }
    journal.sync();
  }
  return { sync, showUsage, openLog:journal.openLog };
}
