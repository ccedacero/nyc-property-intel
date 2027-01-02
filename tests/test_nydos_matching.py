"""Integration gate for the NY DOS matcher's PAID precision claim.

Marked @pytest.mark.integration — it needs a DB with nys_dos_entities loaded
(prod), so it is skipped by the default unit run and in CI without data. It
pins the durable SAFETY gates that license asserting a single entity for money:

  * specificity — owners that are individuals / trusts / estates must never be
    asserted (they are not registered business entities);
  * no HIGH assert may rest on a stoplisted (generic) core;
  * every result carries the legal-boundary data_note and never a forbidden
    positive-ownership claim.

The headline ">= 98% HIGH precision (Clopper-Pearson LB)" number itself is
produced by scripts/eval_nydos_match.py over a larger stratified sample with a
human spot-review pass; this test is the always-on regression floor.
"""

from __future__ import annotations

import pytest

from nyc_property_intel.db import fetch_all, fetch_one
from nyc_property_intel.entity_name import normalize_entity_name
from nyc_property_intel.tools.nys_dos import get_nys_dos_entity

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

_FORBIDDEN = ("unmask", "real owner", "true owner", "who really owns",
              "the person behind", "actual owner")


async def _require_dos_loaded() -> None:
    try:
        row = await fetch_one("SELECT count(*) AS c FROM nys_dos_entities")
    except Exception:  # noqa: BLE001
        pytest.skip("nys_dos_entities not loaded in this environment")
    if not row or row["c"] < 1_000_000:
        pytest.skip(f"nys_dos_entities under-populated ({row and row['c']}) — skip gate")


async def _sample(predicate: str, n: int) -> list[dict]:
    return await fetch_all(
        f"""SELECT bbl, ownername FROM pluto_latest
            WHERE ownername IS NOT NULL AND ownername <> '' AND bbl IS NOT NULL
              AND ({predicate})
            ORDER BY random() LIMIT {n}"""
    )


async def test_specificity_persons_and_trusts_never_asserted():
    """Individuals / trusts / estates must resolve to NONE (or at worst
    non-HIGH) — asserting a same-named LLC for a human owner is the cardinal
    false positive. Hard gate: zero HIGH asserts on this stratum."""
    await _require_dos_loaded()
    sample = await _sample(
        "ownername ~ '^[A-Z][A-Za-z]+,' AND ownername NOT ILIKE '%LLC%' "
        "AND ownername NOT ILIKE '%CORP%' AND ownername NOT ILIKE '%INC%'", 25
    ) + await _sample("ownername ILIKE '%TRUST%' OR ownername ILIKE '%ESTATE%'", 20)

    failures = []
    for r in sample:
        res = await get_nys_dos_entity(bbl=r["bbl"])
        if res["match_confidence"] == "HIGH":
            failures.append((r["bbl"], r["ownername"], res["asserted_entity"]))
    assert not failures, f"person/trust owners wrongly asserted: {failures}"


async def test_no_high_assert_rests_on_a_stoplisted_core():
    """Defense-in-depth: across an LLC sample, no HIGH assert may have a
    stoplisted (generic) core. The matcher already enforces this; this proves
    it against live data + the live stoplist view."""
    await _require_dos_loaded()
    sample = await _sample("ownername ILIKE '%LLC%'", 120)
    offenders = []
    for r in sample:
        res = await get_nys_dos_entity(bbl=r["bbl"])
        a = res.get("asserted_entity")
        if res["match_confidence"] == "HIGH" and a:
            core = normalize_entity_name(a["entity_name"], source="dos").core
            hit = await fetch_all(
                "SELECT 1 FROM nys_dos_name_stoplist WHERE normalized_core = $1", core
            )
            if hit:
                offenders.append((r["bbl"], a["entity_name"]))
    assert not offenders, f"HIGH asserts on stoplisted cores: {offenders}"


async def test_every_result_holds_the_legal_boundary():
    """Each result's model-facing data_note points at apps.dos.ny.gov and never
    makes a forbidden positive-ownership claim — regardless of tier."""
    await _require_dos_loaded()
    sample = (await _sample("ownername ILIKE '%LLC%'", 30)
              + await _sample("ownername ~ '^[A-Z][A-Za-z]+,'", 15))
    for r in sample:
        res = await get_nys_dos_entity(bbl=r["bbl"])
        note = res["data_note"].lower()
        assert "apps.dos.ny.gov" in res["data_note"]
        for bad in _FORBIDDEN:
            assert bad not in note, f"forbidden phrase {bad!r} in data_note for {r['bbl']}"
        # asserted_entity is populated iff HIGH.
        assert (res["asserted_entity"] is not None) == (res["match_confidence"] == "HIGH")
