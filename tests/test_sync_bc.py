"""Pengujian parser katalog DJBC (peraturan.beacukai.go.id), dual-tier store, dan fix Mengingat."""

from __future__ import annotations

from pathlib import Path

from jdih_rag.parser import _detect_relations, ParsedArticle, ParsedRegulation
from jdih_rag.store import JdihStore
from jdih_rag.sync_bc import _sanitize_url, parse_detail_html


def test_sanitize_url_handles_newlines_spaces_and_unicode() -> None:
    raw = "https://peraturan.beacukai.go.id/index.html?page=detail/pmk-83-2026/indonesia–kanada test\n.html"
    safe = _sanitize_url(raw)
    assert "\n" not in safe
    assert " " not in safe
    assert "–" not in safe
    assert "%E2%80%93" in safe
    assert "%20" in safe


def test_parse_detail_html_active_and_expired() -> None:
    sample_html = """
    <div id="divContentRegulasi">
      <b>Peraturan Menteri Keuangan Nomor 81 Tahun 2026</b>
      <fieldset>
        <table>
          <tr><td>Jenis</td><td>:</td><td>Peraturan Menteri Keuangan</td></tr>
          <tr><td>Penerbit</td><td>:</td><td>Menteri Keuangan</td></tr>
          <tr><td>Hal Yang Diatur</td><td>:</td><td>Impor</td></tr>
          <tr><td>Mulai Berlaku</td><td>:</td><td>10-Dec-2026 s/d </td></tr>
          <tr><td>Tentang</td><td>:</td><td>Perubahan atas PMK 190/PMK.04/2022 tentang Pengeluaran Barang Impor untuk Dipakai</td></tr>
          <tr><td>Isi Singkat</td><td>:</td><td><p>Ketentuan BC 2.0 dan PIB terbaru.</p></td></tr>
        </table>
      </fieldset>
      <a href="http://repository.beacukai.go.id/peraturan/2026/12/pmk-81-tahun-2026.pdf">Download</a>
    </div>
    """
    entry = parse_detail_html(
        sample_html,
        "https://peraturan.beacukai.go.id/index.html?page=detail/jenis/12/1588/pmk-81-2026.html",
        "PMK",
    )
    assert entry["nomor"] == "PMK 81 Tahun 2026"
    assert entry["jenis_aturan"] == "PMK"
    assert entry["tahun"] == 2026
    assert entry["status_berlaku"] == "berlaku"
    assert "Impor" in entry["rumpun"]
    assert entry["pdf_url"].endswith("pmk-81-tahun-2026.pdf")

    expired_html = sample_html.replace("10-Dec-2026 s/d ", "10-Dec-2020 s/d 31-Dec-2024")
    expired_entry = parse_detail_html(expired_html, "https://peraturan.beacukai.go.id/x", "PMK")
    assert expired_entry["status_berlaku"] == "dicabut"


def test_upsert_catalog_preserves_lengkap_and_marks_needs_download(tmp_path: Path) -> None:
    store = JdihStore(db_path=tmp_path / "jdih.db", chroma_dir=tmp_path / "chroma")
    full_reg = ParsedRegulation(
        doc_id="PMK-131-PMK-04-2018",
        nomor="131/PMK.04/2018",
        jenis_aturan="PMK",
        tahun=2018,
        tentang="Kawasan Berikat",
        rumpun="Kawasan Berikat",
        is_sdsn=False,
        status_berlaku="diubah",
        relasi={"mengubah": [], "mencabut": [], "diubah_oleh": ["65/PMK.04/2021"], "dicabut_oleh": []},
        url_sumber="",
        catatan="",
        file_path="kb.md",
        file_hash="h1",
        articles=[
            ParsedArticle(
                article_id="PMK-131::Pasal-1",
                doc_id="PMK-131-PMK-04-2018",
                bab="BAB I",
                bagian="",
                paragraf="",
                pasal_num="1",
                pasal_label="Pasal 1",
                full_text="Isi lengkap pasal satu.",
                page_start=1,
                page_end=1,
                cross_refs=[],
                kode_dokumen=[],
            )
        ],
    )
    store.upsert_regulation(full_reg)

    # Katalog masuk untuk PMK 131/2018 TIDAK boleh menimpa full-text
    outcome_existing = store.upsert_catalog_entry(
        {
            "nomor": "131/PMK.04/2018",
            "jenis_aturan": "PMK",
            "tahun": 2018,
            "tentang": "Kawasan Berikat",
            "rumpun": "Kawasan Berikat",
            "status_berlaku": "berlaku",
            "url_sumber": "https://peraturan.beacukai.go.id/pmk131",
            "pdf_url": "http://repository.beacukai.go.id/peraturan/2018/pmk131.pdf",
        }
    )
    assert outcome_existing == "enriched"
    st = store.get_status("131/PMK.04/2018")
    assert st["tingkat_indeks"] == "lengkap"
    assert st["pdf_url"].endswith("pmk131.pdf")
    assert st["status_berlaku"] == "diubah"  # tidak tertimpa

    # Katalog masuk untuk peraturan baru (belum ada PDF lokal)
    outcome_new = store.upsert_catalog_entry(
        {
            "nomor": "161/PMK.04/2022",
            "jenis_aturan": "PMK",
            "tahun": 2022,
            "tentang": "Pemberitahuan Barang Kena Cukai yang Selesai Dibuat",
            "rumpun": "Cukai",
            "status_berlaku": "berlaku",
            "isi_singkat": "Mengatur CK-4 untuk BKC selesai dibuat.",
            "url_sumber": "https://peraturan.beacukai.go.id/pmk161",
            "pdf_url": "http://repository.beacukai.go.id/peraturan/2022/pmk161.pdf",
        }
    )
    assert outcome_new == "cataloged"
    art = store.get_article("161/PMK.04/2022", "5")
    assert art["found"] is False
    assert art["needs_download"] is True
    assert art["pdf_url"].endswith("pmk161.pdf")

    # list_rumpun menampilkan breakdown lengkap vs katalog
    rumpuns = {r["rumpun"]: r for r in store.list_rumpun()}
    assert rumpuns["Kawasan Berikat"]["lengkap"] == 1
    assert rumpuns["Kawasan Berikat"]["katalog"] == 0
    assert rumpuns["Cukai"]["katalog"] == 1
    assert rumpuns["Cukai"]["lengkap"] == 0


def test_detect_relations_ignores_mengingat_citations() -> None:
    text = """
    PERATURAN DIREKTUR JENDERAL BEA DAN CUKAI NOMOR PER-21/BC/2025
    TENTANG
    PERUBAHAN KEDUA ATAS PER-7/BC/2021 TENTANG TATA LAKSANA TPB
    Mengingat:
    8. Peraturan Menteri Keuangan Nomor 131/PMK.04/2018 tentang Kawasan Berikat;
    MEMUTUSKAN:
    ### Pasal I
    Beberapa ketentuan dalam Peraturan Direktur Jenderal Bea dan Cukai Nomor PER-7/BC/2021 diubah sebagai berikut:
    """
    rel = _detect_relations(text, "PER-21/BC/2025")
    assert "PER-7/BC/2021" in rel["mengubah"]
    assert "131/PMK.04/2018" not in rel["mengubah"]
