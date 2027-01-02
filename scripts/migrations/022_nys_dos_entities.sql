-- 022: NY DOS business-entity registry (NY Open Data n9v6-gdp6, data.ny.gov)
-- Backs the owner → NY State entity feature (get_nys_dos_entity).
-- See docs/internal/nydos-build-spec-2027-01.md.
--
-- Load path: scripts/sync_delta.py nys_dos_entities (tier 3, monthly full
-- refresh). normalized_name/core/suffix_class/normalizer_ver are populated at
-- load time by the row enricher calling normalize_entity_name(source="dos") —
-- the SAME function the query matcher uses, so the two sides never drift.
--
-- Secondary indexes (normalized_name btree + core btree + gin_trgm) are built
-- AFTER the initial bulk load (see 023) so the 4.31M-row COPY isn't slowed by
-- index maintenance. Only the dos_id PK (needed for UPSERT ON CONFLICT) exists
-- during the load.

BEGIN;

CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE IF NOT EXISTS nys_dos_entities (
    dos_id                      TEXT PRIMARY KEY,
    current_entity_name         TEXT,
    initial_dos_filing_date     DATE,
    county                      TEXT,
    jurisdiction                TEXT,
    entity_type                 TEXT,
    dos_process_name            TEXT,
    dos_process_address_1       TEXT,
    dos_process_address_2       TEXT,
    dos_process_city            TEXT,
    dos_process_state           TEXT,
    dos_process_zip             TEXT,
    chairman_name               TEXT,
    chairman_address_1          TEXT,
    chairman_address_2          TEXT,
    chairman_city               TEXT,
    chairman_state              TEXT,
    chairman_zip                TEXT,
    registered_agent_name       TEXT,
    registered_agent_address_1  TEXT,
    registered_agent_address_2  TEXT,
    registered_agent_city       TEXT,
    registered_agent_state      TEXT,
    registered_agent_zip        TEXT,
    location_name               TEXT,
    location_address_1          TEXT,
    location_address_2          TEXT,
    location_city               TEXT,
    location_state              TEXT,
    location_zip                TEXT,
    -- Derived at load via normalize_entity_name(source="dos"):
    normalized_name             TEXT,
    normalized_core             TEXT,
    suffix_class                TEXT,
    normalizer_ver              INTEGER
);

-- Let sync_delta.py drive this dataset. cursor_value NULL → full backfill;
-- full_refresh=True in the registry re-clears it each monthly run.
INSERT INTO sync_state (dataset_key, socrata_id, table_name, cursor_column, cursor_value)
VALUES ('nys_dos_entities', 'n9v6-gdp6', 'nys_dos_entities', 'initial_dos_filing_date', NULL)
ON CONFLICT (dataset_key) DO NOTHING;

COMMIT;
