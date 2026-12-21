/*
 * Cube inspection HUD.
 *
 * Server-owned: the panel submits once and polls the run. Closing the tab
 * stops polling only; reopening the same job shows the same run. The job is
 * resolved from the URL and the worker's allowlist, never hard-coded.
 *
 * The overlay is presentation only: it is drawn from the raw-frame box the
 * server returned, mapped through the CVAT canvas CSS transform, and hidden
 * whenever the displayed raster does not match the inspected frame.
 */
(()=>{
  const match=/^\/tasks\/(\d+)\/jobs\/(\d+)/.exec(location.pathname);
  if(location.origin!=="https://app.cvat.ai"||!match)return;
  const [,taskId,jobId]=match, jobKey=taskId+"/"+jobId;
  const existing=document.querySelector("#cube-inspection");
  if(existing){existing.hidden=false;return}

  const host=document.createElement("aside");
  // Centered by default; the annotator can drag it anywhere and the spot is remembered.
  host.id="cube-inspection";
  const savedPos=JSON.parse(sessionStorage.getItem("harness.hud.pos."+jobKey)||"null");
  host.style.cssText="position:fixed;width:min(348px,94vw);z-index:2147483647;"+
    (savedPos?`left:${savedPos.left}px;top:${savedPos.top}px`
             :"left:50%;top:50%;transform:translate(-50%,-50%)");
  document.body.append(host);
  const root=host.attachShadow({mode:"closed"});
  root.innerHTML=`<style>
    :host{color-scheme:dark}section{background:#17212a;color:#eff3f5;padding:12px;border:1px solid #506371;border-radius:9px;font:13px system-ui;max-height:80vh;overflow:auto;box-shadow:0 0 18px 2px #39ebaf55,0 8px 28px #0006}
    header,.actions{display:flex;align-items:center;justify-content:space-between;gap:6px}
    header{cursor:move;user-select:none}
    canvas{width:100%;display:block;touch-action:none;cursor:crosshair}input,button{font:inherit}
    button,input,select{border:1px solid #5b6f7b;border-radius:4px;background:#24323e;color:inherit;padding:5px}
    button:disabled{opacity:.55}label{display:block;margin:6px 0}#cmd{width:62%}progress{width:100%}
    [role=status]{min-height:1.3em;margin:6px 0 0}
  </style><section>
  <header title="Drag to move"><b id="title">Inspection</b><button id="close" title="Hide (Ctrl+Alt+J)">Hide</button></header>
  <p id="hint">Checking this job…</p>
  <canvas width="640" height="480"></canvas>
  <label>Command <input id="cmd" placeholder="speak or type the command"></label>
  <label>Worker token <input type="password" autocomplete="off" id="token"></label>
  <label>Speech recognition <select id="speech-provider"><option value="local">Local worker · English</option><option value="sarvam">Sarvam · audio sent to cloud</option></select></label>
  <label>Speech language <select id="speech-language"><option value="auto">Detect English / Hindi / mixed</option><option value="en-IN">English</option><option value="hi-IN">Hindi</option></select></label>
  <label><input type="checkbox" id="spoken-replies"> Spoken replies via browser voice</label>
  <div class="actions"><button id="mic">Record command</button><button id="run" disabled>Run / resume</button><button id="stop" disabled>Stop</button></div>
  <progress max="16" value="0" aria-label="Frames processed"></progress>
  <label id="review" hidden>Review frame <input id="slide" type="range" min="0" max="0" value="0"><output></output></label>
  <p role="status" aria-live="polite"></p></section>`;

  const el=s=>root.querySelector(s), canvas=el("canvas"), ctx=canvas.getContext("2d");
  const path=location.pathname, controller=new AbortController();
  const say=s=>el("[role=status]").textContent=s;
  function speak(english,hindi){
    if(!el("#spoken-replies").checked||!("speechSynthesis" in window))return;
    window.speechSynthesis.cancel();
    const useHindi=el("#speech-language").value==="hi-IN";
    const utterance=new SpeechSynthesisUtterance(useHindi?hindi:english);
    utterance.lang=useHindi?"hi-IN":"en-IN";
    window.speechSynthesis.speak(utterance);
  }
  let job, seed, start, busy=false, first, firstBlob, stopping=false, runId, poll, reviewed=[], scores, permitted=[], pending=null;

  async function call(msg){
    const out=await chrome.runtime.sendMessage(msg);
    if(!out||out.error)throw Error(out?.error||"Worker unavailable");
    return out;
  }

  // -- overlay: only when the shown raster matches the inspected frame ----
  const outline=document.createElement("canvas");
  outline.width=640;outline.height=480;outline.setAttribute("aria-hidden","true");
  let overlayKey="", priorImage=null;
  const probe=document.createElement("canvas");probe.width=32;probe.height=24;
  const small=probe.getContext("2d",{willReadFrequently:true});
  function syncOverlay(){
    const bg=document.querySelector("#cvat_canvas_background");
    const input=document.querySelector(".cvat-player-frame-selector input");
    const frame=input&&/^\d+$/.test(input.value)?Number(input.value):-1;
    const item=reviewed[frame];
    if(host.hidden||!(bg instanceof HTMLCanvasElement)||bg.width!==640||bg.height!==480||
       !item?.box||document.activeElement===input){
      outline.remove();return;  // alignment uncertain: hide rather than mislead
    }
    small.drawImage(bg,0,0,32,24);
    let observed;
    try{observed=small.getImageData(0,0,32,24).data}catch{outline.remove();return}
    let diff=0;for(let i=0;i<observed.length;i+=4)diff+=Math.abs(observed[i]-item.sample[i]);
    if(diff/(32*24)>2){outline.remove();return}
    const style=getComputedStyle(bg);
    outline.style.cssText="position:absolute;pointer-events:none;z-index:2;background:transparent";
    for(const prop of ["left","top","width","height","transform","transformOrigin","visibility","display"])
      outline.style[prop]=style[prop];
    if(outline.parentElement!==bg.parentElement)bg.after(outline);
    const key=frame+"/"+item.box.join(",");
    if(key!==overlayKey||priorImage!==bg){
      const pen=outline.getContext("2d"),[x,y,r,b]=item.box;pen.clearRect(0,0,640,480);
      pen.strokeStyle="#39ebaf";pen.lineWidth=2;pen.strokeRect(x,y,r-x,b-y);
      pen.fillStyle="#16252b";pen.fillRect(x,y-17,52,17);pen.fillStyle="#fff";
      pen.font="12px system-ui";pen.fillText("cube",x+4,y-4);
      overlayKey=key;priorImage=bg;
    }
  }

  // -- summoning ---------------------------------------------------------
  function toggle(){host.hidden=!host.hidden;if(host.hidden)outline.remove()}
  let held=false,keyCapture=false,lastRight=0;
  function hotkey(e){
    if(!e.ctrlKey||!e.altKey||e.repeat)return;
    if(e.code==="KeyJ"){e.preventDefault();toggle()}
    if(e.code==="KeyK"&&!busy&&!mic.disabled&&rec?.state!=="recording"){
      e.preventDefault();host.hidden=false;held=true;keyCapture=true;mic.click();
    }
  }
  document.addEventListener("keydown",hotkey,{signal:controller.signal});
  document.addEventListener("keyup",e=>{if(e.code==="KeyK")release()},{signal:controller.signal});
  window.addEventListener("blur",release,{signal:controller.signal});
  document.addEventListener("pointerdown",e=>{
    if(e.button!==2||!e.target.closest?.("#cvat_canvas_wrapper"))return;
    const now=performance.now();
    if(lastRight&&now-lastRight<400){toggle();lastRight=0}else lastRight=now;
  },{signal:controller.signal});
  function release(){held=false;if(keyCapture&&rec?.state==="recording")rec.stop()}

  // -- lifecycle ---------------------------------------------------------
  function close(){
    controller.abort();outline.remove();clearInterval(timer);clearInterval(poll);
    if("speechSynthesis" in window)window.speechSynthesis.cancel();
    first?.close();host.remove();
  }
  const timer=setInterval(()=>{if(location.pathname!==path)close();else syncOverlay()},150);
  el("#close").onclick=toggle;
  // Drag the header to move the HUD; clamp to the viewport and remember the spot.
  (()=>{
    const header=root.querySelector("header");
    let grab=null;
    header.addEventListener("pointerdown",e=>{
      if(e.button!==0||e.target.closest("button"))return;
      const r=host.getBoundingClientRect();
      grab={dx:e.clientX-r.left,dy:e.clientY-r.top};
      host.style.transform="none";host.style.left=r.left+"px";host.style.top=r.top+"px";
      header.setPointerCapture(e.pointerId);
    },{signal:controller.signal});
    header.addEventListener("pointermove",e=>{
      if(!grab)return;
      const w=host.offsetWidth, h=host.offsetHeight;
      const left=Math.min(Math.max(0,e.clientX-grab.dx),Math.max(0,innerWidth-w));
      const top=Math.min(Math.max(0,e.clientY-grab.dy),Math.max(0,innerHeight-h));
      host.style.left=left+"px";host.style.top=top+"px";
    },{signal:controller.signal});
    header.addEventListener("pointerup",e=>{
      if(!grab)return;
      grab=null;
      sessionStorage.setItem("harness.hud.pos."+jobKey,JSON.stringify(
        {left:parseFloat(host.style.left),top:parseFloat(host.style.top)}));
      header.releasePointerCapture(e.pointerId);
    },{signal:controller.signal});
  })();

  // -- the job comes from the worker's allowlist --------------------------
  async function initJob(){
    if(!el("#token").value){
      el("#hint").textContent="Enter the worker token to load the permitted jobs.";
      el("#title").textContent="Inspection · token required";
      return;
    }
    try{
      const out=await call({type:"jobs",token:el("#token").value});
      permitted=out.jobs||[];
    }catch{
      // Older workers have no /jobs; fall back to the single configured job.
      permitted=[];
    }
    job=permitted.find(j=>j.task_id===Number(taskId)&&j.job_id===Number(jobId));
    if(!job){
      el("#hint").textContent=permitted.length
        ? "This CVAT job is not in the worker's permitted list."
        : "This job is not permitted by the worker.";
      el("#title").textContent="Inspection · not permitted";
      return;
    }
    el("#title").textContent="Inspection · "+job.label;
    el("#hint").textContent=`Frames ${job.frame_start}–${job.frame_end-1} · command “${job.command}”`;
    el("progress").max=job.frame_end-job.frame_start;
    el("#cmd").placeholder=job.command;
    const key="harness.selection.v2."+jobKey;
    seed=JSON.parse(sessionStorage.getItem(key)||"null");
    runId=sessionStorage.getItem("harness.run."+jobKey);
    await loadFrame(job.frame_start);
    el("#run").disabled=!first;
  }
  async function loadFrame(i){
    const r=await fetch(`/api/tasks/${taskId}/data?type=frame&quality=original&number=${i}`,
      {credentials:"same-origin",redirect:"error",signal:controller.signal});
    if(!r.ok)throw Error("CVAT frame HTTP "+r.status);
    firstBlob=await r.blob(); first=await createImageBitmap(firstBlob);
    draw(first,seed);
  }
  function draw(pic,box){
    ctx.drawImage(pic,0,0);
    if(box){ctx.strokeStyle="#00ffff";ctx.lineWidth=3;ctx.strokeRect(box[0],box[1],box[2]-box[0],box[3]-box[1])}
  }
  function point(e){
    const r=canvas.getBoundingClientRect();
    return [Math.round(Math.min(1,Math.max(0,(e.clientX-r.left)/r.width))*640),
            Math.round(Math.min(1,Math.max(0,(e.clientY-r.top)/r.height))*480)];
  }
  function rect(end){
    return [Math.min(start[0],end[0]),Math.min(start[1],end[1]),Math.max(start[0],end[0]),Math.max(start[1],end[1])];
  }
  canvas.onpointerdown=e=>{if(!busy&&first&&e.button===0){start=point(e);canvas.setPointerCapture(e.pointerId);draw(first)}};
  canvas.onpointermove=e=>{if(start)draw(first,rect(point(e)))};
  canvas.onpointercancel=()=>{start=null;if(first)draw(first,seed)};
  canvas.onpointerup=e=>{
    if(!start)return;
    reviewed=[];scores=null;runId=null;sessionStorage.removeItem("harness.run."+jobKey);el("progress").value=0;el("#review").hidden=true;
    seed=rect(point(e));start=null;draw(first,seed);
    sessionStorage.setItem("harness.selection.v2."+jobKey,JSON.stringify(seed));
    el("#run").disabled=false;
  };

  // -- microphone (unchanged audio path: 16 kHz mono PCM WAV) ------------
  let rec;
  const mic=el("#mic");
  controller.signal.addEventListener("abort",()=>{if(rec?.state==="recording")rec.stop()});
  mic.onclick=async()=>{
    if(rec?.state==="recording"){rec.stop();return}
    invalidatePlan();
    let stream;
    try{
      if("speechSynthesis" in window)window.speechSynthesis.cancel();
      if(!el("#token").value)throw Error("Enter the worker token first");
      const speechContext=JSON.stringify(seed);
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
          if(controller.signal.aborted||location.pathname!==path)return;
          if(JSON.stringify(seed)!==speechContext)throw Error("Selection changed. Record the command again.");
          const wav=new Uint8Array(await wavFromRecording(new Blob(parts,{type:rec.mimeType})));
          let bytes="";for(const n of wav)bytes+=String.fromCharCode(n);
          const out=await call({type:"speech",token:el("#token").value,wav:btoa(bytes),
            provider:el("#speech-provider").value,language:el("#speech-language").value});
          if(controller.signal.aborted||location.pathname!==path)return;
          if(JSON.stringify(seed)!==speechContext)throw Error("Selection changed. Record the command again.");
          if(!out.transcript)throw Error("Command not recognized");
          el("#cmd").value=out.transcript;
          say(out.translated_to_english ? "Translated to English. Review the command before running." : "Review the transcript and submit.");
          speak("Please review the command before running.", "शुरू करने से पहले कृपया निर्देश की जाँच करें।");
        }catch(e){say(e.message)}finally{mic.textContent="Record command";mic.disabled=false}
      };
      rec.start();mic.textContent="Stop recording";mic.disabled=false;
    }catch(e){keyCapture=false;stream?.getTracks().forEach(t=>t.stop());say(e.message);mic.disabled=false}
  };
  async function wavFromRecording(blob){
    const context=new AudioContext();
    try{
      const decoded=await context.decodeAudioData(await blob.arrayBuffer());
      if(decoded.duration<0.1||decoded.duration>10)throw new Error("Record a command between 0.1 and 10 seconds.");
      const offline=new OfflineAudioContext(1,Math.ceil(decoded.duration*16000),16000);
      const source=offline.createBufferSource();source.buffer=decoded;source.connect(offline.destination);source.start();
      const samples=(await offline.startRendering()).getChannelData(0);
      const output=new DataView(new ArrayBuffer(44+samples.length*2));
      const tag=(o,v)=>Array.from(v).forEach((ch,i)=>output.setUint8(o+i,ch.charCodeAt(0)));
      tag(0,"RIFF");output.setUint32(4,36+samples.length*2,true);tag(8,"WAVE");tag(12,"fmt ");
      output.setUint32(16,16,true);output.setUint16(20,1,true);output.setUint16(22,1,true);
      output.setUint32(24,16000,true);output.setUint32(28,32000,true);
      output.setUint16(32,2,true);output.setUint16(34,16,true);
      tag(36,"data");output.setUint32(40,samples.length*2,true);
      samples.forEach((v,i)=>output.setInt16(44+i*2,Math.max(-1,Math.min(1,v))*32767,true));
      return output.buffer;
    }finally{await context.close()}
  }

  // -- submit once, then the server owns the run --------------------------
  el("#run").onclick=async()=>{
    if(busy||!first||rec?.state==="recording"||mic.disabled)return;
    busy=true;stopping=false;el("#stop").disabled=false;el("#run").disabled=true;mic.disabled=true;
    try{
      const command=el("#cmd").value, token=el("#token").value;
      if(!token)throw Error("Enter the worker token first");
      if(!command.trim())throw Error("Enter or record a command first.");
      const binding=JSON.stringify([jobKey,seed,command,token]);
      const plan=pending?.binding===binding ? pending.plan :
        await call({type:"command",token,spec:{job:jobKey,seed,frame:job.frame_start,command}});
      if(stopping||controller.signal.aborted||location.pathname!==path||
         binding!==JSON.stringify([jobKey,seed,el("#cmd").value,el("#token").value]))return;
      if(plan.action==="clarify"||plan.action==="ask_for_box"){
        pending=null;
        say(plan.message+" Reply with a complete command.");
        speak(plan.message,plan.message_hi||"कृपया घन के चारों ओर बॉक्स बनाएं।");
        return;
      }
      if(plan.action!=="track_preview"||plan.job!==jobKey||
         JSON.stringify(plan.seed)!==JSON.stringify(seed)||
         plan.frame_start!==job.frame_start||plan.frame_end!==job.frame_end-1)
        throw Error(plan.message||"The command could not be validated.");
      if(plan.requires_confirmation&&pending?.binding!==binding){
        pending={binding,plan};
        say("Plan: track the selected cube, frames 0–15, read-only. Click Confirm preview to proceed.");
        speak("Track the cube across all 16 frames? Confirm the preview.",
          "सभी 16 फ्रेम में घन को ट्रैक करें? कृपया पुष्टि करें।");
        return;
      }
      pending=null;
      if(runId){
        const prior=await call({type:"status",token,run_id:runId});
        if(stopping||controller.signal.aborted||location.pathname!==path)return;
        if(prior.status==="paused")await call({type:"resume",token,run_id:runId});
      }else{
        const selection={job:jobKey,seed,frame:job.frame_start};
        await call({type:"selection",token,spec:selection});
        const url=await new Promise((resolve,reject)=>{
          const reader=new FileReader();
          reader.onload=()=>resolve(reader.result);reader.onerror=reject;
          reader.readAsDataURL(firstBlob);
        });
        if(stopping||controller.signal.aborted||location.pathname!==path)return;
        const result=await call({type:"submit",token,spec:{...selection,command:plan.command,image:url.split(",")[1]}});
        runId=result.run_id;
        sessionStorage.setItem("harness.run."+jobKey,runId);
        if(stopping)await call({type:"pause",token,run_id:runId});
      }
      await trackRun();
    }catch(e){say(e.message)}finally{
      busy=false;mic.disabled=false;el("#stop").disabled=true;
      el("#run").disabled=!first;
      el("#run").textContent=pending?"Confirm preview":"Run / resume";
    }
  };
  async function trackRun(){
    while(!controller.signal.aborted && location.pathname===path){
      const s=await call({type:"status",token:el("#token").value,run_id:runId});
      el("progress").value=s.processed;
      say(s.processed+"/"+s.total+" journaled · "+s.status);
      if(s.status==="prepared"){await loadRunFrames(s);return}
      if(s.status==="paused"){say("Stopped after "+s.processed+"/"+s.total+" frames.");return}
      if(["cancelled","failed"].includes(s.status))return;
      await new Promise(resolve=>setTimeout(resolve,100));
    }
  }
  async function loadRunFrames(s){
    // Boxes come from the durable status; frames are fetched exactly once.
    reviewed=[];
    const boxes=s.results;
    for(let i=0;i<Math.min(boxes.length,16);i++){
      const r=await fetch(`/api/tasks/${taskId}/data?type=frame&quality=original&number=${i}`,
        {credentials:"same-origin",redirect:"error",signal:controller.signal});
      const blob=await r.blob();
      const pic=await createImageBitmap(blob);
      const thumb=document.createElement("canvas");thumb.width=32;thumb.height=24;
      const tctx=thumb.getContext("2d");tctx.drawImage(pic,0,0,32,24);
      reviewed.push({blob,box:boxes[i].box,sample:tctx.getImageData(0,0,32,24).data});
      pic.close();
    }
    el("progress").value=reviewed.length;
    const visible=reviewed.filter(item=>item.box).length;
    const score=boxes.at(-1)?.scores;
    say(`${visible}/${reviewed.length} suggestions · Mean box IoU ${score.mean_box_iou.toFixed(3)} on ${score.scored_frames} reference frames · ${score.at_50} at IoU ≥ 0.5. No annotations saved.`);
    speak(`Preview ready. ${visible} of ${reviewed.length} frames have suggestions.`,
      `प्रीव्यू तैयार है। ${reviewed.length} में से ${visible} फ्रेम में सुझाव हैं।`);
    el("#review").hidden=reviewed.length===0;
    const slide=el("#slide");slide.max=Math.max(0,reviewed.length-1);slide.value=slide.max;el("output").value=slide.value;
    slide.oninput=async()=>{
      const i=Number(slide.value),item=reviewed[i];
      if(!item)return;
      const pic=await createImageBitmap(item.blob);
      if(Number(slide.value)===i&&!busy){draw(pic,item.box);el("output").value=i}
      pic.close();
    };
  }
  el("#stop").onclick=async()=>{
    pending=null;
    stopping=true;el("#stop").disabled=true;say("Stopping at frame boundary…");
    if(!runId){say("Stopped before submission.");return;}
    try{await call({type:"pause",token:el("#token").value,run_id:runId});}
    catch(e){say(e.message)}
  };

  function invalidatePlan(){pending=null;el("#run").textContent="Run / resume";}
  el("#cmd").addEventListener("input",invalidatePlan);
  el("#token").addEventListener("input",invalidatePlan);
  canvas.addEventListener("pointerdown",invalidatePlan);
  initJob().catch(e=>say(e.message));
  el("#token").onchange=()=>initJob().catch(e=>say(e.message));
})();
