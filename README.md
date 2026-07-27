# eliza — filing intelligence

RAG over SEC EDGAR filings. Ask a business question in plain English, get a
structured, cited answer grounded in 10-K and 10-Q filings. **The answer is
produced in exactly one LLM API call.**

```
Login ──▶ Question ──▶ Planner ──▶ Retrieval arm ──▶ Prompt ──▶ ONE LLM call ──▶ Cited answer
(session)              (Python)     (Modal)          builder      (any provider)    + full
                       no LLM       hybrid: BM25                  Anthropic or      explanation
                                    + dense (RRF)                 OpenAI-compatible
```

Two front-ends over one pipeline: a **login-gated FastAPI web app** with rich
explainability (`run_api.py`), and a lightweight Streamlit UI (`app.py`).

---

## Quick start

```bash
# 1. Environment
python -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate     # macOS / Linux
pip install -r requirements.txt

# 2. Configure
cp .env.example .env            # then set your API key

# 3. Corpus — unzip edgar_corpus.zip into data/edgar_corpus/
#    (or, with no corpus to hand, generate a synthetic stand-in:
#     python scripts/make_sample_corpus.py)

# 4. Build the index
python scripts/build_index.py --corpus-dir data/edgar_corpus
#    add --no-embeddings for a BM25-only index in ~40s instead of ~80min

# 5. Ask (CLI)
python scripts/ask.py "What are the primary risk factors facing Apple, Tesla, and JPMorgan, and how do they compare?"

# 6. Web app (FastAPI, login-gated) — the primary front-end
python run_api.py                # http://127.0.0.1:8000/login

# 6b. Or the lightweight Streamlit UI
streamlit run app.py
```

**Currently deployed.** The retrieval arm is live at
`https://drew-1--fde-rag-retrieval-web.modal.run` and `.env` points at it, so the
app runs against remote retrieval out of the box. Clear `RETRIEVAL_URL` to fall
back to the in-process index. Both front-ends show which one is active.

### The web app (FastAPI + auth)

**Deployed:** the whole app (login + UI + the single answer call) runs on Modal at
**https://drew-1--eliza-pe-firm.modal.run/login** — a second Modal service
(`modal_web.py`) that serves the FastAPI UI and calls the retrieval arm over HTTP,
so its image stays light (no torch, no index). Deploy your own with
`modal deploy modal_web.py` after creating the `eliza-web` secret (see that file).

**Latency.** Retrieval is ~0.3s; the wait is the model generating (15–60s for a
long cited answer). So the answer is **streamed** — `POST /api/answer/stream`
(SSE) sends tokens as they're written, and the UI shows the answer building from
~2s with a live caret, then finalises with formatting, citations, and the
inspector. Still exactly one LLM call. Both Modal services keep one container warm
(`min_containers=1`) so no query pays a cold start (~30s index build).

Run it locally instead:

```bash
python run_api.py                # then open http://127.0.0.1:8000/login
```

**Demo login:** `analyst` / `pe-demo-2026` (shown on the login page; change via
`AUTH_USERNAME` / `AUTH_PASSWORD` in `.env`).

Authentication is a signed session cookie with PBKDF2-hashed passwords from the
standard library — enough to gate the demo, deliberately not a production
identity system (swap `UserStore` for a real directory and nothing else
changes). Every route except `/login` and `/healthz` requires a valid session;
`/api/answer` enforces the same single-LLM-call guarantee as the CLI.

**The interface is an app, not a form.** A left rail holds a *New question*
button, a **history** of past questions (persisted client-side — click any to
restore its full answer instantly, no re-call), and a corpus card. The workspace
opens on a welcome state with example questions; while an answer is produced it
shows **honest staged progress** — a fast `/api/plan` call surfaces the *real*
deterministic plan ("Understood: AAPL, TSLA, JPM · risk") the moment you ask,
then it advances through Retrieving → Reading → Writing while the single model
call runs. Keyboard throughout: `/` to focus, `⌘⏎` to ask, `⌘K` for a new
question.

The answer is the hero, under a **trust bar** — `✓ 1 LLM call · ✓ N/N citations
verified · N excerpts · tokens · time` — with copy/download actions and
**hover-preview citations** (`[Sn]` shows the source inline; click to open it).
Everything provenance-related lives in an **inspector** below:

