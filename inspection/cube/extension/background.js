// Service worker: injects the HUD and relays its requests to the loopback worker.
const CVAT_JOB = /^https:\/\/app\.cvat\.ai\/tasks\/\d+\/jobs\/\d+(?:\/?)(?:[?#].*)?$/;
const WORKER = "http://127.0.0.1:8913";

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
  text.textContent = "Job " + location.pathname.split("/").filter(Boolean).pop() +
    " · This job has no configured inspection worker.";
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
  const target = {tabId: tab.id};
  if (CVAT_JOB.test(tab.url)) {
    await chrome.scripting.executeScript({target, files: ["panel.js"]});
  } else {
    await chrome.scripting.executeScript({target, func: showJobStatus});
  }
});
chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  // Only the authorized CVAT job origin may talk to the loopback worker.
  if (!CVAT_JOB.test(sender.url || "")) return;
  const id = msg.run_id;
  const routes = {submit: "run", speech: "speech", jobs: "jobs", selection: "selection", command: "command"};
  if (/^[0-9a-f]{32}$/.test(id)) {
    routes.status = "runs/" + id;
    routes.pause = routes.status + "/pause";
    routes.resume = routes.status + "/resume";
  }
  if (!Object.hasOwn(routes, msg.type)) return;
  const speech = msg.type === "speech";
  let body;
  if (speech) body = Uint8Array.from(atob(msg.wav), c => c.charCodeAt(0));
  if (["submit", "selection", "command"].includes(msg.type)) body = JSON.stringify(msg.spec);
  fetch(WORKER + "/" + routes[msg.type], {
    method: ["status", "jobs"].includes(msg.type) ? "GET" : "POST", redirect: "error",
    headers: {"Content-Type": speech ? "audio/wav" : "application/json", Authorization: "Bearer " + msg.token,
      ...(speech ? {"X-Speech-Provider": msg.provider || "local", "X-Speech-Language": msg.language || "auto"} : {})},
    body
  }).then(async response => {
    if (!response.ok) throw Error("Worker HTTP " + response.status);
    return response.json();
  }).then(reply).catch(error => reply({error: error.message}));
  return true;
});
