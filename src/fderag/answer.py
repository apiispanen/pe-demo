"""End-to-end orchestration: question in, grounded answer out, one LLM call."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from .config import SETTINGS, Settings
from .llm import LLMClient, LLMResponse, get_client, single_call
from .prompt import DEFAULT_CONTEXT_TOKEN_BUDGET, BuiltPrompt, build_prompt
from .retrieval import RetrievalResult
from .retrieval_client import Retriever, get_retriever


@dataclass
class AnswerResult:
    question: str
    answer: str
    retrieval: RetrievalResult
    prompt: BuiltPrompt
    llm: LLMResponse
    retrieval_s: float
    total_s: float
    retriever_location: str
    timings: dict[str, float] = field(default_factory=dict)

    def coverage(self) -> dict[str, Any]:
        from .explain import coverage_report

        return coverage_report(self)

    def explanation(self) -> dict[str, Any]:
        """Full auditable account of how this answer was produced."""
        from .explain import full_explanation

        return full_explanation(self)

    def to_dict(self) -> dict[str, Any]:
        return {
            "question": self.question,
            "answer": self.answer,
            "retriever": self.retriever_location,
            "plan": self.retrieval.plan.to_dict(),
            "diagnostics": self.retrieval.diagnostics,
            "n_chunks_retrieved": len(self.retrieval.hits),
            "n_chunks_in_prompt": self.prompt.n_chunks_included,
            "n_chunks_dropped_for_budget": self.prompt.n_chunks_dropped,
            "approx_prompt_tokens": self.prompt.approx_total_tokens,
            "llm": self.llm.to_dict(),
            "timings_s": {k: round(v, 2) for k, v in self.timings.items()},
            "explanation": self.explanation(),
        }


def answer_question(
    question: str,
    retriever: Retriever | None = None,
    client: LLMClient | None = None,
    settings: Settings = SETTINGS,
    total_chunks: int = 24,
    context_token_budget: int = DEFAULT_CONTEXT_TOKEN_BUDGET,
    # Comparison questions across several companies routinely produce 4-6k
    # tokens of cited analysis plus a table. At 4096 the answer was being cut
    # off mid-table, silently losing the "Gaps and caveats" and "Sources"
    # sections that the whole design depends on.
    max_tokens: int = 12_000,
    temperature: float | None = None,
    model: str | None = None,
) -> AnswerResult:
    """Answer a business question from the filings corpus.

    Retrieval and prompt assembly are ordinary Python. Exactly one LLM request
    is issued, inside ``single_call()``, which raises if that is ever violated.
    """
    question = (question or "").strip()
    if not question:
        raise ValueError("Question must not be empty.")

    retriever = retriever or get_retriever(settings)
    client = client or get_client(settings)

    t_start = time.perf_counter()
    result = retriever.search(question, total_chunks=total_chunks)
    t_retrieved = time.perf_counter()

    built = build_prompt(result, context_token_budget=context_token_budget)
    t_prompted = time.perf_counter()

    with single_call():
        response = client.complete(
            system=built.system,
            user=built.user,
            max_tokens=max_tokens,
            temperature=temperature,
            model=model,
        )
    t_done = time.perf_counter()

    return AnswerResult(
        question=question,
        answer=response.text,
        retrieval=result,
        prompt=built,
        llm=response,
        retrieval_s=t_retrieved - t_start,
        total_s=t_done - t_start,
        retriever_location=retriever.location,
        timings={
            "retrieval": t_retrieved - t_start,
            "prompt_build": t_prompted - t_retrieved,
            "llm": t_done - t_prompted,
            "total": t_done - t_start,
        },
    )


def stream_answer(
    question: str,
    retriever: Retriever | None = None,
    client: LLMClient | None = None,
    settings: Settings = SETTINGS,
    total_chunks: int = 24,
    context_token_budget: int = DEFAULT_CONTEXT_TOKEN_BUDGET,
    max_tokens: int = 8_000,
    temperature: float | None = None,
    model: str | None = None,
):
    """Same pipeline as ``answer_question`` but streamed.

    Yields ``('delta', text)`` as the model writes, then ``('result',
    AnswerResult)`` at the end. Still exactly one LLM request — the answer just
    appears as it is generated instead of after a long blank wait, which is the
    whole latency win (retrieval is ~0.3s; the model is the wait).
    """
    question = (question or "").strip()
    if not question:
        raise ValueError("Question must not be empty.")
    retriever = retriever or get_retriever(settings)
    client = client or get_client(settings)

    t_start = time.perf_counter()
    result = retriever.search(question, total_chunks=total_chunks)
    t_retrieved = time.perf_counter()
    built = build_prompt(result, context_token_budget=context_token_budget)
    t_prompted = time.perf_counter()

    response: LLMResponse | None = None
    with single_call():
        stream_fn = getattr(client, "stream", None)
        if stream_fn is not None:
            for kind, payload in stream_fn(
                system=built.system, user=built.user, max_tokens=max_tokens,
                temperature=temperature, model=model,
            ):
                if kind == "delta":
                    yield ("delta", payload)
                else:
                    response = payload
        else:  # provider without streaming: fall back to one blocking call
            response = client.complete(
                system=built.system, user=built.user, max_tokens=max_tokens,
                temperature=temperature, model=model,
            )
            yield ("delta", response.text)
    t_done = time.perf_counter()

    yield (
        "result",
        AnswerResult(
            question=question,
            answer=response.text,
            retrieval=result,
            prompt=built,
            llm=response,
            retrieval_s=t_retrieved - t_start,
            total_s=t_done - t_start,
            retriever_location=retriever.location,
            timings={
                "retrieval": t_retrieved - t_start,
                "prompt_build": t_prompted - t_retrieved,
                "llm": t_done - t_prompted,
                "total": t_done - t_start,
            },
        ),
    )
