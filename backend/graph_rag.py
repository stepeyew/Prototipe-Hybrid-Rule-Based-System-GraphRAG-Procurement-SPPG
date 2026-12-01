import json
from datetime import datetime
from typing import Dict, Any, List
from google import genai
from google.genai import types
from google.genai import errors as genai_errors

from config.settings import DATA_ANALYZED_DIR, LLM_API_KEY, LLM_MODEL_NAME
from backend.neo4j_connector import Neo4jConnector


class GraphRAGSynthesizer:
    # Modul Backend untuk penelusuran konteks lintas-dokumen (Graph Traversal)
    # dan penyusunan penjelasan serta rekomendasi berbasis bukti (Evidence Grounding)

    def __init__(self):
        self.connector = Neo4jConnector()
        self.client = genai.Client(api_key=LLM_API_KEY) if LLM_API_KEY else None
        DATA_ANALYZED_DIR.mkdir(parents=True, exist_ok=True)

    def close(self):
        self.connector.close()

    def retrieve_evidence_subgraph(self, transaksi_id: str) -> Dict[str, Any]:
        # Menelusuri seluruh jalur relasi Aktor -> Dokumen -> Item -> BahanMakanan -> Bukti & Komunikasi
        with self.connector.driver.session() as session:
            item_paths = session.run(
                """
                MATCH (t:TransaksiPengadaan {transaksi_id: $tx_id})
                MATCH (a:Aktor)-[:MEMBUAT]->(d:Dokumen)-[:MEMUAT_ITEM]->(i:Item)-[:BAGIAN_DARI]->(t)
                MATCH (i)-[:MERUJUK_BAHAN]->(b:BahanMakanan)
                MATCH (i)-[:BERSUMBER_DARI]->(bk:Bukti)
                RETURN a.peran AS aktor,
                       d.doc_id AS doc_id,
                       d.nama_file AS nama_file,
                       d.jenis_dokumen AS jenis_dokumen,
                       d.path_raw AS path_raw,
                       b.bahan_id AS bahan_id,
                       b.nama_standar AS nama_bahan,
                       b.kategori AS kategori,
                       i.jumlah_ternormalisasi AS jumlah,
                       i.satuan_ternormalisasi AS satuan,
                       i.waktu_tercatat AS waktu_tercatat,
                       bk.bukti_id AS bukti_id,
                       bk.lokasi_spesifik AS lokasi_spesifik,
                       bk.kutipan_teks AS kutipan_teks
                ORDER BY b.nama_standar, d.jenis_dokumen
                """,
                tx_id=transaksi_id
            ).data()

            comm_paths = session.run(
                """
                MATCH (t:TransaksiPengadaan {transaksi_id: $tx_id})
                OPTIONAL MATCH (a:Aktor)-[:MEMBUAT]->(k:Komunikasi)-[:MEMBAHAS]->(t)
                OPTIONAL MATCH (k)-[:BERSUMBER_DARI]->(bk:Bukti)-[:TERDAPAT_PADA]->(d:Dokumen)
                RETURN a.peran AS aktor,
                       k.kom_id AS kom_id,
                       k.waktu_kirim AS waktu_kirim,
                       k.isi_pesan AS isi_pesan,
                       bk.bukti_id AS bukti_id,
                       bk.lokasi_spesifik AS lokasi_spesifik,
                       d.nama_file AS nama_file,
                       d.path_raw AS path_raw
                """,
                tx_id=transaksi_id
            ).data()

        valid_comms = [c for c in comm_paths if c.get("kom_id")]
        return {
            "transaksi_id": transaksi_id,
            "jejak_item_dokumen": item_paths,
            "jejak_komunikasi": valid_comms
        }

    def generate_grounded_analysis(
        self,
        transaksi_id: str,
        rbs_result: Dict[str, Any],
        user_question: str = ""
    ) -> Dict[str, Any]:
        subgraph = self.retrieve_evidence_subgraph(transaksi_id)

        if not self.client:
            return {
                "transaksi_id": transaksi_id,
                "ringkasan_analisis": "LLM_API_KEY belum tersedia. Menampilkan hasil deterministik Rule-Based dan subgraph bukti saja.",
                "rbs_result": rbs_result,
                "subgraph": subgraph
            }

        pertanyaan_fokus = user_question.strip() or (
            "Jelaskan seluruh temuan masalah pengadaan pada transaksi ini, telusuri keterkaitan bukti antaraktor/dokumen, "
            "tentukan tingkat kepastian masing-masing temuan, dan susun rekomendasi tindak lanjut."
        )

        prompt = f"""
        Anda adalah asisten analisis forensik pengadaan bahan makanan SPPG Wajo Tempe Campalagi.
        Tugas Anda menyusun penjelasan dan rekomendasi berbasis bukti dari hasil evaluasi Rule-Based System dan penelusuran Knowledge Graph.

        ATURAN KETAT (WAJIB DIPATUHI):
        1. Gunakan HANYA fakta yang tertulis pada 'Hasil Evaluasi Rule-Based' dan 'Subgraph Bukti Knowledge Graph' di bawah ini.
        2. DILARANG mengarang angka, jam, atau menyimpulkan kesalahan personal individu jika tidak ada bukti eksplisit.
        3. Setiap poin penjelasan dan rekomendasi WAJIB menyertakan sitasi kode bukti dalam format [ID_Bukti | Nama_File | Lokasi].
        4. Klasifikasikan tingkat kepastian setiap temuan menjadi salah satu dari:
           - TERKONFIRMASI BUKTI (perbedaan dokumen didukung catatan/komunikasi jelas)
           - INDIKASI KUAT - PERLU KONFIRMASI (perbedaan angka/waktu terbukti antar-dokumen, namun penyebab/komunikasi lisan belum terekam)
           - DATA TIDAK LENGKAP (dokumen pembanding atau aturan jadwal belum tersedia)
        5. Rekomendasi bersifat dukungan keputusan (verifikasi silang antaraktor/penyesuaian pencatatan), bukan keputusan sepihak.

        Pertanyaan / Fokus Analisis:
        {pertanyaan_fokus}

        Hasil Evaluasi Rule-Based:
        {json.dumps(rbs_result, indent=2, ensure_ascii=False)}

        Subgraph Bukti Knowledge Graph:
        {json.dumps(subgraph, indent=2, ensure_ascii=False)}

        Kembalikan HANYA format JSON valid dengan struktur berikut:
        {{
          "ringkasan_eksekutif": "ringkasan singkat kondisi transaksi berdasarkan bukti",
          "analisis_temuan": [
            {{
              "topik_masalah": "nama bahan atau aspek yang diperiksa",
              "kategori": "Ketidaksesuaian_Bahan | Keterlambatan_Penerimaan | Miskomunikasi_Antaraktor",
              "tingkat_kepastian": "TERKONFIRMASI BUKTI | INDIKASI KUAT - PERLU KONFIRMASI | DATA TIDAK LENGKAP",
              "penjelasan_terlacak": "uraian perbandingan data dan konteks komunikasi disertai sitasi [bukti_id]",
              "bukti_pendukung": ["daftar bukti_id yang dirujuk"]
            }}
          ],
          "rekomendasi_tindak_lanjut": [
            {{
              "aktor_tujuan": "peran aktor terkait (misal Akuntan & Ahli Gizi)",
              "tindakan_disarankan": "langkah verifikasi/koordinasi operasional yang disarankan",
              "dasar_bukti": "sitasi bukti_id yang mendasari rekomendasi"
            }}
          ]
        }}
        """

        candidate_models = list(dict.fromkeys([
            LLM_MODEL_NAME,
            "gemini-3.8-flash",
            "gemini-3.5-flash",
            "gemini-3.5-flash-lite",
            "gemini-4-hydrogen"
        ]))


        synthesis_json = None
        last_error = ""

        for model_name in candidate_models:
            try:
                response = self.client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        temperature=0.0
                    )
                )
                synthesis_json = json.loads(response.text)
                break
            except BaseException as e:
                last_error = f"{model_name}: {type(e).__name__}"
                continue

        if synthesis_json is None:
            synthesis_json = {
                "ringkasan_eksekutif": f"Layanan LLM eksternal sedang mengalami gangguan server ({last_error}). Sistem menampilkan hasil evaluasi deterministik Rule-Based System di atas.",
                "analisis_temuan": [],
                "rekomendasi_tindak_lanjut": []
            }

        final_report = {
            "transaksi_id": transaksi_id,
            "waktu_analisis": datetime.now().isoformat(),
            "pertanyaan_pengguna": pertanyaan_fokus,
            "rbs_result": rbs_result,
            "graphrag_synthesis": synthesis_json,
            "subgraph_evidence": subgraph
        }

        out_path = DATA_ANALYZED_DIR / f"ANALISIS_{transaksi_id}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(final_report, f, indent=2, ensure_ascii=False)

        return final_report
