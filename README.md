# Hybrid Rule-Based System – GraphRAG untuk Analisis Pengadaan Bahan Makanan (SPPG)

Prototipe sistem pendukung keputusan berbasis **Hybrid Rule-Based System** dan **GraphRAG (Knowledge Graph + Retrieval-Augmented Generation)** untuk mendeteksi ketidaksesuaian kuantitas, keterlambatan penerimaan, serta miskomunikasi antaraktor dalam proses pengadaan bahan makanan di Satuan Pelayanan Pemenuhan Gizi (SPPG) Wajo Tempe Campalagi.

---

## Fitur Utama & Arsitektur Sistem

Sistem memisahkan secara tegas antara **Presentation Layer (Streamlit)** dan **Backend Analytics Engine**:

1. **Multimodal Document Extraction (`backend/extractor.py`)**
   * Mengekstrak data terstruktur dan kontekstual dari dokumen Excel (RAB), Word/PDF (Catatan Kebutuhan), foto form penerimaan, foto *timemark* kedatangan barang, serta tangkapan layar komunikasi WhatsApp.
2. **Entity Resolution 3-Tingkat & Human-in-the-Loop (`backend/entity_resolver.py`)**
   * Normalisasi satuan ukuran dan pencocokan variasi nama bahan menggunakan *fuzzy lexical matching* (`RapidFuzz`) dengan gerbang verifikasi pengguna (`≥ 90%` otomatis dengan tinjauan, `60–89%` konfirmasi pengguna, `< 60%` entitas baru/manual).
3. **Knowledge Graph Construction (`backend/graph_builder.py`)**
   * Pemodelan entitas (`:Aktor`, `:BahanMakanan`, `:Item`, `:Dokumen`, `:Bukti`, `:Komunikasi`) dan relasi lintas tahapan pengadaan pada **Neo4j AuraDB** dengan keterlacakan bukti (*evidence provenance*).
4. **Deterministic Rule-Based Engine (`backend/rule_engine.py`)**
   * Evaluasi aturan eksplisit untuk pemeriksaan selisih kuantitas (`RBS-QTY-01`), kelengkapan item antaraktor (`RBS-ITEM-02`), ketepatan waktu penerimaan berdasarkan kategori bahan (`RBS-TIME-03`), dan sinkronisasi bukti komunikasi (`RBS-COMM-04`).
5. **Evidence-Grounded GraphRAG Synthesizer (`backend/graph_rag.py`)**
   * Penelusuran *subgraph* lintas dokumen dan penyusunan penjelasan serta rekomendasi tindak lanjut yang terikat langsung pada sitasi bukti asli (`[ID_Bukti]`).

---

## Teknologi yang Digunakan

* **Bahasa Pemrograman:** Python 3.10+
* **Antarmuka (Presentation Layer):** Streamlit
* **Graph Database:** Neo4j AuraDB (Cypher)
* **Pemrosesan Dokumen & Pencocokan:** Pandas, OpenPyXL, PyMuPDF, python-docx, RapidFuzz
* **Multimodal & Synthesis LLM:** Google Gemini API (`google-genai`)

---

## Struktur Direktori

```text
├── backend/                  # Modul inti pemrosesan & analitik (tanpa ketergantungan UI)
│   ├── neo4j_connector.py    # Koneksi Neo4j AuraDB & inisialisasi constraint
│   ├── extractor.py          # Ekstraksi multimodal & isolasi data mentah
│   ├── entity_resolver.py    # Normalisasi satuan & Entity Resolution 3-tingkat
│   ├── graph_builder.py      # Konstruksi node & relasi Knowledge Graph
│   ├── rule_engine.py        # Mesin evaluasi aturan deterministik
│   └── graph_rag.py          # Traversal subgraph & sintesis berbasis bukti
├── config/                   # Konfigurasi parameter aturan & kamus entitas
├── data/                     # Isolasi lapisan data (01_raw s.d. 04_analyzed)
├── app.py                    # Antarmuka pengguna Streamlit
├── requirements.txt          # Daftar dependensi Python
└── .env.example              # Templat konfigurasi kredensial
```

---

## Cara Menjalankan Proyek

1. **Kloning repositori & buat virtual environment:**
   ```bash
   python -m venv venv
   venv\Scripts\activate
   ```
2. **Instal dependensi:**
   ```bash
   pip install -r requirements.txt
   ```
3. **Konfigurasi Environment Variables:**
   Salin `.env.example` menjadi `.env`, lalu isi kredensial **Neo4j AuraDB** dan **LLM API Key** Anda.
4. **Inisialisasi Constraint Database:**
   ```bash
   python -m backend.neo4j_connector
   ```
5. **Jalankan Antarmuka Aplikasi:**
   ```bash
   streamlit run app.py
   ```

---

## Catatan Etika & Privasi Data
Prototipe ini dikembangkan untuk kepentingan penelitian akademik. Dokumen asli lapangan dan kredensial API tidak disertakan dalam repositori publik ini guna menjaga kerahasiaan data operasional serta privasi informan.
