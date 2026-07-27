"""Dev-only: screenshot the Value view (full page)."""
from __future__ import annotations
import base64, json, subprocess, time
from pathlib import Path
import httpx, websocket

BASE = "https://drew-1--eliza-pe-firm.modal.run"
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
PORT = 9227
OUT = Path("scripts/_value.png")


def main() -> int:
    proc = subprocess.Popen(
        [CHROME, "--headless=new", f"--remote-debugging-port={PORT}", "--remote-allow-origins=*",
         "--window-size=1240,1600", "--hide-scrollbars", "--no-first-run",
         "--user-data-dir=" + str(Path("scripts/_cprof_v").resolve()), "about:blank"],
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
        clicked = ev("(()=>{let hit='no';document.querySelectorAll('.nav-item').forEach(b=>{if((b.dataset.view||'')==='value'){b.click();hit='clicked';}});return hit;})()")
        print("nav value:", clicked)
        time.sleep(1)
        print("view visible:", ev("!document.querySelector('#viewValue').hidden"))
        print("pillars:", ev("document.querySelectorAll('#viewValue .vpillar').length"),
              "| proof tiles:", ev("document.querySelectorAll('#viewValue .vproof-tile').length"),
              "| phases:", ev("document.querySelectorAll('#viewValue .vphase').length"))
        h = ev("document.querySelector('#viewValue .value-inner').scrollHeight")
        cmd("Emulation.setDeviceMetricsOverride", {"width": 1240, "height": min(int(h) + 120, 7000),
             "deviceScaleFactor": 1, "mobile": False})
        time.sleep(0.5)
        shot = cmd("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": True})
        OUT.write_bytes(base64.b64decode(shot["result"]["data"]))
        print("saved", OUT, OUT.stat().st_size); ws.close(); return 0
    finally:
        proc.terminate()


if __name__ == "__main__":
    raise SystemExit(main())
