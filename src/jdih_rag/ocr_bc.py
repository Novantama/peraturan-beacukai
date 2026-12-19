"""OCR lokal (RapidOCR) + koreksi tipografi regulasi Indonesia yang aman & audit akurasi."""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from typing import Any

from .config import load_settings
from .parser import (
    _BAB_RE,
    _PASAL_HEADING_RE,
    clean_text,
    parse_regulation_from_pages,
    sha256_file,
)
from .store import JdihStore

# Koreksi OCR deterministik yang AMAN untuk teks hukum Indonesia.
# ATURAN KERAS: JANGAN PERNAH mengubah angka berdiri sendiri, persentase,
# nilai Rupiah, kode HS, tanggal, atau kata negasi/kewajiban (tidak, kecuali, wajib, dapat, dilarang).
_SAFE_LINE_FIXES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^\s*Pasa[1lI|]\s+"), "Pasal "),
    (re.compile(r"^\s*B[A4]B\s+"), "BAB "),
    (re.compile(r"^\s*Bag[1lI]an\s+"), "Bagian "),
    (re.compile(r"^\s*\(\s*([0-9]+)\s*\)\s*"), r"(\1) "),
]

_SAFE_WORD_FIXES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bMent[ce]ri\b"), "Menteri"),
    (re.compile(r"\bMENT[CE]RI\b"), "MENTERI"),
    (re.compile(r"\bment[ce]ri\b"), "menteri"),
    (re.compile(r"\bKeuan[9q]an\b"), "Keuangan"),
    (re.compile(r"\bKEUAN[9Q]AN\b"), "KEUANGAN"),
    (re.compile(r"\bKeuangau\b"), "Keuangan"),
    (re.compile(r"\bKEUANGAU\b"), "KEUANGAN"),
    (re.compile(r"\bkeuan[9q]an\b"), "keuangan"),
    (re.compile(r"\bkeuangau\b"), "keuangan"),
    (re.compile(r"\bKepab[ce]anan\b"), "Kepabeanan"),
    (re.compile(r"\bKEPAB[CE]ANAN\b"), "KEPABEANAN"),
    (re.compile(r"\bkepab[ce]anan\b"), "kepabeanan"),
    (re.compile(r"\b[Il1]nd[o0]nesia\b"), "Indonesia"),
    (re.compile(r"\b[IL1]ND[O0]NESIA\b"), "INDONESIA"),
    (re.compile(r"\bJend[ce]ral\b"), "Jenderal"),
    (re.compile(r"\bJEND[CE]RAL\b"), "JENDERAL"),
    (re.compile(r"\bjend[ce]ral\b"), "jenderal"),
    (re.compile(r"\bT[ce]ntang\b"), "Tentang"),
    (re.compile(r"\bT[CE]NTANG\b"), "TENTANG"),
    (re.compile(r"\bM[ce]nimbang\b"), "Menimbang"),
    (re.compile(r"\bM[ce]ngingat\b"), "Mengingat"),
    (re.compile(r"\bN[o0]m[o0]r\b"), "Nomor"),
    (re.compile(r"\bN[O0]M[O0]R\b"), "NOMOR"),
    (re.compile(r"\bTahu[nri]\b"), "Tahun"),
    (re.compile(r"\bTAHU[NRI]\b"), "TAHUN"),
    (re.compile(r"\bPera\s+turan\b"), "Peraturan"),
    (re.compile(r"\bpera\s+turan\b"), "peraturan"),
    (re.compile(r"\bRepub[1l]ik\b"), "Republik"),
    (re.compile(r"\bREPUB[1L]IK\b"), "REPUBLIK"),
]

_STRAY_NOISE_RE = re.compile(r"^\s*[|_~•·`'^\".,;:()\[\]{}\-—–=+\s]{1,4}\s*$")


def clean_ocr_legal_text(text: str) -> str:
    """Bersihkan noise scan & typo OCR hukum yang pasti aman tanpa menyentuh angka/norma."""
    if not text:
        return ""
    cleaned = clean_text(text)
    out_lines: list[str] = []
    for raw in cleaned.splitlines():
        line = raw.strip()
        if not line:
            out_lines.append("")
            continue
        # Buang baris sampah tunggal akibat bekas stempel/kotoran scan
        if _STRAY_NOISE_RE.match(line):
            continue
        for pat, repl in _SAFE_LINE_FIXES:
            line = pat.sub(repl, line)
        for pat, repl in _SAFE_WORD_FIXES:
            line = pat.sub(repl, line)
        out_lines.append(line)
    # Rapikan baris kosong berlebih
    result = "\n".join(out_lines)
    result = re.sub(r"\n{3,}", "\n\n", result).strip()
    return result


