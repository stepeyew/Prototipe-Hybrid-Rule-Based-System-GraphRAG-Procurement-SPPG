import json
import tempfile
from pathlib import Path
from datetime import date
import pandas as pd
import streamlit as st
from streamlit_agraph import agraph, Node, Edge, Config

from config.settings import DATA_EXTRACTED_DIR, DATA_VERIFIED_DIR
from backend.extractor import MultimodalExtractor
from backend.entity_resolver import EntityResolver
from backend.graph_builder import KnowledgeGraphBuilder
from backend.rule_engine import RuleBasedAnalyzer
from backend.graph_rag import GraphRAGSynthesizer
from backend.state_tracker import PostgresStateTracker
from backend.neo4j_connector import Neo4jConnector

st.set_page_config(
    page_title="Prototipe Hybrid RBS-GraphRAG SPPG",
    layout="wide"
)

st.title("Prototipe Analisis Pengadaan Bahan Makanan SPPG")
st.caption("Integrasi Hybrid Rule-Based System – GraphRAG | SPPG Wajo Tempe Campalagi")

tab1, tab2, tab3, tab4 = st.tabs([
    "1. Unggah & Ekstraksi Dokumen",
    "2. Verifikasi Human-in-the-Loop",
    "3. Analisis Hybrid & Rekomendasi",
    "4. Audit Jejak Bukti, Graf & State Log"
])

# ==============================================================================
# TAB 1: UNGGAH & EKSTRAKSI MULTIMODAL
# ==============================================================================
with tab1:
    st.subheader("Unggah Dokumen Pengadaan (Multimodal)")
    col1, col2, col3 = st.columns(3)
    with col1:
        tgl_pengadaan = st.date_input("Tanggal Siklus Pengadaan", value=date.today())
        tx_id_input = st.text_input(
            "ID Transaksi (samakan untuk dokumen dalam 1 siklus)",
            value=f"TX_{date.today().strftime('%Y%m%d')}"
        )
    with col2:
        opsi_jenis_dokumen = {
            "Catatan Kebutuhan Bahan (Ahli Gizi / Chef)": "Catatan_Kebutuhan",
            "Rencana Anggaran Biaya / RAB (Akuntan)": "RAB",
            "Daftar Pesanan ke Supplier / PO (File / Chat WA)": "PurchaseOrder",
            "Form / Nota Bukti Penerimaan Barang": "Bukti_Penerimaan",
            "Foto Penerimaan dengan Stempel Waktu (Timemark)": "Foto_Timemark",
            "Tangkapan Layar Percakapan / Koordinasi (WhatsApp)": "Screenshot_WA"
        }
        label_dok_dipilih = st.selectbox(
            "Jenis Dokumen Sumber",
            list(opsi_jenis_dokumen.keys()),
            key="pilih_jenis_dok"
        )
        jenis_dok = opsi_jenis_dokumen[label_dok_dipilih]

    with col3:
        daftar_aktor = ["Ahli_Gizi", "Akuntan", "Chef", "Penerima", "PIC_Mitra", "Kepala_SPPG"]
        default_aktor_map = {
            "Catatan_Kebutuhan": "Ahli_Gizi",
            "RAB": "Akuntan",
            "PurchaseOrder": "PIC_Mitra",
            "Bukti_Penerimaan": "Penerima",
            "Foto_Timemark": "Penerima",
            "Screenshot_WA": "PIC_Mitra"
        }
        aktor_bawaan = default_aktor_map.get(jenis_dok, "Ahli_Gizi")
        idx_bawaan = daftar_aktor.index(aktor_bawaan)

        aktor_peran = st.selectbox(
            "Aktor Pembuat / Pengirim",
            daftar_aktor,
            index=idx_bawaan,
            key=f"aktor_untuk_{jenis_dok}"
        )

    uploaded_files = st.file_uploader(
        "Pilih file (Excel .xlsx, Word .docx, PDF .pdf, atau Gambar/Foto Timemark/SS WA .jpg/.png)",
        type=["xlsx", "xls", "docx", "pdf", "jpg", "jpeg", "png"],
        accept_multiple_files=True
    )

    if st.button("Proses Ekstraksi & Resolusi Entitas", type="primary"):
        if not uploaded_files:
            st.warning("Silakan pilih minimal satu file terlebih dahulu.")
        else:
            extractor = MultimodalExtractor()
            resolver = EntityResolver()
            tracker = None
            try:
                tracker = PostgresStateTracker()
            except Exception as e:
                st.warning(f"Catatan State Tracker PostgreSQL: {e}")

            for up_file in uploaded_files:
                with st.spinner(f"Mengekstrak {up_file.name}..."):
                    with tempfile.NamedTemporaryFile(delete=False, suffix=f"_{up_file.name}") as tmp:
                        tmp.write(up_file.getvalue())
                        tmp_path = tmp.name

                    extracted = extractor.process_document(
                        file_path=tmp_path,
                        jenis_dokumen=jenis_dok,
                        aktor_peran=aktor_peran,
                        tanggal_pengadaan=str(tgl_pengadaan),
                        transaksi_id=tx_id_input.strip()
                    )
                    resolved = resolver.resolve_document_payload(extracted)

                    out_files = list(DATA_EXTRACTED_DIR.glob(f"{extracted['doc_id']}_*.json"))
                    if out_files:
                        with open(out_files[0], "w", encoding="utf-8") as f:
                            json.dump(resolved, f, indent=2, ensure_ascii=False)

                    if tracker:
                        tracker.upsert_document_state(resolved)

                    st.success(
                        f"Berhasil mengekstrak **{up_file.name}** "
                        f"({len(resolved.get('resolved_items', []))} item, "
                        f"{len(resolved.get('extracted_communications', []))} pesan)."
                    )
            if tracker:
                tracker.close()

