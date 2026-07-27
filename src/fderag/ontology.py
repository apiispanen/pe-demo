"""A domain ontology over the filings corpus.

The corpus is not a flat bag of documents — it has structure worth making
explicit: issuers belong to sectors, file periodic reports, and each report is
built from the same regulated sections, which map to a small set of disclosure
topics. That structure is a genuine ontology, and it is derivable entirely from
metadata we already carry on every chunk. No LLM is involved.

    Sector ──has──▶ Company ──files──▶ Filing ──contains──▶ Section ──is──▶ Topic
                                          └──covers──▶ Fiscal Year

This module supplies the one piece of domain knowledge the metadata lacks — a
company's sector — and aggregates the rest from the index.
"""

from __future__ import annotations

from typing import Any, Iterable

# GICS-style sector for each issuer in the corpus. Hand-classified: these are
# large, unambiguous US large-caps, and the classification is the sort of
# reference data a real deployment would pull from a security master.
SECTORS: dict[str, str] = {
    # Information Technology
    "AAPL": "Information Technology", "ADBE": "Information Technology",
    "AMD": "Information Technology", "CRM": "Information Technology",
    "CSCO": "Information Technology", "IBM": "Information Technology",
    "INTC": "Information Technology", "MSFT": "Information Technology",
    "NVDA": "Information Technology", "ORCL": "Information Technology",
    # Communication Services
    "CMCSA": "Communication Services", "DIS": "Communication Services",
    "GOOG": "Communication Services", "META": "Communication Services",
    "NFLX": "Communication Services", "T": "Communication Services",
    "VZ": "Communication Services",
    # Financials
    "AXP": "Financials", "BAC": "Financials", "BLK": "Financials",
    "BRK": "Financials", "GS": "Financials", "JPM": "Financials",
    "MA": "Financials", "MS": "Financials", "V": "Financials",
    # Health Care
    "ABBV": "Health Care", "JNJ": "Health Care", "LLY": "Health Care",
    "MRK": "Health Care", "PFE": "Health Care", "TMO": "Health Care",
    "UNH": "Health Care",
    # Consumer Discretionary
    "AMZN": "Consumer Discretionary", "HD": "Consumer Discretionary",
    "MCD": "Consumer Discretionary", "NKE": "Consumer Discretionary",
    "SBUX": "Consumer Discretionary", "TSLA": "Consumer Discretionary",
    "TGT": "Consumer Discretionary",
    # Consumer Staples
    "COST": "Consumer Staples", "KO": "Consumer Staples", "PEP": "Consumer Staples",
    "PG": "Consumer Staples", "WMT": "Consumer Staples",
    # Industrials
    "BA": "Industrials", "CAT": "Industrials", "DE": "Industrials",
    "GE": "Industrials", "LMT": "Industrials", "RTX": "Industrials",
    "UPS": "Industrials",
    # Energy
    "CVX": "Energy", "XOM": "Energy",
}

# Fixed sector order → categorical colour slot (validated dataviz palette).
SECTOR_ORDER: list[str] = [
    "Information Technology", "Financials", "Health Care", "Consumer Discretionary",
    "Communication Services", "Consumer Staples", "Industrials", "Energy",
]

# Human labels for the disclosure topics chunks are tagged with.
TOPIC_LABELS: dict[str, str] = {
    "risk_factors": "Risk Factors",
    "mdna": "MD&A",
    "financials": "Financial Statements",
    "business": "Business",
    "market_risk": "Market Risk",
    "legal": "Legal Proceedings",
    "controls": "Controls & Procedures",
    "governance": "Governance",
    "properties": "Properties",
    "cover": "Cover / ToC",
    "front_matter": "Front Matter",
}

