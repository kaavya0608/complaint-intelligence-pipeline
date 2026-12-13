"""Database connection and schema helpers."""
import psycopg

from src.config import SCHEMA_SQL, db_settings


def connect(dbname: str | None = None) -> psycopg.Connection:
    return psycopg.connect(**db_settings(dbname), connect_timeout=5)


def apply_schema(conn: psycopg.Connection) -> None:
    conn.execute(SCHEMA_SQL.read_text(encoding="utf-8"))
    conn.commit()
