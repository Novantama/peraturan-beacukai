"""Pengujian JdihStore: FTS5 sanitization, ChromaDB hybrid RRF, Lex Posterior, dan ingest."""

from __future__ import annotations

import json
from pathlib import Path

from jdih_rag.ingest import run_ingest
from jdih_rag.parser import ParsedArticle, ParsedRegulation
from jdih_rag.store import JdihStore, sanitize_fts_query


class _FakeEmbedder:
    """Embedder deterministik untuk menguji alur hybrid ChromaDB tanpa jaringan."""

    def _vec(self, text: str) -> list[float]:
        low = text.lower()
        return [
            1.0 if ("jaminan" in low or "perbaikan" in low or "bc 2.6.1" in low) else 0.05,
            1.0 if ("pembukuan" in low or "keuangan" in low) else 0.05,
            1.0 if ("ekspor" in low or "bea keluar" in low) else 0.05,
            0.1,
        ]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vec(text)


def _sample_regs() -> tuple[ParsedRegulation, ParsedRegulation, ParsedRegulation]:
    induk = ParsedRegulation(
        doc_id="PMK-131-PMK-04-2018",
        nomor="131/PMK.04/2018",
        jenis_aturan="PMK",
        tahun=2018,
        tentang="Kawasan Berikat",
        rumpun="Kawasan Berikat",
        is_sdsn=False,
        status_berlaku="diubah",
        relasi={"mengubah": [], "mencabut": [], "diubah_oleh": ["65/PMK.04/2021"], "dicabut_oleh": []},
        url_sumber="https://jdih.kemenkeu.go.id/pmk-131-2018",
        catatan="",
        file_path="01_induk.md",
        file_hash="hash1",
        articles=[
            ParsedArticle(
                article_id="PMK-131::Pasal-24",
                doc_id="PMK-131-PMK-04-2018",
                bab="BAB VI",
                bagian="",
                paragraf="",
                pasal_num="24",
                pasal_label="Pasal 24",
                full_text="(1) Pengeluaran sementara mesin perbaikan menggunakan jaminan BC 2.6.1 sebagaimana dimaksud dalam Pasal 31.",
                page_start=20,
                page_end=21,
                cross_refs=["31"],
                kode_dokumen=["BC 2.6.1"],
            ),
            ParsedArticle(
                article_id="PMK-131::Pasal-31",
                doc_id="PMK-131-PMK-04-2018",
                bab="BAB VII",
                bagian="",
                paragraf="",
                pasal_num="31",
                pasal_label="Pasal 31",
                full_text="(1) Pengusaha Kawasan Berikat wajib menyelenggarakan pembukuan sesuai standar perpajakan.",
                page_start=30,
                page_end=30,
                cross_refs=[],
            ),
        ],
    )

    perubahan = ParsedRegulation(
        doc_id="PMK-65-PMK-04-2021",
        nomor="65/PMK.04/2021",
        jenis_aturan="PMK",
        tahun=2021,
        tentang="Perubahan atas PMK 131/PMK.04/2018 tentang Kawasan Berikat",
        rumpun="Kawasan Berikat",
        is_sdsn=True,
        status_berlaku="berlaku",
        relasi={"mengubah": ["131/PMK.04/2018"], "mencabut": [], "diubah_oleh": [], "dicabut_oleh": []},
        url_sumber="https://jdih.kemenkeu.go.id/pmk-65-2021",
        catatan="",
        file_path="02_perubahan.md",
        file_hash="hash2",
        articles=[
            ParsedArticle(
                article_id="PMK-65::Pasal-24",
                doc_id="PMK-65-PMK-04-2021",
                bab="BAB VI",
                bagian="",
                paragraf="",
                pasal_num="24",
                pasal_label="Pasal 24",
                full_text="(1) Ketentuan baru pengeluaran sementara perbaikan mesin dengan jaminan BC 2.6.1.",
                page_start=10,
                page_end=11,
                cross_refs=[],
                kode_dokumen=["BC 2.6.1"],
            )
        ],
    )

    dicabut = ParsedRegulation(
        doc_id="PMK-147-PMK-04-2011",
        nomor="147/PMK.04/2011",
        jenis_aturan="PMK",
        tahun=2011,
        tentang="Kawasan Berikat Lama",
        rumpun="Kawasan Berikat",
        is_sdsn=False,
        status_berlaku="dicabut",
        relasi={"mengubah": [], "mencabut": [], "diubah_oleh": [], "dicabut_oleh": ["131/PMK.04/2018"]},
        url_sumber="",
        catatan="",
        file_path="old.md",
        file_hash="hash3",
        articles=[
            ParsedArticle(
                article_id="PMK-147::Pasal-24",
                doc_id="PMK-147-PMK-04-2011",
                bab="BAB VI",
                bagian="",
                paragraf="",
                pasal_num="24",
                pasal_label="Pasal 24",
                full_text="(1) Ketentuan lama perbaikan mesin dan jaminan BC 2.6.1.",
                page_start=5,
                page_end=5,
                cross_refs=[],
            )
        ],
    )
    return induk, perubahan, dicabut


