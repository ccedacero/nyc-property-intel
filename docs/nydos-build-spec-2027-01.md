# NY DOS Entity Feature — Build-Ready Spec (max-effort plan, 2027-01-01)

Synthesis of 4 max-effort planning agents (ingestion, matching/eval, legal/copy,
architecture/billing) + a red-team reconciliation pass. Supersedes the high-level
`nydos-integration-plan-2027-01.md`. This is a **paid** feature, so every claim
here is grounded in live prod queries / live Socrata, not assumption.

**Verdict: GO.** One-line detailed specs live in scratchpad (`nydos-plan-*.md`);
this doc is the durable master.

---

## 0. RED-TEAM RECONCILIATION (conflicts resolved against prod)

| Conflict / claim | Resolution (verified 2027-01-01) |
|---|---|
| Is `pg_trgm` installed? (ingestion said yes, matching said no) | **NOT installed** (`pg_extension` empty) but **available v1.6**. Migration 022 MUST `CREATE EXTENSION IF NOT EXISTS pg_trgm;` — do not assume. |
| "Existing 311 trigram indexes" precedent | **None exist** (`pg_indexes` shows zero `gin_trgm_ops`). The 311 LIKE-scan has no trigram index on prod today (pre-existing latent perf issue, out of scope). |
| HPD `ManagingAgent` contact type | **Does not exist.** Prod types: Agent, CorporateOwner, HeadOfficer, IndividualOwner, JointOwner, Lessee, Officer, Shareholder, SiteManager. Use `CorporateOwner` (primary) + `Agent` (secondary). |
| HPD owner-name case | **Mixed case** in prod, not all-caps → normalizer must uppercase. |
| PLUTO truncation | Not a hard 21-char cap (max 84); real damage is space artifacts/abbreviations → corroboration-only, length flag insufficient. |
| Shared normalizer module name (two names proposed) | **One module: `src/nyc_property_intel/entity_name.py`**, `normalize_entity_name()`, pure + versioned, imported by BOTH the load enricher and the query matcher. Byte-identical both sides or exact-match silently breaks. |

**Single riskiest thing in the whole feature** (both relevant agents agree): a
false-positive HIGH tier asserting the *wrong* single entity. It's the product
promise, the legal exposure, and the load-vs-query normalizer coupling seam. The
eval's hard gate (below) exists to catch exactly this.

## 1. What the feature honestly delivers (the paid claim)

For a NYC building, the **public NY DOS business-entity record** for the LLC/corp
on record as owner: legal name, DOS ID, type, status, county, jurisdiction,
filing date, registered agent + service-of-process address, and any filed
CEO/principal office. **NOT the human beneficial owner** (federal CTA domestic
exemption finalized Aug 2026; NY BOI confidential since Jan 1 2026; NY never
published LLC members).

**Expectation-setting that matters for charging (surface this honestly):**
- HIGH-confidence single-entity assert fires on only **~40–55% of buildings**;
  the rest return ranked candidates or "not determinable." Precision is chosen
  over recall deliberately.
- Even on an asserted entity, field coverage is thin: DOS-process name ~98%,
  registered agent ~21%, CEO ~11% (corps only), members **0%**. So for many LLCs
  the answer is "confirmed legal entity + status + service-of-process address,"
  which is a real paper-trail/service-of-process tool — not an owner reveal.

## 2. Data source + ingestion

- **Socrata `n9v6-gdp6`** ("Active Corporations: Beginning 1800"), host
  **`data.ny.gov`**, 30 cols, 4,305,454 rows, OPEN-NY license, **monthly FULL
  REFRESH** (no modified-date column, so cursor-incremental would miss
  amendments/dissolutions — unacceptable for a paid accuracy claim).
- **Blocker to fix first:** `scripts/sync_delta.py` hardcodes
  `data.cityofnewyork.us` in `fetch_page()` (~L632) and
  `fetch_expected_rowcount()` (~L671). Add a per-dataset `domain` field, thread
  it through both. NY DOS won't load until this is done.
