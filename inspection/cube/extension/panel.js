(()=>{
  if(location.origin!=="https://app.cvat.ai" || location.pathname!=="/tasks/2845121/jobs/4840523" || document.querySelector("#cube-inspection"))return;
  const host=document.createElement("aside");
  host.id="cube-inspection";host.style.cssText="position:fixed;right:8px;bottom:8px;width:min(540px,90vw);z-index:2147483647";
  document.body.append(host);
  const root=host.attachShadow({mode:"closed"});
  root.innerHTML=`<style>section{background:white;color:#161616;padding:12px;border:1px solid #777;font:14px system-ui}canvas{width:100%;touch-action:none}input{max-width:12em}</style><section><button id="close">Close</button> <b>Printed cube inspection</b><p>Draw one box on the first frame. Enter “track the cube” to run or resume.</p><canvas width="640" height="480"></canvas><label>Command <input id="cmd"></label> <label>Worker token <input type="password" id="token"></label> <button id="mic">Record command</button> <button id="run" disabled>Run / resume</button><label id="review" hidden>Review frame <input id="slide" type="range" min="0" max="15" value="0"><output></output></label><p role="status"></p></section>`;
  const el=s=>root.querySelector(s), canvas=el("canvas"),ctx=canvas.getContext("2d");
  const path=location.pathname, controller=new AbortController(), say=s=>el("[role=status]").textContent=s;
  let seed, start, busy=false, first;
  function close(){controller.abort();clearInterval(timer);first?.close();host.remove()}
  const timer=setInterval(()=>{if(location.pathname!==path)close()},200);
  el("#close").onclick=close;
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
  image(0).then(createImageBitmap.bind(window)).then(pic=>{
    if(controller.signal.aborted){pic.close();return}
    first=pic;seed=JSON.parse(sessionStorage.getItem(key)||"null");draw(first,seed);el("#run").disabled=!seed
  }).catch(e=>say(e.message));
  canvas.onpointerdown=e=>{if(!busy&&first&&e.button===0){start=point(e);canvas.setPointerCapture(e.pointerId);draw(first)}};
  canvas.onpointermove=e=>{if(start)draw(first,rect(point(e)))};
  canvas.onpointercancel=()=>{start=null;if(first)draw(first,seed)};
  canvas.onpointerup=e=>{if(!start)return;seed=rect(point(e));start=null;draw(first,seed);sessionStorage.setItem(key,JSON.stringify(seed));el("#run").disabled=false};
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
      rec=new MediaRecorder(stream);
      const parts=[];
      const stop=setTimeout(()=>{if(rec.state==="recording")rec.stop()},8000);
      rec.ondataavailable=e=>parts.push(e.data);
      rec.onstop=async()=>{
        clearTimeout(stop);stream.getTracks().forEach(t=>t.stop());mic.disabled=true;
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
    }catch(e){stream?.getTracks().forEach(t=>t.stop());say(e.message);mic.disabled=false}
  };
  el("#run").onclick=async()=>{
    if(busy||!seed)return;
    busy=true;el("#run").disabled=true;
    try{
      const command=el("#cmd").value,token=el("#token").value;
      if(command.trim().toLowerCase().replace(/\.$/,"")!=="track the cube")throw Error("Supported command: track the cube");
      let visible=0,scores;const reviewed=[];el("#review").hidden=true;
      for(let i=0;i<16;i++){
        const blob=await image(i), pic=await createImageBitmap(blob);
        try{
          const data=await new Promise((res,rej)=>{const f=new FileReader();f.onload=()=>res(f.result.split(",")[1]);f.onerror=rej;f.readAsDataURL(blob)});
          if(controller.signal.aborted) return;
          const out=await chrome.runtime.sendMessage({type:"inspect",token,frame:{job:"2845121/4840523",command,seed,index:i,image:data}});
          if(!out||out.error)throw Error(out?.error||"Worker unavailable");
          draw(pic,out.box);reviewed.push({blob,box:out.box});if(out.box)visible++;if(out.scores)scores=out.scores;
          say("Frame "+i+" · "+out.state);
        }finally{pic.close()}
      }
      say(visible+"/16 suggestions · Mean box IoU "+scores.mean_box_iou.toFixed(3)+" on "+scores.scored_frames+" reference frames · "+scores.at_50+" at IoU ≥ 0.5. No annotations saved.");
      el("#review").hidden=false;
      const slide=el("#slide");slide.value=15;el("output").value="15";
      slide.oninput=async()=>{const i=Number(slide.value);const item=reviewed[i];const pic=await createImageBitmap(item.blob);
        if(Number(slide.value)===i && !busy){draw(pic,item.box);el("output").value=i}pic.close()};
    }catch(e){say(e.message)}finally{busy=false;el("#run").disabled=false}
  }
})();
