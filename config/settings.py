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

NEO4J_URI = os.getenv("NEO4J_URI", "")
NEO4J_USERNAME = os.getenv("NEO4J_USERNAME", "neo4j")
NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD", "")

LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_MODEL_NAME = os.getenv("LLM_MODEL_NAME", "gemini-2.5-flash")

def load_rules_config() -> dict:
    rules_path = BASE_DIR / "config" / "rules_config.json"
    with open(rules_path, "r", encoding="utf-8") as f:
        return json.load(f)
