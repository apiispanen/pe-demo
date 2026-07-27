# Changelog

Notable changes to this project, with an emphasis on **how the prompt evolved** —
the single artifact most responsible for answer quality. The full "what changed
and why" for every prompt revision lives in
[docs/PROMPT_LOG.md](docs/PROMPT_LOG.md); this file is the at-a-glance timeline.

---

## Prompt evolution

The final template lives in [`src/fderag/prompt.py`](src/fderag/prompt.py) as
`SYSTEM_PROMPT` + `USER_TEMPLATE`. It reached its current form over nine
iterations, each tagged by how much evidence stands behind it — **[VALIDATED]**
(exercised by `scripts/evaluate.py --with-llm` against the real 246-filing corpus),
**[OBSERVED]** (changed from behaviour seen in this build), **[REASONED]**
(addresses a known RAG failure mode; a design choice with a rationale, not a
proven win).

1. **Baseline** — *"Answer using these excerpts."* Nothing constrained the model to
   the context, asked for citations, or handled insufficient evidence. Rejected
   because a fluent, uncited, training-data answer is the one failure an investment
   committee cannot see.
2. **Grounding & citation** *[VALIDATED]* — added absolute grounding rules and
   numbered `[S1]…` tags mapping 1:1 to shown excerpts. Made every claim auditable
   in two clicks and citation validity machine-checkable → **0 invalid citations
   across ~175** in 8 questions. Rule 1 explicitly forbids training-data knowledge.
3. **Structured output** *[VALIDATED]* — imposed fixed headings (`## Answer` /
   `## Detail` / `## Comparison` / `## Gaps and caveats` / `## Sources`): conclusion
   first, machine-parseable. `## Comparison` made conditional so a single-company
   question doesn't render a broken one-column table.
4. **"Gaps and caveats" required** *[VALIDATED]* — the rule defended hardest. Turns
   a silently-lopsided comparison into a visible one. Paid for itself twice on the
   real corpus: it declined the out-of-corpus control (Palantir) rather than
   inventing, and flagged a genuine fiscal-year metadata bug on the very first
   three-way comparison.
5. **Context ordering** *[OBSERVED]* — group excerpts by company (then
   chronological) instead of interleaving by relevance score, so the context matches
   the shape of a comparison answer.
6. **Forward-looking labelling** *[REASONED]* — label a company projection vs a
   reported result; the evidentiary weight differs and is material to a PE reader.
7. **Conflict surfacing** *[REASONED]* — when excerpts disagree (superseded guidance
   across 2023–2025), surface both sides and cite each, rather than silently
   preferring whichever appeared later in context.
8. **Anti-hedging & specificity** *[REASONED]* — lead with the answer, no filler,
   *"prefer a number with a citation over an adjective,"* and never invent section
   names or filing dates (the excerpt headers are the only metadata it may use).
9. **Output budget — not a prompt change at all** *[OBSERVED]* — "5 missing
   headings" turned out to be truncation at `max_tokens=4096`, not disobedience.
   Raising the ceiling to 12,000 fixed it with **no prompt edit**; the system now
   records `stop_reason` and surfaces `truncated`. Lesson: diagnose before
   re-prompting — a cut-off answer and a disobedient one look identical.

---

## System changes

### Retrieval
- **Hybrid retrieval (BM25 lexical + dense semantic, fused with RRF)** is the
  deployed default, for semantic recall on paraphrased queries. A pure-BM25 build is
  one `--no-embeddings` flag away; the ablation (the two tie on answer-facing
  metrics on the 8-case set) is preserved in [docs/EVALUATION.md](docs/EVALUATION.md).
- Section-aware, form-aware chunking across three incompatible HTML→text dialects
  (85% section detection); a deterministic, no-LLM query planner; graduated filter
  relaxation; topic-intent boosting with cover-page/front-matter penalties.

### Evaluation
- **Three tiers**, cheapest first: retrieval metrics (free, no LLM), answer-integrity
  checks (every `[Sn]` resolves, exactly one API call, not truncated), and an
  **LLM-as-judge quality tier** — faithfulness **0.89**, answer-relevance **0.96**,
  completeness **0.93**, fact-correctness **11/11**.
- The quality judge is grounded in the *exact* excerpts the model saw; building it
  surfaced (and fixed) a harness bug where truncated judge context faked
  hallucinations (0.35 → 0.89).

### Application
- Single-call answer guarantee enforced by `single_call()` and shown on every answer.
- **Top-of-answer caution alert** when per-answer signals suggest the answer could be
  incomplete or unverifiable (a company with no evidence, an invalid citation, a
  truncated answer, thin evidence on one side of a comparison).
- Streaming answers; full provenance inspector (plan · coverage · sources ·
  evaluation · the call); interactive knowledge graph with cross-cutting risk themes;
  an in-app business-value case; document upload/parse; light/dark.
- Deployed on Modal as two warm services — the retrieval arm and the web app.
