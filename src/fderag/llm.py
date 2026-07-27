"""Provider-agnostic LLM client for the single final call.

Two things matter here:

1. **No vendor lock-in.** The answer call is one narrow interface with two
   backends: Anthropic's Messages API, and any OpenAI-compatible endpoint
   (Kamiwaza, vLLM, Ollama, OpenAI itself). A client who wants filings to stay
   on their own infrastructure changes two environment variables, not code.

2. **The one-call constraint is enforced, not just intended.** Every call goes
   through ``CallCounter``. ``single_call()`` wraps answer generation and raises
   if more than one request is issued. The count is surfaced in the UI so the
   constraint is demonstrable rather than asserted.
"""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterator, Protocol

from .config import Settings


class LLMError(RuntimeError):
    pass


# --------------------------------------------------------------------------
# Call accounting
# --------------------------------------------------------------------------


class CallCounter:
    """Thread-safe counter of outbound LLM requests."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.count = 0

    def record(self) -> int:
        with self._lock:
            self.count += 1
            return self.count

    def reset(self) -> None:
        with self._lock:
            self.count = 0


COUNTER = CallCounter()


@contextmanager
def single_call() -> Iterator[CallCounter]:
    """Assert that exactly one LLM request happens inside this block."""
    COUNTER.reset()
    try:
        yield COUNTER
    finally:
        pass
    if COUNTER.count > 1:  # pragma: no cover - guard against future regressions
        raise LLMError(
            f"Single-call constraint violated: {COUNTER.count} LLM requests were made."
        )


# --------------------------------------------------------------------------
# Response type
# --------------------------------------------------------------------------


@dataclass
class LLMResponse:
    text: str
    provider: str
    model: str
    input_tokens: int | None
    output_tokens: int | None
    latency_s: float
    api_calls: int
    stop_reason: str | None = None

    @property
    def truncated(self) -> bool:
        """True when the model ran out of output budget mid-answer.

        Worth surfacing explicitly: a truncated answer loses its trailing
        sections (typically "Gaps and caveats" and "Sources"), which looks
        exactly like the model ignoring the format instructions. Diagnosing that
        as a prompt problem would send you tuning the wrong thing.
        """
        return self.stop_reason in {"max_tokens", "length"}

    def to_dict(self) -> dict[str, object]:
        return {
            "provider": self.provider,
            "model": self.model,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "latency_s": round(self.latency_s, 2),
            "api_calls": self.api_calls,
            "stop_reason": self.stop_reason,
            "truncated": self.truncated,
        }


class LLMClient(Protocol):
    provider: str
    model: str

    def complete(
        self, system: str, user: str, max_tokens: int, temperature: float | None,
        model: str | None = None,
    ) -> LLMResponse:
        ...


# --------------------------------------------------------------------------
# Backends
# --------------------------------------------------------------------------


class AnthropicClient:
    provider = "anthropic"

    def __init__(self, api_key: str, model: str) -> None:
        try:
            from anthropic import Anthropic
        except ImportError as exc:  # pragma: no cover
            raise LLMError("anthropic package not installed") from exc
        self._client = Anthropic(api_key=api_key)
        self.model = model

    def complete(
        self, system: str, user: str, max_tokens: int = 4096, temperature: float | None = None,
        model: str | None = None,
    ) -> LLMResponse:
        t0 = time.perf_counter()
        COUNTER.record()
        use_model = model or self.model
        kwargs: dict[str, object] = {
            "model": use_model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": user}],
        }
        # Newer models reject `temperature` outright ("deprecated for this
        # model"), so it is only sent when explicitly requested.
        if temperature is not None:
            kwargs["temperature"] = temperature
        try:
            resp = self._client.messages.create(**kwargs)
        except Exception as exc:
            raise LLMError(f"Anthropic request failed: {exc}") from exc

        text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
        return LLMResponse(
            text=text,
            provider=self.provider,
            model=use_model,
            input_tokens=getattr(resp.usage, "input_tokens", None),
            output_tokens=getattr(resp.usage, "output_tokens", None),
            latency_s=time.perf_counter() - t0,
            api_calls=COUNTER.count,
            stop_reason=getattr(resp, "stop_reason", None),
        )

    def stream(
        self, system: str, user: str, max_tokens: int = 4096, temperature: float | None = None,
        model: str | None = None,
    ):
        """Stream the single call: yields ('delta', text) chunks, then
        ('final', LLMResponse). Still exactly one API request."""
        t0 = time.perf_counter()
        COUNTER.record()
        use_model = model or self.model
        kwargs: dict[str, object] = {
            "model": use_model, "max_tokens": max_tokens, "system": system,
            "messages": [{"role": "user", "content": user}],
        }
        if temperature is not None:
            kwargs["temperature"] = temperature
        parts: list[str] = []
        try:
            with self._client.messages.stream(**kwargs) as stream:
                for text in stream.text_stream:
                    parts.append(text)
                    yield ("delta", text)
                final = stream.get_final_message()
        except Exception as exc:
            raise LLMError(f"Anthropic stream failed: {exc}") from exc
        yield ("final", LLMResponse(
            text="".join(parts), provider=self.provider, model=use_model,
            input_tokens=getattr(final.usage, "input_tokens", None),
            output_tokens=getattr(final.usage, "output_tokens", None),
            latency_s=time.perf_counter() - t0, api_calls=COUNTER.count,
            stop_reason=getattr(final, "stop_reason", None),
        ))


class OpenAICompatibleClient:
    """Works against Kamiwaza, vLLM, Ollama, OpenAI — anything speaking /v1."""

    provider = "openai_compatible"

    def __init__(self, base_url: str | None, api_key: str, model: str) -> None:
        try:
            from openai import OpenAI
        except ImportError as exc:  # pragma: no cover
            raise LLMError("openai package not installed") from exc
        self._client = OpenAI(base_url=base_url, api_key=api_key or "not-needed")
        self.model = model
        self.base_url = base_url

    def complete(
        self, system: str, user: str, max_tokens: int = 4096, temperature: float | None = None,
        model: str | None = None,
    ) -> LLMResponse:
        t0 = time.perf_counter()
        COUNTER.record()
        use_model = model or self.model
        kwargs: dict[str, object] = {
            "model": use_model,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        if temperature is not None:
            kwargs["temperature"] = temperature
        try:
            resp = self._client.chat.completions.create(**kwargs)
        except Exception as exc:
            raise LLMError(f"OpenAI-compatible request failed: {exc}") from exc

        usage = getattr(resp, "usage", None)
        return LLMResponse(
            text=resp.choices[0].message.content or "",
            provider=self.provider,
            model=use_model,
            input_tokens=getattr(usage, "prompt_tokens", None),
            output_tokens=getattr(usage, "completion_tokens", None),
            latency_s=time.perf_counter() - t0,
            api_calls=COUNTER.count,
            stop_reason=getattr(resp.choices[0], "finish_reason", None),
        )


class EchoClient:
    """Offline stand-in. Renders the prompt instead of calling a provider.

    Lets the retrieval pipeline, the UI and the evaluation harness be exercised
    end-to-end with no API key — useful for development and for demoing the
    retrieval half if a key is unavailable.
    """

    provider = "echo (no API key configured)"
    model = "none"

    def complete(
        self, system: str, user: str, max_tokens: int = 4096, temperature: float | None = None,
        model: str | None = None,
    ) -> LLMResponse:
        COUNTER.record()
        return LLMResponse(
            text=(
                "## Answer\n"
                "_No LLM provider is configured, so this is the assembled prompt "
                "rather than a generated answer._\n\n"
                "Set `LLM_PROVIDER` and the matching API key in `.env` to get a real "
                "answer. Retrieval ran normally — the excerpts below are what would "
                "have been sent.\n\n"
                "## Detail\n\n```\n" + user[:4000] + "\n```\n"
            ),
            provider=self.provider,
            model=self.model,
            input_tokens=(len(system) + len(user)) // 4,
            output_tokens=0,
            latency_s=0.0,
            api_calls=COUNTER.count,
        )


def get_client(settings: Settings) -> LLMClient:
    """Select a backend from configuration."""
    provider = (settings.llm_provider or "").lower().strip()

    if provider == "anthropic":
        if not settings.anthropic_api_key:
            return EchoClient()
        return AnthropicClient(settings.anthropic_api_key, settings.anthropic_model)

    if provider in {"openai_compatible", "openai", "kamiwaza", "vllm", "ollama"}:
        if not settings.openai_model:
            return EchoClient()
        return OpenAICompatibleClient(
            settings.openai_base_url, settings.openai_api_key or "", settings.openai_model
        )

    return EchoClient()
