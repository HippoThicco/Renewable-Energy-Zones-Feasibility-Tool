"""Post-clustering physics, turbine placement, solar sizing, and LCOE engine."""
from __future__ import annotations

import csv
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
from pyproj import Transformer
import shapely
from shapely.geometry import Point, shape
from shapely.prepared import prep

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_COSTS_PATH = ROOT / "data/optimizer/cost_assumptions.json"

UTM_CRS = "EPSG:26917"
WGS84_CRS = "EPSG:4326"
GAMMA_1_5 = math.sqrt(math.pi) / 2.0  # Gamma(1 + 1/2) for Weibull k = 2.0
SWEEP_FRACTIONS = (0.20, 0.35, 0.50, 0.65, 0.80, 1.00)

REGION_BBOX = {
    "sw_ontario": (-83.55, 41.55, -79.15, 45.45),
    "central_shield": (-81.10, 44.20, -76.40, 46.85),
}

DEFAULT_WIND_PARAMS: dict[str, Any] = {
    "turbine_rating_mw": 5.0,
    "rotor_diameter_m": 160.0,
    "hub_height_m": 120.0,
    "spacing_d": 7.0,
    "max_grid_distance_km": 20.0,
    "objective": "min_lcoe",
}

DEFAULT_SOLAR_PARAMS: dict[str, Any] = {
    "tracking": "single_axis",
    "gcr": 0.40,
    "dc_ac_ratio": 1.30,
    "max_capacity_mw": 250.0,
    "max_grid_distance_km": 20.0,
    "objective": "min_lcoe",
}

RUN_SOURCES = [
    {
        "prefix": "sw_wind_no550m",
        "region": "sw_ontario",
        "region_label": "SW Ontario",
        "technology": "wind",
        "scenario": "No-550m Sensitivity",
        "dir": "outputs/clustering/2026-11-29-sw-ontario-osm-02-wind-no550m/wind",
        "include_outliers": False,
        "include_outliers_in_aggregate": True,
        "include_aggregate": True,
        "aggregate_id": "sw_wind_no550m_all",
        "aggregate_name": "SW Ontario (No-550m) · All 177 Wind Patches",
    },
    {
        "prefix": "sw_wind_strict",
        "region": "sw_ontario",
        "region_label": "SW Ontario",
        "technology": "wind",
        "scenario": "Strict 550m",
        "dir": "outputs/clustering/2026-11-29-sw-ontario-osm-01/wind",
        "include_outliers": True,
        "include_aggregate": True,
        "aggregate_id": "sw_wind_strict_all",
        "aggregate_name": "SW Ontario (Strict 550m) · 6 Standalone Wind Pockets",
        "only_aggregate": True,
    },
    {
        "prefix": "cs_wind_no550m",
        "region": "central_shield",
        "region_label": "Central Shield",
        "technology": "wind",
        "scenario": "No-550m Sensitivity",
        "dir": "outputs/clustering/2026-11-29-central-shield-osm-02-wind-no550m/wind",
        "include_outliers": False,
        "include_outliers_in_aggregate": True,
        "include_aggregate": True,
        "aggregate_id": "cs_wind_no550m_all",
        "aggregate_name": "Central Shield (No-550m) · All Wind Patches",
    },
    {
        "prefix": "cs_wind_strict",
        "region": "central_shield",
        "region_label": "Central Shield",
        "technology": "wind",
        "scenario": "Strict 550m",
        "dir": "outputs/clustering/2026-11-29-central-shield-osm-01/wind",
        "include_outliers": False,
        "include_aggregate": False,
    },
    {
        "prefix": "sw_solar",
        "region": "sw_ontario",
        "region_label": "SW Ontario",
        "technology": "solar",
        "scenario": "Baseline",
        "dir": "outputs/clustering/2026-11-29-sw-ontario-osm-01/solar",
        "include_outliers": False,
        "include_aggregate": False,
    },
    {
        "prefix": "cs_solar",
        "region": "central_shield",
        "region_label": "Central Shield",
        "technology": "solar",
        "scenario": "Baseline",
        "dir": "outputs/clustering/2026-11-29-central-shield-osm-01/solar",
        "include_outliers": False,
        "include_aggregate": False,
    },
]


def load_cost_assumptions(path: Path = DEFAULT_COSTS_PATH) -> dict[str, Any]:
    """Load editable benchmark cost and physics assumptions."""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def clamp(val: float, lo: float, hi: float) -> float:
    return lo if val < lo else hi if val > hi else val


def crf(discount_rate: float, years: int) -> float:
    """Capital Recovery Factor converting CapEx to annualized equivalent."""
    if discount_rate <= 0:
        return 1.0 / years
    factor = (1.0 + discount_rate) ** years
    return (discount_rate * factor) / (factor - 1.0)


def tx_tier(capacity_mw: float, costs: dict[str, Any]) -> dict[str, Any]:
    """Select voltage tier and substation/spur cost benchmarks by MW size."""
    for tier in costs["transmission"]["tiers"]:
        if capacity_mw <= float(tier["max_mw"]):
            return tier
    return costs["transmission"]["tiers"][-1]


def connection_cost_mcad(capacity_mw: float, distance_km: float, costs: dict[str, Any]) -> tuple[float, float, str]:
    """Return (total_mcad, mcad_per_mw, voltage_kv) for a spur connection."""
    tier = tx_tier(capacity_mw, costs)
    total_mcad = float(tier["substation_mcad"]) + float(tier["line_mcad_per_km"]) * max(0.0, distance_km)
    per_mw = total_mcad / capacity_mw if capacity_mw > 0 else 0.0
    return total_mcad, per_mw, str(tier["voltage_kv"])


