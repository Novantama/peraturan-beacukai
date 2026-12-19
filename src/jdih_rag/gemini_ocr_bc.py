"""Konversi PDF hasil scan Bea & Cukai ke Markdown terstruktur memakai Gemini API (Interactions API)."""

from __future__ import annotations

import argparse
import base64
import json
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from .config import load_settings
from .embeddings import _is_transient_error
from .ocr_bc import (
    _find_scanned_candidates,
    _load_audit_report,
    _save_audit_report,
    clean_ocr_legal_text,
)
from .parser import (
    _BAB_RE,
    _PAGE_MARKER_RE,
    _PASAL_HEADING_RE,
    clean_text,
    parse_regulation_from_pages,
    sha256_file,
)
from .store import JdihStore

DEFAULT_MODEL = "gemini-4-hydrogen"
MAX_INLINE_BYTES = 15 * 1024 * 1024  # 15 MB

_OUTER_FENCE_RE = re.compile(r"^\s*```(?:markdown|md)?\s*\n(.*?)\n```\s*$", re.DOTALL | re.IGNORECASE)


def _redact(text: str, secret: str) -> str:
    if secret and secret in text:
        return text.replace(secret, "<REDACTED>")
    return text


def _strip_outer_fences(text: str) -> str:
    stripped = (text or "").strip()
    m = _OUTER_FENCE_RE.match(stripped)
    return m.group(1).strip() if m else stripped


def _build_ocr_prompt(start_page: int, end_page: int) -> str:
    return (
        f"Transkripsikan SELURUH isi dokumen hukum pada halaman {start_page} sampai {end_page} "
        "secara verbatim ke dalam format Markdown yang rapi.\n"
        "Aturan wajib:\n"
        f"1. Awali setiap halaman dengan penanda persis: `<!-- Halaman N -->` (ganti N dengan nomor halaman asli dari {start_page} sampai {end_page}).\n"
        "2. Salin setiap kata, angka, nilai Rupiah, persentase, kode HS, tanggal, nomor dokumen, dan tabel secara PERSIS apa adanya. "
        "DILARANG meringkas, memotong, memparafrasekan, atau mengubah kata kunci hukum seperti "
        "'kecuali', 'wajib', 'dapat', 'dilarang', 'paling lama', 'paling sedikit', dan 'dan/atau'.\n"
        "3. Format judul BAB sebagai `## BAB ...`, judul Pasal sebagai `### Pasal ...`, dan tabel sebagai tabel Markdown (GFM).\n"
        "4. Abaikan header/footer berulang seperti nomor halaman dekoratif atau tanda air kosong.\n"
        "5. Keluarkan HANYA hasil transkripsi Markdown tanpa kalimat pengantar, penutup, atau blok kode pembungkus (```)."
    )


def _split_pages_from_markdown(md_chunk: str, start_page: int, end_page: int) -> list[tuple[int, str]]:
    """Pisahkan teks Markdown hasil Gemini berdasarkan penanda <!-- Halaman N -->."""
    cleaned_all = _strip_outer_fences(md_chunk)
    markers = list(_PAGE_MARKER_RE.finditer(cleaned_all))
    if not markers:
        return [(start_page, clean_text(cleaned_all))]

    pages: list[tuple[int, str]] = []
    prefix = cleaned_all[: markers[0].start()].strip()
    for idx, marker in enumerate(markers):
        page_num = int(marker.group(1))
        end = markers[idx + 1].start() if idx + 1 < len(markers) else len(cleaned_all)
        body = cleaned_all[marker.end() : end]
        if idx == 0 and prefix:
            body = f"{prefix}\n{body}"
        pages.append((page_num, clean_text(body)))
    return pages


def _slice_pdf_bytes(pdf_path: Path, page_indices: list[int]) -> bytes:
    """Buat sub-PDF di memori berisi hanya halaman yang dipilih (0-indexed)."""
    import pymupdf

    with pymupdf.open(str(pdf_path)) as src:
        dst = pymupdf.open()
        try:
            for i in page_indices:
                dst.insert_pdf(src, from_page=i, to_page=i)
            return dst.tobytes(deflate=True)
        finally:
            dst.close()


def _group_consecutive(indices: list[int], chunk_size: int) -> list[list[int]]:
    if not indices:
        return []
    groups: list[list[int]] = []
    current: list[int] = []
    for idx in sorted(indices):
        if not current:
            current = [idx]
        elif idx == current[-1] + 1 and len(current) < chunk_size:
            current.append(idx)
        else:
            groups.append(current)
            current = [idx]
    if current:
        groups.append(current)
    return groups