- **Migration `scripts/migrations/022_nys_dos_entities.sql`:**
  `CREATE EXTENSION IF NOT EXISTS pg_trgm;` → `CREATE TABLE nys_dos_entities`
  (`dos_id TEXT PRIMARY KEY`, 30 source cols as TEXT, `initial_dos_filing_date
  DATE`, `normalized_name TEXT`). Indexes built `CONCURRENTLY`,
  `maintenance_work_mem='1GB'`: btree on `normalized_name`; GIN
  `(normalized_name gin_trgm_ops)` (no `upper()` wrapper — already uppercased at
  load). Seed the `sync_state` row (`ON CONFLICT DO NOTHING`).
- **`normalized_name` is filled by a Python row-enricher at load** calling the
  shared `normalize_entity_name()` — NOT a SQL generated column / post-load
  UPDATE (would diverge from the matcher). `upsert_page()` only writes
  source-provided columns today, so the enricher hook is required.
- Registry entry in `sync_delta.py DATASETS`: key/table `nys_dos_entities`,
  `socrata_id n9v6-gdp6`, `domain data.ny.gov`, `pk_cols ("dos_id",)`, `tier=3`,
  `full_refresh=True`, `row_enricher`, + a 28-entry `column_map` (underscore
  handling, same pattern as 311/FDNY/NYPD).
- **Capacity: fine** — 250 GB volume, ~152 GB free; new table ~2–3 GB.
- **Initial load:** `uv run python scripts/sync_delta.py nys_dos_entities
  --reset`, ~87 pages × 50k, est. 15–40 min; GIN build ~3–12 min.
- **Companions deferred to v2:** `k4vb-judh` (different 67-col schema, NOT a
  drop-in incremental), `3gg2-jgnp` (status history, for dissolutions).

## 3. Matching engine (`entity_name.py` + the tool's matcher)

- **Candidate owner names per BBL, in priority order:**
  1. HPD `CorporateOwner.corporationname` — PRIMARY (99.8% filled; **37% start
     with a digit** = address-embedded = false-positive hot zone).
  2. ACRIS grantee `real_property_parties.name` (partytype=2, latest deed) —
     CO-PRIMARY (clean caps, untruncated).
  3. HPD `Agent.corporationname` — SECONDARY (often not the owner).
  4. PLUTO `pluto_latest.ownername` — CORROBORATION ONLY.
- **`normalize_entity_name()` — 11 ordered steps:** placeholder guard → unicode
  fold → uppercase → strip C/O·ATTN tails → `&`→AND → delete `.`/`'` intra-token
  → other punct→space → collapse whitespace → strip leading THE → per-token
  canonicalization (street types, directionals, ordinals→bare int) → entity
  suffix canonicalization LAST. Suffix families: LLC, PLLC, LP, LLP, CORP, INC,
  CO, LTD, PC, HDFC, ASSN, NFP, TRUST — **INC/CORP/CO kept DISTINCT** (merging
  manufactures false positives). Returns `normalized` + suffix-stripped `core` +
  `suffix_class` + `tokens` + quality `flags` (PERSON/TRUST/CONDO/TRUNCATED/…).
- **Tiers (only HIGH asserts a single entity):**
  - **HIGH** — an eligible source exact-matches exactly one *active* DOS entity,
    `core` not stoplisted, corroborated (2nd source → same `dos_id`, or DOS-filed
    address matches the building), no competing exact match.
  - **MEDIUM-HIGH** — single exact match, one source, distinctive, not stoplisted
    → "likely, verify" (not asserted).
  - **MEDIUM** — fuzzy `similarity ≥ 0.82` (GIN), or exact-but-stoplisted, or
    suffix-class mismatch → ranked candidates.
  - **LOW** — exact collides to >1 entity, or stoplisted → return ALL (≤10).
  - **NONE** — explicit; PERSON/TRUST/ESTATE owners never matched.
- **Stoplist** (DOS-side, not building freq — big legit coops rank high by
  building count): `COUNT(DISTINCT dos_id) GROUP BY normalized_core HAVING > 25`.

## 4. The tool + billing

- **Standalone `get_nys_dos_entity(bbl|address, limit=5)`** (not folded into
  `lookup_property`: that's the un-paywallable ~$0.04 BBL gate every other tool
  needs; billing keys on tool name so you need a nameable unit). Add a
  non-breaking `owner_entity_lookup_available` hint to `lookup_property`.
