"""Pure, block-safe implementation of the public Ontario siting matrix.

Inputs are admitted boolean rule predicates and *resolved-check* coverage, not scores or
download extents. A true coverage cell means the named applicable check has
actually been resolved (including evidenced non-applicability). Omitted checks
remain unknown. Call separately for each technology and raster block.

Display codes: 0 outside, 1 excluded, 2 uncertain, 3 passes mapped checks.
Detail codes: 0 outside, 1 excluded, 2 unknown, 3 conditional, 4 passes.
The single uint64 reason raster retains every applicable reason, including
unknowns underneath exclusions. General siting and the optional, agricultural
LT2 overlay remain separately available. Nothing here estimates buildability.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date
import hashlib
import json
from typing import Any, Mapping

import numpy as np

OUTSIDE, EXCLUDED, UNCERTAIN, POTENTIAL = 0, 1, 2, 3
DETAIL_OUTSIDE, DETAIL_EXCLUDED, DETAIL_UNKNOWN, DETAIL_CONDITIONAL, DETAIL_PASS = range(5)

# These checks describe evidence, not an obligation to download every display
# layer. In particular, resources, road distance and grid access are absent.
REQUIRED_CHECKS = {
    "current_agricultural_designations": "Current agricultural designation or evidenced non-applicability is unresolved",
    "planning_rules": "Applicable planning rules and their spatial scope are unresolved",
    "municipal_positions": "Technology-specific municipal study no-go evidence or jurisdiction is unresolved",
    "physical_cover": "Required water, built-up and occupied-building coverage is incomplete",
    "protected_wetland_classification": "Applicable protected-area and wetland classification is unresolved",
    "ecology_hazards": "Required natural-feature, species, heritage or flood/hazard checks are unresolved",
    "receptors": "Applicable receptor and project-specific requirements are unresolved",
    "property_row": "Required property, road/rail right-of-way and component geometry is unresolved",
    "aviation": "Applicable aviation restrictions and project dimensions are unresolved",
    "occupied_infrastructure": "Required existing infrastructure occupation/clearance checks are unresolved",
    "land_jurisdiction": "Applicable land authority and policy jurisdiction are unresolved",
}
LT2_REQUIRED_CHECKS = {
    "lt2_project_site": "The selected LT2 Project Site/Property geometry has not been established",
    "lt2_designation_date": "Designation evidence at the selected LT2 reference date is unresolved",
}
CONTEXT_KEYS = frozenset({
    "wind", "solar", "slope", "soil_cli", "roads", "hydro_lines", "hydro_sites",
    "wind_speed", "solar_ghi", "road_distance", "grid_distance", "grid_capacity",
    "generation", "access_cost", "resource_score", "score", "weights",
})

# id, explanation, state, basis, matrix/policy source IDs. Order is persistent:
# never recycle an existing bit when extending the registry.
_REASONS = [
    ("water", "Mapped water is outside the onshore/ground-mounted study scope", "no", "study", ("USER_SCOPE",)),
    ("built_up", "Mapped built-up land is excluded by the greenfield study scope", "no", "study", ("USER_SCOPE",)),
    ("occupied_buildings", "Mapped building footprint conflicts with the study component", "no", "study", ("USER_SCOPE",)),
    ("occupied_infrastructure", "Verified infrastructure occupation conflicts with the study component", "no", "study", ("USER_SCOPE",)),
    ("verified_legal_no", "A verified applicable legal restriction applies to this component", "no", "legal", ("REA",)),
    ("municipal_no_go", "Verified technology-specific municipal no-go adopted for this study", "no", "study", ("USER_SCOPE",)),
    ("wco_direct_listing", "Dated WCO wind listing requires primary/current municipal verification", "unknown", "context", ()),
    ("agricultural_land_base", "Historic agricultural mapping requires current designation and planning review", "conditional", "legal", ("PPS2024",)),
    ("specialty_crops", "Mapped specialty-crop area requires current applicable designation/planning review", "conditional", "legal", ("SPECIALTY", "GREENBELT")),
    ("current_prime_agriculture", "Confirmed prime agricultural area needs applicable planning/agricultural review", "conditional", "legal", ("PPS2024",)),
    ("current_specialty_crop", "Confirmed specialty-crop area needs applicable-plan and permission-pathway review", "conditional", "legal", ("PPS2024", "GREENBELT", "SPECIALTY")),
    ("protected", "Protected/conserved designation and component restrictions require review", "conditional", "legal", ("REA", "NHA")),
    ("wetlands", "Wetland significance, component restrictions and assessment require review", "conditional", "legal", ("REA", "NHA")),
    ("streams", "Watercourse bank/channel, crossing and component restrictions require review", "conditional", "legal", ("REA",)),
    ("ansi", "ANSI classification, significance and component restrictions require review", "conditional", "legal", ("REA", "NHA")),
    ("natural_heritage", "Natural-heritage system and feature-specific requirements need review", "conditional", "legal", ("NHA", "GREENBELT", "PPS2024")),
    ("airports", "Airport operations and applicable aviation/design restrictions require review", "conditional", "legal", ("AIRPORT", "NAVCANADA")),
    ("crown", "Crown policy, tenure and authority require review", "conditional", "legal", ("CROWN",)),
    ("reserve", "Land authority and engagement require review; reserve status alone is not an exclusion", "conditional", "legal", ("ATRIS",)),
    ("clean_generation", "Mapped generation requires actual occupation/conflict review", "conditional", "context", ("USER_SCOPE",)),
    ("wind_turbines", "Mapped turbine requires actual occupation and applicable cumulative/safety review", "conditional", "context", ("REA", "USER_SCOPE")),
    ("crop_woodland", "Mapped woodland cover requires applicable ecological review", "conditional", "legal", ("NHA",)),
    ("crop_wetland", "Crop-class wetland/peatland is a review trigger, not a confirmed legal ban", "conditional", "legal", ("NHA",)),
    ("property_row_review", "A known property/ROW or component-clearance condition needs review", "conditional", "legal", ("REA",)),
    ("receptor_review", "A known receptor/design condition needs review", "conditional", "legal", ("REA", "NOISE")),
    ("protected_study_avoidance", "Explicitly adopted study avoidance of mapped protected footprints", "no", "study", ("USER_SCOPE",)),
    ("wetland_study_avoidance", "Explicitly adopted study avoidance of mapped wetland/peatland footprints", "no", "study", ("USER_SCOPE",)),
    ("legal_applicability_unverified", "Claimed legal exclusion lacks required applicability evidence", "unknown", "legal", ("REA",)),
    ("municipal_evidence_unverified", "Claimed municipal no-go lacks required primary/current/technology/scope evidence", "unknown", "study", ("USER_SCOPE",)),
    ("designation_evidence_unverified", "Claimed current agricultural designation lacks authoritative evidence", "unknown", "legal", ("PPS2024", "SPECIALTY")),
    ("lt2_specialty_no", "Designated specialty-crop land fails the selected LT2 agricultural Project Site check", "no", "procurement", ("LT2_FINAL",)),
    ("lt2_solar_prime_no", "Designated prime agricultural land fails the selected LT2 Non-Rooftop Solar Project Site check", "no", "procurement", ("LT2_FINAL",)),
    ("lt2_wind_prime_review", "Wind on designated prime agricultural land requires the selected LT2 agricultural assessments/confirmations", "conditional", "procurement", ("LT2_FINAL", "LT2_AIA")),
]
_REASONS += [("missing_" + k, text, "unknown", "legal" if k != "municipal_positions" else "study", ()) for k, text in REQUIRED_CHECKS.items()]
_REASONS += [("missing_" + k, text, "unknown", "procurement", ("LT2_FINAL",)) for k, text in LT2_REQUIRED_CHECKS.items()]
_REASONS += [
    ("physical_partial", "Only part of this analysis cell is occupied; finer footprint review is required", "conditional", "study", ("USER_SCOPE",)),
    ("boundary_edge", "Analysis cell crosses the adopted land/study boundary; exact geometry is unresolved", "unknown", "study", ("USER_SCOPE",)),
]
REASON_BITS = {row[0]: i for i, row in enumerate(_REASONS)}
assert len(REASON_BITS) <= 64
_INPUT_KEYS = {r[0] for r in _REASONS[:25]} | {"physical_partial", "boundary_edge"}
_PROFILES = {"general_ontario", "published_LT2_overlay"}


def _boolean(value: Any, shape: tuple[int, ...], name: str) -> np.ndarray:
    """Reject NaNs/numeric values rather than converting missing data to True."""
    array = np.asarray(value)
    if array.dtype.kind != "b":
        raise ValueError(f"{name} must be boolean, with missing evidence supplied as False")
    if array.shape not in ((), shape):
        raise ValueError(f"{name} has shape {array.shape}; expected scalar or {shape}")
    return np.broadcast_to(array, shape)


def _validate_spec(spec: Mapping[str, Any]) -> None:
    if spec.get("schema_version") != 2:
        raise ValueError("Expected siting_matrix.json schema_version 2")
    if spec.get("scoring_enabled") is not False or spec.get("ranking_enabled") is not False:
        raise ValueError("This classifier implements unranked siting only")
    if not spec.get("scope", {}).get("public_sources_only"):
        raise ValueError("The provincial screen requires public sources only")
    for group, gate in (("generation", "resource_gate_enabled"), ("access_cost", "road_proximity_gate_enabled"), ("grid", "grid_proximity_gate_enabled")):
        if spec.get("deferred_assessments", {}).get(group, {}).get(gate) is not False:
            raise ValueError(f"Deferred {group} cannot become an eligibility gate")
    if spec.get("agricultural_profiles", {}).get("default") != "general_ontario":
        raise ValueError("General Ontario siting must remain the default")


def _has_source(evidence: Mapping[str, Any]) -> bool:
    return bool(evidence.get("source_url") or evidence.get("source_ids") or evidence.get("source_id"))


def _verified_legal(evidence: Mapping[str, Any], technology: str) -> bool:
    return bool(
        evidence.get("verified_applicable") is True
        and evidence.get("technology") in (technology, "both")
        and evidence.get("rule_identifier") and evidence.get("project_component")
        and evidence.get("as_of_date") and _has_source(evidence)
        and evidence.get("public") is True
    )


def _verified_designation(evidence: Mapping[str, Any]) -> bool:
    return bool(evidence.get("designation_verified") is True and evidence.get("effective_date")
                and _has_source(evidence) and evidence.get("public") is True)


def _verified_municipal(spec: Mapping[str, Any], evidence: Mapping[str, Any], technology: str) -> bool:
    fields = spec["municipalities_policy"]["required_evidence_fields"]
    if not all(evidence.get(field) for field in fields):
        return False
    try:
        reviewed = date.fromisoformat(evidence["verified_current_as_of"])
        if reviewed < date.fromisoformat(spec["as_of_date"]) or date.fromisoformat(evidence["decision_date"]) > reviewed:
            return False
    except (TypeError, ValueError):
        return False
    # A city-wide mask cannot be justified by a refusal for one project. An
    # upper-tier record cannot silently stand in for lower-tier evidence.
    check = evidence.get("superseded_or_rescinded_check")
    current = check == "verified_not_superseded_or_rescinded" or (
        isinstance(check, Mapping) and check.get("completed") is True
        and check.get("superseded_or_rescinded") is False)
    return bool(
        evidence.get("primary_source") is True and evidence.get("public") is True
        and evidence.get("technology") == technology
        and evidence.get("position") in {"no_go", "unwilling", "opposed"}
        and evidence.get("geographic_or_project_scope") == evidence.get("assessment_scope")
        and current
    )


def _display(detail: np.ndarray) -> np.ndarray:
    status = np.zeros(detail.shape, dtype=np.uint8)
    status[detail == DETAIL_EXCLUDED] = EXCLUDED
    status[(detail == DETAIL_UNKNOWN) | (detail == DETAIL_CONDITIONAL)] = UNCERTAIN
    status[detail == DETAIL_PASS] = POTENTIAL
    return status


def decode_reasons(value: int) -> list[str]:
    """Decode a cell's integer bitmask using stable machine-readable IDs."""
    return [reason for reason, bit in REASON_BITS.items() if int(value) & (1 << bit)]


