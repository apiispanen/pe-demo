"""Hybrid index: BM25 (lexical) + dense embeddings, fused with RRF.

Why hybrid: SEC filings are keyword-dense, so BM25 is a strong baseline and
nails exact terms like "Item 1A" or "gross margin". But analysts ask questions
in their own words ("supply chain exposure") that filings phrase differently
("component shortages", "single-source suppliers"). Dense retrieval closes that
gap. Reciprocal Rank Fusion combines them without needing to calibrate two
incomparable score scales.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np
from rank_bm25 import BM25Okapi

from .chunking import Chunk

RRF_K = 60  # standard RRF damping constant
_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9\.\-]*")

# Boost applied to chunks whose section matches the question's intent.
TOPIC_BOOST = 1.25
# Cover pages, tables of contents and forward-looking-statement boilerplate
# repeat the company name and phrases like "risk factors" without containing any
# analysis, so they score well lexically while being worthless as evidence.
COVER_PENALTY = 0.45
DEMOTED_TOPICS = frozenset({"cover", "front_matter"})

_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


def tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


@dataclass
class Filters:
    """Metadata constraints applied before ranking."""

    tickers: frozenset[str] | None = None
    forms: frozenset[str] | None = None
    years: frozenset[int] | None = None
    topics: frozenset[str] | None = None

    def matches(self, meta: dict[str, Any], topic: str | None) -> bool:
        if self.tickers:
            t = (meta.get("ticker") or "").upper()
            company = (meta.get("company") or "").upper()
            if t not in self.tickers and not any(x in company for x in self.tickers):
                return False
        if self.forms:
            f = (meta.get("form") or "").upper()
            if not any(f == x or f.startswith(x) for x in self.forms):
                return False
        if self.years:
            y = meta.get("fiscal_year")
            if y not in self.years:
                return False
        if self.topics and (topic or "") not in self.topics:
            return False
        return True


@dataclass
class Hit:
    chunk: Chunk
    score: float
    lexical_rank: int | None = None
    dense_rank: int | None = None
    # Full scoring breakdown, so the UI can show *why* a chunk was chosen rather
    # than just that it was. final = (rrf_lexical + rrf_dense) * adjustment.
    rrf_lexical: float = 0.0
    rrf_dense: float = 0.0
    adjustment: float = 1.0
    adjustment_reason: str | None = None

    def explain(self) -> dict[str, Any]:
        """Human-readable account of this chunk's score."""
        base = self.rrf_lexical + self.rrf_dense
        parts: list[str] = []
        if self.lexical_rank is not None:
            parts.append(f"BM25 rank #{self.lexical_rank + 1} (+{self.rrf_lexical:.4f})")
        if self.dense_rank is not None:
            parts.append(f"dense rank #{self.dense_rank + 1} (+{self.rrf_dense:.4f})")
        if not parts:
            parts.append("no direct match")
        summary = " · ".join(parts)
        if self.adjustment != 1.0 and self.adjustment_reason:
            summary += f" · ×{self.adjustment:.2f} {self.adjustment_reason}"
        return {
            "lexical_rank": self.lexical_rank,
            "dense_rank": self.dense_rank,
            "rrf_lexical": round(self.rrf_lexical, 6),
            "rrf_dense": round(self.rrf_dense, 6),
            "base_score": round(base, 6),
            "adjustment": self.adjustment,
            "adjustment_reason": self.adjustment_reason,
            "final_score": round(self.score, 6),
            "summary": summary,
        }