- Conventions: `@mcp.tool()` in `tools/`, docstring = model-facing description,
  `address` XOR `bbl`, `validate_bbl()`→`ToolError`, `UndefinedTableError`→
  graceful "not loaded." Return dict: `match_confidence`, `asserted_entity`
  (populated ONLY at HIGH), `candidate_entities[]`, `match_basis`, and a
  **load-bearing model-facing `data_note`** (frontend renders only a spinner; the
  MODEL writes all prose) encoding the legal boundary: never "beneficial/real/
  true/human owner"; assert one only at HIGH else list all + "verify at
  apps.dos.ny.gov."
- **Billing — reuse the `analyze_property` sub-cap mechanism exactly**
  (`stream_with_analyze_limit` intercepts the `tool_start` SSE event): anon →
  blocked w/ signup copy; trial → small daily sub-cap (`chat_dos_trial_limit`,
  propose 3); pro/team → unlimited. Add a `PREMIUM_TOOLS` check in
  `_TokenAuthMiddleware` for the MCP path. One config constant, a
  `_count_dos_today` helper, a regression test mirroring
  `test_analyze_cap_by_plan.py`. No schema change.
- **Cost near-zero** (~$0.04–0.08, indexed probe + compact summary) — gating is a
  packaging choice, not COGS. **Prompt cache** (PR #118) busts once on deploy,
  self-heals.

## 5. Legal / copy (must land before charging)

- **LIVE factual error to fix now:** `property-owner-lookup.html:205` says NY DOS
  "lists the LLC's registered agent and, for many entities, **a member
  address**" — false (NY publishes no members). Fix → "…registered agent and
  service-of-process address."
- Forbidden framings anywhere: "beneficial owner", "real/true owner", "who's
  REALLY behind the LLC", "unmask." ~12 owner-lookup + index + due-diligence
  lines to rescrub (full file:line list in `nydos-plan-legal-copy.md`), incl.
  H2 `:204` "unmask", meta/OG `:8/:16/:28`, FAQ `:219/:220`,
  due-diligence `:362` "the real principal."
- **Canonical claim block + inline agent/officer disclaimer + 4 disclaimer
  placements** (results UI, tool `data_note`, page footer, new legal.html ToS
  clause "4a") — all drafted in the legal spec.
- "18 tools" → "19" at index.html `:551/:553`, llms.txt `:9/:31/:33`,
  llms-full.txt `:5/:22/:32`; add `get_nys_dos_entity` card + catalog rows + a
  beneficial-owner limitation bullet to llms-full.txt "Honest limitations."
- Marketing lead: "the LLC paper trail" (investor) / "confirm the entity, serve
  the agent" (attorney).

## 6. Build order

- **Phase 0:** add `domain` to `sync_delta.py`; freeze + version
  `normalize_entity_name()` in `entity_name.py` with its unit tests
  (`test_entity_name.py`, parametrized from the 13 real prod pairs); confirm
  build-time checks (§7).
- **Phase 1:** migration 022 (extension + table + indexes) → ingest with the
  enricher → build the DOS-side stoplist (needs full table).
- **Phase 2:** the matcher + `get_nys_dos_entity` tool (gather → normalize →
  tier) + `test_nydos_tiers.py`.
- **Phase 3:** billing gate + `test_nydos_cap_by_plan.py`.
- **Phase 4 (lands last, can parallelize):** `friendlyToolName`,
  `MCP_INSTRUCTIONS`, llms/site copy scrub + tool card, legal.html ToS.
- **Eval gate before charging:** `scripts/eval_nydos_match.py` against a
  stratified ~300-BBL `tests/fixtures/nydos_ground_truth.csv` (120 corroborated,
  80 distinctive, 50 adversarial generic/address-embedded, 30 condo/coop/HDFC,
  20 person/trust). Headline **HIGH asserted precision ≥ 98%** as a 95%
  Clopper–Pearson lower bound; **hard CI gate: zero wrong single-asserts on the
  adversarial stratum**, 100% specificity on person/trust.
  `test_nydos_matching.py` (`@pytest.mark.integration`) is the paid-claim gate.

## 7. Remaining build-time checks (unverifiable from here)
1. Does the NYC `SOCRATA_APP_TOKEN` work on the **data.ny.gov** host, or do we
   need a separate data.ny.gov token? (cheap to test at build)
2. Is the **tier-3 monthly cron** actually scheduled in the Railway dashboard
   (docs say `0 8 1 * * --tier 3`)? (needs dashboard)
3. Re-confirm volume cap + `pg_database_size` immediately before the load.
