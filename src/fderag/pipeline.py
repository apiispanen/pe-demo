"""The shared retrieval entry point.

This function is the contract between the local and remote retrieval arms:
Modal runs exactly this code, and so does the in-process fallback. Keeping one
implementation means the demo cannot drift from what is deployed.
"""

from __future__ import annotations

from .index import HybridIndex
from .planner import DEFAULT_TOTAL_CHUNKS, plan_query
from .retrieval import RetrievalResult, retrieve


def run_retrieval(
    index: HybridIndex,
    question: str,
    total_chunks: int = DEFAULT_TOTAL_CHUNKS,
) -> RetrievalResult:
    """Plan a question, then execute the plan against the index."""
    plan = plan_query(question, index.corpus_facts(), total_chunks=total_chunks)
    return retrieve(index, plan)
