# Design decisions, assumptions, and value case

## Assumptions made

Recorded explicitly, since several were forced by information not available at
build time.

Assumptions 1–3 were made before the corpus was available and have since been
**resolved against the real data**; they are kept here because the way they were
wrong is the most useful thing in this document.

1. **Corpus shape — assumed the manifest carried metadata. It does not.**
   `manifest.json` holds a filename list and corpus-level counts, nothing more.
   The schema-tolerant manifest reader I built for this finds nothing to read.
   What saved it: every `.txt` opens with a metadata header block
   (`Company:` / `Ticker:` / `Filing Date:` / `CIK:` / `URL:`), which is richer
   than the manifest would have been — it supplies company names, which is what
   makes entity matching work for all 54 issuers without a hand-maintained table.
   Sanity check after building: `[corpus] 246 filings; 246 with in-file metadata
   headers`.

2. **Metrics were synthetic; they are now real.** Everything in
   [EVALUATION.md](EVALUATION.md) is measured on the 246-filing corpus with live
   LLM calls. `scripts/make_sample_corpus.py` remains for offline development —
   it is clearly flagged synthetic and must not be demoed as real data.

3. **Fiscal year — assumed it could be inferred from the filing date. It cannot.**
   A 10-K filed February 2026 reports on FY2025, so filing-year inference is off
   by one; but NVIDIA's fiscal year ends in January, so a naive "subtract one for
   early-year filings" rule breaks NVIDIA in the other direction. Resolved by
   parsing the cover page's "for the fiscal year ended <date>" statement. The
   model caught this bug before I did (see [PROMPT_LOG.md](PROMPT_LOG.md)).

4. **Text conversion quality varies by filer, and it is load-bearing.** Section
   detection required three distinct heading patterns, and 15% of filings have no
   in-body headings at all. Assuming one clean format would have silently halved
   retrieval quality — the first implementation found headings in 44% of filings
   and I only noticed by measuring rather than spot-checking.

5. **Questions concern companies in the corpus.** Out-of-corpus companies are
   handled by declining — verified end to end — not by refusing to answer at all.

6. **English-language filings, US issuers.**

---

## Decisions

### One LLM call → deterministic planning

The constraint rules out the conventional pattern of using a model to rewrite the
query, choose filters, or re-rank results. Every one of those is a second call.

So planning is plain Python over the corpus's own metadata: entity resolution,
sector expansion, period parsing, intent detection, budget allocation.

This is the decision I would defend most strongly, because the constraint
produced a better system than I would have built without it:

- **Free and instant.** Planning adds ~0ms and $0. An LLM planner adds latency
  and cost to every question.
- **Deterministic.** The same question always produces the same plan. An LLM
  planner does not, which makes regressions almost impossible to reproduce.
- **Inspectable.** The UI shows exactly which companies, years and sections were
  selected *and why*. There is no model in the loop to hallucinate a filter.
- **Testable without an API key.** The entire retrieval layer is evaluated for
  free, which is why the evaluation harness is genuinely used rather than
  aspirational.

The honest trade-off: a deterministic planner cannot handle a question phrased in
a way the rules do not anticipate. An LLM planner generalises better. The
mitigation is graduated filter relaxation — when a plan produces no context, the
system widens rather than returning nothing, and records that it did so.

### Retrieval: hybrid was built, BM25 ships

The system supports BM25 + dense embeddings fused with RRF. The **default is
BM25-only**, because the ablation did not support the extra machinery: BM25
matched or beat hybrid on every metric (section recall@10 91.4% vs 71.4%) while
building in 26 seconds rather than 84 minutes. The two retrieve genuinely
different context — 36% overlap — so this is a real result, with a caveat about
metric bias documented in [EVALUATION.md](EVALUATION.md).

This is worth dwelling on in the demo, because it is the opposite of what I
expected and the opposite of what most RAG write-ups assert. Filings are
keyword-dense and analysts largely ask in the vocabulary the filings use;
the lexical baseline is much stronger here than intuition suggests. The
generalisable point is not "dense retrieval is overrated" — it is that the
component everyone assumes is essential was worth **26 seconds of evaluation** to
check, and the check changed the shipped architecture.

When embeddings are enabled they are **local** (`bge-small`, ~90MB). No second
vendor, no per-query cost, no filing text leaving the box. For a PE client the
last point is not a technicality: filings are public, but *the questions being
asked about them are not*. A query log is a map of the firm's deal pipeline.

### Per-entity retrieval budget

For "Apple, Tesla, and JPMorgan", global ranking hands the budget to whichever
filer's language best matches the query. A three-way comparison quietly becomes a
one-company answer with two footnotes — and it looks fine.

Each company gets its own reserved slice. Verified: 8/8/8 on the example
question, entity recall 10/10 across the evaluation set.

### Section-aware chunking