def turbine_power_curve(
    rating_mw: float,
    rotor_diameter_m: float,
    costs: dict[str, Any],
) -> tuple[float, list[dict[str, float]]]:
    """Return (v_rated_mps, curve_points) from physical swept-area aerodynamics."""
    w = costs["wind"]
    rho = float(w["air_density_kg_m3"])
    cp = float(w["cp_max"])
    v_in = float(w["cut_in_mps"])
    v_out = float(w["cut_out_mps"])
    swept_area = math.pi * (rotor_diameter_m / 2.0) ** 2
    v_rated_raw = ((rating_mw * 1e6) / (0.5 * rho * swept_area * cp)) ** (1.0 / 3.0)
    v_rated = clamp(v_rated_raw, 10.0, 13.5)

    def power_at(v: float) -> float:
        if v < v_in or v >= v_out:
            return 0.0
        if v >= v_rated:
            return rating_mw
        return rating_mw * ((v ** 3 - v_in ** 3) / (v_rated ** 3 - v_in ** 3))

    points = [{"v": i * 0.5, "p": round(power_at(i * 0.5), 4)} for i in range(53)]
    return round(v_rated, 3), points


def wind_gross_cf(
    v100_mps: float,
    hub_height_m: float,
    rating_mw: float,
    rotor_diameter_m: float,
    costs: dict[str, Any],
) -> float:
    """Compute gross capacity factor integrating a Rayleigh (Weibull k=2) distribution."""
    w = costs["wind"]
    v_hub = v100_mps * (hub_height_m / float(w["hub_height_ref_m"])) ** float(w["shear_alpha"])
    if v_hub <= 0.0:
        return 0.0
    rho = float(w["air_density_kg_m3"])
    cp = float(w["cp_max"])
    v_in = float(w["cut_in_mps"])
    v_out = float(w["cut_out_mps"])
    swept_area = math.pi * (rotor_diameter_m / 2.0) ** 2
    v_rated = clamp(((rating_mw * 1e6) / (0.5 * rho * swept_area * cp)) ** (1.0 / 3.0), 10.0, 13.5)
    k = float(w["weibull_k"])
    gamma_val = GAMMA_1_5 if abs(k - 2.0) < 1e-9 else math.gamma(1.0 + 1.0 / k)
    c = v_hub / gamma_val

    dv = 0.25
    gross_mw = 0.0
    for i in range(120):
        v0 = i * dv
        v1 = (i + 1) * dv
        v_mid = 0.5 * (v0 + v1)
        if v_mid < v_in or v_mid >= v_out:
            continue
        p = rating_mw if v_mid >= v_rated else rating_mw * ((v_mid ** 3 - v_in ** 3) / (v_rated ** 3 - v_in ** 3))
        prob = math.exp(-((v0 / c) ** k)) - math.exp(-((v1 / c) ** k))
        gross_mw += prob * p
    return clamp(gross_mw / rating_mw, 0.0, 0.99)


def wake_loss_fraction(spacing_d: float, n_turbines: int, costs: dict[str, Any]) -> float:
    """Compute farm array wake loss as a monotonic function of D-spacing and count."""
    if n_turbines <= 1:
        return 0.0
    w = costs["wind"]
    raw = (
        float(w["wake_base_at_7d"])
        * ((7.0 / max(2.5, spacing_d)) ** float(w["wake_exponent"]))
        * (1.0 - 0.35 * math.exp(-(n_turbines - 2) / 5.0))
    )
    return clamp(raw, 0.015, 0.30)


def solar_shading_loss(gcr: float, tracking: str) -> float:
    """Compute inter-row solar shading loss as a monotonic function of GCR."""
    base = 0.01 + 0.24 * (max(0.0, gcr - 0.25) ** 1.65)
    return clamp(base * (1.15 if tracking == "single_axis" else 1.0), 0.005, 0.25)


def solar_clipping_loss(dc_ac_ratio: float) -> float:
    """Compute inverter clipping loss above DC/AC 1.15."""
    return clamp(0.065 * (max(0.0, dc_ac_ratio - 1.15) ** 1.7), 0.0, 0.15)


def solar_density_mw_per_km2(gcr: float, costs: dict[str, Any]) -> float:
    """Scale utility solar AC land density linearly with Ground Coverage Ratio."""
    return float(costs["solar"]["mw_ac_per_km2_at_gcr_0p40"]) * (gcr / 0.40)


def solar_gross_cf(
    ghi_kwh_m2_day: float,
    tracking: str,
    dc_ac_ratio: float,
    costs: dict[str, Any],
) -> float:
    """Compute gross AC capacity factor from daily GHI, tracking, and DC/AC ratio."""
    s = costs["solar"]
    gain = (1.0 + float(s["tracker_yield_gain"])) if tracking == "single_axis" else 1.0
    poa_factor = float(s.get("poa_tilt_factor", 1.22))
    cf_ac = (
        (ghi_kwh_m2_day / 24.0)
        * poa_factor
        * float(s["performance_ratio_base"])
        * gain
        * ((dc_ac_ratio / float(s["dc_ac_ref"])) ** 0.55)
    )
    return clamp(cf_ac, 0.0, 0.45)


def _wind_site_score(cell: dict[str, Any]) -> float:
    return cell["wind_mps"] * 2.0 - 0.05 * cell["grid_site_km"] - 0.10 * cell["slope_deg"]


def _solar_site_score(cell: dict[str, Any]) -> float:
    return cell["ghi"] * 10.0 - 0.05 * cell["grid_site_km"] - 0.10 * cell["slope_deg"]


