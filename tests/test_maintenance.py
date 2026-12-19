"""Pengujian deteksi relasi pencabutan/perubahan, pruning dokumen dicabut, dan filter OCR aktif."""

from __future__ import annotations

from pathlib import Path

from jdih_rag.ocr_bc import _find_scanned_candidates
from jdih_rag.parser import ParsedArticle, ParsedRegulation, _detect_relations
from jdih_rag.store import JdihStore


def _make_reg(
    doc_id: str,
    nomor: str,
    jenis: str,
    tahun: int,
    tentang: str,
    text: str,
    file_path: str,
    pdf_url: str = "",
) -> ParsedRegulation:
    return ParsedRegulation(
        doc_id=doc_id,
        nomor=nomor,
        jenis_aturan=jenis,
        tahun=tahun,
        tentang=tentang,
        rumpun="Cukai",
        is_sdsn=False,
        status_berlaku="berlaku",
        relasi={"mengubah": [], "mencabut": [], "diubah_oleh": [], "dicabut_oleh": []},
        url_sumber=f"https://peraturan.beacukai.go.id/{doc_id}",
        pdf_url=pdf_url,
        tingkat_indeks="lengkap",
        catatan="",
        file_path=file_path,
        file_hash="hash-" + doc_id,
        articles=[
            ParsedArticle(
                article_id=f"{doc_id}::Pasal-1",
                doc_id=doc_id,
                bab="BAB I",
                bagian="",
                paragraf="",
                pasal_num="1",
                pasal_label="Pasal 1",
                full_text=text,
                page_start=1,
                page_end=1,
                cross_refs=[],
                kode_dokumen=[],
            )
        ],
    )


def test_detect_relations_handles_long_lampiran() -> None:
    body = (
        "PERATURAN MENTERI KEUANGAN REPUBLIK INDONESIA\n"
        "NOMOR 99 TAHUN 2025\nTENTANG\nCONTOH\n"
        "Pasal 10\n"
        "Pada saat Peraturan Menteri ini mulai berlaku, "
        "Peraturan Menteri Keuangan Nomor 69/PMK.04/2012 tentang Pembebasan "
        "dicabut dan dinyatakan tidak berlaku.\n"
    )
    huge_lampiran = "LAMPIRAN\n" + ("A" * 15000)
    rel = _detect_relations(body + huge_lampiran, "PMK 99 Tahun 2025")
    assert "69/PMK.04/2012" in rel["mencabut"]