# Cross-cutting risk/topic THEMES, detected by scanning the filing text for
# characteristic phrases. Unlike sectors (which partition companies) themes are
# many-to-many and reveal structure that a sector breakdown hides — e.g. that
# NVIDIA, AMD and Intel share export-control exposure, or that Pfizer, Merck and
# UnitedHealth all face drug-pricing / IRA risk. Detection is deterministic
# phrase matching; no model is involved.
THEMES: dict[str, tuple[str, tuple[str, ...]]] = {
    "export_controls": ("Export Controls & Tariffs",
        ("export control", "export license", "trade restriction", "tariff", "economic sanction")),
    "drug_pricing": ("Drug Pricing / IRA",
        ("drug price negotiation", "medicare drug", "loss of exclusivity", "biosimilar", "340b", "pharmacy benefit")),
    "cybersecurity": ("Cybersecurity",
        ("cybersecurity", "cyberattack", "cyber-attack", "data breach", "ransomware")),
    "supply_chain": ("Supply Chain",
        ("supply chain", "single source", "single-source", "component shortage", "sole supplier")),
    "ai": ("Artificial Intelligence",
        ("artificial intelligence", "generative ai", "machine learning", "large language model")),
    "climate": ("Climate & Sustainability",
        ("climate change", "greenhouse gas", "carbon emission", "net zero", "extreme weather")),
    "litigation": ("Litigation & Antitrust",
        ("antitrust", "class action", "patent infringement", "monopoli")),
    "interest_rates": ("Interest Rate & Credit Risk",
        ("interest rate risk", "net interest income", "credit losses", "basel iii", "capital adequacy")),
    "fx": ("Foreign Exchange",
        ("foreign currency", "foreign exchange", "exchange rate fluctuat", "currency fluctuat")),
    "data_privacy": ("Data Privacy & Regulation",
        ("data privacy", "gdpr", "general data protection", "personal data", "privacy law")),
    "ip": ("Intellectual Property",
        ("intellectual property", "patent portfolio", "trade secret", "patent infringement")),
    "labor": ("Labor & Workforce",
        ("labor union", "collective bargaining", "work stoppage", "organized labor")),
}
# A theme is linked to a company only when it is genuinely *concentrated* in
# that company's disclosures: present in at least THEME_MIN_CHUNKS chunks AND in
# at least THEME_MIN_DENSITY of them. Density (not raw count) is what separates
# a defining risk from a passing mention — "cybersecurity" appears in nearly
# every filing, but it is materially concentrated only in some.
THEME_MIN_CHUNKS = 4
THEME_MIN_DENSITY = 0.03

# The ontology schema, surfaced verbatim in the UI so the model of the data is
# explicit rather than implied.
SCHEMA: dict[str, Any] = {
    "node_types": [
        {"type": "Sector", "desc": "GICS sector grouping"},
        {"type": "Company", "desc": "SEC registrant / issuer"},
        {"type": "Filing", "desc": "A 10-K or 10-Q report"},
        {"type": "Section", "desc": "A regulated Item (e.g. Item 1A)"},
        {"type": "Topic", "desc": "Disclosure category a section maps to"},
        {"type": "Theme", "desc": "Cross-cutting risk shared across companies"},
        {"type": "FiscalYear", "desc": "Reporting period"},
    ],
    "relationships": [
        {"from": "Company", "rel": "belongs to", "to": "Sector"},
        {"from": "Company", "rel": "files", "to": "Filing"},
        {"from": "Filing", "rel": "is form", "to": "10-K / 10-Q"},
        {"from": "Filing", "rel": "covers", "to": "FiscalYear"},
        {"from": "Filing", "rel": "contains", "to": "Section"},
        {"from": "Section", "rel": "is", "to": "Topic"},
        {"from": "Company", "rel": "faces", "to": "Theme"},
    ],
}


def sector_of(ticker: str | None) -> str:
    return SECTORS.get((ticker or "").upper(), "Other")


def _count(values: Iterable[str]) -> dict[str, int]:
    out: dict[str, int] = {}
    for v in values:
        out[v] = out.get(v, 0) + 1
    return out


