"""Parser dokumen peraturan JDIH Kemenkeu & TPB (PDF dan Markdown terstruktur)."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Regex struktur peraturan (mendukung baris polos PDF maupun heading Markdown ## / ###)
_BAB_RE = re.compile(r"^\s*(?:#+\s*)?(BAB\s+[IVXLCDM]+)\b[\s\-.:]*(.*)$", re.IGNORECASE)
_BAGIAN_RE = re.compile(r"^\s*(?:#+\s*)?(Bagian\s+(?:Kesatu|Kedua|Ketiga|Keempat|Kelima|Keenam|Ketujuh|Kedelapan|Kesembilan|Kesepuluh|Kesebelas|Keduabelas|[IVXLCDM]+|\d+))\b[\s\-.:]*(.*)$", re.IGNORECASE)
_PARAGRAF_RE = re.compile(r"^\s*(?:#+\s*)?(Paragraf\s+\d+)\b[\s\-.:]*(.*)$", re.IGNORECASE)
_PASAL_HEADING_RE = re.compile(r"^\s*(?:#+\s*)?Pasal\s+(\d+[A-Z]?|I{1,3}|IV|V)\s*$")
_DIKTUM_RE = re.compile(
    r"^\s*(?:#+\s*)?(KESATU|KEDUA|KETIGA|KEEMPAT|KELIMA|KEENAM|KETUJUH|KEDELAPAN|KESEMBILAN|KESEPULUH)\s*[:.]?\s*(.*)$"
)
_LAMPIRAN_RE = re.compile(r"^\s*(?:#+\s*)?(LAMPIRAN|PENJELASAN)\b.*$")
_AYAT_RE = re.compile(r"(?m)^(?:\s*)\((\d+)\)\s+")
_CROSS_REF_RE = re.compile(r"\bPasal\s+(\d+[A-Z]?)\b")
_URL_RE = re.compile(r"https?://(?:www\.)?jdih\.kemenkeu\.go\.id[^\s)\]]*", re.IGNORECASE)
_PAGE_MARKER_RE = re.compile(r"<!--\s*Halaman\s+(\d+)\s*-->")

_MD_META_RE = re.compile(r"^-\s*\*\*([^*:]+):\*\*\s*(.+?)\s*$")

_NOISE_LINE_PATTERNS = [
    re.compile(r"^\s*-\s*\d+\s*-\s*$"),
    re.compile(r"^\s*(?:www\.)?jdih\.kemenkeu\.go\.id\s*$", re.IGNORECASE),
    re.compile(r"^\s*https?://(?:www\.)?jdih\.kemenkeu\.go\.id/?\s*$", re.IGNORECASE),
    re.compile(r"^\s*SALINAN\s*$"),
]

_NOMOR_PATTERNS = [
    # PMK pasca-2023: PERATURAN MENTERI KEUANGAN (REPUBLIK INDONESIA) NOMOR 96 TAHUN 2023
    (
        "PMK",
        re.compile(
            r"PERATURAN\s+MENTERI\s+KEUANGAN(?:\s+REPUBLIK\s+INDONESIA)?\s+NOMOR\s+(\d+\s+TAHUN\s+\d{4})",
            re.IGNORECASE,
        ),
    ),
    # PMK lama: 131/PMK.04/2018 atau 161/PMK.04/2022
    ("PMK", re.compile(r"\b(\d+/PMK\.\d+/\d{4})\b", re.IGNORECASE)),
    # KMK 123/KM.4/2023 atau 123/KMK.04/2023
    ("KMK", re.compile(r"\b(\d+/KMK?\.\d+/\d{4})\b", re.IGNORECASE)),
    # PER Dirjen BC modern & lama: PER-7/BC/2021 atau P-22/BC/2009
    ("PER", re.compile(r"\b((?:PER|P)-\d+[A-Z]?/[A-Z0-9.]+/\d{4})\b", re.IGNORECASE)),
    # KEP-12/BC/2022
    ("KEP", re.compile(r"\b(KEP-\d+[A-Z]?/[A-Z0-9.]+/\d{4})\b", re.IGNORECASE)),
    # SE-05/BC/2022
    ("SE", re.compile(r"\b(SE-\d+[A-Z]?/[A-Z0-9.]+/\d{4})\b", re.IGNORECASE)),
    # UU / PP / PERPRES
    ("UU", re.compile(r"Undang-Undang\s+Nomor\s+(\d+\s+Tahun\s+\d{4})", re.IGNORECASE)),
    ("PP", re.compile(r"Peraturan\s+Pemerintah\s+Nomor\s+(\d+\s+Tahun\s+\d{4})", re.IGNORECASE)),
    ("PERPRES", re.compile(r"Peraturan\s+Presiden\s+Nomor\s+(\d+\s+Tahun\s+\d{4})", re.IGNORECASE)),
]

_REL_TOKEN = (
    r"(?:\d+/PMK\.\d+/\d{4}"
    r"|Peraturan\s+Menteri\s+Keuangan(?:\s+Republik\s+Indonesia)?\s+Nomor\s+\d+\s+Tahun\s+\d{4}"
    r"|(?:PER|P)-\d+[A-Z]?/[A-Z0-9.]+/\d{4}"
    r"|KEP-\d+[A-Z]?/[A-Z0-9.]+/\d{4}"
    r"|SE-\d+[A-Z]?/[A-Z0-9.]+/\d{4}"
    r"|\d+/KMK?\.\d+/\d{4})"
)

_REL_TOKEN_RE = re.compile(_REL_TOKEN, re.IGNORECASE)
_REL_REVOKED_PHRASE_RE = re.compile(r"dicabut\s+dan\s+dinyatakan\s+tidak\s+berlaku", re.IGNORECASE)
_REL_PARTIAL_TAIL_RE = re.compile(
    r"(?i)\b(?:sepanjang\s+(?:mengenai|mengatur)|ketentuan\s+pasal|pasal\s+\d+|ayat\s*\(|huruf\s+[a-z]|lampiran)\b"
)
_REL_MENGUBAH_RE = re.compile(
    rf"PERUBAHAN\s+(?:ATAS|PERTAMA|KEDUA|KETIGA|KEEMPAT|[A-Z]+\s+ATAS)?[^.;]{{0,200}}?({_REL_TOKEN})",
    re.IGNORECASE,
)

_KODE_DOK_RE = re.compile(
    r"\b("
    r"BC\s*(?:1\.0|1\.1|1\.2|1\.6|2\.0|2\.3|2\.5|2\.6\.1|2\.6\.2|2\.7|2\.8|3\.0|3\.3|4\.0|4\.1)"
    r"|CK-[14][A-C]?|CK-[56]"
    r"|PIBK|PIB|PEB|NPPBKC|SPPB|NPE|SPTNP|SPKTNP|SPP|CN"
    r")\b",
    re.IGNORECASE,
)

_RUMPUN_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("Cukai", ("cukai", "barang kena cukai", "bkc", "nppbkc", "pita cukai", "hasil tembakau", "mmea", "etil alkohol", "ck-1", "ck-4", "ck-5")),
    ("Kawasan Berikat", ("kawasan berikat", "pdkb")),
    ("Pusat Logistik Berikat", ("pusat logistik berikat", "plb")),
    ("Gudang Berikat", ("gudang berikat",)),
    ("Dokumen Pabean TPB", ("pemasukan dan pengeluaran barang ke dan dari tempat penimbunan berikat", "pemberitahuan pabean tpb", "dokumen tpb")),
    ("Monitoring & Evaluasi TPB & KITE", ("monitoring dan evaluasi", "monev")),
    ("KITE (Kemudahan Impor Tujuan Ekspor)", ("kite", "kemudahan impor tujuan ekspor", "nipet")),
    ("Ekspor & Bea Keluar", ("ekspor", "bea keluar", "peb", "bc 3.0", "bc 3.3")),
    ("Manifes & Pengangkutan", ("manifes", "bc 1.1", "sarana pengangkut", "pembongkaran", "penimbunan sementara", "tps")),
    ("Impor, Nilai Pabean & Tarif", ("impor untuk dipakai", "nilai pabean", "barang kiriman", "barang penumpang", "btki", "klasifikasi barang", "tarif bea masuk", "bc 2.0", "pib")),
    ("Fasilitas Kepabeanan", ("impor sementara", "kawasan ekonomi khusus", "kek", "kawasan bebas", "ftz", "pembebasan bea masuk", "keringanan bea masuk", "re-impor", "reimpor")),
    ("Pengawasan, Audit & Keberatan", ("audit kepabeanan", "audit cukai", "keberatan", "banding", "sanksi administrasi", "penindakan", "penyidikan", "pengawasan")),
    ("Registrasi, AEO & Jaminan", ("registrasi kepabeanan", "aeo", "authorized economic operator", "mita", "jaminan", "pembayaran", "penagihan")),
]


def infer_rumpun_bc(tentang: str, nomor: str = "", text: str = "") -> str:
    """Klasifikasi otomatis rumpun Bea dan Cukai berdasarkan judul/nomor/isi awal."""
    haystack = f"{tentang} {nomor} {text[:2500]}".lower()
    for rumpun, keywords in _RUMPUN_RULES:
        if any(kw in haystack for kw in keywords):
            return rumpun
    return "Kepabeanan & Cukai Umum"


def extract_kode_dokumen(text: str) -> list[str]:
    """Ekstrak kode dokumen kepabeanan dan cukai secara unik & terstandar."""
    found: list[str] = []
    seen: set[str] = set()
    for raw in _KODE_DOK_RE.findall(text):
        norm = re.sub(r"\s+", " ", raw.upper().strip())
        if norm.startswith("BC") and not norm.startswith("BC "):
            norm = "BC " + norm[2:].strip()
        if norm not in seen:
            seen.add(norm)
            found.append(norm)
    return found


@dataclass
class ParsedArticle:
    article_id: str
    doc_id: str
    bab: str
    bagian: str
    paragraf: str
    pasal_num: str
    pasal_label: str
    full_text: str
    page_start: int
    page_end: int
    cross_refs: list[str] = field(default_factory=list)
    kode_dokumen: list[str] = field(default_factory=list)


@dataclass
class ParsedRegulation:
    doc_id: str
    nomor: str
    jenis_aturan: str
    tahun: int | None
    tentang: str
    rumpun: str
    is_sdsn: bool
    status_berlaku: str
    relasi: dict[str, list[str]]
    url_sumber: str
    catatan: str
    file_path: str
    file_hash: str
    articles: list[ParsedArticle] = field(default_factory=list)
    pdf_url: str = ""
    tingkat_indeks: str = "lengkap"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def clean_text(text: str) -> str:
    """Bersihkan header/footer JDIH dan sambungkan kata terpenggal di akhir baris."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\u00ad", "-")
    text = re.sub(r"-\n(?=[a-z])", "", text)
    cleaned_lines: list[str] = []
    for line in text.split("\n"):
        if any(pat.match(line) for pat in _NOISE_LINE_PATTERNS):
            continue
        cleaned_lines.append(line.rstrip())
    return "\n".join(cleaned_lines).strip()


