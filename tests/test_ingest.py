from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from src.db import apply_schema
from src.ingest import Counts, ingest_file, read_chunks, transform

SAMPLE = Path(__file__).parent / "fixtures" / "sample.csv"


@pytest.fixture
def without_narrative(tmp_path: Path) -> Path:
    """The same rows in the post-August-2026 format, which has no narrative column."""
    path = tmp_path / "no_narrative.csv"
    pd.read_csv(SAMPLE, dtype=str, keep_default_na=False).drop(
        columns="Consumer complaint narrative"
    ).to_csv(path, index=False)
    return path


def load_frame(path: Path) -> tuple[pd.DataFrame, Counts]:
    counts = Counts()
    return pd.concat([transform(c, counts) for c in read_chunks(path, 3)]), counts


def test_filters_dates_and_counts_every_row() -> None:
    df, counts = load_frame(SAMPLE)
    assert sorted(df["complaint_id"]) == ["1", "1", "2", "3"]  # both boundary dates are kept
    assert (counts.read, counts.invalid, counts.out_of_range, counts.in_range) == (8, 2, 2, 4)
    assert counts.read == counts.invalid + counts.out_of_range + counts.in_range


def test_blank_narrative_is_null_but_the_word_none_is_kept() -> None:
    df, counts = load_frame(SAMPLE)
    by_id = df.drop_duplicates("complaint_id").set_index("complaint_id")
    assert pd.isna(by_id.loc["3", "narrative"])  # spaces only
    assert pd.isna(by_id.loc["2", "narrative"])
    assert by_id.loc["1", "sub_issue"] == "None"
    assert counts.with_narrative == 2


def test_missing_required_column_is_an_error(tmp_path: Path) -> None:
    path = tmp_path / "bad.csv"
    path.write_text("Product,State\nMortgage,CA\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Complaint ID"):
        list(read_chunks(path))


def test_file_without_narrative_column_loads(without_narrative: Path) -> None:
    df, counts = load_frame(without_narrative)
    assert len(df) == 4
    assert counts.with_narrative == 0


def test_load_stores_values_exactly(conn) -> None:
    ingest_file(conn, SAMPLE)
    row = conn.execute(
        "SELECT date_received, narrative, zip_code FROM complaints WHERE complaint_id = 1"
    ).fetchone()
    assert row == (
        date(2019, 1, 1),
        'They lost my payment, then said "pay again".\nSecond line.',
        "920XX",
    )


def test_rerun_adds_nothing(conn) -> None:
    assert ingest_file(conn, SAMPLE, chunk_size=3).written == 3
    assert ingest_file(conn, SAMPLE, chunk_size=3).written == 0
    assert conn.execute("SELECT COUNT(*) FROM complaints").fetchone() == (3,)
    assert conn.execute("SELECT COUNT(*) FROM ingest_runs").fetchone() == (2,)


def test_later_file_fills_in_narratives_and_never_erases_them(conn, without_narrative: Path) -> None:
    count = "SELECT COUNT(*), COUNT(narrative) FROM complaints"
    ingest_file(conn, without_narrative)
    assert conn.execute(count).fetchone() == (3, 0)
    assert ingest_file(conn, SAMPLE).written == 1
    assert conn.execute(count).fetchone() == (3, 1)
    ingest_file(conn, without_narrative)
    assert conn.execute(count).fetchone() == (3, 1)


def test_schema_is_repeatable_and_indexes_exist(conn) -> None:
    apply_schema(conn)
    names = {r[0] for r in conn.execute(
        "SELECT indexname FROM pg_indexes WHERE tablename = 'complaints'"
    )}
    assert {"idx_complaints_date", "idx_complaints_product", "idx_complaints_state"} <= names


def test_daily_counts_total_matches_table(conn) -> None:
    ingest_file(conn, SAMPLE)
    assert conn.execute("SELECT SUM(complaints) FROM daily_counts").fetchone()[0] == 3
