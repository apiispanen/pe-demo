"""Dev-only: inject a synthetic low-confidence explanation to verify the alert renders."""
from __future__ import annotations
import base64, json, subprocess, time
from pathlib import Path
import httpx, websocket

BASE = "https://drew-1--eliza-pe-firm.modal.run"
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
PORT = 9229
OUT = Path("scripts/_alert.png")

INJECT = """(() => {
  document.querySelector('#result').hidden = false;
  document.querySelector('#resultQ').textContent =
    'Compare risk factors for Apple, Tesla, and JPMorgan.';
  renderAlert({
    citation_audit: { all_citations_valid: false, invalid_citations: ['S9'], n_citations: 14 },
    single_call: { truncated: true },
    coverage: { companies: [{ticker:'AAPL', thin:false}, {ticker:'TSLA', thin:true}], warnings: [] },
    plan: { tickers: ['AAPL','TSLA','JPM'] }
  });
  return !document.querySelector('#answerAlert').hidden;
})()"""


def main() -> int:
    proc = subprocess.Popen(
        [CHROME, "--headless=new", f"--remote-debugging-port={PORT}", "--remote-allow-origins=*",
         "--window-size=1100,900", "--hide-scrollbars", "--no-first-run",
         "--user-data-dir=" + str(Path("scripts/_cprof_a").resolve()), "about:blank"],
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
        print("alert shown:", ev(INJECT))
        ev("document.querySelector('#welcome') && (document.querySelector('#welcome').hidden = true)")
        ev("document.querySelector('#answerAlert').scrollIntoView({block:'center'})")
        time.sleep(0.5)
        print("alert h:", ev("document.querySelector('#answerAlert').getBoundingClientRect().height"))
        shot = cmd("Page.captureScreenshot", {"format": "png"})
        OUT.write_bytes(base64.b64decode(shot["result"]["data"]))
        print("saved", OUT, OUT.stat().st_size); ws.close(); return 0
    finally:
        proc.terminate()


if __name__ == "__main__":
    raise SystemExit(main())
