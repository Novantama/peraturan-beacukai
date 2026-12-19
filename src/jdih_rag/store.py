"""Penyimpanan hybrid SQLite FTS5 + ChromaDB dengan dukungan Lex Posterior (jo.)."""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .parser import ParsedRegulation, split_article_for_embedding

_FTS_TOKEN_RE = re.compile(r"[A-Za-z0-9]+")
_FTS_RESERVED = {"AND", "OR", "NOT", "NEAR"}


def sanitize_fts_query(query: str) -> str:
    """Ubah kueri bebas (berisi /, -, ., ()) menjadi kueri FTS5 yang aman."""
    tokens: list[str] = []
    seen: set[str] = set()
    for raw in _FTS_TOKEN_RE.findall(query):
        low = raw.lower()
        if raw.upper() in _FTS_RESERVED:
            continue
        if len(low) == 1 and not low.isdigit():
            continue
        if low not in seen:
            seen.add(low)
            tokens.append(f'"{low}"')
    if not tokens:
        return ""
    # Gunakan OR agar recall tinggi, kemudian BM25 memprioritaskan kecocokan terbanyak
    return " OR ".join(tokens[:20])


_HIERARCHY_RANK: dict[str, int] = {
    "UU": 6,
    "PP": 5,
    "PERPRES": 4,
    "PMK": 3,
    "KMK": 3,
    "PER": 2,
    "KEP": 2,
    "SE": 1,
    "LAINNYA": 0,
}


def _canonical_reg_key(raw: str) -> tuple[str, str, int] | None:
    """Normalisasi sitasi peraturan menjadi kunci kanonis (JENIS, NOMOR_TANPA_NOL_DEPAN, TAHUN)."""
    if not raw:
        return None
    s = re.sub(r"\s+", " ", raw.strip()).upper()

    def _strip_num(num: str) -> str:
        m_n = re.match(r"^0*(\d+)([A-Z]?)$", num.strip().upper())
        return f"{m_n.group(1)}{m_n.group(2)}" if m_n else num.strip().upper()

    # PMK format lama: 190/PMK.04/2022
    m = re.search(r"\b(\d+)/PMK\.\d+/(\d{4})\b", s)
    if m:
        return ("PMK", _strip_num(m.group(1)), int(m.group(2)))

    # PMK format baru / lengkap: PMK 96 Tahun 2023 / Peraturan Menteri Keuangan Nomor 96 Tahun 2023
    m = re.search(r"\b(\d+)\s+TAHUN\s+(\d{4})\b", s)
    if m and ("MENTERI KEUANGAN" in s or re.search(r"\bPMK\b", s)):
        return ("PMK", _strip_num(m.group(1)), int(m.group(2)))

    # KMK: 123/KM.4/2023 atau 123/KMK.04/2023
    m = re.search(r"\b(\d+)/KMK?\.\d+/(\d{4})\b", s)
    if m:
        return ("KMK", _strip_num(m.group(1)), int(m.group(2)))

    # PER / P Dirjen BC: PER-08/BC/2022 atau P-43/BC/2010
    m = re.search(r"\b(?:PER|P)[\s-]*(\d+[A-Z]?)/[A-Z0-9.]+/(\d{4})\b", s)
    if m:
        return ("PER", _strip_num(m.group(1)), int(m.group(2)))

    # KEP Dirjen BC
    m = re.search(r"\bKEP[\s-]*(\d+[A-Z]?)/[A-Z0-9.]+/(\d{4})\b", s)
    if m:
        return ("KEP", _strip_num(m.group(1)), int(m.group(2)))

    # SE Dirjen BC
    m = re.search(r"\bSE[\s-]*(\d+[A-Z]?)/[A-Z0-9.]+/(\d{4})\b", s)
    if m:
        return ("SE", _strip_num(m.group(1)), int(m.group(2)))

    # UU / PP / PERPRES: "UU 11 Tahun 1995", "PP 33 Tahun 1996", "PERPRES 27 Tahun 2009"
    m = re.search(r"\b(PERPRES|PP|UU)\s+(?:NOMOR\s+)?(\d+[A-Z]?)\s+TAHUN\s+(\d{4})\b", s)
    if m:
        return (m.group(1), _strip_num(m.group(2)), int(m.group(3)))
    m = re.search(r"\b(\d+[A-Z]?)\s+TAHUN\s+(\d{4})\b", s)
    if m:
        if "UNDANG-UNDANG" in s:
            return ("UU", _strip_num(m.group(1)), int(m.group(2)))
        if "PERATURAN PEMERINTAH" in s:
            return ("PP", _strip_num(m.group(1)), int(m.group(2)))
        if "PERATURAN PRESIDEN" in s:
            return ("PERPRES", _strip_num(m.group(1)), int(m.group(2)))

    return None


def _normalize_key(value: str) -> str:
    return re.sub(r"[^A-Z0-9]+", "", value.upper())


def _extract_digits(value: str) -> list[str]:
    return re.findall(r"\d+", value)


def _roman_alias(pasal_num: str) -> list[str]:
    clean = pasal_num.upper().strip()
    candidates = [clean]
    if clean == "1":
        candidates.append("I")
    elif clean == "I":
        candidates.append("1")
    return candidates


def _status_warning(reg: dict[str, Any]) -> str | None:
    status = reg.get("status_berlaku", "berlaku")
    relasi = reg.get("relasi", {})
    if status == "dicabut":
        by = relasi.get("dicabut_oleh", [])
        detail = f" oleh {', '.join(by)}" if by else ""
        return f"PERINGATAN: Peraturan ini berstatus DICABUT{detail}. Prioritaskan ketentuan terbaru."
    if status == "diubah":
        by = relasi.get("diubah_oleh", [])
        detail = f" oleh {', '.join(by)}" if by else ""
        return (
            f"CATATAN LEX POSTERIOR: Peraturan ini sebagian telah DIUBAH{detail}. "
            "Wajib periksa peraturan perubahan (jo.) terlebih dahulu."
        )
    return None


def _make_snippet(text: str, query: str, max_len: int = 420) -> str:
    compact = re.sub(r"\s+", " ", text).strip()
    if len(compact) <= max_len:
        return compact
    terms = [t.lower() for t in _FTS_TOKEN_RE.findall(query) if len(t) >= 3]
    best_pos = 0
    low = compact.lower()
    for term in terms:
        pos = low.find(term)
        if pos >= 0:
            best_pos = max(0, pos - 90)
            break
    snippet = compact[best_pos : best_pos + max_len].strip()
    if best_pos > 0:
        snippet = "..." + snippet
    if best_pos + max_len < len(compact):
        snippet = snippet + "..."
    return snippet


