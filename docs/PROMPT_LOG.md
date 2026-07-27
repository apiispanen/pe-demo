# Prompt iteration log

## An honest note on provenance

This log distinguishes entries by how much evidence stands behind them:

- **[VALIDATED]** — the rule is exercised by a check in
  `scripts/evaluate.py --with-llm`, which has been run against the real
  246-filing corpus with Claude Sonnet 5.
- **[OBSERVED]** — changed in response to behaviour actually seen during this
  build.
- **[REASONED]** — included because it addresses a known RAG failure mode, but
  not directly measured. A design choice with a rationale, not a proven win.

Rules were first drafted against a synthetic sample corpus and then re-tested on
the real one. Where the real corpus changed the picture, that is recorded below
rather than quietly edited out.

---

## Iteration 1 — Baseline

Simplest thing that could work:

```
Answer the question using the following SEC filing excerpts.

{context}

Question: {question}
```

**Problems anticipated and designed against:** nothing constrains the model to
the excerpts, nothing asks for citations, and nothing tells it what to do when
the context is insufficient. The default behaviour of a capable model here is to
fall back on training-data knowledge about Apple or NVIDIA — which is precisely
the failure an investment committee cannot tolerate, because it is invisible.
A confident, fluent, uncited wrong number is worse than no answer.

---

## Iteration 2 — Grounding and citation [VALIDATED]

Added the absolute grounding rules and per-excerpt tags (`[S1]`, `[S2]`, …).

**Why tags rather than "cite the source":** free-form citation produces
"according to Apple's 10-K", which is unverifiable at a glance. Numbered tags
that map 1:1 to displayed excerpts make every sentence auditable in two clicks,
and make citation validity *machine-checkable* — `scripts/evaluate.py --with-llm`
flags any `[Sn]` with no matching excerpt. This is what turns "trust me" into
"check me".

**Result on the real corpus: 0 invalid citations across ~175 citations in 8
questions.** Every tag the model emitted resolved to a real excerpt.

**Rule 1 explicitly forbids training-data knowledge.** Without it, a model asked
about Apple's risk factors will happily supplement the excerpts from memory, and
the result is indistinguishable from a grounded answer.

---

## Iteration 3 — Structured output [VALIDATED]

Imposed the fixed heading structure (`## Answer` / `## Detail` / `## Comparison`
/ `## Gaps and caveats` / `## Sources`).

**Why fixed headings:** a partner reading on a phone before a meeting needs the
answer in the first two lines. Free-form output buries the conclusion under
preamble. Fixed headings also make the output parseable, which is what lets the
evaluation harness check structural compliance without a human reading every
answer.

`## Comparison` is conditional — "omit this heading entirely if it does not
apply" — because an unconditional table produces a one-column table for
single-company questions, which looks broken.

---

## Iteration 4 — "Gaps and caveats" as a required section [VALIDATED]

This is the rule I would defend hardest.

Retrieval is imperfect. When it under-retrieves for one company in a three-way
comparison, a model with no instruction to flag gaps will produce a confident,
well-formatted, **silently lopsided** answer. The reader cannot tell the
difference between "JPMorgan has fewer risk disclosures" and "we retrieved less
JPMorgan text".

Making the gap section mandatory converts a silent failure into a visible one.
The prompt states the business case directly — *"an honest gap is far more
valuable to an investment committee than a confident guess"* — because framing
the instruction in terms of the reader's interest produces better compliance
than a bare prohibition.

Paired with a retrieval-side control: `retrieval.py` emits an explicit
`WARNING: no context found for {ticker}` diagnostic, surfaced in the UI. The
model flagging a gap and the pipeline flagging a gap are independent signals.

**This rule paid for itself twice on the real corpus.**

First, on the unanswerable control (a question about Palantir, which is not in
the corpus) the model declined outright — naming the five issuers it *had*
retrieved, stating no Palantir filings were present, and citing nothing.

Second, and more valuably, on the very first real three-way comparison it
flagged a bug I had not caught:

> The JPMorgan filing labeled "FY2026…filed 2026-02-13" appears to actually be
> JPMorgan's 2025 Form 10-K (per internal page references) — a labeling
> inconsistency in the retrieval metadata worth flagging.

It was right. 54 filings carried no `Report Period` header, so my loader had
fallen back to the filing year, labelling a 10-K filed in February 2026 as
FY2026 when it reports on FY2025. Fixed by parsing the cover page's "for the
fiscal year ended <date>" statement. A prompt rule that makes the model audit
its own inputs caught a data bug that the retrieval metrics could not see.

---

## Iteration 5 — Context ordering [OBSERVED]

Initially excerpts were ordered by relevance score, which interleaved companies:
`AAPL, TSLA, AAPL, JPM, TSLA…`

Changed to group by company, then chronologically within company
(`retrieval.py`, end of `retrieve()`).

**Why:** a comparison question asks the model to hold three entities side by
side. Interleaved context forces it to do the grouping itself before it can
compare, and the ordering is arbitrary from the reader's perspective anyway.
Grouped context matches the shape of the requested output.