def _reconstruct_lines(ocr_results: list[Any], y_tol: float = 12.0) -> tuple[str, float, int]:
    """Susun ulang hasil kotak teks RapidOCR menjadi baris sesuai urutan baca kiri-ke-kanan."""
    if not ocr_results:
        return "", 0.0, 0

    items: list[tuple[float, float, str, float]] = []
    scores: list[float] = []
    low_conf_count = 0

    for entry in ocr_results:
        if not entry or len(entry) < 3:
            continue
        box, text, score = entry[0], str(entry[1] or "").strip(), float(entry[2] or 0.0)
        if not text:
            continue
        try:
            ys = [pt[1] for pt in box]
            xs = [pt[0] for pt in box]
            y_mid = sum(ys) / len(ys)
            x_min = min(xs)
        except Exception:
            y_mid = 0.0
            x_min = 0.0
        items.append((y_mid, x_min, text, score))
        scores.append(score)
        if score < 0.85:
            low_conf_count += 1

    if not items:
        return "", 0.0, 0

    items.sort(key=lambda t: (t[0], t[1]))
    grouped: list[list[tuple[float, float, str, float]]] = []
    for item in items:
        if not grouped or abs(item[0] - grouped[-1][0][0]) > y_tol:
            grouped.append([item])
        else:
            grouped[-1].append(item)

    lines: list[str] = []
    for row in grouped:
        row.sort(key=lambda t: t[1])
        lines.append(" ".join(t[2] for t in row))

    avg_conf = sum(scores) / len(scores) if scores else 0.0
    return "\n".join(lines), avg_conf, low_conf_count


def _format_ocr_markdown(
    reg: Any,
    pages: list[tuple[int, str]],
    dpi: int,
    avg_accuracy_pct: float,
    low_conf_pages: list[int],
) -> str:
    """Format hasil OCR menjadi Markdown terstruktur ala analisis-tpb dengan header audit."""
    manual_note = ", ".join(str(p) for p in low_conf_pages) if low_conf_pages else "Tidak ada"
    lines = [
        f"# {reg.jenis_aturan} Nomor {reg.nomor} tentang {reg.tentang}",
        "",
        f"- **Nomor Peraturan:** {reg.nomor}",
        f"- **Rumpun Regulasi:** {reg.rumpun}",
        f"- **Status Regulasi:** {reg.status_berlaku}",
        f"- **Sumber PDF:** `{Path(reg.file_path).name}`",
        f"- **Jumlah Halaman:** {len(pages)}",
        f"- **Metode Ekstraksi:** RapidOCR ({dpi} DPI) + Pembersihan Regulasi",
        f"- **Rata-rata Akurasi OCR:** {avg_accuracy_pct:.1f}%",
        f"- **Halaman Perlu Cek Manual (<85%):** {manual_note}",
        "",
        "---",
    ]
    for page_num, page_text in pages:
        lines.append(f"<!-- Halaman {page_num} -->")
        for raw_line in page_text.splitlines():
            s = raw_line.strip()
            if _BAB_RE.match(s) and len(s) < 120 and not s.startswith("#"):
                lines.append(f"## {s}")
            elif _PASAL_HEADING_RE.match(s) and not s.startswith("#"):
                lines.append(f"### {s}")
            else:
                lines.append(raw_line)
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def _get_ocr_engine() -> Any:
    from rapidocr_onnxruntime import RapidOCR

    return RapidOCR()


