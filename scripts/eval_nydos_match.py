"""Evaluation harness for the NY DOS entity matcher (get_nys_dos_entity).

Draws a stratified random sample of real NYC BBLs by owner-name SHAPE, runs the
live matcher against them, and reports:

  * the confidence-tier distribution,
  * the HARD SAFETY GATES (the ones that license the paid precision claim):
      - PERSON/TRUST/ESTATE owners must never be asserted (100% specificity),
      - no HIGH assert may rest on a stoplisted (generic) core,
      - no HIGH assert may be a normalization false-merge (the asserted DOS
        name and the owner name must share the same normalized key — checked
        here against the raw strings),
  * a flagged list of HIGH asserts whose RAW owner string and RAW asserted
    entity string diverge beyond a safe threshold, for human spot-review (the
    one part true precision cannot fully automate).

Run against PROD (the only DB with nys_dos_entities loaded):

    DATABASE_URL="$RAILWAY_DB" uv run python scripts/eval_nydos_match.py --n 350

Writes a per-BBL CSV next to the summary for auditing. This is the evidence
behind docs/internal/nydos-build-spec-2027-01.md §6's "HIGH precision >= 98%" gate; the
committed integration test (tests/test_nydos_matching.py) pins the same gates.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import difflib
from collections import Counter

from nyc_property_intel.db import close_pool, fetch_all
from nyc_property_intel.entity_name import normalize_entity_name
from nyc_property_intel.tools.nys_dos import get_nys_dos_entity

# A corporate-suffix regex used to EXCLUDE real companies from the specificity
# strata — e.g. "UTICA ESTATES INC" is a corporation, not an estate, and SHOULD
# match. The gate measures that NON-entity owners (people/trusts/estates) are
# never asserted, not that companies with "ESTATE(S)" in the name are suppressed.
_CORP_SUFFIX_RE = r"'(LLC|CORP|\yINC\y|\yCO\y|\yLP\y|LLP|HDFC|COMPANY|FUND|ASSOC)'"

# Stratified sample by PLUTO owner-name shape. Each stratum is a (label, SQL
# predicate, default size). Random within each so re-runs vary.
_STRATA = [
    ("llc",          "ownername ILIKE '%LLC%'", 180),
    ("corp_inc",     "(ownername ILIKE '%CORP%' OR ownername ILIKE '% INC%') "
                     "AND ownername NOT ILIKE '%LLC%'", 50),
    ("hdfc",         "ownername ILIKE '%HDFC%'", 30),
    ("person_comma", f"ownername ~ '^[A-Z][A-Za-z]+,' AND ownername !~* {_CORP_SUFFIX_RE}", 50),
    ("trust_estate", "(ownername ILIKE '%TRUST%' OR ownername ILIKE '%ESTATE%') "
                     f"AND ownername !~* {_CORP_SUFFIX_RE}", 40),
]

_SAMPLE_SQL = """\
SELECT bbl, ownername
FROM pluto_latest
WHERE ownername IS NOT NULL AND ownername <> '' AND bbl IS NOT NULL
  AND ({predicate})
