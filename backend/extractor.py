import os
import re
import json
import uuid
import shutil
from datetime import datetime
from pathlib import Path
from typing import Dict, Any, List

import pandas as pd
import fitz  # PyMuPDF
from docx import Document
from PIL import Image, ExifTags
from google import genai
from google.genai import types

from config.settings import (
    DATA_RAW_DIR,
    DATA_EXTRACTED_DIR,
    LLM_API_KEY,
    LLM_MODEL_NAME
)


class MultimodalExtractor:
    """
    Modul Backend untuk ekstraksi informasi terstruktur & kontekstual
    dari dokumen Excel, Word, PDF, Foto Form Penerimaan, Foto Timemark,
    dan Screenshot WhatsApp.
    """

    def __init__(self):
        DATA_RAW_DIR.mkdir(parents=True, exist_ok=True)
        DATA_EXTRACTED_DIR.mkdir(parents=True, exist_ok=True)
        self.client = genai.Client(api_key=LLM_API_KEY) if LLM_API_KEY else None

    def save_to_raw(self, uploaded_file_path: str) -> Path:
        """Menyalin file asli ke folder data/01_raw/ tanpa mengubah isinya."""
        src = Path(uploaded_file_path)
        timestamp_prefix = datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = DATA_RAW_DIR / f"{timestamp_prefix}_{src.name}"
        shutil.copy2(src, dest)
        return dest

    def _extract_exif_timestamp(self, image_path: Path) -> str:
        """Membaca metadata EXIF waktu pengambilan foto jika tersedia."""
        try:
            img = Image.open(image_path)
            exif_data = img._getexif()
            if not exif_data:
                return ""
            for tag_id, value in exif_data.items():
                tag_name = ExifTags.TAGS.get(tag_id, tag_id)
                if tag_name in ("DateTimeOriginal", "DateTime"):
                    return str(value)
        except Exception:
            pass
        return ""

    def extract_excel(self, file_path: Path) -> List[Dict[str, Any]]:
        """Mengekstrak seluruh baris dari setiap sheet pada file Excel (.xlsx/.xls)."""
        extracted_blocks = []
        excel_file = pd.ExcelFile(file_path)
        for sheet_name in excel_file.sheet_names:
            df = excel_file.parse(sheet_name).dropna(how="all")
            df = df.fillna("")
            for idx, row in df.iterrows():
                row_dict = {str(k).strip(): str(v).strip() for k, v in row.to_dict().items() if str(v).strip() != ""}
                if row_dict:
                    extracted_blocks.append({
                        "lokasi_spesifik": f"Sheet:{sheet_name}|Baris:{idx + 2}",
                        "raw_content": json.dumps(row_dict, ensure_ascii=False),
                        "data_kolom": row_dict
                    })
        return extracted_blocks

    def extract_word(self, file_path: Path) -> List[Dict[str, Any]]:
        """Mengekstrak paragraf dan tabel dari dokumen Word (.docx)."""
        doc = Document(file_path)
        extracted_blocks = []

        for i, para in enumerate(doc.paragraphs):
            text = para.text.strip()
            if text:
                extracted_blocks.append({
                    "lokasi_spesifik": f"Paragraf:{i + 1}",
                    "raw_content": text
                })

        for t_idx, table in enumerate(doc.tables):
            headers = [cell.text.strip() for cell in table.rows[0].cells]
            for r_idx, row in enumerate(table.rows[1:], start=2):
                cells = [cell.text.strip() for cell in row.cells]
                row_dict = {
                    headers[c_i] if c_i < len(headers) and headers[c_i] else f"Kolom_{c_i+1}": val
                    for c_i, val in enumerate(cells) if val
                }
                if row_dict:
                    extracted_blocks.append({
                        "lokasi_spesifik": f"Tabel:{t_idx + 1}|Baris:{r_idx}",
                        "raw_content": json.dumps(row_dict, ensure_ascii=False),
                        "data_kolom": row_dict
                    })
        return extracted_blocks

    def extract_pdf(self, file_path: Path) -> List[Dict[str, Any]]:
        """Mengekstrak teks per halaman dari file PDF menggunakan PyMuPDF."""
        extracted_blocks = []
        with fitz.open(file_path) as pdf:
            for page_num, page in enumerate(pdf, start=1):
                text = page.get_text("text").strip()
                if text:
                    extracted_blocks.append({
                        "lokasi_spesifik": f"Halaman:{page_num}",
                        "raw_content": text
                    })
        return extracted_blocks

    def extract_image_with_vision(self, file_path: Path, jenis_dokumen: str) -> Dict[str, Any]:
        """
        Mengekstrak teks & informasi terstruktur dari gambar (Foto Form Penerimaan,
        Foto Timemark Bahan Hewani, atau Screenshot WhatsApp) menggunakan Vision LLM.
        """
        if not self.client:
            raise ValueError("LLM_API_KEY belum dikonfigurasi di .env untuk membaca gambar.")

        exif_time = self._extract_exif_timestamp(file_path)
        img = Image.open(file_path)

        prompt = f"""
        Anda adalah asisten ekstraksi data dokumen pengadaan bahan makanan SPPG.
        Jenis dokumen gambar ini adalah: {jenis_dokumen}.
        Tugas Anda:
        1. Transkripsikan seluruh teks yang terlihat secara akurat tanpa mengarang.
        2. Jika ini adalah FOTO PENERIMAAN DENGAN TIMEMARK / TIMESTAMP, baca tepat jam & tanggal pada stempel waktu (timemark) di gambar.
        3. Jika ini adalah SCREENSHOT WHATSAPP, ekstrak waktu kirim pesan, peran/pengirim (samarkan nama pribadi menjadi peran jika diketahui, atau inisial), dan isi pesan terkait bahan makanan/jadwal.
        4. Ekstrak daftar item bahan makanan jika ada ke dalam format JSON.

        Kembalikan HANYA format JSON valid dengan struktur berikut:
        {{
          "timemark_terbaca": "HH:MM atau YYYY-MM-DD HH:MM jika ada, kosongkan jika tidak ada",
          "transkrip_teks": "seluruh teks yang terbaca di gambar",
          "items": [
            {{
              "nama_bahan": "nama bahan sesuai tulisan",
              "jumlah": "angka saja jika ada, atau null",
              "satuan": "kg/gr/buah/ikat/dll jika ada",
              "catatan": "keterangan tambahan jika ada"
            }}
          ],
          "pesan_komunikasi": [
            {{
              "waktu_kirim": "jam/tanggal pesan jika ada",
              "pengirim": "inisial/peran pengirim",
              "isi_pesan": "isi pesan"
            }}
          ]
        }}
        """

        response = self.client.models.generate_content(
            model=LLM_MODEL_NAME,
            contents=[img, prompt],
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.0
            )
        )

        parsed_json = json.loads(response.text)
        parsed_json["exif_timestamp"] = exif_time
        return parsed_json

    def _structure_text_blocks_with_llm(self, raw_blocks: List[Dict[str, Any]], jenis_dokumen: str) -> List[Dict[str, Any]]:
        """
        Menormalkan baris teks/tabel dari Excel/Word/PDF menjadi struktur item pengadaan
        dengan tetap mempertahankan referensi lokasi_spesifik aslinya.
        """
        if not self.client or not raw_blocks:
            return []

        prompt = f"""
        Ekstrak informasi item pengadaan bahan makanan dari potongan dokumen '{jenis_dokumen}' berikut.
        Aturan ketat:
        - Gunakan HANYA data yang tertulis pada input. Jangan mengarang angka atau nama bahan.
        - Pertahankan nilai 'lokasi_spesifik' persis seperti pada input untuk setiap item yang diekstrak.

        Input data:
        {json.dumps(raw_blocks[:80], ensure_ascii=False)}

        Kembalikan HANYA JSON array berisi objek:
        [
          {{
            "nama_bahan": "nama bahan asli di dokumen",
            "jumlah": angka_float_atau_null,
            "satuan": "satuan asli",
            "harga_satuan": angka_atau_null,
            "total_harga": angka_atau_null,
            "waktu_tercatat": "waktu/jam jika tertulis, atau null",
            "lokasi_spesifik": "salin persis lokasi_spesifik sumbernya",
            "kutipan_asli": "teks asli singkat sebagai bukti"
          }}
        ]
        """

        response = self.client.models.generate_content(
            model=LLM_MODEL_NAME,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.0
            )
        )
        return json.loads(response.text)

    def process_document(
        self,
        file_path: str,
        jenis_dokumen: str,
        aktor_peran: str,
        tanggal_pengadaan: str,
        transaksi_id: str = ""
    ) -> Dict[str, Any]:
        """
        Titik masuk utama (pipeline) untuk memproses satu dokumen:
        1. Simpan ke 01_raw
        2. Ekstrak sesuai ekstensi
        3. Simpan hasil JSON ke 02_extracted untuk tahap verifikasi pengguna
        """
        raw_path = self.save_to_raw(file_path)
        ext = raw_path.suffix.lower()
        doc_id = f"DOC_{uuid.uuid4().hex[:8].upper()}"
        tx_id = transaksi_id or f"TX_{tanggal_pengadaan.replace('-', '')}"

        result_payload: Dict[str, Any] = {
            "doc_id": doc_id,
            "transaksi_id": tx_id,
            "nama_file_asli": Path(file_path).name,
            "path_raw": str(raw_path),
            "jenis_dokumen": jenis_dokumen,  # RAB | Catatan_Kebutuhan | Bukti_Penerimaan | Foto_Timemark | Screenshot_WA
            "aktor_peran": aktor_peran,      # Ahli_Gizi | Akuntan | Chef | Penerima | PIC_Mitra
            "tanggal_pengadaan": tanggal_pengadaan,
            "waktu_ekstraksi": datetime.now().isoformat(),
            "status_verifikasi": "MENUNGGU_VERIFIKASI",
            "extracted_items": [],
            "extracted_communications": [],
            "metadata_tambahan": {}
        }

        if ext in (".xlsx", ".xls"):
            blocks = self.extract_excel(raw_path)
            result_payload["extracted_items"] = self._structure_text_blocks_with_llm(blocks, jenis_dokumen)
        elif ext == ".docx":
            blocks = self.extract_word(raw_path)
            result_payload["extracted_items"] = self._structure_text_blocks_with_llm(blocks, jenis_dokumen)
        elif ext == ".pdf":
            blocks = self.extract_pdf(raw_path)
            result_payload["extracted_items"] = self._structure_text_blocks_with_llm(blocks, jenis_dokumen)
        elif ext in (".jpg", ".jpeg", ".png", ".webp"):
            vision_data = self.extract_image_with_vision(raw_path, jenis_dokumen)
            timemark = vision_data.get("timemark_terbaca") or vision_data.get("exif_timestamp") or ""
            result_payload["metadata_tambahan"] = {
                "timemark_terbaca": timemark,
                "transkrip_teks": vision_data.get("transkrip_teks", "")
            }
            for idx, item in enumerate(vision_data.get("items", []), start=1):
                result_payload["extracted_items"].append({
                    "nama_bahan": item.get("nama_bahan", ""),
                    "jumlah": item.get("jumlah"),
                    "satuan": item.get("satuan", ""),
                    "harga_satuan": None,
                    "total_harga": None,
                    "waktu_tercatat": timemark if timemark else None,
                    "lokasi_spesifik": f"Gambar:{raw_path.name}|Item:{idx}",
                    "kutipan_asli": item.get("catatan") or vision_data.get("transkrip_teks", "")[:120]
                })
            for c_idx, msg in enumerate(vision_data.get("pesan_komunikasi", []), start=1):
                result_payload["extracted_communications"].append({
                    "kom_id": f"KOM_{uuid.uuid4().hex[:8].upper()}",
                    "waktu_kirim": msg.get("waktu_kirim", ""),
                    "pengirim": msg.get("pengirim", aktor_peran),
                    "isi_pesan": msg.get("isi_pesan", ""),
                    "lokasi_spesifik": f"Screenshot_WA:{raw_path.name}|Pesan:{c_idx}"
                })
        else:
            raise ValueError(f"Format file {ext} belum didukung.")

        out_file = DATA_EXTRACTED_DIR / f"{doc_id}_{raw_path.stem}.json"
        with open(out_file, "w", encoding="utf-8") as f:
            json.dump(result_payload, f, indent=2, ensure_ascii=False)

        return result_payload