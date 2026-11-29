import re
import json
import uuid
from pathlib import Path
from typing import Dict, Any, Tuple
from rapidfuzz import fuzz

from config.settings import BASE_DIR, DATA_VERIFIED_DIR, load_rules_config


class EntityResolver:
    # Modul Backend untuk normalisasi satuan, pemetaan sinonim, dan Entity Resolution 3 tingkat

    def __init__(self):
        self.master_path = BASE_DIR / "config" / "master_bahan.json"
        self.rules = load_rules_config().get("entity_resolution", {})
        self.auto_thresh = self.rules.get("auto_match_threshold", 90)
        self.review_thresh = self.rules.get("review_threshold", 60)
        self.master_data = self._load_master()
        DATA_VERIFIED_DIR.mkdir(parents=True, exist_ok=True)

    def _load_master(self) -> Dict[str, Any]:
        if not self.master_path.exists():
            return {"BahanMakanan": [], "konversi_satuan": {}}
        with open(self.master_path, "r", encoding="utf-8") as f:
            return json.load(f)

    def save_master(self):
        with open(self.master_path, "w", encoding="utf-8") as f:
            json.dump(self.master_data, f, indent=2, ensure_ascii=False)

    def normalize_text(self, text: str) -> str:
        clean = re.sub(r"[^a-zA-Z0-9\s]", " ", str(text).lower())
        return re.sub(r"\s+", " ", clean).strip()

    def normalize_unit(self, jumlah: Any, satuan: str) -> Tuple[Any, str]:
        if jumlah is None or str(jumlah).strip() == "":
            return None, str(satuan).strip().lower()
        try:
            val = float(jumlah)
        except ValueError:
            return None, str(satuan).strip().lower()

        sat_clean = self.normalize_text(satuan)
        konversi = self.master_data.get("konversi_satuan", {})
        if sat_clean in konversi:
            rule = konversi[sat_clean]
            return round(val * rule["faktor"], 4), rule["target"]
        return val, sat_clean

    def match_bahan(self, nama_asli: str) -> Dict[str, Any]:
        query_norm = self.normalize_text(nama_asli)
        if not query_norm:
            return {
                "bahan_id": None,
                "nama_standar": nama_asli,
                "kategori": "Lainnya",
                "skor_kecocokan": 0.0,
                "status_resolusi": "NEW_ENTITY_OR_MANUAL"
            }

        best_score = 0.0
        best_entry = None

        for entry in self.master_data.get("BahanMakanan", []):
            kandidat_list = [entry["nama_standar"]] + entry.get("sinonim", [])
            for kand in kandidat_list:
                score = fuzz.token_sort_ratio(query_norm, self.normalize_text(kand))
                if score > best_score:
                    best_score = float(score)
                    best_entry = entry

        if best_entry and best_score >= self.auto_thresh:
            status = "AUTO_MATCHED_REVIEW"
        elif best_entry and best_score >= self.review_thresh:
            status = "NEEDS_USER_CONFIRMATION"
        else:
            status = "NEW_ENTITY_OR_MANUAL"

        return {
            "bahan_id": best_entry["bahan_id"] if best_entry and best_score >= self.review_thresh else None,
            "nama_standar": best_entry["nama_standar"] if best_entry and best_score >= self.review_thresh else nama_asli.strip(),
            "kategori": best_entry["kategori"] if best_entry and best_score >= self.review_thresh else "Lainnya",
            "skor_kecocokan": round(best_score, 2),
            "status_resolusi": status
        }

    def resolve_document_payload(self, extracted_payload: Dict[str, Any]) -> Dict[str, Any]:
        resolved_items = []
        for idx, item in enumerate(extracted_payload.get("extracted_items", []), start=1):
            match_info = self.match_bahan(item.get("nama_bahan", ""))
            jml_norm, sat_norm = self.normalize_unit(item.get("jumlah"), item.get("satuan", ""))

            resolved_items.append({
                "item_id": f"ITM_{uuid.uuid4().hex[:8].upper()}",
                "nama_bahan_asli": item.get("nama_bahan", ""),
                "bahan_id": match_info["bahan_id"],
                "nama_standar": match_info["nama_standar"],
                "kategori": match_info["kategori"],
                "skor_kecocokan": match_info["skor_kecocokan"],
                "status_resolusi": match_info["status_resolusi"],
                "jumlah_asli": item.get("jumlah"),
                "satuan_asli": item.get("satuan", ""),
                "jumlah_ternormalisasi": jml_norm,
                "satuan_ternormalisasi": sat_norm,
                "waktu_tercatat": item.get("waktu_tercatat"),
                "lokasi_spesifik": item.get("lokasi_spesifik", f"Item:{idx}"),
                "kutipan_asli": item.get("kutipan_asli", "")
            })

        extracted_payload["resolved_items"] = resolved_items
        return extracted_payload

    def register_new_bahan(self, nama_standar: str, kategori: str, satuan_dasar: str, sinonim_baru: str = "") -> str:
        new_id = f"BHN_{uuid.uuid4().hex[:6].upper()}"
        sinonim_list = [nama_standar.lower()]
        if sinonim_baru and sinonim_baru.lower() not in sinonim_list:
            sinonim_list.append(sinonim_baru.lower())

        self.master_data["BahanMakanan"].append({
            "bahan_id": new_id,
            "nama_standar": nama_standar.strip(),
            "kategori": kategori,
            "satuan_dasar": satuan_dasar.strip().lower(),
            "sinonim": sinonim_list
        })
        self.save_master()
        return new_id