# ==============================================================================
# TAB 2: VERIFIKASI HUMAN-IN-THE-LOOP & INJEKSI KE NEO4J
# ==============================================================================
with tab2:
    st.subheader("Tinjauan & Validasi Data Sebelum Masuk Knowledge Graph")

    # Gabungkan file JSON lokal + data tersimpan permanen di Cloud PostgreSQL tanpa duplikasi
    docs_map: dict = {}
    seen_doc_ids = set()
    try:
        pg_tracker = PostgresStateTracker()
        for p_doc in pg_tracker.get_all_document_payloads():
            label_key = f"{p_doc['doc_id']} | {p_doc['nama_file_asli']} ({p_doc['jenis_dokumen']})"
            docs_map[label_key] = p_doc
            seen_doc_ids.add(p_doc["doc_id"])
        pg_tracker.close()
    except Exception:
        pass

    for f_local in sorted(DATA_EXTRACTED_DIR.glob("*.json")):
        local_doc = json.loads(f_local.read_text(encoding="utf-8"))
        if local_doc["doc_id"] not in seen_doc_ids:
            label_key = f"{local_doc['doc_id']} | {local_doc['nama_file_asli']} ({local_doc['jenis_dokumen']})"
            docs_map[label_key] = local_doc
            seen_doc_ids.add(local_doc["doc_id"])

    if not docs_map:
        st.info("Belum ada dokumen yang diunggah.")
    else:
        selected_name = st.selectbox("Pilih Dokumen Hasil Ekstraksi", list(docs_map.keys()))
        doc_data = docs_map[selected_name]
        safe_filename = f"{doc_data['doc_id']}_{Path(doc_data['nama_file_asli']).stem}.json"
        selected_path = DATA_EXTRACTED_DIR / safe_filename

        st.markdown(
            f"**ID Dokumen:** `{doc_data['doc_id']}` | **Transaksi:** `{doc_data['transaksi_id']}` | "
            f"**Jenis:** `{doc_data['jenis_dokumen']}` | **Aktor:** `{doc_data['aktor_peran']}` | "
            f"**Status:** `{doc_data.get('status_verifikasi', 'MENUNGGU_VERIFIKASI')}`"
        )

        raw_path = Path(doc_data["path_raw"])
        if raw_path.exists() and raw_path.suffix.lower() in (".jpg", ".jpeg", ".png"):
            with st.expander("Lihat Pratinjau Gambar Sumber Asli"):
                st.image(str(raw_path), width=450)

        items = doc_data.get("resolved_items", [])
        if items:
            st.markdown("#### Koreksi Item Bahan & Pencocokan Entitas")
            df_items = pd.DataFrame(items)
            cols_show = [
                "nama_bahan_asli", "nama_standar", "kategori",
                "skor_kecocokan",
                "jumlah_ternormalisasi", "satuan_ternormalisasi",
                "waktu_tercatat", "lokasi_spesifik"
            ]
            edited_df = st.data_editor(
                df_items[cols_show],
                use_container_width=True,
                num_rows="dynamic",
                column_config={
                    "nama_bahan_asli": st.column_config.TextColumn("Nama Bahan Asli"),
                    "nama_standar": st.column_config.TextColumn("Nama Standar (Samakan Antar-Dokumen)"),
                    "kategori": st.column_config.SelectboxColumn(
                        "Kategori",
                        help="Pilih kategori untuk menentukan aturan jadwal penerimaan",
                        options=["Hewani", "Bumbu", "Sayuran", "Buah", "Nabati", "Sembako", "Lainnya"],
                        required=True,
                    ),
                    "skor_kecocokan": st.column_config.NumberColumn("Skor (%)", disabled=True),
                    "jumlah_ternormalisasi": st.column_config.NumberColumn("Jumlah", format="%.2f"),
                    "satuan_ternormalisasi": st.column_config.TextColumn("Satuan"),
                    "waktu_tercatat": st.column_config.TextColumn("Waktu Tercatat"),
                    "lokasi_spesifik": st.column_config.TextColumn("Lokasi Bukti", disabled=True),
                },
                key=f"editor_{doc_data['doc_id']}"
            )
        else:
            edited_df = pd.DataFrame()
            st.info("Tidak ada item tabel pada dokumen ini.")

        comms = doc_data.get("extracted_communications", [])
        if comms:
            st.markdown("#### Koreksi Ekstraksi Pesan Komunikasi (WhatsApp)")
            df_comms = pd.DataFrame(comms)
            edited_comms = st.data_editor(df_comms, use_container_width=True, key=f"comm_{doc_data['doc_id']}")
        else:
            edited_comms = pd.DataFrame()

        col_btn1, col_btn2, col_btn3 = st.columns(3)
        with col_btn1:
            simpan_clicked = st.button(
                "Verifikasi & Simpan ke Neo4j Knowledge Graph",
                type="primary",
                use_container_width=True
            )
        with col_btn2:
            reset_clicked = st.button(
                "Reset Editan Tabel",
                use_container_width=True,
                help="Kembalikan isi tabel ke hasil ekstraksi awal"
            )
        with col_btn3:
            hapus_clicked = st.button(
                "Hapus Dokumen Ini",
                use_container_width=True,
                help="Hapus hasil ekstraksi dokumen ini jika salah unggah"
            )

        if reset_clicked:
            for k in (f"editor_{doc_data['doc_id']}", f"comm_{doc_data['doc_id']}"):
                if k in st.session_state:
                    del st.session_state[k]
            st.rerun()

        if hapus_clicked:
            if selected_path.exists():
                selected_path.unlink()
            verified_file_check = DATA_VERIFIED_DIR / selected_path.name
            if verified_file_check.exists():
                verified_file_check.unlink()
            try:
                pg_del = PostgresStateTracker()
                pg_del.delete_document_state(doc_data["doc_id"])
                pg_del.close()
            except Exception:
                pass
            st.rerun()

        if simpan_clicked:
            updated_items = []
            for idx, row in edited_df.iterrows():
                orig = items[idx] if idx < len(items) else {}
                updated_items.append({
                    "item_id": orig.get("item_id", f"ITM_MAN_{idx+1}"),
                    "nama_bahan_asli": row.get("nama_bahan_asli", ""),
                    "bahan_id": orig.get("bahan_id"),
                    "nama_standar": row.get("nama_standar", ""),
                    "kategori": row.get("kategori", "Lainnya"),
                    "skor_kecocokan": row.get("skor_kecocokan", 100.0),
                    "status_resolusi": "VERIFIED_BY_USER",
                    "jumlah_asli": orig.get("jumlah_asli", row.get("jumlah_ternormalisasi")),
                    "satuan_asli": orig.get("satuan_asli", row.get("satuan_ternormalisasi")),
                    "jumlah_ternormalisasi": float(row["jumlah_ternormalisasi"]) if pd.notna(row.get("jumlah_ternormalisasi")) else None,
                    "satuan_ternormalisasi": str(row.get("satuan_ternormalisasi", "")),
                    "waktu_tercatat": str(row["waktu_tercatat"]) if pd.notna(row.get("waktu_tercatat")) and str(row["waktu_tercatat"]).strip() != "" else None,
                    "lokasi_spesifik": str(row.get("lokasi_spesifik", "")),
                    "kutipan_asli": orig.get("kutipan_asli", "")
                })

            doc_data["resolved_items"] = updated_items
            if not edited_comms.empty:
                doc_data["extracted_communications"] = edited_comms.to_dict(orient="records")
            doc_data["status_verifikasi"] = "VERIFIED"

            verified_path = DATA_VERIFIED_DIR / selected_path.name
            with open(verified_path, "w", encoding="utf-8") as f:
                json.dump(doc_data, f, indent=2, ensure_ascii=False)

            with st.spinner("Menyimpan ke Neo4j AuraDB & memperbarui state di PostgreSQL..."):
                builder = KnowledgeGraphBuilder()
                builder.ingest_verified_document(doc_data)
                builder.close()

                try:
                    tracker = PostgresStateTracker()
                    tracker.upsert_document_state(doc_data)
                    tracker.close()
                except Exception as e:
                    st.warning(f"Gagal mencatat state ke PostgreSQL: {e}")

            st.success(f"Data terverifikasi disimpan ke `{verified_path.name}`, diinjeksi ke Neo4j AuraDB, dan dicatat di PostgreSQL!")
        st.divider()
        with st.expander("Kelola & Hapus Daftar File Berdasarkan Tanggal / ID Transaksi", expanded=True):
            semua_tx = sorted({d["transaksi_id"] for d in docs_map.values()}, reverse=True)
            pilih_tx_hapus = st.selectbox(
                "Pilih Tanggal / ID Transaksi untuk Melihat Daftar File",
                semua_tx,
                key="filter_tx_hapus"
            )

            daftar_file_tx = [
                {
                    "ID Dokumen": d["doc_id"],
                    "Tanggal": d.get("tanggal_pengadaan", "-"),
                    "Nama File": d["nama_file_asli"],
                    "Jenis Dokumen": d["jenis_dokumen"],
                    "Aktor": d["aktor_peran"],
                    "Status": d.get("status_verifikasi", "-"),
                    "Jumlah Item": len(d.get("resolved_items", []))
                }
                for d in docs_map.values() if d["transaksi_id"] == pilih_tx_hapus
            ]

            st.dataframe(pd.DataFrame(daftar_file_tx), use_container_width=True, hide_index=True)

            col_del1, col_del2 = st.columns(2)
            with col_del1:
                opsi_file_satuan = {
                    f"{item['ID Dokumen']} - {item['Nama File']} ({item['Jenis Dokumen']})": item["ID Dokumen"]
                    for item in daftar_file_tx
                }
                target_doc_label = st.selectbox(
                    "Pilih Satu File untuk Dihapus",
                    list(opsi_file_satuan.keys()),
                    key="pilih_doc_satuan_hapus"
                )
                if st.button("Hapus File Terpilih", use_container_width=True, key="btn_del_single"):
                    target_doc_id = opsi_file_satuan[target_doc_label]
                    for p_file in list(DATA_EXTRACTED_DIR.glob(f"{target_doc_id}_*.json")) + list(DATA_VERIFIED_DIR.glob(f"{target_doc_id}_*.json")):
                        p_file.unlink(missing_ok=True)
                    try:
                        pg = PostgresStateTracker()
                        pg.delete_document_state(target_doc_id)
                        pg.close()
                    except Exception:
                        pass
                    try:
                        gb = KnowledgeGraphBuilder()
                        gb.delete_document_from_graph(target_doc_id)
                        gb.close()
                    except Exception:
                        pass
                    st.success(f"Dokumen `{target_doc_id}` berhasil dihapus dari PostgreSQL & Neo4j!")
                    st.rerun()

            with col_del2:
                st.write("")
                st.write("")
                if st.button(f"Hapus Seluruh File pada Transaksi {pilih_tx_hapus}", type="primary", use_container_width=True, key="btn_del_tx"):
                    for item in daftar_file_tx:
                        did = item["ID Dokumen"]
                        for p_file in list(DATA_EXTRACTED_DIR.glob(f"{did}_*.json")) + list(DATA_VERIFIED_DIR.glob(f"{did}_*.json")):
                            p_file.unlink(missing_ok=True)
                    try:
                        pg = PostgresStateTracker()
                        pg.delete_transaction_states(pilih_tx_hapus)
                        pg.close()
                    except Exception:
                        pass
                    try:
                        gb = KnowledgeGraphBuilder()
                        gb.delete_transaction_from_graph(pilih_tx_hapus)
                        gb.close()
                    except Exception:
                        pass
                    st.success(f"Seluruh file & graf untuk transaksi `{pilih_tx_hapus}` berhasil dihapus!")
                    st.rerun()

