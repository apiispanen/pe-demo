"""RAG over SEC EDGAR filings, answering in a single LLM call."""

__version__ = "0.1.0"

from .answer import AnswerResult, answer_question
from .config import SETTINGS, Settings, load_settings

__all__ = [
    "AnswerResult",
    "answer_question",
    "SETTINGS",
    "Settings",
    "load_settings",
    "__version__",
]
