'use strict';

// Agent options and log pages belong to one open file, even in the shared chat.
function createAgentPanel({ $, doc, tab, post, notice, token }) {
  const settings = $('agentSettingsDialog'), journal = $('agentLogDialog');
  const fields = {session:'agentSession', python:'agentPython', bash:'agentBash', autoMarks:'agentAuto'};
  const modes = cfg => [
    cfg.session ? '持续会话' : '独立会话',
    [cfg.python && 'Python', cfg.bash && 'Bash'].filter(Boolean).join('+') || '工具关闭',
    cfg.autoMarks && '自动批注'
  ].filter(Boolean).join(' · ');
  let editing, log;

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

  const labels = {
    queued:'已排队', started:'开始处理', request:'发送请求', response:'模型回复',
    tool:'运行工具', output:'工具输出', session:'会话设置', usage:'用量', info:'运行信息',
    error:'失败', done:'已完成', adopted:'已采用', discarded:'已放弃', interrupted:'已中断',
    preview:'等待确认', 'cli.start':'启动 Codex', 'cli.thread':'会话', 'cli.turn':'模型运行',
    'cli.usage':'模型用量', 'cli.error':'调用失败', 'cli.done':'调用结束'
  };
  const fieldNames = {
    prompt:'完整提示词', instruction:'用户指令', answer:'答复', tool:'模型请求的工具',
    code:'代码', stdout:'标准输出', stderr:'错误输出', status:'退出码', turn:'调用轮次',
    name:'工具名称', version:'文件版本', suggestion:'动作建议', message:'消息',
    edits:'修订结果', canvasAction:'画布动作', signals:'偏好信号'
  };
  const typeOf = kind => ['request','response'].includes(kind) ? 'model' :
    ['tool','output'].includes(kind) ? 'tool' :
    ['error','interrupted','cli.error'].includes(kind) ? 'error' : 'state';
  const elem = (tag, text) => {
    const el = document.createElement(tag);
    el.textContent = text;
    return el;
  };
  const format = data => typeof data === 'string' ? data : JSON.stringify(data, null, 2);
  function summaryOf({kind,data}) {
    if (typeof data !== 'object' || !data) return String(data);
    if (kind === 'session' && 'session' in data) return modes(data);
    if (kind === 'started') return '文件版本 v' + data.version;
    if (kind === 'discarded') return '未采用修改';
    if (kind === 'adopted' && data.added != null) return (data.automatic ? '自动' : '') + '新增 ' + data.added + ' 条批注';
    if (kind === 'cli.start') return data.persistent ? '持续会话' : '独立会话';
    if (kind === 'cli.thread') return data.resumed ? '已接续上次会话' : '已创建新会话';
    if (kind === 'cli.turn') return '正在等待模型回复';
    if (kind === 'cli.usage') return '输入 ' + (data.input_tokens ?? '—') +
      ' · 输出 ' + (data.output_tokens ?? '—') + ' tokens';
    if (kind === 'cli.done') return '耗时 ' + (data.elapsed_ms / 1000).toFixed(1) + ' 秒';
    if (kind === 'tool') return data.name + ' · ' + data.code;
    if (kind === 'output' && 'status' in data) {
      return '退出码 ' + data.status + ' · ' + (data.stderr || data.stdout || '无输出');
    }
    if (kind === 'request' && typeof data.prompt === 'string') {
      // A second tool turn may have observations after the original request.
      for (const line of data.prompt.split('\n').reverse()) {
        if (!line.startsWith('{"instruction":')) continue;
        try { return String(JSON.parse(line).instruction); } catch { /* Plain text. */ }
      }
    }
    return String(data.instruction || data.answer || data.message || data.error || data.code ||
      data.stdout || data.stderr || data.prompt || JSON.stringify(data));
  }
  function expand(entry, details) {
    const {job,seq,time,data} = entry;
    const panel = document.createElement('section');
    const meta = document.createElement('div');
    meta.className = 'agent-log-meta';
    meta.append(elem('span', '#' + seq + ' · ' + new Date(time).toLocaleString('zh-CN') +
      (job ? ' · 任务 ' + job : '')));
    if (job && !log.job) {
      const filter = elem('button','仅看此任务');
      filter.onclick = () => openLog(job, log.id);
      meta.append(filter);
    }
    const copy = elem('button', '复制内容');
    copy.onclick = async () => {
      try {
        await navigator.clipboard.writeText(format(data));
        copy.textContent = '已复制';
      } catch {
        copy.textContent = '请手动复制';
      }
    };
    meta.append(copy);
    panel.append(meta);
    // Show text and code as-is, without JSON escape sequences. Never treat a
    // model reply, document fragment or shell output as executable markup.
    const values = typeof data === 'object' && data ? Object.entries(data) : [];
    if (!values.length) values.push(['',data]);
    for (const [key, value] of values) {
      if (key) panel.append(elem('strong',Object.hasOwn(fieldNames,key) ? fieldNames[key] + ' · ' + key : key));
      const line = elem('pre', format(value));
      line.tabIndex = 0;
      panel.append(line);
    }
    details.append(panel);
  }

  const list = $('agentLogEvents'), scroll = $('agentLogScroll'), more = $('agentLogMore');
  const search = $('agentLogSearch'), type = $('agentLogType');
  const stamp = new Intl.DateTimeFormat('zh-CN', {month:'2-digit',day:'2-digit',
    hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false});
  function row(entry) {
    const {kind, time, seq} = entry;
    const details = document.createElement('details'), header = document.createElement('summary');
    details.dataset.seq = String(seq);
    details.dataset.type = typeOf(kind);
    const clock = elem('time', stamp.format(new Date(time)));
    clock.dateTime = time;
    header.append(clock,elem('b',labels[kind] || kind),elem('span',summaryOf(entry).slice(0,260)));
    details.append(header);
    details.ontoggle = () => {
      if (details.open && details.childElementCount === 1 && details.isConnected) expand(entry,details);
    };
    return details;
  }
  function filterRows() {
    if (!log) return;
    const q = search.value.trim().toLowerCase();
    let count = 0;
    for (const {details, entry} of log.rows) {
      details.hidden = !!((type.value && details.dataset.type !== type.value) ||
        (q && !(details.firstChild.textContent + ' ' + entry.job + ' ' + format(entry.data)).toLowerCase().includes(q)));
      if (!details.hidden) count++;
    }
    $('agentLogCount').textContent = (log.job ? '当前任务' : '当前文件') + ' · ' + count +
      (count !== log.rows.length ? ' / ' + log.rows.length : '') + ' 条 · 最新在前';
    $('agentLogEmpty').hidden = count > 0 || !log.loaded;
    $('agentLogEmpty').textContent = log.rows.length ?
      '已加载的记录中没有匹配项。' : '暂无交互记录。发送请求后，日志会自动更新。';
  }
  function insert(events, newer) {
    const fragment = document.createDocumentFragment();
    for (const entry of events.sort((a,b) => b.seq-a.seq)) {
      const details = row(entry);
      log.rows.push({details,entry});
      fragment.append(details);
    }
    const height = scroll.scrollHeight, previous = scroll.scrollTop;
    if (newer) list.prepend(fragment);
    else list.append(fragment);
    filterRows();
    if (newer && previous > 0) scroll.scrollTop = previous + scroll.scrollHeight - height;
  }
  async function load(older = false) {
    const here = log;
    if (!here || here.fetching) return;
    here.fetching = true;
    clearTimeout(here.timer);
    const query = new URLSearchParams({documentId:here.id});
    if (here.job) query.set('job',here.job);
    const newer = here.loaded && !older;
    if (older) query.set('before', list.lastElementChild.dataset.seq);
    if (newer) query.set('after', list.firstElementChild?.dataset.seq || '0');
    more.disabled = true;
    let delay = 2000, retryOlder = false;
    here.abort = new AbortController();
    const timeout = setTimeout(() => here.abort.abort(), 12000);
    const sync = $('agentLogSync');
    try {
      const res = await fetch('/agent-log?' + query, {signal:here.abort.signal,
        cache:'no-store', headers:{'X-Reader':token}});
      if (!res.ok) throw new Error();
      const {events, more:hasMore} = await res.json();
      if (here !== log) return;
      here.loaded = true;
      if (!newer) more.hidden = !hasMore;
      if (newer && hasMore) delay = 0;
      if (!newer || events.length) insert(events, newer);
      sync.textContent = '自动更新 · ' + new Date().toLocaleTimeString('zh-CN',{hour12:false});
      sync.classList.remove('error');
    } catch {
      if (here !== log) return;
      sync.textContent = '读取失败，正在重试';
      sync.classList.add('error');
      retryOlder = older;
      delay = 4000;
    } finally {
      clearTimeout(timeout);
      if (here === log) {
        here.fetching = false;
        more.disabled = false;
        here.timer = setTimeout(() => load(retryOlder), delay);
      }
    }
  }
  function stopLog() {
    if (!log) return;
    clearTimeout(log.timer);
    log.abort.abort();
    log = null;
    list.replaceChildren();
  }
  function openLog(job = '', id = doc()?.documentId) {
    const d = doc(id);
    if (!d) return notice('请先打开对应的文件。');
    stopLog();
    log = {id, opened:d.opened, job, rows:[]};
    $('agentLogName').textContent = $('agentLogName').title = d.name;
    $('agentLogSync').textContent = '读取中…';
    $('agentLogSync').classList.remove('error');
    $('agentLogAll').hidden = !job;
    more.hidden = true;
    type.value = search.value = '';
    filterRows();
    if (!journal.open) journal.showModal();
    scroll.scrollTop = 0;
    load();
  }
  $('agentLog').onclick = () => openLog();
  $('agentLogAll').onclick = () => openLog('', log.id);
  search.oninput = type.onchange = () => { filterRows(); scroll.scrollTop = 0; };
  more.onclick = () => load(true);
  journal.onclose = () => { if (!journal.open) stopLog(); };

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
    if (journal.open && doc(log.id)?.opened !== log.opened) journal.close();
  }
  return { sync, openLog };
}
