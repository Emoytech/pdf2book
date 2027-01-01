"""Configuration and filesystem paths for pdf2book."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
BOOKS_DIR = Path(os.getenv("PDF2BOOK_BOOKS_DIR", ROOT_DIR / "books")).resolve()
DATA_DIR = Path(os.getenv("PDF2BOOK_DATA_DIR", ROOT_DIR / "data")).resolve()
DB_PATH = DATA_DIR / "pdf2book.db"


@dataclass(frozen=True)
class LLMConfig:
    enabled: bool
    base_url: str
    api_key: str
    model: str

    @classmethod
    def from_env(cls) -> "LLMConfig":
        base_url = os.getenv("PDF2BOOK_LLM_BASE_URL", "").strip().rstrip("/")
        api_key = os.getenv("PDF2BOOK_LLM_API_KEY", "").strip()
        model = os.getenv("PDF2BOOK_LLM_MODEL", "").strip()
        enabled = bool(base_url and model)
        return cls(
            enabled=enabled,
            base_url=base_url,
            api_key=api_key,
            model=model,
        )


def ensure_dirs() -> None:
    BOOKS_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
