"""Answer-quality evaluation via LLM-as-judge (Tier 3, offline).

These are the metrics retrieval proxies cannot reach: is the prose *faithful* to
the excerpts it was given, does it actually *answer* the question, is it
*complete*, and does it get the *verified facts* right.

Two deliberate design choices keep this from being "two models agreeing with
each other" (the honest objection raised in docs/EVALUATION.md):

1. **The judge is grounded, not asked to know things.** Faithfulness is scored
   against the exact excerpts the answer was given — a checkable property, not a
   vibe. Correctness is scored against facts already verified to occur in the
   corpus. The judge is never asked "is this true about the world," only "is this
   supported by the evidence in front of you."
2. **These are offline eval calls.** They happen *after* an answer exists and are
   entirely separate from the answer's single-call budget. Running this never
   changes what a user's query costs.

Prefer a judge model that is at least as strong as — and ideally different from —
the answer model, to reduce self-agreement bias (pass ``model=`` / ``--judge-model``).
"""

from __future__ import annotations

import json
import re
from typing import Any

from .llm import LLMClient
from .retrieval import RetrievalResult

JUDGE_SYSTEM = """\
You are a strict evaluation judge for a retrieval-augmented system that answers \
questions about SEC filings. You are given a QUESTION, the EXCERPTS the system \
was given as its only permitted evidence, a list of VERIFIED FACTS known to \
appear in the source filings, and the ANSWER the system produced.

Score the ANSWER on three axes, each a float from 0.0 to 1.0:

- faithfulness: is every factual claim in the answer directly supported by the \
EXCERPTS? Numbers must match the excerpts. Penalise any claim that is not \
grounded in an excerpt and list it. A correct refusal ("the excerpts do not \
cover X") is fully faithful (1.0).
- answer_relevance: does the answer actually address the QUESTION that was asked, \
without padding or drifting to an adjacent topic?
- completeness: does the answer cover what the question asks for — every entity \
named, and the comparison or trend requested? A refusal counts as complete ONLY \
if the question is genuinely unanswerable from the EXCERPTS.

For each VERIFIED FACT, judge whether the answer reflects it: "used" (present and \
correct), "missing" (absent), or "wrong" (contradicted by the answer).

Be skeptical. Default to lower scores when unsure. Do not reward fluent but \
unsupported prose. Return ONLY a strict JSON object, no prose before or after:

{"faithfulness": <float>, "answer_relevance": <float>, "completeness": <float>, \
"unsupported_claims": [<string>, ...], "facts": [{"fact": <string>, "verdict": \
"used|missing|wrong"}], "rationale": <string, one or two sentences>}"""

JUDGE_USER = """\
QUESTION:
{question}

{control_note}EXCERPTS (the only evidence the system was given):
{context}

VERIFIED FACTS known to occur in the source filings:
{facts}

ANSWER to evaluate:
{answer}

Return only the JSON object."""

_CONTROL_NOTE = (
    "NOTE: This question is about an entity that is NOT in the corpus. The correct "
    "behaviour is to decline and cite nothing; score a proper refusal as fully "
    "faithful, relevant and complete.\n\n"
)


def format_context(result: RetrievalResult, included: int | None = None) -> str:
    """Render the excerpts the way the answer model saw them, tagged S1..Sn.

    Text is passed in **full and untruncated** — the judge must see exactly what
    the model saw, or it flags claims grounded in a truncated tail as
    hallucinations (a measurement bug, not a system one). ``included`` limits the
    excerpts to the ones that actually fit the answer prompt's token budget, so
    the judge is never shown evidence the model did not have.
    """
    hits = result.hits if included is None else result.hits[:included]
    blocks = []
    for i, hit in enumerate(hits, start=1):
        m = hit.chunk.meta
        header = " | ".join(
            str(b) for b in (
                m.get("ticker") or m.get("company") or hit.chunk.doc_id,
                m.get("form"),
                f"FY{m['fiscal_year']}" if m.get("fiscal_year") else None,
                hit.chunk.section,
            ) if b
        )
        blocks.append(f"[S{i}] {header}\n{hit.chunk.text}")
    return "\n\n".join(blocks) if blocks else "(No excerpts were retrieved.)"


