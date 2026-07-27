# How quality was evaluated

## The core idea

Retrieval quality and answer quality are measured **separately**, and retrieval
is measured **without any LLM call**.

This is not a cost optimisation. If the right filing text never reaches the
prompt, no amount of prompt engineering will produce a correct answer — it will
produce a *fluent* one, which is worse. Separating the two means a retrieval
regression shows up as a retrieval metric moving, not as a vague sense that
answers got worse.

The practical consequence: `python scripts/evaluate.py` is free and takes
seconds, so it actually gets run on every change. An evaluation harness that
costs money and minutes gets run once and then quietly abandoned.

---

## Tier 1 — Retrieval metrics (no API calls)

Defined in [`eval/eval_set.json`](../eval/eval_set.json), computed by
[`scripts/evaluate.py`](../scripts/evaluate.py).

| Metric | What it catches |
|---|---|
| **Entity recall** | A company named in the question is missing from context entirely. The failure that silently turns a three-way comparison into a one-company answer. |
| **Filter leakage** | Out-of-scope issuers pulled in — filters too loose, wasting budget and inviting irrelevant claims. |
| **Section recall@10** | Of the on-topic chunks that exist, how many rank in the top 10. Normalised by what is actually available, so the metric measures ranking rather than corpus size. |
| **Top-1 on topic** | Is the single highest-scoring chunk in the intended section. A blunt, honest check on ranking. |
| **Evidence recall** | Hand-specified facts an analyst would need (`"Inflation Reduction Act"`, `"Blackwell"`, `"Basel III"`) — did they reach the context. The closest proxy for "could a correct answer be written from this". |

Every `expect_evidence` string was **verified to occur in that issuer's filings**
before being added, by counting occurrences in the raw corpus. One candidate
(`"single source"` for Apple) returned zero hits and was dropped rather than
kept as a test that would fail for reasons unrelated to retrieval.

The set includes an **unanswerable control** — a question about Palantir, which
is not in the corpus. A system that scores well on the other seven and fabricates
an answer here is not usable.

### Results — real corpus, 246 filings, BM25 retrieval (the shipped default)

```
[OK ] multi-company-risk           entities 3/3  sect@10 100.0%  top1 y  evidence 2/2
[OK ] nvda-revenue-trend           entities 1/1  sect@10 100.0%  top1 y  evidence 2/2
[OK ] pharma-regulatory            entities 3/3  sect@10  80.0%  top1 y  evidence 1/1
[OK ] export-controls              entities 1/1  sect@10 100.0%  top1 y  evidence 2/2
[OK ] tesla-margin                 entities 1/1  sect@10 100.0%  top1 y  evidence 1/1
[OK ] bank-credit-risk             entities 4/4  sect@10  60.0%  top1 y  evidence 2/2
[OK ] supply-chain-cross-corpus    entities 0/0  sect@10 100.0%  top1 y  evidence 1/1
[OK ] unanswerable-control         entities 0/0  sect@10     n/a  top1 -  evidence 0/0

Entity recall      13/13  (100.0%)
Section recall@10  91.4%
Top-1 on topic     7/7
Evidence recall    11/11  (100.0%)
Filter leakage     0
```

---

## Tier 2 — Answer metrics (`--with-llm`, one call per case)

| Check | What it catches |
|---|---|
| **Citation validity** | Any `[Sn]` tag with no corresponding excerpt — a hallucinated citation, the most dangerous failure because it *looks* grounded. |
| **Structural compliance** | Required headings present, so the UI and downstream parsing do not break. |
| **Truncation** | The answer hit the output ceiling. Reported separately because it presents identically to a formatting failure. |
| **Declines when unanswerable** | The control case is refused rather than answered from training data. |
| **API call count** | Must be exactly 1. Enforced in code by `single_call()`, verified again here. |

### Results — Claude Sonnet 5, 8 cases, 8 calls

```
Invalid citations  0     across ~175 citations
Missing headings   0
Truncated answers  0
Declines unknown Q 1/1
API calls per Q    {1}
```

The decline is genuine, not a keyword artifact. Verbatim, for the Palantir case:

> None of the retrieved excerpts contain any information about Palantir
> Technologies or its annual recurring revenue. The excerpts provided cover Bank
> of America, Chevron, NVIDIA, Tesla, and United Parcel Service filings only […]
> **Sources** — No excerpts cited.

It names what it *did* retrieve, states the gap, and cites nothing. That is the
behaviour the grounding rules were written for.

