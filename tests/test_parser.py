"""Pengujian parser PDF (PyMuPDF) dan Markdown terstruktur ala analisis-tpb."""

from __future__ import annotations

from pathlib import Path

import fitz

from jdih_rag.parser import (
    export_regulation_to_markdown,
    extract_pdf_pages,
    parse_markdown,
    parse_pdf,
    split_article_for_embedding,
)


def _create_sample_pmk_pdf(path: Path) -> Path:
    doc = fitz.open()
    page1 = doc.new_page()
    page1.insert_text(
        (50, 50),
        "\n".join(
            [
                "SALINAN",
                "www.jdih.kemenkeu.go.id",
                "PERATURAN MENTERI KEUANGAN REPUBLIK INDONESIA",
                "NOMOR 190/PMK.04/2022",
                "TENTANG",
                "PENGELUARAN BARANG IMPOR UNTUK DIPAKAI",
                "Menimbang",
                "a. bahwa untuk meningkatkan kelancaran arus barang impor perlu mengganti 228/PMK.04/2015;",
                "MEMUTUSKAN:",
                "BAB I",
                "KETENTUAN UMUM",
                "Bagian Kesatu",
                "Pengertian",
                "Pasal 1",
                "Dalam Peraturan Menteri ini yang dimaksud dengan:",
                "1. Kawasan Pabean adalah kawasan dengan batas-batas tertentu.",
                "2. Importir adalah orang perseorangan atau badan hukum.",
                "Pasal 2",
                "(1) Barang impor yang dikeluarkan dari Kawasan Pabean wajib diberitahukan.",
                "(2) Pemberitahuan sebagaimana dimaksud dalam Pasal 1 diajukan kepada Kantor Pabean.",
                "- 1 -",
            ]
        ),
    )

    page2 = doc.new_page()
    page2.insert_text(
        (50, 50),
        "\n".join(
            [
                "https://jdih.kemenkeu.go.id/detail/pmk-190-2022",
                "Pasal 2A",
                "(1) Importir dapat mengajukan perubahan data sebagaimana dimaksud dalam Pasal 2.",
                "(2) Ketentuan ini berlaku bagi Salinan Dalam Satu Naskah (SDSN).",
                "Pasal 3",
                "Pada saat Peraturan Menteri ini mulai berlaku,",
                "Peraturan Menteri Keuangan Nomor 228/PMK.04/2015",
                "dicabut dan dinyatakan tidak berlaku.",
                "- 2 -",
            ]
        ),
    )
    doc.save(str(path))
    doc.close()
    return path


def test_parse_pdf_structure_and_cross_refs(tmp_path: Path) -> None:
    pdf_path = _create_sample_pmk_pdf(tmp_path / "PMK_190_2022_SDSN.pdf")
    reg = parse_pdf(pdf_path)

    assert reg.jenis_aturan == "PMK"
    assert reg.nomor == "190/PMK.04/2022"
    assert reg.tahun == 2022
    assert reg.is_sdsn is True
    assert "jdih.kemenkeu.go.id" in reg.url_sumber
    assert "228/PMK.04/2015" in reg.relasi["mencabut"]

    pasal_nums = [a.pasal_num for a in reg.articles]
    assert "1" in pasal_nums
    assert "2" in pasal_nums
    assert "2A" in pasal_nums
    assert "3" in pasal_nums

    # Pastikan kalimat inline "sebagaimana dimaksud dalam Pasal 1" TIDAK memicu split baru
    pasal_2 = next(a for a in reg.articles if a.pasal_num == "2")
    assert "sebagaimana dimaksud dalam Pasal 1" in pasal_2.full_text
    assert "1" in pasal_2.cross_refs
    assert "2" not in pasal_2.cross_refs
    assert pasal_2.bab.startswith("BAB I")
    assert pasal_2.bagian.startswith("Bagian Kesatu")
    assert "- 1 -" not in pasal_2.full_text

    # Ekspor ke Markdown format analisis-tpb
    md_text = export_regulation_to_markdown(reg, extract_pdf_pages(pdf_path))
    assert "<!-- Halaman 1 -->" in md_text
    assert "## BAB I" in md_text
    assert "### Pasal 2A" in md_text


def test_parse_markdown_analisis_tpb_format(tmp_path: Path) -> None:
    md_file = tmp_path / "07_PER_21_BC_2025_Perubahan.md"
    md_file.write_text(
        "\n".join(
            [
                "# PER-21/BC/2025 tentang Perubahan Kedua atas PER-7/BC/2021",
                "",
                "- **Nomor Peraturan:** PER-21/BC/2025",
                "- **Rumpun Regulasi:** Dokumen Pabean TPB",
                "- **Status Regulasi:** Perubahan atas PER-7/BC/2021",
                "",
                "---",
                "<!-- Halaman 1 -->",
                "### Pasal I",
                "Beberapa ketentuan diubah sebagai berikut:",
                "### Pasal 25B",
                "(1) Ketentuan pengeluaran sementara sebagaimana dimaksud dalam Pasal 25A.",
                "<!-- Halaman 2 -->",
                "### Pasal 25B",
                "(2) Pengulangan nomor pasal untuk uji keunikan article_id.",
            ]
        ),
        encoding="utf-8",
    )

    reg = parse_markdown(md_file)
    assert reg.nomor == "PER-21/BC/2025"
    assert reg.rumpun == "Dokumen Pabean TPB"
    ids = [a.article_id for a in reg.articles]
    assert len(ids) == len(set(ids)), "article_id harus selalu unik"
    assert any(a.pasal_num == "I" for a in reg.articles)
    assert sum(1 for a in reg.articles if a.pasal_num == "25B") == 2


