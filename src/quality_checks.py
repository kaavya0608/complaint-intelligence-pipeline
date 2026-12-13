"""Data quality checks on the complaints table.

    python -m src.quality_checks

Each check is one SQL query returning (rows checked, rows failed), so the work happens
in Postgres instead of pulling millions of rows into Python. Results go to the dq_report
table and logs/quality_checks.log. Exit code is 1 if any critical check fails.

Duplicate complaint IDs need no check here: the primary key makes them impossible.
"""
import logging
import sys
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Literal

import psycopg

from src.config import END_DATE, LOG_DIR, START_DATE
from src.db import apply_schema, connect

log = logging.getLogger("quality_checks")

# Every product name CFPB used in 2019-2024. An unknown name means the taxonomy changed
# again and the label mapping needs updating.
KNOWN_PRODUCTS = [
    "Checking or savings account",
    "Credit card",
    "Credit card or prepaid card",
    "Credit reporting or other personal consumer reports",
    "Credit reporting, credit repair services, or other personal consumer reports",
    "Debt collection",
    "Debt or credit management",
    "Money transfer, virtual currency, or money service",
    "Mortgage",
    "Payday loan, title loan, or personal loan",
    "Payday loan, title loan, personal loan, or advance loan",
    "Prepaid card",
    "Student loan",
    "Vehicle loan or lease",
]
MIN_NARRATIVE_CHARS = 20


@dataclass(frozen=True)
class Check:
    name: str
    severity: Literal["critical", "warning"]
    max_pct: float  # highest failing percentage that still passes
    description: str
    sql: str  # must return one row: (rows checked, rows failed)


@dataclass(frozen=True)
class Result:
    check: Check
    rows_checked: int
    rows_failed: int

    @property
    def pct_failed(self) -> float:
        return 100 * self.rows_failed / self.rows_checked if self.rows_checked else 0.0

    @property
    def status(self) -> str:
        if self.pct_failed <= self.check.max_pct:
            return "PASS"
        return "FAIL" if self.check.severity == "critical" else "WARN"


def row_check(
    name: str, severity: Literal["critical", "warning"], max_pct: float,
    description: str, bad: str, where: str = "TRUE",
) -> Check:
    """A check that counts the rows matching a 'bad' condition."""
    sql = f"SELECT COUNT(*), COUNT(*) FILTER (WHERE {bad}) FROM complaints WHERE {where}"
    return Check(name, severity, max_pct, description, sql)


CHECKS: list[Check] = [
    # Without this, every other check would pass on an empty table.
    Check("table_empty", "critical", 0, "The complaints table has rows",
          "SELECT 1, CASE WHEN EXISTS (SELECT 1 FROM complaints) THEN 0 ELSE 1 END"),
    # Nulls
    row_check("null_product", "critical", 0, "Product (the label) is present", "product IS NULL"),
    row_check("null_issue", "warning", 1, "Issue is present", "issue IS NULL"),
    row_check("null_company", "warning", 1, "Company is present", "company IS NULL"),
    row_check("null_state", "warning", 1, "State is present", "state IS NULL"),
    # Dates
    row_check("date_out_of_range", "critical", 0, "Received inside the project's date window",
              "date_received NOT BETWEEN %(start)s AND %(end)s"),
    row_check("sent_before_received", "warning", 0, "Not sent to the company before it was received",
              "date_sent_to_company < date_received"),
    Check("missing_days", "warning", 0, "Every calendar day in the window has complaints",
          """
          SELECT COUNT(*), COUNT(*) FILTER (WHERE NOT EXISTS (
              SELECT 1 FROM complaints c WHERE c.date_received = d::date))
          FROM generate_series(%(start)s::date, %(end)s::date, interval '1 day') AS d
          """),
    # Labels and categories
    row_check("unknown_product", "critical", 0, "Product is a known CFPB name",
              "product <> ALL(%(products)s)", "product IS NOT NULL"),
    row_check("invalid_state", "warning", 0, "State is a two-letter code",
              "state !~ '^[A-Z]{2}$'", "state IS NOT NULL"),
    # Narratives
    row_check("blank_narrative", "critical", 0, "Stored narratives are not blank (ingest nulls them)",
              "narrative !~ '[^[:space:]]'", "narrative IS NOT NULL"),
    row_check("short_narrative", "warning", 1,
              f"Narrative has at least {MIN_NARRATIVE_CHARS} characters",
              "length(narrative) < %(min_chars)s", "narrative IS NOT NULL"),
    Check("duplicate_narrative", "warning", 5, "Narrative text is not a copy of another row's",
          """
          SELECT COUNT(*), COUNT(*) - COUNT(DISTINCT md5(narrative))
          FROM complaints WHERE narrative IS NOT NULL
          """),
]


def run_checks(
    conn: psycopg.Connection, start: date = START_DATE, end: date = END_DATE
) -> list[Result]:
    """Run every check and store the results in dq_report under one timestamp."""
    params = {"start": start, "end": end, "products": KNOWN_PRODUCTS,
              "min_chars": MIN_NARRATIVE_CHARS}
    run_at = datetime.now(timezone.utc)
    results = []
    for check in CHECKS:
        checked, failed = conn.execute(check.sql, params).fetchone()
        result = Result(check, checked, failed)
        results.append(result)
        conn.execute(
            """
            INSERT INTO dq_report (run_at, check_name, severity, status, rows_checked,
                                   rows_failed, pct_failed, max_pct, description)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (run_at, check.name, check.severity, result.status, checked, failed,
             result.pct_failed, check.max_pct, check.description),
        )
        level = logging.INFO if result.status == "PASS" else logging.WARNING
        log.log(level, "%-4s %-21s %9s of %9s failed (%.3f%%, limit %g%%) - %s",
                result.status, check.name, f"{failed:,}", f"{checked:,}",
                result.pct_failed, check.max_pct, check.description)
    conn.commit()
    return results


def main() -> int:
    LOG_DIR.mkdir(exist_ok=True)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.StreamHandler(),
                  logging.FileHandler(LOG_DIR / "quality_checks.log", encoding="utf-8")],
    )
    with connect() as conn:
        apply_schema(conn)
        results = run_checks(conn)
    statuses = [r.status for r in results]
    log.info("%d passed, %d warnings, %d failed",
             statuses.count("PASS"), statuses.count("WARN"), statuses.count("FAIL"))
    return 1 if "FAIL" in statuses else 0


if __name__ == "__main__":
    sys.exit(main())
