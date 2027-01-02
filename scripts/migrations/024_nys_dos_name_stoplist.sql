-- 024: DOS-side name stoplist for the NY DOS entity matcher.
-- A normalized_core shared by > 5 DISTINCT DOS entities is too generic to
-- disambiguate on the FUZZY/CORE match path (single letters, directionals,
-- multi-location institutions). The matcher's HIGH tier also checks core NOT in
-- this view; stoplisted cores drop to MEDIUM/LOW and return candidates, never a
-- single asserted entity. See docs/internal/nydos-build-spec-2027-01.md §3.
--
-- THRESHOLD CALIBRATION (load of 2027-01-01, 4,305,448 rows): NY State enforces
-- entity-name distinguishability, so the registry is 99.7% unique by core
-- (4,291,532 distinct cores of 4,305,444 non-empty). The most ANY non-empty
-- core collides is 22 (ASCAP's chapter filings); the spec's original > 25
-- threshold therefore matched ZERO cores and left the guard inert. Distribution:
-- >10 → 4 cores, >5 → 17, >3 → 65, =2..3 → 13,265. We use > 5 (17 cores: V, Z,
-- Q, L, WEST/SOUTH/NORTH, lodges, churches, A AND A, …) — the cores that are
-- genuinely non-distinctive on a suffix-stripped match. The cores at 2..3 are
-- almost all legitimately distinct entities distinguished only by suffix
-- (e.g. "ABC LLC" + "ABC INC"), which the exact normalized_NAME match already
-- separates, so they are intentionally NOT stoplisted.
--
-- The DOMINANT precision lever is not this stoplist but NY name-uniqueness
-- itself: an exact normalized_NAME match resolves to a unique active entity by
-- construction. This view only guards the fuzzy/core tier; the matcher's inline
-- per-query collision count ("this query returned > 1 entity → LOW") is the
-- primary, dynamic safety net. Keep the two together.
--
-- Keyed on DOS entity count (NOT building frequency): a large legitimate coop
-- can own many buildings yet be ONE distinctive entity, so building-side
-- frequency would wrongly suppress it. This is purely source-side genericness.
--
-- Materialized (not a plain view) so the matcher does an indexed membership
-- probe, not a 4.3M-row GROUP BY per call. REFRESH after every monthly
-- nys_dos_entities load (the sync cron / loader must run:
--   REFRESH MATERIALIZED VIEW CONCURRENTLY nys_dos_name_stoplist;
-- CONCURRENTLY needs the unique index below and keeps it readable during refresh).

CREATE MATERIALIZED VIEW IF NOT EXISTS nys_dos_name_stoplist AS
SELECT
    normalized_core,
    count(DISTINCT dos_id) AS entity_count
FROM nys_dos_entities
WHERE normalized_core IS NOT NULL
  AND normalized_core <> ''
GROUP BY normalized_core
HAVING count(DISTINCT dos_id) > 5;

-- Unique index: enables the O(log n) membership probe AND
-- REFRESH MATERIALIZED VIEW CONCURRENTLY.
CREATE UNIQUE INDEX IF NOT EXISTS idx_nys_dos_stoplist_core
    ON nys_dos_name_stoplist (normalized_core);