# ==============================================================================
# TAB 3: ANALISIS HYBRID (RULE-BASED + GRAPHRAG + LLM)
# ==============================================================================
with tab3:
    st.subheader("Evaluasi Aturan & Sintesis Analisis Berbasis Bukti")
    tx_set = set()
    try:
        pg_tx = PostgresStateTracker()
        tx_set.update(pg_tx.get_distinct_transaction_ids())
        pg_tx.close()
    except Exception:
        pass
    try:
        neo_conn = Neo4jConnector()
        tx_set.update(neo_conn.get_all_transaction_ids())
        neo_conn.close()
    except Exception:
        pass
    for p in DATA_VERIFIED_DIR.glob("*.json"):
        tx_set.add(json.loads(p.read_text(encoding="utf-8"))["transaksi_id"])
    tx_ids = sorted(tx_set, reverse=True)

    tx_selected = st.selectbox("Pilih ID Transaksi Pengadaan", tx_ids, key="select_tx_tab3") if tx_ids else st.text_input("Masukkan ID Transaksi (mis. TX_20261129)", key="input_tx_tab3")

    if tx_selected:
        with st.expander(f"Lihat / Hapus Dokumen Siap Analisis pada Transaksi {tx_selected}", expanded=True):
            dok_map_t3 = {}
            try:
                neo_conn = Neo4jConnector()
                for d_neo in neo_conn.get_documents_by_transaction(tx_selected):
                    dok_map_t3[d_neo["doc_id"]] = {
                        "ID Dokumen": d_neo["doc_id"],
                        "Nama File": d_neo["nama_file"],
                        "Jenis Dokumen": d_neo["jenis_dokumen"],
                        "Aktor": d_neo["aktor"],
                        "Jumlah Item": d_neo["jumlah_item"],
                        "Sumber": "Neo4j Knowledge Graph"
                    }
                neo_conn.close()
            except Exception:
                pass

            try:
                pg_t3 = PostgresStateTracker()
                for p_doc in pg_t3.get_all_document_payloads():
                    if p_doc.get("transaksi_id") == tx_selected and p_doc.get("status_verifikasi") == "VERIFIED":
                        if p_doc["doc_id"] not in dok_map_t3:
                            dok_map_t3[p_doc["doc_id"]] = {
                                "ID Dokumen": p_doc["doc_id"],
                                "Nama File": p_doc["nama_file_asli"],
                                "Jenis Dokumen": p_doc["jenis_dokumen"],
                                "Aktor": p_doc["aktor_peran"],
                                "Jumlah Item": len(p_doc.get("resolved_items", [])),
                                "Sumber": "PostgreSQL Verified"
                            }
                pg_t3.close()
            except Exception:
                pass

            dok_siap = list(dok_map_t3.values())
            if dok_siap:
                st.dataframe(pd.DataFrame(dok_siap), use_container_width=True, hide_index=True)

                c_t3_1, c_t3_2 = st.columns(2)
                with c_t3_1:
                    opsi_t3 = {
                        f"{d['ID Dokumen']} - {d['Nama File']} ({d['Jenis Dokumen']})": d["ID Dokumen"]
                        for d in dok_siap
                    }
                    pilih_doc_t3 = st.selectbox("Pilih Dokumen untuk Dihapus", list(opsi_t3.keys()), key="sel_del_t3")
                    if st.button("Hapus Dokumen Terpilih", use_container_width=True, key="btn_del_one_t3"):
                        did = opsi_t3[pilih_doc_t3]
                        for pf in list(DATA_EXTRACTED_DIR.glob(f"{did}_*.json")) + list(DATA_VERIFIED_DIR.glob(f"{did}_*.json")):
                            pf.unlink(missing_ok=True)
                        try:
                            pg = PostgresStateTracker()
                            pg.delete_document_state(did)
                            pg.close()
                        except Exception:
                            pass
                        try:
                            gb = KnowledgeGraphBuilder()
                            gb.delete_document_from_graph(did)
                            gb.close()
                        except Exception:
                            pass
                        st.success(f"Dokumen `{did}` dihapus dari Neo4j & PostgreSQL!")
                        st.rerun()

                with c_t3_2:
                    st.write("")
                    st.write("")
                    if st.button(f"Hapus Semua Data Transaksi {tx_selected}", type="primary", use_container_width=True, key="btn_del_all_t3"):
                        for d in dok_siap:
                            for pf in list(DATA_EXTRACTED_DIR.glob(f"{d['ID Dokumen']}_*.json")) + list(DATA_VERIFIED_DIR.glob(f"{d['ID Dokumen']}_*.json")):
                                pf.unlink(missing_ok=True)
                        try:
                            pg = PostgresStateTracker()
                            pg.delete_transaction_states(tx_selected)
                            pg.close()
                        except Exception:
                            pass
                        try:
                            gb = KnowledgeGraphBuilder()
                            gb.delete_transaction_from_graph(tx_selected)
                            gb.close()
                        except Exception:
                            pass
                        st.session_state.pop("saved_report", None)
                        st.session_state.pop("saved_rbs_res", None)
                        st.success(f"Seluruh data transaksi `{tx_selected}` berhasil dihapus!")
                        st.rerun()
            else:
                st.info("Belum ada dokumen berstatus VERIFIED pada transaksi ini. Silakan buka Tab 2 dan klik 'Verifikasi & Simpan ke Neo4j Knowledge Graph'.")

    pertanyaan_user = st.text_area(
        "Pertanyaan Spesifik (Opsional - kosongkan untuk audit menyeluruh transaksi ini)",
        placeholder="Contoh: Mengapa jumlah jeruk manis berbeda antara RAB dan penerimaan, dan apakah bahan hewani terlambat?",
        key="q_tab3"
    )

    if st.button("Jalankan Analisis Hybrid (RBS + GraphRAG)", type="primary", key="btn_run_tab3"):
        if not tx_selected:
            st.warning("Pilih atau masukkan ID Transaksi terlebih dahulu.")
        else:
            with st.spinner("Menjalankan Rule-Based System & GraphRAG Traversal..."):
                rbs = RuleBasedAnalyzer()
                rbs_res = rbs.evaluate_transaction(tx_selected)
                rbs.close()

                grag = GraphRAGSynthesizer()
                report = grag.generate_grounded_analysis(tx_selected, rbs_res, pertanyaan_user)
                grag.close()

                try:
                    tracker = PostgresStateTracker()
                    tracker.log_analysis_result(report)
                    tracker.close()
                except Exception:
                    pass

                st.session_state["saved_rbs_res"] = rbs_res
                st.session_state["saved_report"] = report
                st.session_state["saved_tx"] = tx_selected

    if "saved_report" in st.session_state:
        rbs_res = st.session_state["saved_rbs_res"]
        report = st.session_state["saved_report"]
        st.caption(f"Menampilkan hasil analisis tersimpan untuk transaksi: **{st.session_state.get('saved_tx')}**")

        st.markdown("### 1. Hasil Pemeriksaan Deterministik (Rule-Based System)")
        if rbs_res["findings"]:
            df_findings = pd.DataFrame(rbs_res["findings"])

            kategori_display = [
                ("Ketidaksesuaian_Bahan", "A. Evaluasi Ketidaksesuaian Bahan & Kuantitas (RBS-QTY-01 / RBS-ITEM-02)"),
                ("Keterlambatan_Penerimaan", "B. Evaluasi Ketepatan Waktu & Keterlambatan Penerimaan (RBS-TIME-03)"),
                ("Miskomunikasi_Antaraktor", "C. Evaluasi Kelengkapan & Miskomunikasi Antaraktor (RBS-ITEM-02 / RBS-COMM-04)")
            ]

            for kat_kode, kat_judul in kategori_display:
                st.markdown(f"#### {kat_judul}")
                df_sub = df_findings[df_findings["kategori_masalah"] == kat_kode]
                if not df_sub.empty:
                    st.dataframe(
                        df_sub.drop(columns=["kategori_masalah"]),
                        use_container_width=True,
                        hide_index=True
                    )
                else:
                    st.caption("Tidak ada temuan pada kategori masalah ini.")
        else:
            st.info("Tidak ada temuan aturan yang terpicu (pastikan minimal 2 dokumen tahapan sudah diinjeksi).")

        synth = report.get("graphrag_synthesis", {})
        if synth:
            st.markdown("### 2. Sintesis Penjelasan & Tingkat Kepastian (GraphRAG)")
            st.info(synth.get("ringkasan_eksekutif", ""))

            for idx, temuan in enumerate(synth.get("analisis_temuan", []), start=1):
                with st.expander(f"Temuan #{idx}: {temuan.get('topik_masalah')} — [{temuan.get('tingkat_kepastian')}]", expanded=True):
                    st.write(f"**Kategori:** {temuan.get('kategori')}")
                    st.write(f"**Penjelasan Terlacak:** {temuan.get('penjelasan_terlacak')}")
                    st.write(f"**Bukti Pendukung:** `{', '.join(temuan.get('bukti_pendukung', []))}`")

            st.markdown("### 3. Rekomendasi Tindak Lanjut (Pendukung Keputusan)")
            for rek in synth.get("rekomendasi_tindak_lanjut", []):
                st.markdown(
                    f"- **Kepada {rek.get('aktor_tujuan')}:** {rek.get('tindakan_disarankan')} "
                    f"*(Dasar Bukti: `{rek.get('dasar_bukti')}`)*"
                )
        else:
            st.warning("Sintesis GraphRAG belum terbentuk pada laporan ini. Klik ulang tombol 'Jalankan Analisis Hybrid'.")
            