def normalize_doc_id(nomor: str, jenis_aturan: str, tahun: int | None, fallback_stem: str) -> str:
    """Buat doc_id kanonis seperti PMK-131-2018 atau PER-7-BC-2021."""
    clean = nomor.strip().upper()
    if clean and clean != fallback_stem.upper():
        slug = re.sub(r"[^A-Z0-9]+", "-", clean).strip("-")
        if jenis_aturan and jenis_aturan not in {"LAINNYA"} and not slug.startswith(jenis_aturan):
            slug = f"{jenis_aturan}-{slug}"
        if tahun and str(tahun) not in slug:
            slug = f"{slug}-{tahun}"
        return slug
    return re.sub(r"[^A-Za-z0-9]+", "-", fallback_stem).strip("-").upper()


def _detect_jenis_nomor_tahun(text: str, stem: str) -> tuple[str, str, int | None]:
    head = text[:4000]
    for jenis, pat in _NOMOR_PATTERNS:
        m = pat.search(head)
        if m:
            raw_nomor = re.sub(r"\s+", " ", m.group(1)).strip()
            yr_m = re.search(r"(19|20)\d{2}", raw_nomor)
            tahun = int(yr_m.group(0)) if yr_m else None
            if jenis == "PMK" and "TAHUN" in raw_nomor.upper():
                # Normalisasi "96 TAHUN 2023" -> "PMK 96 Tahun 2023"
                num_m = re.search(r"\d+", raw_nomor)
                num_str = num_m.group(0) if num_m else raw_nomor
                nomor = f"PMK {num_str} Tahun {tahun}" if tahun else f"PMK {raw_nomor}"
            else:
                nomor = raw_nomor
            return jenis, nomor, tahun

    # Fallback dari nama file
    yr_m = re.search(r"(19|20)\d{2}", stem)
    tahun = int(yr_m.group(0)) if yr_m else None
    jenis = "LAINNYA"
    upper_stem = stem.upper()
    for code in ("PMK", "KMK", "PER", "KEP", "SE", "PERPRES", "PP", "UU"):
        if code in upper_stem:
            jenis = code
            break
    return jenis, stem, tahun


