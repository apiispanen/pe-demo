"""Fetch more filings from SEC EDGAR into the corpus.

Downloads recent 10-K / 10-Q filings for the given tickers and writes each as a
``.txt`` with the same metadata-header format the loader expects, so the rest of
the pipeline (build_index -> deploy) picks them up unchanged.

    python scripts/fetch_edgar.py --tickers AAPL MSFT NVDA --forms 10-K 10-Q --per-form 2

SEC requires a descriptive User-Agent with a contact; set one with --user-agent
or the SEC_USER_AGENT env var. SEC also rate-limits to ~10 requests/second,
which this respects.

Note on text conversion: EDGAR primary documents are HTML; this does a
lightweight tag-strip. It is enough to index and retrieve, but it is not a
pixel-perfect reproduction of a professionally converted corpus.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEFAULT_OUT = REPO / "data" / "edgar_corpus"
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
ARCHIVE = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/{doc}"

_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"[ \t]+")
_MULTINL = re.compile(r"\n{3,}")


def _get(url: str, ua: str, tries: int = 3) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept-Encoding": "gzip, deflate"})
    for i in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                data = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    import gzip
                    data = gzip.decompress(data)
                return data
        except Exception as exc:
            if i == tries - 1:
                raise
            time.sleep(1.5 * (i + 1))
    return b""


def _html_to_text(raw: bytes) -> str:
    txt = raw.decode("utf-8", errors="replace")
    txt = re.sub(r"(?is)<(script|style).*?</\1>", " ", txt)
    txt = re.sub(r"(?i)</(p|div|tr|br|li|h[1-6])>", "\n", txt)
    txt = _TAG.sub(" ", txt)
    txt = html.unescape(txt)
    txt = _WS.sub(" ", txt)
    txt = _MULTINL.sub("\n\n", txt)
    return txt.strip()


def _header(company: str, ticker: str, form: str, filed: str, period: str | None, cik: int, url: str) -> str:
    lines = [
        f"Company: {company}",
        f"Ticker: {ticker}",
        f"Filing Type: {form} ({'Annual Report' if form == '10-K' else 'Quarterly Report'})",
        f"Filing Date: {filed}",
    ]
    if period:
        lines.append(f"Report Period: {period}")
    lines += [f"CIK: {cik:010d}", "Source: SEC EDGAR", f"URL: {url}", "=" * 60, ""]
    return "\n".join(lines)


def load_cik_map(ua: str) -> dict[str, tuple[int, str]]:
    data = json.loads(_get(TICKERS_URL, ua))
    out: dict[str, tuple[int, str]] = {}
    for row in data.values():
        out[row["ticker"].upper()] = (int(row["cik_str"]), row["title"])
    return out


def fetch_ticker(ticker: str, cik: int, company: str, forms: list[str], per_form: int, ua: str, out_dir: Path) -> int:
    sub = json.loads(_get(SUBMISSIONS.format(cik=cik), ua))
    recent = sub.get("filings", {}).get("recent", {})
    cols = ("form", "accessionNumber", "primaryDocument", "filingDate", "reportDate")
    rows = list(zip(*(recent.get(c, []) for c in cols)))
    written = 0
    counts = {f: 0 for f in forms}
    for form, acc, doc, filed, period in rows:
        if form not in forms or counts[form] >= per_form or not doc:
            continue
        acc_nodash = acc.replace("-", "")
        url = ARCHIVE.format(cik=cik, acc=acc_nodash, doc=doc)
        try:
            body = _html_to_text(_get(url, ua))
        except Exception as exc:
            print(f"  ! {ticker} {form} {filed}: {exc}")
            continue
        time.sleep(0.12)  # SEC ~10 req/s
        head = _header(company, ticker, form, filed, period or None, cik, url)
        fname = f"{ticker}_{form.replace('-', '')}_{filed}_full.txt"
        (out_dir / fname).write_text(head + body, encoding="utf-8")
        counts[form] += 1
        written += 1
        print(f"  + {fname} ({len(body):,} chars)")
    return written


def main() -> int:
    ap = argparse.ArgumentParser(description="Fetch more 10-K/10-Q filings from EDGAR.")
    ap.add_argument("--tickers", nargs="+", required=True, help="e.g. AAPL MSFT NVDA")
    ap.add_argument("--forms", nargs="+", default=["10-K", "10-Q"])
    ap.add_argument("--per-form", type=int, default=2, help="latest N of each form per ticker")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--user-agent", default=os.getenv("SEC_USER_AGENT", "eliza-fde-rag contact@example.com"))
    args = ap.parse_args()

    if "example.com" in args.user_agent:
        print("NOTE: set a real contact via --user-agent or SEC_USER_AGENT (SEC requires one).")

    args.out.mkdir(parents=True, exist_ok=True)
    print(f"Resolving {len(args.tickers)} ticker(s) via EDGAR…")
    cik_map = load_cik_map(args.user_agent)

    total = 0
    for t in (x.upper() for x in args.tickers):
        if t not in cik_map:
            print(f"  ? {t}: not found in EDGAR ticker map"); continue
        cik, company = cik_map[t]
        print(f"{t} — {company} (CIK {cik})")
        total += fetch_ticker(t, cik, company, args.forms, args.per_form, args.user_agent, args.out)

    print(f"\nWrote {total} filing(s) to {args.out}")
    print("Next: python scripts/build_index.py --corpus-dir data/edgar_corpus")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
