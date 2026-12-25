'use strict';

// Agent options and log pages belong to one open file, even in the shared chat.
function createAgentPanel({ $, doc, tab, post, notice, token }) {
  const settings = $('agentSettingsDialog');
  const fields = {session:'agentSession', python:'agentPython', bash:'agentBash', autoMarks:'agentAuto'};
  const modes = cfg => [
    cfg.session ? '持续会话' : '独立会话',
    [cfg.python && 'Python', cfg.bash && 'Bash'].filter(Boolean).join('+') || '工具关闭',
    cfg.autoMarks && '自动批注'
  ].filter(Boolean).join(' · ');
  let editing;

  function checkSettings() {
    const cfg = doc(editing.id)?.agent;
    if (!cfg) return;
    const stale = cfg.revision !== editing.revision && !editing.saving;
    const blocked = editing.saving || cfg.busy || stale;
    for (const [key, id] of Object.entries(fields)) {
      const unavailable = !cfg.backend && (key === 'python' || key === 'bash');
      $(id).disabled = blocked || (unavailable && !cfg[key]);
    }
    const reset = editing.reset || !$('agentSession').checked;
    $('agentSessionState').textContent = cfg.connected ?
      (reset ? '保存后不再接续旧会话。已有记录会保留。' : '已连接本文件的 Codex 会话。') :
      ($('agentSession').checked ? '下次发送时创建新会话。' : '每次请求独立运行。');
    $('agentReset').disabled = blocked || !cfg.connected || !$('agentSession').checked;
    $('agentReset').textContent = editing.reset ? '取消重置' : '重置会话';
    $('agentReset').setAttribute('aria-pressed', String(editing.reset));
    $('agentBackend').textContent = cfg.backend || '本机隔离环境不可用';
    $('agentSave').disabled = blocked;
    $('agentSave').textContent = editing.saving ? '保存中…' : '保存设置';
    settings.querySelector('[data-close]').textContent = editing.saving ? '关闭' : '取消';
    const msg = stale ? '设置已在其他窗口更新，请关闭后重试。' :
      cfg.busy ? '当前文件有任务正在处理，结束后可修改设置。' : editing.error;
    $('agentSettingsStatus').textContent = msg;
    $('agentSettingsStatus').hidden = !msg;
  }
  $('agentSettings').onclick = () => {
    const d = doc();
    editing = { id:d.documentId, opened:d.opened, revision:d.agent.revision, reset:false, error:'' };
    $('agentSettingsName').textContent = '仅对当前文件生效 · ' + d.name;
    for (const [key, id] of Object.entries(fields)) $(id).checked = d.agent[key];
    checkSettings();
    settings.showModal();
  };
  $('agentSession').onchange = checkSettings;
  $('agentReset').onclick = () => {
    editing.reset = !editing.reset;
    checkSettings();
  };
  $('agentSave').onclick = async () => {
    const here = editing;
    const body = {action:'agentSettings', documentId:here.id, opened:here.opened,
      revision:here.revision, reset:here.reset};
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
  function sync() {
    const d = doc(), cfg = d?.agent;
    const disabled = !d || !!tab()?.closing;
    $('agentSettings').disabled = disabled || !cfg;
    $('agentLog').disabled = disabled;
    $('agentSummary').textContent = !cfg ? '未打开文件' :
      tab()?.view === 'original' ? '原件对照 · 独立会话 · 工具关闭' :
      !cfg.backend && (cfg.python || cfg.bash) ? '工具不可用，请检查设置' : modes(cfg);
    $('agentSummary').title = $('agentSummary').textContent;
    for (const key of ['agentSettings','agentSummary']) {
      $(key).classList.toggle('enabled', !!cfg && Object.keys(fields).some(k => cfg[k]));
    }
    if (settings.open) {
      if (doc(editing.id)?.opened !== editing.opened) settings.close();
      else checkSettings();
    }
    journal.sync();
  }
  return { sync, openLog:journal.openLog };
}
