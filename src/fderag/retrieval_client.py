"""Retrieval transports: remote (Modal) with a local in-process fallback.

The rest of the system does not know or care which one is active. Both return an
identical ``RetrievalResult``, so the prompt builder and the UI are unchanged
whether the index sits on a Modal container or in this process.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

import httpx

from .chunking import Chunk
from .config import Settings
from .index import HybridIndex, Hit
from .pipeline import run_retrieval
from .planner import QueryPlan
from .retrieval import RetrievalResult


class RetrievalError(RuntimeError):
    pass


def result_from_dict(payload: dict[str, Any]) -> RetrievalResult:
    """Rebuild a RetrievalResult from the remote arm's JSON response."""
    p = payload.get("plan", {})
    plan = QueryPlan(
        question=p.get("question", ""),
        tickers=p.get("tickers", []),
        years=p.get("years", []),
        forms=p.get("forms", []),
        topics=p.get("topics", []),
        boost_topics=p.get("boost_topics", []),
        total_chunks=p.get("total_chunks", 24),
        per_entity_chunks=p.get("per_entity_chunks", 24),
        notes=p.get("notes", []),
    )
    hits: list[Hit] = []
    for h in payload.get("hits", []):
        chunk = Chunk(
            chunk_id=h["chunk_id"],
            doc_id=h.get("chunk_id", "").split("::")[0],
            text=h["text"],
            section=h.get("section") or "",
            item=h.get("item"),
            topic=h.get("topic"),
            meta={
                "ticker": h.get("ticker"),
                "company": h.get("company"),
                "form": h.get("form"),
                "fiscal_year": h.get("fiscal_year"),
                "filing_date": h.get("filing_date"),
                "label": h.get("citation", "").split(" - ")[0],
            },
        )
        hits.append(
            Hit(
                chunk=chunk,
                score=h.get("score", 0.0),
                lexical_rank=h.get("lexical_rank"),
                dense_rank=h.get("dense_rank"),
                rrf_lexical=h.get("rrf_lexical", 0.0),
                rrf_dense=h.get("rrf_dense", 0.0),
                adjustment=h.get("adjustment", 1.0),
                adjustment_reason=h.get("adjustment_reason"),
            )
        )
    return RetrievalResult(hits=hits, plan=plan, diagnostics=payload.get("diagnostics", []))


class Retriever(Protocol):
    location: str

    def search(self, question: str, total_chunks: int) -> RetrievalResult:
        ...

    def facts(self) -> dict[str, Any]:
        ...

    def ontology(self) -> dict[str, Any]:
        ...

    def documents(self) -> list[dict[str, Any]]:
        ...

    def evaluate(self) -> dict[str, Any]:
        ...


class LocalRetriever:
    """Loads the index into this process. No Modal account required."""

    location = "local (in-process)"

    def __init__(self, index_dir: Path) -> None:
        self._index_dir = Path(index_dir)
        self._index: HybridIndex | None = None

    @property
    def index(self) -> HybridIndex:
        if self._index is None:
            self._index = HybridIndex.load(self._index_dir)
        return self._index

    def search(self, question: str, total_chunks: int = 24) -> RetrievalResult:
        return run_retrieval(self.index, question, total_chunks=total_chunks)

    def facts(self) -> dict[str, Any]:
        return self.index.corpus_facts()

    def ontology(self) -> dict[str, Any]:
        return self.index.ontology()

    def documents(self) -> list[dict[str, Any]]:
        return self.index.documents()

    def evaluate(self) -> dict[str, Any]:
        from .evaluation import run_retrieval_eval

        return run_retrieval_eval(self.index)

    def warmup(self) -> None:
        """Load the index and the embedding model up front.

        Both load lazily on first use, which puts ~20s of dead air in front of
        the first question. Paying it at start-up instead matters in a live
        demo, where silence reads as a broken system.
        """
        self.index.search("warmup", k=1)


class RemoteRetriever:
    """Calls the retrieval arm deployed on Modal."""

    def __init__(self, base_url: str, token: str | None = None, timeout: float = 60.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.location = f"remote ({self.base_url})"
        self._headers = {"Authorization": f"Bearer {token}"} if token else {}
        self._timeout = timeout

    def search(self, question: str, total_chunks: int = 24) -> RetrievalResult:
        try:
            resp = httpx.post(
                f"{self.base_url}/search",
                json={"question": question, "total_chunks": total_chunks},
                headers=self._headers,
                timeout=self._timeout,
            )
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise RetrievalError(f"Remote retrieval arm unreachable: {exc}") from exc
        return result_from_dict(resp.json())

    def facts(self) -> dict[str, Any]:
        return self._get("/facts")

    def ontology(self) -> dict[str, Any]:
        return self._get("/ontology")

    def documents(self) -> list[dict[str, Any]]:
        return self._get("/documents").get("documents", [])

    def evaluate(self) -> dict[str, Any]:
        return self._get("/eval")

    def _get(self, path: str) -> dict[str, Any]:
        try:
            resp = httpx.get(f"{self.base_url}{path}", headers=self._headers, timeout=self._timeout)
            resp.raise_for_status()
            return resp.json()
        except httpx.HTTPError as exc:
            raise RetrievalError(f"Remote retrieval arm unreachable: {exc}") from exc


def get_retriever(settings: Settings) -> Retriever:
    """Remote arm when RETRIEVAL_URL is set, otherwise in-process."""
    if settings.retrieval_is_remote:
        return RemoteRetriever(settings.retrieval_url or "", settings.retrieval_token)
    return LocalRetriever(settings.index_dir)