def build_ontology(chunks: Iterable[Any]) -> dict[str, Any]:
    """Aggregate index chunks into the ontology instance (nodes + rollups)."""
    companies: dict[str, dict[str, Any]] = {}
    topics: dict[str, dict[str, Any]] = {}
    theme_totals: dict[str, dict[str, Any]] = {}
    doc_form: dict[str, str] = {}   # doc_id -> form, for filing-level counts
    doc_ids: set[str] = set()

    for c in chunks:
        meta = getattr(c, "meta", {}) or {}
        ticker = (meta.get("ticker") or "").upper()
        if not ticker:
            continue
        doc_ids.add(c.doc_id)
        if meta.get("form"):
            doc_form[c.doc_id] = str(meta["form"]).upper()
        co = companies.setdefault(
            ticker,
            {
                "ticker": ticker,
                "company": meta.get("company") or ticker,
                "sector": sector_of(ticker),
                "docs": set(),
                "forms": set(),
                "years": set(),
                "topics": {},
                "themes": {},
                "n_chunks": 0,
            },
        )
        co["docs"].add(c.doc_id)
        co["n_chunks"] += 1
        if meta.get("form"):
            co["forms"].add(str(meta["form"]).upper())
        if meta.get("fiscal_year"):
            co["years"].add(int(meta["fiscal_year"]))

        topic = c.topic
        if topic and topic not in ("cover", "front_matter"):
            co["topics"][topic] = co["topics"].get(topic, 0) + 1
            t = topics.setdefault(topic, {"key": topic, "label": TOPIC_LABELS.get(topic, topic), "n_chunks": 0, "companies": set()})
            t["n_chunks"] += 1
            t["companies"].add(ticker)

        # Cross-cutting themes: phrase-match the chunk text.
        text_l = (c.text or "").lower()
        for key, (_label, phrases) in THEMES.items():
            if any(p in text_l for p in phrases):
                co["themes"][key] = co["themes"].get(key, 0) + 1

    company_list = []
    for co in companies.values():
        _tot = max(co["n_chunks"], 1)
        themes = [
            {"key": k, "label": THEMES[k][0], "n_chunks": v, "density": round(v / _tot, 4)}
            for k, v in co["themes"].items()
            if v >= THEME_MIN_CHUNKS and v / _tot >= THEME_MIN_DENSITY
        ]
        themes.sort(key=lambda x: -x["density"])
        for th in themes:
            tt = theme_totals.setdefault(
                th["key"], {"key": th["key"], "label": th["label"], "companies": [], "n_chunks": 0}
            )
            tt["companies"].append(co["ticker"])
            tt["n_chunks"] += th["n_chunks"]
        company_list.append(
            {
                "ticker": co["ticker"],
                "company": co["company"],
                "sector": co["sector"],
                "n_filings": len(co["docs"]),
                "forms": sorted(co["forms"]),
                "years": sorted(co["years"]),
                "n_chunks": co["n_chunks"],
                "topics": sorted(
                    ({"key": k, "label": TOPIC_LABELS.get(k, k), "n_chunks": v} for k, v in co["topics"].items()),
                    key=lambda x: -x["n_chunks"],
                ),
                "themes": themes,
            }
        )
    company_list.sort(key=lambda x: (x["sector"], x["ticker"]))

    sector_rollup = []
    for name in SECTOR_ORDER:
        members = [c for c in company_list if c["sector"] == name]
        if members:
            sector_rollup.append(
                {
                    "name": name,
                    "slot": SECTOR_ORDER.index(name),
                    "companies": [c["ticker"] for c in members],
                    "n_companies": len(members),
                    "n_filings": sum(c["n_filings"] for c in members),
                }
            )

    topic_list = sorted(
        ({"key": t["key"], "label": t["label"], "n_chunks": t["n_chunks"], "n_companies": len(t["companies"])} for t in topics.values()),
        key=lambda x: -x["n_chunks"],
    )

    # Theme rollup, ordered by cross-sector reach (how many issuers face it).
    theme_list = []
    for key in THEMES:
        tt = theme_totals.get(key)
        if not tt or len(tt["companies"]) < 2:
            continue
        members = sorted(tt["companies"])
        sectors = sorted({sector_of(t) for t in members})
        theme_list.append(
            {
                "key": key,
                "label": tt["label"],
                "companies": members,
                "n_companies": len(members),
                "n_sectors": len(sectors),
                "sectors": sectors,
                "n_chunks": tt["n_chunks"],
            }
        )
    theme_list.sort(key=lambda x: (-x["n_companies"], -x["n_chunks"]))

    return {
        "sectors": sector_rollup,
        "sector_order": SECTOR_ORDER,
        "companies": company_list,
        "topics": topic_list,
        "themes": theme_list,
        "totals": {
            "n_companies": len(company_list),
            "n_filings": len(doc_ids),
            "n_sectors": len(sector_rollup),
            "n_themes": len(theme_list),
            "by_form": _count(doc_form.values()),
        },
        "schema": SCHEMA,
    }
