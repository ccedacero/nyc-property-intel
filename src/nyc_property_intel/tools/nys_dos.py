"""get_nys_dos_entity — match a property's owner *of record* to its New York
State Department of State (NY DOS) business-entity record.

WHAT THIS DOES AND DOES NOT DO (the legal boundary is load-bearing — see the
``data_note`` this tool returns, and docs/internal/nydos-build-spec-2027-01.md §3–§5):

  * It confirms which *registered business entity* (LLC / corporation /
    partnership) on the NY DOS public registry is the owner of record named on
    a building's tax roll / deed / HPD registration.
  * It does NOT, and cannot, reveal the human owner, member, manager, or
    "beneficial owner" behind an LLC. New York does not collect or publish an
    LLC's members — those names are not in the dataset. The entity record shows
    the filed entity, its status, and where it can be served, nothing more.

Matching is deliberately conservative: a single entity is *asserted* only at
HIGH confidence — an exact normalized-name match to one active entity,
corroborated by two independent public sources (PLUTO / ACRIS / HPD agreeing on
the same DOS id), with a non-generic name. NY State enforces entity-name
distinguishability, so an exact name resolves to a unique active entity by
construction; the stoplist and the inline collision check guard the rest.
Everything weaker is returned as ranked *candidates* the user must verify at
apps.dos.ny.gov — never asserted.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import asyncpg
from mcp.server.fastmcp.exceptions import ToolError

from nyc_property_intel.app import mcp
from nyc_property_intel.db import fetch_all, fetch_one
from nyc_property_intel.entity_name import NormalizedName, normalize_entity_name
from nyc_property_intel.geoclient import resolve_address_to_bbl
from nyc_property_intel.utils import data_freshness_note, validate_bbl

logger = logging.getLogger(__name__)

# Flags that make an owner name ineligible for ANY DOS assertion: an individual,
# a trust, or an estate is not a registered business entity. Matching these to a
# same-named LLC would be a false positive, so they short-circuit to NONE.
_INELIGIBLE_FLAGS = frozenset({"PERSON", "TRUST", "ESTATE", "EMPTY"})

# similarity() floor for the fuzzy (trigram) tier. Only consulted when NO source
# produced an exact match; fuzzy hits are always candidates, never asserted.
_FUZZY_MIN_SIMILARITY = 0.82

# Cap on candidates returned to keep the payload (and the model's prose) bounded.
_MAX_CANDIDATES = 10

_DOS_COLS = """\
dos_id, current_entity_name, entity_type, initial_dos_filing_date, county,
jurisdiction, dos_process_name, dos_process_address_1, dos_process_city,
dos_process_state, dos_process_zip, registered_agent_name"""

_SQL_EXACT = f"""\
SELECT {_DOS_COLS}
FROM nys_dos_entities
WHERE normalized_name = $1
LIMIT {_MAX_CANDIDATES + 1};"""

_SQL_STOPLISTED = """\
SELECT 1 FROM nys_dos_name_stoplist WHERE normalized_core = $1 LIMIT 1;"""

# Trigram candidates. `normalized_name % $1` is index-backed (gin_trgm); the
# explicit similarity floor keeps only strong fuzzy hits. normalized_name is
# already uppercased at load, so $1 must be too (it is — it's a normalized key).
_SQL_FUZZY = f"""\
SELECT {_DOS_COLS}, similarity(normalized_name, $1) AS match_similarity
FROM nys_dos_entities
WHERE normalized_name % $1 AND similarity(normalized_name, $1) >= {_FUZZY_MIN_SIMILARITY}
ORDER BY match_similarity DESC
LIMIT {_MAX_CANDIDATES};"""

# PLUTO profile owner + address (for display / future address corroboration).
_SQL_PLUTO_OWNER = """\
SELECT ownername, address, postcode
FROM mv_property_profile WHERE bbl = $1;"""
_SQL_PLUTO_OWNER_FALLBACK = """\
SELECT ownername, address, postcode
FROM pluto_latest WHERE bbl = $1;"""

# Most-recent ACRIS deed grantee (partytype = 2 = buyer / current owner).
_SQL_ACRIS_GRANTEE = """\
SELECT p.name AS grantee
FROM real_property_legals l
JOIN real_property_master m ON l.documentid = m.documentid
JOIN real_property_parties p ON p.documentid = m.documentid
WHERE l.borough = $1 AND l.block = $2::int AND l.lot = $3::int
  AND m.doctype IN ('DEED', 'DEDL', 'DEDC', 'RPTT', 'CTOR', 'CORRD')
  AND p.partytype = 2
