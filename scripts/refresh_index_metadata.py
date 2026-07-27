"""Re-apply chunk metadata changes without re-running the embedding pass.

Embedding 46k chunks takes over an hour on CPU, but most iteration touches
*metadata* — section labels, topics, fiscal years — not the chunk text itself.
This script rebuilds chunks from the corpus with the current code, verifies that
the text and ordering are byte-identical to what was embedded, and if so keeps
the existing vectors while writing the refreshed metadata.

It refuses to run when the text has changed, because reusing vectors against
different text would silently corrupt retrieval.

Usage:
    python scripts/refresh_index_metadata.py --index-dir data/index_hybrid
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import numpy as np  # noqa: E402

from fderag.chunking import chunk_corpus  # noqa: E402
from fderag.config import SETTINGS  # noqa: E402
from fderag.corpus import load_corpus  # noqa: E402
from fderag.index import HybridIndex  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="Refresh index metadata, reusing embeddings.")
    ap.add_argument("--corpus-dir", type=Path, default=SETTINGS.corpus_dir)
    ap.add_argument("--index-dir", type=Path, default=SETTINGS.index_dir)
    args = ap.parse_args()

    index_dir = Path(args.index_dir)
    chunks_path = index_dir / "chunks.jsonl"
    emb_path = index_dir / "embeddings.npy"
    if not chunks_path.is_file():
        print(f"No index at {index_dir}")
        return 1

    old_texts: list[str] = []
    with chunks_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            old_texts.append(json.loads(line)["text"])

    print(f"[refresh] existing index: {len(old_texts):,} chunks")
    fresh = chunk_corpus(load_corpus(args.corpus_dir))
    print(f"[refresh] rebuilt:        {len(fresh):,} chunks")

    if len(fresh) != len(old_texts):
        print(
            "[refresh] ABORT: chunk count changed "
            f"({len(old_texts):,} -> {len(fresh):,}). The text itself changed, so "
            "the embeddings no longer correspond. Run scripts/build_index.py."
        )
        return 2

    mismatches = [i for i, (a, b) in enumerate(zip(old_texts, fresh)) if a != b.text]
    if mismatches:
        print(
            f"[refresh] ABORT: {len(mismatches):,} chunk texts differ "
            f"(first at position {mismatches[0]}). Run scripts/build_index.py."
        )
        return 2

    embeddings = np.load(emb_path) if emb_path.is_file() else None
    if embeddings is not None and len(embeddings) != len(fresh):
        print("[refresh] ABORT: embedding count does not match chunk count.")
        return 2

    print("[refresh] text verified identical; reusing embeddings")
    HybridIndex(fresh, embeddings, SETTINGS.embedding_model).save(index_dir)
    print(f"[refresh] metadata refreshed in {index_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