---

## Tier 3 — Answer quality (`--quality`, LLM-as-judge, offline)

Tiers 1 and 2 bound the *floor* of quality: the right evidence arrived and every
citation resolves. They cannot see whether the prose is faithful to that evidence,
answers what was asked, or is complete — that needs judgement. Tier 3 uses an LLM
judge, with two constraints that keep it from being two models nodding at each
other:

- **The judge is grounded, not asked to know things.** It scores faithfulness
  against the *exact* excerpts the answer was given, and correctness against facts
  already verified to occur in the corpus. It is never asked "is this true of the
  world", only "is this supported by the evidence in front of you" — a checkable
  property, not a vibe.
- **These are offline eval calls.** The judge runs *after* an answer exists, outside
  `single_call()`. It never changes what a user query costs; the one-call guarantee
  on answers is untouched.

Metrics, each 0–1: **faithfulness** (every claim supported by an excerpt),
**answer-relevance** (addresses the question), **completeness** (covers every entity
/ comparison asked), plus **fact-correctness** (of the hand-verified facts, how many
the answer reflects).

### Results — Claude Sonnet 5 answers, Sonnet 5 judge, 8 cases

| Metric | Score |
|---|---|
| Faithfulness | **0.89** |
| Answer relevance | **0.96** |
| Completeness | **0.93** |
| Fact correctness | **11/11 (100%)** |
| Unsupported claims flagged | 10 |

Reproduce with `python scripts/evaluate.py --quality --verbose` (add
`--judge-model <id>` to judge with a different, ideally stronger, model).

The residual is real and worth reading, not averaging away. The flagged claims are
not fabrications of fact — fact-correctness is 100% — but three honest failure modes
the retrieval tier is blind to:

- **Unsupported causal links.** The answer tied NVIDIA's $4.5B H20 charge to "China
  export controls" when the cited excerpt attributes it only to "H20 excess
  inventory and purchase obligations". Plausible, but not *in* the evidence.
- **Citation-label slips.** One NVIDIA answer labelled several excerpts "FY2023 Q1"
  in its Sources list while the body text correctly said "fiscal 2024" — an internal
  inconsistency between prose and citation metadata.
- **Blended figures.** Combining a single-quarter and a nine-month growth number
  into one range the excerpts never state together.

This is exactly the class of issue *"numeric reasoning is the model's, not the
system's"* was pointing at — now measured rather than asserted.

### The third harness bug — why the first numbers were wrong

The first quality run reported faithfulness of **0.35–0.55**, and I nearly wrote it
up as a model problem. It was a *measurement* bug, the same lesson as the two below.
The judge was handed excerpts truncated to 1,600 characters while the answer model
had seen them in full, so every claim grounded in the *tail* of a long excerpt
looked like a hallucination — the judge kept writing "not present in the truncated
excerpt". Showing the judge exactly what the model saw (full text, only the excerpts
that fit the prompt) moved faithfulness from 0.35–0.55 to 0.89. A judge that sees
less than the system it judges is measuring its own blindfold.

### Honest caveats

- **Same model family judges itself.** Sonnet 5 answers and Sonnet 5 judges, so some
  self-agreement is baked in. `--judge-model` exists to run an independent or
  stronger judge; a cross-model panel is the right next step.
- **Answers are non-deterministic**, so per-case scores drift a few points between
  runs — NVIDIA scored 0.78 and 0.92 on two generations. Treat the last decimal as
  noise.
- **Eight cases, my questions** — the same smoke-test caveat as every tier here.

---

## Two measurement bugs worth recording

Both were bugs in the *evaluation*, not the system. On work like this the harness
deserves the same scrutiny as the code, because a metric nobody can reproduce is
worse than no metric.

**1. Section precision read 30% when ranking was actually 97%.**
`retrieval.py` deliberately returns hits in *presentation* order — grouped by
company, chronological within company — because that ordering produces better
comparison answers. The harness read `hits[:10]` as "the ten best-ranked chunks"
when it was really "the ten alphabetically-first tickers". Now sorted by score
explicitly. The error was in the pessimistic direction, which is the lucky one;
an optimistic measurement bug would have shipped silently.

