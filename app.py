import json
import tempfile
from pathlib import Path
from datetime import date
import pandas as pd
import streamlit as st

from config.settings import DATA_EXTRACTED_DIR, DATA_VERIFIED_DIR
from backend.extractor import MultimodalExtractor
from backend.entity_resolver import EntityResolver
from backend.graph_builder import KnowledgeGraphBuilder
from backend.rule_engine import RuleBasedAnalyzer
from backend.graph_rag import GraphRAGSynthesizer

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
    "4. Audit Jejak Bukti & Graf"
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
            "ID Transaksi (opsional, otomatis jika kosong)",
            value=f"TX_{date.today().strftime('%Y%m%d')}"
        )
    with col2:
        jenis_dok = st.selectbox(
            "Jenis Dokumen Sumber",
            ["Catatan_Kebutuhan", "RAB", "PurchaseOrder", "Bukti_Penerimaan", "Foto_Timemark", "Screenshot_WA"]
        )
    with col3:
        aktor_peran = st.selectbox(
            "Aktor Pembuat / Pengirim",
            ["Ahli_Gizi", "Akuntan", "Chef", "Penerima", "PIC_Mitra", "Kepala_SPPG"]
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
            for up_file in uploaded_files:
                with st.spinner(f"Mengekstrak {up_file.name}..."):
                    suffix = Path(up_file.name).suffix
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

                    # Perbarui file JSON di 02_extracted dengan hasil Entity Resolution
                    out_files = list(DATA_EXTRACTED_DIR.glob(f"{extracted['doc_id']}_*.json"))
                    if out_files:
                        with open(out_files[0], "w", encoding="utf-8") as f:
                            json.dump(resolved, f, indent=2, ensure_ascii=False)

                    st.success(
                        f"Berhasil mengekstrak **{up_file.name}** "
                        f"({len(resolved.get('resolved_items', []))} item, "
                        f"{len(resolved.get('extracted_communications', []))} pesan)."
                    )

# ==============================================================================
# TAB 2: VERIFIKASI HUMAN-IN-THE-LOOP & INJEKSI KE NEO4J
# ==============================================================================
with tab2:
    st.subheader("Tinjauan & Validasi Data Sebelum Masuk Knowledge Graph")
    extracted_files = sorted(DATA_EXTRACTED_DIR.glob("*.json"))

    if not extracted_files:
        st.info("Belum ada hasil ekstraksi di folder data/02_extracted.")
    else:
        file_options = {f.name: f for f in extracted_files}
        selected_name = st.selectbox("Pilih Dokumen Hasil Ekstraksi", list(file_options.keys()))
        selected_path = file_options[selected_name]

        with open(selected_path, "r", encoding="utf-8") as f:
            doc_data = json.load(f)

        st.markdown(
            f"**ID Dokumen:** `{doc_data['doc_id']}` | **Transaksi:** `{doc_data['transaksi_id']}` | "
            f"**Jenis:** `{doc_data['jenis_dokumen']}` | **Aktor:** `{doc_data['aktor_peran']}`"
        )

        # Pratinjau file gambar asli jika sumber berupa foto/screenshot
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
                "skor_kecocokan", "status_resolusi",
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
                        options=["Hewani", "Bumbu", "Buah", "Nabati", "Sembako", "Lainnya"],
                        required=True,
                    ),
                    "skor_kecocokan": st.column_config.NumberColumn("Skor (%)", disabled=True),
                    "status_resolusi": st.column_config.TextColumn("Status Resolusi", disabled=True),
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

        # --- TOMBOL AKSI (SIMPAN, RESET TABEL, HAPUS DOKUMEN) ---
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
            editor_key = f"editor_{doc_data['doc_id']}"
            comm_key = f"comm_{doc_data['doc_id']}"
            if editor_key in st.session_state:
                del st.session_state[editor_key]
            if comm_key in st.session_state:
                del st.session_state[comm_key]
            st.rerun()

        if hapus_clicked:
            if selected_path.exists():
                selected_path.unlink()
            verified_file_check = DATA_VERIFIED_DIR / selected_path.name
            if verified_file_check.exists():
                verified_file_check.unlink()
            st.rerun()

        if simpan_clicked:
            # Gabungkan kembali hasil koreksi ke payload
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

            with st.spinner("Menyimpan node dan relasi ke Neo4j AuraDB..."):
                builder = KnowledgeGraphBuilder()
                builder.ingest_verified_document(doc_data)
                builder.close()

            st.success(f"Data terverifikasi disimpan ke `{verified_path.name}` dan berhasil diinjeksi ke Neo4j AuraDB!")


# ==============================================================================
# TAB 3: ANALISIS HYBRID (RULE-BASED + GRAPHRAG + LLM)
# ==============================================================================
with tab3:
    st.subheader("Evaluasi Aturan & Sintesis Analisis Berbasis Bukti")
    verified_files = list(DATA_VERIFIED_DIR.glob("*.json"))
    tx_ids = sorted({json.loads(p.read_text(encoding="utf-8"))["transaksi_id"] for p in verified_files}) if verified_files else []

    tx_selected = st.selectbox("Pilih ID Transaksi Pengadaan", tx_ids, key="select_tx_tab3") if tx_ids else st.text_input("Masukkan ID Transaksi (mis. TX_20261129)", key="input_tx_tab3")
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

                # Simpan hasil ke session_state agar tidak hilang saat pindah tab
                st.session_state["saved_rbs_res"] = rbs_res
                st.session_state["saved_report"] = report
                st.session_state["saved_tx"] = tx_selected

    # Tampilkan hasil yang tersimpan di session_state (tetap bertahan saat pindah tab)
    if "saved_report" in st.session_state:
        rbs_res = st.session_state["saved_rbs_res"]
        report = st.session_state["saved_report"]
        st.caption(f"Menampilkan hasil analisis tersimpan untuk transaksi: **{st.session_state.get('saved_tx')}**")

        st.markdown("### 1. Hasil Pemeriksaan Deterministik (Rule-Based System)")
        if rbs_res["findings"]:
            st.dataframe(pd.DataFrame(rbs_res["findings"]), use_container_width=True)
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

# ==============================================================================
# TAB 4: AUDIT JEJAK BUKTI LINTAS DOKUMEN
# ==============================================================================
with tab4:
    st.subheader("Audit Subgraph Bukti dari Neo4j AuraDB")
    if tx_ids:
        tx_audit = st.selectbox("Pilih Transaksi untuk Audit Bukti", tx_ids, key="audit_tx")
        if st.button("Muat Jejak Bukti dari Neo4j", key="btn_audit_tab4"):
            grag = GraphRAGSynthesizer()
            sub = grag.retrieve_evidence_subgraph(tx_audit)
            grag.close()
            st.session_state["saved_subgraph"] = sub

        if "saved_subgraph" in st.session_state:
            sub = st.session_state["saved_subgraph"]
            st.markdown("#### Jejak Item & Dokumen Sumber")
            st.dataframe(pd.DataFrame(sub["jejak_item_dokumen"]), use_container_width=True)

            st.markdown("#### Jejak Komunikasi (WhatsApp)")
            if sub["jejak_komunikasi"]:
                st.dataframe(pd.DataFrame(sub["jejak_komunikasi"]), use_container_width=True)
            else:
                st.info("Tidak ada node Komunikasi pada transaksi ini.")
    else:
        st.info("Belum ada transaksi terverifikasi untuk diaudit.")
