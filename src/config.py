"""Project settings. Secrets come from .env, never from code."""
import os
from datetime import date
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

DATA_DIR = ROOT / "data"
COMPLAINTS_CSV = DATA_DIR / "complaints.csv"
SCHEMA_SQL = ROOT / "sql" / "schema.sql"
LOG_DIR = ROOT / "logs"
REPORTS_DIR = ROOT / "reports"

START_DATE = date(2019, 1, 1)
END_DATE = date(2024, 12, 31)
CHUNK_SIZE = 100_000
MIN_NARRATIVE_CHARS = 20


def db_settings(dbname: str | None = None) -> dict[str, str]:
    """Connection settings for psycopg.connect(). Fails early if .env is missing."""
    missing = [k for k in ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB") if not os.getenv(k)]
    if missing:
        raise RuntimeError(f"Missing {', '.join(missing)}: copy .env.example to .env")
    return {
        "host": os.getenv("POSTGRES_HOST", "127.0.0.1"),
        "port": os.getenv("POSTGRES_PORT", "5434"),
        "user": os.environ["POSTGRES_USER"],
        "password": os.environ["POSTGRES_PASSWORD"],
        "dbname": dbname or os.environ["POSTGRES_DB"],
    }
