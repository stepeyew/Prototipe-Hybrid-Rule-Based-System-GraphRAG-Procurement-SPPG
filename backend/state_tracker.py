import json
from typing import Dict, Any, List
import psycopg2
from psycopg2.extras import RealDictCursor
from config.settings import POSTGRES_URL


class PostgresStateTracker:
    # Modul Backend untuk menyimpan state pemrosesan, payload JSON dokumen,
    # dan riwayat audit secara persisten di Cloud PostgreSQL (Neon).

    def __init__(self):
        if not POSTGRES_URL:
            raise ValueError("POSTGRES_URL belum diisi di .env atau Streamlit Secrets.")
        self.db_url = POSTGRES_URL
        self.init_tables()

    def _get_conn(self):
        return psycopg2.connect(self.db_url, connect_timeout=10)

    def close(self):
        pass

    def init_tables(self):
        with self._get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS document_states (
                        doc_id VARCHAR(50) PRIMARY KEY,
                        transaksi_id VARCHAR(50) NOT NULL,
                        nama_file VARCHAR(255) NOT NULL,
                        jenis_dokumen VARCHAR(50) NOT NULL,
                        aktor_peran VARCHAR(50) NOT NULL,
                        status_verifikasi VARCHAR(50) NOT NULL,
                        jumlah_item INT DEFAULT 0,
                        payload_json JSONB,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    );
                """)
                # Pastikan kolom payload_json ada pada tabel lama
                cur.execute("""
                    ALTER TABLE document_states
                    ADD COLUMN IF NOT EXISTS payload_json JSONB;
                """)
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS analysis_logs (
                        id SERIAL PRIMARY KEY,
                        transaksi_id VARCHAR(50) NOT NULL,
                        total_temuan INT DEFAULT 0,
                        ringkasan TEXT,
                        detail_json JSONB,
                        analyzed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    );
                """)
            conn.commit()

    def upsert_document_state(self, payload: Dict[str, Any]):
        jml_item = len(payload.get("resolved_items") or payload.get("extracted_items") or [])
        with self._get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    INSERT INTO document_states
                        (doc_id, transaksi_id, nama_file, jenis_dokumen, aktor_peran, status_verifikasi, jumlah_item, payload_json, updated_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP)
                    ON CONFLICT (doc_id) DO UPDATE SET
                        status_verifikasi = EXCLUDED.status_verifikasi,
                        jumlah_item = EXCLUDED.jumlah_item,
                        payload_json = EXCLUDED.payload_json,
                        updated_at = CURRENT_TIMESTAMP;
                """, (
                    payload["doc_id"],
                    payload["transaksi_id"],
                    payload["nama_file_asli"],
                    payload["jenis_dokumen"],
                    payload["aktor_peran"],
                    payload.get("status_verifikasi", "MENUNGGU_VERIFIKASI"),
                    jml_item,
                    json.dumps(payload, ensure_ascii=False)
                ))
            conn.commit()

    def delete_document_state(self, doc_id: str):
        with self._get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM document_states WHERE doc_id = %s;", (doc_id,))
            conn.commit()

    def delete_transaction_states(self, transaksi_id: str):
        with self._get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM document_states WHERE transaksi_id = %s;", (transaksi_id,))
                cur.execute("DELETE FROM analysis_logs WHERE transaksi_id = %s;", (transaksi_id,))
            conn.commit()
    
    def get_all_document_payloads(self) -> List[Dict[str, Any]]:
        with self._get_conn() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute("""
                    SELECT payload_json FROM document_states
                    WHERE payload_json IS NOT NULL
                    ORDER BY updated_at DESC;
                """)
                results = []
                for row in cur.fetchall():
                    p = row["payload_json"]
                    if isinstance(p, str):
                        p = json.loads(p)
                    results.append(p)
                return results

    def get_distinct_transaction_ids(self) -> List[str]:
        with self._get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT DISTINCT transaksi_id FROM document_states
                    ORDER BY transaksi_id DESC;
                """)
                return [r[0] for r in cur.fetchall() if r[0]]

    def log_analysis_result(self, report: Dict[str, Any]):
        rbs_findings = report.get("rbs_result", {}).get("findings", [])
        ringkasan = report.get("graphrag_synthesis", {}).get("ringkasan_eksekutif", "")
        with self._get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    INSERT INTO analysis_logs (transaksi_id, total_temuan, ringkasan, detail_json)
                    VALUES (%s, %s, %s, %s);
                """, (
                    report["transaksi_id"],
                    len(rbs_findings),
                    ringkasan,
                    json.dumps(report, ensure_ascii=False)
                ))
            conn.commit()

    def get_all_document_states(self) -> List[Dict[str, Any]]:
        with self._get_conn() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute("""
                    SELECT doc_id, transaksi_id, nama_file, jenis_dokumen, aktor_peran, status_verifikasi, jumlah_item, updated_at
                    FROM document_states ORDER BY updated_at DESC;
                """)
                return [dict(row) for row in cur.fetchall()]

    def get_analysis_logs(self, transaksi_id: str = "") -> List[Dict[str, Any]]:
        with self._get_conn() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                if transaksi_id:
                    cur.execute(
                        "SELECT id, transaksi_id, total_temuan, ringkasan, analyzed_at FROM analysis_logs WHERE transaksi_id = %s ORDER BY analyzed_at DESC;",
                        (transaksi_id,)
                    )
                else:
                    cur.execute(
                        "SELECT id, transaksi_id, total_temuan, ringkasan, analyzed_at FROM analysis_logs ORDER BY analyzed_at DESC;"
                    )
                return [dict(row) for row in cur.fetchall()]