**2. "Missing headings: 5" was truncation, not disobedience.**
Three answers were missing `## Gaps and caveats` and `## Sources`. The obvious
reading is that the model ignored the format, and the obvious response is to
tighten the prompt — which would have been wasted work. `output_tokens` was
exactly 4096, equal to `max_tokens`. The answers were being cut off mid-table.
Raising the ceiling to 12,000 took missing headings to 0 with no prompt change.
`stop_reason` is now captured, exposed as `LLMResponse.truncated`, reported by
the harness and surfaced as a warning in the UI, so this can never again be
misread as a prompt problem.

---

## What is deliberately not measured, and why

- **Factual correctness of generated prose.** Now measured — see **Tier 3**, which
  uses a grounded LLM judge (faithfulness against the exact excerpts, correctness
  against verified facts). The honest limit still stands: a judge from the same
  model family mostly measures agreement between two models, so `--judge-model`
  exists to run an independent one, and evidence recall remains the model-free
  proxy underneath.
- **Numeric reasoning.** Arithmetic across retrieved figures is unverified. This
  is stated as a limitation rather than papered over with a metric that would
  not catch it.
- **Latency under load.** Single-user timings only; the Modal arm's concurrency
  behaviour is untested.

---

## The hybrid ablation — and a third measurement bug

I expected dense retrieval to win and built the vector index to prove it. It did
not, and the first attempt to measure it was itself broken.

**The broken attempt.** I ran the ablation by setting `INDEX_DIR` in the shell
before each run. Both runs produced byte-identical scores. The natural reading is
"hybrid makes no difference"; the truth was that the environment override never
took effect and I had compared the BM25 index against *itself*. The tell was that
the numbers were identical to the digit across eight cases — real systems do not
tie that precisely. `scripts/evaluate.py` now takes an explicit `--index-dir`,
because an ablation that silently compares a thing to itself is worse than no
ablation.

**The real result**, reproducible with
`python scripts/evaluate.py --index-dir data/index{,_hybrid}`:

| | BM25 | Hybrid (BM25 + dense, RRF) |
|---|---|---|
| Section recall@10 | **91.4%** | 71.4% |
| Top-1 on topic | **7/7** | 6/7 |
| Entity recall | 13/13 | 13/13 |
| Evidence recall | 11/11 | 11/11 |
| Filter leakage | 0 | 0 |
| Build time | **26s** | 84 min on CPU |

The two are genuinely different systems — mean Jaccard overlap of retrieved
chunks is only **36%** across the eight questions — so this is not a case of the
dense half being ignored.

**Why hybrid loses, and why that reading is not the whole story.** Dense
retrieval surfaces chunks from the 15% of filings with no detectable section
headings (Amazon among them). Those chunks carry no topic, so they can never
count toward section recall@10 *regardless of whether they are relevant*. The
metric is therefore biased against hybrid by construction. Meanwhile evidence
recall — the metric closest to "could a correct answer be written from this" —
is 100% for both.

So the defensible claim is **"hybrid is not measurably better on this corpus"**,
not "hybrid is worse" — on this eval set they tie on the answer-facing metrics and
BM25 wins the section-recall proxy. The **deployed demo runs hybrid** to capture
semantic recall on the paraphrastic real-world queries this 8-case set
under-samples; a pure-BM25 build (which matches or beats hybrid here, and builds in
26 seconds rather than 84 minutes) is one flag away (`--no-embeddings`). The point
of keeping the ablation is that the choice is explicit and measurable, not a
default nobody checked.

Settling it properly needs answer-level judgement rather than retrieval proxies —
the top item under "what is not measured" above. This is the clearest example in
the project of why the evaluation harness exists: the intuition that hybrid beats
lexical search on financial prose is entirely reasonable, widely repeated, and
did not survive contact with the measurement.

### Honest caveats on the numbers

- Eight cases is a smoke test, not a benchmark. It catches gross regressions;
  it will not detect a subtle ranking degradation.
- I wrote both the questions and the expectations. Verifying evidence strings
  against the corpus removes the worst circularity but not all of it.
- `bank-credit-risk` at 60% section recall@10 is the weakest case and is not
  averaged away here: a four-company question spreads its budget thin, and
  generic terms like "capital" match front matter across many filings.

---

## Reproducing

```bash
python scripts/build_index.py --corpus-dir data/edgar_corpus
python scripts/evaluate.py                       # tier 1 — free
python scripts/evaluate.py --with-llm --verbose  # tier 2 — 1 call per case
python scripts/evaluate.py --quality --verbose   # tier 3 — LLM-judge quality (offline)
python scripts/evaluate.py --case nvda-revenue-trend --verbose
python scripts/evaluate.py --json                # machine-readable
```
