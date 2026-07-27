"""Dev-only: ask a question and screenshot the default per-answer Evaluation panel."""
from __future__ import annotations
import base64, json, subprocess, time
from pathlib import Path
import httpx, websocket

BASE = "https://drew-1--eliza-pe-firm.modal.run"
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
PORT = 9226
OUT = Path("scripts/_answer_eval.png")
Q = "Compare the primary risk factors for Apple, Tesla, and JPMorgan."


def main() -> int:
    proc = subprocess.Popen(
        [CHROME, "--headless=new", f"--remote-debugging-port={PORT}", "--remote-allow-origins=*",
         "--window-size=1200,1400", "--hide-scrollbars", "--no-first-run",
         "--user-data-dir=" + str(Path("scripts/_chrome_prof4").resolve()), "about:blank"],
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
        ev(f"(()=>{{const t=document.querySelector('#q');t.value={json.dumps(Q)};document.querySelector('#ask').click();}})()")
        # wait for the result + audit panel to populate (streaming answer)
        for _ in range(80):
            if ev("(()=>{const p=document.querySelector('#auditPanel');return p && p.querySelector('.stat-row')?1:0;})()"):
                break
            time.sleep(1)
        time.sleep(1.5)
        active = ev("(document.querySelector('.seg.active')||{}).textContent")
        print("default tab:", active)
        ev("document.querySelector('.inspector').scrollIntoView({block:'start'})")
        time.sleep(0.8)
        box = json.loads(ev("(()=>{const r=document.querySelector('.inspector').getBoundingClientRect();return JSON.stringify({x:Math.max(0,r.x),y:Math.max(0,r.y),w:r.width,h:Math.min(r.height,900)});})()"))
        shot = cmd("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": True,
                   "clip": {"x": box["x"], "y": box["y"], "width": box["w"], "height": box["h"], "scale": 1}})
        OUT.write_bytes(base64.b64decode(shot["result"]["data"]))
        print("saved", OUT, OUT.stat().st_size)
        # also confirm Learn no longer has the eval section
        ev("(()=>{document.querySelectorAll('.nav-item').forEach(b=>{if((b.dataset.view||'')==='about')b.click();});})()")
        time.sleep(1)
        print("evalSection still present:", ev("!!document.querySelector('#evalSection')"))
        ws.close(); return 0
    finally:
        proc.terminate()

if __name__ == "__main__":
    raise SystemExit(main())