def test_sync_relations_guards_and_prune(tmp_path: Path) -> None:
    pdf_dir = tmp_path / "pdfs"
    docs_dir = tmp_path / "docs"
    pdf_dir.mkdir()
    docs_dir.mkdir()

    shared_pdf = pdf_dir / "shared.pdf"
    shared_pdf.write_bytes(b"%PDF-1.4 shared")
    revoked_pdf = pdf_dir / "old_revoked.pdf"
    revoked_pdf.write_bytes(b"%PDF-1.4 old")
    revoked_md = docs_dir / "PER-24-BC-2018.md"
    revoked_md.write_text("# Old", encoding="utf-8")

    store = JdihStore(db_path=tmp_path / "jdih.db", chroma_dir=tmp_path / "chroma")

    # 1. Parent PMK that should ONLY be 'diubah' (title of PMK 68 mentions 'Pencabutan NPPBKC')
    store.upsert_regulation(
        _make_reg(
            "66-PMK-04-2018",
            "66/PMK.04/2018",
            "PMK",
            2018,
            "Tata Cara Pemberian, Pembekuan, dan Pencabutan NPPBKC",
            "Ketentuan NPPBKC induk.",
            str(shared_pdf),
            pdf_url="https://repository.beacukai.go.id/shared.pdf",
        )
    )
    store.upsert_regulation(
        _make_reg(
            "PMK-68-TAHUN-2023",
            "PMK 68 Tahun 2023",
            "PMK",
            2023,
            "Perubahan atas Peraturan Menteri Keuangan Nomor 66/PMK.04/2018 tentang Tata Cara Pemberian, Pembekuan, dan Pencabutan NPPBKC",
            "Beberapa ketentuan diubah.",
            str(shared_pdf),
            pdf_url="https://repository.beacukai.go.id/shared.pdf",
        )
    )

    # 2. Target PMK referenced in a PER revocation clause -> PER must NOT revoke PMK (hierarchy guard)
    store.upsert_regulation(
        _make_reg(
            "160-PMK-04-2018",
            "160/PMK.04/2018",
            "PMK",
            2018,
            "Pembebasan Bea Masuk",
            "Ketentuan KITE.",
            str(shared_pdf),
        )
    )
    store.upsert_regulation(
        _make_reg(
            "PER-08-BC-2022",
            "PER-08/BC/2022",
            "PER",
            2022,
            "Petunjuk Pelaksanaan KITE",
            "Pada saat Peraturan Direktur Jenderal ini mulai berlaku, Peraturan Direktur Jenderal Nomor PER-24/BC/2018 "
            "tentang Pelaksanaan Peraturan Menteri Keuangan Nomor 160/PMK.04/2018 tentang Pembebasan Bea Masuk "
            "dicabut dan dinyatakan tidak berlaku.",
            str(shared_pdf),
        )
    )

    # 3. True full revocation: PER-24/BC/2018 revoked by PER-08/BC/2022
    store.upsert_regulation(
        _make_reg(
            "PER-24-BC-2018",
            "PER-24/BC/2018",
            "PER",
            2018,
            "Aturan Lama Cukai",
            "Isi pasal lama unik xyzzy.",
            str(revoked_pdf),
            pdf_url="https://repository.beacukai.go.id/old_revoked.pdf",
        )
    )

    # 4. Partial revocation: Pasal 5 revoked -> status should be 'diubah', NOT 'dicabut'
    store.upsert_regulation(
        _make_reg(
            "PMK-10-TAHUN-2019",
            "PMK 10 Tahun 2019",
            "PMK",
            2019,
            "Aturan Sebagian",
            "Isi pasal 1 masih berlaku.",
            str(shared_pdf),
        )
    )
    store.upsert_regulation(
        _make_reg(
            "PMK-20-TAHUN-2024",
            "PMK 20 Tahun 2024",
            "PMK",
            2024,
            "Aturan Baru Sebagian",
            "Pada saat Peraturan Menteri ini mulai berlaku, ketentuan Pasal 5 dalam Peraturan Menteri Keuangan Nomor 10 Tahun 2019 "
            "dicabut dan dinyatakan tidak berlaku.",
            str(shared_pdf),
        )
    )

    sync_res = store.sync_relations_and_statuses()
    assert sync_res["counts"]["dicabut"] == 1
    assert store.get_status("66/PMK.04/2018")["status_berlaku"] == "diubah"
    assert store.get_status("160/PMK.04/2018")["status_berlaku"] == "berlaku"
    assert store.get_status("PMK 10 Tahun 2019")["status_berlaku"] == "diubah"
    assert store.get_status("PER-24/BC/2018")["status_berlaku"] == "dicabut"
    assert "PER-08/BC/2022" in store.get_status("PER-24/BC/2018")["relasi"]["dicabut_oleh"]

    # Prune revoked documents
    prune_res = store.prune_revoked_documents(pdf_dir=pdf_dir, docs_dir=docs_dir, dry_run=False)
    assert prune_res["revoked_count"] == 1
    assert prune_res["removed_articles"] == 1
    assert not revoked_pdf.exists()
    assert not revoked_md.exists()
    assert shared_pdf.exists()  # Never deleted!

    # Metadata stays intact for status lookups, while dead articles vanish from search
    st = store.get_status("PER-24/BC/2018")
    assert st["found"] is True
    assert st["status_berlaku"] == "dicabut"
    assert "DICABUT" in (st["warning"] or "")
    search = store.search_hybrid("xyzzy")
    assert search["total"] == 0


