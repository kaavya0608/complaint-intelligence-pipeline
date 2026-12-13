from datetime import date

import pytest

from src.quality_checks import CHECKS, Check, Result, run_checks

START, END = date(2020, 1, 1), date(2020, 1, 3)
GOOD = {
    "date_received": START, "date_sent_to_company": START, "product": "Mortgage",
    "issue": "Payments", "company": "BANK A", "state": "CA",
}


def add(conn, complaint_id: int, **changes) -> None:
    row = {"complaint_id": complaint_id, **GOOD,
           "narrative": f"Long enough complaint text number {complaint_id}", **changes}
    cols = ", ".join(row)
    marks = ", ".join(["%s"] * len(row))
    conn.execute(f"INSERT INTO complaints ({cols}) VALUES ({marks})", list(row.values()))


def add_clean_days(conn) -> None:
    for day in (1, 2, 3):
        received = date(2020, 1, day)
        add(conn, day, date_received=received, date_sent_to_company=received)


def failures(conn) -> dict[str, tuple[str, int]]:
    """Checks that did not pass: name -> (status, rows failed)."""
    return {r.check.name: (r.status, r.rows_failed)
            for r in run_checks(conn, START, END) if r.status != "PASS"}


def test_clean_data_passes_everything(conn) -> None:
    add_clean_days(conn)
    assert failures(conn) == {}


@pytest.mark.parametrize(
    ("changes", "check", "status"),
    [
        ({"product": None}, "null_product", "FAIL"),
        ({"product": "Crypto wallet"}, "unknown_product", "FAIL"),
        ({"issue": None}, "null_issue", "WARN"),
        ({"company": None}, "null_company", "WARN"),
        ({"state": None}, "null_state", "WARN"),
        ({"state": "California"}, "invalid_state", "WARN"),
        ({"date_received": date(2019, 12, 31)}, "date_out_of_range", "FAIL"),
        ({"date_sent_to_company": date(2019, 12, 31)}, "sent_before_received", "WARN"),
        ({"narrative": "Too short"}, "short_narrative", "WARN"),
        ({"narrative": "Long enough complaint text number 1"}, "duplicate_narrative", "WARN"),
    ],
)
def test_each_problem_triggers_only_its_own_check(conn, changes, check, status) -> None:
    add_clean_days(conn)
    add(conn, 99, **changes)
    assert failures(conn) == {check: (status, 1)}


def test_blank_narrative_fails(conn) -> None:
    add_clean_days(conn)
    add(conn, 99, narrative=" \n\t ")
    assert failures(conn)["blank_narrative"] == ("FAIL", 1)


def test_missing_narrative_is_not_an_error(conn) -> None:
    add_clean_days(conn)
    add(conn, 98, narrative=None)
    add(conn, 99, narrative=None)
    assert failures(conn) == {}


def test_missing_day_and_empty_table(conn) -> None:
    assert failures(conn) == {"table_empty": ("FAIL", 1), "missing_days": ("WARN", 3)}
    add(conn, 1)
    assert failures(conn) == {"missing_days": ("WARN", 2)}


def test_threshold_is_inclusive() -> None:
    check = Check("x", "critical", 5, "", "")
    assert Result(check, 100, 5).status == "PASS"
    assert Result(check, 100, 6).status == "FAIL"


def test_every_run_is_saved(conn) -> None:
    add_clean_days(conn)
    run_checks(conn, START, END)
    run_checks(conn, START, END)
    runs, rows = conn.execute("SELECT COUNT(DISTINCT run_at), COUNT(*) FROM dq_report").fetchone()
    assert (runs, rows) == (2, 2 * len(CHECKS))