This ordering choice later caused a **measurement bug**: `scripts/evaluate.py`
was reading `hits[:10]` as "the top 10 ranked chunks" when it was actually
alphabetical-by-ticker. Section precision read 30% when true ranking quality was
97%. The harness now sorts by score explicitly. Worth recording as a caution —
the metric was wrong in the pessimistic direction, which is the lucky one.

---

## Iteration 6 — Forward-looking statement handling [REASONED]

Added: *"If a figure is a company projection rather than a reported result,
label it as such."*

Filings mix audited historical fact with forward-looking guidance, often in
adjacent sentences of the same MD&A paragraph. For a PE audience the distinction
is material — "revenue was $130.5bn" and "we expect Blackwell to be the majority
of Data Center revenue" carry entirely different evidentiary weight, and a model
summarising fluently will flatten them into one register.

---

## Iteration 7 — Conflict surfacing [REASONED]

Added: *"If excerpts conflict, surface the conflict and cite both sides."*

A corpus spanning 2023–2025 contains superseded guidance by construction. A
company's FY2023 outlook and its FY2025 actuals will disagree, and that
disagreement is often the most interesting thing in the answer. The default
summarisation behaviour is to silently prefer one, usually whichever appeared
later in the context window.

---

## Iteration 8 — Anti-hedging and specificity [REASONED]

Added the style rules: lead with the answer, no filler, *"prefer a number with a
citation over an adjective"*, and an explicit prohibition on inventing section
names or filing dates.

The last one is narrow and deliberate. Models asked to cite sources in a
financial context will confabulate plausible-looking references — "Item 1A, page
27" — when the excerpt header contains no page number. The excerpt headers give
the model exactly the metadata it is allowed to use.

---

## Current template

Lives in [`src/fderag/prompt.py`](../src/fderag/prompt.py) as `SYSTEM_PROMPT` and
`USER_TEMPLATE`. Inspect the fully-assembled prompt for any question without
spending a call:

```bash
python scripts/ask.py --dry-run --show-prompt "your question here"
```

The Streamlit **Prompt sent** tab shows the identical payload after a live run.

### Structure

**System prompt** — role, five absolute grounding rules, style rules, and the
required output format.

**User message** —

```
# Business question
{question}

# Retrieved excerpts from SEC filings
The excerpts below are the complete evidence available to you. They were
selected by a retrieval system (filtered to AAPL, TSLA, JPM).

[S1] AAPL | Apple Inc. | 10-K | FY2024 | filed 2024-11-01 | Item 1A - Risk Factors
<excerpt text>

[S2] ...

# Task
Answer the business question above using only these excerpts, following the
grounding rules and the output format exactly.
```

Three deliberate choices in the excerpt format:

- **Metadata in the header line, not the body.** Ticker, form, fiscal year,
  filing date and section travel with every excerpt, so the model can attribute
  and date-order claims without guessing, and can distinguish two filings from
  the same company.
- **The plan summary is stated to the model** (*"filtered to AAPL, TSLA, JPM"*).
  It tells the model the context is a deliberate selection rather than the whole
  corpus, which makes the gap-flagging instruction coherent.
- **"The complete evidence available to you"** sets the expectation that there is
  no more to draw on — reinforcing rule 1 at the point of use rather than only in
  the system prompt.

---

## Iteration 9 — Output budget, not a prompt change at all [OBSERVED]

The first full run on the real corpus reported five missing headings across
three questions: `## Gaps and caveats` and `## Sources` absent. The natural
reading is that the model ignored the format under a long context, and the
natural response is to restate the format instruction more forcefully.

That would have been wasted effort. `output_tokens` was exactly 4096 — equal to
`max_tokens`. The answers were being cut off mid-table. Real filings produce
much longer answers than the synthetic corpus did: 22–32 citations and a
multi-column comparison table.

Raising the ceiling to 12,000 took missing headings to zero **with no prompt
change**. The system now records `stop_reason`, exposes `LLMResponse.truncated`,
reports it in the harness and shows a warning in the UI.

The lesson is about diagnosis, not prompting: a truncated answer and a
disobedient one look identical in the output. Without the token counts I would
have "fixed" this by degrading the prompt.

---

## What I would test next

1. ~~**Hybrid vs BM25 ablation.**~~ **Done — and it changed the shipped
   architecture.** BM25 matched or beat hybrid on every metric (section recall@10
   91.4% vs 71.4%) despite the two retrieving only 36% overlapping context. BM25
   is now the default; see [EVALUATION.md](EVALUATION.md) for the result and for
   the metric-bias caveat that argues against over-reading it.
2. **Citation density.** The harness checks that every `[Sn]` resolves; it does
   not check what fraction of factual sentences carry one at all. A confident
   uncited sentence is the remaining hole.
3. **Context budget sensitivity.** 24 chunks is a starting point, not a tuned
   value. Sweep 12/24/48 against evidence recall — a direct cost lever, since
   input tokens dominate the bill.
4. **The four-company case.** `bank-credit-risk` sits at 60% section recall@10,
   the weakest result. More companies means a thinner slice each; whether the
   fix is a larger budget or smarter per-entity allocation is an open question.
5. **Ordering ablation.** Grouped-by-company context was chosen on reasoning,
   not measurement. Worth A/B-ing against relevance order now that the answer
   harness exists.