Item headings are the strongest structural signal in a filing. Chunking across
them destroys it. Two refinements were needed once real structure was tested:
table-of-contents suppression (headings appear twice), and form-aware numbering
(a 10-Q's Item 2 is MD&A, and Part I Item 1 ≠ Part II Item 1).

### Retrieval remote, LLM call local

The index is the stateful, expensive, shared part — it belongs behind a service.
Re-indexing becomes a data operation, not a change every analyst's machine has to
make.

The LLM call stays client-side so the one-call constraint is auditable in one
obvious place, and so the answer model can be repointed at a client's own
infrastructure without redeploying retrieval.

### Provider-agnostic LLM client

Two backends behind one interface: Anthropic, and any OpenAI-compatible endpoint.
Switching is two environment variables. This is a procurement argument as much as
a technical one — a client evaluating a RAG system is evaluating a dependency,
and "you are not locked to a vendor, and filings can stay on your infrastructure"
removes an objection before it is raised.

---

## The value case

### What this replaces

An associate answering *"what are the primary risk factors facing Apple, Tesla
and JPMorgan, and how do they compare?"* opens three 10-Ks, finds Item 1A in
each, reads 30–60 pages, and writes a comparison. Two to four hours, and it is
stale the next filing season.

The system returns a cited, structured answer in seconds. The associate's job
changes from *finding and transcribing* to *verifying and judging* — which is the
part worth paying an associate for.

### Where the value actually is

**Not** "AI writes our memos". Three specific, defensible claims:

1. **Coverage that was previously uneconomic.** The binding constraint on
   diligence is not analyst quality, it is analyst hours. Questions worth asking
   across 40 portfolio companies do not get asked, because 40 × 3 hours is a
   fortnight. At seconds per question, screening breadth stops being rationed —
   you can ask every company the same question and find the outlier.

2. **Consistency.** Two associates asked the same question return different
   answers, shaped by which sections they happened to read. This system applies
   the same retrieval and the same rubric every time. For portfolio monitoring,
   comparability across companies and quarters is the entire point.

3. **Auditability.** Every claim carries a citation to a filing section, and the
   full evidence set is inspectable. A memo assertion that cannot be traced is a
   liability in IC; one that can be traced in two clicks is a durable asset.
   This is why the citation format is machine-checkable rather than prose.

### What it is not

Being straight about this is what makes the rest credible:

- **Not a replacement for judgment.** It surfaces and organises what filings say.
  Whether a risk is *material to this thesis* is not in the filing.
- **Not a numbers engine.** Arithmetic across retrieved figures is the model's,
  unverified. Any number driving a decision gets checked against the citation.
- **Not a source of non-public insight.** It reads what everyone can read. The
  edge is speed, coverage and consistency — not information asymmetry.
- **Not zero-maintenance.** The sector map, alias table and evaluation set need
  updating as the corpus grows.

### Cost — measured, not estimated

Observed on the real corpus at a 24-chunk budget:

| | |
|---|---|
| Prompt size | ~13,300 tokens |
| Output | 2,000–6,000 tokens |
| LLM calls | exactly 1 |
| End-to-end latency | 37s warm, ~55–98s with a cold Modal container |
| Cost per question | a few cents |

Against two to four analyst-hours for the same three-company comparison. Indexing
is a one-off per filing drop: 37s for BM25 over 246 filings, ~80 minutes to add
embeddings on CPU (a GPU container makes this minutes — see future state).

The `--dry-run` flag and the local echo client mean prompt development and the
entire retrieval layer cost nothing to iterate on, which is why the retrieval
evaluation actually gets run.

Latency is the honest weak point for a live demo: a cold Modal container adds
~20s. Keeping one warm container is the fix, at the cost of an idle container.

---

## Future state

Ordered by ratio of client value to effort.

**Near term (days)**
- **Re-baseline on the real corpus** and convert the [PRE-EMPTIVE] prompt rules
  in `PROMPT_LOG.md` into measured ones. This is first for a reason.
- **Cross-encoder re-ranking** over the top ~100 candidates. Standard, local,
  usually the single largest retrieval quality gain available.
- **Answer caching** keyed on (question, index version). Repeated questions
  across a deal team are common and currently re-billed every time.
- **Table extraction.** Financial statements are tables; naive text chunking
  mangles them. Highest-value corpus-processing improvement for a finance user.

**Medium term (weeks)**
- **Multi-call agentic retrieval**, offered as an explicit mode rather than a
  replacement. Lifting the one-call constraint permits search → read → refine,
  which materially helps multi-hop questions ("which companies that flag export
  controls also grew Data Center revenue?"). The single-call path stays as the
  fast, cheap, predictable default — the constraint is a product tier, not just
  a limitation.
- **Incremental indexing** so a new 10-Q is a minutes-long append, not a rebuild.
- **Entity resolution from a real source** (SEC CIK/ticker mappings) replacing
  the static alias and sector tables.
- **Scheduled monitoring.** The highest-leverage extension: run a standing
  question set against each new filing and alert on *changes* — a new risk factor,
  altered guidance language, a withdrawn disclosure. This inverts the product
  from pull to push, and diffing risk-factor language across quarters is exactly
  the tedious, high-signal work that never gets done manually.

**Longer term**
- **Beyond EDGAR** — earnings call transcripts, credit agreements, internal data
  room documents. The architecture is corpus-agnostic; only the loader and the
  section map are filing-specific. A data room is where a PE client's genuinely
  proprietary questions live.
- **GPU embedding on Modal** for fast re-indexing at 10,000+ filing scale.
- **Feedback capture** — thumbs up/down per answer, stored with the retrieval
  plan, to build a real relevance-labelled evaluation set from actual usage
  rather than hand-written cases.
