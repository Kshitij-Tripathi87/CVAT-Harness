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
args = parser.parse_args()
root = Path(__file__).resolve().parent
token = secrets.token_urlsafe(32)
with tempfile.TemporaryDirectory() as tmp:
    p = subprocess.Popen(
        [sys.executable, str(root / "worker.py"), args.frames, tmp + "/w.db"],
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
            b = pw.chromium.launch(executable_path=args.chromium, args=["--no-sandbox"])
            page = b.new_page(viewport={"width": 1280, "height": 900})
            methods = []

            def route(r):
                methods.append(r.request.method)
                if "number=" in r.request.url:
                    r.fulfill(
                        body=frames[int(r.request.url.split("number=")[1])],
                        content_type="image/jpeg",
                    )
                else:
                    r.fulfill(body="<html>Job fixture</html>", content_type="text/html")

            page.route("**/*", route)

            def bridge(payload):
                req = Request(
                    "http://localhost:8913/frame",
                    data=json.dumps(payload["frame"]).encode(),
                    headers={
                        "Authorization": "Bearer " + payload["token"],
                        "Content-Type": "application/json",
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
            canvas = page.locator("canvas").bounding_box()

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
            page.locator("#cmd").fill("track the cube")
            page.locator("#run").click()
            page.get_by_text("16/16 suggestions", exact=False).wait_for(timeout=20000)
            print(page.locator("[role=status]").inner_text(), set(methods))
            assert set(methods) == {"GET"}
            b.close()
    finally:
        p.kill()
        p.wait()
