"""Plan execution: turn a QueryPlan into a ranked, balanced context set."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .index import Filters, HybridIndex, Hit
from .planner import QueryPlan


@dataclass
class RetrievalResult:
    hits: list[Hit]
    plan: QueryPlan
    diagnostics: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "plan": self.plan.to_dict(),
            "diagnostics": self.diagnostics,
            "hits": [
                {
                    "chunk_id": h.chunk.chunk_id,
                    "score": round(h.score, 6),
                    "section": h.chunk.section,
                    "item": h.chunk.item,
                    "topic": h.chunk.topic,
                    "citation": h.chunk.citation(),
                    "ticker": h.chunk.meta.get("ticker"),
                    "company": h.chunk.meta.get("company"),
                    "form": h.chunk.meta.get("form"),
                    "fiscal_year": h.chunk.meta.get("fiscal_year"),
                    "filing_date": h.chunk.meta.get("filing_date"),
                    "text": h.chunk.text,
                    "lexical_rank": h.lexical_rank,
                    "dense_rank": h.dense_rank,
                    "rrf_lexical": h.rrf_lexical,
                    "rrf_dense": h.rrf_dense,
                    "adjustment": h.adjustment,
                    "adjustment_reason": h.adjustment_reason,
                    "scoring": h.explain(),
                }
                for h in self.hits
            ],
        }


def _search_with_relaxation(
    index: HybridIndex,
    query: str,
    k: int,
    tickers: frozenset[str] | None,
    plan: QueryPlan,
    diagnostics: list[str],
    who: str,
) -> list[Hit]:
    """Search, progressively dropping filters that starve the result set.

    Filters are a precision tool, but an over-tight filter (a fiscal year the
    corpus does not carry for that issuer, say) yields an empty context and a
    useless answer. We relax in order of least-to-most informative: years, then
    forms, then the entity itself, recording each relaxation for the audit trail.
    """
    attempts: list[tuple[Filters, str | None]] = [
        (
            Filters(
                tickers=tickers,
                forms=frozenset(plan.forms) or None,
                years=frozenset(plan.years) or None,
            ),
            None,
        )
    ]
    if plan.years:
        attempts.append(
            (
                Filters(tickers=tickers, forms=frozenset(plan.forms) or None),
                f"no chunks for {who} in {plan.years}; dropped the year filter",
            )
        )
    if plan.forms:
        attempts.append(
            (Filters(tickers=tickers), f"no chunks for {who} matching {plan.forms}; dropped the form filter")
        )
    attempts.append((Filters(), f"no chunks matched filters for {who}; searched whole corpus"))

    for filters, note in attempts:
        hits = index.search(query, k=k, filters=filters, boost_topics=plan.boost_topics)
        if hits:
            if note:
                diagnostics.append(note)
            return hits
    return []


def retrieve(index: HybridIndex, plan: QueryPlan) -> RetrievalResult:
    """Execute ``plan`` against ``index``."""
    diagnostics: list[str] = []
    collected: dict[str, Hit] = {}

    if plan.tickers:
        # Per-entity retrieval guarantees every company named in a comparison
        # question is represented, rather than letting global ranking hand the
        # whole budget to whichever filer happens to score highest.
        for ticker in plan.tickers:
            hits = _search_with_relaxation(
                index,
                plan.question,
                plan.per_entity_chunks,
                frozenset({ticker}),
                plan,
                diagnostics,
                ticker,
            )
            if not hits:
                diagnostics.append(f"WARNING: no context found for {ticker}")
            for h in hits:
                collected.setdefault(h.chunk.chunk_id, h)
    else:
        for h in _search_with_relaxation(
            index, plan.question, plan.total_chunks, None, plan, diagnostics, "corpus"
        ):
            collected.setdefault(h.chunk.chunk_id, h)

    hits = sorted(collected.values(), key=lambda h: -h.score)

    # Order the final context by company then chronologically. Grouping a
    # company's evidence together measurably improved comparison answers over
    # strict relevance order (see docs/PROMPT_LOG.md, iteration 5).
    hits.sort(
        key=lambda h: (
            str(h.chunk.meta.get("ticker") or "ZZZ"),
            int(h.chunk.meta.get("fiscal_year") or 0),
            str(h.chunk.item or ""),
        )
    )

    covered = sorted({(h.chunk.meta.get("ticker") or "?") for h in hits})
    diagnostics.append(
        f"Retrieved {len(hits)} chunks covering {len(covered)} issuer(s): {', '.join(covered)}"
    )
    return RetrievalResult(hits=hits, plan=plan, diagnostics=diagnostics)