| Inspector view | What it shows |
|---|---|
| **How it worked** | The four pipeline stages with per-stage timing — planning and prompt assembly explicitly labelled "no LLM", making the single-call architecture legible. |
| **Plan** | Which companies / years / sections were selected and *why*, in plain language. Deterministic, no model in the loop. |
| **Coverage** | Per-company evidence counts, so a lopsided comparison is visible, not hidden. Thin coverage is flagged. |
| **Sources** | Every excerpt sent to the model, each with its scoring breakdown: BM25 rank, RRF contribution, and the `base × adjustment = final` math. |
| **Audit** | The same check the eval harness runs, live: does every `[Sn]` resolve to a real excerpt? Fabricated citations are caught, not trusted. |
| **The call** | The complete payload of the single request, with token counts and `api_calls = 1`. |

### Learn — the corpus, made visible

A second view (sidebar → **Learn**) turns the corpus into something you can
inspect directly, all without an LLM:

- **Ingestion & the ontology.** The view opens with the offline ingestion flow
  (fetch → parse → chunk → index → deploy) and how to add more documents, then the
  schema every chunk builds:
  `Sector → Company → Filing → Section → Topic`, plus a cross-cutting
  `Company → faces → Theme` layer — all derived from the filings, not inferred by
  a model.
- **A retrieval playground.** A search bar wired straight to the deterministic
  retriever — the *same* engine that feeds the answer call, with the model
  removed. Type a query and watch filing excerpts rank, with BM25 scores and
  relevance bars.
- **Cross-cutting themes.** Beyond sectors, the ontology detects *themes* —
  Export Controls, Drug Pricing / IRA, Interest-Rate & Credit Risk, Cybersecurity,
  AI, and more — by phrase-scanning the filings and linking a theme to a company
  only where it is *concentrated* (a density threshold, not a passing mention).
  Click a theme to light up every issuer that faces it on the graph: Drug Pricing
  lands exactly on the five pharma names; Interest-Rate & Credit on the banks;
  Export Controls spreads across semis, industrials and defence. This is the
  structure a sector breakdown hides.
- **An interactive knowledge graph, two ways.** All 54 issuers, force-directed on
  `<canvas>` (colours from a validated categorical palette). A **Sectors ⇄ Themes**
  toggle redraws the network: *Sectors* clusters companies under their GICS hub;
  *Themes* redraws it as a Company↔Theme network where each company links to the
  risks it's concentrated in — so companies from different sectors that share a
  theme are pulled together, drawing the cross-industry relationships a sector view
  hides. Drag, zoom, click a company for its detail or a theme hub to light up its
  members.

A **light/dark toggle** (☀/☾, bottom of the sidebar) persists across sessions and
loads without a flash of the wrong theme.

The ontology, sector classification, and theme detection live in
[`ontology.py`](src/fderag/ontology.py); the graph itself is a from-scratch
force-directed simulation on `<canvas>` (no charting library).

### Model selectors

The sidebar exposes two selectors. **Answer model** (Claude Opus 4.8 / Sonnet 5 /
Haiku 4.5) is live — the choice is passed through to the single answer call and
validated against an allowlist. **Embeddings** is informational: the deployed
index is built with `bge-small`, and switching genuinely requires a re-index, so
the selector documents the options rather than silently no-op'ing.

API surface: `POST /api/plan` (fast, deterministic preview — no retrieval, no
model), `POST /api/answer` (full pipeline, one model call), `POST /api/search`
(retrieval only, no model), `GET /api/ontology`, `GET /api/facts`, `GET /healthz`.

### Example request, ready to execute

```bash
python scripts/ask.py --show-plan \
  "How has NVIDIA's revenue and growth outlook changed over the last two years?"
```

Add `--dry-run` to run retrieval and print the assembled prompt **without**
spending an API call — useful for tuning, and for showing a client exactly what
the model will and will not see.

---

## Configuration

Everything is environment-driven; see [.env.example](.env.example).

| Variable | Purpose |
|---|---|
| `LLM_PROVIDER` | `anthropic` or `openai_compatible` |
| `ANTHROPIC_API_KEY` / `ANTHROPIC_MODEL` | Anthropic backend |
| `OPENAI_BASE_URL` / `OPENAI_API_KEY` / `OPENAI_MODEL` | Any OpenAI-compatible endpoint (Kamiwaza, vLLM, Ollama, OpenAI) |
| `RETRIEVAL_URL` / `RETRIEVAL_TOKEN` | Remote retrieval arm. Leave blank to run in-process |
| `CORPUS_DIR` / `INDEX_DIR` | Where filings and the built index live |
| `EMBEDDING_MODEL` | Dense retrieval model (default `BAAI/bge-small-en-v1.5`) |