# ==============================================================================
# TAB 4: AUDIT JEJAK BUKTI, VISUALISASI GRAF & STATE LOG (POSTGRESQL)
# ==============================================================================
with tab4:
    st.subheader("Visualisasi Knowledge Graph, Jejak Bukti & State Tracking")

    if tx_ids:
        tx_audit = st.selectbox("Pilih Transaksi untuk Inspeksi Graf & Bukti", tx_ids, key="audit_tx")
        if st.button("Muat Graf & Jejak Bukti", type="primary", key="btn_audit_tab4"):
            grag = GraphRAGSynthesizer()
            sub = grag.retrieve_evidence_subgraph(tx_audit)
            grag.close()
            st.session_state["saved_subgraph"] = sub
            st.session_state["saved_audit_tx"] = tx_audit

        if "saved_subgraph" in st.session_state:
            sub = st.session_state["saved_subgraph"]
            item_rows = sub.get("jejak_item_dokumen", [])

            if item_rows:
                st.markdown("#### 1. Visualisasi Interaktif Property Graph (Neo4j)")
                st.caption("Warna Node: **Ungu** = Aktor | **Biru** = Dokumen | **Hijau** = Bahan Makanan | **Oranye** = Bukti")

                nodes_dict = {}
                edges_list = []
                edge_keys = set()

                for row in item_rows:
                    aktor_id = f"AKT_{row['aktor']}"
                    doc_id = row["doc_id"]
                    bahan_id = row["bahan_id"]
                    bukti_id = row["bukti_id"]

                    if aktor_id not in nodes_dict:
                        nodes_dict[aktor_id] = Node(id=aktor_id, label=f"Aktor:\n{row['aktor']}", size=25, color="#7E57C2")
                    if doc_id not in nodes_dict:
                        nodes_dict[doc_id] = Node(id=doc_id, label=f"{row['jenis_dokumen']}\n({doc_id})", size=22, color="#29B6F6")
                    if bahan_id not in nodes_dict:
                        nodes_dict[bahan_id] = Node(id=bahan_id, label=row["nama_bahan"], size=28, color="#66BB6A")
                    if bukti_id not in nodes_dict:
                        lbl_qty = f"{row['jumlah']} {row['satuan']}" if row.get("jumlah") is not None else "Info"
                        nodes_dict[bukti_id] = Node(id=bukti_id, label=f"{bukti_id}\n({lbl_qty})", size=18, color="#FFA726")

                    e1 = (aktor_id, doc_id, "MEMBUAT")
                    e2 = (doc_id, bahan_id, f"MEMUAT ({row.get('jumlah') or ''})")
                    e3 = (bahan_id, bukti_id, "BERSUMBER_DARI")

                    for src, dst, lbl in (e1, e2, e3):
                        if (src, dst, lbl) not in edge_keys:
                            edge_keys.add((src, dst, lbl))
                            edges_list.append(Edge(source=src, target=dst, label=lbl))

                graph_config = Config(
                    width=950,
                    height=450,
                    directed=True,
                    physics=True,
                    hierarchical=False
                )
                agraph(nodes=list(nodes_dict.values()), edges=edges_list, config=graph_config)

            st.markdown("#### 2. Tabel Jejak Item & Dokumen Sumber")
            st.dataframe(pd.DataFrame(item_rows), use_container_width=True)

            st.markdown("#### 3. Tabel Jejak Komunikasi (WhatsApp)")
            if sub.get("jejak_komunikasi"):
                st.dataframe(pd.DataFrame(sub["jejak_komunikasi"]), use_container_width=True)
            else:
                st.info("Tidak ada node Komunikasi pada transaksi ini.")
    else:
        st.info("Belum ada transaksi terverifikasi di sesi ini.")

    st.divider()
    st.markdown("#### 4. State Tracking & Audit Log (Cloud PostgreSQL - Neon)")
    if st.button("Segarkan Log State dari PostgreSQL", key="btn_pg_refresh"):
        try:
            tracker = PostgresStateTracker()
            st.session_state["pg_doc_states"] = tracker.get_all_document_states()
            st.session_state["pg_analysis_logs"] = tracker.get_analysis_logs()
            tracker.close()
        except Exception as e:
            st.error(f"Gagal membaca PostgreSQL: {e}")

    if "pg_doc_states" in st.session_state:
        st.markdown("**Riwayat Status Dokumen (`document_states`):**")
        st.dataframe(pd.DataFrame(st.session_state["pg_doc_states"]), use_container_width=True)
    if "pg_analysis_logs" in st.session_state:
        st.markdown("**Riwayat Eksekusi Analisis (`analysis_logs`):**")
        st.dataframe(pd.DataFrame(st.session_state["pg_analysis_logs"]), use_container_width=True)