def place_turbines(
    zone: dict[str, Any],
    spacing_m: float,
    max_grid_distance_km: float,
) -> list[dict[str, Any]]:
    """Greedily place turbines strictly inside eligible cells respecting UTM spacing."""
    cells = zone["cells"]
    eligible: dict[int, float] = {}
    for idx, cell in enumerate(cells):
        if cell["grid_site_km"] <= max_grid_distance_km:
            eligible[idx] = _wind_site_score(cell)
    if not eligible:
        return []

    candidates = [pt for pt in zone["wind_points"] if pt[4] in eligible]
    candidates.sort(key=lambda pt: (-eligible[pt[4]], pt[2], pt[3]))

    placed: list[dict[str, Any]] = []
    min_sq = spacing_m * spacing_m
    for lon, lat, e_m, n_m, cell_idx in candidates:
        ok = True
        for prev in placed:
            dx = e_m - prev["e_m"]
            dy = n_m - prev["n_m"]
            if dx * dx + dy * dy < min_sq:
                ok = False
                break
        if ok:
            placed.append({
                "lon": lon,
                "lat": lat,
                "e_m": e_m,
                "n_m": n_m,
                "cell_idx": cell_idx,
            })
    return placed


def _evaluate_wind_candidate(
    turbines: list[dict[str, Any]],
    zone: dict[str, Any],
    params: dict[str, Any],
    costs: dict[str, Any],
) -> dict[str, Any]:
    w = costs["wind"]
    fin = costs["financial"]
    cells = zone["cells"]
    n = len(turbines)
    rating_mw = float(params["turbine_rating_mw"])
    rotor_d = float(params["rotor_diameter_m"])
    hub_h = float(params["hub_height_m"])
    spacing_d = float(params["spacing_d"])

    installed_mw = n * rating_mw
    mean_v100 = sum(cells[t["cell_idx"]]["wind_mps"] for t in turbines) / n
    mean_slope = sum(cells[t["cell_idx"]]["slope_deg"] for t in turbines) / n
    mean_grid_km = sum(cells[t["cell_idx"]]["grid_site_km"] for t in turbines) / n
    gross_cf = sum(
        wind_gross_cf(cells[t["cell_idx"]]["wind_mps"], hub_h, rating_mw, rotor_d, costs)
        for t in turbines
    ) / n

    gross_gwh = installed_mw * 8.76 * gross_cf
    wake_loss = wake_loss_fraction(spacing_d, n, costs)
    avail_loss = float(w["availability_loss"])
    elec_loss = float(w["electrical_loss"])
    dist_loss = min(0.08, mean_grid_km * float(costs["transmission"]["distance_loss_per_km"]))
    curt_loss = min(0.15, float(w["curtailment_base"]) + float(w["curtailment_per_100mw"]) * (installed_mw / 100.0))

    net_factor = (1.0 - wake_loss) * (1.0 - avail_loss) * (1.0 - elec_loss) * (1.0 - dist_loss) * (1.0 - curt_loss)
    net_gwh = gross_gwh * net_factor
    net_cf = gross_cf * net_factor

    base_kw = (
        float(w["capex_cad_per_kw"])
        + float(w["internal_collector_base_cad_per_kw"])
        + (spacing_d - 7.0) * float(w["internal_collector_spacing_adder_per_d"])
        + max(0.0, hub_h - float(w["hub_height_ref_m"])) * float(w["hub_height_adder_cad_per_kw_per_m"])
    )
    gen_capex_kw = base_kw * (1.0 + float(w["slope_civil_adder_pct_per_deg"]) * mean_slope)
    gen_capex_mcad = (installed_mw * 1000.0 * gen_capex_kw) / 1e6
    tx_capex_mcad, tx_mcad_per_mw, voltage_kv = connection_cost_mcad(installed_mw, mean_grid_km, costs)
    opex_mcad_yr = (installed_mw * 1000.0 * float(w["fixed_opex_cad_per_kw_yr"])) / 1e6

    crf_val = crf(float(fin["discount_rate"]), int(fin["wind_life_years"]))
    annual_gen_mcad = crf_val * gen_capex_mcad
    annual_tx_mcad = crf_val * tx_capex_mcad
    total_annual_mcad = annual_gen_mcad + annual_tx_mcad + opex_mcad_yr

    net_mwh = net_gwh * 1000.0
    lcoe = (total_annual_mcad * 1e6) / net_mwh if net_mwh > 0 else 9999.0
    mwh_per_1k = 1000.0 / lcoe if lcoe > 0 else 0.0

    selected_cells = sorted({t["cell_idx"] for t in turbines})
    return {
        "n_turbines": n,
        "installed_mw": round(installed_mw, 2),
        "gross_gwh": round(gross_gwh, 2),
        "net_gwh": round(net_gwh, 2),
        "gross_cf_pct": round(gross_cf * 100.0, 2),
        "net_cf_pct": round(net_cf * 100.0, 2),
        "wake_loss_pct": round(wake_loss * 100.0, 2),
        "grid_distance_km": round(mean_grid_km, 2),
        "mean_resource": round(mean_v100, 2),
        "mean_slope_deg": round(mean_slope, 2),
        "voltage_kv": voltage_kv,
        "gen_capex_mcad": round(gen_capex_mcad, 2),
        "tx_capex_mcad": round(tx_capex_mcad, 2),
        "tx_mcad_per_mw": round(tx_mcad_per_mw, 3),
        "opex_mcad_yr": round(opex_mcad_yr, 2),
        "lcoe_cad_mwh": round(lcoe, 2),
        "mwh_per_1k": round(mwh_per_1k, 2),
        "gen_capex_cad_mwh": round((annual_gen_mcad * 1e6) / net_mwh, 2) if net_mwh > 0 else 0.0,
        "tx_capex_cad_mwh": round((annual_tx_mcad * 1e6) / net_mwh, 2) if net_mwh > 0 else 0.0,
        "opex_cad_mwh": round((opex_mcad_yr * 1e6) / net_mwh, 2) if net_mwh > 0 else 0.0,
        "selected_cell_indices": selected_cells,
        "turbines": turbines,
    }


