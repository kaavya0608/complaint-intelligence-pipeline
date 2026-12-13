-- Safe to run repeatedly: every statement is IF NOT EXISTS / OR REPLACE.

CREATE TABLE IF NOT EXISTS complaints (
    complaint_id              BIGINT PRIMARY KEY,
    date_received             DATE NOT NULL,
    product                   TEXT,          -- raw CFPB name; mapped to 11 classes in phase 3
    sub_product               TEXT,
    issue                     TEXT,
    sub_issue                 TEXT,
    narrative                 TEXT,          -- NULL unless the consumer consented to publication
    company_public_response   TEXT,
    company                   TEXT,
    state                     TEXT,
    zip_code                  TEXT,          -- text: CFPB masks some values, e.g. 920XX
    tags                      TEXT,
    submitted_via             TEXT,
    date_sent_to_company      DATE,
    company_response          TEXT,
    timely_response           TEXT
);

CREATE INDEX IF NOT EXISTS idx_complaints_date    ON complaints (date_received);
CREATE INDEX IF NOT EXISTS idx_complaints_product ON complaints (product);
CREATE INDEX IF NOT EXISTS idx_complaints_state   ON complaints (state);

-- The classifier reads only rows with text, so index just those.
CREATE INDEX IF NOT EXISTS idx_complaints_has_narrative
    ON complaints (complaint_id) WHERE narrative IS NOT NULL;

-- One row per file loaded: shows where the data came from and what was dropped.
CREATE TABLE IF NOT EXISTS ingest_runs (
    run_id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source_file     TEXT NOT NULL,
    started_at      TIMESTAMPTZ NOT NULL,
    finished_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    rows_read       BIGINT NOT NULL,
    rows_invalid    BIGINT NOT NULL,   -- unparseable complaint ID or date
    rows_out_range  BIGINT NOT NULL,   -- received outside the date window
    rows_in_range   BIGINT NOT NULL,
    rows_written    BIGINT NOT NULL    -- new rows plus rows that gained a narrative
);

-- Anomaly detection and dashboards count ALL complaints, not only those with text.
CREATE OR REPLACE VIEW daily_counts AS
SELECT date_received, product, state, COUNT(*) AS complaints
FROM complaints
GROUP BY date_received, product, state;

-- Data quality history: one row per check per run, so results can be compared over time.
CREATE TABLE IF NOT EXISTS dq_report (
    run_at         TIMESTAMPTZ NOT NULL,
    check_name     TEXT NOT NULL,
    severity       TEXT NOT NULL CHECK (severity IN ('critical', 'warning')),
    status         TEXT NOT NULL CHECK (status IN ('PASS', 'WARN', 'FAIL')),
    rows_checked   BIGINT NOT NULL,
    rows_failed    BIGINT NOT NULL,
    pct_failed     DOUBLE PRECISION NOT NULL,
    max_pct        DOUBLE PRECISION NOT NULL,   -- highest pct_failed that still passes
    description    TEXT NOT NULL,
    PRIMARY KEY (run_at, check_name)
);

-- Written by src/labels.py. Join on product and COALESCE(sub_product, '').
CREATE TABLE IF NOT EXISTS label_map (
    product      TEXT NOT NULL,
    sub_product  TEXT NOT NULL,   -- '' when the complaint has none
    label        TEXT NOT NULL,
    PRIMARY KEY (product, sub_product)
);

-- Rows the classifiers use: one per distinct narrative, each with a single clear label.
CREATE TABLE IF NOT EXISTS training_examples (
    complaint_id  BIGINT PRIMARY KEY REFERENCES complaints,
    label         TEXT NOT NULL
);
