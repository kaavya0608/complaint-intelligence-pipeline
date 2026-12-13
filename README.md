# Complaint Intelligence Pipeline

Classifies US consumer financial complaints (CFPB Consumer Complaint Database) and
monitors complaint volume for anomalies.

**Status:** Phase 1 of 9 (setup and ingest). Results appear here only once measured.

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
parts 2 to 8 cover 2019-2024.

```powershell
python -m src.inspect_csv                      # real columns and row counts
python -m src.ingest                           # load 2019-2024 complaints
python -m src.ingest "data/narratives/*.csv"   # add narratives by complaint ID
pytest
```
