"""Sinkronisasi katalog & pengunduh PDF resmi dari Direktori Peraturan DJBC (peraturan.beacukai.go.id)."""

from __future__ import annotations

import argparse
import concurrent.futures
import html
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from .config import load_settings
from .embeddings import GeminiEmbedder
from .parser import (
    export_regulation_to_markdown,
    extract_pdf_pages,
    infer_rumpun_bc,
    normalize_doc_id,
    parse_pdf,
    parse_regulation_from_pages,
    sha256_file,
)
from .store import JdihStore

BASE_URL = "https://peraturan.beacukai.go.id"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"

JENIS_MAP: dict[str, tuple[str, str]] = {
    "PMK": ("12", "peraturan-menteri-keuangan"),
    "PER": ("13", "peraturan-dirjen-bea-cukai"),
    "KMK": ("27", "keputusan-menteri-keuangan"),
    "KEP": ("24", "keputusan-dirjen-bea-cukai"),
    "SE": ("25", "se-dirjen-bea-cukai"),
    "UU": ("1", "undang-undang"),
    "PP": ("26", "peraturan-pemerintah"),
    "PERPRES": ("2", "peraturan-presiden"),
}

_HAL_TO_RUMPUN: dict[str, str] = {
    "cukai": "Cukai",
    "impor": "Impor, Nilai Pabean & Tarif",
    "ekspor": "Ekspor & Bea Keluar",
    "manifes": "Manifes & Pengangkutan",
    "jaminan": "Registrasi, AEO & Jaminan",
    "registrasi": "Registrasi, AEO & Jaminan",
    "tempat penimbunan berikat": "Dokumen Pabean TPB",
    "kawasan berikat": "Kawasan Berikat",
    "gudang berikat": "Gudang Berikat",
    "pusat logistik berikat": "Pusat Logistik Berikat",
    "kite": "KITE (Kemudahan Impor Tujuan Ekspor)",
    "fasilitas": "Fasilitas Kepabeanan",
    "keberatan": "Pengawasan, Audit & Keberatan",
    "audit": "Pengawasan, Audit & Keberatan",
    "pengawasan": "Pengawasan, Audit & Keberatan",
    "bea masuk": "Impor, Nilai Pabean & Tarif",
    "bea keluar": "Ekspor & Bea Keluar",
    "tarif": "Impor, Nilai Pabean & Tarif",
    "nilai pabean": "Impor, Nilai Pabean & Tarif",
}

_DETAIL_LINK_RE = re.compile(
    r'href=["\'](index\.html\?page=detail/[^"\']+)["\'][^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)
_PAGE_NUM_RE = re.compile(r"jenis/\d+/[^/]+/(\d+)\.html", re.IGNORECASE)
_PDF_URL_RE = re.compile(r'https?://repository\.beacukai\.go\.id/peraturan/[^"\'\s<>]+\.pdf', re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")


def _sanitize_url(url: str) -> str:
    """Bersihkan karakter kontrol (\r/\n) dan percent-encode spasi/Unicode seperti en-dash."""
    cleaned = url.replace("\r", "").replace("\n", "").strip()
    parts = urllib.parse.urlsplit(cleaned)
    path = urllib.parse.quote(parts.path, safe="/:@!$&'()*+,;=-._~%")
    query = urllib.parse.quote(parts.query, safe="=/:@!$&'()*+,;=-._~%?")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, query, parts.fragment))


