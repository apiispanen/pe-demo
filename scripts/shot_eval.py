"""Dev-only: screenshot the Evaluation section of the Learn page."""
from __future__ import annotations
import base64, json, subprocess, sys, time
from pathlib import Path
import httpx, websocket

BASE = "https://drew-1--eliza-pe-firm.modal.run"
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
PORT = 9225
OUT = Path("scripts/_eval_shot.png")


def main() -> int:
    proc = subprocess.Popen(
        [CHROME, "--headless=new", f"--remote-debugging-port={PORT}", "--remote-allow-origins=*",
         "--window-size=1200,1400", "--hide-scrollbars", "--no-first-run",
         "--user-data-dir=" + str(Path("scripts/_chrome_prof3").resolve()), "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        ws_url = None
        for _ in range(40):
            try:
                tabs = httpx.get(f"http://127.0.0.1:{PORT}/json", timeout=2).json()
                ws_url = next(t for t in tabs if t["type"] == "page")["webSocketDebuggerUrl"]; break
            except Exception: time.sleep(0.25)
        ws = websocket.create_connection(ws_url, max_size=None); _id = [0]
        def cmd(m, p=None):
            _id[0] += 1; ws.send(json.dumps({"id": _id[0], "method": m, "params": p or {}}))
            while True:
                msg = json.loads(ws.recv())
                if msg.get("id") == _id[0]: return msg
        def ev(e): return cmd("Runtime.evaluate", {"expression": e, "returnByValue": True})["result"]["result"].get("value")
        cmd("Page.enable"); cmd("Runtime.enable")
        cmd("Page.navigate", {"url": BASE + "/login"}); time.sleep(2.5)
        ev("(()=>{document.querySelector('input[name=username]').value='analyst';document.querySelector('input[name=password]').value='pe-demo-2026';document.querySelector('form').submit();})()")
        time.sleep(4)
        ev("(()=>{document.querySelectorAll('.nav-item').forEach(b=>{if((b.dataset.view||'')==='about')b.click();});})()")
        # wait for eval tiles to populate
        for _ in range(20):
            if ev("document.querySelectorAll('#evalScore .eval-tile').length"): break
            time.sleep(0.5)
        ev("document.querySelector('#evalSection').scrollIntoView({block:'start'})")
        time.sleep(1)
        print("tiles:", ev("document.querySelectorAll('#evalScore .eval-tile').length"),
              "| rows:", ev("document.querySelectorAll('#evalTable tbody tr').length"))
        box = json.loads(ev("(()=>{const r=document.querySelector('#evalSection').getBoundingClientRect();return JSON.stringify({x:r.x,y:r.y,w:r.width,h:Math.min(r.height,1200)});})()"))
        shot = cmd("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": True,
                   "clip": {"x": box["x"], "y": box["y"], "width": box["w"], "height": box["h"], "scale": 1}})
        OUT.write_bytes(base64.b64decode(shot["result"]["data"]))
        print("saved", OUT, OUT.stat().st_size); ws.close(); return 0
    finally:
        proc.terminate()

if __name__ == "__main__":
    raise SystemExit(main())