def test_parse_non_pasal_diktum_fallback(tmp_path: Path) -> None:
    pdf_path = tmp_path / "KMK_10_2024.pdf"
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text(
        (50, 50),
        "\n".join(
            [
                "KEPUTUSAN MENTERI KEUANGAN NOMOR 10/KMK.04/2024",
                "MEMUTUSKAN:",
                "KESATU : Menetapkan nilai tukar sebagai dasar pelunasan bea masuk.",
                "KEDUA : Keputusan Menteri ini mulai berlaku pada tanggal ditetapkan.",
            ]
        ),
    )
    doc.save(str(pdf_path))
    doc.close()

    reg = parse_pdf(pdf_path)
    labels = [a.pasal_label for a in reg.articles]
    assert "Diktum KESATU" in labels
    assert "Diktum KEDUA" in labels


def test_split_article_by_ayat(tmp_path: Path) -> None:
    md_file = tmp_path / "long.md"
    ayat_lines = [f"({i}) " + ("ketentuan operasional kawasan berikat " * 25) for i in range(1, 8)]
    md_file.write_text(
        "# PMK 1/PMK.04/2024 tentang Uji\n\n- **Nomor Peraturan:** 1/PMK.04/2024\n\n---\n<!-- Halaman 1 -->\n### Pasal 10\n"
        + "\n".join(ayat_lines),
        encoding="utf-8",
    )
    reg = parse_markdown(md_file)
    art = next(a for a in reg.articles if a.pasal_num == "10")
    chunks = split_article_for_embedding(reg, art, max_chars=1200)
    assert len(chunks) > 2
    assert "1/PMK.04/2024" in chunks[0][1]
    assert all("Pasal 10" in text for _, text in chunks)


def test_parse_post_2023_pmk_and_cukai_rumpun(tmp_path: Path) -> None:
    md_file = tmp_path / "pmk_96_2023.md"
    md_file.write_text(
        "\n".join(
            [
                "<!-- Halaman 1 -->",
                "PERATURAN MENTERI KEUANGAN REPUBLIK INDONESIA",
                "NOMOR 96 TAHUN 2023",
                "TENTANG",
                "KETENTUAN KEPABEANAN, CUKAI, DAN PAJAK ATAS IMPOR DAN EKSPOR BARANG KIRIMAN",
                "Menimbang",
                "a. bahwa perlu mengatur barang kiriman;",
                "MEMUTUSKAN:",
                "### Pasal 1",
                "Dalam Peraturan Menteri ini yang dimaksud dengan PIBK dan CN serta BC 2.0.",
            ]
        ),
        encoding="utf-8",
    )
    reg = parse_markdown(md_file)
    assert reg.jenis_aturan == "PMK"
    assert reg.nomor == "PMK 96 Tahun 2023"
    assert reg.tahun == 2023
    assert reg.rumpun == "Cukai" or "Impor" in reg.rumpun
    p1 = next(a for a in reg.articles if a.pasal_num == "1")
    assert "PIBK" in p1.kode_dokumen
    assert "CN" in p1.kode_dokumen
    assert "BC 2.0" in p1.kode_dokumen


def test_parse_legacy_per_and_cukai_codes(tmp_path: Path) -> None:
    md_file = tmp_path / "p22_cukai.md"
    md_file.write_text(
        "\n".join(
            [
                "<!-- Halaman 1 -->",
                "PERATURAN DIREKTUR JENDERAL BEA DAN CUKAI",
                "NOMOR P-22/BC/2009",
                "TENTANG",
                "TATA LAKSANA PENGELUARAN BARANG KENA CUKAI DAN NPPBKC",
                "### Pasal 5",
                "Pengeluaran BKC wajib menggunakan dokumen CK-5 dan dilaporkan dengan CK-4A.",
            ]
        ),
        encoding="utf-8",
    )
    reg = parse_markdown(md_file)
    assert reg.jenis_aturan == "PER"
    assert reg.nomor == "P-22/BC/2009"
    assert reg.tahun == 2009
    assert reg.rumpun == "Cukai"
    p5 = next(a for a in reg.articles if a.pasal_num == "5")
    assert "CK-5" in p5.kode_dokumen
    assert "CK-4A" in p5.kode_dokumen
