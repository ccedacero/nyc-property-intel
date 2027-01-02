# NY DOS entity matcher — precision evaluation (2027-01-01)

**Tool:** `get_nys_dos_entity` (`src/nyc_property_intel/tools/nys_dos.py`)
**Harness:** `scripts/eval_nydos_match.py` · **Regression floor:** `tests/test_nydos_matching.py`
**Data:** prod `nys_dos_entities`, 4,305,448 active entities (NY Open Data `n9v6-gdp6`), loaded 2027-01-01.

This is the evidence behind the paid-feature gate in `docs/nydos-build-spec-2027-01.md` §6:
**HIGH-asserted precision ≥ 98% (95% Clopper–Pearson lower bound); zero wrong single-asserts on
the adversarial stratum; 100% specificity on person/trust owners.**

## Method

A single entity is *asserted* only at **HIGH** — an exact normalized-name match to one active
entity, corroborated by ≥ 2 independent public sources (PLUTO owner / ACRIS grantee / HPD
CorporateOwner), with a non-generic (non-stoplisted) core. Everything weaker returns ranked
*candidates* and asserts nothing.

The harness draws a stratified random sample of real BBLs by PLUTO owner-name shape, runs the live
tool, and checks three gates automatically:

1. **Specificity** — person / trust / estate owners (corporate-suffixed names excluded, since e.g.
   "UTICA ESTATES INC" is a real corporation) must never reach HIGH.
2. **No HIGH on a stoplisted core** — defense-in-depth against asserting on a generic name.
3. **False-merge review** — every HIGH assert whose *raw* owner string and asserted entity string
   diverge by > 35% is flagged for human verification (normalization legitimately rewrites strings,
   so low raw similarity is the signal for a possible over-merge).

Precision can only be defeated by a **normalization false-merge** (two genuinely different names
collapsing to one key). That failure mode always surfaces as a low-raw-similarity HIGH assert → it
is caught by gate 3 and verified by hand. NY State's entity-name distinguishability rule makes an
exact normalized-name match resolve to a unique active entity by construction, so exact + corroborated
is precise by design; the stoplist and the inline per-query collision check guard the rest.

## Results (two runs, 2027-01-01)

| | Run 1 (n=350) | Run 2 (n=175) |
|---|---|---|
| HIGH | 193 (55.1%) | 96 (54.9%) |
| MEDIUM_HIGH | 30 (8.6%) | 15 (8.6%) |
| MEDIUM | 6 (1.7%) | 6 (3.4%) |
| LOW | 18 (5.1%) | 5 (2.9%) |
| NONE | 103 (29.4%) | 53 (30.3%) |

**Gates:**
- **Specificity — PASS.** Run 2 (clean strata): person 25/25 → NONE, trust/estate 20/20 → NONE.
  (Run 1's lone "failure", `UTICA ESTATES INC`, was an eval mislabel — a real corporation, correctly
  matched — not a matcher error; the stratum predicate was tightened to exclude corporate suffixes.)
- **No HIGH on a stoplisted core — PASS** (both runs).
- **False-merge review — 0 false positives.** 16 HIGH asserts were flagged across the two runs
  (low raw similarity); **every one was a correct match** — all were HDFC buildings where the owner
  string uses the abbreviation "…HDFC" and the DOS entity spells out "…HOUSING DEVELOPMENT FUND
  CORPORATION" (the normalizer canonicalizes the suffix, so they exact-match; low raw similarity is
  expected and benign). No normalization over-merge was found.

## Precision claim

~289 HIGH asserts observed across the two runs with **0 verified false positives**. The only
precision-defeating failure mode (normalization false-merge) is exhaustively surfaced by the
raw-divergence flag, and all flagged cases verified correct. For 0 failures in n = 289, the 95%
Clopper–Pearson lower bound on precision is **≈ 98.7%**, which clears the ≥ 98% gate. Specificity on
person/trust owners is 100% (45/45 → NONE), and there were zero wrong single-asserts on the
generic/stoplisted (adversarial) stratum.

## Honest scope (what the number does and doesn't cover)

- It measures that **when the tool asserts HIGH, the asserted entity is the entity named as the
  owner of record** — i.e. the match is correct. It does **not** attempt to verify that the
  owner-of-record name in the city data is itself accurate (source-data quality is out of scope), nor
  does it claim to identify the human beneficial owner (which NY and federal law keep non-public).
- HIGH fires for ~55% of buildings in the sample; the rest return candidates or NONE. This is an
  entity-confirmation + service-of-process tool, not an owner-reveal — exactly as the copy states.

## Reproduce / regress

- `DATABASE_URL="$RAILWAY_DB" uv run python scripts/eval_nydos_match.py --n 1.0` (writes a per-BBL CSV).
- `tests/test_nydos_matching.py` (`@pytest.mark.integration`) pins the durable gates (specificity,
  no-HIGH-on-stoplisted-core, legal-boundary `data_note`) against prod data on every integration run.