def _http_get(url: str, timeout: int = 20, retries: int = 2) -> bytes:
    safe_url = _sanitize_url(url)
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(safe_url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except Exception as exc:
            last_exc = exc
            if attempt < retries:
                time.sleep(0.8 * (attempt + 1))
                continue
            break
    raise RuntimeError(f"Gagal mengakses {safe_url}: {last_exc}") from None


def _strip_html(raw: str) -> str:
    txt = _TAG_RE.sub(" ", raw)
    txt = html.unescape(txt).replace("\xa0", " ")
    return re.sub(r"\s+", " ", txt).strip()


def _extract_table_field(detail_html: str, label: str) -> str:
    pat = re.compile(
        rf"<td[^>]*>\s*{re.escape(label)}\s*</td>\s*<td[^>]*>\s*:\s*</td>\s*<td[^>]*>(.*?)</td>",
        re.IGNORECASE | re.DOTALL,
    )
    m = pat.search(detail_html)
    return _strip_html(m.group(1)) if m else ""


def _map_rumpun(hal_yang_diatur: str, tentang: str, nomor: str, isi_singkat: str) -> str:
    hal_low = hal_yang_diatur.lower().strip()
    for key, rumpun in _HAL_TO_RUMPUN.items():
        if key in hal_low:
            # Untuk label umum "Impor"/"Ekspor", izinkan inferensi lebih spesifik untuk KB/PLB/GB/KITE/Cukai
            inferred = infer_rumpun_bc(tentang, nomor, isi_singkat)
            if inferred != "Kepabeanan & Cukai Umum":
                return inferred
            return rumpun
    return infer_rumpun_bc(tentang, nomor, f"{hal_yang_diatur} {isi_singkat}")


def _extract_nomor_and_tahun(title_text: str, detail_url: str, jenis_code: str) -> tuple[str, int | None]:
    # Cek pola PMK lama: 190/PMK.04/2022
    m_pmk_old = re.search(r"\b(\d+/PMK\.\d+/\d{4})\b", title_text, re.IGNORECASE)
    if m_pmk_old:
        num = m_pmk_old.group(1).upper()
        yr = int(re.search(r"(19|20)\d{2}", num).group(0))
        return num, yr

    # Cek pola PER/P/KEP/SE: PER-15/BC/2026 atau P-22/BC/2009
    m_per = re.search(r"\b((?:PER|P|KEP|SE)-\d+[A-Z]?/[A-Z0-9.]+/\d{4})\b", title_text, re.IGNORECASE)
    if m_per:
        num = m_per.group(1).upper()
        yr = int(re.search(r"(19|20)\d{2}", num).group(0))
        return num, yr

    # Cek pola Nomor X Tahun YYYY
    m_tahun = re.search(r"Nomor\s+([A-Za-z0-9./-]+)\s+Tahun\s+((?:19|20)\d{2})", title_text, re.IGNORECASE)
    if m_tahun:
        n = m_tahun.group(1).strip()
        yr = int(m_tahun.group(2))
        if jenis_code == "PMK":
            return f"PMK {n} Tahun {yr}", yr
        return f"{jenis_code} {n} Tahun {yr}", yr

    # Fallback dari slug URL
    m_yr = re.search(r"(19|20)\d{2}", f"{title_text} {detail_url}")
    yr = int(m_yr.group(0)) if m_yr else None
    return title_text.strip() or detail_url.rsplit("/", 1)[-1], yr


def parse_detail_html(detail_html: str, detail_url: str, jenis_code: str) -> dict[str, Any]:
    """Parse halaman detail peraturan.beacukai.go.id menjadi entri katalog terstruktur."""
    content_idx = detail_html.find('id="divContentRegulasi"')
    scoped = detail_html[content_idx:] if content_idx >= 0 else detail_html

    # Ambil judul utama di <b>...</b>
    b_m = re.search(r"<b[^>]*>(.*?)</b>", scoped[:1500], re.IGNORECASE | re.DOTALL)
    header_title = _strip_html(b_m.group(1)) if b_m else ""

    tentang = _extract_table_field(scoped, "Tentang")
    hal = _extract_table_field(scoped, "Hal Yang Diatur")
    mulai_berlaku = _extract_table_field(scoped, "Mulai Berlaku")
    isi_singkat = _extract_table_field(scoped, "Isi Singkat")
    penerbit = _extract_table_field(scoped, "Penerbit")

    nomor, tahun = _extract_nomor_and_tahun(header_title or isi_singkat, detail_url, jenis_code)
    pdf_m = _PDF_URL_RE.search(scoped)
    pdf_url = pdf_m.group(0) if pdf_m else ""

    # Cek tanggal akhir berlaku: "10-Dec-2026 s/d 31-Dec-2026" -> dicabut/berakhir
    status_berlaku = "berlaku"
    if "s/d" in mulai_berlaku.lower():
        after_sd = mulai_berlaku.lower().split("s/d", 1)[1].strip(" :-")
        if after_sd and re.search(r"\d{4}", after_sd):
            status_berlaku = "dicabut"

    rumpun = _map_rumpun(hal, tentang or header_title, nomor, isi_singkat)
    doc_id = normalize_doc_id(nomor, jenis_code, tahun, nomor)

    return {
        "doc_id": doc_id,
        "nomor": nomor,
        "jenis_aturan": jenis_code,
        "tahun": tahun,
        "tentang": tentang or header_title or nomor,
        "hal_yang_diatur": hal,
        "penerbit": penerbit,
        "mulai_berlaku": mulai_berlaku,
        "isi_singkat": isi_singkat,
        "rumpun": rumpun,
        "status_berlaku": status_berlaku,
        "url_sumber": detail_url,
        "pdf_url": pdf_url,
        "relasi": {
            "mengubah": [],
            "mencabut": [],
            "diubah_oleh": [],
            "dicabut_oleh": [],
        },
        "catatan": f"Sumber: Direktori Peraturan DJBC ({hal})." if hal else "Sumber: Direktori Peraturan DJBC.",
    }


def fetch_listing_pages(jenis_code: str, max_pages: int | None = None) -> list[tuple[str, str]]:
    """Ambil seluruh tautan halaman detail untuk 1 jenis peraturan dari peraturan.beacukai.go.id."""
    if jenis_code not in JENIS_MAP:
        raise ValueError(f"Jenis tidak dikenal: {jenis_code}. Pilihan: {sorted(JENIS_MAP)}")
    type_id, slug = JENIS_MAP[jenis_code]

    first_url = f"{BASE_URL}/index.html?page=jenis/{type_id}/{slug}/1.html"
    first_html = _http_get(first_url).decode("utf-8", errors="replace")
    page_nums = [int(n) for n in _PAGE_NUM_RE.findall(first_html)]
    total_pages = max(page_nums) if page_nums else 1
    if max_pages is not None:
        total_pages = min(total_pages, int(max_pages))

    results: list[tuple[str, str]] = []
    seen_urls: set[str] = set()

    def _collect(page_html: str) -> None:
        for rel_href, title_raw in _DETAIL_LINK_RE.findall(page_html):
            full_url = _sanitize_url(f"{BASE_URL}/{rel_href}")
            if full_url not in seen_urls:
                seen_urls.add(full_url)
                results.append((full_url, _strip_html(title_raw)))

    _collect(first_html)
    for page_no in range(2, total_pages + 1):
        url = f"{BASE_URL}/index.html?page=jenis/{type_id}/{slug}/{page_no}.html"
        try:
            page_html = _http_get(url).decode("utf-8", errors="replace")
            _collect(page_html)
        except Exception as exc:
            print(f"  [WARN] Gagal halaman {jenis_code} #{page_no}: {exc}", file=sys.stderr)
    return results


def _load_catalog(path: Path) -> dict[str, dict[str, Any]]:
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def _save_catalog(path: Path, catalog: dict[str, dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(catalog, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def sync_catalog(
    jenis_codes: list[str],
    catalog_path: Path,
    store: JdihStore,
    workers: int = 8,
    max_pages: int | None = None,
) -> tuple[dict[str, dict[str, Any]], dict[str, int]]:
    """Sinkronkan seluruh daftar PMK/PER dari portal DJBC ke katalog JSON + SQLite FTS5."""
    catalog = _load_catalog(catalog_path)
    stats = {"discovered": 0, "fetched": 0, "cataloged": 0, "enriched": 0, "errors": 0}

    to_fetch: list[tuple[str, str, str]] = []
    for jenis in jenis_codes:
        print(f"[SYNC] Mengambil daftar halaman {jenis} dari peraturan.beacukai.go.id...")
        items = fetch_listing_pages(jenis, max_pages=max_pages)
        stats["discovered"] += len(items)
        new_items = [(url, title, jenis) for url, title in items if url not in catalog]
        print(f"  -> {len(items)} peraturan ditemukan ({len(new_items)} baru belum ada di cache).")
        to_fetch.extend(new_items)

    if to_fetch:
        print(f"[SYNC] Mengunduh metadata detail untuk {len(to_fetch)} peraturan (workers={workers})...")

        def _fetch_one(item: tuple[str, str, str]) -> tuple[str, dict[str, Any] | None, str | None]:
            detail_url, _title, jenis = item
            try:
                raw_html = _http_get(detail_url, timeout=20, retries=2).decode("utf-8", errors="replace")
                return detail_url, parse_detail_html(raw_html, detail_url, jenis), None
            except Exception as exc:
                return detail_url, None, str(exc)

        done = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            for detail_url, entry, err in pool.map(_fetch_one, to_fetch):
                done += 1
                if entry is not None:
                    catalog[detail_url] = entry
                    stats["fetched"] += 1
                else:
                    stats["errors"] += 1
                    print(f"  [WARN] {detail_url}: {err}", file=sys.stderr)
                if done % 100 == 0:
                    _save_catalog(catalog_path, catalog)
                    print(f"  -> progres detail: {done}/{len(to_fetch)}")

        _save_catalog(catalog_path, catalog)

    # Indeks semua entri katalog ke SQLite FTS5 (tanpa menimpa yang sudah "lengkap")
    for entry in catalog.values():
        if entry.get("jenis_aturan") not in jenis_codes:
            continue
        outcome = store.upsert_catalog_entry(entry)
        if outcome == "enriched":
            stats["enriched"] += 1
        else:
            stats["cataloged"] += 1

    print(
        f"[SYNC SELESAI] Ditemukan={stats['discovered']}, DetailBaru={stats['fetched']}, "
        f"KatalogDiindeks={stats['cataloged']}, Diperkaya(FullText)={stats['enriched']}, Error={stats['errors']}"
    )
    return catalog, stats


def _safe_pdf_filename(entry: dict[str, Any]) -> str:
    pdf_url = entry.get("pdf_url", "")
    base = urllib.parse.unquote(pdf_url.rsplit("/", 1)[-1]) if pdf_url else f"{entry['doc_id']}.pdf"
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("_")
    if not base.lower().endswith(".pdf"):
        base += ".pdf"
    return base


def _prepare_pdf_and_regulation(
    entry: dict[str, Any],
    pdf_dir: Path,
    export_md: bool = True,
    docs_dir: Path | None = None,
) -> dict[str, Any]:
    """Unduh PDF resmi, ekstrak teks, dan buat file .md (aman dijalankan paralel di thread pool)."""
    pdf_url = str(entry.get("pdf_url", "")).strip()
    if not pdf_url:
        return {"ok": False, "nomor": entry.get("nomor", ""), "error": "URL PDF tidak tersedia."}

    pdf_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = pdf_dir / _safe_pdf_filename(entry)

    if not pdf_path.exists() or pdf_path.stat().st_size < 1000:
        urls_to_try = [pdf_url]
        if pdf_url.startswith("http://"):
            urls_to_try.append("https://" + pdf_url[len("http://") :])
        data: bytes | None = None
        last_err = ""
        for candidate in urls_to_try:
            try:
                blob = _http_get(candidate, timeout=45, retries=2)
                if blob.startswith(b"%PDF"):
                    data = blob
                    pdf_url = candidate
                    break
                last_err = f"Respons bukan PDF valid ({len(blob)} bytes)"
            except Exception as exc:
                last_err = str(exc)
        if data is None:
            return {"ok": False, "nomor": entry.get("nomor", ""), "error": f"Gagal unduh PDF: {last_err}"}
        pdf_path.write_bytes(data)

    override = {
        "doc_id": entry.get("doc_id"),
        "nomor": entry.get("nomor"),
        "jenis_aturan": entry.get("jenis_aturan"),
        "tahun": entry.get("tahun"),
        "tentang": entry.get("tentang"),
        "rumpun": entry.get("rumpun"),
        "status_berlaku": entry.get("status_berlaku", "berlaku"),
        "url_sumber": entry.get("url_sumber", ""),
        "pdf_url": pdf_url,
        "catatan": entry.get("catatan", ""),
    }

    try:
        pages = extract_pdf_pages(pdf_path)
    except Exception as exc:
        return {"ok": False, "nomor": entry.get("nomor", ""), "error": f"Gagal baca PDF: {exc}"}

    total_chars = sum(len(t.strip()) for _, t in pages)
    if total_chars < 100:
        return {
            "ok": False,
            "skipped_scan": True,
            "nomor": entry.get("nomor", ""),
            "error": "PDF scan tanpa text layer (entri katalog dipertahankan).",
        }

    reg = parse_regulation_from_pages(
        pages=pages,
        file_path=str(pdf_path),
        file_hash=sha256_file(pdf_path),
        manifest_override=override,
    )
    if not reg.articles:
        return {
            "ok": False,
            "skipped_scan": True,
            "nomor": entry.get("nomor", ""),
            "error": "Tidak ada teks pasal/halaman yang dapat diekstrak.",
        }

    md_path_str = ""
    if export_md and docs_dir is not None:
        docs_dir.mkdir(parents=True, exist_ok=True)
        out_md = docs_dir / f"{reg.doc_id}.md"
        out_md.write_text(export_regulation_to_markdown(reg, pages), encoding="utf-8")
        md_path_str = str(out_md)

    return {
        "ok": True,
        "reg": reg,
        "pdf_path": str(pdf_path),
        "md_path": md_path_str,
    }


def download_and_index_regulation(
    entry: dict[str, Any],
    store: JdihStore,
    pdf_dir: Path,
    embedder: Any | None = None,
    export_md: bool = True,
    docs_dir: Path | None = None,
    max_chunk_chars: int = 3500,
) -> dict[str, Any]:
    """Unduh PDF resmi dari repository.beacukai.go.id, ekspor .md, dan indeks penuh Pasal/Ayat-nya."""
    prep = _prepare_pdf_and_regulation(
        entry=entry,
        pdf_dir=pdf_dir,
        export_md=export_md,
        docs_dir=docs_dir,
    )
    if not prep.get("ok"):
        return prep

    reg = prep["reg"]
    chunks = store.upsert_regulation(reg, embedder=embedder, max_chunk_chars=max_chunk_chars)
    return {
        "ok": True,
        "doc_id": reg.doc_id,
        "nomor": reg.nomor,
        "rumpun": reg.rumpun,
        "jumlah_pasal": len(reg.articles),
        "jumlah_vektor": chunks,
        "tingkat_indeks": "lengkap",
        "pdf_path": prep["pdf_path"],
        "md_path": prep["md_path"],
        "url_sumber": reg.url_sumber,
        "pdf_url": reg.pdf_url,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Sinkronisasi katalog & unduh PDF resmi seluruh PMK/PER Bea dan Cukai."
    )
    parser.add_argument(
        "--jenis",
        default="ALL",
        help="Jenis dipisah koma (default: ALL = UU,PP,PERPRES,KMK,PMK,PER,KEP,SE)",
    )
    parser.add_argument("--catalog-only", action="store_true", help="Hanya sinkronkan katalog & ringkasan")
    parser.add_argument("--download-pdfs", action="store_true", help="Unduh & indeks PDF full-text")
    parser.add_argument("--hanya-berlaku", action="store_true", help="Hanya unduh peraturan berstatus berlaku")
    parser.add_argument("--tahun-mulai", type=int, default=None, help="Filter tahun minimum saat unduh PDF")
    parser.add_argument("--rumpun", default=None, help="Filter rumpun (substring) saat unduh PDF")
    parser.add_argument("--limit", type=int, default=None, help="Batas maksimum PDF yang diunduh")
    parser.add_argument("--all", action="store_true", help="Unduh semua PDF yang cocok tanpa batas")
    parser.add_argument("--max-pages", type=int, default=None, help="Batas halaman listing per jenis")
    parser.add_argument("--workers", type=int, default=8, help="Jumlah thread sinkronisasi detail")
    parser.add_argument("--pdf-workers", type=int, default=6, help="Jumlah thread paralel unduh & ekstrak PDF")
    parser.add_argument("--keyword-only", action="store_true", help="Lewati Gemini Embedding API")
    parser.add_argument(
        "--export-md",
        action="store_true",
        default=True,
        help="Ekspor PDF yang diunduh ke data/docs/<doc_id>.md (aktif secara default)",
    )
    parser.add_argument(
        "--no-export-md",
        action="store_false",
        dest="export_md",
        help="Nonaktifkan ekspor otomatis PDF ke data/docs/*.md",
    )
    args = parser.parse_args(argv)

    settings = load_settings()
    store = JdihStore(db_path=settings.db_path, chroma_dir=settings.chroma_dir)
    catalog_path = settings.project_root / "data" / "katalog_djbc.json"

    if args.jenis.strip().upper() == "ALL":
        jenis_codes = list(JENIS_MAP.keys())
    else:
        jenis_codes = [j.strip().upper() for j in args.jenis.split(",") if j.strip()]

    catalog, _ = sync_catalog(
        jenis_codes=jenis_codes,
        catalog_path=catalog_path,
        store=store,
        workers=args.workers,
        max_pages=args.max_pages,
    )

    if args.download_pdfs and not args.catalog_only:
        embedder: GeminiEmbedder | None = None
        if not args.keyword_only and settings.gemini_api_key:
            embedder = GeminiEmbedder(
                api_key=settings.gemini_api_key,
                model=settings.embedding_model,
                output_dimensionality=settings.embedding_dim,
                use_vertexai=settings.use_vertexai,
            )

        candidates = [
            e
            for e in catalog.values()
            if e.get("jenis_aturan") in jenis_codes
            and e.get("pdf_url")
            and (not args.hanya_berlaku or e.get("status_berlaku") == "berlaku")
            and (args.tahun_mulai is None or (e.get("tahun") or 0) >= args.tahun_mulai)
            and (not args.rumpun or args.rumpun.lower() in str(e.get("rumpun", "")).lower())
        ]
        # Prioritaskan peraturan terbaru dan yang belum berstatus lengkap (serta memiliki file .md bila export_md aktif)
        already_full = {
            r["nomor"].upper()
            for r in store.list_regulations()
            if r.get("tingkat_indeks") == "lengkap"
            and (not args.export_md or (settings.docs_dir / f"{r['doc_id']}.md").exists())
        }
        candidates = [c for c in candidates if str(c.get("nomor", "")).upper() not in already_full]
        candidates.sort(key=lambda x: (-(x.get("tahun") or 0), x.get("jenis_aturan", ""), x.get("nomor", "")))
        if not args.all and args.limit is not None:
            candidates = candidates[: args.limit]

        print(f"\n[DOWNLOAD] Memproses {len(candidates)} PDF resmi DJBC (pdf_workers={args.pdf_workers}, export_md={args.export_md})...")
        ok_cnt = 0
        scan_cnt = 0
        err_cnt = 0
        total_c = len(candidates)

        def _worker(entry: dict[str, Any]) -> dict[str, Any]:
            return _prepare_pdf_and_regulation(
                entry=entry,
                pdf_dir=settings.pdf_dir,
                export_md=args.export_md,
                docs_dir=settings.docs_dir,
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.pdf_workers)) as pool:
            for idx, prep in enumerate(pool.map(_worker, candidates), start=1):
                if prep.get("ok"):
                    reg = prep["reg"]
                    # Serialisasi penulisan SQLite di thread utama agar bebas lock contention
                    store.upsert_regulation(reg, embedder=embedder, max_chunk_chars=settings.max_chunk_chars)
                    ok_cnt += 1
                elif prep.get("skipped_scan"):
                    scan_cnt += 1
                else:
                    err_cnt += 1
                    print(
                        f"  [WARN] {prep.get('nomor')} | {prep.get('error')}",
                        file=sys.stderr,
                    )
                if idx % 25 == 0 or idx == total_c:
                    print(f"  [DOWNLOAD] {idx}/{total_c} | OK={ok_cnt}, Skip(scan)={scan_cnt}, Error={err_cnt}", flush=True)
        print(f"[DOWNLOAD SELESAI] Berhasil={ok_cnt}, Skip(scan)={scan_cnt}, Error={err_cnt}.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
