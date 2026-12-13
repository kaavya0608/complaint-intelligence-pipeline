import pytest

from src.labels import (
    CREDIT_CARD, CREDIT_REPORTING, DEBT_MANAGEMENT, LABELS, PREPAID_CARD, PRODUCT_TO_LABEL,
    SUB_PRODUCT_OVERRIDES, DedupeStats, build_label_map, build_training_examples, class_counts,
    to_label,
)

OLD_CARD = "Credit card or prepaid card"
OLD_REPORTING = "Credit reporting, credit repair services, or other personal consumer reports"
NEW_REPORTING = "Credit reporting or other personal consumer reports"


def add(conn, complaint_id: int, product: str, narrative: str | None, sub: str | None = None) -> None:
    conn.execute(
        "INSERT INTO complaints (complaint_id, date_received, product, sub_product, narrative)"
        " VALUES (%s, '2020-01-01', %s, %s, %s)",
        (complaint_id, product, sub, narrative),
    )


def test_exactly_11_classes_and_all_reachable() -> None:
    reachable = {v for v in PRODUCT_TO_LABEL.values() if v} | set(SUB_PRODUCT_OVERRIDES.values())
    assert len(LABELS) == len(set(LABELS)) == 11
    assert reachable == set(LABELS)


@pytest.mark.parametrize(
    ("product", "sub", "label"),
    [
        (OLD_CARD, "Store credit card", CREDIT_CARD),
        (OLD_CARD, "Gift card", PREPAID_CARD),
        (OLD_CARD, None, None),
        (OLD_REPORTING, "Credit reporting", CREDIT_REPORTING),
        (NEW_REPORTING, "Credit reporting", CREDIT_REPORTING),
        ("Mortgage", None, "Mortgage"),
        ("Crypto wallet", None, None),
        (None, None, None),
    ],
)
def test_to_label(product, sub, label) -> None:
    assert to_label(product, sub) == label


def test_same_sub_product_gets_same_label_before_and_after_the_2023_change() -> None:
    repair = "Credit repair services"
    assert to_label(OLD_REPORTING, repair) == to_label("Debt or credit management", repair)
    assert to_label(OLD_REPORTING, repair) == DEBT_MANAGEMENT
    assert to_label(OLD_CARD, "Payroll card") == to_label("Prepaid card", "Payroll card")


def test_training_examples_are_unique_and_unambiguous(conn) -> None:
    add(conn, 1, "Mortgage", "My payment was lost by the bank")
    add(conn, 2, "Mortgage", "  my PAYMENT was\nlost by  the bank ")  # copy, differs in spacing/case
    add(conn, 3, "Mortgage", "This text has two different labels")
    add(conn, 4, "Student loan", "This text has two different labels")
    add(conn, 5, OLD_REPORTING, "The same class under two names", "Credit reporting")
    add(conn, 6, NEW_REPORTING, "The same class under two names", "Credit reporting")
    add(conn, 7, "Mortgage", "Too short")
    add(conn, 8, "Mortgage", None)
    add(conn, 9, OLD_CARD, "A card complaint with no sub-product")

    assert build_label_map(conn) == 1  # complaint 9
    assert build_training_examples(conn) == DedupeStats(labelled=6, conflicting=2, copies=2, kept=2)
    rows = conn.execute("SELECT * FROM training_examples ORDER BY 1").fetchall()
    assert rows == [(1, "Mortgage"), (5, CREDIT_REPORTING)]

    # Running again gives the same result rather than adding rows.
    build_label_map(conn)
    assert build_training_examples(conn).kept == 2


def test_tiny_classes_are_flagged(conn) -> None:
    for i in range(200):
        add(conn, i, "Mortgage", f"Mortgage complaint text number {i}")
    add(conn, 999, "Student loan", "Only one student loan complaint")
    build_label_map(conn)
    build_training_examples(conn)
    assert [(c["label"], c["tiny"]) for c in class_counts(conn)] == [
        ("Mortgage", False), ("Student loan", True)]
