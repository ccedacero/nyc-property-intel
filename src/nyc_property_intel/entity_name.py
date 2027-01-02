"""Entity-name normalizer shared by NY DOS ingestion and the owner→entity matcher.

Pure, deterministic, no DB/IO. Imported by BOTH the DOS loader (``source="dos"``)
and the query-time matcher (``source="hpd" | "acris" | "pluto"``) so the two
sides can never drift: the canonical text (``normalized`` / ``core``) is
source-independent — ``source`` only sets quality *flags*.

The join this feeds is name→name: a building's registered owner name (HPD
``corporationname`` / ACRIS grantee) matched against NY DOS
``current_entity_name``. Because DOS does not publish an address/BBL key, the
normalized name IS the join key, so both sides must normalize identically.

If you change ANY rule below, bump ``NORMALIZER_VERSION``. The DOS table stores
the version at load time and the matcher asserts it; a version change means the
table must be re-normalized and the stoplist re-derived. See
``docs/internal/nydos-build-spec-2027-01.md`` for the full spec and the prod-verified
example pairs these rules are built from.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

__all__ = ["NORMALIZER_VERSION", "NormalizedName", "normalize_entity_name"]

NORMALIZER_VERSION = 1

# PLUTO owner placeholders — kept in sync with lookup.py::_PLUTO_OWNER_PLACEHOLDERS.
_PLACEHOLDERS: frozenset[str] = frozenset(
    {"UNAVAILABLE OWNER", "OWNER UNAVAILABLE", "NOT AVAILABLE", "N/A", "NA"}
)

# Care-of / attention tails — everything from the first marker on is dropped.
_CARE_OF_RE = re.compile(r"\s(?:C\s*[/\\]\s*O\b|%|ATTN\b|ATT\s*:|ATTENTION\b)")

# "LAST, FIRST" personal-name pattern (checked before punctuation is stripped).
_LAST_FIRST_RE = re.compile(r"^[A-Z][A-Z .\-]*,\s*[A-Z]")

# Street-type abbreviations → full word (superset of geoclient._STREET_SUFFIXES).
_STREET_TYPES: dict[str, str] = {
    "ST": "STREET", "AVE": "AVENUE", "AV": "AVENUE", "BLVD": "BOULEVARD",
    "RD": "ROAD", "DR": "DRIVE", "PL": "PLACE", "LN": "LANE", "CT": "COURT",
    "PKWY": "PARKWAY", "EXPY": "EXPRESSWAY", "HWY": "HIGHWAY", "TER": "TERRACE",
    "TERR": "TERRACE", "PLZ": "PLAZA", "SQ": "SQUARE",
}

# Directionals → full word (standalone single-letter token only).
_DIRECTIONALS: dict[str, str] = {
    "N": "NORTH", "S": "SOUTH", "E": "EAST", "W": "WEST",
}

# Spelled small ordinals → bare integer (so 18TH ≡ 18 ≡ EIGHTEENTH).
_SPELLED_ORDINALS: dict[str, str] = {
    "FIRST": "1", "SECOND": "2", "THIRD": "3", "FOURTH": "4", "FIFTH": "5",
    "SIXTH": "6", "SEVENTH": "7", "EIGHTH": "8", "NINTH": "9", "TENTH": "10",
    "ELEVENTH": "11", "TWELFTH": "12", "THIRTEENTH": "13", "FOURTEENTH": "14",
    "FIFTEENTH": "15", "SIXTEENTH": "16", "SEVENTEENTH": "17", "EIGHTEENTH": "18",
    "NINETEENTH": "19", "TWENTIETH": "20",
}

_ORDINAL_DIGIT_RE = re.compile(r"^(\d+)(ST|ND|RD|TH)$")

# Entity-suffix families → single canonical class token. Conservative: legally
# distinct forms (INC / CORP / CO) stay distinct — merging them manufactures
# false positives. Matched as the trailing token(s); longest match wins.
_SUFFIX_FAMILIES: list[tuple[tuple[str, ...], str]] = [
    (("PROFESSIONAL", "LIMITED", "LIABILITY", "COMPANY"), "PLLC"),
    (("HOUSING", "DEVELOPMENT", "FUND", "CORPORATION"), "HDFC"),
    (("HOUSING", "DEVELOPMENT", "FUND", "CORP"), "HDFC"),
    (("LIMITED", "LIABILITY", "COMPANY"), "LLC"),
    (("LTD", "LIABILITY", "COMPANY"), "LLC"),
    (("PROFESSIONAL", "CORPORATION"), "PC"),
    (("LIMITED", "PARTNERSHIP"), "LP"),
    (("LTD", "PARTNERSHIP"), "LP"),
    (("LTD", "PTRSH"), "LP"),
    (("NOT", "FOR", "PROFIT"), "NFP"),
    (("LIABILITY", "COMPANY"), "LLC"),
    (("L", "L", "C"), "LLC"),
    (("L", "P"), "LP"),
    (("LLC",), "LLC"),
    (("PLLC",), "PLLC"),
    (("LP",), "LP"),
    (("LLP",), "LLP"),
    (("LLLP",), "LLP"),
    (("CORP",), "CORP"),
    (("CORPORATION",), "CORP"),
    (("CORPORATIONS",), "CORP"),
    (("INC",), "INC"),
    (("INCORPORATED",), "INC"),
    (("CO",), "CO"),
    (("COMPANY",), "CO"),
    (("LTD",), "LTD"),
    (("LIMITED",), "LTD"),
    (("PC",), "PC"),
    (("HDFC",), "HDFC"),
    (("ASSN",), "ASSN"),
    (("ASSOC",), "ASSN"),
    (("ASSOCIATION",), "ASSN"),
    (("NFP",), "NFP"),
    (("TRUST",), "TRUST"),
]
# Longest trailing match first.
_SUFFIX_FAMILIES.sort(key=lambda item: len(item[0]), reverse=True)

# Known PLUTO abbreviation tokens (mark a PLUTO string as damaged/corroboration-only).
_PLUTO_ABBREVS: frozenset[str] = frozenset(
    {"MGNT", "MGMT", "MGT", "PTRSH", "APT", "APTS", "PROP", "PROPS", "REALT",
     "BLDG", "MTG"}
)


@dataclass(frozen=True)
class NormalizedName:
    """Result of :func:`normalize_entity_name`.

    ``normalized`` is the join key (core + canonical suffix token). ``core`` is
    the name minus the trailing entity-suffix. ``flags`` carry quality signals
    that the matcher uses to bar weak/ineligible names from a HIGH assert; they
    never change ``normalized`` / ``core``.
    """

    normalized: str
    core: str
    suffix_class: str | None
    tokens: frozenset[str]
    flags: frozenset[str]


def _canon_token(token: str) -> str:
    """Canonicalize a single token: street type, directional, or ordinal."""
    if token in _STREET_TYPES:
        return _STREET_TYPES[token]
    if token in _DIRECTIONALS:
        return _DIRECTIONALS[token]
    m = _ORDINAL_DIGIT_RE.match(token)
    if m:
        return m.group(1)
    if token in _SPELLED_ORDINALS:
        return _SPELLED_ORDINALS[token]
    return token


def _strip_suffix(tokens: list[str]) -> tuple[list[str], str | None]:
    """Remove the longest trailing entity-suffix; return (core_tokens, class)."""
    for members, canonical in _SUFFIX_FAMILIES:
        n = len(members)
        if len(tokens) >= n and tuple(tokens[-n:]) == members:
            return tokens[:-n], canonical
    return tokens, None


def _pluto_is_abbreviated(tokens: list[str]) -> bool:
    """True if a PLUTO token list shows abbreviation/space-artifact damage."""
    if any(t in _PLUTO_ABBREVS for t in tokens):
        return True
    # A single-letter token wedged between two others (e.g. "S TREET", "BA RBARA").
    return any(
        len(tokens[i]) == 1 and tokens[i].isalpha()
        for i in range(1, len(tokens) - 1)
    )


def normalize_entity_name(s: str | None, *, source: str | None = None) -> NormalizedName:
    """Normalize a business-entity name to a canonical, matchable form.

    ``source`` (``"hpd" | "acris" | "pluto" | "dos" | None``) only affects
    quality *flags* (PLUTO artifact detection); it never changes the canonical
    ``normalized`` / ``core`` text, so ingestion and query produce identical keys
    for the same name.
    """
    flags: set[str] = set()

    if s is None:
        return NormalizedName("", "", None, frozenset(), frozenset({"EMPTY"}))

    # 1. Null / placeholder guard.
    probe = re.sub(r"\s+", " ", s).strip().upper()
    if not probe or probe in _PLACEHOLDERS:
        return NormalizedName("", "", None, frozenset(), frozenset({"EMPTY"}))

    # 2. Unicode fold (drop combining marks; keep ASCII letters).
    text = unicodedata.normalize("NFKD", s)
    text = "".join(c for c in text if not unicodedata.combining(c))

    # 3. Uppercase (mandatory — HPD source is mixed case).
    text = text.upper()

    # 4. Strip care-of / attention tail.
    m = _CARE_OF_RE.search(text)
    if m:
        text = text[: m.start()]
        flags.add("HAD_CARE_OF")

    # Capture the "LAST, FIRST" person pattern before punctuation is removed.
    had_last_first_comma = bool(_LAST_FIRST_RE.match(text)) and not any(
        ch.isdigit() for ch in text
    )

    # 5. Ampersand → word.
    text = text.replace("&", " AND ")

    # 6. Delete intra-token punctuation (periods, apostrophes) with no space.
    text = text.replace(".", "").replace("'", "").replace("’", "")

    # 7. Remaining punctuation → space.
    text = re.sub(r"[^A-Z0-9 ]+", " ", text)

    # 8. Collapse whitespace.
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return NormalizedName("", "", None, frozenset(), frozenset(flags | {"EMPTY"}))

    tokens = text.split(" ")

    # 9. Strip a single leading "THE".
    if len(tokens) > 1 and tokens[0] == "THE":
        tokens = tokens[1:]
        flags.add("HAD_LEADING_THE")

    # PLUTO damage flags — computed on pre-canonicalization tokens (before a
    # wedged "S" gets expanded to a directional).
    if source == "pluto":
        if _pluto_is_abbreviated(tokens):
            flags.add("ABBREVIATED")
        if len(s) >= 48:
            flags.add("TRUNCATED")

    # 10. Per-token canonicalization (street types, directionals, ordinals).
    tokens = [_canon_token(t) for t in tokens]

    # 11. Entity-suffix canonicalization (last).
    core_tokens, suffix_class = _strip_suffix(tokens)
    core = " ".join(core_tokens)
    if suffix_class is None:
        normalized = core
    elif core:
        normalized = f"{core} {suffix_class}"
    else:
        normalized = suffix_class

    # 12. Quality flags.
    if had_last_first_comma and suffix_class is None:
        flags.add("PERSON")
    if suffix_class == "TRUST" or "TRUST" in core_tokens:
        flags.add("TRUST")
    if "ESTATE" in core_tokens:
        flags.add("ESTATE")
    if "CONDOMINIUM" in core_tokens:
        flags.add("CONDO")

    return NormalizedName(
        normalized=normalized,
        core=core,
        suffix_class=suffix_class,
        tokens=frozenset(core_tokens),
        flags=frozenset(flags),
    )