With no API key set, the system falls back to an **echo client**: retrieval runs
normally and the assembled prompt is displayed instead of an answer. The whole
pipeline stays demonstrable without credentials.

---

## Indexing more documents

The corpus is not fixed — adding filings is the same offline flow the app runs
once, then a redeploy. Nothing in the code is hard-coded to these 246 filings.

```bash
# 1. Add filings. Either drop .txt files into data/edgar_corpus/ (each must open
#    with a "Ticker:"/"Filing Date:" metadata header), or pull them from EDGAR:
python scripts/fetch_edgar.py --tickers AAPL MSFT NVDA --forms 10-K 10-Q --per-form 2 \
       --user-agent "your-name your@email"          # SEC requires a contact UA

# 2. Rebuild the index (new issuers auto-extend the sectors, graph, and themes).
python scripts/build_index.py --corpus-dir data/edgar_corpus

# 3. Redeploy the retrieval arm (see below). The corpus counts, knowledge graph
#    and cross-cutting themes all update automatically from the new index.
```

Two notes on scale: a brand-new ticker is placed on the graph by adding it to the
`SECTORS` map in [`ontology.py`](src/fderag/ontology.py) (it defaults to "Other"
otherwise); and `scripts/fetch_edgar.py` does a lightweight HTML→text conversion —
enough to index and retrieve, not a pixel-perfect reproduction of a
professionally converted corpus. The same flow is documented in-app on the
**Learn** tab, with the ingestion stages drawn into the pipeline diagram.

---

## Deploying the retrieval arm to Modal

The index is the stateful, expensive part, so it lives behind a service rather
than on every analyst's laptop.

```bash
modal token new                                    # one-time, opens a browser
modal volume create fde-rag-index

# Upload the index files to the volume ROOT. Passing a directory uploads it
# *into* a subdirectory named after the source, which puts the index at
# /index/index once mounted. (The app tolerates both layouts, but root is tidier.)
modal volume put fde-rag-index ./data/index/chunks.jsonl /chunks.jsonl
modal volume put fde-rag-index ./data/index/index_meta.json /index_meta.json
modal volume put fde-rag-index ./data/index/embeddings.npy /embeddings.npy

modal secret create fde-rag-auth RETRIEVAL_TOKEN=$(openssl rand -hex 16)
modal deploy modal_app.py
```

Re-indexing after a new filing drop is `modal volume put` — a data operation, not
a redeploy.

Use `scripts/refresh_index_metadata.py` to re-apply metadata changes (section
labels, topics, fiscal years) **without** re-running the 80-minute embedding
pass. It verifies the chunk text is byte-identical before reusing vectors and
refuses to run otherwise.

Then point the app at it:

```bash
RETRIEVAL_URL=https://<your-workspace>--fde-rag-retrieval-web.modal.run
RETRIEVAL_TOKEN=<the same value>
```

Endpoints: `GET /health`, `GET /facts`, `POST /search`.

Re-indexing on a new filing drop is `modal volume put` — a data operation, not a
redeploy, and not a change any client machine has to make.

---

## How it works

### 1. Ingest — [`corpus.py`](src/fderag/corpus.py)

The corpus is 246 filings from 54 issuers, FY2022–FY2025. Two things about it
drove the design, and neither was apparent from the brief:

- **`manifest.json` carries no per-file metadata** — just a filename list and
  corpus-level counts. The schema-tolerant manifest reader finds nothing to read.
- **The metadata is inside the `.txt` files**, as a header block
  (`Company:` / `Ticker:` / `Filing Date:` / `CIK:` / `URL:`) terminated by a rule
  of `=` characters. Present in all 246 files, and the only source of company
  names and source URLs.

So metadata resolves in descending order of authority: in-file header → manifest
record → filename. The header is stripped from the indexed body, since leaving it
in produces chunks of pure boilerplate that match strongly on company name while
containing no filing content.