def _select_candidate(candidates: list[dict[str, Any]], objective: str) -> dict[str, Any]:
    if objective == "max_energy":
        return max(candidates, key=lambda c: (c["net_gwh"], -c["lcoe_cad_mwh"]))
    return min(candidates, key=lambda c: (c["lcoe_cad_mwh"], -c["net_gwh"]))


def optimize_wind_zone(
    zone: dict[str, Any],
    params: dict[str, Any] | None = None,
    costs: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run greedy turbine layout placement and LCOE optimization for a Wind zone."""
    cfg = {**DEFAULT_WIND_PARAMS, **(params or {})}
    c_data = costs or load_cost_assumptions()
    spacing_m = float(cfg["spacing_d"]) * float(cfg["rotor_diameter_m"])
    placed = place_turbines(zone, spacing_m, float(cfg["max_grid_distance_km"]))

    v_rated, pcurve = turbine_power_curve(float(cfg["turbine_rating_mw"]), float(cfg["rotor_diameter_m"]), c_data)

    if not placed:
        return {
            "status": "empty",
            "message": f"No screened cells within {cfg['max_grid_distance_km']} km of a mapped substation.",
            "technology": "wind",
            "zone_id": zone["id"],
            "zone_name": zone["name"],
            "params": cfg,
            "v_rated_mps": v_rated,
            "power_curve": pcurve,
            "selected": None,
            "candidates": [],
            "wake_curve": [],
            "tx_curve": [],
        }

    n_max = len(placed)
    counts = sorted({max(1, int(math.floor(f * n_max + 0.5))) for f in SWEEP_FRACTIONS})
    if n_max >= 4 and len(counts) < 4:
        counts = sorted({1, max(1, n_max // 3), max(2, (2 * n_max) // 3), n_max})

    candidates = [_evaluate_wind_candidate(placed[:n], zone, cfg, c_data) for n in counts]
    selected = _select_candidate(candidates, str(cfg["objective"]))

    wake_curve = [
        {
            "d": d,
            "loss_pct": round(wake_loss_fraction(float(d), max(2, selected["n_turbines"]), c_data) * 100.0, 2),
        }
        for d in range(3, 11)
    ]

    tx_curve = []
    for dist in range(2, 31, 2):
        _, per_mw, _ = connection_cost_mcad(selected["installed_mw"], float(dist), c_data)
        tx_curve.append({"km": dist, "mcad_per_mw": round(per_mw, 3)})

    return {
        "status": "ok",
        "technology": "wind",
        "zone_id": zone["id"],
        "zone_name": zone["name"],
        "params": cfg,
        "max_placed_turbines": n_max,
        "v_rated_mps": v_rated,
        "power_curve": pcurve,
        "selected": selected,
        "candidates": [
            {k: v for k, v in cand.items() if k != "turbines"}
            for cand in candidates
        ],
        "wake_curve": wake_curve,
        "tx_curve": tx_curve,
    }


def _evaluate_solar_candidate(
    target_mw: float,
    eligible_cells: list[tuple[int, dict[str, Any]]],
    zone: dict[str, Any],
    params: dict[str, Any],
    costs: dict[str, Any],
) -> dict[str, Any]:
    s = costs["solar"]
    fin = costs["financial"]
    tracking = str(params["tracking"])
    gcr = float(params["gcr"])
    dc_ac = float(params["dc_ac_ratio"])
    density = solar_density_mw_per_km2(gcr, costs)

    remaining = target_mw
    used_mw = 0.0
    used_area = 0.0
    sum_ghi_mw = 0.0
    sum_slope_mw = 0.0
    sum_grid_mw = 0.0
    selected_indices: list[int] = []

    for idx, cell in eligible_cells:
        if remaining <= 1e-6:
            break
        cell_cap = cell["area_km2"] * density
        take_mw = min(remaining, cell_cap)
        if take_mw <= 0.0:
            continue
        frac = take_mw / cell_cap
        selected_indices.append(idx)
        used_mw += take_mw
        used_area += cell["area_km2"] * frac
        sum_ghi_mw += cell["ghi"] * take_mw
        sum_slope_mw += cell["slope_deg"] * take_mw
        sum_grid_mw += cell["grid_site_km"] * take_mw
        remaining -= take_mw

    mean_ghi = sum_ghi_mw / used_mw
    mean_slope = sum_slope_mw / used_mw
    mean_grid_km = sum_grid_mw / used_mw
    gross_cf = solar_gross_cf(mean_ghi, tracking, dc_ac, costs)
    gross_gwh = used_mw * 8.76 * gross_cf

    shade_loss = solar_shading_loss(gcr, tracking)
    clip_loss = solar_clipping_loss(dc_ac)
    avail_loss = float(s["availability_loss"])
    elec_loss = float(s["electrical_loss"])
    dist_loss = min(0.08, mean_grid_km * float(costs["transmission"]["distance_loss_per_km"]))
    curt_loss = min(0.15, float(s["curtailment_base"]) + float(s["curtailment_per_250mw"]) * (used_mw / 250.0))

    net_factor = (
        (1.0 - shade_loss)
        * (1.0 - clip_loss)
        * (1.0 - avail_loss)
        * (1.0 - elec_loss)
        * (1.0 - dist_loss)
        * (1.0 - curt_loss)
    )
    net_gwh = gross_gwh * net_factor
    net_cf = gross_cf * net_factor

    base_kw = (
        float(s["capex_cad_per_kw_ac_tracker"] if tracking == "single_axis" else s["capex_cad_per_kw_ac_fixed"])
        + ((dc_ac - float(s["dc_ac_ref"])) / 0.1) * float(s["dc_capex_adder_per_0p1_ratio"])
    )
    gen_capex_kw = base_kw * (1.0 + float(s["slope_civil_adder_pct_per_deg"]) * mean_slope)
    gen_capex_mcad = (used_mw * 1000.0 * gen_capex_kw) / 1e6
    tx_capex_mcad, tx_mcad_per_mw, voltage_kv = connection_cost_mcad(used_mw, mean_grid_km, costs)
    opex_mcad_yr = (used_mw * 1000.0 * float(s["fixed_opex_cad_per_kw_yr"])) / 1e6

    crf_val = crf(float(fin["discount_rate"]), int(fin["solar_life_years"]))
    annual_gen_mcad = crf_val * gen_capex_mcad
    annual_tx_mcad = crf_val * tx_capex_mcad
    total_annual_mcad = annual_gen_mcad + annual_tx_mcad + opex_mcad_yr

    net_mwh = net_gwh * 1000.0
    lcoe = (total_annual_mcad * 1e6) / net_mwh if net_mwh > 0 else 9999.0
    mwh_per_1k = 1000.0 / lcoe if lcoe > 0 else 0.0

    return {
        "installed_mw": round(used_mw, 2),
        "used_area_km2": round(used_area, 2),
        "gross_gwh": round(gross_gwh, 2),
        "net_gwh": round(net_gwh, 2),
        "gross_cf_pct": round(gross_cf * 100.0, 2),
        "net_cf_pct": round(net_cf * 100.0, 2),
        "shading_loss_pct": round(shade_loss * 100.0, 2),
        "clipping_loss_pct": round(clip_loss * 100.0, 2),
        "grid_distance_km": round(mean_grid_km, 2),
        "mean_resource": round(mean_ghi, 2),
        "mean_slope_deg": round(mean_slope, 2),
        "voltage_kv": voltage_kv,
        "gen_capex_mcad": round(gen_capex_mcad, 2),
        "tx_capex_mcad": round(tx_capex_mcad, 2),
        "tx_mcad_per_mw": round(tx_mcad_per_mw, 3),
        "opex_mcad_yr": round(opex_mcad_yr, 2),
        "lcoe_cad_mwh": round(lcoe, 2),
        "mwh_per_1k": round(mwh_per_1k, 2),
        "gen_capex_cad_mwh": round((annual_gen_mcad * 1e6) / net_mwh, 2) if net_mwh > 0 else 0.0,
        "tx_capex_cad_mwh": round((annual_tx_mcad * 1e6) / net_mwh, 2) if net_mwh > 0 else 0.0,
        "opex_cad_mwh": round((opex_mcad_yr * 1e6) / net_mwh, 2) if net_mwh > 0 else 0.0,
        "selected_cell_indices": selected_indices,
    }


def optimize_solar_zone(
    zone: dict[str, Any],
    params: dict[str, Any] | None = None,
    costs: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run utility-scale solar sizing and LCOE optimization for a Solar zone."""
    cfg = {**DEFAULT_SOLAR_PARAMS, **(params or {})}
    c_data = costs or load_cost_assumptions()
    max_grid = float(cfg["max_grid_distance_km"])
    eligible = [
        (idx, cell)
        for idx, cell in enumerate(zone["cells"])
        if cell["grid_site_km"] <= max_grid
    ]
    eligible.sort(key=lambda pair: (-_solar_site_score(pair[1]), pair[1]["cell_id"]))

    if not eligible:
        return {
            "status": "empty",
            "message": f"No screened cells within {max_grid} km of a mapped substation.",
            "technology": "solar",
            "zone_id": zone["id"],
            "zone_name": zone["name"],
            "params": cfg,
            "selected": None,
            "candidates": [],
            "monthly_profile": [],
            "shading_curve": [],
            "tx_curve": [],
        }

    density = solar_density_mw_per_km2(float(cfg["gcr"]), c_data)
    avail_mw = sum(c["area_km2"] * density for _, c in eligible)
    cap_max = min(float(cfg["max_capacity_mw"]), avail_mw)

    candidates = [
        _evaluate_solar_candidate(cap_max * frac, eligible, zone, cfg, c_data)
        for frac in SWEEP_FRACTIONS
        if cap_max * frac >= 1.0
    ]
    if not candidates:
        candidates = [_evaluate_solar_candidate(cap_max, eligible, zone, cfg, c_data)]

    selected = _select_candidate(candidates, str(cfg["objective"]))

    months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    weights = c_data["solar"]["monthly_ghi_weights"]
    monthly_profile = [
        {"month": m, "gwh": round(selected["net_gwh"] * w_m, 2)}
        for m, w_m in zip(months, weights)
    ]

    shading_curve = [
        {
            "gcr": round(0.25 + 0.05 * i, 2),
            "loss_pct": round(solar_shading_loss(0.25 + 0.05 * i, str(cfg["tracking"])) * 100.0, 2),
        }
        for i in range(8)
    ]

    tx_curve = []
    for dist in range(2, 31, 2):
        _, per_mw, _ = connection_cost_mcad(selected["installed_mw"], float(dist), c_data)
        tx_curve.append({"km": dist, "mcad_per_mw": round(per_mw, 3)})

    return {
        "status": "ok",
        "technology": "solar",
        "zone_id": zone["id"],
        "zone_name": zone["name"],
        "params": cfg,
        "max_available_mw": round(cap_max, 2),
        "selected": selected,
        "candidates": candidates,
        "monthly_profile": monthly_profile,
        "shading_curve": shading_curve,
        "tx_curve": tx_curve,
    }


def _round_coords(seq: Any, decimals: int = 5) -> list[list[float]]:
    return [[round(float(x), decimals), round(float(y), decimals)] for x, y in seq]


def _simplify_wgs84_rings(geom: Any, tolerance: float = 0.00015) -> list[list[list[float]]]:
    simp = geom.simplify(tolerance, preserve_topology=True)
    if simp.is_empty:
        simp = geom
    if simp.geom_type == "Polygon":
        return [_round_coords(simp.exterior.coords, 5)]
    if simp.geom_type == "MultiPolygon":
        return [_round_coords(poly.exterior.coords, 5) for poly in simp.geoms if not poly.is_empty]
    return []


def _reproject_geom(geom: Any, transformer: Transformer) -> Any:
    """Reproject a Shapely geometry via vectorized coordinate transformation."""
    def _fn(coords: np.ndarray) -> np.ndarray:
        if len(coords) == 0:
            return coords
        xs, ys = transformer.transform(coords[:, 0], coords[:, 1])
        return np.column_stack([xs, ys])

    return shapely.transform(geom, _fn)


def _sample_utm_points_in_cell(
    geom_wgs: Any,
    to_utm: Transformer,
    to_wgs: Transformer,
    step_m: float,
    cell_idx: int,
) -> list[list[Any]]:
    poly_utm = _reproject_geom(geom_wgs, to_utm)
    if not poly_utm.is_valid:
        poly_utm = poly_utm.buffer(0)
    if poly_utm.is_empty:
        return []

    minx, miny, maxx, maxy = poly_utm.bounds
    x0 = math.ceil(minx / step_m) * step_m
    y0 = math.ceil(miny / step_m) * step_m
    prepared = prep(poly_utm)

    utm_pts: list[tuple[float, float]] = []
    x = x0
    while x <= maxx + 1e-6:
        y = y0
        while y <= maxy + 1e-6:
            if prepared.contains(Point(x, y)):
                utm_pts.append((x, y))
            y += step_m
        x += step_m

    if not utm_pts:
        rep = poly_utm.representative_point()
        utm_pts.append((rep.x, rep.y))

    out: list[list[Any]] = []
    for e_m, n_m in utm_pts:
        lon, lat = to_wgs.transform(e_m, n_m)
        out.append([round(lon, 5), round(lat, 5), round(e_m, 1), round(n_m, 1), cell_idx])
    return out


def _bbox_contains(lon: float, lat: float, bbox: tuple[float, float, float, float]) -> bool:
    minx, miny, maxx, maxy = bbox
    return minx <= lon <= maxx and miny <= lat <= maxy


def _clip_lines_to_bbox(lines_list: list[dict[str, Any]], bbox: tuple[float, float, float, float]) -> list[dict[str, Any]]:
    from shapely.geometry import box

    clip_box = box(*bbox)
    out: list[dict[str, Any]] = []
    for item in lines_list:
        geom = item["geom"].intersection(clip_box)
        if geom.is_empty:
            continue
        geom = geom.simplify(0.0008, preserve_topology=True)
        segs: list[list[list[float]]] = []
        if geom.geom_type == "LineString":
            segs = [_round_coords(geom.coords, 4)]
        elif geom.geom_type in {"MultiLineString", "GeometryCollection"}:
            for part in geom.geoms:
                if part.geom_type == "LineString" and len(part.coords) >= 2:
                    segs.append(_round_coords(part.coords, 4))
        if segs:
            out.append({"name": item["name"], "band": item["band"], "segs": segs})
    return out


def _load_grid_context(root: Path = ROOT) -> dict[str, dict[str, Any]]:
    """Load real transmission lines and substations clipped to each study region."""
    to_wgs = Transformer.from_crs(UTM_CRS, WGS84_CRS, always_xy=True)
    raw_lines: list[dict[str, Any]] = []
    raw_subs: list[tuple[float, float, str, str, str]] = []  # lon, lat, name, kind, region_hint

    for snap_path, default_band, hint in [
        (root / "data/snapshots/hydro_lines.geojson", "Hydro One", "all"),
        (root / "data/snapshots/sw-ontario-osm-hv-lines.geojson", "OSM HV", "sw_ontario"),
    ]:
        if snap_path.is_file():
            gj = json.loads(snap_path.read_text(encoding="utf-8"))
            for feat in gj.get("features", []):
                props = feat.get("properties") or {}
                raw_lines.append({
                    "geom": shape(feat["geometry"]),
                    "name": str(props.get("name") or props.get("type") or default_band),
                    "band": str(props.get("voltage_band") or props.get("type") or default_band),
                    "hint": hint,
                })

    sites_path = root / "data/snapshots/hydro_sites.geojson"
    if sites_path.is_file():
        gj = json.loads(sites_path.read_text(encoding="utf-8"))
        for feat in gj.get("features", []):
            lon, lat = feat["geometry"]["coordinates"][:2]
            props = feat.get("properties") or {}
            name = str(props.get("source_description") or props.get("type") or "Hydro Station")
            raw_subs.append((float(lon), float(lat), name, str(props.get("type") or "Hydro Station"), "all"))

    # Merge optional local OSM substation/line GeoPackages if present (gracefully skipped on fresh clone)
    for reg, gpkg_rel in [
        ("sw_ontario", "data/screening/prepared/sw_ontario/osm_sw_ontario.gpkg"),
        ("central_shield", "data/screening/prepared/central_shield/osm_central_shield.gpkg"),
    ]:
        gpkg = root / gpkg_rel
        if not gpkg.is_file():
            continue
        try:
            import pyogrio

            sub_gdf = pyogrio.read_dataframe(gpkg, layer="substation_points")
            for _, row in sub_gdf.iterrows():
                pt_wgs = _reproject_geom(row.geometry, to_wgs)
                raw_subs.append((pt_wgs.x, pt_wgs.y, "OSM Substation", "OSM Substation", reg))

            if reg == "central_shield":
                line_gdf = pyogrio.read_dataframe(gpkg, layer="power_lines")
                for _, row in line_gdf.iterrows():
                    geom_wgs = _reproject_geom(row.geometry, to_wgs)
                    volt = str(row.get("osm_voltage") or "OSM Power Line")
                    raw_lines.append({"geom": geom_wgs, "name": f"OSM Power Line ({volt})", "band": volt, "hint": reg})
        except Exception:
            pass

    context: dict[str, dict[str, Any]] = {}
    for reg, bbox in REGION_BBOX.items():
        reg_lines = [ln for ln in raw_lines if ln["hint"] in ("all", reg)]
        clipped_lines = _clip_lines_to_bbox(reg_lines, bbox)

        dedup_subs: list[list[Any]] = []
        seen_cells: set[tuple[int, int]] = set()
        # Keep Hydro stations first (richer names), then OSM substations
        for lon, lat, name, kind, hint in raw_subs:
            if hint not in ("all", reg) or not _bbox_contains(lon, lat, bbox):
                continue
            key = (round(lon * 650), round(lat * 650))
            if key in seen_cells:
                continue
            seen_cells.add(key)
            dedup_subs.append([round(lon, 5), round(lat, 5), name, kind])

        context[reg] = {"lines": clipped_lines, "substations": dedup_subs}
    return context


def _assemble_zone(
    zone_id: str,
    zone_name: str,
    region: str,
    region_label: str,
    technology: str,
    scenario: str,
    rez_label: str,
    records: list[tuple[dict[str, str], Any]],
    to_utm: Transformer,
    to_wgs: Transformer,
    substations: list[list[Any]],
) -> dict[str, Any]:
    total_area = sum(float(r["area_km2"]) for r, _ in records)
    step_m = 180.0 if total_area < 30.0 else 260.0

    cells: list[dict[str, Any]] = []
    wind_points: list[list[Any]] = []
    counties: set[str] = set()
    min_lon, min_lat, max_lon, max_lat = 180.0, 90.0, -180.0, -90.0
    sum_w_area, sum_g_area, sum_s_area, sum_gs_area = 0.0, 0.0, 0.0, 0.0
    sum_lon_area, sum_lat_area = 0.0, 0.0

    for idx, (row, geom) in enumerate(records):
        area = float(row["area_km2"])
        w_mps = float(row["wind_mean_mps"])
        ghi = float(row["solar_ghi_kwh_m2_day"])
        slope = float(row["slope_mean_deg"])
        gs_km = float(row["nearest_grid_site_km"])
        gl_km = float(row["nearest_grid_line_km"])
        lon_c = float(row["longitude"])
        lat_c = float(row["latitude"])
        muni = str(row["municipality"])
        upper = str(row["upper_tier_municipality"] or muni)
        counties.add(upper)

        rings = _simplify_wgs84_rings(geom)
        bx0, by0, bx1, by1 = geom.bounds
        min_lon = min(min_lon, bx0)
        min_lat = min(min_lat, by0)
        max_lon = max(max_lon, bx1)
        max_lat = max(max_lat, by1)

        cells.append({
            "cell_id": row["cell_id"],
            "area_km2": round(area, 5),
            "wind_mps": round(w_mps, 3),
            "ghi": round(ghi, 3),
            "slope_deg": round(slope, 3),
            "grid_site_km": round(gs_km, 3),
            "grid_line_km": round(gl_km, 3),
            "lon": round(lon_c, 5),
            "lat": round(lat_c, 5),
            "muni": muni,
            "upper": upper,
            "rings": rings,
        })

        sum_w_area += w_mps * area
        sum_g_area += ghi * area
        sum_s_area += slope * area
        sum_gs_area += gs_km * area
        sum_lon_area += lon_c * area
        sum_lat_area += lat_c * area

        if technology == "wind":
            wind_points.extend(_sample_utm_points_in_cell(geom, to_utm, to_wgs, step_m, idx))

    c_lon = sum_lon_area / total_area
    c_lat = sum_lat_area / total_area
    ce, cn = to_utm.transform(c_lon, c_lat)

    nearest_sub = None
    best_dist = float("inf")
    for sub in substations:
        se, sn = to_utm.transform(sub[0], sub[1])
        d = math.hypot(se - ce, sn - cn)
        if d < best_dist:
            best_dist = d
            nearest_sub = [sub[0], sub[1], sub[2]]

    return {
        "id": zone_id,
        "name": zone_name,
        "region": region,
        "region_label": region_label,
        "technology": technology,
        "scenario": scenario,
        "rez_label": rez_label,
        "area_km2": round(total_area, 2),
        "cell_count": len(cells),
        "counties": sorted(counties),
        "mean_wind_mps": round(sum_w_area / total_area, 2),
        "mean_ghi": round(sum_g_area / total_area, 2),
        "mean_slope_deg": round(sum_s_area / total_area, 2),
        "mean_grid_site_km": round(sum_gs_area / total_area, 2),
        "bounds": [[round(min_lat, 5), round(min_lon, 5)], [round(max_lat, 5), round(max_lon, 5)]],
        "nearest_substation": nearest_sub,
        "cells": cells,
        "wind_points": wind_points,
    }


def build_zone_catalog(root: Path = ROOT) -> dict[str, Any]:
    """Build the full catalog of real Ontario Wind & Solar HDBSCAN zones."""
    to_utm = Transformer.from_crs(WGS84_CRS, UTM_CRS, always_xy=True)
    to_wgs = Transformer.from_crs(UTM_CRS, WGS84_CRS, always_xy=True)
    grid_context = _load_grid_context(root)

    zones: list[dict[str, Any]] = []
    for src in RUN_SOURCES:
        run_dir = root / src["dir"]
        csv_path = run_dir / "Location Clusters.csv"
        cells_path = run_dir / "cells.geojson"
        if not csv_path.is_file() or not cells_path.is_file():
            continue

        gj = json.loads(cells_path.read_text(encoding="utf-8"))
        geom_by_cell = {f["properties"]["cell_id"]: shape(f["geometry"]) for f in gj["features"]}
        with csv_path.open(encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))

        by_rez: dict[str, list[tuple[dict[str, str], Any]]] = {}
        all_records: list[tuple[dict[str, str], Any]] = []
        agg_records: list[tuple[dict[str, str], Any]] = []
        for row in rows:
            cid = row["cell_id"]
            if cid not in geom_by_cell:
                continue
            pair = (row, geom_by_cell[cid])
            rid = row["hdbscan_rez_id"]
            if rid != "OUTLIER" or src.get("include_outliers") or src.get("include_outliers_in_aggregate"):
                agg_records.append(pair)
            if rid != "OUTLIER" or src.get("include_outliers"):
                all_records.append(pair)
                by_rez.setdefault(rid, []).append(pair)

        subs = grid_context[src["region"]]["substations"]

        if src.get("include_aggregate") and agg_records:
            zones.append(
                _assemble_zone(
                    zone_id=src["aggregate_id"],
                    zone_name=f"{src['aggregate_name']} ({sum(float(r['area_km2']) for r, _ in agg_records):.2f} km²)",
                    region=src["region"],
                    region_label=src["region_label"],
                    technology=src["technology"],
                    scenario=src["scenario"],
                    rez_label="All Screened",
                    records=agg_records,
                    to_utm=to_utm,
                    to_wgs=to_wgs,
                    substations=subs,
                )
            )

        if src.get("only_aggregate"):
            continue

        sorted_rez = sorted(
            by_rez.items(),
            key=lambda kv: -sum(float(r["area_km2"]) for r, _ in kv[1]),
        )
        for rid, recs in sorted_rez:
            area = sum(float(r["area_km2"]) for r, _ in recs)
            counties = sorted({str(r["upper_tier_municipality"] or r["municipality"]) for r, _ in recs})
            county_short = counties[0].replace("COUNTY OF ", "").replace("REGIONAL MUNICIPALITY OF ", "").replace("DISTRICT MUNICIPALITY OF ", "").title()
            if len(counties) > 1:
                county_short += f" +{len(counties) - 1}"
            scen_tag = f" ({src['scenario']})" if src["scenario"] != "Baseline" else ""
            zname = f"{src['region_label']}{scen_tag} · REZ {rid} — {county_short} ({area:.2f} km²)"
            zones.append(
                _assemble_zone(
                    zone_id=f"{src['prefix']}_rez_{rid}",
                    zone_name=zname,
                    region=src["region"],
                    region_label=src["region_label"],
                    technology=src["technology"],
                    scenario=src["scenario"],
                    rez_label=f"REZ {rid}",
                    records=recs,
                    to_utm=to_utm,
                    to_wgs=to_wgs,
                    substations=subs,
                )
            )

    return {"zones": zones, "grid": grid_context}


