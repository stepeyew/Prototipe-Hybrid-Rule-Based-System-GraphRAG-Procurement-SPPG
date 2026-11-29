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

if __name__ == "__main__":
    conn = Neo4jConnector()
    if conn.verify_connection():
        print("Koneksi ke Neo4j AuraDB berhasil!")
        conn.init_constraints()
        print("Seluruh constraint unik Knowledge Graph berhasil diinisialisasi.")
    conn.close()