**Fiscal year is the year *reported on*, never the year filed.** 54 filings carry
no reporting-period header, and for those the cover page's "for the fiscal year
ended <date>" statement is parsed. This is not pedantry: a 10-K filed in February
2026 reports on 2025, and inferring from the filing date alone also breaks
NVIDIA's January year-end in the opposite direction. The first live test surfaced
exactly this bug — see [docs/PROMPT_LOG.md](docs/PROMPT_LOG.md) iteration 4.

### 2. Chunk — [`chunking.py`](src/fderag/chunking.py)
Splits on **Item boundaries first**, then windows within each section
(320 words, 60-word overlap). Item headings are the strongest structural signal
in a filing: risk questions belong in Item 1A, revenue questions in Item 7 (MD&A).

This was by far the hardest part of the build, because **filers convert HTML to
text in incompatible ways** and the differences decide whether section detection
works at all. Three dialects appear in this corpus:

| Dialect | Looks like | Filers |
|---|---|---|
| Non-breaking-space run | `Item 1A.\xa0\xa0\xa0\xa0Risk FactorsThe Company's…` | Apple, Tesla |
| Own line, upper case | `ITEM 1A. RISK FACTORS\nOur operations…` | Microsoft |
| Single space, runs on | `Item 1A. Risk FactorsThe following…` | NVIDIA |

All three must reject two look-alikes: table-of-contents rows
(`Item 1A. | Risk Factors | 6`) and cross-references
(`see "Item 1A. Risk Factors" for a discussion`).

Section coverage: **209/246 filings (85%)**. The rest — Amazon among them — have
no in-body heading at all, only a ToC. Those are chunked flat and remain fully
retrievable; they simply forgo section labels and topic boosting.

Three details that matter:
- **Split before collapsing whitespace.** The run of spaces after the item number
  is the only signal distinguishing a heading from a cross-reference in the
  dominant dialect. Normalising whitespace first destroys it — which it did, in
  an earlier version, silently.
- **Largest-body wins, not last.** Headings recur in the ToC and across parts.
  Keeping the occurrence with the biggest gap to the next heading skips packed
  ToC entries and picks substantive Part I Item 2 (MD&A) over the two-line
  Part II Item 2.
- **Form-aware numbering.** A 10-Q renumbers everything: Item 2 is MD&A, not
  Properties, and Part I Item 1 (Financial Statements) differs from Part II
  Item 1 (Legal Proceedings). Sections are keyed by `(part, item)`, with an
  item-only fallback for 10-Qs whose `PART` headings did not survive conversion.
  Chunks carry a form-independent `topic` (`mdna`, `risk_factors`, …) so nothing
  downstream needs to know which form it came from.

### 3. Index — [`index.py`](src/fderag/index.py)
Supports **BM25 + dense embeddings fused with Reciprocal Rank Fusion**. RRF
combines the two without needing to calibrate two incomparable score scales.

**The deployed demo runs hybrid (BM25 + dense).** A note on how to read this: on
the 8-case eval set, BM25 *matched* hybrid and won the section-recall proxy (91%
vs 71%) — so a pure-BM25 build is fully defensible and is one flag away
(`--no-embeddings`). But that eval set is deliberately entity/term-specific, which
is BM25's home turf; it under-samples the paraphrastic queries ("supply chain
exposure" against a filing that says "single-source suppliers") that dense
retrieval exists for. The demo therefore ships hybrid to capture that semantic
recall on real-world questions, with the ablation preserved below so the trade-off
is explicit rather than hidden. The measured comparison on the eval set:

| | BM25 | Hybrid |
|---|---|---|
| Section recall@10 | **91.4%** | 71.4% |
| Top-1 on topic | **7/7** | 6/7 |
| Entity recall | 13/13 | 13/13 |
| Evidence recall | 11/11 | 11/11 |
| Build time | **26s** | 84 min (CPU) |

The two retrieve genuinely different context — mean Jaccard overlap is only 36% —
so this is not a measurement artifact. Reproduce with:

```bash
python scripts/evaluate.py --index-dir data/index        # BM25
python scripts/evaluate.py --index-dir data/index_hybrid # hybrid
```

**Caveat, stated because it cuts against the conclusion:** section recall@10 is
partly unfair to hybrid. Dense retrieval favours chunks from the 15% of filings
that have no detectable sections, and those can never count as "on topic"
regardless of whether they are relevant. Evidence recall — the metric closest to
answer quality — is identical at 100% for both. The honest summary is *hybrid is
not measurably better here*, not *hybrid is worse*. Settling it properly needs
answer-level judgement — now implemented as the **LLM-judge quality tier**
(`--quality`), described in [docs/EVALUATION.md](docs/EVALUATION.md).

