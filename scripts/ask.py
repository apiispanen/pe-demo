"""Ask the system a question from the command line.

This is the "example request ready to execute" deliverable.

Usage:
    python scripts/ask.py "What are the primary risk factors facing Apple, Tesla, and JPMorgan, and how do they compare?"
    python scripts/ask.py --json "How has NVIDIA's revenue and growth outlook changed over the last two years?"
    python scripts/ask.py --show-plan --dry-run "What regulatory risks do the major pharmaceutical companies face?"
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Model answers contain typographic characters (→, —, curly quotes) that the
# default Windows console codepage (cp1252) cannot encode, which would crash
# printing. Force UTF-8 output so the CLI works on a stock Windows terminal.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):  # pragma: no cover - non-reconfigurable stream
        pass

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from fderag.answer import answer_question  # noqa: E402
from fderag.config import SETTINGS  # noqa: E402
from fderag.llm import get_client  # noqa: E402
from fderag.prompt import build_prompt  # noqa: E402
from fderag.retrieval_client import get_retriever  # noqa: E402

DEFAULT_QUESTION = (
    "What are the primary risk factors facing Apple, Tesla, and JPMorgan, "
    "and how do they compare?"
)


def main() -> int:
    ap = argparse.ArgumentParser(description="Ask a business question of the filings corpus.")
    ap.add_argument("question", nargs="*", default=None)
    ap.add_argument("--chunks", type=int, default=24, help="retrieval budget (chunks)")
    ap.add_argument("--json", action="store_true", help="emit the full result as JSON")
    ap.add_argument("--show-plan", action="store_true", help="print the retrieval plan")
    ap.add_argument("--show-prompt", action="store_true", help="print the assembled prompt")
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="retrieve and build the prompt, but make no LLM call",
    )
    args = ap.parse_args()

    question = " ".join(args.question).strip() or DEFAULT_QUESTION
    retriever = get_retriever(SETTINGS)

    print(f"Question:  {question}")
    print(f"Retriever: {retriever.location}\n")

    if args.dry_run:
        result = retriever.search(question, total_chunks=args.chunks)
        built = build_prompt(result)
        print("--- plan ---")
        print(json.dumps(result.plan.to_dict(), indent=2))
        print("\n--- diagnostics ---")
        for d in result.diagnostics:
            print(f"  - {d}")
        print(f"\n--- retrieved {len(result.hits)} chunks ---")
        for i, h in enumerate(result.hits, 1):
            print(f"  [S{i}] {h.chunk.citation()}  (score {h.score:.4f})")
        print(f"\nPrompt ~{built.approx_total_tokens:,} tokens. No LLM call made (--dry-run).")
        if args.show_prompt:
            print("\n--- prompt ---\n")
            print(built.system)
            print("\n" + "=" * 70 + "\n")
            print(built.user)
        return 0

    client = get_client(SETTINGS)
    print(f"Model:     {client.provider} / {client.model}\n")

    result = answer_question(
        question, retriever=retriever, client=client, total_chunks=args.chunks
    )

    if args.json:
        print(json.dumps(result.to_dict(), indent=2))
        return 0

    if args.show_plan:
        print("--- retrieval plan ---")
        for note in result.retrieval.plan.notes:
            print(f"  - {note}")
        for d in result.retrieval.diagnostics:
            print(f"  - {d}")
        print()

    if args.show_prompt:
        print("--- prompt ---\n")
        print(result.prompt.user)
        print("\n" + "=" * 70 + "\n")

    print(result.answer)
    print("\n" + "-" * 70)
    print(
        f"{result.prompt.n_chunks_included} chunks in prompt | "
        f"~{result.prompt.approx_total_tokens:,} prompt tokens | "
        f"LLM API calls: {result.llm.api_calls} | "
        f"retrieval {result.timings['retrieval']:.2f}s, "
        f"llm {result.timings['llm']:.2f}s, "
        f"total {result.timings['total']:.2f}s"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
