// A media selection is a time interval, independent of the moving playhead.
function mediaTime(ms) {
  const pad = n => String(n).padStart(2,'0');
  const h = Math.floor(ms/3600000);
  return (h ? h + ':' : '') + pad(Math.floor(ms/60000)%60) + ':' + pad(Math.floor(ms/1000)%60)
    + (ms%1000 ? '.' + String(ms%1000).padStart(3,'0') : '');
}

/** @returns {import('./canvas').MediaPlayerCanvas} */
function createMediaPlayerCanvas(host) {
  const {node,button} = host, t = host.tab(), d = host.doc();
  const {documentId,version,opened} = d;
  const ref = Object.freeze({documentId,version,opened,adapter:d.format});
  const state = t.media ??= {note:'',color:'yellow',editing:null,start:'',end:'',busy:false};
  const root = host.$('mediaTemplate').content.firstElementChild.cloneNode(true);
  host.root.append(root);
  const get = selector => root.querySelector(selector);
  const player = document.createElement(d.format);
  player.controls = true;
  player.preload = 'metadata';
  player.playsInline = true;
  player.setAttribute('aria-label',d.name);
  get('.media-stage').append(player);
  get('.media-type').textContent = d.format === 'audio' ? '音频' : '视频';
  get('.media-title strong').textContent = d.name;
  const start = get('#mediaStart'), end = get('#mediaEnd'), input = get('#mediaNote');
  const save = get('#mediaSave'), palette = get('#mediaColor');
  const track = get('.media-track'), region = get('.media-region');
  const error = get('.media-error');
  let disposed = false, listener, pendingLocation, lastRevision, stopAt, timer;
  let duration = 0, drag = null;
  const now = () => Math.min(duration,Math.round(player.currentTime * 1000));
  const label = r => mediaTime(r.startMs) + ' – ' + mediaTime(r.endMs);
  const location = timeMs => ({ ref, anchor:{timeMs}, label:mediaTime(timeMs) });
  function current() {
    if (disposed || host.tab() !== t || t.closing || host.doc()?.opened !== opened)
      throw new Error('播放器已切换或关闭。');
    return host.doc();
  }
  function ready() {
    current();
    if (!duration || player.error) throw new Error('媒体尚未就绪。');
  }
  function report(message='') {
    error.hidden = !message;
    error.textContent = message;
  }
  async function run(action) {
    try { report(); await action(); }
    catch (e) { if (!disposed) report(e.message); }
  }
  const valid = (a,b) => Number.isSafeInteger(a) && Number.isSafeInteger(b) && a>=0 && a<b && b<=duration;
  function ms(sec) {
    if (!Number.isFinite(sec) || sec<0) throw new Error('请输入有效的秒数。');
    return Math.round(sec*1000);
  }
  function cancelPreview() {
    clearTimeout(timer);
    stopAt = null;
  }
  function seek(seconds) {
    ready();
    const pos = ms(seconds);
    if (pos > duration) throw new Error('跳转位置超出媒体时长。');
    cancelPreview();
    player.currentTime = pos/1000;
    tick();
  }
  function reveal(loc) {
    current();
    if (loc?.ref?.documentId!==documentId || loc.ref.opened!==opened || loc.ref.version!==version || loc.ref.adapter!==d.format ||
        !Number.isSafeInteger(loc.anchor?.timeMs) || loc.anchor.timeMs<0) return false;
    if (!duration) { pendingLocation = loc; return true; }
    if (loc.anchor.timeMs > duration) return false;
    seek(loc.anchor.timeMs/1000);
    return true;
  }
  function play() {
    // Preserve the click gesture when adoption has just remounted this tab.
    current();
    cancelPreview();
    return player.play();
  }
  function pause() { current(); cancelPreview(); player.pause(); }
  function checkEnd() {
    clearTimeout(timer);
    if (disposed || t.closing || stopAt == null || player.paused) return;
    if (now() >= stopAt) {
      const at = stopAt;
      pause();
      player.currentTime = at/1000;
    } else timer = setTimeout(checkEnd,Math.max(10,(stopAt-now())/player.playbackRate));
  }
  async function playSelection() {
    const r = getRange();
    if (!r) throw new Error('请先选取时间段。');
    seek(r.startMs/1000);
    stopAt = r.endMs;
    await player.play();
    if (!disposed) checkEnd();
  }
  function tick() {
    if (!duration || disposed) return;
    const pos = now();
    get('.media-title time').textContent = mediaTime(pos) + ' / ' + mediaTime(duration);
    get('.media-cursor').style.left = (pos/duration*100) + '%';
  }
  const bounds = r => ({startMs:r.startMs,endMs:r.endMs});
  function getRange() {
    current();
    const r = t.quote?.range;
    return r?.kind === 'timeRange' ? r : null;
  }
  function selectTime(from,to) {
    ready();
    const a = ms(from), b = ms(to);
    if (!valid(a,b)) throw new Error('请核对起止秒数。终点须晚于起点，且不能超过文件时长。');
    const anchor = Object.freeze({startMs:a,endMs:b});
    const range = Object.freeze({kind:'timeRange',ref,opened,anchor,...anchor});
    start.value = state.start = String(a/1000);
    end.value = state.end = String(b/1000);
    const text = '时间段 ' + label(range);
    listener?.({ref,format:'text',text,range,location:{...location(a),label:'定位选段'}});
    return range;
  }
  function clearSelection() {
    current();
    cancelPreview();
    if (getRange()) t.quote = null;
    start.value = state.start = '';
    end.value = state.end = '';
    host.controls();
  }
  function stateForAgent() {
    ready();
    return {positionMs:now(),durationMs:duration,paused:player.paused};
  }
  function paint(part,r) {
    part.hidden = !r || !duration;
    if (!part.hidden) {
      part.style.left = (r.startMs/duration*100)+'%';
      part.style.width = ((r.endMs-r.startMs)/duration*100)+'%';
    }
  }
  const at = e => {
    const rect = track.getBoundingClientRect();
    return Math.round(duration*Math.max(0, Math.min(1,(e.clientX-rect.left)/rect.width)));
  };
  track.onpointerdown = e => {
    if (e.button!==0 || !duration || !e.isPrimary) return;
    drag = {x:e.clientX,ms:at(e),id:e.pointerId};
    track.setPointerCapture(e.pointerId);
  };
  const dragged = e => ({startMs:Math.min(drag.ms,at(e)),endMs:Math.max(drag.ms,at(e))});
  track.onpointermove = e => {
    if (drag?.id === e.pointerId) paint(region,dragged(e));
  };
  track.onpointerup = e => {
    if (drag?.id !== e.pointerId) return;
    const r = dragged(e), clicked = Math.abs(drag.x-e.clientX)<3;
    drag = null;
    if (clicked || r.startMs===r.endMs) seek(at(e)/1000);
    else selectTime(r.startMs/1000,r.endMs/1000);
    sync();
  };
  track.onlostpointercapture = () => { drag=null; if (!disposed) sync(); };
  start.value = state.start;
  end.value = state.end;
  function updateFields() {
    state.start=start.value;
    state.end=end.value;
    if (getRange()) { t.quote=null; host.controls(); }
  }
  start.oninput = end.oninput = updateFields;
  get('#mediaIn').onclick = () => { start.value=String(now()/1000); updateFields(); };
  get('#mediaOut').onclick = () => { end.value=String(now()/1000); updateFields(); };
  get('#mediaSelect').onclick = () => run(() => selectTime(start.valueAsNumber,end.valueAsNumber));
  get('#mediaPreview').onclick = () => run(playSelection);
  get('#mediaClear').onclick = clearSelection;

  // All persistence passes through the workspace, including developer API calls.
  function postNote(fields,revision=current().annotations.revision) {
    current();
    return host.post({action:'annotate',documentId,opened,base:version,view:'preview',revision,...fields});
  }
  function annotate(r,note,color='yellow',revision) {
    ready();
    if (r?.kind!=='timeRange' || r.opened!==opened || r.ref?.documentId!==documentId ||
        r.ref.version!==version || !valid(r.startMs,r.endMs)) throw new Error('时间段已失效，请重新选取。');
    return postNote({op:'add',...bounds(r),durationMs:duration,color,note},revision);
  }
  function updateAnnotation(id,patch,revision) {
    const x = current().annotations.items.find(m=>m.id===id);
    if (!x) throw new Error('原批注已删除。');
    return postNote({op:'update',id,color:patch.color ?? x.color,note:patch.note ?? x.note},revision);
  }
  function removeAnnotation(id,revision) { return postNote({op:'remove',id},revision); }
  for (const [key,[name]] of Object.entries(host.colors)) palette.add(new Option(name+'色',key));
  palette.value = state.color;
  palette.onchange = () => { state.color=palette.value; };
  input.value = state.note;
  input.oninput = () => { state.note=input.value; sync(); };
  function resetNote() {
    state.saveError='';
    state.editing=null;
    state.note=input.value='';
    sync();
  }
  get('#mediaCancel').onclick = resetNote;
  save.onclick = () => run(async () => {
    if (state.busy) return;
    const edit = state.editing;
    state.busy=true;
    state.saveError='';
    sync();
    try {
      if (edit) await updateAnnotation(edit.id,{color:state.color,note:state.note},edit.revision);
      else await annotate(getRange(),state.note,state.color);
      state.editing=null;
      state.note='';
    } catch (e) {
      state.saveError=e.message;
    } finally {
      state.busy=false;
      // A response can arrive after switching away and remounting this file.
      if (host.tab() === t) host.canvas().sync();
    }
  });
  function drawNotes({items,revision}) {
    const list=get('.media-list'), markers=get('.media-markers');
    list.replaceChildren();
    markers.replaceChildren();
    get('.media-count').textContent=items.length + ' 条';
    for (const x of [...items].sort((a,b)=>a.startMs-b.startMs)) {
      const item=node('article','media-mark'), line=node('div','media-line');
      const missing=x.orphaned || !valid(x.startMs,x.endMs);
      const fill=host.colors[x.color][1];
      const locate=button(label(x),'media-locate',()=>run(()=>{
        pause(); seek(x.startMs/1000); selectTime(x.startMs/1000,x.endMs/1000);
      }));
      locate.disabled=missing;
      locate.style.setProperty('--mark-fill',fill);
      line.append(locate);
      if (x.orphaned || (duration && missing)) line.append(node('small','','失去定位'));
      if (!missing) {
        const marker=node('i');
        marker.style.background=fill;
        paint(marker,x);
        markers.append(marker);
      }
      line.append(button('编辑','media-edit',()=>{
        if (state.busy || (state.note && !confirm('放弃未保存的批注草稿？'))) return;
        state.editing={...x,revision};
        state.note=input.value=x.note;
        state.color=palette.value=x.color;
        sync(); input.focus();
      }), button('删除','media-remove',()=>run(async ()=>{
        if (!state.busy && confirm('删除 ' + label(x) + ' 的这条批注？')) {
          await removeAnnotation(x.id,revision);
          if (state.editing?.id===x.id) {
            state.editing=null;
            if (host.tab()===t) host.canvas().sync();
          }
        }
      })));
      const text=node('p','',x.note);
      text.tabIndex=0;
      item.append(line,text);
      list.append(item);
    }
  }
  function sync() {
    if (disposed || t.closing) return;
    const r = getRange(), a = current().annotations;
    if (!drag) paint(region,r);
    get('#mediaSelected').textContent = r ? label(r) : '拖动选取，点击跳转';
    get('#mediaPreview').disabled = get('#mediaClear').disabled = !r || !duration;
    for (const el of [start,end,get('#mediaIn'),get('#mediaOut'),get('#mediaSelect')]) el.disabled=!duration;
    const busy = !!state.busy;
    input.disabled = palette.disabled = get('#mediaCancel').disabled = busy;
    if (input.value !== state.note) input.value=state.note;
    get('#mediaCancel').hidden = !state.editing;
    get('#mediaNoteLabel').textContent = state.editing ? '编辑 ' + label(state.editing) : '时间批注';
    save.disabled = busy || !!a.warning || !state.note.trim() || (!state.editing && (!r || !duration));
    const warning = a.warning || state.saveError;
    get('.media-warning').hidden=!warning;
    get('.media-warning').textContent=warning || '';
    if (lastRevision!==a.revision) {
      lastRevision=a.revision;
      drawNotes(a);
    }
  }
  player.ontimeupdate=()=>{ tick(); checkEnd(); };
  player.onratechange=checkEnd;
  player.onpause=cancelPreview;
  player.ondurationchange=player.onloadedmetadata=()=>{
    if (disposed || t.closing) return;
    duration=Number.isFinite(player.duration) ? Math.round(player.duration*1000) : 0;
    if (duration) {
      start.max=end.max=String(duration/1000);
      if (pendingLocation) { reveal(pendingLocation); pendingLocation=null; }
      report();
      tick();
    } else if (player.readyState) report('暂时无法读取时长，时间选段不可用。');
    lastRevision=null;
    host.controls();
  };
  player.onerror=()=>{
    if (disposed || t.closing) return;
    duration=0;
    report('浏览器无法播放此文件。请检查编码格式，或在文件变动后重新打开。');
    host.controls();
  };
  player.src=d.mediaUrl;
  const getLocation=()=>{ current(); return duration ? location(now()) : pendingLocation ?? null; };
  /** @type {import('./canvas').Canvas['read']} */
  const read=async (scope,format='text')=>{
    const {positionMs,durationMs}=stateForAgent();
    const r=getRange();
    const text = d.name + ' · ' + mediaTime(positionMs) + ' / ' + mediaTime(durationMs) +
      (r ? ' · 选段 ' + label(r) : '');
    return {ref,scope,format,granularity:'exact',text};
  };
  /** @type {import('./canvas').MediaActions} */
  const api = {
    ref, play, pause, seek, selectTime, clearSelection, playSelection, read,
    getLocation, getSelection:getRange, makeVisible:reveal,
    listAnnotations:()=>current().annotations.items.map(x=>({...x})),
    annotate,updateAnnotation,removeAnnotation,
    discover() {
      current();
      if (!duration) return [];
      const command = player.paused ? 'play' : 'pause';
      return getRange() ? ['seek',command,'note'] : ['seek',command];
    }
  };
  return {
    ref, actions:api, sync, read, getLocation, reveal, stateForAgent,
    capabilities:{formats:['text','markdown'],targets:['timeRange'],saveModes:['sidecar']},
    getSelection:()=>getRange() ? t.quote : null,
    onSelectionChange(fn) { listener=fn; return ()=>{listener=null;}; },
    dispose() {
      disposed=true;
      cancelPreview();
      player.pause(); player.removeAttribute('src'); player.load();
    }
  };
}
