"""Show a CFPB CSV's real columns and row counts before loading it.

    python -m src.inspect_csv [file.csv ...]
"""
import sys
from collections import Counter
from pathlib import Path

from src.config import COMPLAINTS_CSV, END_DATE, START_DATE
from src.ingest import Counts, read_chunks, transform


def inspect(path: Path) -> Counts:
    counts, products, columns = Counts(), Counter(), []
    for raw in read_chunks(path):
        columns = list(raw.columns)
        products.update(transform(raw, counts)["product"].fillna("(null)"))
    print(f"\n{path.name}: {len(columns)} columns")
    for col in columns:
        print(f"  - {col}")
    print(f"Rows in file:                 {counts.read:>12,}")
    print(f"Invalid ID or date:           {counts.invalid:>12,}")
    print(f"Received {START_DATE.year}-{END_DATE.year}:           {counts.in_range:>12,}")
    print(f"  ...with a narrative:        {counts.with_narrative:>12,}")
    print("Products in range:")
    for name, n in products.most_common():
        print(f"  {n:>10,}  {name}")
    return counts


if __name__ == "__main__":
    for arg in sys.argv[1:] or [str(COMPLAINTS_CSV)]:
        inspect(Path(arg))
