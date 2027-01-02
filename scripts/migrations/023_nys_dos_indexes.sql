-- 023: secondary indexes for nys_dos_entities — run AFTER the initial bulk load
-- (scripts/sync_delta.py nys_dos_entities). Building post-load keeps the
-- 4.31M-row COPY from paying index-maintenance cost per page.
-- See docs/internal/nydos-build-spec-2027-01.md §2.

SET maintenance_work_mem = '1GB';

-- Exact-match tiers (T0) + stoplist derivation.
CREATE INDEX IF NOT EXISTS idx_nys_dos_norm_name
    ON nys_dos_entities (normalized_name);
CREATE INDEX IF NOT EXISTS idx_nys_dos_norm_core
    ON nys_dos_entities (normalized_core);

-- Fuzzy tier (T1) — trigram GIN. normalized_name is already uppercased at load,
-- so (unlike the address indexes) there is no upper() wrapper.
CREATE INDEX IF NOT EXISTS idx_nys_dos_norm_name_trgm
    ON nys_dos_entities USING gin (normalized_name gin_trgm_ops);

RESET maintenance_work_mem;
