<div align="center">

<img src="assets/banner.svg" alt="peraturan-beacukai — MCP Server &amp; Local Legal RAG Peraturan Bea dan Cukai DJBC" width="100%" />

<br />

<p>
  <a href="https://github.com/Novantama/peraturan-beacukai/stargazers">
    <img src="https://img.shields.io/github/stars/Novantama/peraturan-beacukai?style=for-the-badge&logo=github&color=F5B942&labelColor=0F2747" alt="GitHub Stars" />
  </a>
  <a href="https://www.python.org/">
    <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=for-the-badge&logo=python&logoColor=white&labelColor=0F2747" alt="Python 3.11+" />
  </a>
  <a href="#6-alat-mcp">
    <img src="https://img.shields.io/badge/MCP-Server-38BDF8?style=for-the-badge&logo=modelcontextprotocol&logoColor=white&labelColor=0F2747" alt="MCP Server" />
  </a>
  <a href="#mulai-cepat">
    <img src="https://img.shields.io/badge/SQLite-FTS5%20Lokal-34D399?style=for-the-badge&logo=sqlite&logoColor=white&labelColor=0F2747" alt="SQLite FTS5" />
  </a>
  <a href="#mulai-cepat">
    <img src="https://img.shields.io/badge/API%20Key-Tidak%20Perlu-10B981?style=for-the-badge&labelColor=0F2747" alt="Tanpa API Key" />
  </a>
  <a href="LICENSE">
    <img src="https://img.shields.io/badge/License-MIT-A78BFA?style=for-the-badge&labelColor=0F2747" alt="MIT License" />
  </a>
</p>

<h3>
  Basis data peraturan resmi <strong>Direktorat Jenderal Bea dan Cukai (DJBC)</strong><br />
  siap colok ke <strong>asisten AI Anda masing-masing</strong> via <em>Model Context Protocol (MCP)</em>.
</h3>

<p>
  <a href="#fitur-utama">Fitur Utama</a> ·
  <a href="#perbandingan">Perbandingan</a> ·
  <a href="#cakupan-data">Cakupan Data</a> ·
  <a href="#mulai-cepat">Mulai Cepat</a> ·
  <a href="#integrasi-ai">Integrasi AI</a> ·
  <a href="#contoh-output">Contoh Output</a> ·
  <a href="#6-alat-mcp">6 Alat MCP</a> ·
  <a href="#faq">FAQ</a>
</p>

</div>

---

## Ringkasan

