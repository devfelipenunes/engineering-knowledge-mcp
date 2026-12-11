from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    ollama_url: str
    embedding_model: str
    max_document_chars: int = 1_000_000
    chunk_chars: int = 1_400

    @classmethod
    def from_env(cls) -> Settings:
        data_dir = Path(
            os.environ.get(
                "CPQD_DATA_DIR",
                str(Path.home() / ".local" / "share" / "cpqd-mcp"),
            )
        ).expanduser()
        return cls(
            data_dir=data_dir,
            ollama_url=os.environ.get("CPQD_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/"),
            embedding_model=os.environ.get("CPQD_EMBEDDING_MODEL", "bge-m3:latest"),
        )
