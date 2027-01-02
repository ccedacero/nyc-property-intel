"""Property tax tool — assessments, market values, and exemptions.

Returns DOF property valuation data and active tax exemptions (421a, J-51,
STAR, etc.) for a given BBL.
"""

from __future__ import annotations

import logging

import asyncpg
from mcp.server.fastmcp.exceptions import ToolError

from nyc_property_intel.app import mcp
from nyc_property_intel.db import fetch_all, fetch_one
from nyc_property_intel.utils import (
    data_freshness_note,
    exemption_program_name,
    format_currency,
    validate_bbl,
)

logger = logging.getLogger(__name__)

_TAX_CLASS_DESCRIPTIONS: dict[str, str] = {
    "1": "1-3 family residential",
    "2": "Residential (4+ units, co-ops, condos)",
    "2A": "Rental (4-6 units)",
    "2B": "Rental (7-10 units)",
    "2C": "Co-op/condo (2-10 units)",
    "3": "Utility property",
    "4": "Commercial/industrial",
}

# Use the CURRENT-year columns (cur*) so the dollar values match the `year`
# label we return. The py* columns are the PRIOR year's figures (py<col> for
# roll year N == cur<col> for roll year N-1); returning them under the latest
# `year` understated the current assessment by a full roll cycle and
# contradicted lookup_property/analyze_property (which read PLUTO's current
# assesstot). See docs/internal/qa-comprehensive-2026-09-11.md, finding #3.
_SQL_ASSESSMENT = """\
SELECT bbl, year, curtaxclass, fintaxclass,
    curmktland, curmkttot, curactland, curacttot, curactextot, curtxbtot,
    cbnmktland, cbnmkttot, cbnactland, cbnacttot, cbnactextot, cbntxbtot
FROM dof_property_valuation_and_assessments
WHERE bbl = $1 AND curmkttot > 0
ORDER BY year DESC
LIMIT 1;"""

_SQL_EXEMPTIONS = """\
SELECT DISTINCT ON (e.exmpcode)
    e.exmpcode, e.exname, e.curexmptot, e.year,
    c.description AS code_description
FROM dof_exemptions e
LEFT JOIN dof_exemption_classification_codes c
    ON e.exmpcode = c.exemptcode
WHERE e.bbl = $1
ORDER BY e.exmpcode, e.curexmptot DESC NULLS LAST;"""


@mcp.tool()
async def get_tax_info(bbl: str) -> dict:
    """Get property tax assessment, market value, and exemption details.

    Shows assessed and market values (land and total), tax class, taxable
    value, and any active tax exemptions like 421a, J-51, or STAR.
    """
    try:
        validate_bbl(bbl)
    except ValueError as exc:
        raise ToolError(str(exc)) from exc

    result: dict = {"bbl": bbl, "data_sources": []}

    # Assessment
    try:
        assessment = await fetch_one(_SQL_ASSESSMENT, bbl)
        if assessment:
            tax_class = assessment.get("curtaxclass") or assessment.get("fintaxclass")
            tax_class_str = str(tax_class).strip() if tax_class else None
            result["assessment"] = {
                "year": assessment.get("year"),
                "tax_class": tax_class_str,
                "tax_class_description": (
                    _TAX_CLASS_DESCRIPTIONS.get(tax_class_str, "Unknown")
                    if tax_class_str
                    else None
                ),
                "market_value_land": assessment.get("curmktland"),
                "market_value_total": assessment.get("curmkttot"),
                "assessed_value_land": assessment.get("curactland"),
                "assessed_value_total": assessment.get("curacttot"),
                "exempt_value": assessment.get("curactextot"),
                "taxable_value": assessment.get("curtxbtot"),
                "market_value_land_formatted": format_currency(assessment.get("curmktland")),
                "market_value_total_formatted": format_currency(assessment.get("curmkttot")),
                "assessed_value_total_formatted": format_currency(assessment.get("curacttot")),
                "taxable_value_formatted": format_currency(assessment.get("curtxbtot")),
            }
            # Include tentative values if available
            cbn_total = assessment.get("cbnmkttot")
            if cbn_total and cbn_total > 0:
                result["tentative_values"] = {
                    "market_value_land": assessment.get("cbnmktland"),
                    "market_value_total": cbn_total,
                    "assessed_value_total": assessment.get("cbnacttot"),
                    "market_value_total_formatted": format_currency(cbn_total),
                }
        else:
            result["assessment"] = None
            lot = int(bbl[-4:]) if len(bbl) == 10 and bbl.isdigit() else 0
            if lot >= 7501:
                result["assessment_note"] = (
                    "No assessment found for this condo unit BBL. "
                    "NYC DOF assesses condos at the building lot level — "
                    "try the parent building BBL (same block, lot 0001 or similar)."
                )
            else:
                result["assessment_note"] = "No assessment records found for this BBL."
        result["data_sources"].append(data_freshness_note("rpad"))
    except asyncpg.UndefinedTableError:
        result["assessment"] = None
        result["assessment_note"] = (
            "Assessment data table not loaded. "
            "Available after Phase B data ingestion."
        )

    # Exemptions
    # M4 fix: the DOF table stores the OWNER in `exname` (e.g. "ESRT EMPIRE
    # STATE BUILDING, L.L.C.") not the program name. We now expose:
    #   - `code`            : raw DOF exemption code (e.g. 1985)
    #   - `exemption_name`  : program name resolved from a code lookup
    #                         (e.g. "Industrial / Commercial Abatement (ICAP)")
    #   - `recipient`       : the owner string as stored in `exname`
    # The previous `name` key (which actually held the recipient) is removed
    # to force callers to disambiguate. _SQL_EXEMPTIONS already DISTINCTs on
    # exmpcode so duplicates are not an issue here.
    try:
        exemptions = await fetch_all(_SQL_EXEMPTIONS, bbl)
        result["exemptions"] = [
            {
                "code": e.get("exmpcode"),
                "exemption_name": exemption_program_name(e.get("exmpcode")),
                "recipient": (e.get("exname") or e.get("code_description") or "").strip(),
                "exempt_value": e.get("curexmptot"),
                "exempt_value_formatted": format_currency(e.get("curexmptot")),
                "year": e.get("year"),
            }
            for e in exemptions
        ]
        result["has_exemptions"] = len(exemptions) > 0
        result["total_exempt_value"] = sum(
            e.get("curexmptot") or 0 for e in exemptions
        )
        result["total_exempt_value_formatted"] = format_currency(
            result["total_exempt_value"]
        )
        result["data_sources"].append(data_freshness_note("rpad"))
    except asyncpg.UndefinedTableError:
        result["exemptions"] = []
        result["has_exemptions"] = None
        result["exemptions_note"] = (
            "Exemptions data table not loaded. "
            "Available after Phase B data ingestion."
        )

    result["data_as_of"] = "; ".join(dict.fromkeys(result.pop("data_sources")))
    return result