class JdihStore:
    """Basis data lokal peraturan: SQLite (metadata + FTS5) dan ChromaDB (vektor semantik)."""

    def __init__(self, db_path: Path, chroma_dir: Path, collection_name: str = "jdih_articles") -> None:
        self.db_path = Path(db_path)
        self.chroma_dir = Path(chroma_dir)
        self.collection_name = collection_name
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._chroma_client: Any | None = None
        self._collection: Any | None = None
        self._init_sqlite()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_sqlite(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS regulations (
                    doc_id TEXT PRIMARY KEY,
                    nomor TEXT NOT NULL,
                    jenis_aturan TEXT NOT NULL,
                    tahun INTEGER,
                    tentang TEXT NOT NULL,
                    rumpun TEXT NOT NULL DEFAULT 'Umum',
                    is_sdsn INTEGER NOT NULL DEFAULT 0,
                    status_berlaku TEXT NOT NULL DEFAULT 'berlaku',
                    relasi_json TEXT NOT NULL DEFAULT '{}',
                    url_sumber TEXT NOT NULL DEFAULT '',
                    pdf_url TEXT NOT NULL DEFAULT '',
                    tingkat_indeks TEXT NOT NULL DEFAULT 'lengkap',
                    catatan TEXT NOT NULL DEFAULT '',
                    file_path TEXT NOT NULL,
                    file_hash TEXT NOT NULL,
                    indexed_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS articles (
                    article_id TEXT PRIMARY KEY,
                    doc_id TEXT NOT NULL,
                    bab TEXT NOT NULL DEFAULT '',
                    bagian TEXT NOT NULL DEFAULT '',
                    paragraf TEXT NOT NULL DEFAULT '',
                    pasal_num TEXT NOT NULL,
                    pasal_label TEXT NOT NULL,
                    full_text TEXT NOT NULL,
                    page_start INTEGER NOT NULL DEFAULT 1,
                    page_end INTEGER NOT NULL DEFAULT 1,
                    cross_refs_json TEXT NOT NULL DEFAULT '[]',
                    kode_dokumen_json TEXT NOT NULL DEFAULT '[]',
                    FOREIGN KEY (doc_id) REFERENCES regulations(doc_id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_articles_doc_pasal
                ON articles(doc_id, pasal_num);

                CREATE VIRTUAL TABLE IF NOT EXISTS articles_fts USING fts5(
                    article_id UNINDEXED,
                    doc_id UNINDEXED,
                    nomor,
                    rumpun,
                    tentang,
                    bab,
                    pasal_label,
                    kode_dokumen,
                    full_text,
                    tokenize='unicode61 remove_diacritics 2'
                );
                """
            )
            # Migrasi aman bila database lama belum memiliki kolom baru
            reg_cols = {r["name"] for r in conn.execute("PRAGMA table_info(regulations)").fetchall()}
            if "pdf_url" not in reg_cols:
                conn.execute("ALTER TABLE regulations ADD COLUMN pdf_url TEXT NOT NULL DEFAULT ''")
            if "tingkat_indeks" not in reg_cols:
                conn.execute("ALTER TABLE regulations ADD COLUMN tingkat_indeks TEXT NOT NULL DEFAULT 'lengkap'")
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(articles)").fetchall()}
            if "kode_dokumen_json" not in cols:
                conn.execute("ALTER TABLE articles ADD COLUMN kode_dokumen_json TEXT NOT NULL DEFAULT '[]'")

    def _get_collection(self) -> Any:
        if self._collection is None:
            import chromadb

            self.chroma_dir.mkdir(parents=True, exist_ok=True)
            self._chroma_client = chromadb.PersistentClient(path=str(self.chroma_dir))
            self._collection = self._chroma_client.get_or_create_collection(
                name=self.collection_name,
                metadata={"hnsw:space": "cosine"},
            )
        return self._collection

    def chroma_count(self) -> int:
        if not self.chroma_dir.exists():
            return 0
        try:
            return int(self._get_collection().count())
        except Exception:
            return 0

    def has_embeddings_for_doc(self, doc_id: str) -> bool:
        if not self.chroma_dir.exists():
            return False
        try:
            col = self._get_collection()
            res = col.get(where={"doc_id": doc_id}, limit=1, include=[])
            return bool(res and res.get("ids"))
        except Exception:
            return False

    def get_file_hash(self, doc_id: str) -> str | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT file_hash FROM regulations WHERE doc_id = ?", (doc_id,)
            ).fetchone()
            return str(row["file_hash"]) if row else None

    def upsert_regulation(
        self,
        reg: ParsedRegulation,
        embedder: Any | None = None,
        max_chunk_chars: int = 3500,
    ) -> int:
        """Simpan/perbarui 1 peraturan di SQLite FTS5 dan (bila embedder ada) ChromaDB."""
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute("DELETE FROM articles_fts WHERE doc_id = ?", (reg.doc_id,))
            conn.execute("DELETE FROM articles WHERE doc_id = ?", (reg.doc_id,))
            conn.execute(
                """
                INSERT INTO regulations (
                    doc_id, nomor, jenis_aturan, tahun, tentang, rumpun,
                    is_sdsn, status_berlaku, relasi_json, url_sumber,
                    pdf_url, tingkat_indeks,
                    catatan, file_path, file_hash, indexed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(doc_id) DO UPDATE SET
                    nomor=excluded.nomor,
                    jenis_aturan=excluded.jenis_aturan,
                    tahun=excluded.tahun,
                    tentang=excluded.tentang,
                    rumpun=excluded.rumpun,
                    is_sdsn=excluded.is_sdsn,
                    status_berlaku=excluded.status_berlaku,
                    relasi_json=excluded.relasi_json,
                    url_sumber=CASE WHEN excluded.url_sumber != '' THEN excluded.url_sumber ELSE regulations.url_sumber END,
                    pdf_url=CASE WHEN excluded.pdf_url != '' THEN excluded.pdf_url ELSE regulations.pdf_url END,
                    tingkat_indeks=excluded.tingkat_indeks,
                    catatan=excluded.catatan,
                    file_path=excluded.file_path,
                    file_hash=excluded.file_hash,
                    indexed_at=excluded.indexed_at
                """,
                (
                    reg.doc_id,
                    reg.nomor,
                    reg.jenis_aturan,
                    reg.tahun,
                    reg.tentang,
                    reg.rumpun,
                    1 if reg.is_sdsn else 0,
                    reg.status_berlaku,
                    json.dumps(reg.relasi, ensure_ascii=False),
                    reg.url_sumber,
                    getattr(reg, "pdf_url", "") or "",
                    getattr(reg, "tingkat_indeks", "lengkap") or "lengkap",
                    reg.catatan,
                    reg.file_path,
                    reg.file_hash,
                    now,
                ),
            )

            for art in reg.articles:
                kode_list = getattr(art, "kode_dokumen", []) or []
                conn.execute(
                    """
                    INSERT INTO articles (
                        article_id, doc_id, bab, bagian, paragraf,
                        pasal_num, pasal_label, full_text,
                        page_start, page_end, cross_refs_json, kode_dokumen_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        art.article_id,
                        art.doc_id,
                        art.bab,
                        art.bagian,
                        art.paragraf,
                        art.pasal_num,
                        art.pasal_label,
                        art.full_text,
                        art.page_start,
                        art.page_end,
                        json.dumps(art.cross_refs, ensure_ascii=False),
                        json.dumps(kode_list, ensure_ascii=False),
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO articles_fts (
                        article_id, doc_id, nomor, rumpun, tentang, bab, pasal_label, kode_dokumen, full_text
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        art.article_id,
                        art.doc_id,
                        reg.nomor,
                        reg.rumpun,
                        reg.tentang,
                        art.bab,
                        art.pasal_label,
                        " ".join(kode_list),
                        art.full_text,
                    ),
                )

        chunk_count = 0
        if embedder is not None:
            col = self._get_collection()
            try:
                col.delete(where={"doc_id": reg.doc_id})
            except Exception:
                pass

            ids: list[str] = []
            docs: list[str] = []
            metas: list[dict[str, Any]] = []
            for art in reg.articles:
                for chunk_id, chunk_text in split_article_for_embedding(
                    reg, art, max_chars=max_chunk_chars
                ):
                    ids.append(chunk_id)
                    docs.append(chunk_text)
                    metas.append(
                        {
                            "article_id": art.article_id,
                            "doc_id": reg.doc_id,
                            "nomor": reg.nomor,
                            "jenis_aturan": reg.jenis_aturan,
                            "tahun": int(reg.tahun) if reg.tahun is not None else -1,
                            "rumpun": reg.rumpun,
                            "status_berlaku": reg.status_berlaku,
                            "is_sdsn": bool(reg.is_sdsn),
                            "pasal_num": art.pasal_num,
                        }
                    )

            if ids:
                embeddings = embedder.embed_documents(docs)
                batch_size = 100
                for start in range(0, len(ids), batch_size):
                    end = start + batch_size
                    col.upsert(
                        ids=ids[start:end],
                        embeddings=embeddings[start:end],
                        documents=docs[start:end],
                        metadatas=metas[start:end],
                    )
                chunk_count = len(ids)

        return chunk_count

    def _row_to_reg(self, row: sqlite3.Row) -> dict[str, Any]:
        rel = json.loads(row["relasi_json"] or "{}")
        for k in ("mengubah", "mencabut", "diubah_oleh", "dicabut_oleh"):
            rel.setdefault(k, [])
        return {
            "doc_id": row["doc_id"],
            "nomor": row["nomor"],
            "jenis_aturan": row["jenis_aturan"],
            "tahun": row["tahun"],
            "tentang": row["tentang"],
            "rumpun": row["rumpun"],
            "is_sdsn": bool(row["is_sdsn"]),
            "status_berlaku": row["status_berlaku"],
            "relasi": rel,
            "url_sumber": row["url_sumber"],
            "pdf_url": row["pdf_url"] if "pdf_url" in row.keys() else "",
            "tingkat_indeks": row["tingkat_indeks"] if "tingkat_indeks" in row.keys() else "lengkap",
            "catatan": row["catatan"],
            "file_path": row["file_path"],
            "indexed_at": row["indexed_at"],
        }

    def upsert_catalog_entry(self, entry: dict[str, Any]) -> str:
        """Simpan metadata katalog DJBC tanpa menimpa peraturan yang sudah diindeks lengkap (full-text)."""
        from .parser import extract_kode_dokumen, normalize_doc_id

        nomor = str(entry.get("nomor", "")).strip()
        jenis = str(entry.get("jenis_aturan", "LAINNYA")).strip().upper()
        tahun = int(entry["tahun"]) if entry.get("tahun") is not None else None
        tentang = str(entry.get("tentang", "")).strip() or nomor
        rumpun = str(entry.get("rumpun", "Kepabeanan & Cukai Umum")).strip()
        status = str(entry.get("status_berlaku", "berlaku")).strip().lower()
        url_sumber = str(entry.get("url_sumber", "")).strip()
        pdf_url = str(entry.get("pdf_url", "")).strip()
        isi_singkat = str(entry.get("isi_singkat", "")).strip()
        hal = str(entry.get("hal_yang_diatur", "")).strip()
        catatan = str(entry.get("catatan", "")).strip()
        relasi = entry.get("relasi") or {
            "mengubah": [],
            "mencabut": [],
            "diubah_oleh": [],
            "dicabut_oleh": [],
        }

        doc_id = str(entry.get("doc_id") or normalize_doc_id(nomor, jenis, tahun, nomor)).strip()
        nomor_norm = _normalize_key(nomor)
        doc_norm = _normalize_key(doc_id)

        with self._connect() as conn:
            existing = conn.execute(
                "SELECT doc_id, nomor, url_sumber, pdf_url, tingkat_indeks FROM regulations"
            ).fetchall()
            matched_row = None
            for row in existing:
                if (
                    row["doc_id"] == doc_id
                    or _normalize_key(row["doc_id"]) == doc_norm
                    or _normalize_key(row["nomor"]) == nomor_norm
                ):
                    matched_row = row
                    break

            if matched_row is not None and matched_row["tingkat_indeks"] == "lengkap":
                new_url = matched_row["url_sumber"] or url_sumber
                new_pdf = matched_row["pdf_url"] or pdf_url
                if new_url != matched_row["url_sumber"] or new_pdf != matched_row["pdf_url"]:
                    conn.execute(
                        "UPDATE regulations SET url_sumber = ?, pdf_url = ? WHERE doc_id = ?",
                        (new_url, new_pdf, matched_row["doc_id"]),
                    )
                return "enriched"

            target_doc_id = matched_row["doc_id"] if matched_row is not None else doc_id
            now = datetime.now(timezone.utc).isoformat()
            full_text = "\n".join(
                part
                for part in [
                    f"{jenis} {nomor} tentang {tentang}",
                    f"Hal yang diatur: {hal}" if hal else "",
                    isi_singkat if isi_singkat and isi_singkat != tentang else "",
                    f"Status: {status}",
                ]
                if part
            )
            kode_list = extract_kode_dokumen(full_text)
            art_id = f"{target_doc_id}::RINGKASAN"

            conn.execute("DELETE FROM articles_fts WHERE doc_id = ?", (target_doc_id,))
            conn.execute("DELETE FROM articles WHERE doc_id = ?", (target_doc_id,))
            conn.execute(
                """
                INSERT INTO regulations (
                    doc_id, nomor, jenis_aturan, tahun, tentang, rumpun,
                    is_sdsn, status_berlaku, relasi_json, url_sumber,
                    pdf_url, tingkat_indeks,
                    catatan, file_path, file_hash, indexed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'katalog', ?, ?, ?, ?)
                ON CONFLICT(doc_id) DO UPDATE SET
                    nomor=excluded.nomor,
                    jenis_aturan=excluded.jenis_aturan,
                    tahun=excluded.tahun,
                    tentang=excluded.tentang,
                    rumpun=excluded.rumpun,
                    status_berlaku=excluded.status_berlaku,
                    relasi_json=excluded.relasi_json,
                    url_sumber=excluded.url_sumber,
                    pdf_url=excluded.pdf_url,
                    tingkat_indeks='katalog',
                    catatan=excluded.catatan,
                    indexed_at=excluded.indexed_at
                """,
                (
                    target_doc_id,
                    nomor,
                    jenis,
                    tahun,
                    tentang,
                    rumpun,
                    0,
                    status,
                    json.dumps(relasi, ensure_ascii=False),
                    url_sumber,
                    pdf_url,
                    catatan,
                    f"katalog:{url_sumber}",
                    "",
                    now,
                ),
            )
            conn.execute(
                """
                INSERT INTO articles (
                    article_id, doc_id, bab, bagian, paragraf,
                    pasal_num, pasal_label, full_text,
                    page_start, page_end, cross_refs_json, kode_dokumen_json
                ) VALUES (?, ?, 'KATALOG', '', '', 'RINGKASAN', 'Ringkasan Katalog DJBC', ?, 1, 1, '[]', ?)
                """,
                (art_id, target_doc_id, full_text, json.dumps(kode_list, ensure_ascii=False)),
            )
            conn.execute(
                """
                INSERT INTO articles_fts (
                    article_id, doc_id, nomor, rumpun, tentang, bab, pasal_label, kode_dokumen, full_text
                ) VALUES (?, ?, ?, ?, ?, 'KATALOG', 'Ringkasan Katalog DJBC', ?, ?)
                """,
                (art_id, target_doc_id, nomor, rumpun, tentang, " ".join(kode_list), full_text),
            )
            return "cataloged"

    def list_regulations(
        self,
        jenis: str | None = None,
        tahun: int | None = None,
        status: str | None = None,
        rumpun: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if jenis:
            clauses.append("UPPER(jenis_aturan) = ?")
            params.append(jenis.strip().upper())
        if tahun is not None:
            clauses.append("tahun = ?")
            params.append(int(tahun))
        if status:
            clauses.append("LOWER(status_berlaku) = ?")
            params.append(status.strip().lower())
        if rumpun:
            clauses.append("LOWER(rumpun) LIKE ?")
            params.append(f"%{rumpun.strip().lower()}%")

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM regulations {where_sql} ORDER BY rumpun, tahun DESC, nomor",
                params,
            ).fetchall()
            out = []
            for row in rows:
                d = self._row_to_reg(row)
                cnt = conn.execute(
                    "SELECT COUNT(*) AS c FROM articles WHERE doc_id = ?",
                    (d["doc_id"],),
                ).fetchone()["c"]
                d["jumlah_pasal"] = int(cnt)
                out.append(d)
            return out

    def list_rumpun(self) -> list[dict[str, Any]]:
        """Ringkasan cakupan rumpun peraturan Bea dan Cukai yang telah terindeks."""
        groups: dict[str, dict[str, Any]] = {}
        for reg in self.list_regulations():
            key = reg["rumpun"] or "Kepabeanan & Cukai Umum"
            entry = groups.setdefault(
                key,
                {
                    "rumpun": key,
                    "total_peraturan": 0,
                    "jumlah_pmk": 0,
                    "jumlah_per": 0,
                    "berlaku": 0,
                    "diubah": 0,
                    "dicabut": 0,
                    "lengkap": 0,
                    "katalog": 0,
                    "daftar_nomor": [],
                },
            )
            entry["total_peraturan"] += 1
            if reg["jenis_aturan"].upper() == "PMK":
                entry["jumlah_pmk"] += 1
            elif reg["jenis_aturan"].upper() == "PER":
                entry["jumlah_per"] += 1
            status = reg["status_berlaku"]
            if status in ("berlaku", "diubah", "dicabut"):
                entry[status] += 1
            if reg.get("tingkat_indeks", "lengkap") == "lengkap":
                entry["lengkap"] += 1
            else:
                entry["katalog"] += 1
            entry["daftar_nomor"].append(reg["nomor"])
        return sorted(groups.values(), key=lambda x: (-x["total_peraturan"], x["rumpun"]))

    def find_regulation(self, nomor_peraturan: str) -> list[dict[str, Any]]:
        """Cari peraturan secara fleksibel (mis. 'PMK 131/2018', '131/PMK.04/2018', 'PER-7/BC/2021')."""
        needle = nomor_peraturan.strip()
        if not needle:
            return []
        needle_norm = _normalize_key(needle)
        needle_digits = _extract_digits(needle)
        needle_jenis = ""
        for code in ("PMK", "KMK", "PER", "KEP", "SE", "PERPRES", "PP", "UU"):
            if code in needle.upper():
                needle_jenis = code
                break

        scored: list[tuple[int, dict[str, Any]]] = []
        for reg in self.list_regulations():
            score = 0
            doc_norm = _normalize_key(reg["doc_id"])
            num_norm = _normalize_key(reg["nomor"])
            if needle_norm == doc_norm or needle_norm == num_norm:
                score = 100
            elif needle_norm in doc_norm or needle_norm in num_norm:
                score = 80
            else:
                reg_digits = _extract_digits(reg["nomor"])
                if needle_digits and needle_digits[0] in reg_digits:
                    if len(needle_digits) >= 2 and needle_digits[-1] in reg_digits:
                        score = 65
                        if needle_jenis and reg["jenis_aturan"].upper() == needle_jenis:
                            score = 75
                    elif needle_jenis and reg["jenis_aturan"].upper() == needle_jenis:
                        score = 40
            if score > 0:
                if reg["is_sdsn"]:
                    score += 5
                if reg["status_berlaku"] == "berlaku":
                    score += 3
                scored.append((score, reg))

        scored.sort(key=lambda item: (-item[0], -(item[1]["tahun"] or 0)))
        return [item[1] for item in scored]

    def sync_relations_and_statuses(self) -> dict[str, Any]:
        """Petakan ulang relasi mengubah/mencabut & status berlaku secara aman dari teks & judul."""
        from .parser import (
            _REL_PARTIAL_TAIL_RE,
            _REL_REVOKED_PHRASE_RE,
            _REL_TOKEN_RE,
            _extract_tokens_before_tentang,
        )

        with self._connect() as conn:
            reg_rows = conn.execute("SELECT * FROM regulations").fetchall()
            regs = [self._row_to_reg(r) for r in reg_rows]

            by_doc: dict[str, dict[str, Any]] = {r["doc_id"]: r for r in regs}
            canon_to_docs: dict[tuple[str, str, int], list[str]] = {}
            for r in regs:
                key = _canonical_reg_key(r["nomor"])
                if key is not None:
                    canon_to_docs.setdefault(key, []).append(r["doc_id"])

            def _can_affect(actor: dict[str, Any], target: dict[str, Any], is_revoke: bool) -> bool:
                if actor["doc_id"] == target["doc_id"]:
                    return False
                a_key = _canonical_reg_key(actor["nomor"])
                t_key = _canonical_reg_key(target["nomor"])
                if a_key is not None and t_key is not None and a_key == t_key:
                    return False
                a_rank = _HIERARCHY_RANK.get(actor["jenis_aturan"].upper(), 0)
                t_rank = _HIERARCHY_RANK.get(target["jenis_aturan"].upper(), 0)
                if is_revoke and a_rank < t_rank:
                    return False
                if actor.get("tahun") is not None and target.get("tahun") is not None:
                    if int(actor["tahun"]) < int(target["tahun"]):
                        return False
                return True

            # Reset relasi agar hasil selalu deterministik dan bebas false positive lama
            new_relasi: dict[str, dict[str, list[str]]] = {
                r["doc_id"]: {"mengubah": [], "mencabut": [], "diubah_oleh": [], "dicabut_oleh": []}
                for r in regs
            }

            def _add_unique(lst: list[str], val: str) -> None:
                if val and val not in lst:
                    lst.append(val)

            def _resolve_and_link(actor: dict[str, Any], raw_tok: str, is_revoke: bool) -> None:
                t_key = _canonical_reg_key(raw_tok)
                if t_key is None:
                    return
                target_ids = canon_to_docs.get(t_key, [])
                if not target_ids:
                    return
                for tid in target_ids:
                    target = by_doc[tid]
                    if not _can_affect(actor, target, is_revoke=is_revoke):
                        continue
                    if is_revoke:
                        _add_unique(new_relasi[actor["doc_id"]]["mencabut"], target["nomor"])
                        _add_unique(new_relasi[tid]["dicabut_oleh"], actor["nomor"])
                    else:
                        _add_unique(new_relasi[actor["doc_id"]]["mengubah"], target["nomor"])
                        _add_unique(new_relasi[tid]["diubah_oleh"], actor["nomor"])

            # 1. Analisis judul (tentang) dengan penjagaan ketat:
            #    - "Pencabutan ..." di awal judul -> mencabut
            #    - "Perubahan ... atas ..." di awal judul -> mengubah
            for actor in regs:
                tentang = (actor.get("tentang") or "").strip()
                if re.match(r"(?i)^pencabutan\b", tentang):
                    for tok in _extract_tokens_before_tentang(tentang):
                        _resolve_and_link(actor, tok, is_revoke=True)
                elif re.match(r"(?i)^perubahan\b", tentang):
                    m_t = re.search(r"(?i)\btentang\b", tentang)
                    scoped = tentang[: m_t.start()] if m_t else tentang
                    for tok in _REL_TOKEN_RE.findall(scoped):
                        _resolve_and_link(actor, tok, is_revoke=False)

            # 2. Analisis klausul "dicabut dan dinyatakan tidak berlaku" pada seluruh artikel lengkap
            art_rows = conn.execute(
                """
                SELECT a.doc_id, a.full_text
                FROM articles a
                JOIN regulations r ON r.doc_id = a.doc_id
                WHERE r.tingkat_indeks = 'lengkap'
                  AND lower(a.full_text) LIKE '%dicabut dan dinyatakan tidak berlaku%'
                """
            ).fetchall()

            for row in art_rows:
                actor = by_doc.get(row["doc_id"])
                if actor is None:
                    continue
                text = row["full_text"] or ""
                for m in _REL_REVOKED_PHRASE_RE.finditer(text):
                    start = max(0, m.start() - 1200)
                    chunk = text[start : m.start()]
                    p_idx = chunk.lower().rfind("pada saat ")
                    if p_idx >= 0:
                        chunk = chunk[p_idx:]
                    tail_chk = chunk[-250:]
                    is_partial = bool(_REL_PARTIAL_TAIL_RE.search(tail_chk))
                    for tok in _extract_tokens_before_tentang(chunk):
                        _resolve_and_link(actor, tok, is_revoke=not is_partial)

            # 3. Tentukan status akhir dan simpan dalam satu transaksi
            counts = {"berlaku": 0, "diubah": 0, "dicabut": 0}
            dicabut_list: list[dict[str, Any]] = []
            diubah_list: list[dict[str, Any]] = []
            for r in regs:
                did = r["doc_id"]
                rel = new_relasi[did]
                if rel["dicabut_oleh"]:
                    status = "dicabut"
                elif rel["diubah_oleh"]:
                    status = "diubah"
                else:
                    status = "berlaku"
                counts[status] += 1
                conn.execute(
                    "UPDATE regulations SET status_berlaku = ?, relasi_json = ? WHERE doc_id = ?",
                    (status, json.dumps(rel, ensure_ascii=False), did),
                )
                if status == "dicabut":
                    dicabut_list.append(
                        {
                            "doc_id": did,
                            "nomor": r["nomor"],
                            "jenis_aturan": r["jenis_aturan"],
                            "tahun": r["tahun"],
                            "tingkat_indeks": r["tingkat_indeks"],
                            "dicabut_oleh": rel["dicabut_oleh"],
                        }
                    )
                elif status == "diubah":
                    diubah_list.append(
                        {
                            "doc_id": did,
                            "nomor": r["nomor"],
                            "jenis_aturan": r["jenis_aturan"],
                            "tahun": r["tahun"],
                            "tingkat_indeks": r["tingkat_indeks"],
                            "diubah_oleh": rel["diubah_oleh"],
                        }
                    )
            conn.commit()

        dicabut_list.sort(key=lambda x: (x["tahun"] or 0, x["nomor"]))
        diubah_list.sort(key=lambda x: (x["tahun"] or 0, x["nomor"]))
        return {
            "total": len(regs),
            "counts": counts,
            "dicabut": dicabut_list,
            "diubah": diubah_list,
        }

    def prune_revoked_documents(
        self,
        pdf_dir: Path,
        docs_dir: Path,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Hapus teks pasal, Markdown, dan PDF peraturan DICABUT (tanpa menghapus metadata)."""
        import urllib.parse

        def _pdf_name_from_url(pdf_url: str, doc_id: str) -> str:
            if not pdf_url:
                return f"{doc_id}.pdf"
            base = urllib.parse.unquote(pdf_url.rsplit("/", 1)[-1])
            base = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("_")
            if not base.lower().endswith(".pdf"):
                base += ".pdf"
            return base

        pdf_dir = Path(pdf_dir)
        docs_dir = Path(docs_dir)
        db_size_before = self.db_path.stat().st_size if self.db_path.exists() else 0

        with self._connect() as conn:
            all_rows = [self._row_to_reg(r) for r in conn.execute("SELECT * FROM regulations").fetchall()]

        revoked = [r for r in all_rows if r["status_berlaku"] == "dicabut"]
        active = [r for r in all_rows if r["status_berlaku"] != "dicabut"]

        # Lindungi semua file PDF yang masih direferensikan peraturan aktif (berlaku/diubah)
        protected_pdfs: set[str] = set()
        for r in active:
            fp = r.get("file_path") or ""
            if fp and not fp.startswith("katalog:"):
                protected_pdfs.add(Path(fp).name.lower())
            if r.get("pdf_url"):
                protected_pdfs.add(_pdf_name_from_url(r["pdf_url"], r["doc_id"]).lower())

        removed_articles = 0
        removed_md_files = 0
        removed_md_bytes = 0
        removed_pdf_files = 0
        removed_pdf_bytes = 0
        skipped_shared_pdfs: list[str] = []
        pruned_items: list[dict[str, Any]] = []

        for r in revoked:
            did = r["doc_id"]
            item_info: dict[str, Any] = {
                "doc_id": did,
                "nomor": r["nomor"],
                "dicabut_oleh": r["relasi"].get("dicabut_oleh", []),
                "pdf_deleted": False,
                "md_deleted": False,
            }

            # Cek Markdown
            md_path = docs_dir / f"{did}.md"
            if md_path.exists():
                sz = md_path.stat().st_size
                removed_md_files += 1
                removed_md_bytes += sz
                item_info["md_deleted"] = True
                if not dry_run:
                    md_path.unlink(missing_ok=True)

            # Cek PDF (hanya jika tidak dipakai bersama oleh peraturan aktif)
            candidate_pdfs: list[Path] = []
            fp = r.get("file_path") or ""
            if fp and not fp.startswith("katalog:"):
                candidate_pdfs.append(pdf_dir / Path(fp).name)
            if r.get("pdf_url"):
                candidate_pdfs.append(pdf_dir / _pdf_name_from_url(r["pdf_url"], did))

            seen_cand: set[str] = set()
            for cand in candidate_pdfs:
                key = cand.name.lower()
                if key in seen_cand:
                    continue
                seen_cand.add(key)
                if not cand.exists():
                    continue
                if key in protected_pdfs:
                    skipped_shared_pdfs.append(cand.name)
                    continue
                sz = cand.stat().st_size
                removed_pdf_files += 1
                removed_pdf_bytes += sz
                item_info["pdf_deleted"] = True
                if not dry_run:
                    cand.unlink(missing_ok=True)

            pruned_items.append(item_info)

        # Hapus artikel & FTS untuk seluruh dokumen dicabut, pertahankan 1 baris metadata
        with self._connect() as conn:
            for r in revoked:
                did = r["doc_id"]
                cnt = conn.execute("SELECT COUNT(*) FROM articles WHERE doc_id = ?", (did,)).fetchone()[0]
                removed_articles += int(cnt)
                if not dry_run:
                    conn.execute("DELETE FROM articles_fts WHERE doc_id = ?", (did,))
                    conn.execute("DELETE FROM articles WHERE doc_id = ?", (did,))
                    conn.execute(
                        """
                        UPDATE regulations
                        SET tingkat_indeks = 'katalog',
                            file_path = ?,
                            file_hash = ''
                        WHERE doc_id = ?
                        """,
                        (f"katalog:{r.get('url_sumber', '')}", did),
                    )
            if not dry_run:
                conn.commit()

        # Hapus vektor ChromaDB jika sudah ada
        if not dry_run and revoked and self.chroma_dir.exists() and self.chroma_count() > 0:
            col = self._get_collection()
            for r in revoked:
                try:
                    col.delete(where={"doc_id": r["doc_id"]})
                except Exception:
                    pass

        if not dry_run:
            # VACUUM butuh koneksi tanpa transaksi terbuka & di luar WAL aktif
            vconn = sqlite3.connect(str(self.db_path), isolation_level=None)
            try:
                vconn.execute("VACUUM;")
                vconn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            finally:
                vconn.close()

        db_size_after = self.db_path.stat().st_size if self.db_path.exists() else 0
        return {
            "dry_run": dry_run,
            "revoked_count": len(revoked),
            "removed_articles": removed_articles,
            "removed_md_files": removed_md_files,
            "removed_md_mb": round(removed_md_bytes / 1024 / 1024, 2),
            "removed_pdf_files": removed_pdf_files,
            "removed_pdf_mb": round(removed_pdf_bytes / 1024 / 1024, 2),
            "skipped_shared_pdfs": sorted(set(skipped_shared_pdfs)),
            "db_size_before_mb": round(db_size_before / 1024 / 1024, 2),
            "db_size_after_mb": round(db_size_after / 1024 / 1024, 2),
            "pruned": pruned_items,
        }

    def _collect_reverse_relations(self, target_reg: dict[str, Any]) -> dict[str, list[str]]:
        rel = {k: list(target_reg["relasi"].get(k, [])) for k in ("mengubah", "mencabut", "diubah_oleh", "dicabut_oleh")}
        target_norm = _normalize_key(target_reg["nomor"])
        target_doc_norm = _normalize_key(target_reg["doc_id"])

        for other in self.list_regulations():
            if other["doc_id"] == target_reg["doc_id"]:
                continue
            for m_ref in other["relasi"].get("mengubah", []):
                m_norm = _normalize_key(m_ref)
                if m_norm in {target_norm, target_doc_norm}:
                    if other["nomor"] not in rel["diubah_oleh"]:
                        rel["diubah_oleh"].append(other["nomor"])
            for c_ref in other["relasi"].get("mencabut", []):
                c_norm = _normalize_key(c_ref)
                if c_norm in {target_norm, target_doc_norm}:
                    if other["nomor"] not in rel["dicabut_oleh"]:
                        rel["dicabut_oleh"].append(other["nomor"])
        return rel

    def get_status(self, nomor_peraturan: str) -> dict[str, Any]:
        matches = self.find_regulation(nomor_peraturan)
        if not matches:
            return {
                "found": False,
                "message": f"Peraturan '{nomor_peraturan}' tidak ditemukan di basis data peraturan lokal.",
            }
        reg = matches[0]
        rel = self._collect_reverse_relations(reg)
        reg_with_rel = dict(reg)
        reg_with_rel["relasi"] = rel
        return {
            "found": True,
            "doc_id": reg["doc_id"],
            "nomor": reg["nomor"],
            "jenis_aturan": reg["jenis_aturan"],
            "tahun": reg["tahun"],
            "tentang": reg["tentang"],
            "rumpun": reg["rumpun"],
            "is_sdsn": reg["is_sdsn"],
            "status_berlaku": reg["status_berlaku"],
            "relasi": rel,
            "warning": _status_warning(reg_with_rel),
            "catatan": reg["catatan"],
            "url_sumber": reg["url_sumber"],
            "pdf_url": reg.get("pdf_url", ""),
            "tingkat_indeks": reg.get("tingkat_indeks", "lengkap"),
        }

    def get_article(
        self,
        nomor_peraturan: str,
        nomor_pasal: str,
        include_refs: bool = False,
    ) -> dict[str, Any]:
        matches = self.find_regulation(nomor_peraturan)
        if not matches:
            return {
                "found": False,
                "message": f"Peraturan '{nomor_peraturan}' tidak ditemukan di basis data peraturan lokal.",
            }
        reg = matches[0]
        rel = self._collect_reverse_relations(reg)
        reg["relasi"] = rel

        clean_pasal = re.sub(r"(?i)^pasal\s+", "", nomor_pasal.strip()).upper()
        candidates = _roman_alias(clean_pasal)

        with self._connect() as conn:
            rows: list[sqlite3.Row] = []
            for cand in candidates:
                rows = conn.execute(
                    "SELECT * FROM articles WHERE doc_id = ? AND UPPER(pasal_num) = ? ORDER BY page_start, article_id",
                    (reg["doc_id"], cand),
                ).fetchall()
                if rows:
                    break

            if not rows:
                if reg.get("tingkat_indeks") == "katalog" and reg.get("pdf_url"):
                    return {
                        "found": False,
                        "needs_download": True,
                        "doc_id": reg["doc_id"],
                        "nomor": reg["nomor"],
                        "pdf_url": reg.get("pdf_url", ""),
                        "url_sumber": reg.get("url_sumber", ""),
                        "message": (
                            f"{reg['nomor']} baru terindeks di tingkat KATALOG (ringkasan). "
                            f"Panggil unduh_dan_indeks_peraturan('{reg['nomor']}') untuk mengunduh PDF "
                            f"dan mengindeks seluruh Pasal/Ayat sebelum membaca Pasal {clean_pasal}."
                        ),
                    }
                return {
                    "found": False,
                    "doc_id": reg["doc_id"],
                    "nomor": reg["nomor"],
                    "message": f"Pasal {clean_pasal} tidak ditemukan dalam {reg['nomor']}.",
                }

            main = rows[0]
            cross_refs = json.loads(main["cross_refs_json"] or "[]")
            result: dict[str, Any] = {
                "found": True,
                "doc_id": reg["doc_id"],
                "nomor": reg["nomor"],
                "jenis_aturan": reg["jenis_aturan"],
                "tahun": reg["tahun"],
                "tentang": reg["tentang"],
                "rumpun": reg["rumpun"],
                "is_sdsn": reg["is_sdsn"],
                "status_berlaku": reg["status_berlaku"],
                "status_warning": _status_warning(reg),
                "catatan": reg["catatan"],
                "url_sumber": reg["url_sumber"],
                "pdf_url": reg.get("pdf_url", ""),
                "tingkat_indeks": reg.get("tingkat_indeks", "lengkap"),
                "article_id": main["article_id"],
                "bab": main["bab"],
                "bagian": main["bagian"],
                "paragraf": main["paragraf"],
                "pasal_num": main["pasal_num"],
                "pasal_label": main["pasal_label"],
                "page_start": main["page_start"],
                "page_end": main["page_end"],
                "full_text": main["full_text"],
                "cross_refs": cross_refs,
                "kode_dokumen": json.loads(main["kode_dokumen_json"] or "[]"),
            }

            if len(rows) > 1:
                result["duplikat_pasal_lain"] = [
                    {
                        "article_id": r["article_id"],
                        "page_start": r["page_start"],
                        "page_end": r["page_end"],
                        "full_text": r["full_text"],
                    }
                    for r in rows[1:3]
                ]

            # Cek otomatis peraturan perubahan (Lex Posterior)
            perubahan_terkait: list[dict[str, Any]] = []
            for amender_num in rel.get("diubah_oleh", []):
                am_matches = self.find_regulation(amender_num)
                if not am_matches:
                    continue
                am_reg = am_matches[0]
                am_rows = conn.execute(
                    "SELECT * FROM articles WHERE doc_id = ? AND UPPER(pasal_num) = ? ORDER BY page_start",
                    (am_reg["doc_id"], clean_pasal),
                ).fetchall()
                for am_row in am_rows[:2]:
                    perubahan_terkait.append(
                        {
                            "nomor_perubahan": am_reg["nomor"],
                            "tahun": am_reg["tahun"],
                            "status_berlaku": am_reg["status_berlaku"],
                            "pasal_label": am_row["pasal_label"],
                            "page_start": am_row["page_start"],
                            "page_end": am_row["page_end"],
                            "full_text": am_row["full_text"],
                        }
                    )

            if perubahan_terkait:
                perubahan_terkait.sort(key=lambda x: -(x["tahun"] or 0))
                result["perubahan_terkait"] = perubahan_terkait
                result["lex_posterior_warning"] = (
                    f"PERINGATAN LEX POSTERIOR: Pasal {clean_pasal} pada {reg['nomor']} juga ditemukan "
                    f"di peraturan perubahan ({', '.join(dict.fromkeys(p['nomor_perubahan'] for p in perubahan_terkait))}). "
                    "Wajib kutip bunyi terbaru dan gunakan notasi jo."
                )

            if include_refs and cross_refs:
                ref_articles: list[dict[str, Any]] = []
                for ref_num in cross_refs[:5]:
                    ref_row = conn.execute(
                        "SELECT article_id, pasal_num, pasal_label, bab, page_start, page_end, full_text "
                        "FROM articles WHERE doc_id = ? AND UPPER(pasal_num) = ? ORDER BY page_start LIMIT 1",
                        (reg["doc_id"], ref_num.upper()),
                    ).fetchone()
                    if ref_row:
                        ref_articles.append(dict(ref_row))
                result["rujukan_pasal"] = ref_articles

            return result

    def search_hybrid(
        self,
        query: str,
        embedder: Any | None = None,
        tahun: int | None = None,
        jenis: str | None = None,
        rumpun: str | None = None,
        kode_dokumen: str | None = None,
        hanya_berlaku: bool = False,
        limit: int = 5,
    ) -> dict[str, Any]:
        """Pencarian hybrid SQLite FTS5 BM25 + ChromaDB Cosine dengan Reciprocal Rank Fusion."""
        limit = max(1, min(int(limit), 20))
        notes: list[str] = []
        fetch_k = max(25, limit * 5)
        jenis_list = [j.strip().upper() for j in (jenis or "").split(",") if j.strip()]
        kode_norm = re.sub(r"\s+", " ", (kode_dokumen or "").upper().strip())
        if kode_norm.startswith("BC") and not kode_norm.startswith("BC "):
            kode_norm = "BC " + kode_norm[2:].strip()

        # 1. Keyword search (SQLite FTS5)
        fts_hits: list[str] = []
        effective_query = f"{query} {kode_norm}".strip() if kode_norm else query
        fts_query = sanitize_fts_query(effective_query)
        if fts_query:
            clauses = ["articles_fts MATCH ?"]
            params: list[Any] = [fts_query]
            if tahun is not None:
                clauses.append("r.tahun = ?")
                params.append(int(tahun))
            if jenis_list:
                ph = ",".join("?" for _ in jenis_list)
                clauses.append(f"UPPER(r.jenis_aturan) IN ({ph})")
                params.extend(jenis_list)
            if rumpun:
                clauses.append("LOWER(r.rumpun) LIKE ?")
                params.append(f"%{rumpun.strip().lower()}%")
            if hanya_berlaku:
                clauses.append("r.status_berlaku = 'berlaku'")
            if kode_norm:
                clauses.append("UPPER(a.kode_dokumen_json) LIKE ?")
                params.append(f"%{kode_norm}%")

            sql = f"""
                SELECT a.article_id, bm25(articles_fts) AS rank_score
                FROM articles_fts
                JOIN articles a ON a.article_id = articles_fts.article_id
                JOIN regulations r ON r.doc_id = a.doc_id
                WHERE {' AND '.join(clauses)}
                ORDER BY rank_score ASC
                LIMIT ?
            """
            params.append(fetch_k)
            with self._connect() as conn:
                rows = conn.execute(sql, params).fetchall()
                fts_hits = [str(r["article_id"]) for r in rows]

        # 2. Semantic search (ChromaDB + Gemini Embedding)
        vec_hits: list[str] = []
        mode = "keyword_only"
        if embedder is not None and self.chroma_count() > 0:
            try:
                q_vec = embedder.embed_query(effective_query)
                where_parts: list[dict[str, Any]] = []
                if tahun is not None:
                    where_parts.append({"tahun": int(tahun)})
                if len(jenis_list) == 1:
                    where_parts.append({"jenis_aturan": jenis_list[0]})
                elif len(jenis_list) > 1:
                    where_parts.append({"jenis_aturan": {"$in": jenis_list}})
                if hanya_berlaku:
                    where_parts.append({"status_berlaku": "berlaku"})

                where_filter: dict[str, Any] | None = None
                if len(where_parts) == 1:
                    where_filter = where_parts[0]
                elif len(where_parts) > 1:
                    where_filter = {"$and": where_parts}

                col = self._get_collection()
                res = col.query(
                    query_embeddings=[q_vec],
                    n_results=fetch_k,
                    where=where_filter,
                    include=["metadatas"],
                )
                metas_list = (res.get("metadatas") or [[]])[0]
                seen_vec: set[str] = set()
                for m in metas_list:
                    if not m:
                        continue
                    if rumpun and rumpun.strip().lower() not in str(m.get("rumpun", "")).lower():
                        continue
                    aid = str(m.get("article_id", ""))
                    if aid and aid not in seen_vec:
                        seen_vec.add(aid)
                        vec_hits.append(aid)
                mode = "hybrid"
            except Exception as exc:
                notes.append(f"Pencarian semantik dilewati (fallback keyword): {exc}")
                mode = "keyword_only"
        elif embedder is None:
            notes.append("Mode keyword-only aktif (GEMINI_API_KEY tidak tersedia atau dinonaktifkan).")
        else:
            notes.append("Indeks vektor ChromaDB belum terisi; menggunakan pencarian kata kunci FTS5.")

        # 3. Reciprocal Rank Fusion (RRF)
        rrf_scores: dict[str, float] = {}
        sources: dict[str, set[str]] = {}
        k = 60
        for rank, aid in enumerate(fts_hits, start=1):
            rrf_scores[aid] = rrf_scores.get(aid, 0.0) + 1.0 / (k + rank)
            sources.setdefault(aid, set()).add("fts5")
        for rank, aid in enumerate(vec_hits, start=1):
            rrf_scores[aid] = rrf_scores.get(aid, 0.0) + 1.0 / (k + rank)
            sources.setdefault(aid, set()).add("vector")

        if not rrf_scores:
            return {"mode": mode, "total": 0, "notes": notes, "results": []}

        # Ambil detail artikel dan beri bobot SDSN / status berlaku / Lex Posterior
        placeholders = ",".join("?" for _ in rrf_scores)
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT a.*, r.nomor, r.jenis_aturan, r.tahun, r.tentang, r.rumpun,
                       r.is_sdsn, r.status_berlaku, r.relasi_json, r.url_sumber, r.pdf_url, r.tingkat_indeks, r.catatan
                FROM articles a
                JOIN regulations r ON r.doc_id = a.doc_id
                WHERE a.article_id IN ({placeholders})
                """,
                list(rrf_scores.keys()),
            ).fetchall()

        results: list[dict[str, Any]] = []
        for row in rows:
            kode_list = json.loads(row["kode_dokumen_json"] or "[]")
            if kode_norm and kode_norm not in {c.upper() for c in kode_list}:
                continue
            aid = str(row["article_id"])
            score = rrf_scores[aid]
            is_sdsn = bool(row["is_sdsn"])
            status = str(row["status_berlaku"])
            rel = json.loads(row["relasi_json"] or "{}")
            for rk in ("mengubah", "mencabut", "diubah_oleh", "dicabut_oleh"):
                rel.setdefault(rk, [])

            if is_sdsn:
                score += 0.005
            if status == "berlaku":
                score += 0.003
            elif status == "dicabut":
                score -= 0.004

            reg_dict = {
                "nomor": row["nomor"],
                "status_berlaku": status,
                "relasi": rel,
            }
            results.append(
                {
                    "article_id": aid,
                    "doc_id": row["doc_id"],
                    "nomor": row["nomor"],
                    "jenis_aturan": row["jenis_aturan"],
                    "tahun": row["tahun"],
                    "tentang": row["tentang"],
                    "rumpun": row["rumpun"],
                    "is_sdsn": is_sdsn,
                    "status_berlaku": status,
                    "status_warning": _status_warning(reg_dict),
                    "bab": row["bab"],
                    "bagian": row["bagian"],
                    "paragraf": row["paragraf"],
                    "pasal_num": row["pasal_num"],
                    "pasal_label": row["pasal_label"],
                    "page_start": row["page_start"],
                    "page_end": row["page_end"],
                    "cross_refs": json.loads(row["cross_refs_json"] or "[]"),
                    "kode_dokumen": kode_list,
                    "snippet": _make_snippet(row["full_text"], query),
                    "url_sumber": row["url_sumber"],
                    "pdf_url": row["pdf_url"] if "pdf_url" in row.keys() else "",
                    "tingkat_indeks": row["tingkat_indeks"] if "tingkat_indeks" in row.keys() else "lengkap",
                    "catatan": row["catatan"],
                    "sources": sorted(sources.get(aid, set())),
                    "score": round(score, 6),
                }
            )

        results.sort(key=lambda x: (-x["score"], -(x["tahun"] or 0)))
        return {
            "mode": mode,
            "total": len(results),
            "notes": notes,
            "results": results[:limit],
        }
