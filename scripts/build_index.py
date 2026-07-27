"""Build the hybrid index from the filings corpus.

Usage:
    python scripts/build_index.py
    python scripts/build_index.py --corpus-dir path/to/edgar_corpus --index-dir data/index
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from fderag.chunking import chunk_corpus  # noqa: E402
from fderag.config import SETTINGS  # noqa: E402
from fderag.corpus import load_corpus  # noqa: E402
from fderag.index import HybridIndex  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="Build the hybrid retrieval index.")
    ap.add_argument("--corpus-dir", type=Path, default=SETTINGS.corpus_dir)
    ap.add_argument("--index-dir", type=Path, default=SETTINGS.index_dir)
    ap.add_argument("--model", default=SETTINGS.embedding_model)
    ap.add_argument(
        "--no-embeddings",
        action="store_true",
        help="BM25 only. Fast, no model download; weaker on paraphrased questions.",
    )
    args = ap.parse_args()

    t0 = time.perf_counter()
    filings = load_corpus(args.corpus_dir)
    chunks = chunk_corpus(filings)

    if args.no_embeddings:
        print("[index] skipping embeddings (--no-embeddings)")
        index = HybridIndex(chunks, embeddings=None, model_name=args.model)
    else:
        index = HybridIndex.build(chunks, model_name=args.model)

    index.save(args.index_dir)

    facts = index.corpus_facts()
    print(
        f"\n[done] {facts['n_docs']} filings -> {facts['n_chunks']} chunks "
        f"in {time.perf_counter() - t0:.1f}s"
    )
    print(f"  issuers: {', '.join(sorted(facts['tickers'])) or '(none detected)'}")
    print(f"  forms:   {', '.join(facts['forms']) or '(none detected)'}")
    print(f"  years:   {', '.join(map(str, facts['years'])) or '(none detected)'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
