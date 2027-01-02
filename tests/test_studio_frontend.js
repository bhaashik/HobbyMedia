/* Dependency-free recording-state smoke test with simulated browser APIs.
   This is not a real microphone, browser, codec or acoustic test. */
"use strict";
const test=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const vm=require("node:vm");
const path=require("node:path");

class Element {
  constructor(tag="div"){
    this.tagName=tag;this.children=[];this.dataset={};this.hidden=false;this.disabled=false;
    this.textContent="";this.value="";this.events={};this.currentTime=0;
    this.paused=true;this.ended=false;this.scrollTop=0;this.clientHeight=300;this.offsetHeight=80;
    const set=new Set();this.classList={add:x=>set.add(x),remove:x=>set.delete(x),
      toggle:(x,value)=>value?set.add(x):set.delete(x),contains:x=>set.has(x)};
  }
  append(...items){this.children.push(...items);}
  replaceChildren(...items){this.children=items;}
  addEventListener(name,fn){(this.events[name]??=[]).push(fn);}
  emit(name){for(const fn of this.events[name]||[])fn({});}
  setAttribute(){}
  querySelector(){return {remove(){}};}
  getBoundingClientRect(){return {top:0};}
  scrollTo(data){this.scrollTop=data.top;}
  load(){}
  play(){this.paused=false;this.emit("playing");this.emit("play");return Promise.resolve();}
  pause(){this.paused=true;this.emit("pause");}
}
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
async function until(fn,timeout=2000){
  const end=Date.now()+timeout;
  while(Date.now()<end){if(fn())return;await delay(5);}
  throw Error("Timed out waiting for state");
}
test("recording UI: load, countdown, capture, save, feedback and selection",async()=>{
  const dom=new Map();
  const get=id=>{if(!dom.has(id))dom.set(id,new Element());return dom.get(id);};
  get("source").value="reference";
  get("latency").value="0";get("volume").value="70";
  const cfg={title:"Synthetic session",tracks:["roman","english"],duration_seconds:3,
    cues:[{source_groups:[1],start:0,text:{roman:"First",english:"First meaning"}},
          {source_groups:[2],start:1.5,text:{roman:"Second",english:"Second meaning"}}],
          has_accompaniment:true,forced_alignment:false,max_seconds:900,token:"test"};
  const takes=[];let selected=null,stopped=false,posted=null;
  const fakeFetch=async (url,options={})=>{
    let data;
    if(url==="/api/config")data=cfg;
    else if(url==="/api/takes"&&options.method==="POST"){
      posted=JSON.parse(options.headers["X-Recording-Metadata"]);
      assert.equal(options.headers["X-Studio-Token"],"test");
      assert.ok(options.body.size>0);
      data={id:"a".repeat(32),created_at:"2027-01-02T00:00:00Z",status:"ready",
        metadata:posted,feedback:{duration_seconds:3,duration_difference_seconds:.1,rms_dbfs:-19,
          activity_sections:2,reference_groups:2,estimated_quiet_seconds:.5,sample_peak_dbfs:-4,
          notes:["Synthetic feedback"],timing_note:"Estimated",phase_feedback:null}};
      takes.unshift(data);
    }else if(url==="/api/takes")data={takes,selected};
    else if(url.endsWith("/select")){selected=takes[0].id;data={selected};}
    else throw Error("Unexpected endpoint "+url);
    return {ok:true,json:async()=>data};
  };
  const track={stop(){stopped=true;},getSettings(){return {autoGainControl:false}}};
  class FakeRecorder{
    static isTypeSupported(){return true;}
    constructor(stream,opts){this.state="inactive";this.mimeType=opts.mimeType;}
    start(){this.state="recording";queueMicrotask(()=>this.onstart());}
    stop(){this.state="inactive";queueMicrotask(()=>{
      this.ondataavailable({data:new Blob(["synthetic microphone bytes"],{type:"audio/webm"})});
      this.onstop();
    });}
  }
  class FakeAudioContext{
    createAnalyser(){return {fftSize:2048};}
    createMediaStreamSource(){return {connect(){}};}
    async resume(){}
    async close(){}
  }
  const context={document:{getElementById:get,createElement:t=>new Element(t),createTextNode:s=>s,querySelectorAll:()=>[]},
    navigator:{mediaDevices:{getUserMedia:async()=>({getTracks:()=>[track],getAudioTracks:()=>[track]})}},
    window:{MediaRecorder:FakeRecorder,AudioContext:FakeAudioContext,addEventListener(){}},MediaRecorder:FakeRecorder,
    Blob,URL,performance,fetch:fakeFetch,requestAnimationFrame(){},confirm:()=>true,
    console,queueMicrotask,setTimeout:(fn,ms)=>setTimeout(fn,ms===1000?0:ms),clearTimeout};
  vm.createContext(context);
  vm.runInContext(fs.readFileSync(path.join(__dirname,"../src/hobby_media/studio_ui/app.js"),"utf8"),context);
  await until(()=>get("song").textContent==="Synthetic session");
  assert.equal(get("lyrics").children.length,2);
  get("source").value="accompaniment";get("source").emit("change");
  get("record").emit("click");
  await until(()=>get("record-label").textContent==="Stop recording");
  get("reference").currentTime=3;
  get("record").emit("click");
  await until(()=>get("record-indicator").textContent==="Saved");
  assert.equal(posted.mode,"accompaniment");
  assert.equal(posted.reference_played_seconds,3);
  assert.ok(stopped);
  assert.equal(get("take-count").textContent,"1");
  assert.equal(get("feedback").hidden,false);
  get("choose").emit("click");
  await until(()=>get("choose").textContent==="Chosen take");
  assert.equal(selected,takes[0].id);
  assert.equal(get("recover").hidden,true);
});