Ranking adjustments (both modes): chunks matching the question's intent get a
1.25× boost.
Cover pages, tables of contents and forward-looking-statement front matter get a
0.45× penalty — they repeat the company name and the phrase "risk factors"
without containing any, so they score well lexically while being worthless as
evidence. Before this penalty, Apple's top four hits on a risk question were all
boilerplate disclaimers; after it, Item 1A ranks first.

### 4. Plan — [`planner.py`](src/fderag/planner.py)
Resolves the question to filters **in plain Python, with no LLM call**:

- **Entities** — ticker mentions, company names matched against the corpus's own
  manifest, then a fallback alias table (`"jpmorgan"` → `JPM`).
- **Sectors** — `"the major pharmaceutical companies"` expands to the pharma
  issuers actually present in the corpus.
- **Periods** — explicit years, `FY24`, and relative phrases (`"the last two years"`).
  For trend questions the window is widened by one year, because *"how has revenue
  changed"* is unanswerable from two points without a baseline.
- **Intent** → which sections to boost.
- **Budget** — for a multi-company question the context budget is **split evenly
  per company**. Without this, one verbose filer wins global ranking and a
  three-way comparison quietly becomes a one-company answer.

This is the design decision the one-call constraint forces, and it turns out to
be a feature: planning is free, instant, deterministic and fully inspectable. The
UI shows the client which companies, years and sections were selected and why,
with no model in the loop to hallucinate a filter.

### 5. Retrieve — [`retrieval.py`](src/fderag/retrieval.py)
Executes the plan with **graduated filter relaxation**. An over-tight filter (a
fiscal year the corpus lacks for that issuer) would return empty context and a
useless answer, so filters are dropped in order of least-to-most informative —
years, then forms, then the entity — and every relaxation is recorded in the
audit trail shown in the UI.

### 6. Answer — [`prompt.py`](src/fderag/prompt.py) + [`llm.py`](src/fderag/llm.py)
One call. Enforced by `single_call()`, which counts outbound requests and raises
if more than one is made; the count is displayed in the UI so the constraint is
demonstrable rather than asserted.

See [docs/PROMPT_LOG.md](docs/PROMPT_LOG.md) for the prompt and its rationale, and
[CHANGELOG.md](CHANGELOG.md) for the at-a-glance timeline of how the prompt evolved
over nine iterations (plus the system-level changes since).

---

## Evaluating quality

```bash
python scripts/evaluate.py              # tier 1 — retrieval only, no API calls, free
python scripts/evaluate.py --with-llm   # tier 2 — answer checks (citations, headings), 1 call/case
python scripts/evaluate.py --quality    # tier 3 — LLM-judge answer quality (offline)
```

Quality is measured in **three tiers**, cheapest first:

1. **Retrieval** (free, no LLM) — did the right filing text reach the prompt. This
   is where most quality lives: if the evidence never arrives, no prompt tuning
   rescues the answer.
2. **Answer integrity** (1 call/case) — every `[Sn]` resolves to a real excerpt,
   required headings present, exactly one API call, not truncated.
3. **Answer quality — LLM-as-judge** (offline, separate from the answer's one-call
   budget) — faithfulness, answer-relevance, completeness, and correctness against
   the already-verified facts. The judge is grounded in the *exact* excerpts the
   model saw, so faithfulness is checkable rather than a vibe. See
   [docs/EVALUATION.md](docs/EVALUATION.md) for the numbers, the judge design, and
   the harness bug this tier surfaced (truncated judge context faked hallucinations
   until fixed).

Results on the **real 246-filing corpus**, 8 questions:

| Metric | Result |
|---|---|
| Entity recall — every company asked about appears in context | 13/13 (100%) |
| Section recall@10 — on-topic chunks that rank in the top 10 | 91.4% |
| Top-1 on topic — highest-scoring chunk is in the intended section | 7/7 |
| Evidence recall — key facts present in retrieved text | 11/11 (100%) |
| Filter leakage — out-of-scope issuers pulled in | 0 |
| **Invalid citations** — `[Sn]` tags with no matching excerpt | **0** of ~175 |
| Missing headings / truncated answers | 0 / 0 |
| Declines an out-of-corpus question instead of inventing | 1/1 |
| **LLM API calls per question** | **exactly 1** |

