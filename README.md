# Complaint Intelligence Pipeline

Classifies US consumer financial complaints (CFPB Consumer Complaint Database) and
monitors complaint volume for anomalies.

**Status:** Phase 3 of 9 (labels). Results appear here only once measured.

## Setup

Needs Python 3.12 and Docker. The commands below are for PowerShell.

```powershell
py -3.12 -m venv .venv          # or: uv venv --python 3.12 --seed .venv
.venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env          # then set your own password
docker compose up -d --wait
```

## Data

Put CFPB's [complaints.csv](https://files.consumerfinance.gov/ccdb/complaints.csv.zip) in `data/`.

CFPB [stopped publishing complaint narratives](https://www.consumerfinance.gov/about-us/newsroom/the-cfpb-to-cease-discretionary-publication-of-complaint-narratives-and-visualizations/)
in August 2026, so that file no longer contains complaint text. Narratives published
before then are in CFPB's
[official archive](https://www.consumerfinance.gov/foia-requests/foia-electronic-reading-room/cfpb-consumer-complaint-database-narratives-archive/);
parts 2 to 8 cover 2019-2024. Extract them into `data/narratives/`.

```powershell
python -m src.inspect_csv                      # real columns and row counts
python -m src.ingest                           # load 2019-2024 complaints
python -m src.ingest "data/narratives/*.csv"   # add narratives by complaint ID
python -m src.quality_checks                   # data quality report
python -m src.labels                           # 11 classes and training examples
pytest
```

Loaded on 2026-12-13: 6,043,958 complaints received 2019-2024, of which 2,141,778 have a
narrative (`src.ingest` prints both totals).

## Data quality

`src.quality_checks` runs 13 SQL checks and saves each run to the `dq_report` table and
`logs/quality_checks.log`. A critical failure exits with code 1, so it can stop a pipeline.
The run on 2026-12-13 had 10 passes, 0 failures and 3 warnings:

| Warning | Result | Effect |
|---|---|---|
| Duplicate narratives | 623,711 of 2,141,778 (29.1%) | Must be removed before the train/test split, or copies leak into the test set |
| Missing days | 1 of 2,192 (2022-05-08) | Daily series must treat it as a gap |
| Invalid state | 666 rows hold a territory's full name | State charts must handle it |

## Labels

CFPB renamed and split its product categories in August 2023, giving 14 product names for
2019-2024. `src.labels` maps them to 11 classes that mean the same thing in every year:

- Renamed credit reporting and payday loan categories are merged.
- The old "Credit card or prepaid card" category is split using the sub-product.
- "Credit repair services" moved category in 2023, so older rows follow the newer placement.

Narratives that repeat another one (ignoring case and spacing) are dropped, and so is any
text filed under more than one class. From 2,141,107 labelled narratives, that removes
545,929 copies and 131,919 rows with conflicting labels, leaving **1,463,259 training
examples**. Counts per class are in [reports/class_counts.csv](reports/class_counts.csv).
Two classes hold under 1% of examples: Prepaid card (0.92%) and Debt or credit management (0.28%).