**`peraturan-beacukai`** mengubah katalog dan teks penuh peraturan resmi dari **[peraturan.beacukai.go.id](https://peraturan.beacukai.go.id/)** menjadi **server MCP lokal** yang ringan, cepat, dan siap dipakai oleh:

- **Claude Code** — otomatis terdeteksi melalui `.mcp.json`, `CLAUDE.md`, dan `.claude/skills/`
- **Google Antigravity** — lengkap dengan `GEMINI.md`, `.agents/skills/`, dan contoh konfigurasi MCP
- **Cursor, Windsurf, Cline, & Client MCP lainnya** — kompatibel penuh lewat protokol standar `stdio`

Cukup **`git clone` → jalankan 1 perintah `--rebuild-db` → langsung tanya pasal ke AI Anda sendiri**.  
Tidak butuh server cloud, tidak butuh *vector database* berbayar, dan **tidak butuh API key tambahan**.

---

<a id="perbandingan"></a>
## Mengapa Tidak Tanya AI Biasa Saja?

| Aspek | AI Biasa (Tanpa MCP) | AI + `peraturan-beacukai` |
| :--- | :--- | :--- |
| **Akurasi Pasal & Ayat** | Rawan halusinasi nomor/bunyi pasal | **Kutipan verbatim** langsung dari `data/docs/*.md` beserta halaman sumber |
| **Status Berlaku (*Lex Posterior*)** | Sering mengutip aturan lama yang sudah dicabut | Otomatis menandai `berlaku` / `diubah` / `dicabut` dan melampirkan notasi **`jo.`** |
| **Kata Kunci Hukum Kritis** | Kerap diringkas atau dipotong | Aturan ketat melarang memotong *kecuali*, *wajib*, *dapat*, *dilarang*, *paling lama*, *dan/atau* |
| **Filter Dokumen `BC` / `CK`** | Pencarian generik | Filter langsung per kode (`BC 2.0`, `BC 1.1`, `BC 2.6.1`, `PIB`, `PEB`, `CK-1`, `CK-5`, `NPPBKC`) |
| **Peraturan Belum Ada Teksnya** | Menebak dari memori | Unduh PDF resmi *on-demand* dari `repository.beacukai.go.id` → ekspor `.md` → indeks otomatis |
| **Biaya & Privasi** | Butuh API embedding / kirim file keluar | **100% lokal** dengan *SQLite FTS5* — bebas biaya API & aman dipakai offline |

---

<a id="fitur-utama"></a>
## Fitur Utama

<table>
  <tr>
    <td width="50%" valign="top">
      <strong>🔍 Pencarian Cepat SQLite FTS5</strong><br />
      Cari kata kunci, nomor peraturan, rumpun, jenjang, tahun, hingga kode dokumen kepabeanan/cukai dalam hitungan milidetik — tanpa API key.
    </td>
    <td width="50%" valign="top">
      <strong>⚖️ Deteksi Otomatis <em>Lex Posterior</em></strong><br />
      Menghormati hierarki norma (<code>UU → PP → Perpres → PMK → KMK → PER → KEP → SE</code>), melacak relasi <code>diubah_oleh</code> &amp; <code>dicabut_oleh</code>, serta memberi peringatan bila pasal berubah.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <strong>📥 Unduh &amp; Indeks <em>On-Demand</em></strong><br />
      Peraturan yang masih berstatus <code>katalog</code> bisa langsung diunduh PDF resminya, diekspor ke Markdown terstruktur, dan diindeks penuh dari dalam percakapan AI.
    </td>
    <td width="50%" valign="top">
      <strong>🤖 Siap Pakai Multi-Agent</strong><br />
      Sudah menyertakan <em>rules</em> &amp; <em>skill</em> identik untuk <strong>Claude Code</strong> dan <strong>Google Antigravity</strong> agar AI selalu menjawab dalam format analisis Pejabat Bea Cukai 4 bagian yang konsisten.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <strong>🧹 Ringan &amp; Ramah Git</strong><br />
      Hanya menyimpan katalog JSON (~2 MB) dan Markdown bersih (~65 MB). File <code>data/jdih.db</code> dibangun ulang offline lewat 1 perintah (<code>--rebuild-db</code>) dalam ~15 detik.
    </td>
    <td width="50%" valign="top">
      <strong>🧩 Ekstensi Opsional (Modular)</strong><br />
      Ingin <em>Hybrid RAG</em> (ChromaDB + Gemini Embeddings) atau OCR PDF <em>scan</em> lokal (RapidOCR)? Cukup aktifkan lewat extra <code>.[semantic]</code> atau <code>.[ocr]</code>.
    </td>
  </tr>
</table>

---

## Arsitektur Sistem

```mermaid
flowchart LR
    U["👤 Pengguna"] --> AI["🤖 AI Pilihan Anda<br/>Claude Code · Antigravity · Cursor"]
    AI <-->|"MCP stdio<br/>(6 alat resmi)"| MCP["⚙️ jdih-kemenkeu-rag<br/>MCP Server"]
    MCP --> DB[("🗄️ SQLite FTS5 Lokal<br/>data/jdih.db")]
    SRC["📄 data/docs/*.md<br/>+ data/katalog_djbc.json"] -->|"--rebuild-db<br/>(offline ~15 detik)"| DB
    MCP -.->|"on-demand bila<br/>tingkat_indeks = katalog"| DJBC["🌐 repository.beacukai.go.id<br/>PDF Resmi DJBC"]
```

---

<a id="cakupan-data"></a>
## Cakupan Basis Data

Seluruh data bersumber dari katalog resmi **Direktori Peraturan DJBC** (`https://peraturan.beacukai.go.id/` & `repository.beacukai.go.id`).

| Metrik | Jumlah | Keterangan |
| :--- | :---: | :--- |
| **Total Peraturan** | **1.257** | Mencakup seluruh 8 jenjang hierarki peraturan DJBC |
| **Teks Penuh (`lengkap`)** | **560** | Tersimpan rapi sebagai Markdown per `<!-- Halaman N -->` / `## BAB` / `### Pasal` |
| **Pasal & Bagian Terindeks** | **11.217** | Siap dicari via FTS5 & dibaca utuh tanpa terpotong |
| **Berlaku / Diubah / Dicabut** | **1.159 / 75 / 23** | Relasi perubahan & pencabutan dipetakan otomatis dari naskah resmi |

<details>
<summary><b>📊 Lihat rincian lengkap 8 jenjang hierarki &amp; 14 rumpun bidang</b></summary>

<br />

**Berdasarkan 8 Jenjang Hierarki:**

| `PMK` | `PER` | `KMK` | `KEP` | `SE` | `PP` | `UU` | `PERPRES` |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **414** | **384** | **257** | **96** | **63** | **20** | **18** | **5** |

**Berdasarkan 14 Rumpun Bidang:**

| Rumpun | Total | Full-Text (`lengkap`) | Dicabut |
| :--- | :---: | :---: | :---: |
| **Cukai** | 435 | 170 | 10 |
| **Impor, Nilai Pabean & Tarif** | 300 | 148 | 8 |
| **Ekspor & Bea Keluar** | 282 | 125 | 2 |
| **Kepabeanan & Cukai Umum** | 127 | 58 | 1 |
| **Fasilitas Kepabeanan** | 36 | 22 | 0 |
| **Registrasi, AEO & Jaminan** | 20 | 11 | 0 |
| **Kawasan Berikat** | 16 | 8 | 1 |
| **Pengawasan, Audit & Keberatan** | 14 | 6 | 0 |
| **Manifes & Pengangkutan** | 12 | 5 | 0 |
| **Pusat Logistik Berikat** | 5 | 4 | 0 |
| **KITE (Kemudahan Impor Tujuan Ekspor)** | 3 | 1 | 1 |
| **Monitoring & Evaluasi TPB & KITE** | 3 | 1 | 0 |
| **Dokumen Pabean TPB** | 3 | 0 | 0 |
| **Gudang Berikat** | 1 | 1 | 0 |

</details>

---

<a id="mulai-cepat"></a>
## Mulai Cepat (3 Langkah)

**Prasyarat:** Python `>= 3.11` dan Git.

### 1. Clone & Instal Paket Ringan

<details open>
<summary><b>Windows (PowerShell)</b></summary>

```powershell
git clone https://github.com/Novantama/peraturan-beacukai.git
cd peraturan-beacukai
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e .
```

</details>

<details>
<summary><b>macOS / Linux</b></summary>

```bash
git clone https://github.com/Novantama/peraturan-beacukai.git
cd peraturan-beacukai
python3 -m venv .venv
.venv/bin/pip install -e .
```

</details>

> Instalasi inti hanya memasang **`pymupdf`**, **`mcp`**, dan **`python-dotenv`** — ringan dan selesai dalam hitungan detik.

### 2. Bangun Basis Data Lokal (Offline)

```powershell
# Windows (PowerShell)
.venv\Scripts\python.exe -m jdih_rag.maintenance --rebuild-db

# macOS / Linux
.venv/bin/python -m jdih_rag.maintenance --rebuild-db
```

Perintah ini membangun `data/jdih.db` secara offline dari `data/katalog_djbc.json` + seluruh `data/docs/*.md`, memetakan status `berlaku`/`diubah`/`dicabut`, membersihkan pasal mati dari aturan `dicabut`, dan melakukan `VACUUM` agar database ramping.

### 3. Hubungkan ke Asisten AI Anda

Lanjut ke bagian [Integrasi AI](#integrasi-ai) di bawah sesuai tools yang Anda pakai — selesai!

---

<a id="integrasi-ai"></a>
## Integrasi ke AI Masing-Masing

### Claude Code *(Plug-and-Play)*

Repositori ini sudah dilengkapi **`.mcp.json`**, **`CLAUDE.md`**, dan **`.claude/skills/analisis-bea-cukai/SKILL.md`**.

1. Pastikan `.venv` aktif (atau ubah `"command"` di `.mcp.json` menjadi path absolut ke `.venv\Scripts\python.exe` / `.venv/bin/python`).
2. Jalankan `claude` di dalam folder `peraturan-beacukai`.
3. Setujui server MCP **`jdih-kemenkeu-rag`** saat diminta — Claude Code langsung mengikuti aturan *Lex Posterior*, format 4 bagian, dan anti-halusinasi secara otomatis.

### Google Antigravity

Repositori ini sudah dilengkapi **`GEMINI.md`** dan **`.agents/skills/analisis-bea-cukai/SKILL.md`**.

1. Salin isi [antigravity/mcp_config.example.json](antigravity/mcp_config.example.json) ke `~/.gemini/config/mcp_config.json`.
2. Ganti `/PATH/TO/peraturan-beacukai` dengan path absolut folder clone Anda.
3. Mulai ulang Antigravity — seluruh 6 alat MCP langsung aktif.

### Cursor / Windsurf / Client MCP Lain

Tambahkan blok berikut ke konfigurasi MCP client Anda (`mcp.json` / `cline_mcp_settings.json`):

```json
{
  "mcpServers": {
    "jdih-kemenkeu-rag": {
      "command": "/PATH/TO/peraturan-beacukai/.venv/bin/python",
      "args": ["-m", "jdih_rag.mcp_server"],
      "env": {
        "JDIH_PROJECT_ROOT": "/PATH/TO/peraturan-beacukai"
      }
    }
  }
}
```

---

<a id="6-alat-mcp"></a>
## 6 Alat MCP yang Tersedia

| Alat MCP | Parameter Utama | Fungsi |
| :--- | :--- | :--- |
| **`daftar_rumpun`** | *(tanpa parameter)* | Menampilkan cakupan 14 rumpun (`lengkap` vs `katalog` & status). |
| **`daftar_peraturan`** | `jenis`, `tahun`, `status`, `rumpun` | Daftar peraturan terindeks sesuai filter jenjang, tahun, atau status. |
| **`cari_peraturan`** | `query`, `jenis`, `tahun`, `rumpun`, `kode_dokumen`, `hanya_berlaku`, `limit` | Pencarian cepat pasal/ringkasan lintas seluruh peraturan DJBC. |
| **`baca_pasal_utuh`** | `nomor_peraturan`, `nomor_pasal`, `ikut_rujukan` | Membaca teks 1 pasal utuh tanpa terpotong + cek *Lex Posterior* & rujukan silang. |
| **`cek_status_peraturan`** | `nomor_peraturan` | Memeriksa status `berlaku`/`diubah`/`dicabut` serta relasi `diubah_oleh`/`dicabut_oleh`. |
| **`unduh_dan_indeks_peraturan`** | `nomor_peraturan` | Mengunduh PDF resmi *on-demand* untuk aturan `katalog`, ekspor `.md`, dan indeks penuh. |

---

<a id="contoh-output"></a>
## Contoh Pertanyaan & Format Jawaban

**Contoh pertanyaan siap coba:**
- *"Apakah `PER-24/BC/2018` masih berlaku atau sudah dicabut?"*
- *"Sebutkan ketentuan pelekatan pita cukai menurut `PER-15/BC/2020`."*
- *"Cek syarat dan jangka waktu pengeluaran sementara `BC 2.6.1` di Kawasan Berikat."*
- *"Apa peraturan tarif cukai rokok elektrik & HPTL terbaru?"*
- *"Peraturan pembebasan cukai etil alkohol dan dokumen `CK-*` apa saja?"*

<details>
<summary><b>📄 Lihat contoh output standar 4 bagian Pejabat Bea Cukai</b></summary>

<br />

> **Kesimpulan Singkat**  
> `PER-24/BC/2018` tentang Tata Cara Pelunasan Cukai sudah **dicabut dan dinyatakan tidak berlaku** oleh `PER-3/BC/2026`. Gunakan ketentuan terbaru dalam `PER-3/BC/2026` untuk tata cara pelunasan cukai (`CK-1`, `CK-1A`, `CK-1C`).
>
> **Dasar Hukum**  
> - **PER-3/BC/2026** tentang Tata Cara Pelunasan Cukai — Pasal 2 ayat (1)–(2) (hlm. 4) dan Pasal 31, status: **berlaku**.  
> - **PER-24/BC/2018** tentang Tata Cara Pelunasan Cukai — status: **dicabut** oleh `PER-3/BC/2026`.
>
> **Kutipan Peraturan**  
> > (1) Cukai atas barang kena cukai yang dibuat di Indonesia, dilunasi pada saat pengeluaran barang kena cukai dari Pabrik atau Tempat Penyimpanan.  
> > (2) Cukai atas barang kena cukai yang diimpor, dilunasi pada saat barang kena cukai diimpor untuk dipakai.
>
> **Analisis & Langkah Operasional Pejabat Bea Cukai**  
> - Pastikan seluruh pengajuan pelunasan cukai mengacu pada format dokumen terbaru di `PER-3/BC/2026`.  
> - Verifikasi silang ketentuan peralihan dan tanggal mulai berlaku sebelum penetapan/pelayanan.

</details>

---

## Fitur Opsional, Sinkronisasi & Maintenance

<details>
<summary><b>🛠️ Perintah pemeliharaan, sinkronisasi DJBC, Hybrid RAG &amp; OCR PDF scan</b></summary>

<br />

```powershell
# Perbarui database lokal setelah git pull
.venv\Scripts\python.exe -m jdih_rag.maintenance --rebuild-db

# Sinkronisasi katalog terbaru langsung dari peraturan.beacukai.go.id
.venv\Scripts\python.exe -m jdih_rag.sync_bc --jenis ALL --catalog-only --workers 8

# Unduh, konversi ke Markdown, dan indeks PDF baru (paralel & resumable)
.venv\Scripts\python.exe -m jdih_rag.sync_bc --jenis PMK,PER --download-pdfs --hanya-berlaku --tahun-mulai 2024 --keyword-only

# Pemetaan ulang status berlaku/diubah/dicabut & pembersihan PDF dicabut
.venv\Scripts\python.exe -m jdih_rag.maintenance --sync-status
.venv\Scripts\python.exe -m jdih_rag.maintenance --prune-revoked --dry-run
.venv\Scripts\python.exe -m jdih_rag.maintenance --audit-pdfs

# Indeks file Markdown hasil konversi manual / vision ke database
.venv\Scripts\python.exe -m jdih_rag.maintenance --ingest-md <DOC_ID>

# Jalankan unit test
.venv\Scripts\python.exe -m pytest -q
```

**Opsi 1 — Pencarian Vektor Semantik (Hybrid RAG):**  
Instal `pip install -e ".[semantic]"`, salin `.env.example` menjadi `.env`, dan isi `GEMINI_API_KEY` dengan kunci Google AI Studio (`AIza...`). Server MCP otomatis menggabungkan hasil SQLite FTS5 dan ChromaDB menggunakan *Reciprocal Rank Fusion (RRF)*.

**Opsi 2 — OCR Lokal untuk PDF Scan (RapidOCR):**  
Instal `pip install -e ".[ocr]"`, lalu jalankan `.venv\Scripts\python.exe -m jdih_rag.ocr_bc --tahun-mulai 2018` (otomatis melewati peraturan `dicabut` dan yang sudah `lengkap`).

**Opsi 3 — OCR PDF Scan via Gemini API:**  
Dengan kunci Google AI Studio (`AIza...`) dan `pip install -e ".[semantic]"`, jalankan `.venv\Scripts\python.exe -m jdih_rag.gemini_ocr_bc --pdf PER-15/BC/2020 --model gemini-4-hydrogen`.

</details>

---

## Struktur Repositori

```text
peraturan-beacukai/
├── assets/
│   ├── banner.svg                 # Banner resmi README (logo DJBC inline base64)
│   └── logo-beacukai.png          # Logo resmi Kemenkeu & DJBC
├── .agents/skills/
│   └── analisis-bea-cukai/        # Skill Google Antigravity
├── .claude/skills/
│   └── analisis-bea-cukai/        # Skill Claude Code
├── antigravity/
│   └── mcp_config.example.json    # Template konfigurasi MCP Antigravity
├── data/
│   ├── katalog_djbc.json          # Katalog resmi seluruh 1.257 peraturan DJBC
│   └── docs/                      # 560+ teks penuh peraturan terstruktur (*.md)
├── src/jdih_rag/
│   ├── mcp_server.py              # Server MCP stdio (6 alat resmi)
│   ├── store.py                   # SQLite FTS5 + ChromaDB + Lex Posterior
│   ├── parser.py                  # Parser PDF/Markdown & deteksi relasi hukum
│   ├── maintenance.py             # CLI --rebuild-db, --sync-status, --prune-revoked, --ingest-md
│   ├── sync_bc.py                 # Sinkronisasi katalog & PDF resmi DJBC
│   ├── ocr_bc.py                  # OCR lokal RapidOCR (resumable, aktif-saja)
│   └── gemini_ocr_bc.py           # OCR opsional via Gemini Interactions API
├── tests/                         # Suite pengujian otomatis (pytest)
├── .mcp.json                      # Konfigurasi MCP otomatis Claude Code
├── CLAUDE.md                      # Aturan kerja asisten regulasi (Claude Code)
├── GEMINI.md                      # Aturan kerja asisten regulasi (Antigravity)
├── LICENSE                        # Lisensi MIT
└── pyproject.toml                 # Metadata paket v0.2.0 & dependensi ringan
```

---

<a id="faq"></a>
## FAQ & Troubleshooting

<details>
<summary><b>Kenapa file <code>data/jdih.db</code> dan <code>data/pdfs/</code> tidak ada di GitHub?</b></summary>

Total PDF mentah mencapai ~3,65 GB dan database lokal >100 MB (batas ukuran file GitHub). Dengan meng-push `data/katalog_djbc.json` + `data/docs/*.md`, repositori tetap ringan dan Anda cukup menjalankan `--rebuild-db` sekali untuk membangun ulang database lokal secara offline dalam ~15 detik.

</details>

<details>
<summary><b>Apakah butuh API key Gemini / OpenAI agar MCP ini jalan?</b></summary>

**Tidak.** Pencarian utama berjalan 100% lokal dengan **SQLite FTS5** dan langsung memakai model AI dari Claude Code / Antigravity / Cursor Anda masing-masing. API key hanya opsional jika Anda ingin mengaktifkan *Hybrid RAG* (`ChromaDB` + Gemini Embeddings).

</details>

<details>
<summary><b>Bagaimana cara mendapatkan pembaruan peraturan terbaru?</b></summary>

```powershell
git pull
.venv\Scripts\python.exe -m jdih_rag.maintenance --rebuild-db
```

</details>

<details>
<summary><b>Bagaimana jika Claude Code tidak menemukan <code>python</code>?</b></summary>

Ubah nilai `"command"` di `.mcp.json` ke path absolut virtual environment Anda:
- Windows: `"C:/path/to/peraturan-beacukai/.venv/Scripts/python.exe"`
- macOS/Linux: `"/path/to/peraturan-beacukai/.venv/bin/python"`

</details>

---

## Kontribusi

Kontribusi sangat terbuka! Anda dapat membantu dengan:
- Mengonversi & menambahkan file Markdown peraturan yang masih `katalog` ke `data/docs/<doc_id>.md`
- Melaporkan ketidaksesuaian deteksi relasi *Lex Posterior* atau hasil OCR melalui **Issues**
- Menyempurnakan parser pasal/tabel maupun *skill* analisis Bea dan Cukai lewat **Pull Request**

Pastikan menjalankan `.venv\Scripts\python.exe -m pytest -q` sebelum mengirim Pull Request.

---

## Lisensi & Disclaimer Hukum

- **Kode sumber** dirilis di bawah lisensi [MIT License](LICENSE).
- **Materi peraturan perundang-undangan** merupakan dokumen publik resmi milik Pemerintah Republik Indonesia yang diambil dari **[Direktori Peraturan DJBC](https://peraturan.beacukai.go.id/)**.
- **Disclaimer:** Repositori ini adalah **alat bantu penelusuran dan analisis** — bukan nasihat hukum resmi. Untuk keperluan penetapan pabean/cukai, kepatuhan, audit, keberatan, maupun sengketa, **selalu verifikasi silang** bunyi pasal, tarif, persentase, serta status keberlakuan pada naskah PDF resmi DJBC/JDIH Kementerian Keuangan (terutama untuk dokumen hasil OCR).

<div align="center">
  <br />
  <sub>Dibuat oleh <a href="https://github.com/Novantama"><b>Novantama</b></a> · Kalau proyek ini membantu pekerjaan Anda, silakan beri ⭐ di GitHub!</sub>
</div>
