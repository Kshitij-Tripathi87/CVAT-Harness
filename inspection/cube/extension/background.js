const job = "https://app.cvat.ai/tasks/2845121/jobs/4840523";
// Registered as a browser action so activeTab is granted by the user's gesture.
function showJobStatus() {
  if (!/^\/tasks\/\d+\/jobs\/\d+\/?$/.test(location.pathname)) return;
  const canvas = document.getElementById("cvat_canvas_wrapper");
  if (!canvas) return;
  const existing = document.getElementById("cvat-harness-job-status");
  if (existing) { existing.hidden = !existing.hidden; return; }
  const panel = document.createElement("aside");
  panel.id = "cvat-harness-job-status";
  panel.style.cssText = "position:fixed;right:12px;top:52px;z-index:2147483647";
  const root = panel.attachShadow({mode:"closed"});
  const section = document.createElement("section");
  section.style.cssText = "background:#17212a;color:white;border:1px solid #506371;border-radius:8px;padding:12px;max-width:300px;font:14px system-ui";
  const text = document.createElement("p");
  text.textContent = "Job " + location.pathname.split("/").filter(Boolean).pop() + " · This job has no configured inspection worker.";
  const close = document.createElement("button");
  close.textContent = "Close";
  close.onclick = () => panel.remove();
  section.append("CVAT Harness", text, close);
  root.append(section);
  document.body.append(panel);
  const path = location.pathname;
  const timer = setInterval(() => {
    if (!panel.isConnected || location.pathname !== path || !canvas.isConnected) {
      clearInterval(timer);
      panel.remove();
    }
  }, 250);
}
chrome.action.onClicked.addListener(async tab => {
  if (!tab.url || tab.id == null) return;
  const url = new URL(tab.url);
  if (url.protocol !== "https:" || !/^\/tasks\/\d+\/jobs\/\d+\/?$/.test(url.pathname)) return;
  const target = {tabId:tab.id};
  if (url.origin + url.pathname === job) {
    await chrome.scripting.executeScript({target,files:["panel.js"]});
  } else {
    await chrome.scripting.executeScript({target,func:showJobStatus});
  }
});
chrome.runtime.onMessage.addListener((msg,sender,reply) => {
  if (sender.url?.split(/[?#]/)[0] !== job || !["inspect","speech"].includes(msg.type)) return;
  const speech=msg.type==="speech";
  fetch("http://127.0.0.1:8913/"+(speech?"speech":"frame"),{method:"POST",redirect:"error",
    headers:{"Content-Type":speech?"audio/wav":"application/json",Authorization:"Bearer "+msg.token},
    body:speech?Uint8Array.from(atob(msg.wav),c=>c.charCodeAt(0)):JSON.stringify(msg.frame)}).then(async r=>{if(!r.ok)throw Error("Worker HTTP "+r.status);return r.json()})
    .then(reply).catch(e=>reply({error:e.message}));
  return true;
});
