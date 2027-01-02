"""Unit tests for the NY DOS matcher's pure tiering core (no DB).

These pin the confidence-tier decision logic and the load-bearing legal
boundary in the model-facing ``data_note``. The precision of the match against
REAL data is a separate, integration-level gate (test_nydos_matching.py +
scripts/eval_nydos_match.py); here we prove the decision function does exactly
what each tier promises given synthetic match results.
"""

from __future__ import annotations

import pytest

from nyc_property_intel.tools.nys_dos import (
    _data_note,
    _decide,
    _NameMatch,
    _summarize,
)


def _entity(dos_id: str, name: str = "ACME HOLDINGS LLC", **over) -> dict:
    row = {
        "dos_id": dos_id,
        "current_entity_name": name,
        "entity_type": "DOMESTIC LIMITED LIABILITY COMPANY",
        "initial_dos_filing_date": "2015-06-01",
        "county": "NEW YORK",
        "jurisdiction": "NEW YORK",
        "dos_process_name": "THE LLC",
        "dos_process_address_1": "123 MAIN ST",
        "dos_process_city": "NEW YORK",
        "dos_process_state": "NY",
        "dos_process_zip": "10001",
        "registered_agent_name": None,
    }
    row.update(over)
    return row


def _match(source: str, norm_name: str, *, exact=(), fuzzy=(), stoplisted=False,
           core=None, suffix="LLC") -> _NameMatch:
    return _NameMatch(
        source=source,
        raw_name=norm_name,
        norm_name=norm_name,
        core=core if core is not None else norm_name.rsplit(" ", 1)[0],
        suffix_class=suffix,
        stoplisted=stoplisted,
        exact_entities=tuple(exact),
        fuzzy_entities=tuple(fuzzy),
    )


# ── Tier decisions ──────────────────────────────────────────────────────
def test_high_requires_two_sources_agreeing_on_one_entity():
    e = _entity("4424185")
    d = _decide([
        _match("pluto", "ACME HOLDINGS LLC", exact=[e]),
        _match("acris", "ACME HOLDINGS LLC", exact=[e]),
    ])
    assert d.confidence == "HIGH"
    assert d.asserted is not None
    assert d.asserted["dos_id"] == "4424185"
    assert d.candidates and d.candidates[0]["dos_id"] == "4424185"


def test_single_source_exact_is_medium_high_not_asserted():
    e = _entity("4424185")
    d = _decide([_match("pluto", "ACME HOLDINGS LLC", exact=[e])])
    assert d.confidence == "MEDIUM_HIGH"
    assert d.asserted is None          # never assert on one source
    assert len(d.candidates) == 1


def test_two_matches_same_source_do_not_corroborate():
    # Same source twice (e.g. PLUTO + a duplicate) is still ONE source.
    e = _entity("4424185")
    d = _decide([
        _match("pluto", "ACME HOLDINGS LLC", exact=[e]),
        _match("pluto", "ACME HOLDINGS LLC", exact=[e]),
    ])
    assert d.confidence == "MEDIUM_HIGH"
    assert d.asserted is None


def test_stoplisted_single_exact_drops_to_medium():
    e = _entity("100", name="WEST LLC")
    d = _decide([
        _match("pluto", "WEST LLC", exact=[e], stoplisted=True, core="WEST"),
        _match("acris", "WEST LLC", exact=[e], stoplisted=True, core="WEST"),
    ])
    # Even with two sources, a generic/stoplisted core is never asserted.
    assert d.confidence == "MEDIUM"
    assert d.asserted is None
    assert len(d.candidates) == 1


def test_name_collision_is_low():
    # One name resolves to two different entities.
    d = _decide([
        _match("pluto", "ACME LLC", exact=[_entity("1"), _entity("2")]),
    ])
    assert d.confidence == "LOW"
    assert d.asserted is None
    assert {c["dos_id"] for c in d.candidates} == {"1", "2"}


def test_sources_disagree_is_low():
    d = _decide([
        _match("pluto", "ACME HOLDINGS LLC", exact=[_entity("1")]),
        _match("acris", "BETA PARTNERS LLC", exact=[_entity("2")]),
    ])
    assert d.confidence == "LOW"
    assert d.asserted is None
    assert len(d.candidates) == 2