def _call_gemini_for_chunk(
    client: Any,
    model: str,
    chunk_bytes: bytes,
    start_page: int,
    end_page: int,
    api_key: str = "",
    max_retries: int = 3,
) -> tuple[str, int]:
    """Kirim 1 chunk PDF ke Gemini Interactions API dan kembalikan (markdown, total_tokens)."""
    prompt = _build_ocr_prompt(start_page, end_page)
    uploaded_file: Any | None = None
    doc_part: dict[str, Any]

    try:
        if len(chunk_bytes) <= MAX_INLINE_BYTES:
            doc_part = {
                "type": "document",
                "data": base64.b64encode(chunk_bytes).decode("utf-8"),
                "mime_type": "application/pdf",
            }
        else:
            with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
                tmp.write(chunk_bytes)
                tmp_path = Path(tmp.name)
            try:
                uploaded_file = client.files.upload(file=str(tmp_path))
                doc_part = {
                    "type": "document",
                    "uri": uploaded_file.uri,
                    "mime_type": getattr(uploaded_file, "mime_type", "application/pdf") or "application/pdf",
                }
            finally:
                tmp_path.unlink(missing_ok=True)

        last_exc: Exception | None = None
        for attempt in range(max_retries):
            try:
                interaction = client.interactions.create(
                    model=model,
                    input=[doc_part, {"type": "text", "text": prompt}],
                    store=False,
                )
                text = getattr(interaction, "output_text", None) or ""
                usage = getattr(interaction, "usage", None)
                total_tokens = int(getattr(usage, "total_tokens", 0) or 0) if usage else 0
                return text, total_tokens
            except Exception as exc:
                last_exc = exc
                if attempt < max_retries - 1 and _is_transient_error(exc):
                    time.sleep(2.0 * (2**attempt))
                    continue
                raise RuntimeError(_redact(str(exc), api_key)) from None
        raise RuntimeError(_redact(str(last_exc), api_key)) from None
    finally:
        if uploaded_file is not None:
            name = getattr(uploaded_file, "name", None)
            if name:
                try:
                    client.files.delete(name=name)
                except Exception:
                    pass


