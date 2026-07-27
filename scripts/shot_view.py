"""Dev-only: screenshot a named client-side view of the deployed app."""
from __future__ import annotations
import base64, json, subprocess, sys, time
from pathlib import Path
import httpx, websocket

BASE = "https://drew-1--eliza-pe-firm.modal.run"
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
PORT = 9224
VIEW = sys.argv[1] if len(sys.argv) > 1 else "aboutme"
OUT = Path(f"scripts/_view_{VIEW}.png")


def main() -> int:
    proc = subprocess.Popen(
        [CHROME, "--headless=new", f"--remote-debugging-port={PORT}", "--remote-allow-origins=*",
         "--window-size=1200,900", "--hide-scrollbars", "--no-first-run",
         "--user-data-dir=" + str(Path("scripts/_chrome_prof2").resolve()), "about:blank"],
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
        clicked = ev("(()=>{const b=document.querySelector('#aboutmeLink');if(b){b.click();return 'clicked';}return 'no-link';})()")
        print("link:", clicked)
        time.sleep(1.2)
        print("view visible:", ev("!document.querySelector('#viewAboutMe').hidden"))
        print("photo fallback:", ev("document.querySelector('#aboutmePhoto').classList.contains('noimg')"))
        shot = cmd("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": True})
        OUT.write_bytes(base64.b64decode(shot["result"]["data"]))
        print("saved", OUT, OUT.stat().st_size); ws.close(); return 0
    finally:
        proc.terminate()

if __name__ == "__main__":
    raise SystemExit(main())
