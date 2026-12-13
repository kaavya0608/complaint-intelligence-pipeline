"""Database tests use a separate <db>_test database, so real data is never touched."""
from collections.abc import Iterator

import psycopg
import pytest
from psycopg import sql

from src.config import db_settings
from src.db import apply_schema, connect


@pytest.fixture(scope="session")
def test_db() -> str:
    try:
        name = db_settings()["dbname"] + "_test"
        admin = connect()
    except (RuntimeError, psycopg.OperationalError) as exc:
        pytest.skip(f"Postgres not available: {exc}")
    with admin:
        admin.autocommit = True
        if not admin.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
            admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    return name


@pytest.fixture
def conn(test_db: str) -> Iterator[psycopg.Connection]:
    with connect(test_db) as connection:
        apply_schema(connection)
        connection.execute("TRUNCATE complaints, ingest_runs, dq_report, label_map, training_examples")
        connection.commit()
        yield connection
