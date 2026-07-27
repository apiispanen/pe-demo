"""Central configuration, read once from the environment."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

REPO_ROOT = Path(__file__).resolve().parents[2]


def _path(env_key: str, default: str) -> Path:
    raw = os.getenv(env_key) or default
    p = Path(raw).expanduser()
    return p if p.is_absolute() else (REPO_ROOT / p).resolve()


@dataclass(frozen=True)
class Settings:
    # --- corpus / index ---
    corpus_dir: Path
    index_dir: Path
    embedding_model: str

    # --- retrieval arm ---
    retrieval_url: str | None
    retrieval_token: str | None

    # --- llm ---
    llm_provider: str
    anthropic_api_key: str | None
    anthropic_model: str
    openai_base_url: str | None
    openai_api_key: str | None
    openai_model: str | None

    @property
    def retrieval_is_remote(self) -> bool:
        return bool(self.retrieval_url)


def load_settings() -> Settings:
    return Settings(
        corpus_dir=_path("CORPUS_DIR", "./data/edgar_corpus"),
        index_dir=_path("INDEX_DIR", "./data/index"),
        embedding_model=os.getenv("EMBEDDING_MODEL", "BAAI/bge-small-en-v1.5"),
        retrieval_url=(os.getenv("RETRIEVAL_URL") or "").strip().rstrip("/") or None,
        retrieval_token=(os.getenv("RETRIEVAL_TOKEN") or "").strip() or None,
        llm_provider=os.getenv("LLM_PROVIDER", "anthropic").strip(),
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY") or None,
        anthropic_model=os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5"),
        openai_base_url=os.getenv("OPENAI_BASE_URL") or None,
        openai_api_key=os.getenv("OPENAI_API_KEY") or None,
        openai_model=os.getenv("OPENAI_MODEL") or None,
    )


SETTINGS = load_settings()