def _detect_tentang(text: str, fallback: str) -> str:
    m = re.search(
        r"(?is)\bTENTANG\s+(.+?)(?=\n\s*(?:DENGAN RAHMAT|MENTERI KEUANGAN|DIREKTUR JENDERAL|Menimbang|Pasal\s+1|###\s*Pasal|##\s*BAB)\b)",
        text[:4000],
    )
    if m:
        val = re.sub(r"\s+", " ", m.group(1)).strip(" .:")
        if 3 <= len(val) <= 300:
            return val
    return fallback


def _extract_tokens_before_tentang(chunk: str) -> list[str]:
    """Ambil token nomor peraturan dari setiap baris/butir, memotong teks setelah kata 'tentang'."""
    found: list[str] = []
    # Pisah per butir daftar/kalimat agar rujukan di dalam judul peraturan tidak salah terambil
    parts = re.split(r"(?:;|\n(?=\s*(?:[a-z]\.|\d+\.|\(\d+\))))", chunk)
    for part in parts:
        # Abaikan kalimat yang hanya menyebut 'tentang <Judul>' di akhir
        m_tentang = re.search(r"(?i)\btentang\b", part)
        scoped = part[: m_tentang.start()] if m_tentang else part
        for tok in _REL_TOKEN_RE.findall(scoped):
            found.append(tok.strip())
    return found