class HybridIndex:
    """In-memory hybrid index over chunked filings."""

    def __init__(
        self,
        chunks: list[Chunk],
        embeddings: np.ndarray | None = None,
        model_name: str = "BAAI/bge-small-en-v1.5",
    ) -> None:
        self.chunks = chunks
        self.embeddings = embeddings
        self.model_name = model_name
        self._bm25 = BM25Okapi([tokenize(c.text) for c in chunks])
        self._model = None  # lazily loaded encoder

    # -- construction ------------------------------------------------------

    @classmethod
    def build(
        cls,
        chunks: list[Chunk],
        model_name: str = "BAAI/bge-small-en-v1.5",
        batch_size: int = 64,
    ) -> "HybridIndex":
        from sentence_transformers import SentenceTransformer

        print(f"[index] embedding {len(chunks)} chunks with {model_name}")
        model = SentenceTransformer(model_name)
        vecs = model.encode(
            [c.text for c in chunks],
            batch_size=batch_size,
            show_progress_bar=True,
            normalize_embeddings=True,
            convert_to_numpy=True,
        ).astype(np.float32)
        idx = cls(chunks, vecs, model_name)
        idx._model = model
        return idx

    # -- persistence -------------------------------------------------------

    def save(self, index_dir: Path) -> None:
        index_dir = Path(index_dir)
        index_dir.mkdir(parents=True, exist_ok=True)
        with (index_dir / "chunks.jsonl").open("w", encoding="utf-8") as fh:
            for c in self.chunks:
                fh.write(
                    json.dumps(
                        {
                            "chunk_id": c.chunk_id,
                            "doc_id": c.doc_id,
                            "text": c.text,
                            "section": c.section,
                            "item": c.item,
                            "topic": c.topic,
                            "meta": c.meta,
                        }
                    )
                    + "\n"
                )
        emb_path = index_dir / "embeddings.npy"
        if self.embeddings is not None:
            np.save(emb_path, self.embeddings)
        elif emb_path.is_file():
            # Never leave an embeddings file from a previous, different corpus
            # sitting next to freshly written chunks.
            emb_path.unlink()
        (index_dir / "index_meta.json").write_text(
            json.dumps(
                {
                    "model_name": self.model_name,
                    "n_chunks": len(self.chunks),
                    "has_embeddings": self.embeddings is not None,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        print(f"[index] saved to {index_dir}")

    @classmethod
    def load(cls, index_dir: Path) -> "HybridIndex":
        index_dir = Path(index_dir)
        meta_path = index_dir / "index_meta.json"
        if not meta_path.is_file():
            raise FileNotFoundError(
                f"No index at {index_dir}. Run: python scripts/build_index.py"
            )
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        chunks: list[Chunk] = []
        with (index_dir / "chunks.jsonl").open("r", encoding="utf-8") as fh:
            for line in fh:
                d = json.loads(line)
                chunks.append(
                    Chunk(
                        chunk_id=d["chunk_id"],
                        doc_id=d["doc_id"],
                        text=d["text"],
                        section=d["section"],
                        item=d.get("item"),
                        topic=d.get("topic"),
                        meta=d.get("meta", {}),
                    )
                )
        emb_path = index_dir / "embeddings.npy"
        embeddings = np.load(emb_path) if emb_path.is_file() else None
        if embeddings is not None and len(embeddings) != len(chunks):
            # A leftover file from a different corpus would otherwise be indexed
            # against the wrong chunks and silently return nonsense.
            print(
                f"[index] WARNING: embeddings ({len(embeddings)}) do not match "
                f"chunks ({len(chunks)}); ignoring them and using BM25 only. "
                "Rebuild the index to restore hybrid retrieval."
            )
            embeddings = None
        return cls(chunks, embeddings, meta.get("model_name", "BAAI/bge-small-en-v1.5"))

    # -- search ------------------------------------------------------------

    def _encoder(self):
        if self._model is None:
            from sentence_transformers import SentenceTransformer

            self._model = SentenceTransformer(self.model_name)
        return self._model

    def _candidate_ids(self, filters: Filters | None) -> list[int]:
        if filters is None:
            return list(range(len(self.chunks)))
        return [
            i
            for i, c in enumerate(self.chunks)
            if filters.matches(c.meta, c.topic)
        ]

    def search(
        self,
        query: str,
        k: int = 10,
        filters: Filters | None = None,
        candidate_pool: int = 100,
        boost_topics: Sequence[str] | None = None,
    ) -> list[Hit]:
        """Hybrid search returning the top ``k`` chunks."""
        candidates = self._candidate_ids(filters)
        if not candidates:
            return []
        cand_arr = np.asarray(candidates)

        # --- lexical half ---
        q_tokens = tokenize(query)
        bm_scores = np.asarray(self._bm25.get_scores(q_tokens))[cand_arr]
        n_pool = min(candidate_pool, len(cand_arr))
        lex_order = cand_arr[np.argsort(-bm_scores)[:n_pool]]
        lex_rank = {int(cid): r for r, cid in enumerate(lex_order)}

        # --- dense half ---
        dense_rank: dict[int, int] = {}
        if self.embeddings is not None:
            q_vec = self._encoder().encode(
                [_QUERY_PREFIX + query], normalize_embeddings=True, convert_to_numpy=True
            )[0].astype(np.float32)
            sims = self.embeddings[cand_arr] @ q_vec
            dense_order = cand_arr[np.argsort(-sims)[:n_pool]]
            dense_rank = {int(cid): r for r, cid in enumerate(dense_order)}

        # --- reciprocal rank fusion ---
        # Each half contributes 1/(RRF_K + rank) to a chunk's base score; a
        # topic boost or a cover/front-matter penalty then scales the total.
        # We keep every component so the UI can show the full derivation.
        boost = set(boost_topics or ())
        rrf_lex: dict[int, float] = {}
        rrf_dns: dict[int, float] = {}
        for cid, r in lex_rank.items():
            rrf_lex[cid] = 1.0 / (RRF_K + r + 1)
        for cid, r in dense_rank.items():
            rrf_dns[cid] = 1.0 / (RRF_K + r + 1)

        adjustment: dict[int, tuple[float, str | None]] = {}
        fused: dict[int, float] = {}
        for cid in set(rrf_lex) | set(rrf_dns):
            base = rrf_lex.get(cid, 0.0) + rrf_dns.get(cid, 0.0)
            topic = self.chunks[cid].topic
            factor, reason = 1.0, None
            if topic in DEMOTED_TOPICS:
                factor, reason = COVER_PENALTY, f"penalty (topic: {topic})"
            elif boost and topic in boost:
                factor, reason = TOPIC_BOOST, f"intent boost (topic: {topic})"
            adjustment[cid] = (factor, reason)
            fused[cid] = base * factor

        ranked = sorted(fused.items(), key=lambda kv: -kv[1])[:k]
        hits: list[Hit] = []
        for cid, score in ranked:
            factor, reason = adjustment[cid]
            hits.append(
                Hit(
                    chunk=self.chunks[cid],
                    score=score,
                    lexical_rank=lex_rank.get(cid),
                    dense_rank=dense_rank.get(cid),
                    rrf_lexical=rrf_lex.get(cid, 0.0),
                    rrf_dense=rrf_dns.get(cid, 0.0),
                    adjustment=factor,
                    adjustment_reason=reason,
                )
            )
        return hits

    # -- corpus introspection ---------------------------------------------

    def ontology(self) -> dict[str, Any]:
        """The domain ontology aggregated from the indexed chunks."""
        from .ontology import build_ontology

        return build_ontology(self.chunks)

    def documents(self) -> list[dict[str, Any]]:
        """One row per indexed filing, with the metadata and chunk/section
        counts. Powers the Documents tab's view of the live corpus."""
        docs: dict[str, dict[str, Any]] = {}
        for c in self.chunks:
            m = c.meta or {}
            d = docs.get(c.doc_id)
            if d is None:
                d = {
                    "doc_id": c.doc_id,
                    "ticker": m.get("ticker"),
                    "company": m.get("company"),
                    "form": m.get("form"),
                    "fiscal_year": m.get("fiscal_year"),
                    "filing_date": m.get("filing_date"),
                    "n_chunks": 0,
                    "_sections": set(),
                }
                docs[c.doc_id] = d
            d["n_chunks"] += 1
            if c.item:
                d["_sections"].add(c.section)
        out = []
        for d in docs.values():
            sections = d.pop("_sections")
            out.append({**d, "n_sections": len(sections)})
        out.sort(key=lambda x: ((x["ticker"] or "~"), -(x["fiscal_year"] or 0), x["form"] or ""))
        return out

    def corpus_facts(self) -> dict[str, Any]:
        """Distinct metadata values, used by the query planner and the UI."""
        tickers: dict[str, str] = {}
        forms: set[str] = set()
        years: set[int] = set()
        for c in self.chunks:
            t = (c.meta.get("ticker") or "").upper()
            if t:
                tickers.setdefault(t, c.meta.get("company") or t)
            if c.meta.get("form"):
                forms.add(str(c.meta["form"]).upper())
            if c.meta.get("fiscal_year"):
                years.add(int(c.meta["fiscal_year"]))
        return {
            "tickers": tickers,
            "forms": sorted(forms),
            "years": sorted(years),
            "n_chunks": len(self.chunks),
            "n_docs": len({c.doc_id for c in self.chunks}),
            # Reflect the real index so the UI never claims a mode it isn't running.
            "mode": "hybrid" if self.embeddings is not None else "bm25",
        }
