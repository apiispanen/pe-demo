"""Section-aware chunking for SEC filings.

Naive fixed-size chunking throws away the single most useful structural signal
in an SEC filing: the Item headings. A question about risk belongs in Item 1A;
a question about revenue trends belongs in Item 7 (MD&A). We therefore split on
Item boundaries first, then window *within* each section, and stamp every chunk
with its section label so retrieval can bias toward the right part of the
document and so citations can name a real section.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterator

from .corpus import Filing

# Filers convert HTML to text differently, and the differences are not cosmetic
# — they decide whether section detection works at all. Two dialects observed
# across the corpus, both handled:
#
#   Apple-style:     "Item 1A.\xa0\xa0\xa0\xa0Risk FactorsThe Company's..."
#                    Heading sits mid-line (lines average ~350 chars) and the
#                    title runs straight into the body. The reliable marker is
#                    the RUN of spaces after the item number, so section
#                    splitting must happen BEFORE whitespace is collapsed.
#   Microsoft-style: "ITEM 1A. RISK FACTORS\nOur operations and financial..."
#                    Heading occupies its own line, often upper-case.
#
# A third group (Amazon among them) has no in-body heading at all — only a table
# of contents and cross-references. Those filings fall back to flat chunking;
# retrieval still works, they simply forgo section labels and topic boosting.
#
# Both patterns must reject two look-alikes:
#   ToC rows          "Item 1A. | Risk Factors | 6"     (pipe shortly after)
#   cross-references  "Item 1A of this Form 10-K"       (title starts lowercase)

# Dialect 1: run of 2+ spaces after the item number, anywhere in the line.
_ITEM_RUN_RE = re.compile(
    r"ITEM[ \t]+(\d{1,2}[A-C]?)[ \t]*[\.\:\-–—)]?[ \t]{2,}([^|\n]{3,100})",
    re.IGNORECASE,
)
# Dialect 2: heading alone on its line, title terminated by the newline.
_ITEM_LINE_RE = re.compile(
    r"(?:^|\n)[ \t]*ITEM[ \t]+(\d{1,2}[A-C]?)[ \t]*[\.\:\-–—)]?[ \t]+([^|\n]{3,100}?)[ \t]*(?=\n)",
    re.IGNORECASE,
)
# Dialect 3: single space before the title, which then runs into the body —
# "Item 1A. Risk FactorsThe following risk factors...". A bare "\s+.{3,}" here
# would match half the prose in the document, so this pattern is anchored to the
# closed set of real SEC section titles.
_SECTION_TITLES = (
    "business", "risk factors", "risk factor", "unresolved staff comments",
    "cybersecurity", "properties", "legal proceedings", "mine safety",
    "market for", "selected financial", "reserved",
    "management.s discussion", "quantitative and qualitative",
    "financial statements", "changes in and disagreements",
    "controls and procedures", "other information", "directors",
    "executive compensation", "security ownership", "certain relationships",
    "principal accountant", "exhibit", "defaults upon", "unregistered sales",
    "disclosure regarding", "form 10-k summary", "submission of matters",
)
_ITEM_TITLE_RE = re.compile(
    r"ITEM[ \t]+(\d{1,2}[A-C]?)[ \t]*[\.\:][ \t]{1,}"
    r"((?:" + "|".join(_SECTION_TITLES) + r")[^|\n]{0,90})",
    re.IGNORECASE,
)

# A title beginning with one of these words means we matched a cross-reference.
_CROSSREF_RE = re.compile(
    r"^(of|in|to|under|and|or|above|below|hereof|thereof|through|is|are|was|were|shall|may)\b",
    re.IGNORECASE,
)
# Cross-references are quoted: 'see "Item 1A. Risk Factors" for a discussion'.
# A genuine heading is never wrapped in quotation marks.
#
# DOUBLE quotes only. U+2019 is both a right single quote and the apostrophe in
# "Management's Discussion" and "The Company's business" — treating it as a
# quote mark silently rejected Item 7 and Item 1A in most filings.
_QUOTES = "“”\""

# Part headings ("PART I", "PART II"). A 10-Q reuses Item numbers across parts —
# Part I Item 1 is Financial Statements while Part II Item 1 is Legal
# Proceedings — so items must be keyed by (part, item).
_PART_RE = re.compile(r"(?:^|\n)[ \t]*PART[ \t]+([IVX]{1,3})\b", re.IGNORECASE)

# Canonical labels for the Items that matter to business questions.
_ITEM_LABELS: dict[str, str] = {
    "1": "Item 1 - Business",
    "1A": "Item 1A - Risk Factors",
    "1B": "Item 1B - Unresolved Staff Comments",
    "2": "Item 2 - Properties",
    "3": "Item 3 - Legal Proceedings",
    "4": "Item 4 - Mine Safety Disclosures",
    "5": "Item 5 - Market for Common Equity",
    "6": "Item 6 - Selected Financial Data",
    "7": "Item 7 - Management's Discussion & Analysis",
    "7A": "Item 7A - Market Risk Disclosures",
    "8": "Item 8 - Financial Statements",
    "9": "Item 9 - Changes in and Disagreements with Accountants",
    "9A": "Item 9A - Controls and Procedures",
    "10": "Item 10 - Directors and Officers",
    "11": "Item 11 - Executive Compensation",
    "12": "Item 12 - Security Ownership",
    "13": "Item 13 - Related Transactions",
    "14": "Item 14 - Accountant Fees",
    "15": "Item 15 - Exhibits",
}

# A 10-Q renumbers everything. Keyed by (part, item); Part I Item 2 is MD&A,
# which is the single most valuable section for a quarterly trend question.
_10Q_LABELS: dict[tuple[str, str], str] = {
    ("I", "1"): "Item 1 - Financial Statements (unaudited)",
    ("I", "2"): "Item 2 - Management's Discussion & Analysis",
    ("I", "3"): "Item 3 - Market Risk Disclosures",
    ("I", "4"): "Item 4 - Controls and Procedures",
    ("II", "1"): "Item 1 - Legal Proceedings",
    ("II", "1A"): "Item 1A - Risk Factors",
    ("II", "2"): "Item 2 - Unregistered Sales of Equity Securities",
    ("II", "5"): "Item 5 - Other Information",
    ("II", "6"): "Item 6 - Exhibits",
}

# Canonical topic keys, stable across form types. Chunks are tagged with these
# rather than with raw Item numbers so the planner does not need to know whether
# "MD&A" means Item 7 (10-K) or Part I Item 2 (10-Q).
SECTION_TOPICS: dict[str, tuple[str, ...]] = {
    "risk": ("risk_factors", "market_risk", "legal"),
    "financial": ("mdna", "financials"),
    "business": ("business", "properties"),
    "legal": ("legal", "risk_factors"),
    "governance": ("controls", "governance"),
}

# (form_kind, part, item) -> topic key. ``form_kind`` is "10-Q" or "10-K".
_TOPIC_BY_ITEM: dict[tuple[str, str], str] = {
    ("10-K", "1"): "business",
    ("10-K", "1A"): "risk_factors",
    ("10-K", "2"): "properties",
    ("10-K", "3"): "legal",
    ("10-K", "6"): "financials",
    ("10-K", "7"): "mdna",
    ("10-K", "7A"): "market_risk",
    ("10-K", "8"): "financials",
    ("10-K", "9A"): "controls",
    ("10-K", "10"): "governance",
    ("10-K", "11"): "governance",
    ("10-K", "12"): "governance",
}

_10Q_TOPICS: dict[tuple[str, str], str] = {
    ("I", "1"): "financials",
    ("I", "2"): "mdna",
    ("I", "3"): "market_risk",
    ("I", "4"): "controls",
    ("II", "1"): "legal",
    ("II", "1A"): "risk_factors",
}

# Fallback for 10-Qs where no PART heading survived the HTML conversion. Item
# numbers are then ambiguous (Part I Item 2 is MD&A, Part II Item 2 is
# unregistered share sales), so we resolve to the Part I meaning: MD&A is the
# section analysts actually want, and it is far larger than its Part II
# namesake, which the largest-body dedupe below reliably prefers.
_10Q_ITEM_FALLBACK: dict[str, tuple[str, str]] = {
    "1": ("Item 1 - Financial Statements (unaudited)", "financials"),
    "1A": ("Item 1A - Risk Factors", "risk_factors"),
    "2": ("Item 2 - Management's Discussion & Analysis", "mdna"),
    "3": ("Item 3 - Market Risk Disclosures", "market_risk"),
    "4": ("Item 4 - Controls and Procedures", "controls"),
}

WORDS_PER_CHUNK = 320
WORD_OVERLAP = 60
MIN_CHUNK_WORDS = 25
# Roughly the length of a real cover page plus table of contents. Text beyond
# this, before the first heading, is treated as unlabelled content, not cover.
COVER_MAX_WORDS = 900


@dataclass
class Chunk:
    """A retrievable unit of filing text."""

    chunk_id: str
    doc_id: str
    text: str
    section: str
    item: str | None
    topic: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)

    def citation(self) -> str:
        """Human-readable source label, e.g. ``[AAPL 10-K FY2024 - Item 1A]``."""
        base = self.meta.get("label") or self.doc_id
        return f"{base} - {self.section}" if self.section else base


def _prepare(text: str) -> str:
    """Normalise line endings and non-breaking spaces, PRESERVING space runs.

    The run of spaces after an item number is the only thing distinguishing a
    real heading from a cross-reference in the dominant dialect, so collapsing
    whitespace before splitting silently destroys section detection.
    """
    return text.replace("\r\n", "\n").replace("\xa0", " ")


def _normalize_whitespace(text: str) -> str:
    """Collapse whitespace. Applied per-section, after splitting."""
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _part_at(offset: int, parts: list[tuple[int, str]]) -> str | None:
    """The most recent PART heading at or before ``offset``."""
    current: str | None = None
    for start, roman in parts:
        if start <= offset:
            current = roman
        else:
            break
    return current


def _item_matches(text: str) -> list[re.Match[str]]:
    """Candidate Item headings from every dialect, look-alikes rejected.

    Both patterns are always applied and the results merged: a filing may use
    one dialect for some sections and the other elsewhere, and trying them in
    sequence lets a single spurious match from the first suppress the second
    entirely.
    """
    found: list[re.Match[str]] = []
    seen: set[int] = set()
    for rx in (_ITEM_RUN_RE, _ITEM_LINE_RE, _ITEM_TITLE_RE):
        for m in rx.finditer(text):
            title = (m.group(2) or "").strip()
            if len(title) < 3 or _CROSSREF_RE.match(title):
                continue
            # A pipe immediately after the number means this is a ToC table row.
            if "|" in text[m.start() : m.start() + 60]:
                continue
            # Quoted mention => cross-reference, not a heading.
            if text[max(0, m.start() - 2) : m.start()].strip()[-1:] in _QUOTES:
                continue
            if any(q in title[:44] for q in _QUOTES):
                continue
            # The two patterns can match the same heading at slightly different
            # offsets (one includes the preceding newline); dedupe by proximity.
            if any(abs(m.start() - s) <= 2 for s in seen):
                continue
            seen.add(m.start())
            found.append(m)
    found.sort(key=lambda m: m.start())
    return found


def _split_sections(text: str, form: str | None) -> list[tuple[str, str | None, str | None, str]]:
    """Split into ``(label, item, topic, body)`` tuples, aware of form type."""
    is_10q = bool(form and "10-Q" in form.upper())
    parts = [(m.start(), m.group(1).upper()) for m in _PART_RE.finditer(text)]
    matches = _item_matches(text)

    # Filings repeat Item headings in the table of contents, and a 10-Q reuses
    # numbers across parts. Rather than assuming the real section is the last
    # occurrence, keep the occurrence with the LARGEST body — measured as the
    # gap to the next candidate heading. Table-of-contents entries sit packed a
    # few characters apart; real sections span thousands. This also picks the
    # substantive Part I Item 2 (MD&A) over the two-line Part II Item 2 when
    # PART headings did not survive the conversion.
    starts = [m.start() for m in matches] + [len(text)]
    kept: dict[tuple[str | None, str], tuple[int, re.Match[str]]] = {}
    for i, m in enumerate(matches):
        item = m.group(1).upper()
        key = (_part_at(m.start(), parts) if is_10q else None, item)
        span = starts[i + 1] - m.start()
        prev = kept.get(key)
        if prev is None or span > prev[0]:
            kept[key] = (span, m)
    ordered = sorted((v[1] for v in kept.values()), key=lambda m: m.start())

    if not ordered:
        return [("Full filing", None, None, text)]

    sections: list[tuple[str, str | None, str | None, str]] = []
    preamble = text[: ordered[0].start()].strip()
    pre_words = preamble.split()
    if len(pre_words) >= MIN_CHUNK_WORDS:
        # Only the genuine cover page and table of contents get the "cover"
        # tag, which carries a ranking penalty. When the first detected heading
        # is deep into the document, everything before it is real filing text
        # that simply was not labelled, and penalising it would bury exactly the
        # content the question is about.
        head = " ".join(pre_words[:COVER_MAX_WORDS])
        sections.append(("Cover / Table of contents", None, "cover", head))
        rest = pre_words[COVER_MAX_WORDS:]
        if len(rest) >= MIN_CHUNK_WORDS:
            # Everything before Item 1 in a filing whose sections we DID parse
            # is front matter — forward-looking-statement disclaimers and
            # similar boilerplate. It is genuine text, so it stays retrievable,
            # but it is demoted: it repeats phrases like "risk factors" without
            # containing any, and otherwise crowds out real Item 1A content.
            sections.append(("Front matter", None, "front_matter", " ".join(rest)))

    for i, m in enumerate(ordered):
        item = m.group(1).upper()
        end = ordered[i + 1].start() if i + 1 < len(ordered) else len(text)
        body = text[m.start() : end].strip()
        if len(body.split()) < MIN_CHUNK_WORDS:
            continue

        part = _part_at(m.start(), parts)
        if is_10q and part:
            label = _10Q_LABELS.get((part, item))
            topic = _10Q_TOPICS.get((part, item))
        elif is_10q:
            label, topic = _10Q_ITEM_FALLBACK.get(item, (None, None))
        else:
            label, topic = None, None
        if label is None:
            label = _ITEM_LABELS.get(item)
            topic = topic or _TOPIC_BY_ITEM.get(("10-K", item))
        if label is None:
            # In the run-on dialect the captured title bleeds into the body, so
            # keep only the leading title-ish words.
            tail = re.split(r"(?<=[a-z])(?=[A-Z])", m.group(2).strip(" .:-–—"))[0]
            tail = tail.strip()[:60]
            label = f"Item {item} - {tail}" if tail else f"Item {item}"

        sections.append((label, item, topic, body))

    return sections or [("Full filing", None, None, text)]


def _window(words: list[str], size: int, overlap: int) -> Iterator[list[str]]:
    if len(words) <= size:
        yield words
        return
    step = max(1, size - overlap)
    for start in range(0, len(words), step):
        window = words[start : start + size]
        if len(window) < MIN_CHUNK_WORDS and start > 0:
            break
        yield window
        if start + size >= len(words):
            break


def chunk_filing(filing: Filing) -> list[Chunk]:
    """Chunk one filing into section-aware, overlapping windows."""
    text = _prepare(filing.text)
    meta = filing.meta()
    meta["label"] = filing.label

    chunks: list[Chunk] = []
    for section_label, item, topic, body in _split_sections(text, filing.form):
        words = _normalize_whitespace(body).split()
        for idx, window in enumerate(_window(words, WORDS_PER_CHUNK, WORD_OVERLAP)):
            if len(window) < MIN_CHUNK_WORDS:
                continue
            slug = (item or section_label[:4]).replace(" ", "")
            chunks.append(
                Chunk(
                    chunk_id=f"{filing.doc_id}::{slug}::{idx}",
                    doc_id=filing.doc_id,
                    text=" ".join(window),
                    section=section_label,
                    item=item,
                    topic=topic,
                    meta=meta,
                )
            )
    return chunks


def chunk_corpus(filings: list[Filing]) -> list[Chunk]:
    chunks: list[Chunk] = []
    sectioned = 0
    for f in filings:
        fc = chunk_filing(f)
        if any(c.item for c in fc):
            sectioned += 1
        chunks.extend(fc)

    n = len(filings)
    pct = 100.0 * sectioned / n if n else 0.0
    print(f"[chunking] {len(chunks)} chunks from {n} filings")
    print(
        f"[chunking] section headings detected in {sectioned}/{n} filings ({pct:.0f}%); "
        f"the remainder are chunked flat and still retrievable"
    )
    topics = {}
    for c in chunks:
        topics[c.topic or "(none)"] = topics.get(c.topic or "(none)", 0) + 1
    top = sorted(topics.items(), key=lambda kv: -kv[1])[:8]
    print("[chunking] chunks by topic: " + ", ".join(f"{k}={v}" for k, v in top))
    return chunks
