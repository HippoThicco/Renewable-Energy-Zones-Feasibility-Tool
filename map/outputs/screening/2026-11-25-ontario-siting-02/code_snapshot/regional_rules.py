"""Regional candidate screening, separate from project approval/clearance.

An inventory-coverage gate means the named public source was acquired and
evaluated over the cell. It never asserts that every real-world feature exists
in that source or that a permit, receptor, title or design has been cleared.
"""
from __future__ import annotations

from copy import deepcopy
import numpy as np

from provincial_rules import classify_siting, REASON_BITS, _boolean, _display

REGIONAL_CHECKS = {
    "land_cover": "Required regional land-cover evidence is missing or unclassified here",
    "development_inventory": "Required mapped building and built-up inventories have not been evaluated here",
    "water_inventory": "Required provincial water inventory has not been evaluated here",
    "wetland_inventory": "Required provincial wetland inventory has not been evaluated here",
    "protected_inventory": "Required protected-area and conservation inventories have not been evaluated here",
    "municipal_policy": "The adopted municipal-list screening policy could not be evaluated here",
    "infrastructure_inventory": "Required mapped road, airport and electrical infrastructure inventories have not been evaluated here",
    "agricultural_sensitivity": "Required regional agricultural sensitivity information has not been evaluated here",
}
_NEW_REASONS = [
    ("adopted_unwilling_municipality", "Listed unwilling municipality: excluded for wind under the user's adopted study policy", "no", "study"),
    ("mapped_road_cell", "An actual mapped road intersects this 250 m cell: excluded by the conservative corridor screening rule", "no", "study"),
]
_NEW_REASONS += [("missing_regional_" + key, label, "unknown", "context") for key, label in REGIONAL_CHECKS.items()]
_NEW_REASONS += [
    ("agricultural_cover_context", "Agricultural cover is mapped; current planning designation and any agricultural assessment remain to be checked", "context", "context"),
    ("mapped_urban_partial", "Some urban or building cover occurs in this cell; inspect the remaining footprint before selecting a location", "conditional", "study"),
    ("crown_policy_review", "A Crown policy No/Maybe, missing policy record or unresolved overlay affects this area; commercial-generation policy and land tenure require verification", "conditional", "legal"),
]
REGIONAL_BITS = {**REASON_BITS, **{r[0]: max(REASON_BITS.values()) + i + 1 for i, r in enumerate(_NEW_REASONS)}}
assert max(REGIONAL_BITS.values()) < 64

LOCAL_REVIEW = {
    "agricultural_land_base", "specialty_crops", "protected", "wetlands", "streams",
    "ansi", "natural_heritage", "airports", "reserve", "clean_generation",
    "wind_turbines", "crop_wetland", "property_row_review", "receptor_review",
    "physical_partial", "boundary_edge", "mapped_urban_partial", "crown_policy_review",
}
CONTEXT = {"crown", "crop_woodland", "agricultural_cover_context"}
EXCLUSIONS = {"water", "built_up", "occupied_buildings", "occupied_infrastructure", "mapped_road_cell"}
ALLOWED = LOCAL_REVIEW | CONTEXT | EXCLUSIONS | {"wco_direct_listing"}


def decode_regional_reasons(value):
    return [key for key, bit in REGIONAL_BITS.items() if int(value) & (1 << bit)]


