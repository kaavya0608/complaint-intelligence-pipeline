"""Map CFPB product names, which changed in August 2023, to 11 stable classes.

    python -m src.labels

to_label() is the single source of truth. This script stores its answers in label_map so
SQL can use them, then builds training_examples: one row per distinct narrative.
"""
import csv
import logging
from dataclasses import dataclass

import psycopg

from src.config import MIN_NARRATIVE_CHARS, REPORTS_DIR
from src.db import apply_schema, connect

log = logging.getLogger("labels")

CREDIT_REPORTING = "Credit reporting"
DEBT_COLLECTION = "Debt collection"
BANK_ACCOUNT = "Checking or savings account"
CREDIT_CARD = "Credit card"
PREPAID_CARD = "Prepaid card"
MORTGAGE = "Mortgage"
MONEY_TRANSFER = "Money transfer or virtual currency"
VEHICLE_LOAN = "Vehicle loan or lease"
STUDENT_LOAN = "Student loan"
PERSONAL_LOAN = "Payday, title or personal loan"
DEBT_MANAGEMENT = "Debt or credit management"

LABELS = sorted([
    CREDIT_REPORTING, DEBT_COLLECTION, BANK_ACCOUNT, CREDIT_CARD, PREPAID_CARD, MORTGAGE,
    MONEY_TRANSFER, VEHICLE_LOAN, STUDENT_LOAN, PERSONAL_LOAN, DEBT_MANAGEMENT,
])

# None: the product alone is ambiguous, so the sub-product must decide.
PRODUCT_TO_LABEL: dict[str, str | None] = {
    "Checking or savings account": BANK_ACCOUNT,
    "Credit card": CREDIT_CARD,
    "Credit card or prepaid card": None,
    "Credit reporting or other personal consumer reports": CREDIT_REPORTING,
    "Credit reporting, credit repair services, or other personal consumer reports": CREDIT_REPORTING,
    "Debt collection": DEBT_COLLECTION,
    "Debt or credit management": DEBT_MANAGEMENT,
    "Money transfer, virtual currency, or money service": MONEY_TRANSFER,
    "Mortgage": MORTGAGE,
    "Payday loan, title loan, or personal loan": PERSONAL_LOAN,
    "Payday loan, title loan, personal loan, or advance loan": PERSONAL_LOAN,
    "Prepaid card": PREPAID_CARD,
    "Student loan": STUDENT_LOAN,
    "Vehicle loan or lease": VEHICLE_LOAN,
}

# Older complaints filed under a category that CFPB later split. Each one gets the label
# that the same sub-product has had since August 2023.
SUB_PRODUCT_OVERRIDES: dict[tuple[str, str], str] = {
    ("Credit card or prepaid card", "General-purpose credit card or charge card"): CREDIT_CARD,
    ("Credit card or prepaid card", "Store credit card"): CREDIT_CARD,
    ("Credit card or prepaid card", "General-purpose prepaid card"): PREPAID_CARD,
    ("Credit card or prepaid card", "Government benefit card"): PREPAID_CARD,
    ("Credit card or prepaid card", "Gift card"): PREPAID_CARD,
    ("Credit card or prepaid card", "Payroll card"): PREPAID_CARD,
    ("Credit card or prepaid card", "Student prepaid card"): PREPAID_CARD,
    ("Credit reporting, credit repair services, or other personal consumer reports",
     "Credit repair services"): DEBT_MANAGEMENT,
}

TINY_CLASS_PCT = 1.0


def to_label(product: str | None, sub_product: str | None) -> str | None:
    """The class for a complaint, or None if it cannot be decided."""
    override = SUB_PRODUCT_OVERRIDES.get((product or "", sub_product or ""))
    return override or PRODUCT_TO_LABEL.get(product or "")


def build_label_map(conn: psycopg.Connection) -> int:
    """Store the label of every product/sub-product pair. Returns complaints left unlabelled."""
    pairs = conn.execute(
        "SELECT product, COALESCE(sub_product, ''), COUNT(*) FROM complaints GROUP BY 1, 2"
    ).fetchall()
    conn.execute("TRUNCATE label_map")
    unlabelled = 0
    for product, sub_product, n in pairs:
        label = to_label(product, sub_product)
        if label is None:
            unlabelled += n
            log.warning("No label for %r / %r (%d complaints)", product, sub_product, n)
        else:
            conn.execute("INSERT INTO label_map VALUES (%s, %s, %s)", (product, sub_product, label))
    conn.commit()
    return unlabelled


