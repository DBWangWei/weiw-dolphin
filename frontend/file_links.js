'use strict';

// The server resolves native actions from a stored receipt index. Never send
// a path, shell fragment, or the text of a model-created link for execution.
function createFileLinks({node, button, post, notice}) {
  let menu, trigger, origin;

  function close(restore=false) {
    if (!menu) return;
    menu.remove();
    menu = null;
    trigger.setAttribute('aria-expanded','false');
    if (restore) trigger.focus({preventScroll:true});
    trigger = null;
  }

  document.addEventListener('pointerdown',e => {
    if (menu && !menu.contains(e.target) && !trigger.contains(e.target)) close();
  },true);
  document.addEventListener('focusin',e => {
    if (menu && !menu.contains(e.target) && !trigger.contains(e.target)) close();
  });
  // A pending scrollIntoView event can arrive after the menu opens, e.g.
  // on a narrow screen. Close only if its anchor actually moved.
  function repositioned() {
    if (!menu) return;
    const rect = trigger.getBoundingClientRect();
    if (origin.left !== rect.left || origin.top !== rect.top ||
        origin.width !== innerWidth || origin.height !== innerHeight) close();
  }
  document.addEventListener('scroll',repositioned,true);
  window.addEventListener('resize',repositioned);

  function popup(anchor, items, event) {
    const toggle = trigger === anchor;
    close();
    if (toggle && !event) return;
    trigger = anchor;
    trigger.setAttribute('aria-expanded','true');
    menu = node('div','file-menu');
    menu.setAttribute('role','menu');
    menu.setAttribute('aria-label','共享文件操作');
    const options = items.map(([label, fn]) => {
      const item = button(label,'',() => { close(true); fn(); });
      item.setAttribute('role','menuitem');
      item.tabIndex = -1;
      menu.append(item);
      return item;
    });
    menu.onkeydown = e => {
      const i = options.indexOf(document.activeElement), n = options.length;
      if (e.key==='Escape' || e.key==='Tab') {
        close(true);
        if (e.key==='Escape') { e.preventDefault(); e.stopPropagation(); }
      } else {
        const index = ({ArrowDown:(i+1)%n, ArrowUp:(i+n-1)%n, Home:0, End:n-1})[e.key];
        if (typeof index === 'number') { e.preventDefault(); options[index].focus(); }
      }
    };
    document.body.append(menu);
    const rect = anchor.getBoundingClientRect();
    origin = {left:rect.left, top:rect.top, width:innerWidth, height:innerHeight};
    const mouse = event && (event.clientX || event.clientY);
    const x = mouse ? event.clientX : rect.left;
    const y = mouse ? event.clientY : rect.bottom + 3;
    menu.style.left = Math.max(6,Math.min(x,innerWidth-menu.offsetWidth-6)) + 'px';
    menu.style.top = Math.max(6,Math.min(y,innerHeight-menu.offsetHeight-6)) + 'px';
    options[0].focus({preventScroll:true});
  }

  function append(article, job, opened) {
    (job.sharedWrites || []).forEach((write,index) => {
      const {fullPath,directory,platform} = write;
      const windows = platform==='win32';
      const quote = text => "'" + (windows ? text.replace(/['\u2018-\u201b]/g,"$&$&") :
        text.replaceAll("'", "'\\''")) + "'";
      const receipt = node('div', 'result shared-receipt');
      const line = node('div','file-line');
      const heading = (write.created ? '已创建' : '已更新') + '共享文件 · ' +
        write.bytes.toLocaleString() + ' 字节';
      const status = node('span','file-status');
      status.setAttribute('role','status');
      const link = node('a','file-link',fullPath);
      link.href = '#';
      link.dir = 'ltr';
      link.title = '使用系统默认应用打开，右键查看文件操作';
      const run = async (operation, extras={}) => {
        try {
          await post({action:'sharedFile',operation,job:job.id,documentId:job.documentId,
            index,opened,...extras});
        } catch(e) { notice(e.message); }
      };
      let timer;
      async function copy(operation,text) {
        let copied = false;
        try {
          await navigator.clipboard.writeText(text);
          copied = true;
        } catch {
          const field = node('input','file-copy');
          field.value = text;
          field.readOnly = true;
          field.setAttribute('aria-label','手动复制路径');
          field.onblur = () => field.remove();
          receipt.append(field);
          field.focus();
          field.select();
          try { copied = document.execCommand('copy'); } catch { /* manual fallback */ }
          if (copied) field.remove();
        }
        status.textContent = copied ? '已复制' : '请手动复制';
        clearTimeout(timer);
        timer = setTimeout(() => { status.textContent = ''; },2400);
        await run(operation,{copied});
      }
      const reveal = windows ? '在资源管理器中显示' :
        platform==='darwin' ? '在 Finder 中显示' : '打开所在文件夹';
      const items = [
        ['用默认应用打开',() => run('open_file')],
        ['用文本编辑器打开',() => run('edit_file')],
        [reveal,() => run('reveal_file')],
        ['复制完整路径',() => copy('copy_path',fullPath)],
        ['复制终端文件路径',() => copy('copy_shell_path',quote(fullPath))],
        ['复制终端目录路径',() => copy('copy_shell_dir',quote(directory))],
        [windows ? '复制 PowerShell 切换目录命令' : '复制 cd 命令',
         () => copy('copy_cd',(windows ? 'Set-Location -LiteralPath ' : 'cd ') + quote(directory))],
      ];
      const more = button('•••','file-more',() => popup(more,items));
      more.setAttribute('aria-label','更多文件操作');
      more.title = '更多文件操作';
      for (const el of [link,more]) {
        el.setAttribute('aria-haspopup','menu');
        el.setAttribute('aria-expanded','false');
        el.oncontextmenu = e => { e.preventDefault(); popup(el,items,e); };
        el.onkeydown = e => {
          if (e.key==='ContextMenu' || (e.shiftKey && e.key==='F10') || e.key==='ArrowDown') {
            e.preventDefault();
            popup(el,items);
          }
        };
      }
      link.onclick = e => { e.preventDefault(); run('open_file'); };
      line.append(heading,status,more);
      receipt.append(line,link);
      article.append(receipt);
    });
  }
  return {append};
}
