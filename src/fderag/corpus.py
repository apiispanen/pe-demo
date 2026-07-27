"""Corpus loading.

Metadata is resolved from three sources, in descending order of reliability:

1. **The header block inside each ``.txt``** — the real corpus prefixes every
   filing with ``Company:``/``Ticker:``/``Filing Date:``/``CIK:``/``URL:`` lines
   terminated by a rule of ``=`` characters. This is authoritative, present in
   all 246 files, and is the only source that supplies company names and source
   URLs.
2. **``manifest.json``** — in this corpus it carries only a filename list and
   corpus-level counts, no per-file metadata. The reader stays schema-tolerant
   anyway (accepting several key spellings) so a richer manifest would be used
   if supplied.
3. **The filename** — ``AAPL_10K_2022Q3_2022-10-28_full.txt``. Used to fill any
   gaps and to cross-check the header.

The header block is stripped from the indexed body: it is metadata, and leaving
it in produces chunks of pure boilerplate that match strongly on company name
while containing no filing content.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable

# Alternative spellings we accept for each logical metadata field.
_FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "ticker": ("ticker", "symbol", "trading_symbol"),
    "company": ("company", "company_name", "name", "entity", "registrant", "issuer"),
    "cik": ("cik", "cik_str", "central_index_key"),
    "form": ("form", "form_type", "type", "document_type", "filing_type"),
    "filing_date": ("filing_date", "date", "filed", "filed_at", "date_filed", "filing_dt"),
    "period": ("period", "fiscal_period", "period_of_report", "report_period", "quarter"),
    "fiscal_year": ("fiscal_year", "year", "fy"),
    "path": ("path", "file", "filename", "file_name", "filepath", "document", "txt"),
}

_FORM_RE = re.compile(r"10[-_]?[KQ]", re.IGNORECASE)
_YEAR_RE = re.compile(r"(20[12]\d)")
_DATE_RE = re.compile(r"(20[12]\d)[-_]?(\d{2})[-_]?(\d{2})")

# The in-file metadata header, terminated by a rule of '=' characters.
_HEADER_RULE_RE = re.compile(r"^={10,}\s*$", re.MULTILINE)
_HEADER_LINE_RE = re.compile(r"^([A-Za-z][A-Za-z ]{2,20}):\s*(.+?)\s*$", re.MULTILINE)
# Period label as written in the corpus, e.g. "2022Q3".
_PERIOD_RE = re.compile(r"\b(20[12]\d)Q([1-4])\b")

# The cover page states the period covered outright: "For the fiscal year ended
# September 28, 2024". This is authoritative and resolves the one case metadata
# alone cannot: a 10-K filed in February covers the prior calendar year for a
# December year-end filer, but the *same* calendar year for a January year-end
# filer such as NVIDIA. Guessing from the filing month gets one of them wrong.
_PERIOD_END_RE = re.compile(
    r"(?:fiscal\s+year|quarterly\s+period|period|year)\s+ended?\s*:?\s*"
    r"([A-Z][a-z]{2,9}\.?\s+\d{1,2},?\s+(20[12]\d))",
    re.IGNORECASE,
)


def _period_end_year(text: str) -> int | None:
    """Fiscal year taken from the cover page's 'period ended' statement."""
    m = _PERIOD_END_RE.search(text, 0, 40_000)
    return int(m.group(2)) if m else None


def _parse_header(text: str) -> tuple[dict[str, str], str]:
    """Split a filing into its metadata header and its body.

    Returns ``({}, text)`` unchanged when no header is present, so filings from
    a differently-prepared corpus still load.
    """
    rule = _HEADER_RULE_RE.search(text, 0, 2000)
    if not rule:
        return {}, text
    head = text[: rule.start()]
    fields = {
        k.strip().lower(): v.strip()
        for k, v in _HEADER_LINE_RE.findall(head)
        if v.strip()
    }
    # Guard against a false positive on a filing that happens to open with a
    # rule: require the fields we actually expect.
    if "ticker" not in fields and "company" not in fields:
        return {}, text
    return fields, text[rule.end() :].lstrip("\n")


