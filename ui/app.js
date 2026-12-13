"use strict"
const $ = id => document.getElementById(id)
const mac = window.webkit?.messageHandlers?.cadence
const windows = window.chrome?.webview
const native = mac || windows
if(mac){
  document.querySelector(".shortcut").textContent="⌘O"
  $("systemLabel").textContent="Mac audio"
}
const audio = $("audio")
const glyphs = {
  save:'<path d="M4 3h13l4 4v14H3V3zM7 3v6h9V3M7 21v-8h10v8"/>',
  project:'<path d="M4 3h12l4 4v14H4zM15 3v5h5M14 11l-4 1v4"/><ellipse cx="8.5" cy="17" rx="1.7" ry="1.2"/>',
  undo:'<path d="M8 4 3 9l5 5M3 9h11a6 6 0 1 1 0 12h-3"/>',
  redo:'<path d="m16 4 5 5-5 5m5-5H10a6 6 0 1 0 0 12h3"/>',
  focus:'<path d="M4 8V4h4m8 0h4v4m0 8v4h-4M8 20H4v-4m8-10v12M7 9v6m10-6v6"/>',
  loop:'<path d="M4 11V8a2 2 0 0 1 2-2h13l-3-3m3 3-3 3m4 4v3a2 2 0 0 1-2 2H5l3 3m-3-3 3-3"/>',
  folder:'<path d="M3 18V6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v2M6 11h16l-3 9H3z"/>',
  vocals:'<rect x="9" y="2" width="6" height="13" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v4M9 22h6"/>',
  monitor:'<rect x="2" y="4" width="20" height="14" rx="2"/><path d="M8 21h8M12 18v3M7 10v2m3-5v8m4-7v6m3-4v2"/>',
  disc:'<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="2"/><path d="M6 12a6 6 0 0 1 6-6m6 6a6 6 0 0 1-6 6"/>',
  info:'<circle cx="12" cy="12" r="9"/><path d="M12 16v-5h-1m1-3v-.2"/>',
  lock:'<rect x="5" y="10" width="14" height="11" rx="2"/><path d="M8 10V7a4 4 0 1 1 8 0v3M12 14v3"/>',
  all:'<path d="M4 4h16M4 9h5m-5 5h4m-4 5h4m5-3V9l6-2v7"/><ellipse cx="11" cy="17" rx="2" ry="1.7"/><ellipse cx="17" cy="15" rx="2" ry="1.7"/>',
  drums:'<ellipse cx="12" cy="10" rx="9" ry="4"/><path d="M3 10v7a9 4 0 0 0 18 0v-7M3 11l5 9 4-6 4 6 5-9M5 2l6 7m9-7-5 7"/>',
  piano:'<rect x="2" y="4" width="20" height="16" rx="2"/><path d="M7 4v16m5-16v16m5-16v16"/><path stroke-width="3" d="M7 5v7m5-7v7m5-7v7"/>',
  guitar:'<path d="M11 8c-2 0-3 1-3 3-6 0-7 5-4 8s8 3 9-3c3 0 4-3 3-5l6-7-2-2-7 7z"/><circle cx="10" cy="14" r="1.5"/>',
  bass:'<path d="M4 10v4m4-8v12m4-15v18m4-13v8m4-6v4"/>',
  other:'<path d="M8 17V6l12-3v12M8 9l12-3"/><ellipse cx="5" cy="18" rx="3" ry="2.4"/><ellipse cx="17" cy="16" rx="3" ry="2.4"/>',
  tempo:'<path d="M4 21 9 3h6l1.5 6M18 14l2 7H4m4-4h8m-6 0 10-13M8 9h5"/>',
  key:'<path d="m10 3-3 18m10-18-3 18M4 10l16-3M3 17l16-3"/>',
  sliders:'<path d="M3 7h3m5 0h10M3 17h10m5 0h3"/><circle cx="8.5" cy="7" r="2.5"/><circle cx="15.5" cy="17" r="2.5"/>',
  export:'<path d="M12 15V3M7 8l5-5 5 5M4 13v7h16v-7"/>',
  printer:'<path d="M6 9V3h12v6M6 18H3V9h18v9h-3M6 14h12v7H6zm11-2.5h1"/>',
  down:'<path d="m6 9 6 6 6-6"/>',back:'<path fill="currentColor" d="M6 5v14M18 5 8 12l10 7Z"/>',
  play:'<path fill="currentColor" d="M7 4v16l13-8Z"/>',pause:'<path stroke-width="4" d="M8 5v14m8-14v14"/>',
  plus:'<path d="M4 12h16M12 4v16"/>',minus:'<path d="M4 12h16"/>',close:'<path d="M6 6l12 12M18 6 6 18"/>',
  expand:'<path d="M4 10V4h6m4 0h6v6m0 4v6h-6m-4 0H4v-6"/>',
  pen:'<path d="m4 16-1 5 5-1L21 7l-4-4ZM14 6l4 4"/>'
}
function icon(name) {
  return '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">'+glyphs[name]+'</svg>'
}
document.querySelectorAll("[data-icon]").forEach(e => e.innerHTML=icon(e.dataset.icon))
let data, part="all", zoom=1, generation=0, modalMode="", toastTimer
let dirty=false, historyBusy=false, follow=true, bars=[], currentBar=-1, loop=null
const barLength=()=>60*data.meter/data.bpm
const barStart=i=>Math.max(0,data.offset+i*barLength())
function state(){
  $("save").classList.toggle("changed",dirty)
  $("save").title=dirty?"Save changes to a project file":"Save the score, edits and audio together"
  const active=["analysis","record","saving","loading"].includes(modalMode)
  native?.postMessage({action:"state",dirty,active,title:data?.title||"Cadence"})
}
const clock = t => Math.floor(t/60)+":"+String(Math.floor(t%60)).padStart(2,"0")
const pretty = name => name.replace("#","♯").replace(/^([A-G])b/,"$1♭")
function toast(message) {
  clearTimeout(toastTimer)
  $("toast").textContent=message
  $("toast").hidden=false
  toastTimer=setTimeout(()=> $("toast").hidden=true,4200)
}
function modal(mode,html,wide=false) {
  modalMode=mode
  $("modal").className=wide?"wide":""
  $("content").innerHTML=html
  if (!$("modal").open) $("modal").showModal()
  state()
}
function closeModal() {
  modalMode=""
  $("modal").close()
  state()
}
function errorBox(message) {
  modal("error",'<h2>Something went wrong</h2><p id="why"></p><div class="buttons"><button id="ok" class="dark">Close</button></div>')
  $("why").textContent=message
  $("ok").onclick=closeModal
}
async function api(path,body) {
  const res=await fetch(path,body===undefined?{}:{method:"POST",body})
  const result=await res.json()
  if (!res.ok) throw Error(result.message||"The action could not be completed.")
  return result
}
function updateWave() {
  if (!data) return
  const canvas=$("wave"), scale=window.devicePixelRatio||1
  const w=canvas.clientWidth, h=canvas.clientHeight
  if (!w) return
  if (canvas.width!==Math.round(w*scale)||canvas.height!==Math.round(h*scale)) {
    canvas.width=Math.round(w*scale)
    canvas.height=Math.round(h*scale)
  }
  const ctx=canvas.getContext("2d")
  ctx.setTransform(scale,0,0,scale,0,0)
  ctx.clearRect(0,0,w,h)
  const x=w*(audio.currentTime||0)/data.duration
  const wave=data.waveform
  const size=Math.max(1,Math.floor(w/3.6))
  for(let i=0;i<size;i++){
    const value=wave[Math.floor(i*wave.length/size)]
    const a=Math.max(1.2,Math.pow(value,.82)*(h-4)/2)
    const left=i*w/size
    ctx.fillStyle=left<x?"#187a69":"#98b8b2"
    ctx.fillRect(left,h/2-a,2.2,2*a)
  }
  ctx.fillStyle="#df8044"
  ctx.fillRect(Math.min(w-2,x),0,2,h)
}
function position() {
  if (!data) return
  const t=audio.currentTime||0
  if (bars.length) {
    const idx=Math.min(bars.length-1,Math.floor((t-data.offset+.001)/barLength()))
    if(idx!==currentBar){
      bars[currentBar]?.classList.remove("current")
      currentBar=idx
      bars[idx]?.classList.add("current")
      if(follow&&idx>=0&&(!audio.paused||t>.05)) reveal(idx)
    }
  }
  $("current").textContent=clock(t)
  $("seek").value=t/data.duration
  const chord=data.chords.findLast(c=>c.time<=t+.015)
  $("now").textContent=chord&&chord.name!=="N"?pretty(chord.name):"·"
  updateWave()
}
new ResizeObserver(updateWave).observe($("wave"))
function glyphPlay() {
  const playing=!audio.paused
  $("play").innerHTML="<i>"+icon(playing?"pause":"play")+"</i>"
  $("play").setAttribute("aria-label",playing?"Pause":"Play")
}
audio.ontimeupdate=position
audio.onplay=audio.onpause=glyphPlay
function reveal(i){
  const target=bars[i]
  if(!target) return
  const rect=target.getBoundingClientRect()
  const bounds=$("viewer").getBoundingClientRect()
  if(rect.top<bounds.top+3||rect.bottom>bounds.bottom-10||rect.left<bounds.left||rect.right>bounds.right){
    target.scrollIntoView({block:rect.height>bounds.height?"start":"center",inline:"nearest",behavior:"instant"})
  }
}
function setLoop(range){
  loop=range
  bars.forEach((el,i)=>el.classList.toggle("repeating",!!loop&&i>=loop.from&&i<=loop.to))
  $("loop").setAttribute("aria-pressed",String(!!loop))
  $("loop").querySelector("span").textContent=loop?
    (loop.from===loop.to?"Bar "+(loop.from+1):"Bars "+(loop.from+1)+" to "+(loop.to+1)):"Loop bar"
}
function seekBar(i,extend){
  if(extend){
    const anchor=loop?.anchor??Math.max(currentBar,0)
    setLoop({anchor,from:Math.min(i,anchor),to:Math.max(i,anchor)})
    i=loop.from
  }else if(loop) setLoop({anchor:i,from:i,to:i})
  audio.currentTime=Math.min(data.duration,barStart(i))
  position()
}
$("follow").onclick=()=>{
  follow=!follow
  $("follow").setAttribute("aria-pressed",String(follow))
  if(follow)reveal(currentBar)
}
$("loop").onclick=()=>{
  if(loop)return setLoop(null)
  const i=Math.max(currentBar,0)
  setLoop({anchor:i,from:i,to:i})
  seekBar(i,false)
  toast("Shift-click a second measure to extend the loop. Click the loop button to clear it.")
}
function tickLoop(){
  if(audio.paused)return
  if(loop && audio.currentTime>=barStart(loop.to+1)-.012) audio.currentTime=barStart(loop.from)
  requestAnimationFrame(tickLoop)
}
audio.addEventListener("play",()=>{reveal(currentBar)
  requestAnimationFrame(tickLoop)})
