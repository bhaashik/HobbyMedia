"use strict";
const $ = id => document.getElementById(id);
const ref = $("reference");
let config=null, rows=[], selected=null, reviewing=null, loadedTake=null;
let state="idle", generation=0, stream=null, recorder=null, chunks=[];
let recordStart=0, referenceOffset=null, lastPlayed=0, stopElapsed=0, captureSettings={};
let audioContext=null, analyser=null, analyserData=null, recoverUrl=null, activeIndex=-1;
let mode="reference", recordMode="reference", correction=0, lastPoll=null;
const visibleTracks=new Set();
const fmt = value => {
  const n=Math.max(0,Math.floor(value||0));
  return Math.floor(n/60)+":"+String(n%60).padStart(2,"0");
};
const seconds = value => Number.isFinite(value)?value.toFixed(2)+" s":"—";
const db = value => Number.isFinite(value)?value.toFixed(1)+" dBFS":"—";
function signed(n){return (n>=0?"+":"")+n.toFixed(2)+" s";}
function el(tag,text,cls){const node=document.createElement(tag);if(text!==undefined)node.textContent=text;if(cls)node.className=cls;return node;}
function showError(text){$("error").textContent=text;$("error").hidden=!text;}
async function api(path,options={}){
  const r=await fetch(path,options);
  const data=await r.json();
  if(!r.ok)throw Error(data.error||"Request failed");
  return data;
}
function lockControls(){
  const busy=state!=="idle";
  $("source").disabled=busy;
  $("restart").disabled=busy;
  $("listen").disabled=busy;
  $("processing").disabled=busy;
  $("latency").disabled=busy;
  $("record").disabled=state==="saving"||state==="starting";
  $("record").classList.toggle("recording",state==="recording");
  $("record-indicator").classList.toggle("recording",state==="recording");
}
function status(label, detail, button){
  $("record-indicator").textContent=label;
  $("record-status").textContent=detail;
  $("record-label").textContent=button;
  lockControls();
}
function setTrack(){
  if(state!=="idle")return;
  mode=$("source").value;
  ref.pause();ref.src="/media/"+mode;ref.load();
  activeIndex=-1;updateLyrics(0);
  $("listen").textContent="Listen";
}
function drawLyrics(){
  const container=$("lyrics");container.replaceChildren();
  config.cues.forEach((cue,i)=>{
    const item=el("div",undefined,"lyric");
    item.dataset.index=String(i);
    for(const track of config.tracks){
      const line=el("span",cue.text[track],"line");line.dataset.track=track;
      line.hidden=!visibleTracks.has(track);item.append(line);
    }
    container.append(item);
  });
  activeIndex=-1;updateLyrics(ref.currentTime||0);
}
function updateLyrics(t){
  if(!config)return;
  let i=0;
  while(i+1<config.cues.length&&t>=config.cues[i+1].start)i++;
  if(i!==activeIndex){
    const container=$("lyrics");
    if(activeIndex>=0&&container.children[activeIndex])container.children[activeIndex].classList.remove("active");
    const next=container.children[i];next.classList.add("active");
    const top=next.getBoundingClientRect().top-container.getBoundingClientRect().top+container.scrollTop;
    container.scrollTo({top:top-container.clientHeight/2+next.offsetHeight/2,behavior:state==="recording"?"auto":"smooth"});
    activeIndex=i;
    $("phrase-indicator").textContent="Group "+config.cues[i].source_groups.join("–")+" of "+config.cues.at(-1).source_groups.at(-1);
  }
  $("play-progress").max=config.duration_seconds;
  $("play-progress").value=Math.min(t,config.duration_seconds);
  $("clock").textContent=fmt(t)+" / "+fmt(config.duration_seconds);
}
function tick(){
  if(config)updateLyrics(ref.currentTime||0);
  if(state==="recording"){
    const elapsed=(performance.now()-recordStart)/1000;
    $("record-clock").textContent=fmt(elapsed);
    if(elapsed>=config.max_seconds-1)stopRecording();
  }
  if(analyser){
    analyser.getFloatTimeDomainData(analyserData);
    let sum=0;for(const x of analyserData)sum+=x*x;
    const rms=Math.sqrt(sum/analyserData.length);
    $("mic-meter").value=Math.min(1,rms*4);
    $("mic-level").textContent=Math.max(-100,20*Math.log10(Math.max(rms,1e-5))).toFixed(0)+" dBFS";
  }
  requestAnimationFrame(tick);
}
const wait = ms => new Promise(resolve=>setTimeout(resolve,ms));
function chooseMime(){
  return ["audio/webm;codecs=opus","audio/ogg;codecs=opus","audio/mp4","audio/webm"]
          .find(x=>MediaRecorder.isTypeSupported(x))||"";
}
async function clearMic(){
  if(stream)stream.getTracks().forEach(t=>t.stop());
  stream=null;analyser=null;analyserData=null;
  const context=audioContext;audioContext=null;
  if(context){try{await context.close();}catch{}}
  if(!stream){$("mic-meter").value=0;$("mic-level").textContent="—";}
}
function recovery(blob){
  if(recoverUrl)URL.revokeObjectURL(recoverUrl);
  recoverUrl=URL.createObjectURL(blob);
  $("recover").href=recoverUrl;
  const ext=blob.type.includes("mp4")?"m4a":blob.type.includes("ogg")?"ogg":"webm";
  $("recover").download="unsaved-recording."+ext;$("recover").hidden=false;
}
function removeRecovery(){
  if(recoverUrl)URL.revokeObjectURL(recoverUrl);
  recoverUrl=null;$("recover").hidden=true;
}
async function startRecording(){
  if(state!=="idle")return;
  if(recoverUrl&&!confirm("An unsaved recording is available. Start a new attempt anyway?"))return;
  showError("");removeRecovery();
  const my=++generation;
  state="preparing";recorder=null;ref.pause();ref.currentTime=0; $("take-audio").pause();
  status("Preparing","Allow microphone access if prompted.","Cancel");
  try{
    if(!navigator.mediaDevices?.getUserMedia||!window.MediaRecorder)throw Error("Microphone recording requires a supported browser opened at the local studio address.");
    const process=$("processing").checked;
    const chosen=Number($("latency").value);
    if(!Number.isFinite(chosen)||Math.abs(chosen)>1000)throw Error("Timing correction must be between −1000 and 1000 ms.");
    correction=chosen;recordMode=mode;
    const acquired=await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:process,noiseSuppression:process,autoGainControl:process},video:false});
    if(my!==generation){acquired.getTracks().forEach(t=>t.stop());return;}
    stream=acquired;
    captureSettings=stream.getAudioTracks()[0].getSettings();
    try{
      audioContext=new (window.AudioContext||window.webkitAudioContext)();
      analyser=audioContext.createAnalyser();analyser.fftSize=2048;
      audioContext.createMediaStreamSource(stream).connect(analyser);
      analyserData=new Float32Array(analyser.fftSize);
      await audioContext.resume();
    }catch{analyser=null;analyserData=null;}
    for(let n=3;n>0;n--){
      if(my!==generation)return;
      $("record-clock").textContent=String(n);
      status("Countdown","Get ready to sing.","Cancel");
      await wait(1000);
    }
    if(my!==generation)return;
    state="starting";status("Starting","Starting microphone capture…","Starting…");
    chunks=[];referenceOffset=null;lastPlayed=0;stopElapsed=0;
    const mime=chooseMime();
    recorder=mime?new MediaRecorder(stream,{mimeType:mime}):new MediaRecorder(stream);
    recorder.ondataavailable=e=>{if(e.data.size)chunks.push(e.data);};
    recorder.onstop=()=>void finishRecording();
    recorder.onerror=e=>{showError(e.error?.message||"Microphone recording failed");stopRecording();};
    const started=new Promise((resolve,reject)=>{
      const timeout=setTimeout(()=>reject(Error("Could not start microphone recorder")),3000);
      recorder.onstart=()=>{clearTimeout(timeout);recordStart=performance.now();resolve();};
    });
    recorder.start(250);await started;
    if(my!==generation){if(recorder.state!=="inactive")recorder.stop();return;}
    state="recording";status("Recording","Sing along with the reference. Stop when you finish.","Stop recording");
    ref.currentTime=0;
    await ref.play();
    if(referenceOffset===null)referenceOffset=(performance.now()-recordStart)/1000-ref.currentTime;
  }catch(e){
    if(my!==generation)return;
    showError(e.message||"Could not start recording");
    if(recorder&&recorder.state!=="inactive"){stopRecording();}
    else{await clearMic();state="idle";status("Ready","Try again after checking microphone access.","Start recording");}
  }
}
function cancelPreparation(){
  generation++;state="idle";ref.pause();void clearMic();
  $("record-clock").textContent="00:00";status("Ready","Three-second countdown before playback.","Start recording");
}
function stopRecording(){
  if(state!=="recording"&&state!=="starting")return;
  lastPlayed=Math.min(ref.currentTime||0,config.duration_seconds);
  stopElapsed=(performance.now()-recordStart)/1000;
  ref.pause();state="saving";status("Saving","Saving microphone audio and analyzing timing…","Saving…");
  if(recorder&&recorder.state!=="inactive")recorder.stop();
  else{void clearMic();state="idle";status("Ready","No recording was captured.","Start recording");}
}
async function finishRecording(){
  const blob=new Blob(chunks,{type:recorder.mimeType||chunks[0]?.type||"audio/webm"});
  chunks=[];await clearMic();
  if(blob.size===0){
    state="idle";status("Ready","No microphone audio was captured.","Start recording");return;
  }
  recovery(blob);
  try{
    if(referenceOffset===null)throw Error("Reference playback did not start. Download the captured audio or try again.");
    const actual={};for(const k of ["echoCancellation","noiseSuppression","autoGainControl"])if(typeof captureSettings[k]==="boolean")actual[k]=captureSettings[k];
    const meta={mode:recordMode,reference_offset_seconds:referenceOffset,reference_played_seconds:lastPlayed,
                elapsed_seconds:stopElapsed,latency_correction_ms:correction,capture_settings:actual};
    const saved=await api("/api/takes",{method:"POST",headers:{"X-Studio-Token":config.token,"Content-Type":blob.type,"X-Recording-Metadata":JSON.stringify(meta)},body:blob});
    removeRecovery();reviewing=saved.id;await reloadTakes();
    status("Saved","Attempt saved. Review the feedback below.","Start recording");
  }catch(e){
    showError(e.message+" The microphone recording can still be downloaded.");
    status("Ready","Recording not saved to session. Download it before trying again.","Start recording");
  }finally{state="idle";lockControls();}
}
function metric(name,value){
  const box=el("div",undefined,"metric");box.append(el("span",name,"metric-label"),el("span",value,"metric-value"));return box;
}
function drawFeedback(){
  const row=rows.find(x=>x.id===reviewing);
  $("feedback-empty").hidden=!!row;$("feedback").hidden=!row;
  if(!row){$("feedback-state").textContent="—";return;}
  const f=row.feedback;
  $("feedback-state").textContent=row.status==="analyzing"?"Aligning lyrics…":row.id===selected?"Chosen take":"Ready";
  if(loadedTake!==row.id){
    $("take-audio").src="/api/takes/"+row.id+"/audio";loadedTake=row.id;
  }
  $("download-raw").href="/api/takes/"+row.id+"/download";
  $("download-wav").href="/api/takes/"+row.id+"/wav";
  $("choose").disabled=row.id===selected;
  $("choose").textContent=row.id===selected?"Chosen take":"Choose this take";
  $("metrics").replaceChildren(
    metric("Recorded duration",seconds(f.duration_seconds)),
    metric("Duration difference",signed(f.duration_difference_seconds)),
    metric("Average signal level",db(f.rms_dbfs)),
    metric("Sound sections",f.activity_sections+" / "+f.reference_groups),
    metric("Estimated quiet audio",seconds(f.estimated_quiet_seconds)),
    metric("Sample peak",db(f.sample_peak_dbfs))
  );
  const notes=[...f.notes,f.timing_note];
  if(Number.isFinite(f.rms_difference_from_reference_db))notes.push("Average signal level differs from the full reference mix by "+(f.rms_difference_from_reference_db>=0?"+":"")+f.rms_difference_from_reference_db.toFixed(1)+" dB; solo and mixed tracks may differ naturally.");
  if(row.analysis_warning)notes.push(row.analysis_warning);
  if(row.status==="analyzing")notes.push("Forced alignment is running locally. The feedback will update automatically.");
  $("notes").replaceChildren(...notes.map(n=>el("li",n)));
  const phase=f.phase_feedback;
  $("phrase-feedback").hidden=!phase;
  if(phase){
    $("phase-method").textContent=phase.method+" Mean absolute onset difference: "+seconds(phase.mean_absolute_onset_error_seconds)+". Positive means later than the reference.";
    $("phrase-table").replaceChildren(...phase.phrases.map(x=>{
      const tr=el("tr");
      tr.append(el("td",x.source_groups.join("–")),el("td",seconds(x.reference_start)),
                el("td",seconds(x.recorded_relative_to_reference_seconds)),el("td",signed(x.estimated_delay_seconds),x.estimated_delay_seconds>.25?"late":x.estimated_delay_seconds<-.25?"early":""),
                el("td",Number.isFinite(x.duration_difference_seconds)?signed(x.duration_difference_seconds):"—"),
                el("td",x.evidence?(x.evidence.low_evidence?"Low evidence":"Candidate"):"Count only"));
      return tr;
    }));
  }
}
function drawTakes(){
  $("take-count").textContent=String(rows.length);
  const container=$("takes");container.replaceChildren();
  if(!rows.length){container.append(el("p","No recordings yet.","empty"));return;}
  for(const [index,row] of rows.entries()){
    const box=el("button",undefined,"take"+(reviewing===row.id?" active":""));
    box.type="button";box.setAttribute("aria-label","Review attempt "+(rows.length-index));
    const info=el("div");info.append(el("div","Attempt "+(rows.length-index),"take-title"),
      el("p",new Date(row.created_at).toLocaleString(undefined,{dateStyle:"medium",timeStyle:"short"})),
      el("p",seconds(row.feedback.duration_seconds)+" · "+(row.metadata.mode==="accompaniment"?"Accompaniment":"Reference")));
    const mark=el("span",row.id===selected?"Chosen":row.status==="analyzing"?"Analyzing…":"Review",row.id===selected?"selected-mark":"");
    box.append(info,mark);
    box.addEventListener("click",()=>{reviewing=row.id;drawTakes();drawFeedback();});
    container.append(box);
  }
}
async function reloadTakes(){
  if(!config)return;
  const data=await api("/api/takes");
  rows=data.takes;selected=data.selected;
  if(!rows.some(r=>r.id===reviewing))reviewing=selected||rows[0]?.id||null;
  drawTakes();drawFeedback();
  clearTimeout(lastPoll);
  if(rows.some(r=>r.status==="analyzing"))lastPoll=setTimeout(()=>reloadTakes().catch(e=>showError(e.message)),3000);
}
async function init(){
  try{
    config=await api("/api/config");
    $("song").textContent=config.title;
    $("song-info").textContent=fmt(config.duration_seconds)+" reference · "+config.cues.length+" lyric groups · "+
      (config.forced_alignment?"Forced alignment enabled":"Pause-based feedback");
    if(!config.has_accompaniment)$("source").querySelector('[value="accompaniment"]').remove();
    for(const track of config.tracks){
      visibleTracks.add(track);
      const label=el("label");const input=el("input");input.type="checkbox";input.checked=true;
      label.append(input,document.createTextNode(track.replace(/_/g," ")));$("track-controls").append(label);
      input.addEventListener("change",()=>{
        if(input.checked)visibleTracks.add(track);
        else if(visibleTracks.size>1)visibleTracks.delete(track);else input.checked=true;
        document.querySelectorAll(".line").forEach(line=>line.hidden=!visibleTracks.has(line.dataset.track));
      });
    }
    drawLyrics();ref.volume=.7;setTrack();lockControls();await reloadTakes();
  }catch(e){showError(e.message);}
}
$("source").addEventListener("change",setTrack);
$("volume").addEventListener("input",()=>{ref.volume=Number($("volume").value)/100;$("volume-value").textContent=$("volume").value+"%";});
$("listen").addEventListener("click",async()=>{
  if(state!=="idle")return;
  $("take-audio").pause();
  try{if(!ref.paused)ref.pause();else{if(ref.ended)ref.currentTime=0;await ref.play();}}catch(e){showError(e.message);}
});
$("restart").addEventListener("click",()=>{if(state==="idle"){ref.pause();ref.currentTime=0;updateLyrics(0);}});
ref.addEventListener("playing",()=>{
  $("listen").textContent="Pause";
  if(state==="recording"&&referenceOffset===null)referenceOffset=(performance.now()-recordStart)/1000-ref.currentTime;
});
ref.addEventListener("pause",()=>{$("listen").textContent="Listen";});
ref.addEventListener("ended",()=>{if(state==="recording")$("record-status").textContent="Reference finished. Finish singing and stop the recording.";});
ref.addEventListener("error",()=>showError("Reference playback failed. Check audio format and local file."));
$("record").addEventListener("click",()=>{if(state==="idle")void startRecording();else if(state==="preparing")cancelPreparation();else if(state==="recording")stopRecording();});
$("refresh").addEventListener("click",()=>reloadTakes().catch(e=>showError(e.message)));
$("choose").addEventListener("click",async()=>{
  try{await api("/api/takes/"+reviewing+"/select",{method:"POST",headers:{"X-Studio-Token":config.token}});await reloadTakes();}catch(e){showError(e.message);}
});
$("take-audio").addEventListener("play",()=>{if(state!=="idle")$("take-audio").pause();else ref.pause();});
window.addEventListener("beforeunload",e=>{if(state!=="idle"||recoverUrl){e.preventDefault();e.returnValue="";}});
requestAnimationFrame(tick);void init();
