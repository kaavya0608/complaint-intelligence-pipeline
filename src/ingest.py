"""Load CFPB complaint CSVs into Postgres, one chunk at a time.

    python -m src.ingest                         # data/complaints.csv
    python -m src.ingest data/narratives/*.csv   # any files with CFPB columns

Safe to re-run: complaint_id is the primary key, so a repeated row is ignored.
The one exception is that a row with a narrative fills in a stored row without one.
"""
import argparse
import glob
import io
import logging
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd
import psycopg

from src.config import CHUNK_SIZE, COMPLAINTS_CSV, END_DATE, START_DATE
from src.db import apply_schema, connect

log = logging.getLogger("ingest")

# CSV header -> table column
COLUMNS: dict[str, str] = {
    "Complaint ID": "complaint_id",
    "Date received": "date_received",
    "Product": "product",
    "Sub-product": "sub_product",
    "Issue": "issue",
    "Sub-issue": "sub_issue",
    "Consumer complaint narrative": "narrative",
    "Company public response": "company_public_response",
    "Company": "company",
    "State": "state",
    "ZIP code": "zip_code",
    "Tags": "tags",
    "Submitted via": "submitted_via",
    "Date sent to company": "date_sent_to_company",
    "Company response to consumer": "company_response",
    "Timely response?": "timely_response",
}
# CFPB stopped publishing narratives in August 2026, so newer exports lack this column.
OPTIONAL = {"Consumer complaint narrative"}
TABLE_COLUMNS = list(COLUMNS.values())


@dataclass
class Counts:
    read: int = 0
    invalid: int = 0
    out_of_range: int = 0
    in_range: int = 0
    with_narrative: int = 0
    written: int = 0


def read_chunks(path: Path, chunk_size: int = CHUNK_SIZE) -> Iterator[pd.DataFrame]:
    """Yield the CSV as string DataFrames, so memory use does not grow with file size."""
    header = pd.read_csv(path, nrows=0).columns
    missing = set(COLUMNS) - set(header) - OPTIONAL
    if missing:
        raise ValueError(f"{path.name} is missing columns: {sorted(missing)}")
    # Only an empty cell is null. By default pandas would also treat text like "None" as null.
    yield from pd.read_csv(
        path, dtype=str, chunksize=chunk_size, keep_default_na=False, na_values=[""]
    )


def transform(
    raw: pd.DataFrame, counts: Counts, start: date = START_DATE, end: date = END_DATE
) -> pd.DataFrame:
    """Rename, parse and filter one chunk, adding to the running counts."""
    df = raw.rename(columns=COLUMNS).reindex(columns=TABLE_COLUMNS)

    # Whitespace-only text is empty. Postgres text cannot store NUL characters.
    df["narrative"] = df["narrative"].astype("str").str.replace("\x00", "").str.strip()
    df["narrative"] = df["narrative"].where(df["narrative"].str.len() > 0)

    for col in ("date_received", "date_sent_to_company"):
        df[col] = pd.to_datetime(df[col], format="%Y-%m-%d", errors="coerce")
    valid_id = df["complaint_id"].str.fullmatch(r"\d+").fillna(False).astype(bool)
    valid = valid_id & df["date_received"].notna()
    in_range = valid & df["date_received"].between(pd.Timestamp(start), pd.Timestamp(end))
    out = df[in_range]

    counts.read += len(df)
    counts.invalid += int((~valid).sum())
    counts.out_of_range += int((valid & ~in_range).sum())
    counts.in_range += len(out)
    counts.with_narrative += int(out["narrative"].notna().sum())
    return out


def write_chunk(conn: psycopg.Connection, df: pd.DataFrame) -> int:
    """COPY the chunk to a temp table, then merge it. Returns rows inserted or updated."""
    if df.empty:
        return 0
    cols = ", ".join(TABLE_COLUMNS)
    buffer = io.StringIO()
    df.to_csv(buffer, index=False, header=False, date_format="%Y-%m-%d")
    with conn.cursor() as cur:
        cur.execute(
            "CREATE TEMP TABLE IF NOT EXISTS staging (LIKE complaints) ON COMMIT DELETE ROWS"
        )
        with cur.copy(f"COPY staging ({cols}) FROM STDIN WITH (FORMAT csv)") as copy:
            copy.write(buffer.getvalue())
        # DISTINCT ON: one INSERT may not touch the same key twice. Prefer the copy with text.
        cur.execute(
            f"""
            INSERT INTO complaints ({cols})
            SELECT DISTINCT ON (complaint_id) {cols}
            FROM staging
            ORDER BY complaint_id, (narrative IS NULL)
            ON CONFLICT (complaint_id) DO UPDATE
                SET narrative = EXCLUDED.narrative
                WHERE complaints.narrative IS NULL AND EXCLUDED.narrative IS NOT NULL
            """
        )
        written = cur.rowcount
    conn.commit()
    return written


def ingest_file(conn: psycopg.Connection, path: Path, chunk_size: int = CHUNK_SIZE) -> Counts:
    started = datetime.now(timezone.utc)
    counts = Counts()
    for i, raw in enumerate(read_chunks(path, chunk_size), start=1):
        counts.written += write_chunk(conn, transform(raw, counts))
        if i % 10 == 0:
            log.info("%s: %s read, %s in range", path.name, f"{counts.read:,}", f"{counts.in_range:,}")
    conn.execute(
        """
        INSERT INTO ingest_runs (source_file, started_at, rows_read, rows_invalid,
                                 rows_out_range, rows_in_range, rows_written)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        """,
        (path.name, started, counts.read, counts.invalid,
         counts.out_of_range, counts.in_range, counts.written),
    )
    conn.commit()
    log.info("%s done: %s", path.name, counts)
    return counts


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("files", nargs="*", default=[str(COMPLAINTS_CSV)])
    args = parser.parse_args()
    # Expand wildcards here because PowerShell, unlike bash, does not.
    paths = [Path(p) for pattern in args.files for p in (sorted(glob.glob(pattern)) or [pattern])]
    absent = [str(p) for p in paths if not p.is_file()]
    if absent:
        parser.error(f"file not found: {', '.join(absent)}")

    with connect() as conn:
        apply_schema(conn)
        for path in paths:
            ingest_file(conn, path)
        conn.execute("ANALYZE complaints")
        conn.commit()
        total, text = conn.execute("SELECT COUNT(*), COUNT(narrative) FROM complaints").fetchone()
    log.info("complaints table: %s rows, %s with a narrative", f"{total:,}", f"{text:,}")


if __name__ == "__main__":
    main()
