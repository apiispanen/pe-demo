"""Retrieval-tier evaluation, importable by the CLI, the Modal arm and the web app.

The metrics here make **no LLM call**. They run the real retriever over a
hand-built eval set and measure whether the filing text an analyst would need
actually reaches the context. Because they are deterministic and free, they can
be computed on demand and surfaced live in the UI — the numbers are recomputed
against the deployed index, not baked into a doc.

The answer-tier checks (citations resolve, required headings present, declines
the unanswerable control) stay in ``scripts/evaluate.py`` because they cost one
model call per case and are not something to run on a page view.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .retrieval import RetrievalResult

# The eval set is authored once in ``eval/eval_set.json``. Resolve it from the
# repo layout (local + tests), the Modal image mount, or a packaged copy — first
# existing wins — so the same code runs in every context without a second copy
# drifting out of sync.
_EVAL_CANDIDATES = (
    os.environ.get("FDERAG_EVAL_SET"),
    str(Path(__file__).resolve().parents[2] / "eval" / "eval_set.json"),
    "/root/eval/eval_set.json",
    str(Path(__file__).resolve().parent / "eval_set.json"),
)


def eval_set_path() -> Path:
    for cand in _EVAL_CANDIDATES:
        if cand and Path(cand).is_file():
            return Path(cand)
    raise FileNotFoundError(
        "eval_set.json not found; looked in: "
        + ", ".join(c for c in _EVAL_CANDIDATES if c)
    )


def load_eval_cases() -> list[dict[str, Any]]:
    spec = json.loads(eval_set_path().read_text(encoding="utf-8"))
    return spec["cases"]


def evaluate_retrieval(case: dict, result: RetrievalResult) -> dict[str, Any]:
    """Metrics computable without generating an answer.

    Kept identical to the CLI's original definition so the surfaced numbers and
    ``scripts/evaluate.py`` never disagree.
    """
    hits = result.hits
    context = "\n".join(h.chunk.text for h in hits).lower()
    got_tickers = {(h.chunk.meta.get("ticker") or "").upper() for h in hits}

    want = set(case.get("expect_tickers", []))
    forbid = set(case.get("forbid_tickers", []))
    covered = want & got_tickers
    leaked = forbid & got_tickers

    # ``hits`` is returned in presentation order (grouped by company). Ranking
    # quality must be measured against score order or this silently reports
    # alphabetical position.
    by_score = sorted(hits, key=lambda h: -h.score)
    want_topics = set(case.get("expect_topics", []))
    available = sum(1 for h in hits if h.chunk.topic in want_topics)
    k = min(10, len(by_score))
    top_n = by_score[:k]
    on_topic = sum(1 for h in top_n if h.chunk.topic in want_topics) if want_topics else 0
    denom = min(k, available) if want_topics else 0

    evidence = case.get("expect_evidence", [])
    found_evidence = [e for e in evidence if e.lower() in context]

    return {
        "id": case["id"],
        "n_hits": len(hits),
        "entity_recall": (len(covered), len(want)),
        "entity_leakage": sorted(leaked),
        "section_precision": (min(on_topic, denom), denom),
        "top1_on_topic": (by_score[0].chunk.topic in want_topics) if (want_topics and by_score) else None,
        "evidence_recall": (len(found_evidence), len(evidence)),
        "missing_evidence": [e for e in evidence if e not in found_evidence],
    }


def _pct(n: int, d: int) -> float | None:
    return round(100.0 * n / d, 1) if d else None


def run_retrieval_eval(index, total_chunks: int = 24) -> dict[str, Any]:
    """Run every eval case through the real retriever and aggregate the metrics.

    Deterministic and LLM-free. Returns a JSON-friendly structure the UI renders
    directly: a per-case table plus corpus-level totals.
    """
    from .pipeline import run_retrieval

    cases = load_eval_cases()
    rows: list[dict[str, Any]] = []
    t = {"ent_n": 0, "ent_d": 0, "sec_n": 0, "sec_d": 0,
         "ev_n": 0, "ev_d": 0, "leaks": 0, "top1_n": 0, "top1_d": 0}

    for case in cases:
        result = run_retrieval(index, case["question"], total_chunks=total_chunks)
        m = evaluate_retrieval(case, result)

        er, ed = m["entity_recall"]
        sn, sd = m["section_precision"]
        en, ed2 = m["evidence_recall"]
        passed = not m["entity_leakage"] and er == ed and en == ed2

        rows.append({
            "id": m["id"],
            "question": case["question"],
            "expect_tickers": case.get("expect_tickers", []),
            "n_hits": m["n_hits"],
            "entity_recall": [er, ed],
            "section_recall": [sn, sd],
            "section_pct": _pct(sn, sd),
            "top1_on_topic": m["top1_on_topic"],
            "evidence_recall": [en, ed2],
            "missing_evidence": m["missing_evidence"],
            "leakage": m["entity_leakage"],
            # Only the deliberate out-of-corpus case is a control; a question
            # with no required ticker (e.g. a cross-corpus theme query) is still
            # a normal, answerable case and is scored on evidence recall.
            "unanswerable": case.get("id") == "unanswerable-control",
            "passed": passed,
        })

        t["ent_n"] += er; t["ent_d"] += ed
        t["sec_n"] += sn; t["sec_d"] += sd
        t["ev_n"] += en; t["ev_d"] += ed2
        t["leaks"] += len(m["entity_leakage"])
        if m["top1_on_topic"] is not None:
            t["top1_d"] += 1
            t["top1_n"] += int(m["top1_on_topic"])

    summary = {
        "n_cases": len(cases),
        "total_chunks": total_chunks,
        "entity_recall": {"n": t["ent_n"], "d": t["ent_d"], "pct": _pct(t["ent_n"], t["ent_d"])},
        "section_recall_at_10": {"n": t["sec_n"], "d": t["sec_d"], "pct": _pct(t["sec_n"], t["sec_d"])},
        "top1_on_topic": {"n": t["top1_n"], "d": t["top1_d"]},
        "evidence_recall": {"n": t["ev_n"], "d": t["ev_d"], "pct": _pct(t["ev_n"], t["ev_d"])},
        "filter_leakage": t["leaks"],
    }
    return {"summary": summary, "cases": rows}
