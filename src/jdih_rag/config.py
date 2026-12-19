"""Konfigurasi proyek yang dimuat dari environment dan file .env."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


def _default_project_root() -> Path:
    env_root = os.getenv("JDIH_PROJECT_ROOT", "").strip()
    if env_root:
        return Path(env_root).resolve()
    # src/jdih_rag/config.py -> project root
    return Path(__file__).resolve().parents[2]


def _parse_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    project_root: Path
    pdf_dir: Path
    docs_dir: Path
    manifest_path: Path
    db_path: Path
    chroma_dir: Path
    gemini_api_key: str
    embedding_model: str = "gemini-embedding-001"
    embedding_dim: int = 768
    use_vertexai: bool = False
    max_chunk_chars: int = 3500


def load_settings(project_root: Path | None = None) -> Settings:
    """Memuat konfigurasi dari <project_root>/.env dan environment variables."""
    root = project_root.resolve() if project_root is not None else _default_project_root()
    env_file = root / ".env"
    if env_file.exists():
        load_dotenv(dotenv_path=env_file, override=False)

    data_dir = root / "data"
    raw_dim = os.getenv("GEMINI_EMBEDDING_DIM", "768").strip()
    try:
        embedding_dim = int(raw_dim)
    except ValueError:
        embedding_dim = 768

    raw_max_chars = os.getenv("JDIH_MAX_CHUNK_CHARS", "3500").strip()
    try:
        max_chunk_chars = int(raw_max_chars)
    except ValueError:
        max_chunk_chars = 3500

    return Settings(
        project_root=root,
        pdf_dir=data_dir / "pdfs",
        docs_dir=data_dir / "docs",
        manifest_path=data_dir / "manifest.json",
        db_path=data_dir / "jdih.db",
        chroma_dir=data_dir / "chroma",
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        embedding_model=os.getenv("GEMINI_EMBEDDING_MODEL", "gemini-embedding-001").strip()
        or "gemini-embedding-001",
        embedding_dim=embedding_dim,
        use_vertexai=_parse_bool(os.getenv("GEMINI_USE_VERTEXAI"), default=False),
        max_chunk_chars=max_chunk_chars,
    )