def ocr_pdf_file(
    pdf_path: Path,
    ocr_engine: Any,
    store: JdihStore,
    docs_dir: Path,
    manifest_override: dict[str, Any] | None = None,
    dpi: int = 250,
    embedder: Any | None = None,
    max_chunk_chars: int = 3500,
) -> dict[str, Any]:
    """Jalankan OCR (hybrid: native text jika ada, RapidOCR jika scan) untuk 1 PDF."""
    import pymupdf

    pdf_path = Path(pdf_path)
    t0 = time.time()
    pages: list[tuple[int, str]] = []
    page_confs: list[float] = []
    low_conf_pages: list[int] = []
    ocr_pages_count = 0
    native_pages_count = 0

    with pymupdf.open(str(pdf_path)) as doc:
        total_pages = len(doc)
        for idx in range(total_pages):
            page_num = idx + 1
            page = doc[idx]
            native_text = (page.get_text("text") or "").strip()
            if len(native_text) >= 100:
                cleaned = clean_ocr_legal_text(native_text)
                pages.append((page_num, cleaned))
                page_confs.append(1.0)
                native_pages_count += 1
                continue

            # Render grayscale untuk memperjelas huruf & memudarkan stempel tinta basah
            pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
            try:
                img_bytes = pix.tobytes("png")
            finally:
                del pix

            ocr_out, _ = ocr_engine(img_bytes)
            reconstructed, avg_conf, _low_cnt = _reconstruct_lines(ocr_out or [])
            cleaned = clean_ocr_legal_text(reconstructed)
            pages.append((page_num, cleaned))
            page_confs.append(avg_conf)
            ocr_pages_count += 1
            if avg_conf < 0.85:
                low_conf_pages.append(page_num)

    avg_acc_pct = (sum(page_confs) / len(page_confs) * 100.0) if page_confs else 0.0
    override = dict(manifest_override or {})
    manual_str = ", ".join(str(p) for p in low_conf_pages[:20]) if low_conf_pages else "tidak ada"
    audit_note = (
        f"Diekstrak dengan RapidOCR ({dpi} DPI), akurasi rata-rata {avg_acc_pct:.1f}%. "
        f"Halaman perlu cek manual (<85%): {manual_str}."
    )
    existing_note = str(override.get("catatan", "")).strip()
    override["catatan"] = f"{existing_note} | {audit_note}".strip(" |") if existing_note else audit_note

    reg = parse_regulation_from_pages(
        pages=pages,
        file_path=str(pdf_path),
        file_hash=sha256_file(pdf_path),
        manifest_override=override,
    )

    docs_dir.mkdir(parents=True, exist_ok=True)
    out_md = docs_dir / f"{reg.doc_id}.md"
    out_md.write_text(
        _format_ocr_markdown(reg, pages, dpi=dpi, avg_accuracy_pct=avg_acc_pct, low_conf_pages=low_conf_pages),
        encoding="utf-8",
    )

    chunks = store.upsert_regulation(reg, embedder=embedder, max_chunk_chars=max_chunk_chars)
    elapsed = time.time() - t0
    return {
        "ok": True,
        "pdf_name": pdf_path.name,
        "doc_id": reg.doc_id,
        "nomor": reg.nomor,
        "tahun": reg.tahun,
        "rumpun": reg.rumpun,
        "total_pages": total_pages,
        "ocr_pages": ocr_pages_count,
        "native_pages": native_pages_count,
        "jumlah_pasal": len(reg.articles),
        "jumlah_vektor": chunks,
        "avg_accuracy_pct": round(avg_acc_pct, 2),
        "low_conf_pages": low_conf_pages,
        "md_path": str(out_md),
        "elapsed_sec": round(elapsed, 2),
    }


