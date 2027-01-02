# NY DOS Entity Integration — Build Plan (research complete, 2027-01-01)

**Verdict: GO.** Clean licensable source + viable name→name join. The only hard
limit is legal, and it's manageable by wording the feature honestly.

Goal: for any NYC building, surface the NY State Department of State (NY DOS)
business-entity record for the LLC/corp on record as owner — the monetization
wedge, and the target of ~7,500 "LLC ownership / NY DOS" impressions the
`property-owner-lookup` page currently gets with ~0 clicks (no data yet).

---

## 1. Data source — CONFIRMED

- **Socrata `n9v6-gdp6`** — "Active Corporations: Beginning 1800" on data.ny.gov.
- **4.31M rows, 30 cols.** Despite the name, includes LLCs (2.09M domestic +
  176K foreign LLCs, 1.43M business corps, partnerships, NFPs).
- **License: OPEN-NY Terms** — freely downloadable, reusable, no attribution/
  share-alike/commercial bar. Safe to ingest + republish in a free tool. Keep
  the DOS accuracy disclaimer visible.
- **Refresh: monthly** (last `rowsUpdatedAt` 2026-12-31). Bulk CSV a few hundred
  MB. Mirrors our existing nycdb/Socrata pattern exactly.
- Fields: `dos_id`, `current_entity_name`, `entity_type`, `county`,
  `jurisdiction`, `initial_dos_filing_date`, DOS-Process name+address, CEO
  (`chairman_*`) name+address, Registered-Agent name+address, Location
  (principal office) name+address.
- **Companion datasets (defer to v2):** `3gg2-jgnp` status history (dissolved),
  `63wc-4exh` all filings, `k4vb-judh` 30-day incremental feed.

### Field-population reality (manage expectations)
Of 4.31M rows: DOS-Process name ~98% filled, Registered Agent ~21%, CEO ~11%
(corporations only — blank for nearly all LLCs). Members/managers of an LLC are
**not in the data at all** (NY doesn't collect them publicly). So for many LLCs
we return: legal name + DOS ID + status + jurisdiction + filing date + process
address. Still valuable, but not a human name.

## 2. The join — name → name (reconciled)

Our building→entity link is by **owner name**, not address:
- **Primary key:** HPD registration `corporationname` (e.g. `123 MAIN ST LLC`)
  and ACRIS deed grantee names — both full legal names with real suffixes.
  Look them up against DOS `current_entity_name`.
- **Corroborators:** PLUTO `ownername` (weak, truncated), DOS process/location
  address vs. building address.

Match is greenfield (no normalizer or owner-name index exists yet). Algorithm:
1. One shared **normalizer** on both sides: uppercase, strip punctuation,
   canonicalize entity-suffix families (LLC/L.L.C., CORP/CORPORATION, INC),
   expand street/ordinal tokens, flag truncated PLUTO strings.
2. **Tiered confidence** — only ever assert ONE entity when unambiguous:
   - HIGH: exact-normalized → exactly one *active* entity, 2-source corroborated,
     not on a common-name stoplist.
   - MEDIUM-HIGH: single exact-normalized from one source, distinctive name.
   - MEDIUM: pg_trgm/token similarity above threshold.
   - LOW: normalized name hits >1 entity → return ALL candidates, assert none.
   - NO MATCH: say so explicitly.
3. Governing rule: **a wrong entity is worse than "N candidates — verify."**

## 3. Legal boundary — what we may claim

- Federal CTA/FinCEN BOI: domestic-company exemption **finalized Aug 14, 2026**;
  registry non-public regardless. Not a source.
- NY LLC Transparency Act: public DB killed (2024 amendment); BOI confidential,
  effective Jan 1 2026; post-2025 read to reach only foreign LLCs. Not a source.
- **Public & reusable:** the ordinary DOS entity record (§1 fields). ✅
- **Do NOT say** "beneficial owner," "real/true owner," "who's *really* behind
  the LLC," "unmask the owner." The feature surfaces the public *entity
  registration + filed contacts*, not the hidden human owner.
- **Safe framing:** "the public NY State business-entity registration for the
  LLC/corp that owns a building — legal name, DOS ID, status, jurisdiction,
  registered agent, service-of-process address, and any filed officer —
  the official entity of record and its contacts, not the confidential human
  beneficial owner."
- If UI shows a CEO/agent name, pair with: "registered agent/officer of record
  (may be an attorney or service agent), not necessarily the owner."

## 4. Build steps (proposed MVP)

1. **Ingestion:** new table `nys_dos_entities` from `n9v6-gdp6`, bulk COPY load;
   add `normalized_name` column + `pg_trgm` GIN index on it. Register a monthly
   (tier-3) sync in `sync_delta.py`/`sync_state`. (DB is 98 GB; +few hundred MB
   is negligible — confirm Railway volume cap has headroom.)
2. **Normalizer util:** `normalize_entity_name()` shared by load + query.
3. **New tool `get_nys_dos_entity(bbl|address)`:** gather candidate owner names
   (HPD → ACRIS → PLUTO), normalize, match with the tier scheme, return entity
   record(s) + confidence + match basis. Never assert a single wrong entity.
4. **Surface it:** owner-lookup page + chat tool catalog + datasets table +
   llms.txt/llms-full.txt (now "18 tools" → 19).
5. **Claim fix:** scrub owner-lookup page + OG/meta + index copy of any
   "real human owner / who's really behind" phrasing → safe framing above.

**Defer to v2:** dissolved-entity/status history, daily incremental feed,
multi-state, owner-phone.

## Open items before/while building
- Confirm Railway Postgres **volume cap** (disk at 98 GB; need headroom for load
  + index build).
- Decide: standalone `get_nys_dos_entity` tool vs. fold into `lookup_property`
  owner block. (Lean standalone — keeps the one-query LLC answer explicit.)
- Stoplist of generic names ("123 REALTY LLC") to suppress false single-asserts.
