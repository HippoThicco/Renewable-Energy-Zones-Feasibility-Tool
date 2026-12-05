"""Pure classifier for the separately reviewed Wellington–Dufferin study.

The evidence builder is responsible for verified public-source geometry,
coverage, soil-component interpretation and the 10 km airport buffer. This
module applies no geometry expansion, numeric threshold, score or legal test.
Omitting a mask asserts no intersection; it does not verify inventory coverage.
Acquisition/processing failures must therefore be rejected by the caller.

Status: 0 outside domain, 1 excluded, 2 unresolved critical geometry,
3 potentially feasible under the reviewed study rules. Review flags never
change eligibility. Exclusions dominate unresolved geometry; all applicable
reasons survive that precedence. Bit positions belong to separate exclusion
and review channels and must be decoded with their matching catalog channel.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Rule:
    key: str
    label: str
    technologies: tuple[str, ...] = ("wind", "solar")


EXCLUSION_RULES = (
    Rule("unwilling_municipality", "Directly listed unwilling municipality: adopted wind study exclusion", ("wind",)),
    Rule("dense_built_up", "Mapped dense built-up development footprint"),
    Rule("water", "Mapped water-covered land: onshore wind and ground-mounted solar only"),
    Rule("wetlands", "Mapped wetland footprint"),
    Rule("protected", "Mapped protected or conserved area"),
    Rule("ansi", "Mapped candidate or confirmed Area of Natural and Scientific Interest"),
    Rule("natural_heritage", "Mapped natural heritage system, including connecting land"),
    Rule("specialty_crops", "Mapped specialty crop designation"),
    Rule("prime_agricultural_area", "Mapped prime agricultural area: solar study exclusion", ("solar",)),
    Rule("candidate_agricultural_area", "Mapped candidate agricultural area: solar study exclusion", ("solar",)),
    Rule("soil_classes_1_3", "Numeric soil Classes 1–3 after the reviewed mixed-component exception"),
    Rule("forest_woodland", "Mapped forest or woodland footprint"),
    Rule("airport_footprint", "Mapped airport footprint"),
    Rule("airport_buffer_10km", "Within the adopted 10 km outward airport buffer: interim wind study exclusion", ("wind",)),
    Rule("reserve", "Mapped First Nation reserve footprint: study exclusion"),
    Rule("major_highway_footprint", "Verified major highway occupied corridor"),
    Rule("generation_equipment_footprint", "Verified occupied generation plant equipment footprint"),
    Rule("turbine_equipment_footprint", "Verified occupied wind turbine or associated equipment footprint"),
    Rule("station_equipment_footprint", "Mapped station/substation site footprint (historical inventory; current occupation unverified)"),
    Rule("transmission_corridor", "Verified transmission corridor, including tower or pole footprints"),
    Rule("crown_prohibition_wind", "Verified applicable Crown policy prohibits wind development", ("wind",)),
    Rule("crown_prohibition_solar", "Verified applicable Crown policy prohibits solar development", ("solar",)),
    # Append optional comparison reasons without renumbering frozen run bits.
    Rule("building_footprint", "Mapped building footprint: no added setback; touched analysis cells excluded"),
    Rule("mapped_road_cell", "Physical road centreline crossing: excluded 20 m analysis cells, not measured road width"),
)

FLAG_RULES = (
    Rule("buildings", "Nearby or isolated buildings: acquisition, redevelopment and receptor review"),
    Rule("streams", "Mapped stream: channel, bank and crossing review"),
    Rule("soil_missing", "Missing or unclassified soil rating: later review"),
    Rule("soil_organic", "Organic soil retained as context; no screening effect"),
    Rule("soil_mixed", "Unlocated mixed numeric soil Classes 1–3 and 4–7: context only"),
    Rule("landcover_missing", "Missing or unclassified land cover: later review"),
    Rule("crown_policy_unresolved", "Missing, unclear or technology-ambiguous Crown policy: later review"),
    Rule("ordinary_roads", "Mapped road centreline: later access and design review"),
    Rule("aviation_review", "Airport-specific height and aviation review remains outstanding"),
    Rule("slope_review", "Slope and terrain require later engineering review"),
    Rule("open_cover", "Grassland, shrubland or bare ground: later site review"),
    Rule("agriculture_review", "Agricultural designation or use requires later review"),
    Rule("infrastructure_geometry_unverified", "Public infrastructure geometry does not establish an occupied footprint"),
)
UNRESOLVED_RULE = Rule("unresolved_geometry", "Localized critical occupied-footprint or corridor geometry remains unresolved")

EXCLUSION_KEYS = frozenset(rule.key for rule in EXCLUSION_RULES)
FLAG_KEYS = frozenset(rule.key for rule in FLAG_RULES)
MASK_KEYS = EXCLUSION_KEYS | {UNRESOLVED_RULE.key}
EXCLUSION_BITS = {rule.key: bit for bit, rule in enumerate(EXCLUSION_RULES)}
REVIEW_BITS = {rule.key: bit for bit, rule in enumerate((*FLAG_RULES, UNRESOLVED_RULE))}
assert len(EXCLUSION_BITS) == len(EXCLUSION_RULES) <= 64
assert len(REVIEW_BITS) == len(FLAG_RULES) + 1 <= 64
assert not (EXCLUSION_KEYS & (FLAG_KEYS | {UNRESOLVED_RULE.key}))


def _bool_array(value, shape, label):
    if np.ma.isMaskedArray(value):
        raise ValueError(f"{label} must resolve masked/nodata entries before classification")
    array = np.asarray(value)
    if array.dtype.kind != "b" or array.ndim == 0:
        raise ValueError(f"{label} must be a non-scalar boolean array")
    if shape is not None and array.shape != shape:
        raise ValueError(f"{label} shape {array.shape} does not match domain shape {shape}")
    return array


def _inputs(values, allowed, shape, label):
    if values is None:
        return {}
    if not isinstance(values, Mapping):
        raise ValueError(f"{label} must be a mapping of registered names to boolean arrays")
    unknown = set(values) - allowed
    if unknown:
        raise ValueError(f"Unknown {label} key(s): {', '.join(sorted(map(str, unknown)))}")
    return {key: _bool_array(value, shape, f"{label}.{key}") for key, value in values.items()}


def decode_reviewed_bits(value, channel):
    """Decode one bitset using its channel; reject unsupported channel/bitsets."""
    if channel not in {"exclusion", "review"}:
        raise ValueError("channel must be 'exclusion' or 'review'")
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, np.integer)):
        raise ValueError("reason bitset must be an integer")
    value = int(value)
    registry = EXCLUSION_BITS if channel == "exclusion" else REVIEW_BITS
    if value < 0 or value >> len(registry):
        raise ValueError("reason bitset includes an unregistered bit")
    return [key for key, bit in registry.items() if value & (1 << bit)]


def classify_reviewed(technology, domain_bool_array, masks=None, flags=None):
    """Classify verified intersections without changing input arrays.

    ``masks`` accepts EXCLUSION_KEYS and ``unresolved_geometry``. ``flags``
    accepts FLAG_KEYS. Values must have exactly the boolean domain's shape;
    scalar broadcasting, numeric truthiness and unknown names are rejected.
    Technology-specific masks are validated but do not affect the other
    technology. All outputs are zero outside the domain.
    """
    if not isinstance(technology, str) or technology not in ("wind", "solar"):
        raise ValueError("technology must be 'wind' or 'solar'")
    domain = _bool_array(domain_bool_array, None, "domain")
    masks = _inputs(masks, MASK_KEYS, domain.shape, "masks")
    flags = _inputs(flags, FLAG_KEYS, domain.shape, "flags")
    status = np.where(domain, 3, 0).astype("uint8")
    exclusion_bits = np.zeros(domain.shape, dtype="uint64")
    review_bits = np.zeros(domain.shape, dtype="uint64")
    catalog = {}
    reason_counts = {"exclusion": {}, "review": {}}

    for rules, channel, registry in ((EXCLUSION_RULES, "exclusion", EXCLUSION_BITS),
                                     ((*FLAG_RULES, UNRESOLVED_RULE), "review", REVIEW_BITS)):
        for rule in rules:
            unresolved = rule.key == UNRESOLVED_RULE.key
            state = "excluded" if channel == "exclusion" else "unresolved" if unresolved else "review"
            bit = registry[rule.key]
            catalog[rule.key] = {"bit": bit, "bitmask": str(1 << bit), "channel": channel,
                                 "state": state, "label": rule.label,
                                 "technologies": list(rule.technologies)}
            source = masks if channel == "exclusion" or unresolved else flags
            reason_counts[channel][rule.key] = 0
            if rule.key not in source or technology not in rule.technologies:
                continue
            selected = source[rule.key] & domain
            reason_counts[channel][rule.key] = int(np.count_nonzero(selected))
            bits = exclusion_bits if channel == "exclusion" else review_bits
            bits[selected] |= np.uint64(1 << bit)
            if channel == "exclusion":
                status[selected] = 1
            elif unresolved:
                status[selected & (status != 1)] = 2

    return {
        "status": status,
        "exclusion_bits": exclusion_bits,
        "review_bits": review_bits,
        "catalog": catalog,
        "counts": {
            "domain": int(np.count_nonzero(domain)),
            "excluded": int(np.count_nonzero(status == 1)),
            "unresolved": int(np.count_nonzero(status == 2)),
            "potential": int(np.count_nonzero(status == 3)),
            "outside": int(np.count_nonzero(~domain)),
            "exclusion_reasons": reason_counts["exclusion"],
            "review_reasons": reason_counts["review"],
        },
        "metadata": {
            "technology": technology,
            "rule_profile": "reviewed_2026-11-27",
            "assessment_level": "regional_preliminary",
            "scoring_enabled": False,
            "ranking_enabled": False,
            "green_is_legal_clearance": False,
            "offshore_enabled": False,
            "coverage_verified_by_classifier": False,
            "reason_counts_overlap": True,
            "potential_meaning": "No exclusion identified under the reviewed study rules; site review remains outstanding",
        },
    }