@dataclass(frozen=True)
class DedupeStats:
    labelled: int      # narratives with a label and enough text
    conflicting: int   # rows dropped because identical text appears under different labels
    copies: int        # further rows dropped as repeats of a kept narrative
    kept: int


def build_training_examples(conn: psycopg.Connection) -> DedupeStats:
    """Keep the lowest complaint ID for each distinct text, ignoring case and spacing.

    Copies must go before the train/test split, or the test set would contain text the
    model has already seen. If one text has several labels, no label can be trusted.
    """
    conn.execute("TRUNCATE training_examples")
    conn.execute("DROP TABLE IF EXISTS text_groups")
    conn.execute(
        r"""
        CREATE TEMP TABLE text_groups AS
        SELECT MIN(complaint_id) AS complaint_id, MIN(label) AS label,
               COUNT(*) AS n, COUNT(DISTINCT label) AS n_labels
        FROM complaints c
        JOIN label_map m ON m.product = c.product AND m.sub_product = COALESCE(c.sub_product, '')
        WHERE length(c.narrative) >= %s
        GROUP BY md5(lower(regexp_replace(btrim(c.narrative), '\s+', ' ', 'g')))
        """,
        (MIN_NARRATIVE_CHARS,),
    )
    conn.execute(
        """
        INSERT INTO training_examples (complaint_id, label)
        SELECT complaint_id, label FROM text_groups WHERE n_labels = 1
        """
    )
    row = conn.execute(
        """
        SELECT COALESCE(SUM(n), 0)::bigint,
               COALESCE(SUM(n) FILTER (WHERE n_labels > 1), 0)::bigint,
               COALESCE(SUM(n - 1) FILTER (WHERE n_labels = 1), 0)::bigint,
               COUNT(*) FILTER (WHERE n_labels = 1)
        FROM text_groups
        """
    ).fetchone()
    conn.commit()
    return DedupeStats(*row)


def class_counts(conn: psycopg.Connection) -> list[dict[str, object]]:
    """Counts per class at each stage, largest training class first."""
    rows = conn.execute(
        """
        WITH stored AS (
            SELECT m.label, COUNT(*) AS complaints, COUNT(c.narrative) AS narratives
            FROM complaints c
            JOIN label_map m
              ON m.product = c.product AND m.sub_product = COALESCE(c.sub_product, '')
            GROUP BY m.label
        ), training AS (
            SELECT label, COUNT(*) AS n FROM training_examples GROUP BY label
        )
        SELECT label, complaints, narratives, COALESCE(training.n, 0)
        FROM stored LEFT JOIN training USING (label)
        ORDER BY 4 DESC, label
        """
    ).fetchall()
    total = sum(r[3] for r in rows) or 1
    return [
        {"label": label, "complaints": complaints, "narratives": narratives,
         "training_examples": n, "training_pct": round(100 * n / total, 2),
         "tiny": 100 * n / total < TINY_CLASS_PCT}
        for label, complaints, narratives, n in rows
    ]


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    with connect() as conn:
        apply_schema(conn)
        unlabelled = build_label_map(conn)
        stats = build_training_examples(conn)
        counts = class_counts(conn)
        conn.execute("ANALYZE training_examples")

    REPORTS_DIR.mkdir(exist_ok=True)
    with open(REPORTS_DIR / "class_counts.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=counts[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(counts)

    print(f"\n{'class':36}{'complaints':>12}{'narratives':>12}{'training':>12}{'share':>9}")
    for c in counts:
        print(f"{c['label']:36}{c['complaints']:>12,}{c['narratives']:>12,}"
              f"{c['training_examples']:>12,}{c['training_pct']:>8}%{'  TINY' if c['tiny'] else ''}")
    print(f"\nClasses: {len(counts)}. Unlabelled complaints: {unlabelled}")
    print(f"Labelled narratives {stats.labelled:,} - copies {stats.copies:,} "
          f"- conflicting labels {stats.conflicting:,} = {stats.kept:,} training examples")


if __name__ == "__main__":
    main()
