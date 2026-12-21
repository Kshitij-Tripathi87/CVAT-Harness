import base64
import json
import os
import sys
import tempfile
import time
from urllib.error import URLError
import subprocess
import secrets
import argparse
from pathlib import Path
from urllib.request import Request, urlopen
import cv2
from playwright.sync_api import sync_playwright

parser = argparse.ArgumentParser(
    description="Headless UI test with a stub CVAT origin and extension bridge"
)
parser.add_argument("frames")
parser.add_argument("movie")
parser.add_argument("chromium")
parser.add_argument("--command-wav", help="Browser fake microphone WAV saying track the cube")
parser.add_argument("--screenshot", help="Save the compact HUD after completion")
args = parser.parse_args()
root = Path(__file__).resolve().parent
token = secrets.token_urlsafe(32)
with tempfile.TemporaryDirectory() as tmp:
    config = Path(tmp) / "jobs.json"
    config.write_text(json.dumps([dict(task_id=2845121, job_id=4840523, label="printed cube",
                                      command="track the cube", frame_end=16, data_dir=str(Path(args.frames).resolve()))]))
    # Hold the eighth calculation so this tiny clip can be interrupted deterministically.
    # The HTTP control path and on-disk transactions remain the production implementations.
    gate = Path(tmp) / "continue"
    wrapper = """import os, runpy, time
from inspection.cube import cube_runs, agent_planner, voice
from sentinel.core.deployment_policy import DataEgressPolicy
class FixtureEgress:
    profile = "development_cloud"
    def allows_external(self, kind, payload):
        return kind == "audio" or (kind == "text" and payload in (b"track it", b"cube ko end tak follow karo"))
DataEgressPolicy.from_env = classmethod(lambda cls, env=None: FixtureEgress())
class FixtureSpeech:
    def __init__(self,*args): pass
    def transcribe(self,audio,language): return {"transcript":"cube ko end tak follow karo","translated_to_english":False}
voice.SarvamSpeech=FixtureSpeech
# Explicit fixture: no AWS call. Exercise the same validation/confirmation handlers.
agent_planner.configured_planner=lambda db: lambda text: {
    "intent": "clarify_object" if text=="track it" else "track_preview"
}
original=cube_runs.CubeRuns.advance
def advance(self,row):
    if len(__import__("json").loads(row["results"])) == 7:
        deadline=time.monotonic()+25
        while not os.path.exists(os.environ["TEST_GATE"]) and time.monotonic()<deadline:
            time.sleep(.01)
    original(self,row)
cube_runs.CubeRuns.advance=advance
runpy.run_module("inspection.cube.worker",run_name="__main__")
"""
    def start_worker():
        proc = subprocess.Popen([sys.executable, "-c", wrapper, tmp + "/w.db", "--jobs", str(config)],
            env={**os.environ, "HARNESS_CUBE_TOKEN": token, "TEST_GATE": str(gate), "HARNESS_SARVAM_CALL_LIMIT": "1"},
            stdout=subprocess.DEVNULL)
        probe = Request("http://127.0.0.1:8913/jobs",
                        headers={"Authorization": "Bearer " + token})
        deadline = time.monotonic() + 10
        while proc.poll() is None and time.monotonic() < deadline:
            try:
                with urlopen(probe, timeout=1) as response:
                    if any(job["job_id"] == 4840523 for job in json.load(response)["jobs"]):
                        return proc
            except URLError:
                time.sleep(.05)
        proc.kill()
        proc.wait()
        raise RuntimeError("Cube worker failed to become ready")

    p = start_worker()
    try:
        cap = cv2.VideoCapture(args.movie)
        frames = []
        while True:
            ok, im = cap.read()
            if not ok:
                break
            frames.append(cv2.imencode(".jpg", im)[1].tobytes())
        with sync_playwright() as pw:
            flags = ["--no-sandbox", "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"]
            if args.command_wav:
                flags.append("--use-file-for-fake-audio-capture=" + str(Path(args.command_wav).resolve()))
            b = pw.chromium.launch(executable_path=args.chromium, args=flags)
            page = b.new_page(viewport={"width": 1280, "height": 900})
            methods = []
            received = []

            def route(r):
                methods.append(r.request.method)
                if "number=" in r.request.url:
                    r.fulfill(
                        body=frames[int(r.request.url.split("number=")[1])],
                        content_type="image/jpeg",
                    )
                else:
                    r.fulfill(body='<canvas id="cvat_canvas_background" width="640" height="480"></canvas><div class="cvat-player-frame-selector"><input value="0"></div>', content_type="text/html")

            page.route("**/*", route)

            def bridge(payload):
                speech = payload["type"] == "speech"
                kind = payload["type"]
                received.append((kind, payload.get("run_id")))
                endpoint = {"submit":"run","speech":"speech","selection":"selection","jobs":"jobs","command":"command"}.get(kind)
                if endpoint is None:
                    endpoint="runs/"+payload["run_id"]+("" if kind=="status" else "/"+kind)
                req = Request(
                    "http://localhost:8913/" + endpoint,
                    method="GET" if kind in ("status","jobs") else "POST",
                    data=(base64.b64decode(payload["wav"]) if speech else
                          json.dumps(payload["spec"]).encode() if kind in ("submit","selection","command") else None),
                    headers={
                        "Authorization": "Bearer " + payload["token"],
                        "Content-Type": "audio/wav" if speech else "application/json",
                        **({"X-Speech-Provider": payload["provider"], "X-Speech-Language": payload["language"]} if speech else {}),
                    },
                )
                with urlopen(req) as r:
                    return json.load(r)

            page.expose_function("testBridge", bridge)
            page.goto("https://app.cvat.ai/tasks/2845121/jobs/4840523")
            page.evaluate(
                """() => {window.chrome={runtime:{sendMessage:window.testBridge}};const original=Element.prototype.attachShadow;Element.prototype.attachShadow=function(s){return original.call(this,{mode:'open'})}}"""
            )
            page.add_script_tag(path=str(root / "extension/panel.js"))
            page.locator("#token").fill(token)
            page.locator("#token").press("Tab")
            page.wait_for_function(
                """()=>{let c=document.querySelector('aside').shadowRoot.querySelector('canvas');return c.getContext('2d').getImageData(100,100,1,1).data[3]===255}"""
            )
            canvas = page.locator("aside canvas").bounding_box()

            def move(x, y):
                page.mouse.move(
                    canvas["x"] + x * canvas["width"] / 640,
                    canvas["y"] + y * canvas["height"] / 480,
                )

            move(302, 138)
            page.mouse.down()
            move(410, 259)
            page.mouse.up()
            page.locator("#token").fill(token)
            page.locator("#cmd").fill("track it")
            page.keyboard.press("Control+Alt+j")
            assert not page.locator("aside").is_visible()
            page.keyboard.press("Control+Alt+j")
            page.evaluate("""() => {
                const root=document.querySelector("aside").shadowRoot;
                const background=document.querySelector("#cvat_canvas_background");
                background.getContext("2d").drawImage(root.querySelector("canvas"),0,0);
                const progress=root.querySelector("progress");
                const observer=new MutationObserver(()=>{
                    if(progress.value===7){root.querySelector("#stop").click();observer.disconnect()}
                });
                observer.observe(progress,{attributes:true});
            }""")
            page.locator("#run").click()
            page.get_by_text("Do you mean the selected printed cube?", exact=False).wait_for()
            assert received.count(("submit", None)) == 0
            page.locator("#cmd").fill("cube ko end tak follow karo")
            t0=time.monotonic()
            page.locator("#run").click()
            page.get_by_role("button",name="Confirm preview").wait_for()
            print(f"Fixture planner + HUD confirmation: {(time.monotonic()-t0)*1000:.0f} ms")
            assert received.count(("submit", None)) == 0
            page.locator("#run").click()
            page.get_by_text("Stopped after 7/16", exact=False).wait_for()
            assert received.count(("submit", None)) == 1
            run_id = next(value for kind,value in received if kind=="status")
            p.kill()
            p.wait()
            p=start_worker()
            gate.touch()
            page.reload()
            page.evaluate("""() => {window.chrome={runtime:{sendMessage:window.testBridge}};const original=Element.prototype.attachShadow;Element.prototype.attachShadow=function(s){return original.call(this,{mode:'open'})}}""")
            page.add_script_tag(path=str(root / "extension/panel.js"))
            page.locator("#token").fill(token)
            page.locator("#token").press("Tab")
            page.evaluate("""async()=>{let img=new Image();img.src='/frame?number=0';await img.decode();document.querySelector('#cvat_canvas_background').getContext('2d').drawImage(img,0,0)}""")
            page.locator("#cmd").fill("track the cube")

            if args.command_wav:
                page.locator("#cmd").fill("")
                page.locator("#speech-provider").select_option("sarvam")
                page.keyboard.down("Control")
                page.keyboard.down("Alt")
                page.keyboard.down("k")
                page.get_by_role("button",name="Stop recording").wait_for()
                page.wait_for_timeout(1800)
                page.keyboard.up("k")
                page.keyboard.up("Alt")
                page.keyboard.up("Control")
                page.get_by_text("Review the transcript",exact=False).wait_for(timeout=15000)
                assert page.locator("#cmd").input_value()=="cube ko end tak follow karo"
                page.locator("#run").click()
                page.get_by_role("button",name="Confirm preview").wait_for()
            page.locator("#run").click()
            page.get_by_text("16/16 suggestions", exact=False).wait_for(timeout=20000)
            print(page.locator("[role=status]").inner_text(), set(methods))
            assert received.count(("submit", None)) == 1
            assert ("resume",run_id) in received
            assert all(value==run_id for kind,value in received if kind in ("status","pause","resume"))
            print("Stopped at 7, reloaded browser, restarted worker and resumed the same run ID")
            assert page.locator("progress").get_attribute("value")=="16"
            if args.screenshot:
                page.locator("aside").screenshot(path=args.screenshot)
            page.wait_for_function("""()=>document.querySelector('#cvat_canvas_background + canvas[aria-hidden="true"]')!==null""")
            # Change both the frame and the canvas transform as a CVAT operator would.
            for frame_index in (3, 9, 15):
                page.evaluate("""async idx=>{
                    const bg=document.querySelector("#cvat_canvas_background");
                    const image=new Image(); image.src="/frame?number="+idx; await image.decode();
                    bg.getContext("2d").drawImage(image,0,0);
                    document.querySelector(".cvat-player-frame-selector input").value=String(idx);
                    bg.style.transform="translate("+idx+"px,10px) scale(1.5)";
                }""", frame_index)
                page.wait_for_function("""()=>{
                    const bg=document.querySelector("#cvat_canvas_background");
                    const overlay=bg.nextElementSibling;
                    return overlay?.matches('canvas[aria-hidden="true"]') &&
                        getComputedStyle(bg).transform===getComputedStyle(overlay).transform;
                }""")
            assert set(methods) == {"GET"}
            # Start another selection, then disconnect while the eighth frame is gated.
            gate.unlink()
            canvas = page.locator("aside canvas").bounding_box()
            move(305,140)
            page.mouse.down()
            move(407,257)
            page.mouse.up()
            page.locator("#cmd").fill("track the cube")
            page.locator("#run").click()
            page.get_by_text("7/16 journaled",exact=False).wait_for()
            second_id = next(value for kind,value in reversed(received) if kind=="status")
            assert second_id != run_id
            page.close()
            p.kill()
            p.wait()
            gate.touch()
            p=start_worker()
            # Only observe the restarted worker. No browser resubmission or resume request.
            deadline=time.monotonic()+12
            while time.monotonic()<deadline:
                try:
                    req=Request("http://127.0.0.1:8913/runs/"+second_id,
                                headers={"Authorization":"Bearer "+token})
                    with urlopen(req,timeout=2) as response:
                        recovered=json.load(response)
                    if recovered["status"]=="prepared":
                        break
                except URLError:
                    pass
                time.sleep(.05)
            else:
                raise AssertionError("Disconnected run did not finish after restart")
            assert recovered["processed"]==16
            assert recovered["spec"]["seed"] != [302,138,410,259]
            print("Second selection finished unattended after closing the tab and killing the worker at seven frames.")
            b.close()
    finally:
        p.kill()
        p.wait()