def test_ocr_find_candidates_skips_revoked_and_full(tmp_path: Path) -> None:
    import pymupdf

    pdf_dir = tmp_path / "pdfs"
    pdf_dir.mkdir()
    for name in ("revoked.pdf", "active_scan.pdf"):
        doc = pymupdf.open()
        doc.new_page()  # blank scanned-like page (<80 chars)
        doc.save(str(pdf_dir / name))
        doc.close()

    store = JdihStore(db_path=tmp_path / "jdih.db", chroma_dir=tmp_path / "chroma")
    store.upsert_catalog_entry(
        {
            "doc_id": "OLD-1",
            "nomor": "PER-1/BC/2015",
            "jenis_aturan": "PER",
            "tahun": 2015,
            "tentang": "Lama",
            "status_berlaku": "dicabut",
            "pdf_url": "https://repository.beacukai.go.id/revoked.pdf",
        }
    )
    store.upsert_catalog_entry(
        {
            "doc_id": "ACT-1",
            "nomor": "PER-2/BC/2020",
            "jenis_aturan": "PER",
            "tahun": 2020,
            "tentang": "Aktif",
            "status_berlaku": "berlaku",
            "pdf_url": "https://repository.beacukai.go.id/active_scan.pdf",
        }
    )

    cands = _find_scanned_candidates(pdf_dir=pdf_dir, catalog={}, store=store, hanya_berlaku=True)
    names = [p.name for p, _, _ in cands]
    assert names == ["active_scan.pdf"]


def test_rebuild_database_from_catalog_and_markdown(tmp_path: Path) -> None:
    import json

    from jdih_rag.maintenance import rebuild_database

    docs_dir = tmp_path / "docs"
    pdf_dir = tmp_path / "pdfs"
    docs_dir.mkdir()
    pdf_dir.mkdir()

    catalog = {
        "https://peraturan.beacukai.go.id/old": {
            "doc_id": "PER-1-BC-2018",
            "nomor": "PER-1/BC/2018",
            "jenis_aturan": "PER",
            "tahun": 2018,
            "tentang": "Aturan Lama Cukai",
            "rumpun": "Cukai",
            "status_berlaku": "berlaku",
            "url_sumber": "https://peraturan.beacukai.go.id/old",
            "pdf_url": "",
        },
        "https://peraturan.beacukai.go.id/new": {
            "doc_id": "PER-9-BC-2025",
            "nomor": "PER-9/BC/2025",
            "jenis_aturan": "PER",
            "tahun": 2025,
            "tentang": "Aturan Baru Cukai",
            "rumpun": "Cukai",
            "status_berlaku": "berlaku",
            "url_sumber": "https://peraturan.beacukai.go.id/new",
            "pdf_url": "",
        },
    }
    catalog_path = tmp_path / "katalog_djbc.json"
    catalog_path.write_text(json.dumps(catalog), encoding="utf-8")

    (docs_dir / "PER-1-BC-2018.md").write_text(
        "# PER Nomor PER-1/BC/2018 tentang Aturan Lama Cukai\n\n---\n"
        "<!-- Halaman 1 -->\n### Pasal 1\nKetentuan lama unik abcdef99.\n",
        encoding="utf-8",
    )
    (docs_dir / "PER-9-BC-2025.md").write_text(
        "# PER Nomor PER-9/BC/2025 tentang Aturan Baru Cukai\n\n---\n"
        "<!-- Halaman 1 -->\n### Pasal 1\nKetentuan baru aktif qwert88.\n"
        "### Pasal 2\nPada saat Peraturan Direktur Jenderal ini mulai berlaku, "
        "PER-1/BC/2018 dicabut dan dinyatakan tidak berlaku.\n",
        encoding="utf-8",
    )

    store = JdihStore(db_path=tmp_path / "rebuilt.db", chroma_dir=tmp_path / "chroma")
    res = rebuild_database(store=store, catalog_path=catalog_path, docs_dir=docs_dir, pdf_dir=pdf_dir)

    assert res["catalog_total"] == 2
    assert res["fulltext_indexed"] == 2
    assert res["counts"]["berlaku"] == 1
    assert res["counts"]["dicabut"] == 1
    assert res["pruned_revoked_articles"] == 1

    assert store.get_status("PER-1/BC/2018")["status_berlaku"] == "dicabut"
    assert store.get_status("PER-1/BC/2018")["tingkat_indeks"] == "katalog"
    assert store.search_hybrid("abcdef99")["total"] == 0
    assert store.search_hybrid("qwert88")["total"] >= 1

