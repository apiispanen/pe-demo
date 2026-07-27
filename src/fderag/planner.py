"""Deterministic query planning.

A conventional RAG stack would ask an LLM to rewrite the query, pick filters and
decide which companies are in scope. We cannot: the brief allows exactly one LLM
call, and that call is reserved for the answer. So planning is done in plain
Python against the corpus's own metadata.

That constraint turns out to be a feature. Planning is free, instant,
deterministic and inspectable — the UI can show the client exactly which
companies, years and sections were selected and why, with no model in the loop
to hallucinate a filter.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from .chunking import SECTION_TOPICS

# Informal names that will not match a registrant's legal name. Company names
# themselves come from the corpus (every filing carries a "Company:" header), so
# this table only needs to cover colloquialisms, brands and abbreviations —
# "Google" for Alphabet, "Chase" for JPMorgan, "Facebook" for Meta.
_ALIASES: dict[str, tuple[str, ...]] = {
    "AAPL": ("apple",),
    "MSFT": ("microsoft",),
    "NVDA": ("nvidia",),
    "GOOG": ("alphabet", "google"),
    "AMZN": ("amazon",),
    "META": ("meta", "facebook", "instagram"),
    "TSLA": ("tesla",),
    "JPM": ("jpmorgan", "jp morgan", "j.p. morgan", "chase"),
    "BAC": ("bank of america", "bofa", "merrill"),
    "GS": ("goldman sachs", "goldman"),
    "MS": ("morgan stanley",),
    "AXP": ("american express", "amex"),
    "BLK": ("blackrock",),
    "BRK": ("berkshire", "berkshire hathaway", "buffett"),
    "V": ("visa",),
    "MA": ("mastercard",),
    "JNJ": ("johnson & johnson", "johnson and johnson", "j&j"),
    "PFE": ("pfizer",),
    "MRK": ("merck",),
    "ABBV": ("abbvie",),
    "LLY": ("eli lilly", "lilly"),
    "UNH": ("unitedhealth", "united health"),
    "TMO": ("thermo fisher", "thermofisher"),
    "XOM": ("exxon", "exxonmobil", "exxon mobil"),
    "CVX": ("chevron",),
    "WMT": ("walmart", "wal-mart"),
    "COST": ("costco",),
    "HD": ("home depot",),
    "TGT": ("target corporation",),
    "PG": ("procter & gamble", "procter and gamble", "p&g"),
    "KO": ("coca-cola", "coca cola", "coke"),
    "PEP": ("pepsico", "pepsi"),
    "MCD": ("mcdonald", "mcdonalds"),
    "SBUX": ("starbucks",),
    "NKE": ("nike",),
    "DIS": ("disney", "walt disney"),
    "NFLX": ("netflix",),
    "CMCSA": ("comcast", "nbcuniversal"),
    "T": ("at&t", "at & t"),
    "VZ": ("verizon",),
    "INTC": ("intel",),
    "AMD": ("advanced micro", "amd"),
    "CRM": ("salesforce",),
    "ORCL": ("oracle",),
    "ADBE": ("adobe",),
    "CSCO": ("cisco",),
    "IBM": ("ibm", "international business machines"),
    "BA": ("boeing",),
    "CAT": ("caterpillar",),
    "DE": ("john deere", "deere"),
    "GE": ("general electric",),
    "LMT": ("lockheed", "lockheed martin"),
    "RTX": ("raytheon", "rtx"),
    "UPS": ("ups", "united parcel"),
}

# Sector groupings so "the major pharmaceutical companies" resolves to tickers.
# Membership is intersected with what the corpus actually contains at plan time.
_SECTORS: dict[str, tuple[str, ...]] = {
    "pharma": ("PFE", "MRK", "JNJ", "ABBV", "LLY", "UNH", "TMO"),
    "bank": ("JPM", "BAC", "GS", "MS", "AXP", "BLK", "V", "MA", "BRK"),
    "tech": (
        "AAPL", "MSFT", "NVDA", "GOOG", "AMZN", "META", "INTC", "AMD",
        "ORCL", "CRM", "ADBE", "CSCO", "IBM",
    ),
    "energy": ("XOM", "CVX"),
    "auto": ("TSLA",),
    "retail": ("WMT", "COST", "HD", "TGT", "AMZN", "MCD", "SBUX", "NKE"),
    "telecom": ("T", "VZ", "CMCSA", "DIS", "NFLX"),
    "industrial": ("BA", "CAT", "DE", "GE", "LMT", "RTX", "UPS"),
    "consumer": ("PG", "KO", "PEP", "MCD", "SBUX", "NKE", "COST", "WMT"),
}

_SECTOR_TRIGGERS: dict[str, tuple[str, ...]] = {
    "pharma": ("pharmaceutical", "pharma", "drug maker", "drugmaker", "biotech", "healthcare"),
    "bank": ("bank", "banking", "financial institution", "lender", "wall street"),
    "tech": ("tech", "technology", "software", "semiconductor", "chip"),
    "energy": ("energy", "oil", "gas", "petroleum"),
    "auto": ("auto", "automotive", "carmaker", "vehicle manufacturer"),
    "retail": ("retail", "retailer", "big box"),
    "telecom": ("telecom", "telecommunications", "media", "streaming", "wireless"),
    "industrial": ("industrial", "aerospace", "defense", "defence", "manufacturer"),
    "consumer": ("consumer goods", "consumer staples", "beverage", "food"),
}

_TOPIC_TRIGGERS: dict[str, tuple[str, ...]] = {
    "risk": (
        "risk", "threat", "exposure", "headwind", "uncertainty", "litigation",
        "regulatory", "regulation", "compliance", "cyber", "competition",
        "challenge", "concern", "vulnerability", "disruption",
    ),
    "financial": (
        "revenue", "growth", "margin", "earnings", "profit", "income", "cash flow",
        "guidance", "outlook", "expense", "cost", "segment", "sales", "eps",
        "financial", "performance", "results", "capital",
    ),
    "business": ("business", "product", "strategy", "market", "customer", "operations", "segment"),
    "legal": ("lawsuit", "litigation", "legal proceeding", "investigation", "settlement"),
    "governance": ("governance", "executive", "compensation", "board", "internal control"),
}

# Uppercase words that are English/finance jargon, not ticker mentions.
_TICKER_STOPWORDS = frozenset(
    {
        "US", "USA", "SEC", "CEO", "CFO", "COO", "AI", "AND", "AS", "AT", "AN",
        "AB", "AM", "AR", "BE", "BY", "DO", "GO", "HE", "IF", "IN", "IS", "IT",
        "ME", "MY", "NO", "OF", "ON", "OR", "SO", "TO", "UP", "WE", "AGO",
        "ALL", "ANY", "ARE", "CAN", "FOR", "HAS", "HOW", "ITS", "MAY", "NEW",
        "NOT", "NOW", "ONE", "OUR", "OUT", "SEE", "THE", "TWO", "WAS", "WHO",
        "WHY", "YOY", "EPS", "GAAP", "IPO", "ESG", "FY", "Q1", "Q2", "Q3", "Q4",
        "RD", "IT", "HR", "PE", "VC", "ROI", "KPI", "GDP", "CPI", "FDA", "FTC",
        "DOJ", "EU", "UK", "IRA", "TAM",
    }
)

_YEAR_RE = re.compile(r"\b(20[12]\d)\b")
_FY_RE = re.compile(r"\bfy\s?(\d{2,4})\b", re.IGNORECASE)

# Questions about change need a baseline period, not just the window named.
# "How has revenue changed over the last two years" is unanswerable from two
# data points unless the year before them is also in context.
_TREND_TRIGGERS = (
    "change", "changed", "trend", "trajectory", "over time", "growth",
    "grown", "improve", "deteriorat", "compare", "versus", " vs ",
    "year over year", "yoy", "since", "evolv", "shift",
)

DEFAULT_TOTAL_CHUNKS = 24
MIN_CHUNKS_PER_ENTITY = 5


@dataclass
class QueryPlan:
    """The retrieval strategy chosen for one question, fully inspectable."""

    question: str
    tickers: list[str] = field(default_factory=list)
    years: list[int] = field(default_factory=list)
    forms: list[str] = field(default_factory=list)
    topics: list[str] = field(default_factory=list)
    boost_topics: list[str] = field(default_factory=list)
    total_chunks: int = DEFAULT_TOTAL_CHUNKS
    per_entity_chunks: int = DEFAULT_TOTAL_CHUNKS
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "question": self.question,
            "tickers": self.tickers,
            "years": self.years,
            "forms": self.forms,
            "topics": self.topics,
            "boost_topics": self.boost_topics,
            "total_chunks": self.total_chunks,
            "per_entity_chunks": self.per_entity_chunks,
            "notes": self.notes,
        }


def _match_entities(q: str, known: dict[str, str]) -> list[str]:
    """Resolve company mentions to tickers present in the corpus."""
    found: list[str] = []

    def add(t: str) -> None:
        if t in known and t not in found:
            found.append(t)

    # 1. Explicit uppercase ticker mentions, e.g. "NVDA". Two characters minimum:
    # this corpus contains the single-letter tickers T (AT&T) and V (Visa), and
    # matching a bare capital letter in prose produces nonsense. Those two are
    # reachable through the alias table instead.
    for token in re.findall(r"\b[A-Z]{2,5}\b", q):
        if token in known and token not in _TICKER_STOPWORDS:
            add(token)

    # 2. Company names from the corpus manifest itself (most reliable).
    lower = q.lower()
    for ticker, company in known.items():
        if not company or company.upper() == ticker:
            continue
        core = re.sub(
            r"\b(inc|corp|corporation|company|co|plc|ltd|limited|holdings|group|the)\b\.?",
            "",
            company.lower(),
        ).strip(" ,.&")
        if len(core) >= 4 and core in lower:
            add(ticker)

    # 3. Well-known aliases as a fallback.
    for ticker, names in _ALIASES.items():
        if ticker in known and any(n in lower for n in names):
            add(ticker)

    return found


def _match_sectors(q: str, known: dict[str, str]) -> tuple[list[str], str | None]:
    lower = q.lower()
    for sector, triggers in _SECTOR_TRIGGERS.items():
        if any(t in lower for t in triggers):
            members = [t for t in _SECTORS[sector] if t in known]
            if members:
                return members, sector
    return [], None


def _match_years(q: str, known_years: Iterable[int]) -> list[int]:
    known = sorted(known_years)
    lower = q.lower()
    years = {int(y) for y in _YEAR_RE.findall(q) if int(y) in known}
    for m in _FY_RE.findall(q):
        y = int(m) if len(m) == 4 else 2000 + int(m)
        if y in known:
            years.add(y)

    if not years and known:
        m = re.search(r"last\s+(two|three|four|2|3|4|few)\s+year", lower)
        if m:
            word = m.group(1)
            n = {"two": 2, "three": 3, "four": 4, "few": 3}.get(word, None)
            n = n if n else int(word)
            years.update(known[-n:])
        elif any(w in lower for w in ("most recent", "latest", "current", "this year")):
            years.add(known[-1])
    return sorted(years)


def _match_forms(q: str) -> list[str]:
    lower = q.lower()
    forms: list[str] = []
    if "10-k" in lower or "10k" in lower or "annual report" in lower:
        forms.append("10-K")
    if "10-q" in lower or "10q" in lower or "quarterly" in lower:
        forms.append("10-Q")
    return forms


def _match_topics(q: str) -> list[str]:
    lower = q.lower()
    scored: list[tuple[int, str]] = []
    for topic, triggers in _TOPIC_TRIGGERS.items():
        n = sum(1 for t in triggers if t in lower)
        if n:
            scored.append((n, topic))
    scored.sort(reverse=True)
    return [t for _, t in scored] or ["business"]


def plan_query(
    question: str,
    corpus_facts: dict[str, Any],
    total_chunks: int = DEFAULT_TOTAL_CHUNKS,
) -> QueryPlan:
    """Derive filters and retrieval budget for ``question``, without an LLM."""
    known: dict[str, str] = corpus_facts.get("tickers", {})
    known_years: list[int] = corpus_facts.get("years", [])
    notes: list[str] = []

    tickers = _match_entities(question, known)
    if tickers:
        notes.append(f"Named {len(tickers)} company(ies) directly: {', '.join(tickers)}")
    else:
        tickers, sector = _match_sectors(question, known)
        if tickers:
            notes.append(f"Matched sector '{sector}' to {len(tickers)} issuers in corpus")

    if not tickers:
        notes.append("No company identified; searching the whole corpus")

    years = _match_years(question, known_years)
    if years and any(t in question.lower() for t in _TREND_TRIGGERS):
        baseline = max((y for y in known_years if y < min(years)), default=None)
        if baseline is not None:
            years = sorted({*years, baseline})
            notes.append(
                f"Trend question - added FY{baseline} as a baseline so change can be measured"
            )
    if years:
        notes.append(f"Restricted to fiscal year(s): {', '.join(map(str, years))}")

    forms = _match_forms(question)
    if forms:
        notes.append(f"Restricted to form type(s): {', '.join(forms)}")

    topics = _match_topics(question)
    boost: list[str] = []
    for t in topics[:2]:
        boost.extend(SECTION_TOPICS.get(t, ()))
    boost = list(dict.fromkeys(boost))
    if boost:
        notes.append(f"Intent '{topics[0]}' - boosting sections: {', '.join(boost)}")

    # Multi-entity fairness: give every company its own slice of the context
    # budget. Without this, one verbose filer dominates a comparison question.
    if len(tickers) > 1:
        per_entity = max(MIN_CHUNKS_PER_ENTITY, total_chunks // len(tickers))
        notes.append(
            f"Comparison detected - reserving {per_entity} chunks per company "
            "so no single filer dominates the context"
        )
    else:
        per_entity = total_chunks

    return QueryPlan(
        question=question,
        tickers=tickers,
        years=years,
        forms=forms,
        topics=topics,
        boost_topics=boost,
        total_chunks=total_chunks,
        per_entity_chunks=per_entity,
        notes=notes,
    )
