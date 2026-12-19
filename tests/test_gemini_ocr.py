"""Pengujian modul konversi PDF scan ke Markdown via Gemini API (tanpa panggilan jaringan)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from jdih_rag.gemini_ocr_bc import (
    _redact,
    _split_pages_from_markdown,
    gemini_ocr_pdf_file,
)
from jdih_rag.store import JdihStore


class _FakeInteractions:
    def __init__(self, output_text: str, total_tokens: int = 1234) -> None:
        self.output_text = output_text
        self.total_tokens = total_tokens
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> SimpleNamespace:
        self.calls.append(kwargs)
        return SimpleNamespace(
            output_text=self.output_text,
            usage=SimpleNamespace(total_tokens=self.total_tokens),
        )


class _FakeClient:
    def __init__(self, output_text: str) -> None:
        self.interactions = _FakeInteractions(output_text)


def test_split_pages_from_markdown_markers_and_fences() -> None:
    raw = (
        "```markdown\n"
        "<!-- Halaman 1 -->\n"
        "## BAB I\n"
        "### Pasal 1\n"
        "Isi pasal satu.\n"
        "<!-- Halaman 2 -->\n"
        "### Pasal 2\n"
        "Isi pasal dua.\n"
        "```"
    )
    pages = _split_pages_from_markdown(raw, start_page=1, end_page=2)
    assert [p for p, _ in pages] == [1, 2]
    assert "Isi pasal satu." in pages[0][1]
    assert "Isi pasal dua." in pages[1][1]


def test_split_pages_from_markdown_fallback_without_markers() -> None:
    pages = _split_pages_from_markdown("Teks tanpa marker halaman.", start_page=5, end_page=7)
    assert len(pages) == 1
    assert pages[0][0] == 5
    assert "Teks tanpa marker halaman." in pages[0][1]


def test_redact_hides_api_key() -> None:
    secret = "AIzaSecret12345"
    assert secret not in _redact(f"Error using key {secret}", secret)
    assert "<REDACTED>" in _redact(f"Error using key {secret}", secret)


def test_gemini_ocr_pdf_file_end_to_end(tmp_path: Path) -> None:
    import pymupdf

    pdf_path = tmp_path / "scan_sample.pdf"
    doc = pymupdf.open()
    doc.new_page()
    doc.new_page()
    doc.save(str(pdf_path))
    doc.close()

    fake_md = (
        "<!-- Halaman 1 -->\n"
        "PERATURAN DIREKTUR JENDERAL BEA DAN CUKAI\n"
        "NOMOR PER-15/BC/2020\n"
        "TENTANG CONTOH CUKAI\n"
        "## BAB I\n"
        "### Pasal 1\n"
        "Barang kena cukai wajib dilunasi dengan kode unik zqxv7.\n"
        "<!-- Halaman 2 -->\n"
        "### Pasal 2\n"
        "Ketentuan ini berlaku sejak tanggal ditetapkan.\n"
    )
    fake_client = _FakeClient(fake_md)
    store = JdihStore(db_path=tmp_path / "jdih.db", chroma_dir=tmp_path / "chroma")
    docs_dir = tmp_path / "docs"

    res = gemini_ocr_pdf_file(
        pdf_path=pdf_path,
        client=fake_client,
        store=store,
        docs_dir=docs_dir,
        manifest_override={
            "doc_id": "PER-15-BC-2020",
            "nomor": "PER-15/BC/2020",
            "jenis_aturan": "PER",
            "tahun": 2020,
            "tentang": "Contoh Cukai",
            "rumpun": "Cukai",
            "status_berlaku": "berlaku",
        },
        model="gemini-4-hydrogen",
        chunk_pages=10,
    )

    assert res["ok"] is True
    assert res["ocr_pages"] == 2
    assert res["native_pages"] == 0
    assert res["chunks_sent"] == 1
    assert res["total_tokens"] == 1234

    # Pastikan payload dikirim inline base64 PDF via Interactions API dengan store=False
    assert len(fake_client.interactions.calls) == 1
    call = fake_client.interactions.calls[0]
    assert call["model"] == "gemini-4-hydrogen"
    assert call["store"] is False
    assert call["input"][0]["type"] == "document"
    assert call["input"][0]["mime_type"] == "application/pdf"
    assert call["input"][0]["data"]

    # Pastikan file Markdown tertulis rapi dengan header metode ekstraksi
    md_path = Path(res["md_path"])
    assert md_path.exists()
    md_text = md_path.read_text(encoding="utf-8")
    assert "Metode Ekstraksi:** Gemini API (gemini-4-hydrogen)" in md_text
    assert "<!-- Halaman 1 -->" in md_text
    assert "<!-- Halaman 2 -->" in md_text

    # Pastikan status DB naik menjadi lengkap dan artikel dapat dicari
    st = store.get_status("PER-15/BC/2020")
    assert st["found"] is True
    assert st["tingkat_indeks"] == "lengkap"
    hits = store.search_hybrid("zqxv7")
    assert hits["total"] >= 1
