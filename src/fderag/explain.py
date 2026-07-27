"""Explainability: turn an answer into an auditable account of how it was made.

The whole product thesis is "trust, but verify" — an investment committee will
only rely on a generated answer it can trace back to filings. This module
assembles the trace: what the planner decided and why, how each retrieved chunk
scored, which companies were well or thinly covered, and the exact single API
call that produced the answer. Nothing here calls an LLM; it is pure reporting
over objects the pipeline already built.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # avoid a circular import at runtime
    from .answer import AnswerResult

_CITE_RE = re.compile(r"\[S(\d+)\]")


def pipeline_trace(result: "AnswerResult") -> list[dict[str, Any]]:
    """One row per pipeline stage: what ran, how long it took, what it decided.

    This is the spine of the explanation — it makes the single-LLM-call
    architecture legible at a glance: four deterministic stages, then exactly
    one model call.
    """
    plan = result.retrieval.plan
    t = result.timings
    built = result.prompt

    entities = ", ".join(plan.tickers) if plan.tickers else "whole corpus"
    years = ", ".join(map(str, plan.years)) if plan.years else "all years"

    return [
        {
            "stage": "1. Understand",
            "engine": "deterministic (no LLM)",
            "seconds": None,
            "detail": (
                f"Parsed the question into filters: {entities}; {years}; "
                f"intent '{', '.join(plan.topics) or 'general'}'. "
                "No model call — planning is plain Python over corpus metadata."
            ),
        },
        {
            "stage": "2. Retrieve",
            "engine": result.retriever_location,
            "seconds": round(t.get("retrieval", 0.0), 2),
            "detail": (
                f"Ranked filing chunks and selected the top {len(result.retrieval.hits)} "
                f"across {result.coverage()['n_companies']} company(ies). "
                f"{sum(1 for d in result.retrieval.diagnostics if 'dropped' in d or 'relax' in d.lower())} "
                "filter relaxation(s)."
            ),
        },
        {
            "stage": "3. Assemble prompt",
            "engine": "deterministic (no LLM)",
            "seconds": round(t.get("prompt_build", 0.0), 2),
            "detail": (
                f"Built one prompt with {built.n_chunks_included} excerpts "
                f"(~{built.approx_total_tokens:,} tokens). "
                f"{built.n_chunks_dropped} chunk(s) dropped to fit the context budget."
            ),
        },
        {
            "stage": "4. Answer",
            "engine": f"{result.llm.provider} / {result.llm.model}",
            "seconds": round(t.get("llm", 0.0), 2),
            "detail": (
                f"Exactly {result.llm.api_calls} API call. "
                f"{result.llm.output_tokens or 0:,} output tokens, "
                f"stop reason '{result.llm.stop_reason or 'n/a'}'"
                + (" — TRUNCATED" if result.llm.truncated else "")
                + "."
            ),
        },
    ]


def coverage_report(result: "AnswerResult") -> dict[str, Any]:
    """Per-company evidence counts, so thin coverage is visible, not hidden.

    A three-way comparison that silently retrieved little for one company is the
    failure mode this product must not have. Surfacing per-company counts lets a
    reader see it directly, independently of whether the model flagged it.
    """
    hits = result.retrieval.hits
    by_company: dict[str, dict[str, Any]] = {}
    for i, h in enumerate(hits[: result.prompt.n_chunks_included], 1):
        tick = h.chunk.meta.get("ticker") or "?"
        entry = by_company.setdefault(
            tick,
            {
                "ticker": tick,
                "company": h.chunk.meta.get("company"),
                "n_chunks": 0,
                "sections": set(),
                "years": set(),
                "source_tags": [],
            },
        )
        entry["n_chunks"] += 1
        if h.chunk.item:
            entry["sections"].add(h.chunk.section)
        if h.chunk.meta.get("fiscal_year"):
            entry["years"].add(h.chunk.meta["fiscal_year"])
        entry["source_tags"].append(f"S{i}")

    companies = []
    counts = [e["n_chunks"] for e in by_company.values()]
    thin_threshold = max(2, (max(counts) // 3)) if counts else 0
    for e in sorted(by_company.values(), key=lambda x: -x["n_chunks"]):
        companies.append(
            {
                "ticker": e["ticker"],
                "company": e["company"],
                "n_chunks": e["n_chunks"],
                "sections": sorted(e["sections"]),
                "years": sorted(e["years"]),
                "source_tags": e["source_tags"],
                "thin": e["n_chunks"] <= thin_threshold and len(by_company) > 1,
            }
        )

    warnings = [d for d in result.retrieval.diagnostics if d.startswith("WARNING")]
    return {
        "n_companies": len(by_company),
        "companies": companies,
        "warnings": warnings,
        "balanced": len(set(counts)) <= 1 if len(counts) > 1 else True,
    }


def citation_audit(result: "AnswerResult") -> dict[str, Any]:
    """Cross-check the answer's [Sn] tags against the excerpts actually sent.

    An invalid citation — a tag with no matching excerpt — is the most dangerous
    failure, because a fabricated source looks exactly like a real one. This runs
    the same check the evaluation harness does, live, on every answer.
    """
    n_sources = result.prompt.n_chunks_included
    cited = sorted({int(m) for m in _CITE_RE.findall(result.answer)})
    valid = [c for c in cited if 1 <= c <= n_sources]
    invalid = [c for c in cited if c < 1 or c > n_sources]
    uncited_sources = [s for s in range(1, n_sources + 1) if s not in cited]
    return {
        "n_citations": len(_CITE_RE.findall(result.answer)),
        "distinct_sources_cited": len(valid),
        "n_sources_available": n_sources,
        "invalid_citations": [f"S{c}" for c in invalid],
        "uncited_sources": [f"S{c}" for c in uncited_sources],
        "all_citations_valid": not invalid,
        "coverage_pct": round(100.0 * len(valid) / n_sources, 1) if n_sources else 0.0,
    }


def sources_detail(result: "AnswerResult") -> list[dict[str, Any]]:
    """Every excerpt sent to the model, tagged, with its full scoring breakdown."""
    out = []
    for i, h in enumerate(result.retrieval.hits[: result.prompt.n_chunks_included], 1):
        m = h.chunk.meta
        out.append(
            {
                "tag": f"S{i}",
                "chunk_id": h.chunk.chunk_id,
                "citation": h.chunk.citation(),
                "ticker": m.get("ticker"),
                "company": m.get("company"),
                "form": m.get("form"),
                "fiscal_year": m.get("fiscal_year"),
                "filing_date": m.get("filing_date"),
                "section": h.chunk.section,
                "topic": h.chunk.topic,
                "source_url": m.get("source_url"),
                "text": h.chunk.text,
                "scoring": h.explain(),
            }
        )
    return out


def full_explanation(result: "AnswerResult") -> dict[str, Any]:
    """The complete explainability payload for one answer."""
    return {
        "pipeline_trace": pipeline_trace(result),
        "plan": {
            "reasoning": result.retrieval.plan.notes,
            "diagnostics": result.retrieval.diagnostics,
            **result.retrieval.plan.to_dict(),
        },
        "coverage": coverage_report(result),
        "citation_audit": citation_audit(result),
        "sources": sources_detail(result),
        "single_call": {
            "api_calls": result.llm.api_calls,
            "guarantee": "The answer is produced in exactly one LLM API call.",
            "provider": result.llm.provider,
            "model": result.llm.model,
            "input_tokens": result.llm.input_tokens,
            "output_tokens": result.llm.output_tokens,
            "truncated": result.llm.truncated,
            "stop_reason": result.llm.stop_reason,
        },
        "prompt": {
            "system": result.prompt.system,
            "user": result.prompt.user,
            "approx_tokens": result.prompt.approx_total_tokens,
            "n_excerpts": result.prompt.n_chunks_included,
            "n_dropped": result.prompt.n_chunks_dropped,
        },
        "timings_s": {k: round(v, 2) for k, v in result.timings.items()},
    }