def test_sanitize_fts_query_handles_punctuation() -> None:
    q = sanitize_fts_query("131/PMK.04/2018 Pasal 24 ayat (1) AND OR")
    assert '"131"' in q
    assert '"pmk"' in q
    assert '"24"' in q
    assert '"and"' not in q.lower()
    assert "/" not in q
    assert "(" not in q


def test_hybrid_search_rrf_and_lex_posterior_priority(tmp_path: Path) -> None:
    store = JdihStore(db_path=tmp_path / "jdih.db", chroma_dir=tmp_path / "chroma")
    embedder = _FakeEmbedder()
    induk, perubahan, dicabut = _sample_regs()
    store.upsert_regulation(induk, embedder=embedder)
    store.upsert_regulation(perubahan, embedder=embedder)
    store.upsert_regulation(dicabut, embedder=embedder)

    res = store.search_hybrid(
        "131/PMK.04/2018 perbaikan mesin jaminan BC 2.6.1",
        embedder=embedder,
        jenis="PMK,PER",
        kode_dokumen="BC 2.6.1",
        limit=5,
    )
    assert res["mode"] == "hybrid"
    assert len(res["results"]) >= 2
    top = res["results"][0]
    assert top["nomor"] == "65/PMK.04/2021"
    assert top["status_berlaku"] == "berlaku"
    assert "BC 2.6.1" in top["kode_dokumen"]
    assert "fts5" in top["sources"] and "vector" in top["sources"]

    # Uji list_rumpun
    rumpuns = store.list_rumpun()
    assert len(rumpuns) == 1
    assert rumpuns[0]["rumpun"] == "Kawasan Berikat"
    assert rumpuns[0]["jumlah_pmk"] == 3

    # Tanpa filter kode_dokumen, peraturan dicabut ikut muncul dengan status_warning
    res_all = store.search_hybrid(
        "131/PMK.04/2018 perbaikan mesin jaminan BC 2.6.1",
        embedder=embedder,
        limit=5,
    )
    old_hit = next(r for r in res_all["results"] if r["nomor"] == "147/PMK.04/2011")
    assert old_hit["status_warning"] is not None
    assert "DICABUT" in old_hit["status_warning"]
    assert top["score"] > old_hit["score"]

    # get_article pada induk harus otomatis mendeteksi perubahan_terkait (Lex Posterior)
    art = store.get_article("PMK 131/2018", "24", include_refs=True)
    assert art["found"] is True
    assert art["perubahan_terkait"][0]["nomor_perubahan"] == "65/PMK.04/2021"
    assert "LEX POSTERIOR" in art["lex_posterior_warning"]
    assert any(r["pasal_num"] == "31" for r in art["rujukan_pasal"])


def test_incremental_ingest_skip_and_manifest(tmp_path: Path, monkeypatch) -> None:
    docs_dir = tmp_path / "data" / "docs"
    pdf_dir = tmp_path / "data" / "pdfs"
    docs_dir.mkdir(parents=True)
    pdf_dir.mkdir(parents=True)

    md = docs_dir / "sample.md"
    md.write_text(
        "# PMK 99/PMK.04/2024 tentang Uji Ingest\n\n- **Nomor Peraturan:** 99/PMK.04/2024\n\n---\n<!-- Halaman 1 -->\n### Pasal 1\nIsi pasal satu.",
        encoding="utf-8",
    )
    manifest = tmp_path / "data" / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "sample.md": {
                    "rumpun": "Uji Coba",
                    "is_sdsn": True,
                    "status_berlaku": "berlaku",
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("JDIH_PROJECT_ROOT", str(tmp_path))

    first = run_ingest(docs_dir=docs_dir, pdf_dir=pdf_dir, manifest_path=manifest, keyword_only=True)
    assert first["indexed"] == 1
    assert first["skipped"] == 0

    second = run_ingest(docs_dir=docs_dir, pdf_dir=pdf_dir, manifest_path=manifest, keyword_only=True)
    assert second["indexed"] == 0
    assert second["skipped"] == 1

    store = JdihStore(db_path=tmp_path / "data" / "jdih.db", chroma_dir=tmp_path / "data" / "chroma")
    regs = store.list_regulations(rumpun="Uji Coba")
    assert len(regs) == 1
    assert regs[0]["is_sdsn"] is True
