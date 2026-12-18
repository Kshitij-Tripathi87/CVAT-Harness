const job = "https://app.cvat.ai/tasks/2845121/jobs/4840523";
chrome.action.onClicked.addListener(tab => {
  if (tab.url?.split(/[?#]/)[0] === job)
    chrome.scripting.executeScript({target:{tabId:tab.id},files:["panel.js"]});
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