def test_fuzzy_only_is_medium_candidates():
    f = _entity("9", name="ACME HOLDING LLC")
    f["match_similarity"] = 0.88
    d = _decide([_match("pluto", "ACME HOLDINGS LLC", fuzzy=[f])])
    assert d.confidence == "MEDIUM"
    assert d.asserted is None
    assert d.candidates[0]["dos_id"] == "9"
    assert d.candidates[0]["match_similarity"] == 0.88


def test_no_matches_at_all_is_none():
    d = _decide([_match("pluto", "ACME HOLDINGS LLC")])
    assert d.confidence == "NONE"
    assert d.asserted is None
    assert d.candidates == ()


def test_empty_matches_is_none():
    d = _decide([])
    assert d.confidence == "NONE"


def test_candidates_capped_at_ten():
    many = [_entity(str(i)) for i in range(25)]
    d = _decide([_match("pluto", "ACME LLC", exact=many)])
    assert d.confidence == "LOW"
    assert len(d.candidates) == 10


def test_exact_match_preferred_over_fuzzy():
    # An exact match on one source outranks fuzzy noise on another.
    e = _entity("4424185")
    f = _entity("999", name="ACME HOLDING LLC")
    f["match_similarity"] = 0.9
    d = _decide([
        _match("pluto", "ACME HOLDINGS LLC", exact=[e]),
        _match("acris", "ACME HOLDINGS LLC", exact=[e]),
        _match("hpd", "ACME HOLDING LLC", fuzzy=[f]),
    ])
    assert d.confidence == "HIGH"
    assert d.asserted["dos_id"] == "4424185"


# ── _summarize shape + the no-owner-field guarantee ──────────────────────
def test_summarize_never_exposes_a_member_or_owner_field():
    s = _summarize(_entity("4424185"))
    # No field may imply a human/member/beneficial owner — NY publishes none.
    for key in s:
        assert "member" not in key.lower()
        assert "owner" not in key.lower()
        assert "beneficial" not in key.lower()
    assert s["status"] == "Active"
    assert s["entity_name"] == "ACME HOLDINGS LLC"
    assert s["process_address"] == "123 MAIN ST · NEW YORK, NY, 10001"


def test_summarize_includes_similarity_only_when_present():
    assert "match_similarity" not in _summarize(_entity("1"))
    row = _entity("1")
    row["match_similarity"] = 0.911
    assert _summarize(row)["match_similarity"] == 0.911


# ── data_note legal-boundary guarantees (every tier) ─────────────────────
@pytest.mark.parametrize("conf", ["HIGH", "MEDIUM_HIGH", "MEDIUM", "LOW", "NONE"])
def test_data_note_holds_the_legal_boundary(conf):
    e = _summarize(_entity("4424185"))
    d = _decide(
        [_match("pluto", "ACME HOLDINGS LLC", exact=[_entity("4424185")]),
         _match("acris", "ACME HOLDINGS LLC", exact=[_entity("4424185")])]
    ) if conf == "HIGH" else None
    # Build a decision of the requested tier directly for the note test.
    from nyc_property_intel.tools.nys_dos import _Decision
    decision = d if conf == "HIGH" else _Decision(
        conf, e if conf == "HIGH" else None,
        (e,) if conf in ("MEDIUM_HIGH", "MEDIUM", "LOW") else (), "test",
    )
    note = _data_note(decision, ["ACME HOLDINGS LLC"])

    # Always points the user at the authoritative source.
    assert "apps.dos.ny.gov" in note
    # Never makes the forbidden positive claim.
    low = note.lower()
    for forbidden in ("unmask", "real owner", "true owner", "who really owns",
                      "the person behind", "actual owner"):
        assert forbidden not in low
    # Whenever "beneficial" appears it is a negation, not a claim.
    if "beneficial" in low:
        assert "does not identify" in low or "not identify" in low


def test_high_note_names_the_entity_and_disclaims_human_owner():
    d = _decide([
        _match("pluto", "ACME HOLDINGS LLC", exact=[_entity("4424185")]),
        _match("acris", "ACME HOLDINGS LLC", exact=[_entity("4424185")]),
    ])
    note = _data_note(d, ["ACME HOLDINGS LLC"])
    assert "ACME HOLDINGS LLC" in note
    assert "4424185" in note
    assert "does NOT identify" in note or "does not identify" in note.lower()