def _format_gemini_markdown(reg: Any, pages: list[tuple[int, str]], model: str) -> str:
    """Format hasil ekstraksi Gemini API menjadi Markdown terstruktur standar workspace."""
    lines = [
        f"# {reg.jenis_aturan} Nomor {reg.nomor} tentang {reg.tentang}",
        "",
        f"- **Nomor Peraturan:** {reg.nomor}",
        f"- **Rumpun Regulasi:** {reg.rumpun}",
        f"- **Status Regulasi:** {reg.status_berlaku}",
        f"- **Sumber PDF:** `{Path(reg.file_path).name}`",
        f"- **Jumlah Halaman:** {len(pages)}",
        f"- **Metode Ekstraksi:** Gemini API ({model})",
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


def gemini_ocr_pdf_file(
    pdf_path: Path,
    client: Any,
    store: JdihStore,
    docs_dir: Path,
    manifest_override: dict[str, Any] | None = None,
    model: str = DEFAULT_MODEL,
    chunk_pages: int = 10,
    api_key: str = "",
    max_chunk_chars: int = 3500,
) -> dict[str, Any]:
    """Jalankan konversi hybrid (native text bila ada, Gemini API bila scan) untuk 1 PDF."""
    import pymupdf

    pdf_path = Path(pdf_path)
    t0 = time.time()
    page_map: dict[int, str] = {}
    scanned_indices: list[int] = []
    native_pages_count = 0

    with pymupdf.open(str(pdf_path)) as doc:
        total_pages = len(doc)
        for idx in range(total_pages):
            page_num = idx + 1
            native_text = (doc[idx].get_text("text") or "").strip()
            if len(native_text) >= 100:
                page_map[page_num] = clean_ocr_legal_text(native_text)
                native_pages_count += 1
            else:
                scanned_indices.append(idx)

    total_tokens = 0
    chunks_sent = 0
    for group in _group_consecutive(scanned_indices, chunk_size=max(1, chunk_pages)):
        start_page = group[0] + 1
        end_page = group[-1] + 1
        chunk_bytes = _slice_pdf_bytes(pdf_path, group)
        raw_md, tok = _call_gemini_for_chunk(
            client=client,
            model=model,
            chunk_bytes=chunk_bytes,
            start_page=start_page,
            end_page=end_page,
            api_key=api_key,
        )
        total_tokens += tok
        chunks_sent += 1
        parsed_pages = _split_pages_from_markdown(raw_md, start_page=start_page, end_page=end_page)
        for pnum, ptext in parsed_pages:
            page_map[pnum] = ptext

    pages = [(p, page_map[p]) for p in sorted(page_map)]
    override = dict(manifest_override or {})
    audit_note = f"Diekstrak dengan Gemini API ({model}), {len(scanned_indices)} hal scan ({chunks_sent} chunk)."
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
    out_md.write_text(_format_gemini_markdown(reg, pages, model=model), encoding="utf-8")

    chunks = store.upsert_regulation(reg, embedder=None, max_chunk_chars=max_chunk_chars)
    elapsed = time.time() - t0
    return {
        "ok": True,
        "method": f"gemini:{model}",
        "pdf_name": pdf_path.name,
        "doc_id": reg.doc_id,
        "nomor": reg.nomor,
        "tahun": reg.tahun,
        "rumpun": reg.rumpun,
        "total_pages": total_pages,
        "ocr_pages": len(scanned_indices),
        "native_pages": native_pages_count,
        "chunks_sent": chunks_sent,
        "total_tokens": total_tokens,
        "jumlah_pasal": len(reg.articles),
        "jumlah_vektor": chunks,
        "md_path": str(out_md),
        "elapsed_sec": round(elapsed, 2),
    }


def _create_client(api_key: str, use_vertexai: bool = False) -> Any:
    from google import genai

    if use_vertexai:
        return genai.Client(vertexai=True, api_key=api_key)
    return genai.Client(api_key=api_key)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Konversi PDF scan Bea & Cukai ke Markdown memakai Gemini API (Interactions API)."
    )
    parser.add_argument("--model", default=DEFAULT_MODEL, help=f"Model Gemini (default: {DEFAULT_MODEL})")
    parser.add_argument("--chunk-pages", type=int, default=10, help="Jumlah halaman scan per request API (default: 10)")
    parser.add_argument("--tahun-mulai", type=int, default=None, help="Proses scan mulai tahun ini")
    parser.add_argument("--tahun-sampai", type=int, default=None, help="Proses scan sampai tahun ini")
    parser.add_argument("--rumpun", default=None, help="Filter substring rumpun (mis. Cukai)")
    parser.add_argument("--pdf", default=None, help="Proses 1 file PDF atau nomor peraturan tertentu")
    parser.add_argument("--limit", type=int, default=1, help="Batas jumlah PDF yang diproses (default: 1)")
    parser.add_argument("--all", action="store_true", help="Proses seluruh kandidat tanpa batas")
    parser.add_argument("--force", action="store_true", help="Proses ulang PDF yang sudah ada di laporan OCR")
    parser.add_argument("--termasuk-dicabut", action="store_true", help="Ikut sertakan peraturan dicabut")
    args = parser.parse_args(argv)

    settings = load_settings()
    if not settings.gemini_api_key:
        print("[ERR] GEMINI_API_KEY belum diset di .env / environment.", file=sys.stderr)
        return 1

    store = JdihStore(db_path=settings.db_path, chroma_dir=settings.chroma_dir)
    catalog_path = settings.project_root / "data" / "katalog_djbc.json"
    catalog = json.loads(catalog_path.read_text(encoding="utf-8")) if catalog_path.exists() else {}
    report_path = settings.project_root / "data" / "ocr_audit_report.json"
    report = _load_audit_report(report_path)

    candidates: list[tuple[Path, dict[str, Any], int]] = []
    if args.pdf:
        p = Path(args.pdf)
        if not p.exists():
            from .sync_bc import _safe_pdf_filename

            matches = store.find_regulation(args.pdf)
            if not matches:
                print(f"[ERR] Tidak menemukan PDF/peraturan: {args.pdf}", file=sys.stderr)
                return 1
            reg_m = matches[0]
            p = settings.pdf_dir / _safe_pdf_filename(reg_m)
            if not p.exists():
                print(f"[ERR] File PDF lokal tidak ditemukan: {p}", file=sys.stderr)
                return 1
            entry = reg_m
        else:
            entry = {}
        import pymupdf

        with pymupdf.open(str(p)) as doc:
            n_pages = len(doc)
        candidates = [(p, entry, n_pages)]
    else:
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
        if args.rumpun:
            needle = args.rumpun.strip().lower()
            candidates = [c for c in candidates if needle in str(c[1].get("rumpun", "")).lower()]
        if not args.all and args.limit is not None:
            candidates = candidates[: args.limit]

    total_pages = sum(p for _, _, p in candidates)
    print(
        f"[GEMINI-OCR] Model={args.model} | Kandidat={len(candidates)} PDF ({total_pages} hal) | "
        f"chunk_pages={args.chunk_pages}",
        flush=True,
    )
    if not candidates:
        return 0

    client = _create_client(settings.gemini_api_key, use_vertexai=settings.use_vertexai)
    ok = 0
    err = 0
    for idx, (pdf_path, entry, n_pages) in enumerate(candidates, start=1):
        override = (
            {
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
            }
            if entry
            else None
        )
        try:
            res = gemini_ocr_pdf_file(
                pdf_path=pdf_path,
                client=client,
                store=store,
                docs_dir=settings.docs_dir,
                manifest_override=override,
                model=args.model,
                chunk_pages=args.chunk_pages,
                api_key=settings.gemini_api_key,
                max_chunk_chars=settings.max_chunk_chars,
            )
            report[pdf_path.name] = res
            _save_audit_report(report_path, report)
            ok += 1
            print(
                f"  [{idx}/{len(candidates)}] OK {res['nomor']} | {res['total_pages']} hal "
                f"({res['chunks_sent']} chunk) | pasal={res['jumlah_pasal']} | "
                f"tokens={res['total_tokens']} | {res['elapsed_sec']:.1f}s",
                flush=True,
            )
        except Exception as exc:
            err += 1
            print(
                f"  [{idx}/{len(candidates)}] ERR {pdf_path.name}: {_redact(str(exc), settings.gemini_api_key)}",
                file=sys.stderr,
                flush=True,
            )

    print(f"[GEMINI-OCR SELESAI] Berhasil={ok}, Gagal={err}. Laporan audit: {report_path}", flush=True)
    return 0 if err == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