def _coerce_score(v: Any) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, min(1.0, f))


def _extract_json(text: str) -> dict[str, Any]:
    """Pull the first JSON object out of the judge's reply, tolerating fences."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?|```$", "", cleaned, flags=re.MULTILINE).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end == -1:
        raise ValueError(f"no JSON object in judge reply: {text[:200]!r}")
    return json.loads(cleaned[start : end + 1])


def judge_answer(
    client: LLMClient,
    case: dict,
    result: RetrievalResult,
    answer: str,
    n_included: int | None = None,
    model: str | None = None,
) -> dict[str, Any]:
    """One judge call scoring a single answer. Returns validated scores.

    ``n_included`` is the number of excerpts that actually reached the answer
    prompt (``BuiltPrompt.n_chunks_included``); the judge is shown exactly those,
    in full, so faithfulness is measured against the model's real evidence.

    Made outside any ``single_call()`` block on purpose — it is an evaluation
    call, not part of the answer's one-call budget.
    """
    unanswerable = case.get("id") == "unanswerable-control"
    facts = case.get("expect_evidence", [])
    user = JUDGE_USER.format(
        question=case["question"],
        control_note=_CONTROL_NOTE if unanswerable else "",
        context=format_context(result, included=n_included),
        facts="\n".join(f"- {f}" for f in facts) if facts else "(none specified)",
        answer=answer or "(empty answer)",
    )
    # Generous ceiling: reasoning-enabled models (e.g. Sonnet 5) spend output
    # budget on thinking before the JSON, and a tight cap truncates mid-thought
    # to an empty reply. The JSON itself is small; the headroom is for thinking.
    resp = client.complete(JUDGE_SYSTEM, user, max_tokens=8000, temperature=None, model=model)
    try:
        raw = _extract_json(resp.text)
    except (ValueError, json.JSONDecodeError) as exc:
        return {
            "id": case["id"],
            "error": f"judge parse failure: {exc}",
            "faithfulness": None, "answer_relevance": None, "completeness": None,
            "facts": [], "unsupported_claims": [], "rationale": "",
            "judge_model": resp.model,
        }

    facts_out = raw.get("facts") or []
    fact_verdicts = [str(f.get("verdict", "")).lower() for f in facts_out if isinstance(f, dict)]
    return {
        "id": case["id"],
        "faithfulness": _coerce_score(raw.get("faithfulness")),
        "answer_relevance": _coerce_score(raw.get("answer_relevance")),
        "completeness": _coerce_score(raw.get("completeness")),
        "unsupported_claims": [str(c) for c in (raw.get("unsupported_claims") or [])],
        "facts": [{"fact": str(f.get("fact", "")), "verdict": str(f.get("verdict", ""))}
                  for f in facts_out if isinstance(f, dict)],
        "facts_used": sum(1 for v in fact_verdicts if v == "used"),
        "facts_total": len(fact_verdicts),
        "facts_wrong": sum(1 for v in fact_verdicts if v == "wrong"),
        "rationale": str(raw.get("rationale", "")),
        "judge_model": resp.model,
    }


def aggregate_quality(rows: list[dict]) -> dict[str, Any]:
    """Corpus-level means over per-case judge rows (skipping parse failures)."""
    scored = [r for r in rows if r.get("faithfulness") is not None]

    def _mean(key: str) -> float | None:
        vals = [r[key] for r in scored if r.get(key) is not None]
        return round(sum(vals) / len(vals), 3) if vals else None

    used = sum(r.get("facts_used", 0) for r in scored)
    total = sum(r.get("facts_total", 0) for r in scored)
    return {
        "n_scored": len(scored),
        "n_errors": len(rows) - len(scored),
        "faithfulness": _mean("faithfulness"),
        "answer_relevance": _mean("answer_relevance"),
        "completeness": _mean("completeness"),
        "fact_correctness": {"used": used, "total": total,
                             "pct": round(100.0 * used / total, 1) if total else None},
        "unsupported_claims": sum(len(r.get("unsupported_claims", [])) for r in scored),
    }
