"""CLI pengindeksan PDF dan Markdown peraturan ke SQLite FTS5 + ChromaDB."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .config import load_settings
from .embeddings import GeminiEmbedder
from .parser import (
    export_regulation_to_markdown,
    extract_pdf_pages,
    parse_document,
    parse_regulation_from_pages,
    sha256_file,
)
from .store import JdihStore


def load_manifest(manifest_path: Path) -> dict[str, dict[str, Any]]:
    if not manifest_path.exists():
        return {}
    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Format manifest tidak valid di {manifest_path}: harus berupa JSON object.")
    return raw


def _find_override(manifest: dict[str, dict[str, Any]], file_path: Path, doc_id: str | None = None) -> dict[str, Any] | None:
    if file_path.name in manifest:
        return manifest[file_path.name]
    if file_path.stem in manifest:
        return manifest[file_path.stem]
    if doc_id and doc_id in manifest:
        return manifest[doc_id]
    return None


def collect_documents(docs_dir: Path, pdf_dir: Path) -> list[Path]:
    files: list[Path] = []
    if docs_dir.exists():
        files.extend(sorted(p for p in docs_dir.glob("*.md") if p.is_file()))
    if pdf_dir.exists():
        files.extend(sorted(p for p in pdf_dir.glob("*.pdf") if p.is_file()))
    return files


def run_ingest(
    docs_dir: Path | None = None,
    pdf_dir: Path | None = None,
    manifest_path: Path | None = None,
    force: bool = False,
    keyword_only: bool = False,
    export_md: bool = False,
    hanya_pmk_per: bool = False,
) -> dict[str, int]:
    settings = load_settings()
    target_docs = docs_dir or settings.docs_dir
    target_pdfs = pdf_dir or settings.pdf_dir
    target_manifest = manifest_path or settings.manifest_path

    manifest = load_manifest(target_manifest)
    store = JdihStore(db_path=settings.db_path, chroma_dir=settings.chroma_dir)

    embedder: GeminiEmbedder | None = None
    if not keyword_only:
        if settings.gemini_api_key:
            embedder = GeminiEmbedder(
                api_key=settings.gemini_api_key,
                model=settings.embedding_model,
                output_dimensionality=settings.embedding_dim,
                use_vertexai=settings.use_vertexai,
            )
            print(f"[INFO] Mode hybrid aktif: SQLite FTS5 + ChromaDB ({settings.embedding_model}, dim={settings.embedding_dim})")
        else:
            print(
                "[PERINGATAN] GEMINI_API_KEY belum diset di .env. "
                "Melanjutkan dalam mode keyword-only (SQLite FTS5). "
                "Isi GEMINI_API_KEY lalu jalankan ulang dengan --force untuk mengisi ChromaDB."
            )
    else:
        print("[INFO] Mode keyword-only aktif (SQLite FTS5 saja).")

    files = collect_documents(target_docs, target_pdfs)
    if not files:
        print(f"[INFO] Tidak ada file .md di {target_docs} maupun .pdf di {target_pdfs}.")
        return {"total_files": 0, "indexed": 0, "skipped": 0, "articles": 0, "chunks": 0}

    stats = {"total_files": len(files), "indexed": 0, "skipped": 0, "articles": 0, "chunks": 0}
    for path in files:
        override = _find_override(manifest, path)
        if path.suffix.lower() == ".pdf" and export_md:
            pages = extract_pdf_pages(path)
            reg = parse_regulation_from_pages(
                pages=pages,
                file_path=str(path),
                file_hash=sha256_file(path),
                manifest_override=override,
            )
            target_docs.mkdir(parents=True, exist_ok=True)
            out_md = target_docs / f"{path.stem}.md"
            out_md.write_text(export_regulation_to_markdown(reg, pages), encoding="utf-8")
            print(f"  [EXPORT-MD] {path.name} -> {out_md.name}")
        else:
            reg = parse_document(path, manifest_override=override)

        # Jika override menggunakan doc_id dan belum cocok lewat filename
        if override is None:
            override_by_id = _find_override(manifest, path, doc_id=reg.doc_id)
            if override_by_id is not None:
                reg = parse_document(path, manifest_override=override_by_id)

        if hanya_pmk_per and reg.jenis_aturan.upper() not in {"PMK", "PER"}:
            stats["skipped"] += 1
            print(f"  [SKIP-JENIS] {path.name} ({reg.jenis_aturan}) bukan PMK/PER.")
            continue

        old_hash = store.get_file_hash(reg.doc_id)
        needs_embed = embedder is not None and not store.has_embeddings_for_doc(reg.doc_id)
        if not force and old_hash == reg.file_hash and not needs_embed:
            stats["skipped"] += 1
            print(f"  [SKIP] {path.name} ({reg.doc_id}) tidak berubah.")
            continue

        chunk_count = store.upsert_regulation(
            reg,
            embedder=embedder,
            max_chunk_chars=settings.max_chunk_chars,
        )
        stats["indexed"] += 1
        stats["articles"] += len(reg.articles)
        stats["chunks"] += chunk_count
        print(
            f"  [OK] {path.name} -> {reg.doc_id} | {len(reg.articles)} pasal/bagian | "
            f"{chunk_count} vektor | status={reg.status_berlaku}"
        )

    print(
        f"\n[SELESAI] Total file: {stats['total_files']}, "
        f"Diindeks: {stats['indexed']}, Dilewati: {stats['skipped']}, "
        f"Pasal/bagian: {stats['articles']}, Vektor Chroma: {stats['chunks']}."
    )
    return stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Indeks peraturan JDIH Kemenkeu & TPB (.md dan .pdf) ke SQLite FTS5 + ChromaDB."
    )
    parser.add_argument("--docs-dir", type=Path, default=None, help="Folder berisi file .md terstruktur")
    parser.add_argument("--pdf-dir", type=Path, default=None, help="Folder berisi file .pdf JDIH")
    parser.add_argument("--manifest", type=Path, default=None, help="Path file manifest.json")
    parser.add_argument("--force", action="store_true", help="Indeks ulang semua file meski tidak berubah")
    parser.add_argument(
        "--keyword-only",
        action="store_true",
        help="Hanya bangun indeks SQLite FTS5 tanpa memanggil Gemini Embedding API",
    )
    parser.add_argument(
        "--export-md",
        action="store_true",
        help="Ekspor PDF yang diproses ke data/docs/<nama>.md",
    )
    parser.add_argument(
        "--hanya-pmk-per",
        action="store_true",
        help="Hanya indeks dokumen berjenis PMK dan PER Dirjen BC",
    )
    args = parser.parse_args(argv)
    run_ingest(
        docs_dir=args.docs_dir,
        pdf_dir=args.pdf_dir,
        manifest_path=args.manifest,
        force=args.force,
        keyword_only=args.keyword_only,
        export_md=args.export_md,
        hanya_pmk_per=args.hanya_pmk_per,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