ORDER BY m.docdate DESC NULLS LAST
LIMIT 1;"""

# HPD corporate-owner entity name. Deliberately ONLY type = 'CorporateOwner' —
# the owning entity. 'Agent'.corporationname is the *management company*, not
# the owner, so including it would match the wrong DOS entity.
_SQL_HPD_CORP_OWNER = """\
SELECT DISTINCT c.corporationname
FROM hpd_registrations r
JOIN hpd_contacts c ON c.registrationid = r.registrationid
WHERE r.boroid = $1::smallint AND r.block = $2::int AND r.lot = $3::smallint
  AND c.type = 'CorporateOwner'
  AND c.corporationname IS NOT NULL AND c.corporationname <> ''
ORDER BY c.corporationname;"""


# ── Value types ───────────────────────────────────────────────────────
@dataclass(frozen=True)
class _SourceCandidate:
    """An owner-entity name pulled from one public source, normalized."""

    source: str  # "pluto" | "acris" | "hpd"
    raw_name: str
    norm: NormalizedName


@dataclass(frozen=True)
class _NameMatch:
    """A normalized owner name plus what it matched in the DOS registry.

    This is the unit the pure tiering function :func:`_decide` consumes, so it
    carries everything a decision needs and nothing requiring a DB.
    """

    source: str
    raw_name: str
    norm_name: str
    core: str
    suffix_class: str | None
    stoplisted: bool
    exact_entities: tuple[dict, ...]  # DOS rows whose normalized_name == norm_name
    fuzzy_entities: tuple[dict, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class _Decision:
    confidence: str  # HIGH | MEDIUM_HIGH | MEDIUM | LOW | NONE
    asserted: dict | None  # populated ONLY at HIGH
    candidates: tuple[dict, ...]
    basis: str  # short machine/debug rationale; the model writes user prose


# ── Pure helpers (unit-tested without a DB) ─────────────────────────────
def _summarize(row: dict) -> dict:
    """Project a DOS table row to the compact, user-facing entity summary.

    Never includes a "member"/"owner" field — NY publishes none. Membership in
    the Active Corporations dataset means the entity is active, so status is a
    constant, not a column.
    """
    addr_bits = [
        row.get("dos_process_address_1"),
        ", ".join(
            b for b in (row.get("dos_process_city"), row.get("dos_process_state"),
                        row.get("dos_process_zip")) if b
        ) or None,
    ]
    process_address = " · ".join(b for b in addr_bits if b) or None
    summary = {
        "dos_id": row.get("dos_id"),
        "entity_name": row.get("current_entity_name"),
        "entity_type": row.get("entity_type"),
        "status": "Active",  # dataset = "Active Corporations"
        "initial_filing_date": row.get("initial_dos_filing_date"),
        "county": row.get("county"),
        "jurisdiction": row.get("jurisdiction"),
        "process_agent_name": row.get("dos_process_name"),
        "process_address": process_address,
        "registered_agent_name": row.get("registered_agent_name") or None,
    }
    if "match_similarity" in row and row["match_similarity"] is not None:
        summary["match_similarity"] = round(float(row["match_similarity"]), 3)
    return summary


def _dedupe_by_dos_id(rows: list[dict]) -> list[dict]:
    seen: set = set()
    out: list[dict] = []
    for r in rows:
        did = r.get("dos_id")
        if did in seen:
            continue
        seen.add(did)
        out.append(r)
    return out


def _decide(matches: list[_NameMatch]) -> _Decision:
    """Turn per-source match results into a single tiered decision. PURE.

    Tiers (only HIGH asserts a single entity):
      HIGH        one entity, exact-matched, corroborated by >= 2 distinct
                  sources, not stoplisted, no competing entity.
      MEDIUM_HIGH one entity, exact, single source, distinctive (not
                  stoplisted) -> "likely, verify" (candidate, NOT asserted).
      MEDIUM      fuzzy-only hits, OR an exact match whose name is stoplisted
                  -> ranked candidates.
      LOW         exact match is ambiguous: a single name collided to >1
                  entity, or different sources matched different entities.
      NONE        no eligible owner names, or nothing matched at all.
    """
    if not matches:
        return _Decision("NONE", None, (), "no eligible owner-entity names")

    exact = [m for m in matches if m.exact_entities]

    # ── No exact match anywhere → fuzzy candidates or NONE ──────────────
    if not exact:
        fuzzy_rows: list[dict] = []
        for m in matches:
            fuzzy_rows.extend(m.fuzzy_entities)
        fuzzy_rows = _dedupe_by_dos_id(fuzzy_rows)
        fuzzy_rows.sort(key=lambda r: r.get("match_similarity") or 0, reverse=True)
        if fuzzy_rows:
            return _Decision(
                "MEDIUM", None, tuple(_summarize(r) for r in fuzzy_rows[:_MAX_CANDIDATES]),
                "fuzzy (trigram) candidates only; no exact name match",
            )
        return _Decision("NONE", None, (), "owner names found but matched no DOS entity")

    # ── There is at least one exact match. Index entities by dos_id. ────
    # For each matched entity, which sources hit it, and was the matching
    # name generic (stoplisted)?
    by_dos: dict = {}  # dos_id -> {"row": dict, "sources": set, "stoplisted": bool}
    name_collision = False  # a single source name matched >1 entity
    for m in exact:
        if len(m.exact_entities) > 1:
            name_collision = True
        for row in m.exact_entities:
            did = row.get("dos_id")
            slot = by_dos.setdefault(did, {"row": row, "sources": set(), "stoplisted": False})
            slot["sources"].add(m.source)
            # A dos_id is "stoplisted" if ANY source matched it via a generic core.
            slot["stoplisted"] = slot["stoplisted"] or m.stoplisted

    distinct_ids = list(by_dos)

    # Ambiguous: one name hit many entities, or sources disagree on the entity.
    if name_collision or len(distinct_ids) > 1:
        cands = _dedupe_by_dos_id([by_dos[d]["row"] for d in distinct_ids])
        return _Decision(
            "LOW", None, tuple(_summarize(r) for r in cands[:_MAX_CANDIDATES]),
            f"exact match is ambiguous ({len(distinct_ids)} entities / "
            f"collision={name_collision})",
        )

    # Exactly one entity matched (the common NY-uniqueness case).
    did = distinct_ids[0]
    slot = by_dos[did]
    entity = _summarize(slot["row"])
    n_sources = len(slot["sources"])

    if slot["stoplisted"]:
        # Name is too generic to assert even though it resolved to one entity.
        return _Decision(
            "MEDIUM", None, (entity,),
            "single exact match but the name is generic (stoplisted)",
        )
    if n_sources >= 2:
        return _Decision(
            "HIGH", entity, (entity,),
            f"exact match to one entity, corroborated by {n_sources} sources",
        )
    return _Decision(
        "MEDIUM_HIGH", None, (entity,),
        "single exact match, one source, distinctive — likely, unconfirmed",
    )


def _data_note(decision: _Decision, names_checked: list[str]) -> str:
    """Load-bearing, model-facing note encoding the legal boundary.

    The frontend renders only a spinner; the MODEL turns this into user prose.
    Every branch keeps the same hard line: we identify the entity OF RECORD,
    never the human/beneficial owner, and anything short of HIGH is unverified.
    """
    boundary = (
        "Source: NY DOS public business-entity records (NY Open Data n9v6-gdp6, "
        "~4.3M active entities, refreshed monthly), matched to this building by "
        "owner name — not by a DOS-to-building key. NY State does not publish the "
        "members or managers of an LLC, so this does NOT identify the person or "
        "'beneficial owner' behind the entity — only the registered entity of "
        "record. A registered agent or filed officer may be an attorney or service "
        "agent, not the owner. Confirm any entity directly on the NY DOS public "
        "registry at apps.dos.ny.gov."
    )
    c = decision.confidence
    if c == "HIGH":
        e = decision.asserted or {}
        return (
            f"The owner of record matches a single active NY State business "
            f"entity, corroborated across independent public records: "
            f"{e.get('entity_name')} (DOS ID {e.get('dos_id')}), a "
            f"{e.get('entity_type') or 'registered entity'} filed "
            f"{e.get('initial_filing_date')} in {e.get('county') or 'NY'}. "
            f"{boundary}"
        )
    if c == "MEDIUM_HIGH":
        return (
            "One public record names an owner entity that exactly matches a "
            "single NY State entity record, but it is not corroborated by a "
            "second source. Treat it as a likely match to verify, not a "
            f"confirmed one. {boundary}"
        )
    if c == "MEDIUM":
        return (
            "The owner name(s) on record did not produce a confident single "
            "match — the close NY State entity records are listed as candidates "
            f"to check, not a confirmed entity. {boundary}"
        )
    if c == "LOW":
        return (
            "The owner name(s) on record matched more than one NY State entity, "
            "so no single entity can be asserted. All candidates are listed; "
            f"the correct one must be confirmed. {boundary}"
        )
    # NONE
    checked = ", ".join(f'"{n}"' for n in names_checked) if names_checked else "the owner name"
    return (
        f"No NY State business-entity match for {checked}. The owner of record "
        "may be an individual, trust, or estate (not a registered business "
        "entity), or the registry has no matching active entity. NY DOS covers "
        f"registered LLCs, corporations, and partnerships only. {boundary}"
    )


# ── DB I/O ──────────────────────────────────────────────────────────────
async def _gather_owner_names(bbl: str, bbl_parts: tuple[int, int, int]) -> list[_SourceCandidate]:
    """Collect owner-entity names from PLUTO, ACRIS, and HPD for this BBL.

    Each source is best-effort: a missing table or error drops that source
    rather than failing the whole lookup.
    """
    borough, block, lot = bbl_parts
    out: list[_SourceCandidate] = []

    def _add(source: str, raw: str | None) -> None:
        if not raw or not str(raw).strip():
            return
        out.append(_SourceCandidate(source, str(raw).strip(),
                                    normalize_entity_name(raw, source=source)))

    # PLUTO owner
    try:
        row = await fetch_one(_SQL_PLUTO_OWNER, bbl)
        if row is None:
            row = await fetch_one(_SQL_PLUTO_OWNER_FALLBACK, bbl)
        if row:
            _add("pluto", row.get("ownername"))
    except asyncpg.UndefinedTableError:
        pass
    except ToolError:
        pass

    # ACRIS deed grantee
    try:
        row = await fetch_one(_SQL_ACRIS_GRANTEE, borough, block, lot)
        if row:
            _add("acris", row.get("grantee"))
    except asyncpg.UndefinedTableError:
        pass
    except ToolError:
        pass

    # HPD corporate owner(s)
    try:
        rows = await fetch_all(_SQL_HPD_CORP_OWNER, borough, block, lot)
        for r in rows:
            _add("hpd", r.get("corporationname"))
    except asyncpg.UndefinedTableError:
        pass
    except ToolError:
        pass

    return out


async def _match_name(cand: _SourceCandidate, *, do_fuzzy: bool) -> _NameMatch:
    """Run the exact + stoplist (and, if asked, fuzzy) probes for one name."""
    norm = cand.norm
    exact_rows = await fetch_all(_SQL_EXACT, norm.normalized)
    stoplisted = False
    if norm.core:
        stoplisted = bool(await fetch_one(_SQL_STOPLISTED, norm.core))
    fuzzy_rows: list[dict] = []
    if do_fuzzy and not exact_rows:
        try:
            fuzzy_rows = await fetch_all(_SQL_FUZZY, norm.normalized)
        except asyncpg.UndefinedTableError:
            raise
        except ToolError:
            fuzzy_rows = []
    return _NameMatch(
        source=cand.source,
        raw_name=cand.raw_name,
        norm_name=norm.normalized,
        core=norm.core,
        suffix_class=norm.suffix_class,
        stoplisted=stoplisted,
        exact_entities=tuple(exact_rows),
        fuzzy_entities=tuple(fuzzy_rows),
    )


# ── The tool ──────────────────────────────────────────────────────────
@mcp.tool()
async def get_nys_dos_entity(address: str | None = None, bbl: str | None = None) -> dict:
    """Identify the NY State business entity that owns a NYC property.

    Given a building (by address OR bbl), this finds the owner of record on
    the tax roll, deed, and HPD registration, and matches it to the New York
    Department of State (NY DOS) business-entity registry — returning the
    registered LLC / corporation / partnership of record, its DOS ID, entity
    type, filing date, county, registered agent, and service-of-process
    address. Use it to confirm exactly which legal entity holds a building and
    where it can be served.

    IMPORTANT, and you must convey this to the user: this identifies the
    registered ENTITY of record only. New York does not publish the members or
    managers of an LLC, so this does NOT reveal the human or "beneficial" owner
    behind an entity. A single entity is asserted only when the match is
    high-confidence and corroborated; otherwise you are given candidates to
    verify at apps.dos.ny.gov. Present the returned `data_note` faithfully.

    Provide exactly one of `address` or `bbl`.
    """
    # Resolve input → BBL.
    if (address is None) == (bbl is None):
        raise ToolError("Provide exactly one of 'address' or 'bbl'.")
    if address is not None:
        resolved = await resolve_address_to_bbl(address)
        if not resolved or not resolved.get("bbl"):
            raise ToolError(f"Could not resolve address to a NYC BBL: {address!r}")
        bbl = resolved["bbl"]
    try:
        b, bl, lt = validate_bbl(bbl)
        bbl_parts = (int(b), int(bl), int(lt))
    except ValueError as exc:
        raise ToolError(str(exc)) from exc

    base = {"bbl": bbl, "data_as_of": data_freshness_note("nys_dos_entities")}

    # Gather owner names, then keep only entity-shaped ones.
    try:
        candidates = await _gather_owner_names(bbl, bbl_parts)
    except asyncpg.UndefinedTableError:
        candidates = []

    eligible = [
        c for c in candidates
        if not (c.norm.flags & _INELIGIBLE_FLAGS) and c.norm.normalized
    ]
    names_checked = sorted({c.raw_name for c in candidates})

    if not eligible:
        decision = _Decision("NONE", None, (), "no entity-shaped owner names on record")
        return {
            **base,
            "match_confidence": "NONE",
            "asserted_entity": None,
            "candidate_entities": [],
            "owner_names_on_record": names_checked,
            "match_basis": decision.basis,
            "data_note": _data_note(decision, names_checked),
        }

    # Probe each eligible name. If the DOS table itself is missing, degrade.
    try:
        matches = [await _match_name(c, do_fuzzy=True) for c in eligible]
    except asyncpg.UndefinedTableError:
        return {
            **base,
            "match_confidence": "NONE",
            "asserted_entity": None,
            "candidate_entities": [],
            "owner_names_on_record": names_checked,
            "note": "NY DOS entity registry not loaded yet.",
            "data_note": (
                "The NY State business-entity registry is not available in this "
                "environment yet, so no entity match can be made."
            ),
        }

    decision = _decide(matches)
    return {
        **base,
        "match_confidence": decision.confidence,
        "asserted_entity": decision.asserted,
        "candidate_entities": [dict(c) for c in decision.candidates],
        "owner_names_on_record": names_checked,
        "owner_names_matched": sorted(
            {m.raw_name for m in matches if m.exact_entities or m.fuzzy_entities}
        ),
        "match_basis": decision.basis,
        "data_note": _data_note(decision, names_checked),
    }