def classify_regional(spec, technology, domain, masks=None, *, coverage=None, provenance=None):
    settings = spec.get("regional_screening", {})
    if settings.get("enabled") is not True or settings.get("green_is_legal_clearance") is not False:
        raise ValueError("Regional screening requires an explicit preliminary-screen specification")
    if settings.get("required_inventory_checks") != list(REGIONAL_CHECKS):
        raise ValueError("Declared regional inventory gates must match the implemented checks")
    domain = np.asarray(domain)
    if domain.dtype.kind != "b" or not domain.ndim:
        raise ValueError("Regional domain must be a boolean array")
    masks, coverage = dict(masks or {}), dict(coverage or {})
    if set(masks) - ALLOWED or set(coverage) - set(REGIONAL_CHECKS):
        raise ValueError("Unknown regional mask or inventory-coverage key")
    provenance = deepcopy(provenance or {})
    # Reuse the existing evidence registry and specification validation while
    # keeping the strict approval-style classifier available for old runs.
    template = classify_siting(spec, technology, np.zeros((1,), bool), provenance=provenance)
    catalog = template["reason_catalog"]
    for key, label, state, basis in _NEW_REASONS:
        bit = REGIONAL_BITS[key]
        evidence_key = key.removeprefix("missing_regional_")
        catalog[key] = {"bit": bit, "mask": str(1 << bit), "label": label,
                        "state": state, "basis": basis, "source_ids": [],
                        "evidence": deepcopy(provenance.get(evidence_key, {}))}
    catalog["built_up"]["label"] = "Mapped dense built-up land or urban-dominated cover intersects this cell; excluded from regional candidates"
    catalog["water"]["label"] = "Mapped water intersects this cell; excluded from onshore/ground-mounted regional candidates"
    catalog["crown"]["state"] = "context"
    catalog["crown"]["label"] = "Crown policy area is mapped; area policy, tenure and authority require site review"
    catalog["crop_woodland"]["state"] = "context"
    catalog["crop_woodland"]["label"] = "Forest cover is mapped; significance, habitat and clearing requirements need site investigation"
    catalog["receptor_review"]["label"] = "Within the 550 m wind review proxy around an available building record; receptor status and actual setbacks are unresolved"
    catalog["receptor_review"]["basis"] = "study"
    catalog["airports"]["label"] = ("Within the 6 km wind aerodrome review proxy; exact aviation restrictions remain to be determined"
                                    if technology == "wind" else "Mapped airport footprint requires occupation and aviation/glare review")
    if technology == "wind":
        catalog["airports"]["basis"] = "study"
    bits = np.zeros(domain.shape, "uint64")
    detail = np.where(domain, 4, 0).astype("uint8")

    def selected(key):
        return _boolean(masks.get(key, False), domain.shape, key) & domain

    def add(key, mask):
        mask = mask & domain
        bits[mask] |= np.uint64(1 << REGIONAL_BITS[key])
        state = catalog[key]["state"]
        if state in {"no", "unknown", "conditional"}:
            detail[mask] = np.minimum(detail[mask], {"no": 1, "unknown": 2, "conditional": 3}[state])

    for key in REGIONAL_CHECKS:
        resolved = _boolean(coverage.get(key, False), domain.shape, "coverage." + key)
        add("missing_regional_" + key, ~resolved)
    for key in LOCAL_REVIEW | CONTEXT | EXCLUSIONS:
        if key == "receptor_review" and technology != "wind":
            continue
        if key == "mapped_road_cell" and settings.get("road_cell_policy", {}).get("enabled") is not True:
            raise ValueError("Road-cell exclusions require the declared conservative study policy")
        add(key, selected(key))
    if technology == "wind":
        adoption = spec["municipalities_policy"].get("adopted_list_exclusion", {})
        evidence = provenance.get("adopted_unwilling_municipality", {})
        if (adoption.get("enabled") is not True or adoption.get("technology") != "wind"
                or not adoption.get("user_instruction") or not adoption.get("source_sha256")
                or evidence.get("source_sha256") != adoption["source_sha256"]):
            raise ValueError("Listed-municipality exclusions need the explicit user study adoption and matching source hash")
        add("adopted_unwilling_municipality", selected("wco_direct_listing"))
    status = _display(detail)
    return {"status": status, "detail_state": detail, "reasons": bits,
            "reason_catalog": catalog, "metadata": {
                "technology": technology, "assessment_level": "regional_preliminary",
                "agricultural_profile": "general_ontario", "scoring_enabled": False,
                "ranking_enabled": False, "green_is_legal_clearance": False,
                "green_meaning": settings["green_meaning"],
                "required_inventory_checks": list(REGIONAL_CHECKS),
                "due_diligence": settings["site_due_diligence"],
                "coverage_interpretation": "Declared public inventories evaluated here, not real-world completeness, consent or approval",
                "specification_version": spec["version"],
                "input_provenance": provenance}}
