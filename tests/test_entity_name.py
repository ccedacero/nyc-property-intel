"""Unit tests for the shared entity-name normalizer (no DB).

Cases are driven by the prod-verified HPD/ACRIS/PLUTO pairs in
docs/internal/nydos-build-spec-2027-01.md §0.2. The load-bearing property is
*equivalence*: the two sides of a real pair must normalize to identical text,
because that normalized string is the name→name join key against NY DOS.
"""

from __future__ import annotations

import pytest

from nyc_property_intel.entity_name import (
    NORMALIZER_VERSION,
    normalize_entity_name,
)


def _norm(s: str, source: str | None = None) -> str:
    return normalize_entity_name(s, source=source).normalized


# ── Equivalence: real same-building pairs must collapse to one key ──────────
@pytest.mark.parametrize(
    "a,b",
    [
        ("NEW 304 LLC", "NEW 304 LLC"),
        ("1695 TOPPING AVE LLC", "1695 TOPPING AVENUE, LLC"),        # AVE↔AVENUE + comma
        ("3723 18TH AVE APTS LLC", "3723 18TH AV APTS LLC"),          # AVE↔AV
        ("Orah Vsimcha LLC", "ORAH V'SIMCHA, LLC"),                   # case + apostrophe + comma
        ("D.D.L.R., LLC", "DDLR LLC"),                                # periods + comma
        ("GRAND ORCHARD CORP", "GRAND ORCHARD CORP."),               # trailing period
        ("FRINI ASSOCIATES, LLC", "FRINI ASSOCIATES LLC"),           # comma; ASSOCIATES is core
        ("East Village RE Holdings LLC", "EAST VILLAGE RE HOLDINGS, LLC"),
        ("24537 OWNERS CORP", "24537 OWNERS CORP C/O ABC REALTY"),   # C/O tail stripped
    ],
)
def test_real_pairs_are_equivalent(a: str, b: str) -> None:
    assert _norm(a) == _norm(b)
    assert _norm(a) != ""


# ── Exact canonical outputs ─────────────────────────────────────────────────
@pytest.mark.parametrize(
    "raw,expected",
    [
        ("D.D.L.R., LLC", "DDLR LLC"),
        ("GRAND ORCHARD CORP.", "GRAND ORCHARD CORP"),
        ("1695 TOPPING AVENUE, LLC", "1695 TOPPING AVENUE LLC"),
        ("FRINI ASSOCIATES, LLC", "FRINI ASSOCIATES LLC"),
        ("F & O REALTY LLC", "F AND O REALTY LLC"),                   # & → AND
        ("The Oceanrock Realty LLC", "OCEANROCK REALTY LLC"),        # leading THE dropped
        ("24537 OWNERS CORP C/O ABC REALTY", "24537 OWNERS CORP"),   # C/O tail
    ],
)
def test_canonical_outputs(raw: str, expected: str) -> None:
    assert _norm(raw) == expected


# ── Suffix classes, and INC/CORP/CO kept DISTINCT ───────────────────────────
@pytest.mark.parametrize(
    "raw,suffix_class",
    [
        ("ACME LLC", "LLC"),
        ("ACME L.L.C.", "LLC"),
        ("ACME LIMITED LIABILITY COMPANY", "LLC"),
        ("ACME PLLC", "PLLC"),
        ("ACME LP", "LP"),
        ("ACME LIMITED PARTNERSHIP", "LP"),
        ("BUSHWICK PROPERTIES MGNT LTD PTRSH", "LP"),   # PLUTO LP abbreviation
        ("ACME LLP", "LLP"),
        ("ACME CORP", "CORP"),
        ("ACME CORPORATION", "CORP"),
        ("ACME INC", "INC"),
        ("ACME INCORPORATED", "INC"),
        ("ACME CO", "CO"),
        ("ACME COMPANY", "CO"),
        ("ACME LTD", "LTD"),
        ("ACME PC", "PC"),
        ("RIVER PARK HDFC", "HDFC"),
        ("RIVER PARK HOUSING DEVELOPMENT FUND CORP", "HDFC"),
        ("TENANTS ASSOCIATION", "ASSN"),
        ("The Smith Family Trust", "TRUST"),
    ],
)
def test_suffix_classes(raw: str, suffix_class: str) -> None:
    assert normalize_entity_name(raw).suffix_class == suffix_class


def test_inc_corp_co_stay_distinct() -> None:
    names = {_norm("ACME INC"), _norm("ACME CORP"), _norm("ACME CO")}
    assert names == {"ACME INC", "ACME CORP", "ACME CO"}
    # ASSOCIATES must not be treated as the ASSN suffix.
    assert normalize_entity_name("FRINI ASSOCIATES LLC").core == "FRINI ASSOCIATES"


# ── Ordinals: numeric, abbreviated, and spelled all converge ────────────────
def test_ordinal_forms_converge() -> None:
    assert _norm("3723 18TH AVE LLC") == _norm("3723 EIGHTEENTH AVENUE LLC")
    assert _norm("3723 18 AVENUE LLC") == _norm("3723 18TH AVE LLC")


# ── Quality flags ───────────────────────────────────────────────────────────
def test_flag_person_last_first_comma() -> None:
    r = normalize_entity_name("PANICCIA, ENRICO", source="pluto")
    assert "PERSON" in r.flags
    assert r.suffix_class is None


def test_flag_trust_estate_condo() -> None:
    assert "TRUST" in normalize_entity_name("THE ENRICO PANICCIA IRREVOCABLE TRUST").flags
    assert "ESTATE" in normalize_entity_name("ESTATE OF JON BIELEN").flags
    assert "CONDO" in normalize_entity_name("THE FRANKLIN AVENUE CONDOMINIUM").flags


def test_flag_care_of_and_leading_the() -> None:
    r = normalize_entity_name("24537 OWNERS CORP C/O ABC REALTY")
    assert "HAD_CARE_OF" in r.flags
    assert "HAD_LEADING_THE" in normalize_entity_name("THE ACME LLC").flags


def test_pluto_abbreviation_flags() -> None:
    assert "ABBREVIATED" in normalize_entity_name(
        "BUSHWICK PROPERTIES MGNT LTD PTRSH", source="pluto"
    ).flags
    # Wedged single-letter space artifact ("S TREET").
    assert "ABBREVIATED" in normalize_entity_name(
        "5537 - 225 WEST 23RD AND 220 WEST 24TH S TREET", source="pluto"
    ).flags
    # Same damage is NOT flagged when the source isn't PLUTO (flags are source-scoped)…
    assert "ABBREVIATED" not in normalize_entity_name("ACME MGNT LLC", source="hpd").flags


def test_placeholders_and_empty() -> None:
    for junk in [None, "", "   ", "UNAVAILABLE OWNER", "n/a"]:
        r = normalize_entity_name(junk)
        assert r.normalized == ""
        assert "EMPTY" in r.flags


def test_source_does_not_change_canonical_text() -> None:
    # The canonical key must be identical regardless of source (ingest vs query).
    for src in ("dos", "hpd", "acris", "pluto", None):
        assert _norm("1695 TOPPING AVENUE, LLC", src) == "1695 TOPPING AVENUE LLC"


def test_normalizer_version_is_int() -> None:
    # Guard: a rule change must be accompanied by a version bump.
    assert isinstance(NORMALIZER_VERSION, int) and NORMALIZER_VERSION >= 1