def compute_all_zones_summary(
    catalog: dict[str, Any],
    costs: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Compute default Wind or Solar LCOE summary across every zone in the catalog."""
    c_data = costs or load_cost_assumptions()
    rows: list[dict[str, Any]] = []
    for zone in catalog["zones"]:
        res = (
            optimize_wind_zone(zone, DEFAULT_WIND_PARAMS, c_data)
            if zone["technology"] == "wind"
            else optimize_solar_zone(zone, DEFAULT_SOLAR_PARAMS, c_data)
        )
        sel = res.get("selected")
        if not sel:
            continue
        rows.append({
            "zone_id": zone["id"],
            "zone_name": zone["name"],
            "region": zone["region_label"],
            "technology": zone["technology"].title(),
            "scenario": zone["scenario"],
            "area_km2": zone["area_km2"],
            "installed_mw": sel["installed_mw"],
            "net_gwh": sel["net_gwh"],
            "net_cf_pct": sel["net_cf_pct"],
            "loss_pct": sel.get("wake_loss_pct", sel.get("shading_loss_pct", 0.0)),
            "grid_distance_km": sel["grid_distance_km"],
            "voltage_kv": sel["voltage_kv"],
            "lcoe_cad_mwh": sel["lcoe_cad_mwh"],
            "mwh_per_1k": sel["mwh_per_1k"],
        })
    rows.sort(key=lambda r: (r["technology"], r["lcoe_cad_mwh"]))
    return rows
