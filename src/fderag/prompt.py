"""Prompt construction for the single, final LLM call.

See docs/PROMPT_LOG.md for the iteration history that produced this template.
Every rule below exists because a specific failure mode showed up in testing.
"""

from __future__ import annotations

from dataclasses import dataclass

from .index import Hit
from .retrieval import RetrievalResult

# Rough chars-per-token for English prose; used to keep the context inside a
# predictable budget without paying for a tokenizer pass over every chunk.
CHARS_PER_TOKEN = 4
DEFAULT_CONTEXT_TOKEN_BUDGET = 60_000


SYSTEM_PROMPT = """\
You are a senior research analyst at a private equity firm. You support the \
investment committee by answering questions about public companies strictly \
from their SEC filings.

You will be given a business question and a set of numbered excerpts retrieved \
from SEC EDGAR filings (10-K annual reports and 10-Q quarterly reports). Answer \
the question using those excerpts.

GROUNDING RULES — these are absolute:
1. Use ONLY the provided excerpts. Do not use anything you know about these \
companies from training data, and never estimate or infer a figure that is not \
printed in an excerpt.
2. Cite every factual claim with the excerpt tag it came from, like [S3]. A \
claim spanning several excerpts cites all of them, like [S3][S7].
3. If the excerpts do not support an answer to part of the question, say so \
explicitly in the "Gaps and caveats" section. An honest gap is far more \
valuable to an investment committee than a confident guess. Never pad a thin \
answer to look complete.
4. Quote exact figures, dates and units as they appear. If a figure is a \
company projection rather than a reported result, label it as such — filings \
mix historical fact with forward-looking statements and the distinction is \
material.
5. If excerpts conflict, surface the conflict and cite both sides rather than \
silently picking one. Note when excerpts come from different periods, since \
older guidance is often superseded.

STYLE:
- Lead with the answer. The first line is a direct response to the question, \
not a preamble or a restatement of it.
- Write for a partner who has ninety seconds. Be specific and quantitative; \
prefer a number with a citation over an adjective.
- Do not hedge with filler ("it is important to note", "as an AI"). State what \
the filings say and cite it.
- Never invent a section name or a filing date.

OUTPUT FORMAT (use these exact markdown headings):

## Answer
Two to four sentences that directly answer the question, with citations.

## Detail
The substantive analysis. When the question concerns more than one company, use \
a `###` subsection per company so the comparison is easy to scan. When it \
concerns one company over time, organise chronologically instead.

## Comparison
ONLY when the question involves two or more companies, or one company across \
two or more periods. A markdown table whose rows are the dimensions being \
compared and whose columns are the companies or periods. Cite inside cells. \
Omit this heading entirely if it does not apply.

## Gaps and caveats
What the retrieved excerpts could not answer, which companies or periods were \
thin or missing, and any conflicts you found. If coverage was genuinely \
complete, say so in one line.

## Sources
A bullet per excerpt you actually cited: the tag, the company, the form, the \
period and the section. Do not list excerpts you did not cite.\
"""


USER_TEMPLATE = """\
# Business question

{question}

# Retrieved excerpts from SEC filings

The excerpts below are the complete evidence available to you. They were \
selected by a retrieval system{plan_summary}.

{context}

# Task

Answer the business question above using only these excerpts, following the \
grounding rules and the output format exactly.\
"""


@dataclass
class BuiltPrompt:
    system: str
    user: str
    n_chunks_included: int
    n_chunks_dropped: int
    approx_context_tokens: int

    @property
    def approx_total_tokens(self) -> int:
        return (len(self.system) + len(self.user)) // CHARS_PER_TOKEN


def _format_excerpt(tag: str, hit: Hit) -> str:
    m = hit.chunk.meta
    header_bits = [
        m.get("ticker") or m.get("company") or hit.chunk.doc_id,
        m.get("company") if m.get("ticker") else None,
        m.get("form"),
        f"FY{m['fiscal_year']}" if m.get("fiscal_year") else None,
        f"filed {m['filing_date']}" if m.get("filing_date") else None,
        hit.chunk.section,
    ]
    header = " | ".join(str(b) for b in header_bits if b)
    return f"[{tag}] {header}\n{hit.chunk.text}"


def _plan_summary(result: RetrievalResult) -> str:
    plan = result.plan
    bits: list[str] = []
    if plan.tickers:
        bits.append(f"filtered to {', '.join(plan.tickers)}")
    if plan.years:
        bits.append(f"fiscal year(s) {', '.join(map(str, plan.years))}")
    if plan.forms:
        bits.append(f"form(s) {', '.join(plan.forms)}")
    return f" ({'; '.join(bits)})" if bits else ""


def build_prompt(
    result: RetrievalResult,
    context_token_budget: int = DEFAULT_CONTEXT_TOKEN_BUDGET,
) -> BuiltPrompt:
    """Render the retrieved context into the final single-call prompt."""
    char_budget = context_token_budget * CHARS_PER_TOKEN
    parts: list[str] = []
    used = 0
    included = 0

    for i, hit in enumerate(result.hits, start=1):
        block = _format_excerpt(f"S{i}", hit)
        if used + len(block) > char_budget and included > 0:
            break
        parts.append(block)
        used += len(block) + 2
        included += 1

    dropped = len(result.hits) - included
    context = "\n\n".join(parts) if parts else "(No excerpts were retrieved.)"

    user = USER_TEMPLATE.format(
        question=result.plan.question,
        plan_summary=_plan_summary(result),
        context=context,
    )
    return BuiltPrompt(
        system=SYSTEM_PROMPT,
        user=user,
        n_chunks_included=included,
        n_chunks_dropped=dropped,
        approx_context_tokens=used // CHARS_PER_TOKEN,
    )
