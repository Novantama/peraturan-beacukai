"""Custom MCP Server (FastMCP) untuk RAG Peraturan JDIH Kemenkeu & TPB."""

from __future__ import annotations

import logging
import sys
from typing import Any

# WAJIB: arahkan seluruh log ke stderr agar tidak merusak protokol JSON-RPC stdio
logging.basicConfig(
    level=logging.INFO,
    stream=sys.stderr,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("jdih_rag.mcp_server")

try:
    from mcp.server.mcpserver import MCPServer  # mcp >= 2.0  # noqa: E402
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer  # mcp 1.x fallback  # noqa: E402

from .config import load_settings  # noqa: E402
from .embeddings import GeminiEmbedder  # noqa: E402
from .store import JdihStore  # noqa: E402

mcp = MCPServer("jdih-kemenkeu-rag")

_store: JdihStore | None = None
_embedder: GeminiEmbedder | None = None
_embedder_initialized = False


def _get_store() -> JdihStore:
    global _store
    if _store is None:
        settings = load_settings()
        _store = JdihStore(db_path=settings.db_path, chroma_dir=settings.chroma_dir)
    return _store


def _get_embedder() -> GeminiEmbedder | None:
    global _embedder, _embedder_initialized
    if not _embedder_initialized:
        _embedder_initialized = True
        settings = load_settings()
        if settings.gemini_api_key:
            try:
                _embedder = GeminiEmbedder(
                    api_key=settings.gemini_api_key,
                    model=settings.embedding_model,
                    output_dimensionality=settings.embedding_dim,
                    use_vertexai=settings.use_vertexai,
                )
            except Exception as exc:
                logger.warning("Gagal menginisialisasi GeminiEmbedder: %s", exc)
                _embedder = None
    return _embedder


def configure_runtime(store: JdihStore, embedder: Any | None = None) -> None:
    """Injeksi store/embedder untuk keperluan pengujian."""
    global _store, _embedder, _embedder_initialized
    _store = store
    _embedder = embedder
    _embedder_initialized = True


@mcp.tool()
def cari_peraturan(
    query: str,
    tahun: int | None = None,
    jenis: str | None = None,
    rumpun: str | None = None,
    kode_dokumen: str | None = None,
    hanya_berlaku: bool = False,
    limit: int = 5,
) -> dict[str, Any]:
    """Cari pasal/ketentuan lintas PMK & PER Bea dan Cukai (FTS5 + semantik).

    - `jenis`: mis. "PMK", "PER", atau gabungan dipisah koma "PMK,PER".
    - `kode_dokumen`: filter kode dokumen pabean/cukai (mis. "BC 2.6.1", "CK-5", "PIB", "PEB").
    """
    return _get_store().search_hybrid(
        query=query,
        embedder=_get_embedder(),
        tahun=tahun,
        jenis=jenis,
        rumpun=rumpun,
        kode_dokumen=kode_dokumen,
        hanya_berlaku=hanya_berlaku,
        limit=limit,
    )


@mcp.tool()
def baca_pasal_utuh(
    nomor_peraturan: str,
    nomor_pasal: str,
    ikut_rujukan: bool = False,
) -> dict[str, Any]:
    """Baca teks utuh satu pasal (tanpa terpotong), beserta cek otomatis Lex Posterior & rujukan silang."""
    return _get_store().get_article(
        nomor_peraturan=nomor_peraturan,
        nomor_pasal=nomor_pasal,
        include_refs=ikut_rujukan,
    )


@mcp.tool()
def cek_status_peraturan(nomor_peraturan: str) -> dict[str, Any]:
    """Cek status berlaku, flag SDSN, serta relasi mengubah/mencabut/diubah_oleh/dicabut_oleh."""
    return _get_store().get_status(nomor_peraturan=nomor_peraturan)


@mcp.tool()
def daftar_peraturan(
    jenis: str | None = None,
    tahun: int | None = None,
    status: str | None = None,
    rumpun: str | None = None,
) -> dict[str, Any]:
    """Tampilkan daftar seluruh peraturan yang telah terindeks di basis data lokal."""
    items = _get_store().list_regulations(
        jenis=jenis,
        tahun=tahun,
        status=status,
        rumpun=rumpun,
    )
    return {
        "total": len(items),
        "peraturan": items,
    }


@mcp.tool()
def daftar_rumpun() -> dict[str, Any]:
    """Tampilkan ringkasan cakupan seluruh rumpun PMK & PER Bea dan Cukai (katalog + full-text)."""
    groups = _get_store().list_rumpun()
    return {
        "total_rumpun": len(groups),
        "rumpun": groups,
    }


@mcp.tool()
def unduh_dan_indeks_peraturan(nomor_peraturan: str) -> dict[str, Any]:
    """Unduh PDF resmi dari repository.beacukai.go.id untuk peraturan katalog, lalu indeks penuh Pasal/Ayat-nya."""
    import json

    from .sync_bc import download_and_index_regulation

    settings = load_settings()
    store = _get_store()
    matches = store.find_regulation(nomor_peraturan)
    entry: dict[str, Any] | None = matches[0] if matches else None

    if entry is None:
        cat_path = settings.project_root / "data" / "katalog_djbc.json"
        if cat_path.exists():
            cat = json.loads(cat_path.read_text(encoding="utf-8"))
            needle = nomor_peraturan.strip().upper().replace(" ", "")
            for item in cat.values():
                if needle in str(item.get("nomor", "")).upper().replace(" ", ""):
                    entry = item
                    break

    if entry is None:
        return {
            "ok": False,
            "message": f"Peraturan '{nomor_peraturan}' tidak ditemukan di basis data maupun katalog DJBC lokal.",
        }

    if entry.get("tingkat_indeks") == "lengkap":
        return {
            "ok": True,
            "already_indexed": True,
            "doc_id": entry["doc_id"],
            "nomor": entry["nomor"],
            "rumpun": entry["rumpun"],
            "tingkat_indeks": "lengkap",
            "url_sumber": entry.get("url_sumber", ""),
        }

    return download_and_index_regulation(
        entry=entry,
        store=store,
        pdf_dir=settings.pdf_dir,
        embedder=_get_embedder(),
        export_md=True,
        docs_dir=settings.docs_dir,
        max_chunk_chars=settings.max_chunk_chars,
    )


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