audio.onended=()=>{
  if(loop){audio.currentTime=barStart(loop.from)
    audio.play().catch(()=>{})}
}
$("play").onclick=()=>{
  if(audio.paused) audio.play().catch(()=>toast("Could not play this recording."))
  else audio.pause()
}
$("restart").onclick=()=>{setLoop(null)
  audio.currentTime=0
  $("viewer").scrollTo(0,0)}
$("seek").oninput=e=>{audio.currentTime=+e.target.value*data.duration
  if(loop && (audio.currentTime<barStart(loop.from)||audio.currentTime>=barStart(loop.to+1))) setLoop(null)
  position()}
$("rate").onchange=e=> audio.playbackRate=+e.target.value
function setZoom(value) {
  zoom=Math.min(2.25, Math.max(.55, value))
  $("paper").style.width=100*zoom+"%"
  $("paper").style.maxWidth=1000*zoom+"px"
  $("fit").textContent=Math.round(100*zoom)+"%"
}
$("more").onclick=()=>setZoom(zoom+.15)
$("less").onclick=()=>setZoom(zoom-.15)
$("fit").onclick=()=>setZoom(1)
$("expand").onclick=()=> document.body.classList.toggle("reading")
async function selectPart(id,reset=false,reload=true) {
  const current=++generation
  part=id
  if(reload){
    const wasPlaying=!audio.paused&&!reset
    const at=reset?0:audio.currentTime
    audio.pause()
    audio.src="export/"+part+".wav?v="+data.revision
    audio.playbackRate=Number($("rate").value)
    audio.onloadedmetadata=()=>{
      if(generation!==current) return
      audio.currentTime=at||0
      if (wasPlaying) audio.play().catch(()=>toast("Press Play to start."))
    }
  }
  for(const button of $("parts").children){
    button.classList.toggle("selected",button.dataset.part===part)
    button.setAttribute("aria-pressed",String(button.dataset.part===part))
  }
  const line=data.parts.find(p=>p.id===part)
  $("partTitle").textContent=line?line.name:"Full score"
  $("edit").hidden=!line
  $("pagesInfo").textContent="Preparing…"
  bars=[]
  currentBar=-1
  $("loop").disabled=true
  $("print").disabled=true
  $("paper").replaceChildren()
  $("viewer").scrollTo(0,0)
  try {
    const {count,bars:layout}=await api("pages/"+part)
    if(current!==generation) return
    $("pagesInfo").textContent=count+(count===1?" page":" pages")+(line?.weak?"   •   Faint signal":"")
    for(let index=0;index<count;index++){
      const sheet=document.createElement("div")
      sheet.className="sheet"
      const page=document.createElement("img")
      page.className="page"
      page.alt=$("partTitle").textContent+", page "+(index+1)
      page.draggable=false
      if(index>1) page.loading="lazy"
      page.src="page/"+part+"/"+index+".svg?v="+data.revision
      sheet.append(page)
      for(const [x,y,width,height] of layout[index]||[]){
        const i=bars.length
        const hit=document.createElement("button")
        hit.className="measure"
        hit.tabIndex=-1
        hit.title="Bar "+(i+1)+" • Click to jump, Shift-click to loop"
        hit.setAttribute("aria-label","Jump to bar "+(i+1))
        hit.style.left=x*100+"%"
        hit.style.top=y*100+"%"
        hit.style.width=width*100+"%"
        hit.style.height=height*100+"%"
        hit.onclick=e=>seekBar(i,e.shiftKey)
        bars.push(hit)
        sheet.append(hit)
      }
      $("paper").append(sheet)
    }
    $("loop").disabled=!bars.length
    $("follow").disabled=!bars.length
    $("print").disabled=false
    setLoop(loop&&loop.to<bars.length?loop:null)
    position()
  }catch(error){
    if(current===generation) errorBox(error.message)
  }
}
function showScore(score,reset=true) {
  data=score
  if(reset) setLoop(null)
  $("undo").disabled=!data.canUndo
  $("redo").disabled=!data.canRedo
  state()
  $("title").textContent=data.title
  $("title").title=data.title
  $("badge").hidden=!data.demo
  $("bpm").textContent=Number(data.bpm.toFixed(1))+" BPM"+(data.assumedTempo?" (assumed)":"")
  $("key").textContent=data.key==="Unknown"?"Key unclear":pretty(data.key)
  $("meter").textContent=data.meter+"/4"+(data.demo||data.meterSet?"":" default")
  $("duration").textContent=clock(data.duration)
  $("demo").hidden=data.demo
  $("parts").replaceChildren()
  for(const line of [{id:"all",name:"Full score"},...data.parts]){
    const button=document.createElement("button")
    button.dataset.part=line.id
    button.innerHTML="<i>"+icon(line.id)+"</i><span></span><span class='count'></span>"
    button.children[1].textContent=line.name
    button.lastElementChild.textContent=line.count??""
    button.title=line.id==="all"?"Show all parts and hear the full mix":line.name+" • "+line.count+" notes • Listen and view part"
    button.onclick=()=>selectPart(line.id)
    $("parts").append(button)
  }
  if(reset) setZoom(1)
  selectPart(reset?"all":part,reset,reset)
  position()
}
function closeMenu(){
  $("exports").hidden=true
  $("export").setAttribute("aria-expanded","false")
}
$("export").onclick=()=>{
  $("exports").hidden=!$("exports").hidden
  $("export").setAttribute("aria-expanded",String(!$("exports").hidden))
}
document.addEventListener("click",e=>{if(!e.target.closest("#export"))closeMenu()})
async function save(extension,print=false) {
  if($("modal").open||!data) return
  closeMenu()
  const target=extension==="cadence"?"all":part
  const path="export/"+target+"."+extension
  const filename=(data.title+(target==="all"?"":" - "+$("partTitle").textContent)).replaceAll("/","-")+"."+extension
  if(print&&!mac){
    audio.pause()
    modal("saving","<h2>Preparing print preview…</h2>")
    try{
      const images=[...document.querySelectorAll(".page")]
      for(const img of images) img.loading="eager"
      await Promise.all(images.map(img=>img.decode()))
      closeModal()
      if(windows) native.postMessage({action:"print"})
      else window.print()
    }catch(error){errorBox("Could not load all pages. Try exporting the PDF instead.")}
    return
  }
  if(native){
    modal("saving","<h2>Preparing "+(print?"print preview":extension.toUpperCase())+"…</h2><p>"+(print?"The print dialog will open here.":"Choose where to save your file in the next window.")+"</p>")
    native.postMessage({action:print?"print":"save",path,filename})
  }else{
    const link=document.createElement("a")
    link.href=path
    link.download=filename
    link.click()
    if(extension==="cadence"){dirty=false
      state()}
  }
}
$("save").onclick=()=>save("cadence")
$("print").onclick=()=> save("pdf",true)
async function historyStep(direction){
  if(historyBusy||$(direction).disabled||$("modal").open) return
  historyBusy=true
  try{
    const score=await api(direction,"")
    dirty=true
    setLoop(null)
    showScore(score,false)
    toast(direction==="undo"?"Edit undone":"Edit restored")
  }catch(error){errorBox(error.message)}
  finally{historyBusy=false}
}
$("undo").onclick=()=>historyStep("undo")
$("redo").onclick=()=>historyStep("redo")
for(const btn of $("exports").children) btn.onclick=()=>save(btn.dataset.save)
async function analyze(title,file) {
  audio.pause()
  modal("analysis",'<h2>Transcribing music</h2><p id="song"></p><div class="row"><span id="stage" role="status">Opening audio</span><span id="pct"></span></div><div class="progress"><div class="starting" id="bar"></div></div><p id="analysisHint"></p><div class="buttons"><span id="analysisTime"></span><button class="outline" id="cancel">Cancel</button></div>')
  $("song").textContent=title
  const cancel=$("cancel"), elapsed=$("analysisTime"), hint=$("analysisHint")
  const started=performance.now()
  let lastReply=started, stopping=false
  function updateTime(){
    const now=performance.now()
    elapsed.textContent=clock((now-started)/1000)+" elapsed"
    const waiting=now-lastReply>20000
    hint.textContent=waiting
      ? "Waiting for the local engine to respond. Keep Cadence open to preserve this take."
      : "Longer songs can take several minutes. Keep Cadence open while it works."
  }
  updateTime()
  const timer=setInterval(updateTime,1000)
  cancel.disabled=true
  try {
    await api((file?"import":"recording")+"?title="+encodeURIComponent(title),file||"")
    cancel.disabled=false
    cancel.onclick=async()=>{
      stopping=true
      cancel.disabled=true
      cancel.textContent="Stopping…"
      try{await api("cancel","")}
      catch{
        stopping=false
        cancel.disabled=false
        cancel.textContent="Retry cancel"
      }
    }
    while(modalMode==="analysis"){
      const job=await api("job")
      lastReply=performance.now()
      if(job.state==="ready"){
        const score=await api("score")
        dirty=true
        closeModal()
        showScore(score)
        toast("Estimated parts are ready. Select one to listen and check its notes.")
        return
      }
      if(job.state==="cancelled") return closeModal()
      if(job.state==="error") throw Error(job.message)
      $("pct").textContent=job.progress>0?job.progress+"%":""
      $("bar").classList.toggle("starting",!job.progress)
      $("bar").style.width=job.progress+"%"
      $("stage").textContent=stopping?"Stopping analysis":job.label
      await new Promise(resolve=>setTimeout(resolve,400))
    }
  } catch(error){errorBox(error.message)}
  finally{clearInterval(timer)}
}
function replaceSong(action){
  if(!dirty) return action()
  modal("replace",'<h2>Save your project first?</h2><p>Opening another song replaces your current work. Cancel and choose Save project to keep the audio, the score and your changes.</p><div class="buttons"><button id="replace" class="outline">Continue without saving</button><button class="dark" id="cancel">Cancel</button></div>')
  $("cancel").onclick=closeModal
  $("replace").onclick=()=>{closeModal()
    action()}
}
async function openProject(file){
  audio.pause()
  modal("loading","<h2>Opening project…</h2><p>Checking the score and audio tracks.</p>")
  try{
    const score=await api("project",file)
    dirty=false
    closeModal()
    showScore(score)
  }catch(error){errorBox(error.message)}
}
function openSong(file) {
  if(!file||$("modal").open)return
  if(/\.cadence$/i.test(file.name))return replaceSong(()=>openProject(file))
  if(file.size>512*1024*1024)return errorBox("Choose an audio file smaller than 512 MB.")
  replaceSong(()=>analyze(file.name.replace(/\.[^.]+$/,""),file))
}
$("open").onclick=()=>{if(!$("modal").open)$("file").click()}
$("openProject").onclick=()=>$("projectFile").click()
$("projectFile").onchange=$("file").onchange=e=>{
  openSong(e.target.files[0])
  e.target.value=""
}
window.ondragover=e=>{
  e.preventDefault()
  if(!$("modal").open) $("drop").hidden=false
}
window.ondragleave=e=>{if(!e.relatedTarget)$("drop").hidden=true}
window.ondrop=e=>{
  e.preventDefault()
  $("drop").hidden=true
  openSong(e.dataTransfer.files[0])
}
$("demo").onclick=()=>replaceSong(async()=>{
  try {const score=await api("demo","")
    dirty=false
    showScore(score)} catch(error){errorBox(error.message)}
})
let captureName,stopping=false
function record(source) {
  if(!native) return errorBox("Open the Cadence desktop app to record. File import is available here.")
  audio.pause()
  captureName=source==="mic"?"Microphone":$("systemLabel").textContent
  const desc=source==="mic"?"The microphone picks up music and nearby voices.":"System audio includes sound from other apps and notifications. No video is saved. Protected audio may be silent."
  modal("start",'<h2>'+captureName+'</h2><p>'+desc+'</p><p>Listen for up to 15 minutes. You’ll see a live estimate of the strongest pitch. Stop recording to separate the parts and create the score.</p><div class="buttons"><button class="outline" id="no">Cancel</button><button class="dark" id="yes">Start recording</button></div>')
  $("no").onclick=closeModal
  if(windows){
    document.querySelector("#content p").insertAdjacentHTML("afterend",'<label>Audio device<select id="device"><option value="">Windows default</option></select></label>')
    $("device").dataset.source=source
    native.postMessage({action:"devices",source})
  }
  $("yes").onclick=()=>{
    const deviceId=$("device")?.value||""
    stopping=false
    modal("record",'<h2>'+captureName+'</h2><div id="capture"><div class="row"><span id="elapsed">0:00</span><span id="tone"></span></div><div class="progress"><div id="level"></div></div><p id="caption">Waiting for permission…</p></div><div class="buttons"><button class="outline" id="discard">Discard</button><button id="stop" class="negative" disabled>Stop and transcribe</button></div>')
    $("discard").onclick=()=>stopRecording(true)
    $("stop").onclick=()=>stopRecording(false)
    native.postMessage({action:"record",source,deviceId})
  }
}
function stopRecording(discard){
  if(stopping)return
  stopping=true
  $("stop").disabled=$("discard").disabled=true
  $("caption").textContent="Closing recorder…"
  native.postMessage({action:discard?"discard":"stop"})
}
$("mic").onclick=()=>replaceSong(()=>record("mic"))
$("system").onclick=()=>replaceSong(()=>record("system"))
window.cadenceEvent=event=>{
  if(event.type==="devices"&&$("device")?.dataset.source===event.source){
    for(const device of event.devices) $("device").add(new Option(device.name,device.id))
  }
  if(event.type==="level"&&modalMode==="record"&&!stopping){
    $("level").style.width=100*event.level+"%"
    $("tone").textContent=event.note?"Pitch   "+event.note:""
    $("elapsed").textContent=clock(event.seconds)
    $("stop").disabled=event.seconds<1
    $("caption").textContent=event.seconds>2&&event.level===0?"Recording • No signal detected":"Recording • Up to 15 minutes"
  }
  if(event.type==="done"&&event.saved&&event.project) dirty=false
  if(event.type==="discarded"||event.type==="done") closeModal()
  if(event.type==="done"&&event.saved)toast(event.project?"Project saved with all audio and score edits.":"File saved.")
  if(event.type==="recorded") analyze(captureName+" recording")
  if(event.type==="error") errorBox(event.message)
  if(event.type==="open") $("open").click()
  if(event.type==="print") $("print").click()
  if(event.type==="saveProject") $("save").click()
  if(event.type==="undo"||event.type==="redo")historyStep(event.type)
}
windows?.addEventListener("message",event=>window.cadenceEvent(event.data))
$("help").onclick=()=>{
  modal("help",'<h2>Working with a score</h2><h3>Bring in a song</h3><p>Open or drop an audio file up to 15 minutes and 512 MB. You can also record through your microphone or capture sound from other apps.</p><h3>Check each part</h3><p>Select a part to hear its isolated audio and read the notes. The numbers beside the parts are note counts. Use Space to play or pause. Click a measure to jump to it. To repeat a passage, choose Loop bar and Shift-click the final measure.</p><h3>Review the estimates</h3><p>Cadence looks for vocals, piano, guitar, bass, drums and a mixed part called Other. Sounds can overlap or be missed. Drum notation estimates kicks, snares and hi-hats. Tempo is fixed, chords are major or minor, and each new score starts in 4/4 with a sixteenth-note grid.</p><h3>Correct and save</h3><p>Adjust the beat grid and chords, or select a part and edit its notes. Print or export what’s selected. Use Save project to keep all audio tracks and edits together in a .cadence file. Open project restores it without running the analysis again. Audio processing stays on your computer.</p><div class="buttons"><button id="ok" class="dark">Got it</button></div>',true)
  $("ok").onclick=closeModal
}
const pitchNames="C C# D D# E F F# G G# A A# B".split(" ")
const drumNames={36:"Kick",38:"Snare",42:"Hi-hat"}
const pitchName=p=>pretty(pitchNames[p%12])+(Math.floor(p/12)-1)
function editScore(notes=null){
  audio.pause()
  const editing=notes!==null
  const drums=part==="drums"
  const list=(notes||data.chords).map(n=>({...n}))
  const fields=editing?"":'<div class="row fields"><label style="flex:2">Title<input id="songTitle" maxlength="80" required></label><label>Key signature<select id="keyChoice"></select></label></div><div class="row fields"><label>Tempo in BPM<input type="number" min="30" max="300" step="any" id="tempo" required></label><label>Time signature<select id="beats">'+[2,3,4,5,6,7].map(b=>'<option value="'+b+'">'+b+'/4</option>').join("")+'</select></label><label>First beat in seconds<input id="offset" type="number" min="0" step="any" required></label></div>'
  modal("editor",'<form id="form" class="'+(editing?"notes":"chords")+'"><h2 id="formTitle"></h2>'+fields+'<p>'+(editing?'Start and end times are in seconds. Pitches are at concert pitch. Changes affect the notation and MIDI only.':'The first beat sets where notation begins. Chord times are in seconds. Use names such as C, F#m or Bb. N marks no chord.')+'</p><div class="columns">'+(editing?'<span>Start</span><span>End</span><span>'+(drums?'Drum':'Note')+'</span>':'<span>Time</span><span>Chord</span>')+'</div><div class="records" id="records"></div><div class="row"><button type="button" class="text" id="add">+ Add '+(editing?"note":"chord")+' at playhead</button><div id="pageCtl" class="row"></div></div><div class="error" id="problem"></div><div class="buttons"><button type="button" class="outline" id="cancel">Cancel</button><button type="submit" class="dark" id="apply">Apply changes</button></div></form>',true)
  $("formTitle").textContent=editing?$("partTitle").textContent+" notes":"Adjust score"
  if(!editing){
    $("songTitle").value=data.title
    $("keyChoice").add(new Option("Unknown","Unknown"))
    for(const mode of ["major","minor"]){
      for(const root of "C C# Db D D# Eb E F F# Gb G G# Ab A A# Bb B".split(" ")){
        const name=root+" "+mode
        $("keyChoice").add(new Option(pretty(name),name))
      }
    }
    $("keyChoice").value=data.key
    $("tempo").value=data.bpm
    $("beats").value=data.meter
    $("offset").max=Math.min(10,data.duration-.01)
    $("offset").value=data.offset
  }
  const pageSize=40
  let page=0
  function refresh(){
    const records=$("records")
    records.replaceChildren()
    const total=Math.max(1,Math.ceil(list.length/pageSize))
    page=Math.min(page,total-1)
    $("pageCtl").replaceChildren()
    if(total>1){
      for(const step of [-1,0,1]){
        const el=document.createElement("button")
        el.type="button"
        el.className="text"
        el.textContent=step===0?"　"+(page+1)+" / "+total+"　":(step===1?"Next":"Prev")
        el.disabled=!step||page+step<0||page+step>=total
        el.onclick=()=>{page+=step
          refresh()}
        $("pageCtl").append(el)
      }
    }
    for(const item of list.slice(page*pageSize,(page+1)*pageSize)){
      const row=document.createElement("div")
      row.className="record"
      for(const key of editing?["start","end","pitch"]:["time","name"]){
        const field=document.createElement(key==="pitch"?"select":"input")
        if(key==="pitch"){
          for(const p of drums?[36,38,42]:Array.from({length:88},(_,k)=>k+21)){
            field.add(new Option(drums?drumNames[p]:pitchName(p),String(p)))
          }
        }else if(key!=="name"){
          field.type="number"
          field.step="any"
          field.min=0
          field.max=data.duration+.001
        }
        field.required=true
        field.value=item[key]
        field.setAttribute("aria-label",key)
        field.oninput=()=>{item[key]=key==="name"?field.value.trim():+field.value}
        row.append(field)
      }
      const del=document.createElement("button")
      del.type="button"
      del.innerHTML="<i>"+icon("close")+"</i>"
      del.setAttribute("aria-label","Remove")
      del.onclick=()=>{list.splice(list.indexOf(item),1)
        refresh()}
      row.append(del)
      records.append(row)
    }
  }
  refresh()
  $("add").onclick=()=>{
    const time=Math.min(Number(audio.currentTime.toFixed(3)),data.duration-.08)
    list.push(editing?{start:time,end:Math.min(time+60/data.bpm,data.duration),pitch:drums?36:60,velocity:80}:{time,name:"C"})
    page=Math.floor((list.length-1)/pageSize)
    refresh()
    $("records").lastElementChild.lastElementChild.previousElementSibling.focus()
  }
  $("cancel").onclick=closeModal
  $("form").onsubmit=async e=>{
    e.preventDefault()
    $("apply").disabled=true
    const change=editing?{part,notes:list}:{title:$("songTitle").value,bpm:+$("tempo").value,
      key:$("keyChoice").value,meter:+$("beats").value,offset:+$("offset").value,chords:list}
    try{
      const score=await api("adjust",JSON.stringify(change))
      dirty=true
      setLoop(null)
      closeModal()
      showScore(score,false)
      toast("Score updated. Save the project to keep your changes.")
    }catch(error){
      $("apply").disabled=false
      $("problem").textContent=error.message
    }
  }
}
$("adjust").onclick=()=>editScore()
$("edit").onclick=async()=>{
  try{editScore(await api("notes/"+part))}catch(error){errorBox(error.message)}
}
$("modal").oncancel=e=>{
  e.preventDefault()
  if(!["record","analysis","saving","loading"].includes(modalMode))closeModal()
}
window.onkeydown=e=>{
  if($("modal").open) return
  if((e.metaKey||e.ctrlKey)&&!e.altKey){
    const map={s:"save",o:e.shiftKey?"openProject":"open",p:"print",z:e.shiftKey?"redo":"undo",y:"redo"}
    const action=map[e.key.toLowerCase()]
    if(action){
      e.preventDefault()
      if(!e.repeat)$(action).click()
      return
    }
  }
  if(e.code==="Escape"){
    closeMenu()
    document.body.classList.remove("reading")
  }
  if(e.code==="Space"&&e.target.tagName!=="SELECT"&&e.target.tagName!=="INPUT"){
    e.preventDefault()
    if(!e.repeat)$("play").click()
  }
}
api("score").then(score=>showScore(score)).catch(e=>errorBox(e.message))