def _detect_relations(full_text: str, own_nomor: str) -> dict[str, list[str]]:
    relasi: dict[str, list[str]] = {
        "mengubah": [],
        "mencabut": [],
        "diubah_oleh": [],
        "dicabut_oleh": [],
    }
    own_norm = own_nomor.upper().strip()
    head = full_text[:5000]

    # Pindai batang tubuh sebelum LAMPIRAN (bila ada), bukan hanya 6.000 karakter terakhir
    lamp_m = re.search(r"(?m)^\s*(?:#+\s*)?LAMPIRAN\b", full_text)
    body = full_text[: lamp_m.start()] if lamp_m else full_text

    # 1. Deteksi pencabutan dari frasa "dicabut dan dinyatakan tidak berlaku"
    for m in _REL_REVOKED_PHRASE_RE.finditer(body):
        start = max(0, m.start() - 1200)
        chunk = body[start : m.start()]
        p_idx = chunk.lower().rfind("pada saat ")
        if p_idx >= 0:
            chunk = chunk[p_idx:]
        tail_chk = chunk[-250:]
        is_partial = bool(_REL_PARTIAL_TAIL_RE.search(tail_chk))
        dest_key = "mengubah" if is_partial else "mencabut"
        for tok in _extract_tokens_before_tentang(chunk):
            t = tok.upper().strip()
            if t and t != own_norm and t not in relasi[dest_key]:
                relasi[dest_key].append(t)

    # 2. Deteksi pencabutan dari bagian judul yang dimulai dengan "Pencabutan"
    title_end = re.search(r"(?i)\b(?:Mengingat|MEMUTUSKAN)\b", head)
    title_section = head[: title_end.start()] if title_end else head[:1200]
    tentang_m = re.search(r"(?is)\bTENTANG\s+(.+)", title_section)
    if tentang_m:
        tentang_body = tentang_m.group(1).strip()
        if re.match(r"(?i)^pencabutan\b", tentang_body):
            for tok in _extract_tokens_before_tentang(tentang_body):
                t = tok.upper().strip()
                if t and t != own_norm and t not in relasi["mencabut"]:
                    relasi["mencabut"].append(t)

    # 3. Hanya pindai judul/TENTANG (sebelum Mengingat/MEMUTUSKAN) dan pembuka Pasal I,
    # agar rujukan di bagian Mengingat tidak salah terdeteksi sebagai "mengubah".
    pasal_i_m = re.search(r"(?is)(?:^|\n)\s*(?:#+\s*)?Pasal\s+I\s*\n(.{0,400})", full_text[:12000])
    ubah_sample = f"{title_section}\n{pasal_i_m.group(1) if pasal_i_m else ''}"

    for target in _REL_MENGUBAH_RE.findall(ubah_sample):
        t = target.upper().strip()
        if t != own_norm and t not in relasi["mengubah"]:
            relasi["mengubah"].append(t)

    return relasi


def _merge_relations(auto_rel: dict[str, list[str]], override_rel: dict[str, Any] | None) -> dict[str, list[str]]:
    merged = {k: list(auto_rel.get(k, [])) for k in ("mengubah", "mencabut", "diubah_oleh", "dicabut_oleh")}
    if not override_rel:
        return merged
    for key in ("mengubah", "mencabut", "diubah_oleh", "dicabut_oleh"):
        vals = override_rel.get(key)
        if not vals:
            continue
        for item in vals:
            s = str(item).strip()
            if s and s.upper() not in {x.upper() for x in merged[key]}:
                merged[key].append(s)
    return merged


def _extract_cross_refs(text: str, own_pasal: str) -> list[str]:
    refs: list[str] = []
    seen: set[str] = set()
    own_norm = own_pasal.upper().strip()
    for match in _CROSS_REF_RE.findall(text):
        norm = match.upper().strip()
        if norm != own_norm and norm not in seen:
            seen.add(norm)
            refs.append(norm)
    return refs