def classify_siting(
    spec: Mapping[str, Any], technology: str, domain: np.ndarray,
    masks: Mapping[str, Any] | None = None, *,
    coverage: Mapping[str, Any] | None = None,
    provenance: Mapping[str, Mapping[str, Any]] | None = None,
    agricultural_profile: str = "general_ontario",
    municipal_study_adoption: str | None = None,
    study_avoidance: Mapping[str, Mapping[str, Any]] | None = None,
    context: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Classify one arbitrary-shaped boolean block without IO or mutation.

    ``masks`` uses the IDs in _INPUT_KEYS; context-only display layer IDs may
    also be supplied and are ignored. ``coverage`` uses REQUIRED_CHECKS, plus
    LT2_REQUIRED_CHECKS for that optional overlay. It must describe resolved
    evidence, not simply the download footprint. Default coverage is False.

    Provenance is keyed by mask/check ID and is copied to the reason catalogue.
    Legal prohibitions require verified_applicable/public=True, technology,
    rule_identifier, project_component, as_of_date and source_url/source_ids.
    Current designation masks require designation_verified/public=True,
    effective_date and a source. Missing verification is explicitly unknown.
    Municipal exclusions require the matrix's evidence fields plus
    primary_source/public=True, matching technology/assessment_scope, and a
    verified non-rescission check. WCO alone never qualifies.

    The optional LT2 result covers agriculture only, not every procurement
    condition. Keep its separate output and version in any downstream export.
    ``context`` values are intentionally never used for classification.
    """
    _validate_spec(spec)
    if technology not in {"wind", "solar"}:
        raise ValueError("technology must be wind or solar")
    if agricultural_profile not in _PROFILES:
        raise ValueError("Unknown agricultural profile")
    region = np.asarray(domain)
    if region.dtype.kind != "b" or not region.ndim:
        raise ValueError("domain must be a non-scalar boolean array")
    masks, coverage = dict(masks or {}), dict(coverage or {})
    evidence = deepcopy(dict(provenance or {}))
    study_avoidance = deepcopy(dict(study_avoidance or {}))
    unexpected = set(masks) - _INPUT_KEYS - CONTEXT_KEYS
    if unexpected:
        raise ValueError(f"Unknown input mask IDs: {sorted(unexpected)}")
    unexpected = set(coverage) - set(REQUIRED_CHECKS) - set(LT2_REQUIRED_CHECKS) - CONTEXT_KEYS
    if unexpected:
        raise ValueError(f"Unknown coverage check IDs: {sorted(unexpected)}")
    if set(study_avoidance) - {"protected_footprints", "wetland_and_peatland_footprints"}:
        raise ValueError("Unknown optional study-avoidance policy")
    for key, item in evidence.items():
        if not isinstance(item, Mapping):
            raise ValueError(f"provenance.{key} must be a metadata mapping")
        if item.get("public") is False:
            raise ValueError(f"Non-public evidence is not admitted: {key}")
    if municipal_study_adoption:
        evidence.setdefault("municipal_no_go", {})["study_adoption_record"] = municipal_study_adoption
    shape = region.shape
    bits = np.zeros(shape, dtype=np.uint64)
    general = np.where(region, DETAIL_PASS, DETAIL_OUTSIDE).astype(np.uint8)
    lt2 = np.where(region, DETAIL_PASS, DETAIL_OUTSIDE).astype(np.uint8) if agricultural_profile == "published_LT2_overlay" else None
    catalog = {}
    for index, (key, label, state, basis, sources) in enumerate(_REASONS):
        input_key = key.removeprefix("missing_")
        catalog[key] = {"bit": index, "mask": str(1 << index), "label": label,
                        "state": state, "basis": basis, "source_ids": list(sources),
                        "evidence": deepcopy(evidence.get(input_key, {}))}

    def mask(key: str) -> np.ndarray:
        return _boolean(masks.get(key, False), shape, f"masks.{key}") & region

    def covered(key: str) -> np.ndarray:
        return _boolean(coverage.get(key, False), shape, f"coverage.{key}") & region

    def add(key: str, selected: np.ndarray, target: np.ndarray = general) -> None:
        selected = selected & region
        bits[selected] |= np.uint64(1 << REASON_BITS[key])
        state = catalog[key]["state"]
        detail = {"no": DETAIL_EXCLUDED, "unknown": DETAIL_UNKNOWN, "conditional": DETAIL_CONDITIONAL}[state]
        # Smaller nonzero detail is the stronger finding; no reason is erased.
        target[selected] = np.minimum(target[selected], detail)

    for key in REQUIRED_CHECKS:
        add("missing_" + key, region & ~covered(key))

    special = {"verified_legal_no", "municipal_no_go", "wco_direct_listing", "current_prime_agriculture", "current_specialty_crop"}
    for key in _INPUT_KEYS - special:
        add(key, mask(key))
    legal = mask("verified_legal_no")
    if _verified_legal(evidence.get("verified_legal_no", {}), technology):
        add("verified_legal_no", legal)
    else:
        add("legal_applicability_unverified", legal)
        catalog["legal_applicability_unverified"]["evidence"] = deepcopy(evidence.get("verified_legal_no", {}))

    municipal = mask("municipal_no_go")
    if _verified_municipal(spec, evidence.get("municipal_no_go", {}), technology):
        add("municipal_no_go", municipal)
    else:
        add("municipal_evidence_unverified", municipal)
        catalog["municipal_evidence_unverified"]["evidence"] = deepcopy(evidence.get("municipal_no_go", {}))
    if technology == "wind":
        add("wco_direct_listing", mask("wco_direct_listing"))

    designation = {}
    for key in ("current_prime_agriculture", "current_specialty_crop"):
        selected = mask(key)
        add(key, selected)
        verified = _verified_designation(evidence.get(key, {}))
        designation[key] = selected if verified else np.zeros(shape, dtype=bool)
        if not verified:
            add("designation_evidence_unverified", selected)

    for policy, reason, input_keys in (
        ("protected_footprints", "protected_study_avoidance", ("protected",)),
        ("wetland_and_peatland_footprints", "wetland_study_avoidance", ("wetlands", "crop_wetland")),
    ):
        adopted = study_avoidance.get(policy)
        configured = spec["optional_study_avoidance"][policy].get("enabled_by_default", False)
        if configured and not adopted:
            raise ValueError(f"{policy} requires an explicit study adoption record")
        if adopted:
            if not adopted.get("adoption_record") or not adopted.get("adopted_on"):
                raise ValueError(f"{policy} needs adoption_record and adopted_on")
            selected = np.zeros(shape, dtype=bool)
            for key in input_keys:
                selected |= mask(key)
            catalog[reason]["evidence"] = adopted
            add(reason, selected)

    if lt2 is not None:
        for key in LT2_REQUIRED_CHECKS:
            add("missing_" + key, region & ~covered(key), lt2)
        # Current designation is necessary for the overlay independently of
        # whether the general siting result is already excluded or unknown.
        add("missing_current_agricultural_designations", region & ~covered("current_agricultural_designations"), lt2)
        for key in ("current_prime_agriculture", "current_specialty_crop"):
            if not _verified_designation(evidence.get(key, {})):
                add("designation_evidence_unverified", mask(key), lt2)
        site_known = covered("lt2_project_site") & covered("lt2_designation_date") & covered("current_agricultural_designations")
        add("lt2_specialty_no", designation["current_specialty_crop"] & site_known, lt2)
        prime_reason = "lt2_solar_prime_no" if technology == "solar" else "lt2_wind_prime_review"
        add(prime_reason, designation["current_prime_agriculture"] & site_known, lt2)

    detail = general if lt2 is None else np.minimum(general, lt2)
    status = _display(detail)
    canonical_spec = json.dumps(spec, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return {
        "status": status, "detail_state": detail, "reasons": bits,
        "general_status": status if lt2 is None else _display(general),
        "general_detail_state": general,
        "lt2_agricultural_status": None if lt2 is None else _display(lt2),
        "lt2_agricultural_detail_state": lt2,
        "reason_catalog": catalog,
        "metadata": {
            "technology": technology, "agricultural_profile": agricultural_profile,
            "specification_version": spec["version"],
            "specification_canonical_json_sha256": hashlib.sha256(canonical_spec).hexdigest(),
            "procurement_version": None if lt2 is None else spec["agricultural_profiles"]["published_LT2_overlay"]["profile_version"],
            "required_checks": list(REQUIRED_CHECKS),
            "ignored_context_keys": sorted((set(masks) | set(coverage)) & CONTEXT_KEYS | set(context or {})),
            "input_provenance": evidence,
            "study_avoidance": study_avoidance,
            "status_codes": {"0": "Outside analysis land", "1": "Excluded", "2": "Uncertain: unknown or conditional", "3": "Passes mapped checks, not approval"},
            "detail_codes": {"0": "Outside", "1": "Excluded", "2": "Unknown", "3": "Conditional", "4": "Passes mapped checks"},
            "coverage_interpretation": "True means the applicable check is resolved, not merely that a source downloaded or has extent coverage.",
            "lt2_scope": "Optional agricultural overlay only; not a complete procurement eligibility decision.",
            "interpretation": "No scores or rankings. Passing mapped checks is not approval, confirmed buildability, consent, land availability or connection capacity.",
        },
    }
