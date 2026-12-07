import os
import json
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

DATA_RAW_DIR = BASE_DIR / "data" / "01_raw"
DATA_EXTRACTED_DIR = BASE_DIR / "data" / "02_extracted"
DATA_VERIFIED_DIR = BASE_DIR / "data" / "03_verified"
DATA_ANALYZED_DIR = BASE_DIR / "data" / "04_analyzed"


def _get_config_value(key: str, default: str = "") -> str:
    # 1. Cek dari environment variable / file .env lokal
    val = os.getenv(key)
    if val:
        return val
    # 2. Cek dari Streamlit Cloud Secrets jika dijalankan di cloud
    try:
        import streamlit as st
        if key in st.secrets:
            return str(st.secrets[key])
    except Exception:
        pass
    return default


NEO4J_URI = _get_config_value("NEO4J_URI", "")
NEO4J_USERNAME = _get_config_value("NEO4J_USERNAME", "neo4j")
NEO4J_PASSWORD = _get_config_value("NEO4J_PASSWORD", "")

LLM_API_KEY = _get_config_value("LLM_API_KEY", "")
LLM_MODEL_NAME = _get_config_value("LLM_MODEL_NAME", "gemini-3.8-flash")
POSTGRES_URL = _get_config_value("POSTGRES_URL", "")


def load_rules_config() -> dict:
    rules_path = BASE_DIR / "config" / "rules_config.json"
    with open(rules_path, "r", encoding="utf-8") as f:
        return json.load(f)
