import uuid
from typing import Dict, Any
from backend.neo4j_connector import Neo4jConnector


class KnowledgeGraphBuilder:
    # Modul Backend untuk membangun Node dan Relationship di Neo4j AuraDB
    # dari data yang sudah diverifikasi (03_verified)

    def __init__(self):
        self.connector = Neo4jConnector()

    def close(self):
        self.connector.close()

    def ingest_verified_document(self, verified_payload: Dict[str, Any]):
        tx_id = verified_payload["transaksi_id"]
        doc_id = verified_payload["doc_id"]
        tanggal = verified_payload["tanggal_pengadaan"]
        jenis_dokumen = verified_payload["jenis_dokumen"]
        aktor_peran = verified_payload["aktor_peran"]
        aktor_id = f"AKT_{aktor_peran.upper()}"

        with self.connector.driver.session() as session:
            # 1. Buat Node TransaksiPengadaan, Aktor, dan Dokumen
            session.run(
                """
                MERGE (t:TransaksiPengadaan {transaksi_id: $tx_id})
                ON CREATE SET t.tanggal_pengadaan = $tanggal, t.status_analisis = 'SIAP_ANALISIS'

                MERGE (a:Aktor {aktor_id: $aktor_id})
                ON CREATE SET a.peran = $aktor_peran, a.kode_nama = $aktor_peran

                MERGE (d:Dokumen {doc_id: $doc_id})
                ON CREATE SET d.nama_file = $nama_file,
                              d.jenis_dokumen = $jenis_dokumen,
                              d.path_raw = $path_raw,
                              d.tanggal_pengadaan = $tanggal

                MERGE (a)-[:MEMBUAT {tanggal: $tanggal}]->(d)
                """,
                tx_id=tx_id,
                tanggal=tanggal,
                aktor_id=aktor_id,
                aktor_peran=aktor_peran,
                doc_id=doc_id,
                nama_file=verified_payload["nama_file_asli"],
                jenis_dokumen=jenis_dokumen,
                path_raw=verified_payload["path_raw"]
            )

            # 2. Proses setiap Item terverifikasi
            for item in verified_payload.get("resolved_items", []):
                item_id = item["item_id"]
                bahan_id = item.get("bahan_id") or f"BHN_{item['nama_standar'].upper().replace(' ', '_')}"
                bukti_id = f"BKT_{uuid.uuid4().hex[:8].upper()}"

                # Buat Node BahanMakanan, Item, dan Bukti
                session.run(
                    """
                    MATCH (t:TransaksiPengadaan {transaksi_id: $tx_id})
                    MATCH (d:Dokumen {doc_id: $doc_id})

                    MERGE (b:BahanMakanan {bahan_id: $bahan_id})
                    ON CREATE SET b.nama_standar = $nama_standar,
                                  b.kategori = $kategori,
                                  b.satuan_dasar = $satuan_norm

                    MERGE (i:Item {item_id: $item_id})
                    SET i.nama_bahan_asli = $nama_asli,
                        i.jumlah = $jumlah_asli,
                        i.satuan = $satuan_asli,
                        i.jumlah_ternormalisasi = $jumlah_norm,
                        i.satuan_ternormalisasi = $satuan_norm,
                        i.transaksi_id = $tx_id,
                        i.tahap = $jenis_dokumen,
                        i.waktu_tercatat = $waktu_tercatat

                    MERGE (bk:Bukti {bukti_id: $bukti_id})
                    SET bk.lokasi_spesifik = $lokasi,
                        bk.kutipan_teks = $kutipan,
                        bk.status_verifikasi = 'VERIFIED'

                    MERGE (d)-[:MEMUAT_ITEM]->(i)
                    MERGE (i)-[:MERUJUK_BAHAN {metode_cocok: $status_res}]->(b)
                    MERGE (i)-[:BAGIAN_DARI]->(t)
                    MERGE (i)-[:BERSUMBER_DARI]->(bk)
                    MERGE (bk)-[:TERDAPAT_PADA]->(d)
                    """,
                    tx_id=tx_id,
                    doc_id=doc_id,
                    bahan_id=bahan_id,
                    nama_standar=item["nama_standar"],
                    kategori=item.get("kategori", "Lainnya"),
                    satuan_norm=item.get("satuan_ternormalisasi", ""),
                    item_id=item_id,
                    nama_asli=item.get("nama_bahan_asli", ""),
                    jumlah_asli=item.get("jumlah_asli"),
                    satuan_asli=item.get("satuan_asli", ""),
                    jumlah_norm=item.get("jumlah_ternormalisasi"),
                    jenis_dokumen=jenis_dokumen,
                    waktu_tercatat=item.get("waktu_tercatat"),
                    bukti_id=bukti_id,
                    lokasi=item.get("lokasi_spesifik", ""),
                    kutipan=item.get("kutipan_asli", ""),
                    status_res=item.get("status_resolusi", "VERIFIED")
                )

                # Buat Node Tahapan spesifik (KebutuhanBahan / RAB / PurchaseOrder / PenerimaanBahan)
                self._create_stage_node(session, jenis_dokumen, aktor_id, tx_id, bahan_id, bukti_id, item, tanggal)

            # 3. Proses Komunikasi (Screenshot WA) jika ada
            for kom in verified_payload.get("extracted_communications", []):
                kom_id = kom.get("kom_id") or f"KOM_{uuid.uuid4().hex[:8].upper()}"
                bukti_kom_id = f"BKT_{uuid.uuid4().hex[:8].upper()}"
                session.run(
                    """
                    MATCH (t:TransaksiPengadaan {transaksi_id: $tx_id})
                    MATCH (d:Dokumen {doc_id: $doc_id})
                    MATCH (a:Aktor {aktor_id: $aktor_id})

                    MERGE (k:Komunikasi {kom_id: $kom_id})
                    SET k.media = 'WhatsApp',
                        k.waktu_kirim = $waktu_kirim,
                        k.pengirim_peran = $pengirim,
                        k.isi_pesan = $isi_pesan

                    MERGE (bk:Bukti {bukti_id: $bukti_kom_id})
                    SET bk.lokasi_spesifik = $lokasi,
                        bk.kutipan_teks = $isi_pesan,
                        bk.status_verifikasi = 'VERIFIED'

                    MERGE (a)-[:MEMBUAT {waktu: $waktu_kirim}]->(k)
                    MERGE (k)-[:MEMBAHAS]->(t)
                    MERGE (k)-[:BERSUMBER_DARI]->(bk)
                    MERGE (bk)-[:TERDAPAT_PADA]->(d)
                    """,
                    tx_id=tx_id,
                    doc_id=doc_id,
                    aktor_id=aktor_id,
                    kom_id=kom_id,
                    waktu_kirim=kom.get("waktu_kirim", ""),
                    pengirim=kom.get("pengirim", aktor_peran),
                    isi_pesan=kom.get("isi_pesan", ""),
                    bukti_kom_id=bukti_kom_id,
                    lokasi=kom.get("lokasi_spesifik", "")
                )

    def _create_stage_node(self, session, jenis_dokumen: str, aktor_id: str, tx_id: str, bahan_id: str, bukti_id: str, item: Dict[str, Any], tanggal: str):
        stage_id = f"STG_{uuid.uuid4().hex[:8].upper()}"
        params = {
            "stage_id": stage_id,
            "aktor_id": aktor_id,
            "tx_id": tx_id,
            "bahan_id": bahan_id,
            "bukti_id": bukti_id,
            "jml": item.get("jumlah_ternormalisasi"),
            "sat": item.get("satuan_ternormalisasi", ""),
            "waktu": item.get("waktu_tercatat"),
            "tanggal": tanggal
        }

        if jenis_dokumen == "Catatan_Kebutuhan":
            query = """
            MATCH (a:Aktor {aktor_id: $aktor_id}), (t:TransaksiPengadaan {transaksi_id: $tx_id}),
                  (b:BahanMakanan {bahan_id: $bahan_id}), (bk:Bukti {bukti_id: $bukti_id})
            CREATE (n:KebutuhanBahan {kebutuhan_id: $stage_id, jumlah_ternormalisasi: $jml, satuan: $sat, tanggal_catat: $tanggal})
            CREATE (a)-[:MENYUSUN_KEBUTUHAN]->(n)
            CREATE (n)-[:MERUJUK_BAHAN]->(b)
            CREATE (n)-[:BAGIAN_DARI]->(t)
            CREATE (n)-[:BERSUMBER_DARI]->(bk)
            """
        elif jenis_dokumen == "RAB":
            query = """
            MATCH (a:Aktor {aktor_id: $aktor_id}), (t:TransaksiPengadaan {transaksi_id: $tx_id}),
                  (b:BahanMakanan {bahan_id: $bahan_id}), (bk:Bukti {bukti_id: $bukti_id})
            CREATE (n:RAB {rab_id: $stage_id, jumlah_ternormalisasi: $jml, satuan: $sat, tanggal: $tanggal})
            CREATE (a)-[:MENYUSUN_RAB]->(n)
            CREATE (n)-[:MERUJUK_BAHAN]->(b)
            CREATE (n)-[:BAGIAN_DARI]->(t)
            CREATE (n)-[:BERSUMBER_DARI]->(bk)
            """
        elif jenis_dokumen == "PurchaseOrder":
            query = """
            MATCH (a:Aktor {aktor_id: $aktor_id}), (t:TransaksiPengadaan {transaksi_id: $tx_id}),
                  (b:BahanMakanan {bahan_id: $bahan_id}), (bk:Bukti {bukti_id: $bukti_id})
            CREATE (n:PurchaseOrder {po_id: $stage_id, jumlah_ternormalisasi: $jml, satuan: $sat, tanggal_pesan: $tanggal})
            CREATE (a)-[:MENERBITKAN_PO]->(n)
            CREATE (n)-[:MERUJUK_BAHAN]->(b)
            CREATE (n)-[:BAGIAN_DARI]->(t)
            CREATE (n)-[:BERSUMBER_DARI]->(bk)
            """
        elif jenis_dokumen in ("Bukti_Penerimaan", "Foto_Timemark"):
            query = """
            MATCH (a:Aktor {aktor_id: $aktor_id}), (t:TransaksiPengadaan {transaksi_id: $tx_id}),
                  (b:BahanMakanan {bahan_id: $bahan_id}), (bk:Bukti {bukti_id: $bukti_id})
            CREATE (n:PenerimaanBahan {penerimaan_id: $stage_id, jumlah_ternormalisasi: $jml, satuan: $sat, waktu_aktual: $waktu})
            CREATE (a)-[:MENCATAT_PENERIMAAN]->(n)
            CREATE (n)-[:MERUJUK_BAHAN]->(b)
            CREATE (n)-[:BAGIAN_DARI]->(t)
            CREATE (n)-[:BERSUMBER_DARI]->(bk)
            """
        else:
            return

        session.run(query, **params)

    def delete_document_from_graph(self, doc_id: str):
        with self.connector.driver.session() as session:
            session.run(
                """
                MATCH (d:Dokumen {doc_id: $doc_id})
                OPTIONAL MATCH (d)-[:MEMUAT_ITEM]->(i:Item)
                OPTIONAL MATCH (bk:Bukti)-[:TERDAPAT_PADA]->(d)
                OPTIONAL MATCH (k:Komunikasi)-[:BERSUMBER_DARI]->(bk)
                DETACH DELETE d, i, bk, k
                """,
                doc_id=doc_id
            )

    def delete_transaction_from_graph(self, transaksi_id: str):
        with self.connector.driver.session() as session:
            session.run(
                """
                MATCH (t:TransaksiPengadaan {transaksi_id: $tx_id})
                OPTIONAL MATCH (n)-[:BAGIAN_DARI]->(t)
                OPTIONAL MATCH (n)-[:BERSUMBER_DARI]->(bk:Bukti)
                OPTIONAL MATCH (bk)-[:TERDAPAT_PADA]->(d:Dokumen)
                OPTIONAL MATCH (k:Komunikasi)-[:MEMBAHAS]->(t)
                DETACH DELETE t, n, bk, d, k
                """,
                tx_id=transaksi_id
            )