**Answer quality (Tier 3, LLM-as-judge over the same 8 cases):** faithfulness
**0.89**, answer-relevance **0.96**, completeness **0.93**, fact-correctness
**11/11**. The judge is grounded in the exact excerpts the model saw; building it
surfaced a harness bug (truncated judge context faked hallucinations, 0.35→0.89
once fixed) and three honest residual failure modes — unsupported causal links,
citation-label slips, blended figures. Full write-up in
[docs/EVALUATION.md](docs/EVALUATION.md).

Every `expect_evidence` string was verified to occur in the corpus before being
added as a test. Retrieval numbers are BM25-only; the hybrid ablation is the
first thing worth running next.

**Eight cases is a smoke test, not a benchmark** — it catches gross regressions,
not subtle ranking drift, and I wrote both the questions and the expectations.
[docs/EVALUATION.md](docs/EVALUATION.md) sets out what these numbers do and do
not establish, plus two measurement bugs found in the harness itself.

---

## Repo layout

```
src/fderag/
  config.py           environment-driven settings
  corpus.py           schema-tolerant manifest + .txt loader
  chunking.py         section-aware, form-aware chunking
  index.py            hybrid BM25 + dense index, RRF fusion
  planner.py          deterministic query planning (no LLM)
  retrieval.py        plan execution, per-entity budget, filter relaxation
  pipeline.py         shared entry point — identical local and on Modal
  retrieval_client.py local / remote transports
  prompt.py           the final prompt template
  llm.py              provider-agnostic client + single-call guard
  answer.py           end-to-end orchestration
  explain.py          explainability: trace, coverage, citation audit, scoring
  evaluation.py       retrieval-tier metrics (shared by CLI, Modal arm, web)
  quality.py          Tier 3 LLM-as-judge: faithfulness, relevance, completeness
  ontology.py         sector classification + theme detection + graph/schema (no LLM)
  webapp/             FastAPI app (branded "eliza")
    server.py           routes (login, /api/plan, /api/answer, /api/search,
                        /api/ontology, model selectors, session-gated app)
    auth.py             demo user, PBKDF2 hashing, session
    templates/          login.html (eliza logo), app.html (app-shell + Learn view)
    static/             style.css, app.js — history, staged progress, hovercards,
                        inspector, retrieval playground, canvas knowledge graph,
                        theme filters; img/logo.png
modal_app.py          the retrieval arm on Modal (/search, /ontology, /facts)
modal_web.py          the full web app on Modal (login + UI + answer call)
run_api.py            launch the FastAPI web app locally
app.py                Streamlit front-end (alternative)
scripts/              build_index · ask · evaluate · make_sample_corpus
                      fetch_edgar (pull more filings) · refresh_index_metadata
                      accuracy_check (researched Q&A vs. the bot)
eval/eval_set.json    evaluation cases
CHANGELOG.md          prompt-evolution timeline + system changes
docs/                 PROMPT_LOG · DECISIONS · EVALUATION
```

---

## Known limitations

Stated plainly, because a client will find them anyway:

- **Numeric reasoning is the model's, not the system's.** Retrieval surfaces the
  right figures; arithmetic across them is not independently verified. Any number
  driving a decision should be checked against the cited section.
- **15% of filings have no detectable sections** (Amazon, Costco, Alphabet,
  Intel, J&J, McDonald's, Morgan Stanley, Walmart — where the text conversion
  dropped in-body Item headings entirely). They are still indexed and retrieved;
  they lose section labels in citations and do not benefit from topic boosting.
- **The sector map is a static list.** `"major pharmaceutical companies"` resolves
  against a hand-maintained table, not a live classification. Wrong for a corpus
  of mid-caps; correct and auditable for the mega-caps in this one.
- **Retrieval is single-shot.** No iterative "search, read, search again" loop —
  that would need more than one LLM call. See the future-state notes in
  [docs/DECISIONS.md](docs/DECISIONS.md).
- **Four-company questions stretch the budget.** `bank-credit-risk` is the
  weakest evaluation case at 60% section recall@10; more entities means a thinner
  slice each.
- **Cold start is ~20s** while the embedding model loads. The Streamlit app pays
  this once at start-up rather than inside the first question, so queries return
  in ~0.1s thereafter; the Modal arm keeps a container warm.
