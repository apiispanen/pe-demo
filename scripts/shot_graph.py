"""Headless screenshot of the deployed app's Themes graph, for a visual check.

Launches Chrome with the CDP port, logs in, opens Learn -> Themes, and saves a
PNG of the graph stage. Not part of the app; a dev-only verification helper.
"""
from __future__ import annotations

import base64
import json
import subprocess
import sys
import time
from pathlib import Path

import httpx
import websocket

BASE = "https://drew-1--eliza-pe-firm.modal.run"
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
PORT = 9223
OUT = Path("scripts/_graph_shot.png")


def main() -> int:
    proc = subprocess.Popen(
        [CHROME, "--headless=new", f"--remote-debugging-port={PORT}",
         "--remote-allow-origins=*",
         "--window-size=1400,1000", "--hide-scrollbars", "--no-first-run",
         "--user-data-dir=" + str(Path("scripts/_chrome_prof").resolve()),
         "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        ws_url = None
        for _ in range(40):
            try:
                tabs = httpx.get(f"http://127.0.0.1:{PORT}/json", timeout=2).json()
                page = next(t for t in tabs if t["type"] == "page")
                ws_url = page["webSocketDebuggerUrl"]
                break
            except Exception:
                time.sleep(0.25)
        if not ws_url:
            print("could not reach CDP", file=sys.stderr)
            return 1

        ws = websocket.create_connection(ws_url, max_size=None)
        _id = [0]

        def cmd(method, params=None, wait=True):
            _id[0] += 1
            mid = _id[0]
            ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
            if not wait:
                return None
            while True:
                msg = json.loads(ws.recv())
                if msg.get("id") == mid:
                    return msg

        def evaluate(expr, await_promise=False):
            r = cmd("Runtime.evaluate", {
                "expression": expr, "returnByValue": True,
                "awaitPromise": await_promise,
            })
            return r["result"]["result"].get("value")

        cmd("Page.enable")
        cmd("Runtime.enable")

        # login
        cmd("Page.navigate", {"url": BASE + "/login"})
        time.sleep(2.5)
        evaluate("""(() => {
            document.querySelector('input[name=username]').value='analyst';
            document.querySelector('input[name=password]').value='pe-demo-2026';
            document.querySelector('form').submit();
        })()""")
        time.sleep(4)

        # go to Learn
        evaluate("""(() => {
            document.querySelectorAll('.nav-item').forEach(b => {
                if ((b.dataset.view||'')==='about') b.click();
            });
        })()""")
        time.sleep(1)
        vis = evaluate("""(() => {
            const v=document.querySelector('#viewAbout');
            return JSON.stringify({hidden: v && v.hidden, disp: v && getComputedStyle(v).display});
        })()""")
        print("viewAbout:", vis)
        # wait for ontology/graph to populate the legend
        for _ in range(20):
            n = evaluate("(document.querySelector('#legend')||{}).childElementCount||0")
            if n and n > 0:
                break
            time.sleep(0.5)
        # nudge a resize so the canvas picks up the real stage size
        evaluate("window.dispatchEvent(new Event('resize'))")
        time.sleep(1)
        # click the Themes toggle in the graph controls
        clicked = evaluate("""(() => {
            let hit=null;
            document.querySelectorAll('button, .seg, .toggle, [data-mode]').forEach(b => {
                if (/theme/i.test(b.textContent||'') || (b.dataset.mode||'')==='themes') { b.click(); hit=(b.textContent||'').trim(); }
            });
            return hit;
        })()""")
        print("themes toggle:", clicked)
        evaluate("window.dispatchEvent(new Event('resize'))")
        time.sleep(5)  # let the force layout settle

        # scroll graph into view and let it settle
        evaluate("(document.querySelector('.graph-wrap')||document.querySelector('.graph-stage')).scrollIntoView({block:'center'})")
        evaluate("window.dispatchEvent(new Event('resize'))")
        time.sleep(3)

        info = evaluate("""(() => {
            const c = document.querySelector('#graph');
            const s = document.querySelector('.graph-stage');
            // pixel variance: how many distinct-ish pixels vs the flat bg
            let painted = 0, total = 0;
            try {
                const g = c.getContext('2d');
                const d = g.getImageData(0,0,c.width,c.height).data;
                for (let i=0;i<d.length;i+=4*97){ total++;
                    if (d[i]>25||d[i+1]>28||d[i+2]>40) painted++; }
            } catch(e){}
            return JSON.stringify({
                w: c && c.width, h: c && c.height,
                stageBg: s && getComputedStyle(s).backgroundColor,
                legend: (document.querySelector('#legend')||{}).childElementCount,
                paintedSamples: painted, totalSamples: total,
            });
        })()""")
        print("graph info:", info)

        box = evaluate("""(() => {
            const el = document.querySelector('.graph-wrap') || document.querySelector('.graph-stage');
            if (!el) return null;
            const r = el.getBoundingClientRect();
            return JSON.stringify({x:r.x,y:r.y,w:r.width,h:r.height});
        })()""")
        clip = json.loads(box) if box else None
        params = {"format": "png", "captureBeyondViewport": True}
        if clip:
            params["clip"] = {"x": clip["x"], "y": clip["y"],
                              "width": clip["w"], "height": clip["h"], "scale": 1}
        shot = cmd("Page.captureScreenshot", params)
        data = shot["result"]["data"]
        OUT.write_bytes(base64.b64decode(data))
        print("saved", OUT, OUT.stat().st_size, "bytes")
        ws.close()
        return 0
    finally:
        proc.terminate()


if __name__ == "__main__":
    raise SystemExit(main())
