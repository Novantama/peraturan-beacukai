"""Pengujian pembersihan OCR hukum Indonesia dan alur OCR end-to-end."""

from __future__ import annotations

from pathlib import Path

import pymupdf

from jdih_rag.ocr_bc import clean_ocr_legal_text, ocr_pdf_file
from jdih_rag.store import JdihStore


def test_clean_ocr_legal_text_fixes_typos_and_preserves_numbers() -> None:
    raw = (
        "PERATURAN MENTCERI KEUAN9AN REPUB1IK lNDONESIA\n"
        "N0M0R 12 TAHUN 2024\n"
        "TENTANG KEPABCEANAN DAN CUKAI\n"
        "B4B II\n"
        "Pasa1 15\n"
        "( 1 ) Bea masuk sebesar 15% dan paling sedikit Rp1.500.000 tidak boleh kecuali wajib 0,5%.\n"
        "|\n"
        "-\n"
    )
    cleaned = clean_ocr_legal_text(raw)
    assert "KEUANGAN" in cleaned or "Keuangan" in cleaned or "KEUAN9AN" not in cleaned
    assert "REPUBLIK" in cleaned or "REPUB1IK" not in cleaned
    assert "NOMOR" in cleaned
    assert "BAB II" in cleaned
    assert "Pasal 15" in cleaned
    assert "(1) " in cleaned
    # Pastikan angka, persentase, nominal Rupiah, dan kata kunci hukum TIDAK berubah!
    assert "15%" in cleaned
    assert "0,5%" in cleaned
    assert "Rp1.500.000" in cleaned
    assert "tidak" in cleaned
    assert "kecuali" in cleaned
    assert "wajib" in cleaned
    assert "\n|\n" not in cleaned


def test_ocr_pdf_file_end_to_end(tmp_path: Path) -> None:
    # Buat PDF scan sintetis (gambar tanpa text layer)
    src = pymupdf.open()
    page = src.new_page()
    page.insert_text(
        (50, 80),
        "PERATURAN MENTERI KEUANGAN\nPasal 1\nBarang impor wajib diberitahukan sebesar 10%.",
        fontsize=14,
    )
    w, h = page.rect.width, page.rect.height
    pix = page.get_pixmap(dpi=150)
    img_bytes = pix.tobytes("png")
    src.close()

    scan_pdf = tmp_path / "scan_pmk.pdf"
    dst = pymupdf.open()
    p = dst.new_page(width=w, height=h)
    p.insert_image(p.rect, stream=img_bytes)
    dst.save(str(scan_pdf))
    dst.close()

    class _FakeOCR:
        def __call__(self, _img: bytes):
            return (
                [
                    [[[50, 60], [350, 60], [350, 80], [50, 80]], "PERATURAN MENTCERI KEUAN9AN", 0.92],
                    [[[50, 95], [150, 95], [150, 115], [50, 115]], "Pasa1 1", 0.95],
                    [[[50, 125], [400, 125], [400, 145], [50, 145]], "Barang impor wajib diberitahukan sebesar 10%.", 0.96],
                ],
                None,
            )

    store = JdihStore(db_path=tmp_path / "jdih.db", chroma_dir=tmp_path / "chroma")
    docs_dir = tmp_path / "docs"
    res = ocr_pdf_file(
        pdf_path=scan_pdf,
        ocr_engine=_FakeOCR(),
        store=store,
        docs_dir=docs_dir,
        manifest_override={"nomor": "PMK 99 Tahun 2025", "jenis_aturan": "PMK", "tahun": 2025, "tentang": "Uji OCR"},
        dpi=150,
    )
    assert res["ok"] is True
    assert res["avg_accuracy_pct"] > 90.0
    assert res["ocr_pages"] == 1
    assert Path(res["md_path"]).exists()
    art = store.get_article("PMK 99 Tahun 2025", "1")
    assert art["found"] is True
    assert "10%" in art["full_text"]
    assert "RapidOCR" in art["catatan"]
