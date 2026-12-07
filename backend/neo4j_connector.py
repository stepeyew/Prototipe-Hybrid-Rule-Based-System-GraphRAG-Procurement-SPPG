from neo4j import GraphDatabase
from config.settings import NEO4J_URI, NEO4J_USERNAME, NEO4J_PASSWORD

class Neo4jConnector:
    def __init__(self):
        if not NEO4J_URI or not NEO4J_PASSWORD:
            raise ValueError("Kredensial NEO4J_URI atau NEO4J_PASSWORD belum diisi di file .env")
        self.driver = GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USERNAME, NEO4J_PASSWORD))

    def close(self):
        self.driver.close()

    def verify_connection(self) -> bool:
        self.driver.verify_connectivity()
        return True

    def init_constraints(self):
        constraints = [
            "CREATE CONSTRAINT IF NOT EXISTS FOR (n:Aktor) REQUIRE n.aktor_id IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (n:Supplier) REQUIRE n.supplier_id IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (n:BahanMakanan) REQUIRE n.bahan_id IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (n:TransaksiPengadaan) REQUIRE n.transaksi_id IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (n:Item) REQUIRE n.item_id IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (n:KebutuhanBahan) REQUIRE n.kebutuhan_id IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (n:RAB) REQUIRE n.rab_id IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (n:PurchaseOrder) REQUIRE n.po_id IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (n:PenerimaanBahan) REQUIRE n.penerimaan_id IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (n:JadwalPengiriman) REQUIRE n.jadwal_id IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (n:Komunikasi) REQUIRE n.kom_id IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (n:Dokumen) REQUIRE n.doc_id IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (n:Bukti) REQUIRE n.bukti_id IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (n:Permasalahan) REQUIRE n.masalah_id IS UNIQUE"
        ]
        with self.driver.session() as session:
            for query in constraints:
                session.run(query)

    def get_all_transaction_ids(self) -> list:
        with self.driver.session() as session:
            res = session.run(
                "MATCH (t:TransaksiPengadaan) RETURN DISTINCT t.transaksi_id AS tx_id ORDER BY tx_id DESC"
            )
            return [r["tx_id"] for r in res if r["tx_id"]]

    def get_documents_by_transaction(self, transaksi_id: str) -> list:
        with self.driver.session() as session:
            res = session.run(
                """
                MATCH (t:TransaksiPengadaan {transaksi_id: $tx_id})
                MATCH (a:Aktor)-[:MEMBUAT]->(d:Dokumen)-[:MEMUAT_ITEM]->(i:Item)-[:BAGIAN_DARI]->(t)
                RETURN d.doc_id AS doc_id,
                       d.nama_file AS nama_file,
                       d.jenis_dokumen AS jenis_dokumen,
                       a.peran AS aktor,
                       count(DISTINCT i) AS jumlah_item
                """,
                tx_id=transaksi_id
            )
            return [dict(r) for r in res]

if __name__ == "__main__":
    conn = Neo4jConnector()
    if conn.verify_connection():
        print("Koneksi ke Neo4j AuraDB berhasil!")
        conn.init_constraints()
        print("Seluruh constraint unik Knowledge Graph berhasil diinisialisasi.")
    conn.close()
