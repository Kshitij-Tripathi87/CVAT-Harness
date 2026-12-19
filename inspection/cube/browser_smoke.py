import base64
import json
import os
import sys
import tempfile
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
    p = subprocess.Popen(
        [sys.executable, "-m", "inspection.cube.worker", tmp + "/w.db", "--jobs", str(config)],
        env={**os.environ, "HARNESS_CUBE_TOKEN": token},
        stdout=subprocess.DEVNULL,
    )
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
                if not speech:
                    received.append(payload["frame"]["index"])
                req = Request(
                    "http://localhost:8913/" + ("speech" if speech else "frame"),
                    data=base64.b64decode(payload["wav"]) if speech else json.dumps(payload["frame"]).encode(),
                    headers={
                        "Authorization": "Bearer " + payload["token"],
                        "Content-Type": "audio/wav" if speech else "application/json",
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
            page.wait_for_function(
                """()=>{let c=document.querySelector('aside').shadowRoot.querySelector('canvas');return c.getContext('2d').getImageData(100,100,1,1).data[3]===255}"""
            )
            page.locator("#selection summary").click()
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
            page.locator("#connection summary").click()
            page.locator("#token").fill(token)
            page.locator("#cmd").fill("track the cube")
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
            page.get_by_text("Stopped after 7/16", exact=False).wait_for()
            assert received == list(range(7))
            assert page.locator("#saved").inner_text()=="7/16 journaled"
            if args.command_wav:
                page.locator("#cmd").fill("")
                page.keyboard.down("Control")
                page.keyboard.down("Alt")
                page.keyboard.down("k")
                page.get_by_role("button",name="Stop recording").wait_for()
                page.wait_for_timeout(1800)
                page.keyboard.up("k")
                page.keyboard.up("Alt")
                page.keyboard.up("Control")
                page.get_by_text("Review the transcript",exact=False).wait_for(timeout=15000)
                assert page.locator("#cmd").input_value()=="track the cube"
            page.locator("#run").click()
            page.get_by_text("16/16 suggestions", exact=False).wait_for(timeout=20000)
            print(page.locator("[role=status]").inner_text(), set(methods))
            assert received == list(range(16))
            assert page.locator("#saved").inner_text()=="16/16 journaled"
            if args.screenshot:
                page.locator("aside").screenshot(path=args.screenshot)
            page.wait_for_function("""()=>document.querySelector('#cvat_canvas_background + canvas[aria-hidden="true"]')!==null""")
            assert set(methods) == {"GET"}
            b.close()
    finally:
        p.kill()
        p.wait()