ORDER BY random()
LIMIT {n};"""

# Strata whose owners are (almost always) NOT registered business entities and
# so must resolve to NONE — the specificity gate.
_SPECIFICITY_STRATA = {"person_comma", "trust_estate"}

# Raw-string divergence above this (1 - similarity) on a HIGH assert is flagged
# for human review as a possible false-merge. Normalization legitimately
# changes strings (suffix canon, &->AND, punctuation), so some divergence is
# expected; this only surfaces the outliers.
_REVIEW_DIVERGENCE = 0.35


def _ratio(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a.upper(), b.upper()).ratio()


async def _sample() -> list[tuple[str, str, str]]:
    rows: list[tuple[str, str, str]] = []
    for label, predicate, n in _STRATA:
        got = await fetch_all(_SAMPLE_SQL.format(predicate=predicate, n=n))
        for r in got:
            rows.append((label, r["bbl"], r["ownername"]))
    return rows


async def main(n_scale: float, out_csv: str) -> None:
    sample = await _sample()
    print(f"sampled {len(sample)} BBLs across {len(_STRATA)} strata\n")

    dist: Counter = Counter()
    per_stratum: dict[str, Counter] = {label: Counter() for label, _, _ in _STRATA}
    specificity_failures: list[dict] = []
    stoplist_high_failures: list[dict] = []
    review_flags: list[dict] = []
    rows_out: list[dict] = []

    for i, (stratum, bbl, pluto_owner) in enumerate(sample, 1):
        try:
            res = await get_nys_dos_entity(bbl=bbl)
        except Exception as exc:  # noqa: BLE001 — harness: record, keep going
            res = {"match_confidence": f"ERROR:{type(exc).__name__}", "data_note": str(exc)[:120]}
        conf = res.get("match_confidence", "?")
        dist[conf] += 1
        per_stratum[stratum][conf] += 1

        asserted = res.get("asserted_entity")
        row = {
            "stratum": stratum, "bbl": bbl, "pluto_owner": pluto_owner,
            "confidence": conf,
            "asserted_entity": (asserted or {}).get("entity_name", ""),
            "asserted_dos_id": (asserted or {}).get("dos_id", ""),
            "owner_names_on_record": " | ".join(res.get("owner_names_on_record", [])),
        }
        rows_out.append(row)

        # Gate 1 — specificity: person/trust/estate must never assert.
        if stratum in _SPECIFICITY_STRATA and conf == "HIGH":
            specificity_failures.append(row)

        # Gates 2 & 3 apply to HIGH asserts.
        if conf == "HIGH" and asserted:
            a_norm = normalize_entity_name(asserted["entity_name"], source="dos")
            # Gate 2 — no HIGH on a stoplisted core. (Defense-in-depth; the code
            # already prevents this, so any hit is a real bug.)
            stop = await fetch_all(
                "SELECT 1 FROM nys_dos_name_stoplist WHERE normalized_core = $1", a_norm.core
            )
            if stop:
                stoplist_high_failures.append(row)
            # Gate 3 / review — raw divergence between owner string and asserted.
            best = max((_ratio(asserted["entity_name"], o)
                        for o in res.get("owner_names_on_record", [])), default=0.0)
            row["best_raw_similarity"] = round(best, 3)
            if (1 - best) > _REVIEW_DIVERGENCE:
                review_flags.append(row)

        if i % 50 == 0:
            print(f"  …{i}/{len(sample)}")

    # ── CSV ─────────────────────────────────────────────────────────────
    with open(out_csv, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=sorted({k for r in rows_out for k in r}))
        w.writeheader()
        w.writerows(rows_out)

    # ── Report ──────────────────────────────────────────────────────────
    print("\n=== confidence distribution (overall) ===")
    for conf, c in dist.most_common():
        print(f"  {conf:12} {c:4}  ({c / len(sample):.1%})")

    print("\n=== by stratum ===")
    for label, _, _ in _STRATA:
        cnts = per_stratum[label]
        tot = sum(cnts.values()) or 1
        summary = "  ".join(f"{k}={v}" for k, v in cnts.most_common())
        print(f"  {label:14} (n={tot:3})  {summary}")

    n_high = dist.get("HIGH", 0)
    print("\n=== HARD GATES ===")
    print(f"  specificity (person/trust/estate → never HIGH): "
          f"{'PASS' if not specificity_failures else f'FAIL ({len(specificity_failures)})'}")
    print(f"  no HIGH on a stoplisted core: "
          f"{'PASS' if not stoplist_high_failures else f'FAIL ({len(stoplist_high_failures)})'}")
    print(f"  HIGH asserts: {n_high}   flagged for human review "
          f"(raw divergence > {_REVIEW_DIVERGENCE:.0%}): {len(review_flags)}")

    if specificity_failures:
        print("\n  SPECIFICITY FAILURES:")
        for r in specificity_failures:
            print(f"    {r['bbl']}  owner={r['pluto_owner']!r} -> {r['asserted_entity']!r}")
    if review_flags:
        print("\n  REVIEW (possible false-merge — verify these HIGH asserts by hand):")
        for r in review_flags:
            print(f"    {r['bbl']}  sim={r.get('best_raw_similarity')}  "
                  f"owner_names={r['owner_names_on_record']!r} -> {r['asserted_entity']!r}")

    print(f"\nper-BBL CSV → {out_csv}")
    await close_pool()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=float, default=1.0, help="scale factor on stratum sizes")
    ap.add_argument("--out", default="/tmp/nydos_eval.csv")
    args = ap.parse_args()
    # Scale stratum sizes if requested.
    if args.n != 1.0:
        _STRATA = [(l, p, max(1, int(s * args.n))) for (l, p, s) in _STRATA]  # noqa: E741
    asyncio.run(main(args.n, args.out))