@dataclass
class Filing:
    """One SEC filing: metadata plus its full text."""

    doc_id: str
    path: Path
    text: str
    ticker: str | None = None
    company: str | None = None
    cik: str | None = None
    form: str | None = None
    filing_date: str | None = None
    period: str | None = None
    fiscal_year: int | None = None
    source_url: str | None = None

    def meta(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("text")
        d["path"] = str(self.path)
        return d

    @property
    def label(self) -> str:
        """Short human label, e.g. ``AAPL 10-K FY2024``."""
        who = self.ticker or self.company or self.doc_id
        bits = [who]
        if self.form:
            bits.append(self.form)
        if self.fiscal_year:
            bits.append(f"FY{self.fiscal_year}")
        elif self.filing_date:
            bits.append(self.filing_date)
        return " ".join(bits)


def _pick(record: dict[str, Any], logical: str) -> Any:
    """Fetch a logical field from a manifest record, tolerating key variants."""
    lowered = {str(k).lower().strip(): v for k, v in record.items()}
    for alias in _FIELD_ALIASES[logical]:
        if alias in lowered and lowered[alias] not in (None, ""):
            return lowered[alias]
    return None


def _normalize_form(value: Any) -> str | None:
    if not value:
        return None
    m = _FORM_RE.search(str(value))
    if m:
        return m.group(0).upper().replace("_", "-").replace("10K", "10-K").replace("10Q", "10-Q")
    return str(value).strip().upper() or None


def _normalize_date(value: Any) -> str | None:
    if not value:
        return None
    s = str(value).strip()
    m = _DATE_RE.search(s.replace("/", "-"))
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    return s or None


def _derive_year(*candidates: Any) -> int | None:
    for c in candidates:
        if c is None:
            continue
        if isinstance(c, int) and 2000 <= c <= 2100:
            return c
        m = _YEAR_RE.search(str(c))
        if m:
            return int(m.group(1))
    return None


def _iter_manifest_records(raw: Any) -> Iterable[dict[str, Any]]:
    """Yield records from a manifest that may be a list, or a dict wrapping one."""
    if isinstance(raw, list):
        yield from (r for r in raw if isinstance(r, dict))
    elif isinstance(raw, dict):
        for key in ("filings", "documents", "docs", "files", "records", "data", "corpus"):
            if isinstance(raw.get(key), list):
                yield from (r for r in raw[key] if isinstance(r, dict))
                return
        # Possibly a mapping of filename -> metadata.
        for k, v in raw.items():
            if isinstance(v, dict):
                yield {**v, "_key": k}


def _resolve_path(corpus_dir: Path, candidate: Any, by_name: dict[str, Path]) -> Path | None:
    if not candidate:
        return None
    name = Path(str(candidate)).name
    if name in by_name:
        return by_name[name]
    direct = (corpus_dir / str(candidate)).resolve()
    if direct.is_file():
        return direct
    stem = Path(str(candidate)).stem
    for known_name, p in by_name.items():
        if Path(known_name).stem == stem:
            return p
    return None


def _infer_from_filename(path: Path) -> dict[str, Any]:
    """Best-effort metadata from a filename like ``AAPL_10-K_2024-09-28.txt``."""
    stem = path.stem
    parts = re.split(r"[_\-\s]+", stem)
    ticker = None
    if parts and re.fullmatch(r"[A-Z]{1,5}", parts[0]):
        ticker = parts[0]
    period_m = _PERIOD_RE.search(stem)
    # Filenames look like TICKER_FORM[_PERIOD]_FILINGDATE_full, so the filing
    # date is the *last* date-like token, not the first.
    dates = _DATE_RE.findall(stem.replace("/", "-"))
    return {
        "ticker": ticker,
        "form": _normalize_form(_FORM_RE.search(stem).group(0)) if _FORM_RE.search(stem) else None,
        "filing_date": "-".join(dates[-1]) if dates else None,
        "period": period_m.group(0) if period_m else None,
        "fiscal_year": _derive_year(period_m.group(1) if period_m else None, stem),
    }


def parse_filing_text(filename: str, raw: str) -> Filing:
    """Parse one filing's raw text into a Filing, using the same metadata
    resolution as ``load_corpus`` (in-file header > filename inference). Used by
    the document-upload endpoint so an uploaded file is parsed exactly as a
    corpus file would be.
    """
    p = Path(filename)
    header, body = _parse_header(raw)
    inferred = _infer_from_filename(p)

    ticker = header.get("ticker") or inferred["ticker"]
    company = header.get("company")
    cik = header.get("cik")
    form = _normalize_form(header.get("filing type")) or inferred["form"]
    filing_date = _normalize_date(header.get("filing date")) or inferred["filing_date"]
    period = header.get("report period") or header.get("quarter") or inferred["period"]
    fiscal_year = _derive_year(period, inferred["period"])
    if fiscal_year is None:
        fiscal_year = _period_end_year(body)
    if fiscal_year is None and filing_date:
        y, mo = int(filing_date[:4]), int(filing_date[5:7])
        fiscal_year = y - 1 if (form or "").upper().startswith("10-K") and mo <= 6 else y

    return Filing(
        doc_id=p.stem,
        path=p,
        text=body,
        ticker=str(ticker).upper() if ticker else None,
        company=str(company) if company else None,
        cik=str(cik) if cik else None,
        form=form,
        filing_date=filing_date,
        period=str(period) if period else None,
        fiscal_year=fiscal_year,
        source_url=header.get("url"),
    )


def load_corpus(corpus_dir: Path) -> list[Filing]:
    """Load every filing under ``corpus_dir`` with metadata attached."""
    corpus_dir = Path(corpus_dir)
    if not corpus_dir.is_dir():
        raise FileNotFoundError(
            f"Corpus directory not found: {corpus_dir}\n"
            "Unzip edgar_corpus.zip there, or set CORPUS_DIR in .env"
        )

    txt_files = sorted(p for p in corpus_dir.rglob("*.txt") if p.is_file())
    if not txt_files:
        raise FileNotFoundError(f"No .txt filings found under {corpus_dir}")
    by_name = {p.name: p for p in txt_files}

    manifest_records: dict[Path, dict[str, Any]] = {}
    manifest_path = next(iter(sorted(corpus_dir.rglob("manifest.json"))), None)
    if manifest_path:
        try:
            raw = json.loads(manifest_path.read_text(encoding="utf-8", errors="replace"))
            for rec in _iter_manifest_records(raw):
                target = _resolve_path(
                    corpus_dir, _pick(rec, "path") or rec.get("_key"), by_name
                )
                if target:
                    manifest_records[target] = rec
        except (json.JSONDecodeError, OSError) as exc:  # pragma: no cover - defensive
            print(f"[corpus] manifest.json unusable ({exc}); inferring from filenames")

    filings: list[Filing] = []
    n_headers = 0
    for path in txt_files:
        raw = path.read_text(encoding="utf-8", errors="replace")
        header, body = _parse_header(raw)
        if header:
            n_headers += 1
        rec = manifest_records.get(path, {})
        inferred = _infer_from_filename(path)

        # Precedence: in-file header > manifest record > filename inference.
        ticker = header.get("ticker") or _pick(rec, "ticker") or inferred["ticker"]
        company = header.get("company") or _pick(rec, "company")
        cik = header.get("cik") or _pick(rec, "cik")
        form = (
            _normalize_form(header.get("filing type"))
            or _normalize_form(_pick(rec, "form"))
            or inferred["form"]
        )
        filing_date = (
            _normalize_date(header.get("filing date"))
            or _normalize_date(_pick(rec, "filing_date"))
            or inferred["filing_date"]
        )
        period = (
            header.get("report period")
            or header.get("quarter")
            or _pick(rec, "period")
            or inferred["period"]
        )
        # Fiscal year = the period REPORTED ON, never the date filed: a 10-K
        # filed in February 2026 reports on 2025, and an analyst asking about
        # "2025" means the former. Sources in descending authority:
        #   1. the corpus's own Report Period / Quarter header
        #   2. the cover page's "for the fiscal year ended <date>" statement
        #   3. the period token in the filename
        #   4. the filing date, backed off by one year for an annual report
        #      filed in the first half of the calendar year
        fiscal_year = _derive_year(_pick(rec, "fiscal_year"), period, inferred["period"])
        if fiscal_year is None:
            fiscal_year = _period_end_year(body)
        if fiscal_year is None and filing_date:
            y, mo = int(filing_date[:4]), int(filing_date[5:7])
            fiscal_year = y - 1 if (form or "").upper().startswith("10-K") and mo <= 6 else y

        filings.append(
            Filing(
                doc_id=path.stem,
                path=path,
                text=body,
                ticker=str(ticker).upper() if ticker else None,
                company=str(company) if company else None,
                cik=str(cik) if cik else None,
                form=form,
                filing_date=filing_date,
                period=str(period) if period else None,
                fiscal_year=fiscal_year,
                source_url=header.get("url"),
            )
        )

    if manifest_path and not manifest_records:
        manifest_note = "; manifest.json has no per-file metadata"
    elif manifest_path:
        manifest_note = f"; {len(manifest_records)} matched to manifest.json"
    else:
        manifest_note = "; no manifest.json"
    print(
        f"[corpus] {len(filings)} filings; "
        f"{n_headers} with in-file metadata headers{manifest_note}"
    )
    if n_headers < len(filings):
        fallback = "manifest.json" if manifest_records else "filenames"
        print(
            f"[corpus] note: {len(filings) - n_headers} filing(s) have no in-file "
            f"header; their metadata came from {fallback}."
        )
    return filings