def _load_audit_report(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def _save_audit_report(path: Path, report: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _find_scanned_candidates(
    pdf_dir: Path,
    catalog: dict[str, dict[str, Any]],
    tahun_mulai: int | None = None,
    tahun_sampai: int | None = None,
    done_names: set[str] | None = None,
    store: JdihStore | None = None,
    hanya_berlaku: bool = True,
) -> list[tuple[Path, dict[str, Any], int]]:
    import pymupdf

    from .sync_bc import _safe_pdf_filename

    done_names = done_names or set()
    by_pdf: dict[str, dict[str, Any]] = {}
    for e in catalog.values():
        purl = e.get("pdf_url", "")
        if purl:
            by_pdf[purl.rsplit("/", 1)[-1].lower()] = e
            by_pdf[_safe_pdf_filename(e).lower()] = e

    # Bangun peta status dari store agar PDF dicabut & yang sudah lengkap otomatis dilewati
    skip_pdfs: set[str] = set()
    if store is not None:
        for reg in store.list_regulations():
            is_revoked = reg.get("status_berlaku") == "dicabut"
            is_full = reg.get("tingkat_indeks") == "lengkap"
            if (hanya_berlaku and is_revoked) or is_full:
                fp = reg.get("file_path") or ""
                if fp and not fp.startswith("katalog:"):
                    skip_pdfs.add(Path(fp).name.lower())
                if reg.get("pdf_url"):
                    skip_pdfs.add(_safe_pdf_filename(reg).lower())

    out: list[tuple[Path, dict[str, Any], int]] = []
    for pdf in sorted(pdf_dir.glob("*.pdf")):
        if pdf.name in done_names:
            continue
        if pdf.name.lower() in skip_pdfs:
            continue
        entry = by_pdf.get(pdf.name.lower(), {})
        yr = entry.get("tahun") or 0
        if tahun_mulai is not None and yr < tahun_mulai:
            continue
        if tahun_sampai is not None and yr > tahun_sampai:
            continue
        try:
            with pymupdf.open(str(pdf)) as doc:
                n_pages = len(doc)
                sample_chars = sum(
                    len((doc[i].get_text("text") or "").strip()) for i in range(min(3, n_pages))
                )
                if sample_chars < 80:
                    out.append((pdf, entry, n_pages))
        except Exception:
            continue

    # Prioritaskan peraturan terbaru terlebih dahulu
    out.sort(key=lambda item: (-(item[1].get("tahun") or 0), item[2], item[0].name))
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="OCR lokal (RapidOCR) + koreksi regulasi aman untuk PDF hasil scan Bea & Cukai."
    )
    parser.add_argument("--tahun-mulai", type=int, default=None, help="Proses scan mulai tahun ini")
    parser.add_argument("--tahun-sampai", type=int, default=None, help="Proses scan sampai tahun ini")
    parser.add_argument("--all", action="store_true", help="Proses seluruh PDF scan (terbaru lebih dulu)")
    parser.add_argument("--limit", type=int, default=None, help="Batas jumlah PDF yang diproses")
    parser.add_argument("--dpi", type=int, default=250, help="Resolusi render grayscale PDF (default: 250)")
    parser.add_argument("--force", action="store_true", help="Proses ulang PDF yang sudah ada di laporan OCR")
    parser.add_argument("--termasuk-dicabut", action="store_true", help="Ikut sertakan PDF peraturan berstatus dicabut")
    parser.add_argument("--keyword-only", action="store_true", default=True, help="Indeks ke SQLite FTS5 saja")
    args = parser.parse_args(argv)

    settings = load_settings()
    store = JdihStore(db_path=settings.db_path, chroma_dir=settings.chroma_dir)
    catalog_path = settings.project_root / "data" / "katalog_djbc.json"
    catalog = json.loads(catalog_path.read_text(encoding="utf-8")) if catalog_path.exists() else {}
    report_path = settings.project_root / "data" / "ocr_audit_report.json"
    report = _load_audit_report(report_path)
    done_names = set() if args.force else set(report.keys())

    candidates = _find_scanned_candidates(
        pdf_dir=settings.pdf_dir,
        catalog=catalog,
        tahun_mulai=args.tahun_mulai,
        tahun_sampai=args.tahun_sampai,
        done_names=done_names,
        store=store,
        hanya_berlaku=not args.termasuk_dicabut,
    )
    if not args.all and args.limit is not None:
        candidates = candidates[: args.limit]

    total_pages = sum(p for _, _, p in candidates)
    print(f"[OCR] Ditemukan {len(candidates)} PDF scan ({total_pages} halaman) untuk diproses (dpi={args.dpi}).", flush=True)
    if not candidates:
        return 0

    engine = _get_ocr_engine()
    ok = 0
    err = 0
    for idx, (pdf_path, entry, n_pages) in enumerate(candidates, start=1):
        override = {
            "doc_id": entry.get("doc_id"),
            "nomor": entry.get("nomor"),
            "jenis_aturan": entry.get("jenis_aturan"),
            "tahun": entry.get("tahun"),
            "tentang": entry.get("tentang"),
            "rumpun": entry.get("rumpun"),
            "status_berlaku": entry.get("status_berlaku", "berlaku"),
            "url_sumber": entry.get("url_sumber", ""),
            "pdf_url": entry.get("pdf_url", ""),
            "catatan": entry.get("catatan", ""),
        } if entry else None
        try:
            res = ocr_pdf_file(
                pdf_path=pdf_path,
                ocr_engine=engine,
                store=store,
                docs_dir=settings.docs_dir,
                manifest_override=override,
                dpi=args.dpi,
                embedder=None,
                max_chunk_chars=settings.max_chunk_chars,
            )
            report[pdf_path.name] = res
            _save_audit_report(report_path, report)
            ok += 1
            print(
                f"  [{idx}/{len(candidates)}] OK {res['nomor']} | {res['total_pages']} hal | "
                f"akurasi={res['avg_accuracy_pct']:.1f}% | cek_manual={len(res['low_conf_pages'])} hal | "
                f"{res['elapsed_sec']:.1f}s",
                flush=True,
            )
        except Exception as exc:
            err += 1
            print(f"  [{idx}/{len(candidates)}] ERR {pdf_path.name}: {exc}", file=sys.stderr, flush=True)

    print(f"\n[OCR SELESAI] Berhasil={ok}, Gagal={err}. Laporan audit: {report_path}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
