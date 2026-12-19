(()=>{
  if(location.origin!=="https://app.cvat.ai" || location.pathname!=="/tasks/2845121/jobs/4840523")return;
  const existing=document.querySelector("#cube-inspection");
  if(existing){existing.hidden=false;return}
  const host=document.createElement("aside");
  host.id="cube-inspection";host.style.cssText="position:fixed;right:12px;top:52px;width:min(348px,94vw);z-index:2147483647";
  document.body.append(host);
  const root=host.attachShadow({mode:"closed"});
  root.innerHTML=`<style>
    :host{color-scheme:dark}section{box-sizing:border-box;background:#151b21;color:#eef2f6;padding:12px;border:1px solid #475966;border-radius:10px;font:13px/1.4 system-ui;max-height:82vh;overflow:auto;box-shadow:0 3px 14px #0004}
    header,.line,.actions{display:flex;align-items:center;gap:8px}header{justify-content:space-between}
    b{font-size:14px}#context{color:#adbcc7;margin:6px 0}button,input{font:inherit;border-radius:5px;color:inherit}
    input{min-width:0;background:#101519;border:1px solid #45525c;padding:6px}#cmd{flex:1}
    button{background:#28343d;border:1px solid #45525c;padding:4px 8px;cursor:pointer}button:disabled{opacity:.5}
    canvas{width:100%;display:block;touch-action:none;cursor:crosshair}
    details{margin:6px 0}summary{cursor:pointer;color:#bfccd4}#token{width:90%}
    progress{width:100%;height:5px;accent-color:#64d6a7}.actions{margin-top:8px}
    [role=status]{min-height:1.4em;margin:6px 0}#saved{color:#a9dbc7}
  </style><section aria-label="Annotation agent"><header><b>Annotation agent</b><button id="close" aria-label="Hide panel">×</button></header>
  <p id="context">Task 2845121 · Job 4840523</p>
  <div class="line"><input id="cmd" aria-label="Command" placeholder="Track the cube"><button id="mic">Record command</button></div>
  <details id="selection"><summary>Select or review the cube</summary><p>Draw a tight box on frame 0.</p><canvas width="640" height="480"></canvas>
  <label id="review" hidden>Review frame <input id="slide" type="range" min="0" max="15" value="0"><output></output></label></details>
  <details id="connection"><summary>Worker connection</summary><p id="run-ref" hidden></p><input aria-label="Worker token" type="password" autocomplete="off" id="token"></details>
  <div class="actions"><button id="run" disabled>Run / resume</button><button id="stop" disabled>Stop</button><span id="saved"></span></div>
  <progress max="16" value="0" aria-label="Frames inspected"></progress><p role="status" aria-live="polite">Select the cube to prepare a read-only track.</p></section>`;
  const el=s=>root.querySelector(s), canvas=el("canvas"),ctx=canvas.getContext("2d");
  const path=location.pathname, controller=new AbortController(), say=s=>el("[role=status]").textContent=s;
  let seed, start, busy=false, first;
  let stopping=false, reviewed=[], scores;
  const outline=document.createElement("canvas");
  outline.width=640;outline.height=480;outline.setAttribute("aria-hidden","true");
  let overlayKey="", priorImage=null;
  const probe=document.createElement("canvas");probe.width=32;probe.height=24;
  const small=probe.getContext("2d",{willReadFrequently:true});
  function syncOverlay(){
    const bg=document.querySelector("#cvat_canvas_background");
    const input=document.querySelector(".cvat-player-frame-selector input");
    const frame=input && /^\d+$/.test(input.value) ? Number(input.value) : -1;
    el("#context").textContent="Task 2845121 · Job 4840523"+(frame>=0?" · Frame "+frame:"");
    const item=reviewed[frame];
    if(host.hidden||!(bg instanceof HTMLCanvasElement)||bg.width!==640||bg.height!==480||!item?.box||document.activeElement===input){
      outline.remove();return;
    }
    // Match the page raster to the inspected pixels before showing the proposal.
    small.drawImage(bg,0,0,32,24);
    let observed;
    try{observed=small.getImageData(0,0,32,24).data}catch{outline.remove();return}
    let diff=0;for(let i=0;i<observed.length;i+=4)diff+=Math.abs(observed[i]-item.sample[i]);
    if(diff/(32*24)>2){outline.remove();return}
    const style=getComputedStyle(bg);
    outline.style.cssText="position:absolute;pointer-events:none;z-index:2;background:transparent";
    for(const prop of ["left","top","width","height","transform","transformOrigin","visibility","display"])outline.style[prop]=style[prop];
    if(outline.parentElement!==bg.parentElement)bg.after(outline);
    const key=frame+"/"+item.box.join(",");
    if(key!==overlayKey||priorImage!==bg){
      const pen=outline.getContext("2d"),[x,y,r,b]=item.box;pen.clearRect(0,0,640,480);
      pen.strokeStyle="#39ebaf";pen.lineWidth=2;pen.strokeRect(x,y,r-x,b-y);
      pen.fillStyle="#16252b";pen.fillRect(x,y-17,42,17);pen.fillStyle="#fff";pen.font="12px system-ui";pen.fillText("cube",x+4,y-4);
      overlayKey=key;priorImage=bg;
    }
  }
  function toggle(){host.hidden=!host.hidden;if(host.hidden)outline.remove()}
  let held=false, keyCapture=false, lastRight=0;
  function hotkey(e){
    if(!e.ctrlKey||!e.altKey||e.repeat)return;
    if(e.code==="KeyJ"){e.preventDefault();toggle()}
    if(e.code==="KeyK"&&!busy&&!mic.disabled&&rec?.state!=="recording"){e.preventDefault();host.hidden=false;held=true;keyCapture=true;mic.click()}
  }
  document.addEventListener("keydown",hotkey,{signal:controller.signal});
  function release(){
    held=false;
    if(keyCapture&&rec?.state==="recording")rec.stop();
  }
  document.addEventListener("keyup",e=>{if(e.code==="KeyK")release()},{signal:controller.signal});
  window.addEventListener("blur",release,{signal:controller.signal});
  document.addEventListener("pointerdown",e=>{
    if(e.button!==2||!e.target.closest?.("#cvat_canvas_wrapper"))return;
    const now=performance.now();if(lastRight&&now-lastRight<400){toggle();lastRight=0}else lastRight=now;
  },{signal:controller.signal});
  let runId=null;
  async function request(type, fields={}){
    const result=await chrome.runtime.sendMessage({type,run_id:runId,token:el("#token").value,...fields});
    if(!result || result.error)throw Error(result?.error || "Worker unavailable");
    return result;
  }
  async function pause(){
    stopping=true;
    el("#stop").disabled=true;
    try{if(runId)await request("pause")}catch(error){say(error.message);stopping=false;el("#stop").disabled=false}
  }
  el("#stop").onclick=pause;
  function close(){controller.abort();outline.remove();clearInterval(timer);first?.close();host.remove()}
  const timer=setInterval(()=>{if(location.pathname!==path)close();else syncOverlay()},150);
  el("#close").onclick=toggle;
  async function image(i){
    if(location.pathname!==path)throw Error("Job changed");
    const r=await fetch("/api/tasks/2845121/data?type=frame&quality=original&number="+i,
      {credentials:"same-origin",redirect:"error",signal:controller.signal});
    if(!r.ok)throw Error("CVAT frame HTTP "+r.status);
    return r.blob()
  }
  function draw(pic,box){ctx.drawImage(pic,0,0);if(box){ctx.strokeStyle="#00ffff";ctx.lineWidth=3;ctx.strokeRect(box[0],box[1],box[2]-box[0],box[3]-box[1])}}
  function point(e){const r=canvas.getBoundingClientRect();return [Math.round(Math.min(1,Math.max(0,(e.clientX-r.left)/r.width))*640),Math.round(Math.min(1,Math.max(0,(e.clientY-r.top)/r.height))*480)]}
  function rect(end){return [Math.min(start[0],end[0]),Math.min(start[1],end[1]),Math.max(start[0],end[0]),Math.max(start[1],end[1])]}
  // Keep only non-secret selection state in tab session storage for browser reload.
  const key="harness.printed-cube.v1."+path;
  const runKey=key+".submission";
  runId=localStorage.getItem(runKey);
  image(0).then(createImageBitmap.bind(window)).then(pic=>{
    if(controller.signal.aborted){pic.close();return}
    first=pic;seed=JSON.parse(sessionStorage.getItem(key)||"null");draw(first,seed);el("#run").disabled=!seed && !runId
  }).catch(e=>say(e.message));
  canvas.onpointerdown=e=>{if(!busy&&first&&e.button===0){start=point(e);canvas.setPointerCapture(e.pointerId);draw(first)}};
  canvas.onpointermove=e=>{if(start)draw(first,rect(point(e)))};
  canvas.onpointercancel=()=>{start=null;if(first)draw(first,seed)};
  canvas.onpointerup=e=>{if(!start)return;runId=null;el("#run-ref").hidden=true;localStorage.removeItem(runKey);reviewed=[];scores=null;el("#saved").textContent="";el("progress").value=0;el("#review").hidden=true;seed=rect(point(e));start=null;draw(first,seed);sessionStorage.setItem(key,JSON.stringify(seed));el("#run").disabled=false};
  async function wavFromRecording(blob) {
  const context = new AudioContext();
  try {
    const decoded = await context.decodeAudioData(await blob.arrayBuffer());
    if (decoded.duration < 0.1 || decoded.duration > 10) throw new Error("Record a command between 0.1 and 10 seconds.");
    const offline = new OfflineAudioContext(1, Math.ceil(decoded.duration * 16000), 16000);
    const source = offline.createBufferSource();
    source.buffer = decoded;
    source.connect(offline.destination);
    source.start();
    const samples = (await offline.startRendering()).getChannelData(0);
    const output = new DataView(new ArrayBuffer(44 + samples.length * 2));
    const tag = (offset, value) => Array.from(value).forEach((char, i) => output.setUint8(offset + i, char.charCodeAt(0)));
    tag(0, "RIFF"); output.setUint32(4, 36 + samples.length * 2, true); tag(8, "WAVE");
    tag(12, "fmt "); output.setUint32(16, 16, true); output.setUint16(20, 1, true);
    output.setUint16(22, 1, true); output.setUint32(24, 16000, true);
    output.setUint32(28, 32000, true); output.setUint16(32, 2, true); output.setUint16(34, 16, true);
    tag(36, "data"); output.setUint32(40, samples.length * 2, true);
    samples.forEach((value, i) => output.setInt16(44 + i * 2, Math.max(-1, Math.min(1, value)) * 32767, true));
    return output.buffer;
  } finally {
    await context.close();
  }
}


  let rec;
  const mic=el("#mic");
  controller.signal.addEventListener("abort",()=>{if(rec?.state==="recording")rec.stop()});
  mic.onclick=async()=>{
    if(rec?.state==="recording"){rec.stop();return}
    let stream;
    try{
      if(!el("#token").value)throw Error("Enter the worker token first");
      mic.disabled=true;
      stream=await navigator.mediaDevices.getUserMedia({audio:true});
      if(controller.signal.aborted){stream.getTracks().forEach(t=>t.stop());return}
      if(keyCapture&&!held){stream.getTracks().forEach(t=>t.stop());keyCapture=false;mic.disabled=false;return}
      rec=new MediaRecorder(stream);
      const parts=[];
      const stop=setTimeout(()=>{if(rec.state==="recording")rec.stop()},8000);
      rec.ondataavailable=e=>parts.push(e.data);
      rec.onstop=async()=>{
        keyCapture=false;clearTimeout(stop);stream.getTracks().forEach(t=>t.stop());mic.disabled=true;
        try{
          if(controller.signal.aborted)return;
          const wav=new Uint8Array(await wavFromRecording(new Blob(parts,{type:rec.mimeType})));
          let bytes="";for(const n of wav)bytes+=String.fromCharCode(n);
          const out=await chrome.runtime.sendMessage({type:"speech",token:el("#token").value,wav:btoa(bytes)});
          if(!out?.transcript)throw Error(out?.error||"Command not recognized");
          el("#cmd").value=out.transcript;say("Review the transcript and select Run / resume.");
        }catch(e){say(e.message)}finally{mic.textContent="Record command";mic.disabled=false}
      };
      rec.start();mic.textContent="Stop recording";mic.disabled=false;
    }catch(e){keyCapture=false;stream?.getTracks().forEach(t=>t.stop());say(e.message);mic.disabled=false}
  };
  el("#run").onclick=async()=>{
    if(busy||(!seed&&!runId)||rec?.state==="recording"||mic.disabled)return;
    busy=true;stopping=false;el("#stop").disabled=false;el("#run").disabled=true;mic.disabled=true;
    try{
      if(!el("#token").value)throw Error("Enter the worker token first");
      el("#selection").open=false;el("#connection").open=false;
      el("#review").hidden=true;
      if(!runId){
        const command=el("#cmd").value;
        if(command.trim().toLowerCase().replace(/\.$/,"")!=="track the cube")throw Error("Supported command: track the cube");
        const blob=await image(0);
        const imageData=await new Promise((resolve,reject)=>{
          const reader=new FileReader();reader.onload=()=>resolve(reader.result.split(",")[1]);reader.onerror=reject;reader.readAsDataURL(blob);
        });
        if(controller.signal.aborted||location.pathname!==path)return;
        const submitted=await request("submit",{spec:{job:"2845121/4840523",command,seed,image:imageData}});
        runId=submitted.run_id;localStorage.setItem(runKey,runId);
      }
      let state=await request("status");
      if(state.spec.job!=="2845121/4840523" || state.run_id!==runId)throw Error("Run does not match this job");
      el("#run-ref").hidden=false;el("#run-ref").textContent="Run "+state.run_id;
      seed=state.spec.seed;
      el("#cmd").value=state.spec.command;
      if(stopping)state=await request("pause");
      else if(state.status==="paused")state=await request("resume");
      while(!controller.signal.aborted && location.pathname===path){
        el("#saved").textContent=state.processed+"/16 journaled";
        el("progress").value=state.processed;
        for(const out of state.results.slice(reviewed.length)){
          const blob=await image(out.frame),pic=await createImageBitmap(blob);
          try{
            const thumb=document.createElement("canvas");thumb.width=32;thumb.height=24;
            const small=thumb.getContext("2d");small.drawImage(pic,0,0,32,24);
            reviewed.push({blob,box:out.box,sample:small.getImageData(0,0,32,24).data});
            draw(pic,out.box);if(out.scores)scores=out.scores;
          }finally{pic.close()}
        }
        if(state.status==="paused"){say("Stopped after "+state.processed+"/16 frames. Run / resume continues this selection.");return}
        if(state.status==="failed"||state.status==="cancelled")throw Error("Worker "+state.status);
        if(state.status==="prepared")break;
        say("Tracking · "+state.processed+" of 16 frames");
        await new Promise(resolve=>setTimeout(resolve,100));
        if(controller.signal.aborted||location.pathname!==path)return;
        state=await request("status");
      }
      if(controller.signal.aborted||location.pathname!==path)return;
      const visible=reviewed.filter(item=>item.box).length;
      say(visible+"/16 suggestions · Mean box IoU "+scores.mean_box_iou.toFixed(3)+" on "+scores.scored_frames+" reference frames · "+scores.at_50+" at IoU ≥ 0.5. No annotations saved.");
      el("#review").hidden=false;
      const slide=el("#slide");slide.value=15;el("output").value="15";
      slide.oninput=async()=>{const i=Number(slide.value);const item=reviewed[i];const pic=await createImageBitmap(item.blob);
        if(Number(slide.value)===i && !busy){draw(pic,item.box);el("output").value=i}pic.close()};
    }catch(e){say(e.message)}finally{busy=false;mic.disabled=false;el("#stop").disabled=true;el("#run").disabled=false}
  }
})();
