"""Pengujian fungsi tool FastMCP dan kebersihan stdout server stdio."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from jdih_rag import mcp_server
from jdih_rag.parser import ParsedArticle, ParsedRegulation
from jdih_rag.store import JdihStore


def _setup_mock_server(tmp_path: Path) -> None:
    store = JdihStore(db_path=tmp_path / "jdih.db", chroma_dir=tmp_path / "chroma")
    induk = ParsedRegulation(
        doc_id="PER-7-BC-2021",
        nomor="PER-7/BC/2021",
        jenis_aturan="PER",
        tahun=2021,
        tentang="Tata Laksana Pemasukan dan Pengeluaran Barang TPB",
        rumpun="Dokumen Pabean TPB",
        is_sdsn=False,
        status_berlaku="diubah",
        relasi={
            "mengubah": [],
            "mencabut": [],
            "diubah_oleh": ["PER-30/BC/2024", "PER-21/BC/2025"],
            "dicabut_oleh": [],
        },
        url_sumber="",
        catatan="",
        file_path="per7.md",
        file_hash="h7",
        articles=[
            ParsedArticle(
                article_id="PER-7-BC-2021::Pasal-1",
                doc_id="PER-7-BC-2021",
                bab="BAB I",
                bagian="",
                paragraf="",
                pasal_num="1",
                pasal_label="Pasal 1",
                full_text="BC 2.6.1 adalah dokumen pengeluaran sementara dengan jaminan.",
                page_start=2,
                page_end=2,
                cross_refs=[],
                kode_dokumen=["BC 2.6.1"],
            ),
            ParsedArticle(
                article_id="PER-7-BC-2021::Pasal-12",
                doc_id="PER-7-BC-2021",
                bab="BAB II",
                bagian="",
                paragraf="",
                pasal_num="12",
                pasal_label="Pasal 12",
                full_text="Pengeluaran mesin untuk perbaikan mengacu sebagaimana dimaksud dalam Pasal 1.",
                page_start=15,
                page_end=15,
                cross_refs=["1"],
            ),
        ],
    )
    store.upsert_regulation(induk)
    mcp_server.configure_runtime(store=store, embedder=None)


def test_mcp_tools_end_to_end(tmp_path: Path) -> None:
    _setup_mock_server(tmp_path)

    daftar = mcp_server.daftar_peraturan(rumpun="Dokumen Pabean TPB")
    assert daftar["total"] == 1
    assert daftar["peraturan"][0]["nomor"] == "PER-7/BC/2021"

    rumpun = mcp_server.daftar_rumpun()
    assert rumpun["total_rumpun"] == 1
    assert rumpun["rumpun"][0]["jumlah_per"] == 1

    status = mcp_server.cek_status_peraturan("PER 7 2021")
    assert status["found"] is True
    assert status["status_berlaku"] == "diubah"
    assert "PER-21/BC/2025" in status["relasi"]["diubah_oleh"]

    cari = mcp_server.cari_peraturan(
        "BC 2.6.1 perbaikan mesin",
        jenis="PMK,PER",
        rumpun="Dokumen Pabean",
        kode_dokumen="BC 2.6.1",
    )
    assert cari["total"] >= 1
    assert cari["results"][0]["nomor"] == "PER-7/BC/2021"

    pasal = mcp_server.baca_pasal_utuh("PER-7/BC/2021", "12", ikut_rujukan=True)
    assert pasal["found"] is True
    assert "rujukan_pasal" in pasal
    assert any(r["pasal_num"] == "1" for r in pasal["rujukan_pasal"])

    missing = mcp_server.baca_pasal_utuh("PMK 999/2099", "1")
    assert missing["found"] is False


def test_mcp_server_import_writes_zero_stdout() -> None:
    proc = subprocess.run(
        [sys.executable, "-c", "import jdih_rag.mcp_server"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.stdout == "", f"MCP server tidak boleh menulis ke stdout saat import: {proc.stdout!r}"
