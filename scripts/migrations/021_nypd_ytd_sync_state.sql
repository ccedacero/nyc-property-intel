-- Migration 021: register the NYPD current-year (YTD) complaint feed.
-- Socrata 5uac-w243 upserts into the same nypd_crime_complaints table as the
-- historic feed (qgea-i56i), which stops at Dec 31 of the prior year.
-- NULL cursor = first run backfills the whole YTD dataset (~430K rows).
INSERT INTO sync_state (dataset_key, socrata_id, table_name, cursor_column, cursor_value)
VALUES ('nypd_crime_complaints_ytd', '5uac-w243', 'nypd_crime_complaints', 'rpt_dt', NULL)
ON CONFLICT (dataset_key) DO NOTHING;
