"""CLI pemeliharaan basis data Bea & Cukai: sinkron status, bersihkan dicabut, audit PDF."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

from .config import load_settings
from .store import JdihStore
from .sync_bc import _safe_pdf_filename


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _dir_size_bytes(path: Path, pattern: str = "*") -> int:
    if not path.exists():
        return 0
    return sum(f.stat().st_size for f in path.glob(pattern) if f.is_file())


def audit_storage(store: JdihStore, pdf_dir: Path, docs_dir: Path, catalog_path: Path) -> dict[str, Any]:
    """Audit penggunaan disk data/pdfs/, data/docs/, dan duplikat SHA-256."""
    import pymupdf

    regs = store.list_regulations()
    active_lengkap = [r for r in regs if r["status_berlaku"] != "dicabut" and r.get("tingkat_indeks") == "lengkap"]
    active_katalog = [r for r in regs if r["status_berlaku"] != "dicabut" and r.get("tingkat_indeks") != "lengkap"]
    revoked = [r for r in regs if r["status_berlaku"] == "dicabut"]

    all_pdfs = {p.name: p for p in pdf_dir.glob("*.pdf")} if pdf_dir.exists() else {}
    all_docs = {p.name: p for p in docs_dir.glob("*.md")} if docs_dir.exists() else {}

    used_active_lengkap: set[str] = set()
    used_active_katalog: set[str] = set()
    katalog_scan_pages = 0
    scan_buckets = {
        ">=2022": {"pdfs": 0, "pages": 0, "bytes": 0},
        "2018-2021": {"pdfs": 0, "pages": 0, "bytes": 0},
        "<=2017": {"pdfs": 0, "pages": 0, "bytes": 0},
    }
    katalog_missing_local = 0
    katalog_native_text: list[dict[str, Any]] = []

    for r in active_lengkap:
        fp = r.get("file_path") or ""
        if fp and not fp.startswith("katalog:"):
            name = Path(fp).name
            if name in all_pdfs:
                used_active_lengkap.add(name)
        if r.get("pdf_url"):
            safe = _safe_pdf_filename(r)
            if safe in all_pdfs:
                used_active_lengkap.add(safe)

    for r in active_katalog:
        if not r.get("pdf_url"):
            continue
        safe = _safe_pdf_filename(r)
        if safe not in all_pdfs:
            katalog_missing_local += 1
            continue
        used_active_katalog.add(safe)
        p = all_pdfs[safe]
        sz = p.stat().st_size
        yr = r.get("tahun") or 0
        bucket = ">=2022" if yr >= 2022 else ("2018-2021" if yr >= 2018 else "<=2017")
        try:
            with pymupdf.open(str(p)) as doc:
                n_pages = len(doc)
                sample_chars = sum(len((doc[i].get_text("text") or "").strip()) for i in range(min(3, n_pages)))
        except Exception:
            n_pages = 0
            sample_chars = 0
        katalog_scan_pages += n_pages
        scan_buckets[bucket]["pdfs"] += 1
        scan_buckets[bucket]["pages"] += n_pages
        scan_buckets[bucket]["bytes"] += sz
        if sample_chars >= 120:
            katalog_native_text.append({"nomor": r["nomor"], "tahun": yr, "pages": n_pages, "sample_chars": sample_chars})

    # Cek kolisi dari katalog_djbc.json
    cat_pdf_names: set[str] = set()
    if catalog_path.exists():
        cat = json.loads(catalog_path.read_text(encoding="utf-8"))
        for entry in cat.values():
            if entry.get("pdf_url"):
                cat_pdf_names.add(_safe_pdf_filename(entry))

    used_all = used_active_lengkap | used_active_katalog
    unreferenced = {k: v for k, v in all_pdfs.items() if k not in used_all}
    collision_pdfs = {k: v for k, v in unreferenced.items() if k in cat_pdf_names}
    true_orphan_pdfs = {k: v for k, v in unreferenced.items() if k not in cat_pdf_names}

    # Cek duplikat byte-for-byte (SHA-256)
    by_size: dict[int, list[Path]] = defaultdict(list)
    for p in all_pdfs.values():
        by_size[p.stat().st_size].append(p)
    dup_groups: list[list[str]] = []
    for paths in by_size.values():
        if len(paths) < 2:
            continue
        by_hash: dict[str, list[str]] = defaultdict(list)
        for p in paths:
            by_hash[_sha256_file(p)].append(p.name)
        for names in by_hash.values():
            if len(names) > 1:
                dup_groups.append(sorted(names))

    # Cek file .md yatim (bukan milik peraturan aktif lengkap)
    active_md_names = {f"{r['doc_id']}.md" for r in active_lengkap}
    orphan_mds = sorted(name for name in all_docs if name not in active_md_names)

    return {
        "regulations": {
            "total": len(regs),
            "active_lengkap": len(active_lengkap),
            "active_katalog": len(active_katalog),
            "dicabut": len(revoked),
        },
        "disk_mb": {
            "db": round(store.db_path.stat().st_size / 1024 / 1024, 2) if store.db_path.exists() else 0.0,
            "docs": round(_dir_size_bytes(docs_dir, "*.md") / 1024 / 1024, 2),
            "pdfs": round(_dir_size_bytes(pdf_dir, "*.pdf") / 1024 / 1024, 2),
        },
        "pdfs": {
            "total_files": len(all_pdfs),
            "active_lengkap_files": len(used_active_lengkap),
            "active_lengkap_mb": round(sum(all_pdfs[n].stat().st_size for n in used_active_lengkap) / 1024 / 1024, 2),
            "active_katalog_files": len(used_active_katalog),
            "active_katalog_mb": round(sum(all_pdfs[n].stat().st_size for n in used_active_katalog) / 1024 / 1024, 2),
            "active_katalog_pages": katalog_scan_pages,
            "active_katalog_missing_local": katalog_missing_local,
            "active_katalog_native_text": katalog_native_text,
            "scan_buckets": {
                k: {
                    "pdfs": v["pdfs"],
                    "pages": v["pages"],
                    "mb": round(v["bytes"] / 1024 / 1024, 2),
                }
                for k, v in scan_buckets.items()
            },
            "collision_files": len(collision_pdfs),
            "collision_mb": round(sum(p.stat().st_size for p in collision_pdfs.values()) / 1024 / 1024, 2),
            "true_orphan_files": len(true_orphan_pdfs),
            "true_orphan_mb": round(sum(p.stat().st_size for p in true_orphan_pdfs.values()) / 1024 / 1024, 2),
            "duplicate_sha256_groups": len(dup_groups),
        },
        "docs": {
            "total_md": len(all_docs),
            "orphan_md_count": len(orphan_mds),
            "orphan_md_sample": orphan_mds[:20],
        },
    }


def ingest_markdown_docs(
    store: JdihStore,
    doc_ids: list[str],
    docs_dir: Path,
    pdf_dir: Path,
    report_path: Path,
    max_chunk_chars: int = 3500,
) -> dict[str, Any]:
    """Indeks ulang file Markdown di data/docs/<doc_id>.md hasil Antigravity Vision ke SQLite FTS5."""
    from .ocr_bc import _load_audit_report, _save_audit_report
    from .parser import parse_markdown, sha256_file

    report = _load_audit_report(report_path)
    results: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []

    all_regs = {r["doc_id"]: r for r in store.list_regulations()}
    for raw_id in doc_ids:
        doc_id = raw_id.strip()
        md_path = docs_dir / f"{doc_id}.md"
        if not md_path.exists():
            errors.append({"doc_id": doc_id, "error": f"File tidak ditemukan: {md_path}"})
            continue
        existing = all_regs.get(doc_id)
        if existing is None:
            errors.append({"doc_id": doc_id, "error": f"doc_id tidak ditemukan di database: {doc_id}"})
            continue

        note_base = str(existing.get("catatan") or "").strip()
        audit_note = "Diekstrak dengan Antigravity Vision."
        catatan = f"{note_base} | {audit_note}".strip(" |") if audit_note not in note_base else note_base

        override = {
            "doc_id": existing["doc_id"],
            "nomor": existing["nomor"],
            "jenis_aturan": existing["jenis_aturan"],
            "tahun": existing["tahun"],
            "tentang": existing["tentang"],
            "rumpun": existing["rumpun"],
            "status_berlaku": existing["status_berlaku"],
            "url_sumber": existing.get("url_sumber", ""),
            "pdf_url": existing.get("pdf_url", ""),
            "catatan": catatan,
        }
        try:
            reg = parse_markdown(md_path, manifest_override=override)
            reg.tingkat_indeks = "lengkap"
            pdf_name = _safe_pdf_filename(override) if override.get("pdf_url") else ""
            pdf_path = pdf_dir / pdf_name if pdf_name else None
            if pdf_path is not None and pdf_path.exists():
                reg.file_path = str(pdf_path)
                reg.file_hash = sha256_file(pdf_path)

            store.upsert_regulation(reg, embedder=None, max_chunk_chars=max_chunk_chars)
            entry = {
                "ok": True,
                "method": "antigravity-vision",
                "pdf_name": pdf_name,
                "doc_id": reg.doc_id,
                "nomor": reg.nomor,
                "tahun": reg.tahun,
                "rumpun": reg.rumpun,
                "jumlah_pasal": len(reg.articles),
                "md_path": str(md_path),
            }
            if pdf_name:
                report[pdf_name] = entry
            results.append(entry)
        except Exception as exc:
            errors.append({"doc_id": doc_id, "error": str(exc)})

    _save_audit_report(report_path, report)
    return {"ok": len(errors) == 0, "ingested": results, "errors": errors}


def rebuild_database(
    store: JdihStore,
    catalog_path: Path,
    docs_dir: Path,
    pdf_dir: Path,
    max_chunk_chars: int = 3500,
) -> dict[str, Any]:
    """Bangun ulang basis data SQLite FTS5 secara offline dari katalog_djbc.json + data/docs/*.md."""
    import sqlite3

    from .parser import parse_markdown, sha256_file

    catalog_total = 0
    if catalog_path.exists():
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
        for entry in catalog.values():
            store.upsert_catalog_entry(entry)
            catalog_total += 1

    all_regs = {r["doc_id"]: r for r in store.list_regulations()}
    fulltext_indexed = 0
    md_files = sorted(docs_dir.glob("*.md")) if docs_dir.exists() else []

    for md_path in md_files:
        doc_id = md_path.stem
        existing = all_regs.get(doc_id)
        override: dict[str, Any] | None = None
        if existing is not None:
            override = {
                "doc_id": existing["doc_id"],
                "nomor": existing["nomor"],
                "jenis_aturan": existing["jenis_aturan"],
                "tahun": existing["tahun"],
                "tentang": existing["tentang"],
                "rumpun": existing["rumpun"],
                "status_berlaku": existing["status_berlaku"],
                "url_sumber": existing.get("url_sumber", ""),
                "pdf_url": existing.get("pdf_url", ""),
                "catatan": existing.get("catatan", ""),
            }
        reg = parse_markdown(md_path, manifest_override=override)
        reg.tingkat_indeks = "lengkap"
        if override and override.get("pdf_url"):
            pdf_path = pdf_dir / _safe_pdf_filename(override)
            if pdf_path.exists():
                reg.file_path = str(pdf_path)
                reg.file_hash = sha256_file(pdf_path)
        store.upsert_regulation(reg, embedder=None, max_chunk_chars=max_chunk_chars)
        fulltext_indexed += 1

    sync_res = store.sync_relations_and_statuses()
    # Untuk peraturan yang terdeteksi DICABUT penuh, hapus artikel/FTS tapi pertahankan metadata
    pruned_revoked_articles = 0
    with store._connect() as conn:
        for item in sync_res["dicabut"]:
            did = item["doc_id"]
            cnt = conn.execute("SELECT COUNT(*) FROM articles WHERE doc_id = ?", (did,)).fetchone()[0]
            pruned_revoked_articles += int(cnt)
            conn.execute("DELETE FROM articles_fts WHERE doc_id = ?", (did,))
            conn.execute("DELETE FROM articles WHERE doc_id = ?", (did,))
            url_s = all_regs.get(did, {}).get("url_sumber", "")
            conn.execute(
                "UPDATE regulations SET tingkat_indeks = 'katalog', file_path = ?, file_hash = '' WHERE doc_id = ?",
                (f"katalog:{url_s}", did),
            )
        conn.commit()

    vconn = sqlite3.connect(str(store.db_path), isolation_level=None)
    try:
        vconn.execute("VACUUM;")
        vconn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
    finally:
        vconn.close()

    db_mb = round(store.db_path.stat().st_size / 1024 / 1024, 2) if store.db_path.exists() else 0.0
    return {
        "catalog_total": catalog_total,
        "md_files": len(md_files),
        "fulltext_indexed": fulltext_indexed,
        "total_regulations": sync_res["total"],
        "counts": sync_res["counts"],
        "pruned_revoked_articles": pruned_revoked_articles,
        "db_mb": db_mb,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Pemeliharaan basis data regulasi Bea dan Cukai.")
    parser.add_argument("--rebuild-db", action="store_true", help="Bangun ulang data/jdih.db offline dari katalog + data/docs/*.md.")
    parser.add_argument("--sync-status", action="store_true", help="Petakan ulang status berlaku/diubah/dicabut & relasi.")
    parser.add_argument("--prune-revoked", action="store_true", help="Hapus PDF, Markdown, dan pasal peraturan DICABUT.")
    parser.add_argument("--dry-run", action="store_true", help="Simulasi tanpa menghapus file atau mengubah DB.")
    parser.add_argument("--audit-pdfs", action="store_true", help="Audit penggunaan disk data/pdfs/ dan data/docs/.")
    parser.add_argument("--ingest-md", nargs="+", metavar="DOC_ID", help="Indeks file data/docs/<DOC_ID>.md ke database.")
    args = parser.parse_args(argv)

    if not any([args.rebuild_db, args.sync_status, args.prune_revoked, args.audit_pdfs, args.ingest_md]):
        parser.print_help()
        return 1

    settings = load_settings()
    store = JdihStore(db_path=settings.db_path, chroma_dir=settings.chroma_dir)
    catalog_path = settings.project_root / "data" / "katalog_djbc.json"
    report_path = settings.project_root / "data" / "ocr_audit_report.json"

    if args.rebuild_db:
        res = rebuild_database(
            store=store,
            catalog_path=catalog_path,
            docs_dir=settings.docs_dir,
            pdf_dir=settings.pdf_dir,
            max_chunk_chars=settings.max_chunk_chars,
        )
        c = res["counts"]
        print(
            f"[REBUILD-DB] Selesai | katalog={res['catalog_total']}, md={res['fulltext_indexed']}, "
            f"total_db={res['total_regulations']} | berlaku={c['berlaku']}, diubah={c['diubah']}, "
            f"dicabut={c['dicabut']} (artikel_dicabut_dibersihkan={res['pruned_revoked_articles']}) | "
            f"db={res['db_mb']} MB"
        )

    if args.ingest_md:
        res = ingest_markdown_docs(
            store=store,
            doc_ids=args.ingest_md,
            docs_dir=settings.docs_dir,
            pdf_dir=settings.pdf_dir,
            report_path=report_path,
            max_chunk_chars=settings.max_chunk_chars,
        )
        print(f"[INGEST-MD] Berhasil={len(res['ingested'])}, Gagal={len(res['errors'])}")
        for item in res["ingested"]:
            print(f"  - OK {item['doc_id']} ({item['nomor']}) | pasal={item['jumlah_pasal']} | md={item['md_path']}")
        for err in res["errors"]:
            print(f"  - ERR {err['doc_id']}: {err['error']}", file=sys.stderr)
        if res["errors"] and not any([args.sync_status, args.prune_revoked, args.audit_pdfs]):
            return 1

    if args.sync_status:
        res = store.sync_relations_and_statuses()
        print(f"[SYNC STATUS] Total={res['total']} | berlaku={res['counts']['berlaku']}, diubah={res['counts']['diubah']}, dicabut={res['counts']['dicabut']}")
        print(f"\n--- DAFTAR PERATURAN DICABUT ({len(res['dicabut'])}) ---")
        for item in res["dicabut"]:
            print(f"  - {item['nomor']} ({item['jenis_aturan']}, {item['tahun']}, {item['tingkat_indeks']}) <- {', '.join(item['dicabut_oleh'])}")
        print(f"\n--- CONTOH PERATURAN DIUBAH ({len(res['diubah'])}) ---")
        for item in res["diubah"][:15]:
            print(f"  - {item['nomor']} ({item['jenis_aturan']}, {item['tahun']}, {item['tingkat_indeks']}) <- {', '.join(item['diubah_oleh'])}")

    if args.prune_revoked:
        res = store.prune_revoked_documents(
            pdf_dir=settings.pdf_dir,
            docs_dir=settings.docs_dir,
            dry_run=args.dry_run,
        )
        mode = "DRY-RUN" if res["dry_run"] else "APPLIED"
        print(
            f"\n[PRUNE REVOKED ({mode})] dicabut={res['revoked_count']}, "
            f"artikel_dihapus={res['removed_articles']}, "
            f"md_dihapus={res['removed_md_files']} ({res['removed_md_mb']} MB), "
            f"pdf_dihapus={res['removed_pdf_files']} ({res['removed_pdf_mb']} MB), "
            f"shared_skip={len(res['skipped_shared_pdfs'])}, "
            f"db={res['db_size_before_mb']} MB -> {res['db_size_after_mb']} MB"
        )
        if res["skipped_shared_pdfs"]:
            print("  PDF dibagi bersama (tidak dihapus):", res["skipped_shared_pdfs"])

    if args.audit_pdfs:
        report = audit_storage(store, settings.pdf_dir, settings.docs_dir, catalog_path)
        print("\n[AUDIT STORAGE]")
        print(json.dumps(report, ensure_ascii=False, indent=2))

    return 0


if __name__ == "__main__":
    sys.exit(main())
