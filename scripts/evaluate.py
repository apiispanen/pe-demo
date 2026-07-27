"""Evaluation harness.

Three tiers, deliberately separated, cheapest first:

* **Retrieval metrics (default)** make no LLM call at all. They are free,
  deterministic and fast, so they can be run on every change to chunking,
  ranking or planning. This is where most quality work actually happens — if
  the right filing text never reaches the prompt, no amount of prompt tuning
  will save the answer.

* **Answer checks (--with-llm)** spend one call per case to verify the things
  only a generated answer can show: that every citation tag resolves to a real
  excerpt, that the required output sections are present, and that a question
  about a company outside the corpus is declined rather than fabricated.

* **Answer quality (--quality)** adds a grounded LLM-as-judge pass — faithfulness,
  answer-relevance, completeness and fact-correctness — scored against the exact
  excerpts the model saw. These are offline eval calls, separate from the answer's
  one-call budget.

Usage:
    python scripts/evaluate.py
    python scripts/evaluate.py --with-llm
    python scripts/evaluate.py --quality --verbose
    python scripts/evaluate.py --case nvda-revenue-trend --verbose
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):  # UTF-8 output on stock Windows console
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):  # pragma: no cover
        pass

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from fderag.answer import answer_question  # noqa: E402
from fderag.config import SETTINGS  # noqa: E402
from fderag.evaluation import evaluate_retrieval  # noqa: E402
from fderag.quality import aggregate_quality, judge_answer  # noqa: E402
from fderag.llm import get_client  # noqa: E402
from fderag.retrieval_client import get_retriever  # noqa: E402

EVAL_PATH = Path(__file__).resolve().parents[1] / "eval" / "eval_set.json"
REQUIRED_HEADINGS = ["## Answer", "## Detail", "## Gaps and caveats", "## Sources"]


def _pct(n: int, d: int) -> str:
    return f"{(100.0 * n / d):5.1f}%" if d else "    n/a"


def evaluate_answer(case: dict, result) -> dict:
    """Metrics that require the generated answer."""
    answer = result.answer
    n_sources = result.prompt.n_chunks_included

    cited = {int(m) for m in re.findall(r"\[S(\d+)\]", answer)}
    invalid = sorted(c for c in cited if c < 1 or c > n_sources)

    missing_headings = [h for h in REQUIRED_HEADINGS if h not in answer]

    # A comparison question should produce a comparison table.
    wants_table = len(case.get("expect_tickers", [])) > 1
    has_table = "|" in answer and "---" in answer

    # The control case must decline rather than invent.
    declines = None
    if case.get("id") == "unanswerable-control":
        gaps = answer.split("## Gaps and caveats")[-1].lower()
        declines = any(
            p in gaps or p in answer.lower()
            for p in ("not", "no ", "does not", "absent", "unable", "not available", "outside")
        )

    return {
        "n_citations": len(cited),
        "invalid_citations": invalid,
        "uncited": len(cited) == 0,
        "missing_headings": missing_headings,
        "table_expected_present": (wants_table, has_table),
        "declines_when_unanswerable": declines,
        "api_calls": result.llm.api_calls,
        "truncated": result.llm.truncated,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Evaluate retrieval and answer quality.")
    ap.add_argument("--with-llm", action="store_true", help="also generate answers (1 call/case)")
    ap.add_argument(
        "--quality", action="store_true",
        help="score answer quality with an LLM judge (faithfulness, relevance, "
        "completeness, fact-correctness). Generates an answer AND a judge call per "
        "case; these are offline eval calls, separate from the answer's 1-call budget.",
    )
    ap.add_argument(
        "--judge-model",
        help="model id for the quality judge (default: the configured answer model). "
        "A stronger or different model reduces self-agreement bias.",
    )
    ap.add_argument("--case", help="run a single case by id")
    ap.add_argument("--chunks", type=int, default=24)
    ap.add_argument(
        "--index-dir",
        help="Evaluate a specific local index, bypassing RETRIEVAL_URL and .env. "
        "Use this for ablations — relying on environment overrides is how an "
        "ablation silently compares an index against itself.",
    )
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--json", action="store_true", help="emit machine-readable results")
    args = ap.parse_args()

    spec = json.loads(EVAL_PATH.read_text(encoding="utf-8"))
    cases = [c for c in spec["cases"] if not args.case or c["id"] == args.case]
    if not cases:
        print(f"No case matching id={args.case!r}")
        return 2

    if args.index_dir:
        from fderag.retrieval_client import LocalRetriever

        retriever = LocalRetriever(Path(args.index_dir))
        idx = retriever.index
        mode = "hybrid (BM25 + dense)" if idx.embeddings is not None else "BM25 only"
        print(f"Index: {args.index_dir}  |  {len(idx.chunks):,} chunks  |  {mode}\n")
    else:
        retriever = get_retriever(SETTINGS)
    need_answer = args.with_llm or args.quality
    client = get_client(SETTINGS) if need_answer else None
    if need_answer and client.provider.startswith("echo"):
        print("WARNING: no LLM configured; --with-llm/--quality will not produce meaningful results.\n")

    rows: list[dict] = []
    quality_rows: list[dict] = []
    totals = {
        "ent_n": 0, "ent_d": 0, "sec_n": 0, "sec_d": 0,
        "ev_n": 0, "ev_d": 0, "leaks": 0, "top1_n": 0, "top1_d": 0,
    }

    for case in cases:
        quality = None
        if need_answer:
            res = answer_question(
                case["question"], retriever=retriever, client=client, total_chunks=args.chunks
            )
            retrieval = res.retrieval
            answer_metrics = evaluate_answer(case, res) if args.with_llm else None
            if args.quality:
                # Judge runs AFTER the answer and outside single_call() — an eval
                # call, not part of the answer's one-call budget.
                quality = judge_answer(
                    client, case, res.retrieval, res.answer,
                    n_included=res.prompt.n_chunks_included, model=args.judge_model,
                )
        else:
            retrieval, answer_metrics = (
                retriever.search(case["question"], total_chunks=args.chunks),
                None,
            )

        row = evaluate_retrieval(case, retrieval)
        if answer_metrics:
            row["answer"] = answer_metrics
        if quality:
            row["quality"] = quality
            quality_rows.append(quality)
        rows.append(row)

        totals["ent_n"] += row["entity_recall"][0]
        totals["ent_d"] += row["entity_recall"][1]
        totals["sec_n"] += row["section_precision"][0]
        totals["sec_d"] += row["section_precision"][1]
        totals["ev_n"] += row["evidence_recall"][0]
        totals["ev_d"] += row["evidence_recall"][1]
        totals["leaks"] += len(row["entity_leakage"])
        if row["top1_on_topic"] is not None:
            totals["top1_d"] += 1
            totals["top1_n"] += int(row["top1_on_topic"])

        if not args.json:
            er, ed = row["entity_recall"]
            sn, sd = row["section_precision"]
            en, ed2 = row["evidence_recall"]
            flag = "OK " if not row["entity_leakage"] and er == ed and en == ed2 else "..."
            t1 = {True: "y", False: "n", None: "-"}[row["top1_on_topic"]]
            print(
                f"[{flag}] {row['id']:<28} "
                f"entities {er}/{ed}  sect@10 {_pct(sn, sd)}  top1 {t1}  evidence {en}/{ed2}"
                + (f"  LEAK:{','.join(row['entity_leakage'])}" if row["entity_leakage"] else "")
            )
            if row["missing_evidence"] and args.verbose:
                print(f"        missing evidence: {row['missing_evidence']}")
            if answer_metrics and args.verbose:
                print(
                    f"        citations={answer_metrics['n_citations']} "
                    f"invalid={answer_metrics['invalid_citations']} "
                    f"api_calls={answer_metrics['api_calls']} "
                    f"truncated={answer_metrics['truncated']} "
                    f"missing_headings={answer_metrics['missing_headings']}"
                )
            if quality:
                if quality.get("error"):
                    print(f"        quality: JUDGE ERROR — {quality['error']}")
                else:
                    print(
                        f"        quality: faithful {quality['faithfulness']:.2f}  "
                        f"relevant {quality['answer_relevance']:.2f}  "
                        f"complete {quality['completeness']:.2f}  "
                        f"facts {quality['facts_used']}/{quality['facts_total']}"
                        + (f"  (judge: {quality['judge_model']})" if args.verbose else "")
                    )
                    if args.verbose and quality["unsupported_claims"]:
                        print(f"        unsupported: {quality['unsupported_claims']}")
                    if args.verbose and quality.get("rationale"):
                        print(f"        judge: {quality['rationale']}")

    if args.json:
        print(json.dumps({"cases": rows}, indent=2))
        return 0

    print("\n" + "=" * 72)
    print(f"Entity recall      {totals['ent_n']}/{totals['ent_d']}  "
          f"({_pct(totals['ent_n'], totals['ent_d']).strip()})   "
          "— every company asked about appears in context")
    print(f"Section recall@10  {_pct(totals['sec_n'], totals['sec_d']).strip()}   "
          "— of the on-topic chunks that exist, how many rank in the top 10")
    print(f"Top-1 on topic     {totals['top1_n']}/{totals['top1_d']}   "
          "— highest-scoring chunk is in the intended section")
    print(f"Evidence recall    {totals['ev_n']}/{totals['ev_d']}  "
          f"({_pct(totals['ev_n'], totals['ev_d']).strip()})   "
          "— key facts present in the retrieved text")
    print(f"Filter leakage     {totals['leaks']}   "
          "— out-of-scope issuers pulled into context (lower is better)")

    if args.with_llm:
        bad_cites = sum(len(r.get("answer", {}).get("invalid_citations", [])) for r in rows)
        bad_heads = sum(len(r.get("answer", {}).get("missing_headings", [])) for r in rows)
        calls = {r.get("answer", {}).get("api_calls") for r in rows if "answer" in r}
        trunc = sum(1 for r in rows if r.get("answer", {}).get("truncated"))
        declines = [
            r["answer"]["declines_when_unanswerable"]
            for r in rows
            if r.get("answer", {}).get("declines_when_unanswerable") is not None
        ]
        print(f"Invalid citations  {bad_cites}   — citation tags with no matching excerpt")
        print(f"Missing headings   {bad_heads}   — required output sections absent")
        print(f"Truncated answers  {trunc}   — hit the output token ceiling (raise max_tokens)")
        if declines:
            print(f"Declines unknown Q {sum(declines)}/{len(declines)}   — refuses rather than inventing")
        print(f"API calls per Q    {calls or '—'}   — must be exactly {{1}}")

    if args.quality and quality_rows:
        q = aggregate_quality(quality_rows)
        fc = q["fact_correctness"]
        print("\n" + "-" * 72)
        print("Answer quality (LLM-as-judge, offline — separate from the 1-call budget)")
        if q["faithfulness"] is not None:
            print(f"Faithfulness       {q['faithfulness']:.2f}   — every claim supported by the excerpts given")
            print(f"Answer relevance   {q['answer_relevance']:.2f}   — the answer addresses the question asked")
            print(f"Completeness       {q['completeness']:.2f}   — covers every entity / comparison requested")
        if fc["pct"] is not None:
            print(f"Fact correctness   {fc['used']}/{fc['total']} ({fc['pct']}%)   — verified facts correctly reflected")
        print(f"Unsupported claims {q['unsupported_claims']}   — claims the judge could not ground in an excerpt")
        if q["n_errors"]:
            print(f"Judge parse errors {q['n_errors']}   — cases the judge reply could not be parsed")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