def _make_unique_article_id(doc_id: str, pasal_num: str, counts: dict[str, int]) -> str:
    safe_num = re.sub(r"[^A-Za-z0-9]+", "-", pasal_num).strip("-") or "0"
    base = f"{doc_id}::Pasal-{safe_num}"
    idx = counts.get(base, 0) + 1
    counts[base] = idx
    return base if idx == 1 else f"{base}#{idx}"


def extract_pdf_pages(pdf_path: Path) -> list[tuple[int, str]]:
    """Ekstrak teks PDF per halaman (1-indexed) memakai PyMuPDF."""
    import fitz

    pages: list[tuple[int, str]] = []
    with fitz.open(str(pdf_path)) as doc:
        for i, page in enumerate(doc, start=1):
            raw = page.get_text("text") or ""
            pages.append((i, clean_text(raw)))
    return pages


def _extract_md_header_and_pages(text: str) -> tuple[dict[str, str], list[tuple[int, str]]]:
    """Pisahkan metadata header Markdown dan isi per <!-- Halaman N -->."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    meta: dict[str, str] = {}
    body = text

    # Ambil judul "# ..." dan daftar bullet "- **Key:** Value" sebelum garis "---"
    sep = re.search(r"(?m)^---\s*$", text)
    header_block = text[: sep.start()] if sep else text[:1500]
    if sep:
        body = text[sep.end() :].lstrip("\n")

    for line in header_block.splitlines():
        if line.startswith("# ") and "title" not in meta:
            meta["title"] = line[2:].strip()
            continue
        m = _MD_META_RE.match(line.strip())
        if m:
            key = m.group(1).strip().lower()
            meta[key] = m.group(2).strip().strip("`")

    markers = list(_PAGE_MARKER_RE.finditer(body))
    if not markers:
        return meta, [(1, clean_text(body))]

    pages: list[tuple[int, str]] = []
    # Jika ada teks sebelum marker halaman pertama, masukkan ke halaman 1
    prefix = body[: markers[0].start()].strip()
    for idx, marker in enumerate(markers):
        page_num = int(marker.group(1))
        end = markers[idx + 1].start() if idx + 1 < len(markers) else len(body)
        chunk = body[marker.end() : end]
        if idx == 0 and prefix:
            chunk = f"{prefix}\n{chunk}"
        pages.append((page_num, clean_text(chunk)))
    return meta, pages


def parse_regulation_from_pages(
    pages: list[tuple[int, str]],
    file_path: str,
    file_hash: str,
    manifest_override: dict[str, Any] | None = None,
    md_meta: dict[str, str] | None = None,
) -> ParsedRegulation:
    """Parse halaman teks (PDF atau MD) menjadi struktur BAB -> Bagian -> Pasal."""
    md_meta = md_meta or {}
    manifest_override = manifest_override or {}
    stem = Path(file_path).stem

    joined = "\n\n".join(text for _, text in pages)
    first_pages_text = "\n\n".join(text for _, text in pages[:3])

    jenis_auto, nomor_auto, tahun_auto = _detect_jenis_nomor_tahun(
        f"{md_meta.get('nomor peraturan', '')}\n{md_meta.get('title', '')}\n{first_pages_text}",
        stem,
    )
    tentang_auto = _detect_tentang(
        first_pages_text,
        fallback=md_meta.get("title", stem),
    )
    if "title" in md_meta and "tentang " in md_meta["title"].lower():
        tentang_auto = md_meta["title"].split("tentang ", 1)[1].strip()

    # Deteksi URL JDIH jika ada di teks PDF
    url_match = _URL_RE.search(joined)
    url_auto = url_match.group(0) if url_match else ""

    # Deteksi SDSN
    sdsn_auto = bool(
        re.search(r"\bSDSN\b|Salinan\s+Dalam\s+Satu\s+Naskah", f"{stem} {first_pages_text}", re.IGNORECASE)
    )

    nomor = str(manifest_override.get("nomor") or md_meta.get("nomor peraturan") or nomor_auto).strip()
    jenis_aturan = str(manifest_override.get("jenis_aturan") or jenis_auto).strip().upper()
    tahun_val = manifest_override.get("tahun")
    if tahun_val is None:
        tahun_val = tahun_auto
    else:
        tahun_val = int(tahun_val)
    tentang = str(manifest_override.get("tentang") or tentang_auto).strip()
    rumpun = str(
        manifest_override.get("rumpun")
        or md_meta.get("rumpun regulasi")
        or infer_rumpun_bc(tentang, nomor, first_pages_text)
    ).strip()
    is_sdsn = bool(manifest_override.get("is_sdsn", sdsn_auto))

    status_raw = str(manifest_override.get("status_berlaku") or md_meta.get("status regulasi") or "berlaku").lower()
    if "dicabut" in status_raw:
        status_berlaku = "dicabut"
    elif "diubah oleh" in status_raw or status_raw.strip() == "diubah":
        status_berlaku = "diubah"
    else:
        status_berlaku = "berlaku"

    url_sumber = str(manifest_override.get("url_sumber") or url_auto).strip()
    pdf_url = str(manifest_override.get("pdf_url") or "").strip()
    catatan = str(manifest_override.get("catatan") or "").strip()

    auto_rel = _detect_relations(joined, nomor)
    relasi = _merge_relations(auto_rel, manifest_override.get("relasi"))
    doc_id = str(manifest_override.get("doc_id") or normalize_doc_id(nomor, jenis_aturan, tahun_val, stem)).strip()

    # Kumpulkan baris per halaman dengan pelacakan struktur BAB / Bagian / Paragraf / Pasal
    articles: list[ParsedArticle] = []
    id_counts: dict[str, int] = {}

    cur_bab = ""
    cur_bagian = ""
    cur_paragraf = ""
    cur_pasal_num: str | None = None
    cur_pasal_label = ""
    cur_lines: list[str] = []
    cur_page_start = pages[0][0] if pages else 1
    cur_page_end = cur_page_start

    pending_bab = ""
    pending_bagian = ""
    pending_paragraf = ""
    expect_bab_title = False
    expect_bagian_title = False
    expect_paragraf_title = False
    found_any_pasal = False

    def flush_current(
        pasal_num: str,
        pasal_label: str,
        lines: list[str],
        p_start: int,
        p_end: int,
        bab: str,
        bagian: str,
        paragraf: str,
    ) -> None:
        text_body = "\n".join(lines).strip()
        if not text_body:
            return
        aid = _make_unique_article_id(doc_id, pasal_num, id_counts)
        articles.append(
            ParsedArticle(
                article_id=aid,
                doc_id=doc_id,
                bab=bab,
                bagian=bagian,
                paragraf=paragraf,
                pasal_num=pasal_num,
                pasal_label=pasal_label,
                full_text=text_body,
                page_start=p_start,
                page_end=p_end,
                cross_refs=_extract_cross_refs(text_body, pasal_num),
                kode_dokumen=extract_kode_dokumen(text_body),
            )
        )

    for page_num, page_text in pages:
        for raw_line in page_text.splitlines():
            line = raw_line.strip()
            if not line:
                if cur_lines:
                    cur_lines.append("")
                continue

            # Tangkap judul BAB/Bagian/Paragraf pada baris tepat setelah heading
            if expect_bab_title:
                expect_bab_title = False
                if not _PASAL_HEADING_RE.match(line) and not _BAGIAN_RE.match(line) and len(line) < 120:
                    pending_bab = f"{pending_bab} - {line.lstrip('# ').strip()}"
                    continue
            if expect_bagian_title:
                expect_bagian_title = False
                if not _PASAL_HEADING_RE.match(line) and not _PARAGRAF_RE.match(line) and len(line) < 120:
                    pending_bagian = f"{pending_bagian} - {line.lstrip('# ').strip()}"
                    continue
            if expect_paragraf_title:
                expect_paragraf_title = False
                if not _PASAL_HEADING_RE.match(line) and len(line) < 120:
                    pending_paragraf = f"{pending_paragraf} - {line.lstrip('# ').strip()}"
                    continue

            bab_m = _BAB_RE.match(line)
            if bab_m and len(line) < 120:
                if cur_pasal_num is not None:
                    flush_current(
                        cur_pasal_num, cur_pasal_label, cur_lines,
                        cur_page_start, cur_page_end, cur_bab, cur_bagian, cur_paragraf,
                    )
                    cur_pasal_num = None
                    cur_lines = []
                b_num = bab_m.group(1).upper()
                b_title = bab_m.group(2).strip()
                pending_bab = f"{b_num} - {b_title}" if b_title else b_num
                pending_bagian = ""
                pending_paragraf = ""
                expect_bab_title = not bool(b_title)
                continue

            bag_m = _BAGIAN_RE.match(line)
            if bag_m and len(line) < 120:
                bg_num = bag_m.group(1).strip()
                bg_title = bag_m.group(2).strip()
                pending_bagian = f"{bg_num} - {bg_title}" if bg_title else bg_num
                pending_paragraf = ""
                expect_bagian_title = not bool(bg_title)
                continue

            par_m = _PARAGRAF_RE.match(line)
            if par_m and len(line) < 120:
                pg_num = par_m.group(1).strip()
                pg_title = par_m.group(2).strip()
                pending_paragraf = f"{pg_num} - {pg_title}" if pg_title else pg_num
                expect_paragraf_title = not bool(pg_title)
                continue

            pasal_m = _PASAL_HEADING_RE.match(line)
            if pasal_m:
                found_any_pasal = True
                if cur_pasal_num is not None:
                    flush_current(
                        cur_pasal_num, cur_pasal_label, cur_lines,
                        cur_page_start, cur_page_end, cur_bab, cur_bagian, cur_paragraf,
                    )
                elif cur_lines:
                    flush_current(
                        "0", "Pembukaan (Menimbang/Mengingat)", cur_lines,
                        cur_page_start, cur_page_end, "", "", "",
                    )
                cur_bab = pending_bab
                cur_bagian = pending_bagian
                cur_paragraf = pending_paragraf
                cur_pasal_num = pasal_m.group(1).upper().strip()
                cur_pasal_label = f"Pasal {cur_pasal_num}"
                cur_lines = []
                cur_page_start = page_num
                cur_page_end = page_num
                continue

            if not cur_lines and cur_pasal_num is None:
                cur_page_start = page_num
            cur_lines.append(line)
            cur_page_end = page_num

    # Flush bagian terakhir
    if found_any_pasal:
        if cur_pasal_num is not None:
            flush_current(
                cur_pasal_num, cur_pasal_label, cur_lines,
                cur_page_start, cur_page_end, cur_bab, cur_bagian, cur_paragraf,
            )
    else:
        # Fallback untuk KMK / SE tanpa Pasal: coba pecah berdasarkan DIKTUM (KESATU, KEDUA, ...)
        diktum_articles = _parse_diktum_fallback(doc_id, pages, id_counts)
        if diktum_articles:
            articles.extend(diktum_articles)
        else:
            # Fallback terakhir: chunk per halaman
            for page_num, page_text in pages:
                if page_text.strip():
                    p_str = f"Hal-{page_num}"
                    aid = _make_unique_article_id(doc_id, p_str, id_counts)
                    articles.append(
                        ParsedArticle(
                            article_id=aid,
                            doc_id=doc_id,
                            bab="",
                            bagian="",
                            paragraf="",
                            pasal_num=p_str,
                            pasal_label=f"Halaman {page_num}",
                            full_text=page_text.strip(),
                            page_start=page_num,
                            page_end=page_num,
                            cross_refs=_extract_cross_refs(page_text, p_str),
                            kode_dokumen=extract_kode_dokumen(page_text),
                        )
                    )

    return ParsedRegulation(
        doc_id=doc_id,
        nomor=nomor,
        jenis_aturan=jenis_aturan,
        tahun=tahun_val,
        tentang=tentang,
        rumpun=rumpun,
        is_sdsn=is_sdsn,
        status_berlaku=status_berlaku,
        relasi=relasi,
        url_sumber=url_sumber,
        catatan=catatan,
        file_path=str(file_path),
        file_hash=file_hash,
        articles=articles,
        pdf_url=pdf_url,
        tingkat_indeks="lengkap",
    )


def _parse_diktum_fallback(
    doc_id: str,
    pages: list[tuple[int, str]],
    id_counts: dict[str, int],
) -> list[ParsedArticle]:
    out: list[ParsedArticle] = []
    cur_label = ""
    cur_lines: list[str] = []
    p_start = pages[0][0] if pages else 1
    p_end = p_start
    found = False

    def flush() -> None:
        if cur_label and cur_lines:
            body = "\n".join(cur_lines).strip()
            if body:
                aid = _make_unique_article_id(doc_id, cur_label, id_counts)
                out.append(
                    ParsedArticle(
                        article_id=aid,
                        doc_id=doc_id,
                        bab="DIKTUM",
                        bagian="",
                        paragraf="",
                        pasal_num=cur_label,
                        pasal_label=f"Diktum {cur_label}",
                        full_text=body,
                        page_start=p_start,
                        page_end=p_end,
                        cross_refs=_extract_cross_refs(body, cur_label),
                        kode_dokumen=extract_kode_dokumen(body),
                    )
                )

    for page_num, text in pages:
        for line in text.splitlines():
            m = _DIKTUM_RE.match(line.strip())
            if m:
                found = True
                flush()
                cur_label = m.group(1).upper()
                rem = m.group(2).strip()
                cur_lines = [rem] if rem else []
                p_start = page_num
                p_end = page_num
            elif cur_label:
                cur_lines.append(line)
                p_end = page_num
    flush()
    return out if found else []


def parse_pdf(pdf_path: Path, manifest_override: dict[str, Any] | None = None) -> ParsedRegulation:
    """Parse file PDF JDIH Kemenkeu menjadi ParsedRegulation."""
    pdf_path = Path(pdf_path)
    pages = extract_pdf_pages(pdf_path)
    return parse_regulation_from_pages(
        pages=pages,
        file_path=str(pdf_path),
        file_hash=sha256_file(pdf_path),
        manifest_override=manifest_override,
    )


def parse_markdown(md_path: Path, manifest_override: dict[str, Any] | None = None) -> ParsedRegulation:
    """Parse file Markdown peraturan (format analisis-tpb) menjadi ParsedRegulation."""
    md_path = Path(md_path)
    raw = md_path.read_text(encoding="utf-8", errors="replace")
    md_meta, pages = _extract_md_header_and_pages(raw)
    return parse_regulation_from_pages(
        pages=pages,
        file_path=str(md_path),
        file_hash=sha256_file(md_path),
        manifest_override=manifest_override,
        md_meta=md_meta,
    )


def parse_document(path: Path, manifest_override: dict[str, Any] | None = None) -> ParsedRegulation:
    """Dispatcher otomatis untuk .pdf atau .md."""
    ext = Path(path).suffix.lower()
    if ext == ".pdf":
        return parse_pdf(path, manifest_override=manifest_override)
    if ext in {".md", ".markdown"}:
        return parse_markdown(path, manifest_override=manifest_override)
    raise ValueError(f"Format file tidak didukung: {path}")


def export_regulation_to_markdown(reg: ParsedRegulation, pages: list[tuple[int, str]]) -> str:
    """Ekspor hasil PDF ke format Markdown terstruktur ala analisis-tpb."""
    lines = [
        f"# {reg.jenis_aturan} Nomor {reg.nomor} tentang {reg.tentang}",
        "",
        f"- **Nomor Peraturan:** {reg.nomor}",
        f"- **Rumpun Regulasi:** {reg.rumpun}",
        f"- **Status Regulasi:** {reg.status_berlaku}",
        f"- **Sumber PDF:** `{Path(reg.file_path).name}`",
        f"- **Jumlah Halaman:** {len(pages)}",
        "- **Metode Ekstraksi:** PyMuPDF text layer + pembersihan struktur",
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


def split_article_for_embedding(
    reg: ParsedRegulation,
    article: ParsedArticle,
    max_chars: int = 3500,
) -> list[tuple[str, str]]:
    """Pecah pasal panjang berdasarkan batas Ayat untuk embedding, tetap menyimpan article_id."""
    header_parts = [reg.nomor]
    if reg.rumpun:
        header_parts.append(reg.rumpun)
    if reg.tentang:
        header_parts.append(reg.tentang[:120])
    if article.bab:
        header_parts.append(article.bab)
    if article.kode_dokumen:
        header_parts.append("Dok: " + ", ".join(article.kode_dokumen[:8]))
    header_parts.append(article.pasal_label)
    prefix = f"[{' | '.join(header_parts)}]\n"

    text = article.full_text.strip()
    if len(prefix) + len(text) <= max_chars:
        return [(f"{article.article_id}::c0", f"{prefix}{text}")]

    # Pecah berdasarkan batas ayat: "(1) ", "(2) ", ...
    matches = list(_AYAT_RE.finditer(text))
    segments: list[str] = []
    if len(matches) >= 2:
        if matches[0].start() > 0:
            segments.append(text[: matches[0].start()].strip())
        for i, m in enumerate(matches):
            end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            segments.append(text[m.start() : end].strip())
    else:
        segments = [p.strip() for p in text.split("\n\n") if p.strip()] or [text]

    budget = max(400, max_chars - len(prefix))
    chunks: list[tuple[str, str]] = []
    buffer = ""
    chunk_idx = 0

    for seg in segments:
        if len(seg) > budget:
            if buffer:
                chunks.append((f"{article.article_id}::c{chunk_idx}", f"{prefix}{buffer}"))
                chunk_idx += 1
                buffer = ""
            # Fallback pemotongan keras untuk paragraf sangat panjang
            for pos in range(0, len(seg), budget):
                piece = seg[pos : pos + budget].strip()
                if piece:
                    chunks.append((f"{article.article_id}::c{chunk_idx}", f"{prefix}{piece}"))
                    chunk_idx += 1
            continue

        candidate = f"{buffer}\n{seg}".strip() if buffer else seg
        if len(candidate) <= budget:
            buffer = candidate
        else:
            if buffer:
                chunks.append((f"{article.article_id}::c{chunk_idx}", f"{prefix}{buffer}"))
                chunk_idx += 1
            buffer = seg

    if buffer:
        chunks.append((f"{article.article_id}::c{chunk_idx}", f"{prefix}{buffer}"))
    return chunks
