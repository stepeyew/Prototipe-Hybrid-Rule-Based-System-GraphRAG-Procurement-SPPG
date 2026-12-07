import re
from datetime import datetime
from typing import Dict, Any, List
from config.settings import load_rules_config
from backend.neo4j_connector import Neo4jConnector


class RuleBasedAnalyzer:
    # Modul Backend untuk evaluasi deterministik 4 aturan pengadaan SPPG:
    # RBS-QTY-01, RBS-ITEM-02, RBS-TIME-03, dan RBS-COMM-04

    def __init__(self):
        self.connector = Neo4jConnector()
        self.rules_cfg = load_rules_config()

    def close(self):
        self.connector.close()

    def _parse_hhmm(self, time_str: str):
        if not time_str:
            return None
        match = re.search(r"(\d{1,2})[:.](\d{2})", str(time_str))
        if not match:
            return None
        try:
            hour = int(match.group(1))
            minute = int(match.group(2))
            return datetime.strptime(f"{hour:02d}:{minute:02d}", "%H:%M").time()
        except ValueError:
            return None

    def evaluate_transaction(self, transaksi_id: str) -> Dict[str, Any]:
        findings: List[Dict[str, Any]] = []

        with self.connector.driver.session() as session:
            # 1. Ambil seluruh bahan dan tahapan dalam satu transaksi
            records = session.run(
                """
                MATCH (t:TransaksiPengadaan {transaksi_id: $tx_id})
                MATCH (i:Item)-[:BAGIAN_DARI]->(t)
                MATCH (i)-[:MERUJUK_BAHAN]->(b:BahanMakanan)
                MATCH (i)-[:BERSUMBER_DARI]->(bk:Bukti)-[:TERDAPAT_PADA]->(d:Dokumen)
                RETURN b.bahan_id AS bahan_id,
                       b.nama_standar AS nama_bahan,
                       b.kategori AS kategori,
                       i.tahap AS tahap,
                       i.jumlah_ternormalisasi AS jumlah,
                       i.satuan_ternormalisasi AS satuan,
                       i.waktu_tercatat AS waktu_tercatat,
                       bk.bukti_id AS bukti_id,
                       bk.lokasi_spesifik AS lokasi_bukti,
                       d.nama_file AS nama_file
                """,
                tx_id=transaksi_id
            ).data()

            # 2. Ambil komunikasi terkait transaksi ini
            kom_records = session.run(
                """
                MATCH (t:TransaksiPengadaan {transaksi_id: $tx_id})
                OPTIONAL MATCH (k:Komunikasi)-[:MEMBAHAS]->(t)
                OPTIONAL MATCH (k)-[:BERSUMBER_DARI]->(bk:Bukti)-[:TERDAPAT_PADA]->(d:Dokumen)
                RETURN k.kom_id AS kom_id,
                       k.waktu_kirim AS waktu_kirim,
                       k.pengirim_peran AS pengirim,
                       k.isi_pesan AS isi_pesan,
                       bk.bukti_id AS bukti_id,
                       d.nama_file AS nama_file
                """,
                tx_id=transaksi_id
            ).data()
            kom_list = [k for k in kom_records if k.get("kom_id")]

        # Kelompokkan data per bahan_id
        by_bahan: Dict[str, Dict[str, Any]] = {}
        for r in records:
            bid = r["bahan_id"]
            if bid not in by_bahan:
                by_bahan[bid] = {
                    "nama_bahan": r["nama_bahan"],
                    "kategori": r["kategori"],
                    "tahapan": {}
                }
            tahap = r["tahap"]
            key_tahap = "Bukti_Penerimaan" if tahap == "Foto_Timemark" else tahap
            if key_tahap not in by_bahan[bid]["tahapan"]:
                by_bahan[bid]["tahapan"][key_tahap] = []
            by_bahan[bid]["tahapan"][key_tahap].append(r)

        for bid, info in by_bahan.items():
            nama_bahan = info["nama_bahan"]
            kategori = info["kategori"]
            tahapan = info["tahapan"]

            # --- ATURAN 1: RBS-QTY-01 (Evaluasi Kuantitas & Selisih Kebutuhan vs RAB) ---
            qty_map = {}
            bukti_by_tahap = {}
            satuan_set = set()
            for t_name, entries in tahapan.items():
                total_q = sum(e["jumlah"] for e in entries if e["jumlah"] is not None)
                has_val = any(e["jumlah"] is not None for e in entries)
                if has_val:
                    qty_map[t_name] = total_q
                    bukti_by_tahap[t_name] = [
                        f"{e['bukti_id']} ({e['nama_file']} - {e['lokasi_bukti']})" for e in entries
                    ]
                    for e in entries:
                        if e["satuan"]:
                            satuan_set.add(e["satuan"])

            if len(qty_map) >= 2:
                satuan_list = list(satuan_set)
                satuan_label = satuan_list[0] if satuan_list else ""
                if len(satuan_list) > 1:
                    findings.append({
                        "aturan_id": "RBS-QTY-01",
                        "kategori_masalah": "Ketidaksesuaian_Bahan",
                        "bahan_id": bid,
                        "nama_bahan": nama_bahan,
                        "status": "BELUM_DAPAT_DIVERIFIKASI",
                        "detail": f"Satuan tidak sepadan antar-dokumen: {satuan_list}",
                        "data_perbandingan": qty_map,
                        "bukti_refs": [b for refs in bukti_by_tahap.values() for b in refs]
                    })
                else:
                    # 1A. Cek Catatan Kebutuhan vs RAB (status netral karena sisa stok fisik tidak tercatat tertulis)
                    if "Catatan_Kebutuhan" in qty_map and "RAB" in qty_map:
                        q_keb = qty_map["Catatan_Kebutuhan"]
                        q_rab = qty_map["RAB"]
                        refs_keb_rab = list(set(bukti_by_tahap["Catatan_Kebutuhan"] + bukti_by_tahap["RAB"]))
                        if q_rab != q_keb:
                            selisih = round(abs(q_keb - q_rab), 4)
                            arah = "lebih kecil" if q_rab < q_keb else "lebih besar"
                            findings.append({
                                "aturan_id": "RBS-QTY-01",
                                "kategori_masalah": "Miskomunikasi_Antaraktor",
                                "bahan_id": bid,
                                "nama_bahan": nama_bahan,
                                "status": "SELISIH_KEBUTUHAN_VS_RAB",
                                "detail": f"Jumlah di RAB ({q_rab} {satuan_label}) {arah} {selisih} {satuan_label} dibanding Catatan Kebutuhan ({q_keb} {satuan_label}). Perlu konfirmasi apakah berasal dari sisa stok fisik tak tercatat atau miskomunikasi.",
                                "data_perbandingan": {"Catatan_Kebutuhan": q_keb, "RAB": q_rab},
                                "bukti_refs": refs_keb_rab
                            })

                    # 1B. Cek Acuan Belanja (RAB / PurchaseOrder) vs Realisasi (Bukti_Penerimaan)
                    acuan_key = "PurchaseOrder" if "PurchaseOrder" in qty_map else ("RAB" if "RAB" in qty_map else "Catatan_Kebutuhan")
                    if "Bukti_Penerimaan" in qty_map and acuan_key in qty_map:
                        q_acuan = qty_map[acuan_key]
                        q_terima = qty_map["Bukti_Penerimaan"]
                        refs_real = list(set(bukti_by_tahap[acuan_key] + bukti_by_tahap["Bukti_Penerimaan"]))
                        if q_acuan != q_terima:
                            selisih = round(abs(q_terima - q_acuan), 4)
                            findings.append({
                                "aturan_id": "RBS-QTY-01",
                                "kategori_masalah": "Ketidaksesuaian_Bahan",
                                "bahan_id": bid,
                                "nama_bahan": nama_bahan,
                                "status": "TEMUAN_SELISIH_JUMLAH",
                                "detail": f"Selisih {selisih} {satuan_label} antara {acuan_key} ({q_acuan}) dan Bukti Penerimaan ({q_terima}).",
                                "data_perbandingan": {acuan_key: q_acuan, "Bukti_Penerimaan": q_terima},
                                "bukti_refs": refs_real
                            })
                        else:
                            findings.append({
                                "aturan_id": "RBS-QTY-01",
                                "kategori_masalah": "Ketidaksesuaian_Bahan",
                                "bahan_id": bid,
                                "nama_bahan": nama_bahan,
                                "status": "SESUAI",
                                "detail": f"Jumlah penerimaan ({q_terima} {satuan_label}) sesuai dengan {acuan_key} ({q_acuan} {satuan_label}).",
                                "data_perbandingan": {acuan_key: q_acuan, "Bukti_Penerimaan": q_terima},
                                "bukti_refs": refs_real
                            })
                            
            # --- ATURAN 1: RBS-QTY-01 (Evaluasi Kuantitas & Selisih Kebutuhan vs RAB) ---
            qty_map = {}
            bukti_by_tahap = {}
            satuan_set = set()
            for t_name, entries in tahapan.items():
                total_q = sum(e["jumlah"] for e in entries if e["jumlah"] is not None)
                has_val = any(e["jumlah"] is not None for e in entries)
                if has_val:
                    qty_map[t_name] = total_q
                    bukti_by_tahap[t_name] = [
                        f"{e['bukti_id']} ({e['nama_file']} - {e['lokasi_bukti']})" for e in entries
                    ]
                    for e in entries:
                        if e["satuan"]:
                            satuan_set.add(e["satuan"])

            if len(qty_map) >= 2:
                satuan_list = list(satuan_set)
                satuan_label = satuan_list[0] if satuan_list else ""
                if len(satuan_list) > 1:
                    findings.append({
                        "aturan_id": "RBS-QTY-01",
                        "kategori_masalah": "Ketidaksesuaian_Bahan",
                        "bahan_id": bid,
                        "nama_bahan": nama_bahan,
                        "status": "BELUM_DAPAT_DIVERIFIKASI",
                        "detail": f"Satuan tidak sepadan antar-dokumen: {satuan_list}",
                        "data_perbandingan": qty_map,
                        "bukti_refs": [b for refs in bukti_by_tahap.values() for b in refs]
                    })
                else:
                    # 1A. Cek Catatan Kebutuhan vs RAB (status netral karena sisa stok fisik tidak tercatat tertulis)
                    if "Catatan_Kebutuhan" in qty_map and "RAB" in qty_map:
                        q_keb = qty_map["Catatan_Kebutuhan"]
                        q_rab = qty_map["RAB"]
                        refs_keb_rab = list(set(bukti_by_tahap["Catatan_Kebutuhan"] + bukti_by_tahap["RAB"]))
                        if q_rab != q_keb:
                            selisih = round(abs(q_keb - q_rab), 4)
                            arah = "lebih kecil" if q_rab < q_keb else "lebih besar"
                            findings.append({
                                "aturan_id": "RBS-QTY-01",
                                "kategori_masalah": "Miskomunikasi_Antaraktor",
                                "bahan_id": bid,
                                "nama_bahan": nama_bahan,
                                "status": "SELISIH_KEBUTUHAN_VS_RAB",
                                "detail": f"Jumlah di RAB ({q_rab} {satuan_label}) {arah} {selisih} {satuan_label} dibanding Catatan Kebutuhan ({q_keb} {satuan_label}). Perlu konfirmasi apakah berasal dari sisa stok fisik tak tercatat atau miskomunikasi.",
                                "data_perbandingan": {"Catatan_Kebutuhan": q_keb, "RAB": q_rab},
                                "bukti_refs": refs_keb_rab
                            })

                    # 1B. Cek Acuan Belanja (RAB / PurchaseOrder) vs Realisasi (Bukti_Penerimaan)
                    acuan_key = "PurchaseOrder" if "PurchaseOrder" in qty_map else ("RAB" if "RAB" in qty_map else "Catatan_Kebutuhan")
                    if "Bukti_Penerimaan" in qty_map and acuan_key in qty_map:
                        q_acuan = qty_map[acuan_key]
                        q_terima = qty_map["Bukti_Penerimaan"]
                        refs_real = list(set(bukti_by_tahap[acuan_key] + bukti_by_tahap["Bukti_Penerimaan"]))
                        if q_acuan != q_terima:
                            selisih = round(abs(q_terima - q_acuan), 4)
                            findings.append({
                                "aturan_id": "RBS-QTY-01",
                                "kategori_masalah": "Ketidaksesuaian_Bahan",
                                "bahan_id": bid,
                                "nama_bahan": nama_bahan,
                                "status": "TEMUAN_SELISIH_JUMLAH",
                                "detail": f"Selisih {selisih} {satuan_label} antara {acuan_key} ({q_acuan}) dan Bukti Penerimaan ({q_terima}).",
                                "data_perbandingan": {acuan_key: q_acuan, "Bukti_Penerimaan": q_terima},
                                "bukti_refs": refs_real
                            })
                        else:
                            findings.append({
                                "aturan_id": "RBS-QTY-01",
                                "kategori_masalah": "Ketidaksesuaian_Bahan",
                                "bahan_id": bid,
                                "nama_bahan": nama_bahan,
                                "status": "SESUAI",
                                "detail": f"Jumlah penerimaan ({q_terima} {satuan_label}) sesuai dengan {acuan_key} ({q_acuan} {satuan_label}).",
                                "data_perbandingan": {acuan_key: q_acuan, "Bukti_Penerimaan": q_terima},
                                "bukti_refs": refs_real
                            })


            # --- ATURAN 2: RBS-ITEM-02 (Kelengkapan Item Antaraktor) ---
            ada_kebutuhan = "Catatan_Kebutuhan" in tahapan
            ada_rab = "RAB" in tahapan
            ada_terima = "Bukti_Penerimaan" in tahapan

            if ada_kebutuhan and not ada_rab:
                b_refs = [f"{e['bukti_id']} ({e['nama_file']} - {e['lokasi_bukti']})" for e in tahapan["Catatan_Kebutuhan"]]
                findings.append({
                    "aturan_id": "RBS-ITEM-02",
                    "kategori_masalah": "Miskomunikasi_Antaraktor",
                    "bahan_id": bid,
                    "nama_bahan": nama_bahan,
                    "status": "TIDAK_SESUAI",
                    "detail": "Item tercatat pada Catatan Kebutuhan (Ahli Gizi), tetapi tidak ditemukan pada dokumen RAB (Akuntan).",
                    "data_perbandingan": {"tahapan_ditemukan": list(tahapan.keys())},
                    "bukti_refs": b_refs
                })
            elif ada_terima and not ada_kebutuhan and not ada_rab:
                b_refs = [f"{e['bukti_id']} ({e['nama_file']} - {e['lokasi_bukti']})" for e in tahapan["Bukti_Penerimaan"]]
                findings.append({
                    "aturan_id": "RBS-ITEM-02",
                    "kategori_masalah": "Ketidaksesuaian_Bahan",
                    "bahan_id": bid,
                    "nama_bahan": nama_bahan,
                    "status": "TIDAK_SESUAI",
                    "detail": "Item tercatat pada Bukti Penerimaan, tetapi tidak tercantum di Catatan Kebutuhan maupun RAB.",
                    "data_perbandingan": {"tahapan_ditemukan": list(tahapan.keys())},
                    "bukti_refs": b_refs
                })

            # --- ATURAN 3: RBS-TIME-03 (Ketepatan Waktu Penerimaan) ---
            if ada_terima:
                jadwal_cfg = self.rules_cfg.get("jadwal_penerimaan", {})
                aturan_kat = jadwal_cfg.get(kategori, jadwal_cfg.get("Default", {}))
                batas_maks_str = aturan_kat.get("batas_waktu_maks")

                waktu_aktual_list = [e["waktu_tercatat"] for e in tahapan["Bukti_Penerimaan"] if e.get("waktu_tercatat")]
                b_refs = [f"{e['bukti_id']} ({e['nama_file']} - {e['lokasi_bukti']})" for e in tahapan["Bukti_Penerimaan"]]

                if not batas_maks_str or aturan_kat.get("status_aturan") != "TERKONFIRMASI":
                    findings.append({
                        "aturan_id": "RBS-TIME-03",
                        "kategori_masalah": "Keterlambatan_Penerimaan",
                        "bahan_id": bid,
                        "nama_bahan": nama_bahan,
                        "status": "BELUM_DAPAT_DIVERIFIKASI",
                        "detail": f"Aturan jadwal resmi untuk kategori '{kategori}' belum dikonfirmasi.",
                        "data_perbandingan": {"waktu_aktual": waktu_aktual_list},
                        "bukti_refs": b_refs
                    })
                elif not waktu_aktual_list:
                    findings.append({
                        "aturan_id": "RBS-TIME-03",
                        "kategori_masalah": "Keterlambatan_Penerimaan",
                        "bahan_id": bid,
                        "nama_bahan": nama_bahan,
                        "status": "BELUM_DAPAT_DIVERIFIKASI",
                        "detail": "Waktu aktual penerimaan tidak tercatat pada bukti penerimaan / foto timemark.",
                        "data_perbandingan": {"batas_maks": batas_maks_str},
                        "bukti_refs": b_refs
                    })
                else:
                    waktu_pertama = waktu_aktual_list[0]
                    t_batas = self._parse_hhmm(batas_maks_str)
                    t_aktual = self._parse_hhmm(waktu_pertama)
                    if t_batas and t_aktual:
                        if t_aktual > t_batas:
                            findings.append({
                                "aturan_id": "RBS-TIME-03",
                                "kategori_masalah": "Keterlambatan_Penerimaan",
                                "bahan_id": bid,
                                "nama_bahan": nama_bahan,
                                "status": "TIDAK_SESUAI",
                                "detail": f"Waktu penerimaan aktual ({waktu_pertama}) melewati batas ketentuan ({batas_maks_str}) [{aturan_kat.get('deskripsi')}].",
                                "data_perbandingan": {"waktu_aktual": waktu_pertama, "batas_waktu": batas_maks_str},
                                "bukti_refs": b_refs
                            })
                        else:
                            findings.append({
                                "aturan_id": "RBS-TIME-03",
                                "kategori_masalah": "Keterlambatan_Penerimaan",
                                "bahan_id": bid,
                                "nama_bahan": nama_bahan,
                                "status": "SESUAI",
                                "detail": f"Penerimaan tepat waktu ({waktu_pertama} <= {batas_maks_str}).",
                                "data_perbandingan": {"waktu_aktual": waktu_pertama, "batas_waktu": batas_maks_str},
                                "bukti_refs": b_refs
                            })

        # --- ATURAN 4: RBS-COMM-04 (Evaluasi Bukti Komunikasi Terkait Temuan) ---
        ada_temuan_anomali = any(f["status"] in ("TEMUAN_SELISIH_JUMLAH", "TIDAK_SESUAI") for f in findings)
        if ada_temuan_anomali:
            if not kom_list:
                findings.append({
                    "aturan_id": "RBS-COMM-04",
                    "kategori_masalah": "Miskomunikasi_Antaraktor",
                    "bahan_id": None,
                    "nama_bahan": "Lintas Transaksi",
                    "status": "BELUM_DAPAT_DIVERIFIKASI",
                    "detail": "Tidak ditemukan bukti komunikasi tertulis/screenshot chat pada transaksi ini untuk mengonfirmasi penyebab perbedaan data.",
                    "data_perbandingan": {"jumlah_pesan": 0},
                    "bukti_refs": []
                })
            else:
                kom_refs = [f"{k['bukti_id']} ({k['nama_file']})" for k in kom_list if k.get("bukti_id")]
                findings.append({
                    "aturan_id": "RBS-COMM-04",
                    "kategori_masalah": "Miskomunikasi_Antaraktor",
                    "bahan_id": None,
                    "nama_bahan": "Lintas Transaksi",
                    "status": "INDIKASI_MISKOMUNIKASI",
                    "detail": f"Ditemukan {len(kom_list)} bukti komunikasi pada transaksi yang memiliki perbedaan data antar-dokumen; perlu penelusuran kesinkronan isi pesan oleh GraphRAG.",
                    "data_perbandingan": {"pesan": [k["isi_pesan"] for k in kom_list]},
                    "bukti_refs": kom_refs
                })

        return {
            "transaksi_id": transaksi_id,
            "total_aturan_dievaluasi": len(findings),
            "findings": findings
        }
