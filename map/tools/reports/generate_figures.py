#!/usr/bin/env python3
"""Generate publication-quality 200 DPI figures for the ENG 4000 Fall Final Report."""
from __future__ import annotations

import csv
import datetime as dt
from pathlib import Path
import sys

import matplotlib
matplotlib.use("Agg")
from matplotlib.colors import ListedColormap
import matplotlib.patches as mpatches
import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from tools.optimizer.engine import (  # noqa: E402
    build_zone_catalog,
    load_cost_assumptions,
    optimize_wind_zone,
)

FIG_DIR = ROOT / "outputs/reports/figures"


def _setup_style() -> None:
    plt.rcParams.update({
        "font.family": "sans-serif",
        "font.sans-serif": ["DejaVu Sans", "Arial", "Helvetica"],
        "font.size": 9.5,
        "axes.edgecolor": "#475569",
        "axes.linewidth": 0.9,
        "figure.facecolor": "#ffffff",
        "axes.facecolor": "#ffffff",
    })


def generate_architecture_diagram(out_path: Path) -> None:
    """Render Figure 3.1: 7-Subsystem Architecture & ICD Bus Diagram."""
    fig, ax = plt.subplots(figsize=(11.8, 6.6), dpi=200)
    ax.set_xlim(0, 102)
    ax.set_ylim(0, 66)
    ax.axis("off")

    ax.text(
        51, 63.5,
        "Ontario Wind & Solar REZ Tool — 7-Subsystem Architecture & Interface Bus",
        ha="center", va="center", fontsize=12.5, fontweight="bold", color="#0f294f",
    )

    def draw_box(x, y, w, h, title, body, fc, ec, title_c="#0f294f"):
        rect = mpatches.FancyBboxPatch(
            (x, y), w, h, boxstyle="round,pad=0.45,rounding_size=0.9",
            facecolor=fc, edgecolor=ec, linewidth=1.4,
        )
        ax.add_patch(rect)
        ax.text(x + w / 2, y + h - 1.4, title, ha="center", va="top", fontsize=8.1, fontweight="bold", color=title_c)
        ax.text(x + w / 2, y + h / 2 - 1.2, body, ha="center", va="center", fontsize=7.0, color="#1e293b", linespacing=1.26)

    # Row 1: Subsystems 1, 2, 3 (y=44..59)
    draw_box(
        2.0, 44.0, 29.0, 15.0,
        "1. Data Preparation & Governance",
        "Public GIS, Geofabrik OSM PBF, ODB v3,\nMRDEM 30m, GWA/GSA, WCO (Sep 2025)\n-> Provenance Register & SHA-256",
        "#eff6ff", "#2563eb",
    )
    draw_box(
        36.5, 44.0, 29.0, 15.0,
        "2. Land Screening",
        "250m Provincial (EPSG:10820) &\n50m OSM Hybrid (EPSG:26917)\n-> Red/Amber/Green + Explorer HTML",
        "#f0fdf4", "#15803d",
    )
    draw_box(
        71.0, 44.0, 29.0, 15.0,
        "3. Wind & Solar Assessment",
        "HDBSCAN 43 REZs (>=5 / >=25 ha)\nV1 Shear/Weibull & PV Tracker Yield\nWinter: Hourly ERA5 / NASA POWER",
        "#fefce8", "#ca8a04",
    )

    # Horizontal ICD Bus (y=34..38.5)
    bus = mpatches.FancyBboxPatch(
        (2.0, 34.0), 98.0, 4.3, boxstyle="round,pad=0.25,rounding_size=0.6",
        facecolor="#e2e8f0", edgecolor="#475569", linewidth=1.1,
    )
    ax.add_patch(bus)
    ax.text(
        51.0, 36.15,
        "Verified Interface Contracts (ICD-1..6): EPSG:26917 GeoPackages/GeoTIFFs | 43-Zone HDBSCAN CSV/GeoJSON | JSON Cost & Status Contracts",
        ha="center", va="center", fontsize=7.5, fontweight="bold", color="#0f294f",
    )

    # Row 2: Subsystems 4, 5, 6, 7 (y=13..28)
    draw_box(
        2.0, 13.0, 22.8, 15.0,
        "4. Connection Comparison",
        "Hydro One / LIO / OSM Lines\nNearest Substation Tie-In\nShared Corridors <= 15 km",
        "#f0fdf4", "#15803d",
    )
    draw_box(
        27.0, 13.0, 22.8, 15.0,
        "5. Electrical Analysis",
        "V1 Voltage Tiers (115/230/500 kV)\n0.04%/km Line Loss\nWinter: Combined Flow Checks",
        "#fdf2f8", "#be185d",
    )
    draw_box(
        52.0, 13.0, 22.8, 15.0,
        "6. Cost & Scenario Cases",
        "V1 LCOE (CAD/MWh, MWh/$1k)\nStrict vs. No-550m Sensitivity\nWinter: 2025 ATB & Shared Costs",
        "#fefce8", "#ca8a04",
    )
    draw_box(
        77.0, 13.0, 22.8, 15.0,
        "7. Viewers & V&V Gate",
        "Main Map, Explorer (7.82 MB)\nV1 Optimizer (3.34 MB)\n125-File Guard + Python/JSC Tests",
        "#f5f3ff", "#7e22ce",
    )

    # Bottom Cross-Cutting Controls Banner (y=1.5..9.0)
    draw_box(
        2.0, 1.5, 98.0, 7.8,
        "Cross-Cutting Controls & Ethical Guardrails",
        "DATA-01..03 Public-Only Provenance   |   UNC-01..02 Explicit Limits & Sensitivity   |   REP-01..02 SHA-256 Reproducibility   |   SAFE-01 Preliminary Screening Only",
        "#f8fafc", "#475569",
    )

    arrow_kw = dict(arrowstyle="-|>,head_width=0.42,head_length=0.65", color="#334155", lw=1.35)
    # Row 1 horizontal arrows
    ax.annotate("", xy=(35.9, 51.5), xytext=(31.6, 51.5), arrowprops=arrow_kw)
    ax.text(33.75, 53.0, "ICD-1", ha="center", va="bottom", fontsize=7.0, fontweight="bold", color="#334155")
    ax.annotate("", xy=(70.4, 51.5), xytext=(66.1, 51.5), arrowprops=arrow_kw)
    ax.text(68.25, 53.0, "ICD-2", ha="center", va="bottom", fontsize=7.0, fontweight="bold", color="#334155")

    # Vertical connections Row 1 -> ICD Bus
    for cx, lbl in ((16.5, "Metadata"), (51.0, "Bitmasks / REZs"), (85.5, "Yield / MW")):
        ax.annotate("", xy=(cx, 38.7), xytext=(cx, 43.4), arrowprops=arrow_kw)
        ax.text(cx + 0.9, 41.1, lbl, ha="left", va="center", fontsize=6.8, color="#475569")

    # Vertical connections ICD Bus -> Row 2
    for cx, lbl in ((13.4, "ICD-4"), (38.4, "Flow"), (63.4, "Assump."), (88.4, "ICD-5 / 6")):
        ax.annotate("", xy=(cx, 28.6), xytext=(cx, 33.6), arrowprops=arrow_kw)
        ax.text(cx + 0.8, 31.1, lbl, ha="left", va="center", fontsize=6.8, color="#475569")

    # Row 2 horizontal arrows
    for x0, x1 in ((25.3, 26.5), (50.3, 51.5), (75.3, 76.5)):
        ax.annotate("", xy=(x1, 20.5), xytext=(x0, 20.5), arrowprops=arrow_kw)

    fig.tight_layout()
    fig.savefig(out_path, dpi=200, bbox_inches="tight", pad_inches=0.16)
    plt.close(fig)


def generate_optimizer_figure(out_path: Path) -> None:
    """Render Figure 4.1: Real-Data V1 Optimizer Physics & LCOE Trade-Off Charts."""
    costs = load_cost_assumptions()
    catalog = build_zone_catalog(ROOT)
    by_id = {z["id"]: z for z in catalog["zones"]}
    res = optimize_wind_zone(by_id["sw_wind_no550m_rez_1"], None, costs)

    with (ROOT / "outputs/optimizer/All Zones Screening LCOE Summary.csv").open(encoding="utf-8") as handle:
        summary_rows = list(csv.DictReader(handle))

    fig, axes = plt.subplots(2, 2, figsize=(11.2, 7.6), dpi=200)
    fig.suptitle(
        "V1 Renewable Energy Zone Optimizer — Verified Real-Data Outputs & Trade-Off Curves",
        fontsize=12.5, fontweight="bold", color="#0f294f", y=0.98,
    )

    ax = axes[0, 0]
    vx = [p["v"] for p in res["power_curve"]]
    py = [p["p"] for p in res["power_curve"]]
    ax.plot(vx, py, color="#1d4ed8", lw=2.2)
    ax.axvline(res["v_rated_mps"], color="#ea580c", ls="--", lw=1.3, label=f"V_rated = {res['v_rated_mps']:.1f} m/s")
    ax.set_title("(a) Wind Turbine Power Curve (5.0 MW, D = 160 m)", fontsize=10, fontweight="bold", color="#0f294f")
    ax.set_xlabel("Wind Speed (m/s)")
    ax.set_ylabel("Power Output (MW)")
    ax.set_xlim(0, 26)
    ax.set_ylim(-0.2, 5.5)
    ax.grid(True, alpha=0.35)
    ax.legend(loc="lower right", fontsize=8.5)

    ax = axes[0, 1]
    dx = [p["d"] for p in res["wake_curve"]]
    wy = [p["loss_pct"] for p in res["wake_curve"]]
    ax.plot(dx, wy, marker="o", color="#1d4ed8", lw=2.0, markersize=5)
    sel_w = res["selected"]["wake_loss_pct"]
    ax.scatter([7], [sel_w], color="#ea580c", s=70, zorder=5)
    ax.annotate(
        f"Selected: 7D\nWake loss: {sel_w:.2f}%",
        xy=(7, sel_w), xytext=(7.4, sel_w + 3.2),
        arrowprops=dict(arrowstyle="->", color="#ea580c", lw=1.2),
        fontsize=8.5, fontweight="bold",
        bbox=dict(boxstyle="round,pad=0.3", fc="#fff7ed", ec="#ea580c"),
    )
    ax.set_title("(b) Array Wake Loss vs. Turbine Spacing", fontsize=10, fontweight="bold", color="#0f294f")
    ax.set_xlabel("Turbine Spacing (Rotor Diameters, D)")
    ax.set_ylabel("Wake Power Loss (%)")
    ax.set_xticks(dx)
    ax.set_xticklabels([f"{d}D" for d in dx])
    ax.set_ylim(0, max(wy) * 1.15)
    ax.grid(True, alpha=0.35)

    ax = axes[1, 0]
    cx = [c["net_gwh"] for c in res["candidates"]]
    cy = [c["lcoe_cad_mwh"] for c in res["candidates"]]
    ax.plot(cx, cy, marker="o", color="#1d4ed8", lw=2.0, markersize=5.5)
    sel = res["selected"]
    ax.scatter([sel["net_gwh"]], [sel["lcoe_cad_mwh"]], color="#ea580c", s=80, zorder=5)
    ax.annotate(
        f"Optimum: {sel['installed_mw']:.0f} MW ({sel['n_turbines']} T)\n{sel['net_gwh']:.1f} GWh/yr | {sel['lcoe_cad_mwh']:.2f} CAD/MWh",
        xy=(sel["net_gwh"], sel["lcoe_cad_mwh"]),
        xytext=(sel["net_gwh"] + 75, sel["lcoe_cad_mwh"] - 1.5),
        arrowprops=dict(arrowstyle="->", color="#ea580c", lw=1.2),
        fontsize=8.2, fontweight="bold",
        bbox=dict(boxstyle="round,pad=0.3", fc="#fff7ed", ec="#ea580c"),
    )
    ax.set_title("(c) SW Ontario Wind REZ 1 (No-550m): LCOE vs. Net Energy", fontsize=10, fontweight="bold", color="#0f294f")
    ax.set_xlabel("Net Annual Energy (GWh/year)")
    ax.set_ylabel("Screening LCOE (CAD/MWh)")
    ax.set_ylim(min(cy) - 2.5, max(cy) + 2.0)
    ax.grid(True, alpha=0.35)

    ax = axes[1, 1]
    wind_top = [r for r in summary_rows if r["technology"] == "Wind" and r["zone_id"] != "sw_wind_no550m_all"][:5]
    solar_top = [r for r in summary_rows if r["technology"] == "Solar"][:5]
    bars = wind_top + solar_top
    labels = [
        r["zone_id"]
        .replace("sw_wind_no550m_", "SW Wind ")
        .replace("cs_wind_no550m_", "CS Wind ")
        .replace("sw_solar_", "SW Solar ")
        .replace("cs_solar_", "CS Solar ")
        .replace("_", " ").upper()
        for r in bars
    ]
    vals = [float(r["lcoe_cad_mwh"]) for r in bars]
    colors = ["#2563eb" if r["technology"] == "Wind" else "#f59e0b" for r in bars]
    y_pos = np.arange(len(bars))
    ax.barh(y_pos, vals, color=colors, edgecolor="#334155", linewidth=0.6)
    ax.set_yticks(y_pos)
    ax.set_yticklabels(labels, fontsize=8.0)
    ax.invert_yaxis()
    for yp, v in zip(y_pos, vals):
        ax.text(v + 1.5, yp, f"${v:.1f}", va="center", fontsize=7.8, fontweight="bold", color="#1e293b")
    ax.set_xlim(0, max(vals) * 1.18)
    ax.set_title("(d) Top 5 Wind (No-550m) & Top 5 Solar REZs by LCOE", fontsize=10, fontweight="bold", color="#0f294f")
    ax.set_xlabel("Screening LCOE (CAD/MWh)")
    ax.grid(True, axis="x", alpha=0.35)

    fig.tight_layout(rect=[0, 0, 1, 0.95])
    fig.savefig(out_path, dpi=200, bbox_inches="tight", pad_inches=0.18)
    plt.close(fig)


def generate_wbs_diagram(out_path: Path) -> None:
    """Render Figure 7.1: Updated Group 17 WBS (WP-01 to WP-07, T01-T20, 888 Hours)."""
    fig, ax = plt.subplots(figsize=(12.2, 6.5), dpi=200)
    ax.set_xlim(0, 105)
    ax.set_ylim(0, 64)
    ax.axis("off")

    ax.text(
        52.5, 61.5,
        "Updated Work Breakdown Structure (WBS) — ENG 4000 Group 17 (888 Planned Hours)",
        ha="center", va="center", fontsize=12.2, fontweight="bold", color="#0f294f",
    )

    def box(x, y, w, h, title, body, fc, ec, title_sz=7.1, body_sz=6.4):
        ax.add_patch(mpatches.FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.3,rounding_size=0.7", fc=fc, ec=ec, lw=1.25))
        ax.text(x + w / 2, y + h - 1.0, title, ha="center", va="top", fontsize=title_sz, fontweight="bold", color="#0f294f")
        if body:
            ax.text(x + w / 2, y + h / 2 - 1.1, body, ha="center", va="center", fontsize=body_sz, color="#1e293b", linespacing=1.22)

    box(33.5, 51.5, 38.0, 6.2, "Ontario Wind & Solar REZ Tool (Concept C)", "ENG 4000 Group 17 · 7 Work Packages · T01–T20 (888 Est. Hrs)", "#dbeafe", "#1d4ed8", title_sz=8.2, body_sz=7.0)

    cols = [
        ("WP-01 (48 h)", "Requirements & Scope\n[Complete]", "#dcfce7", "#15803d", [
            ("T01 [Done]", "Problem Statement\n& Scope Notes", "#dcfce7", "#15803d"),
            ("T02 [Done]", "27-Req Baseline\n& Traceability", "#dcfce7", "#15803d"),
        ]),
        ("WP-02 (80 h)", "Research & Data\n[Complete]", "#dcfce7", "#15803d", [
            ("T03 [Done]", "IESO, Midgard\n& AEMO Studies", "#dcfce7", "#15803d"),
            ("T04* [Done]", "Public Data Check\n+ OSM Hybrid Fix*", "#fef9c3", "#ca8a04"),
        ]),
        ("WP-03 (130 h)", "Wind & Solar Cases\n[In Progress]", "#fef9c3", "#ca8a04", [
            ("T05* [Fall V1]", "Wind Case & 50m\nNo-550m Screen*", "#fef9c3", "#ca8a04"),
            ("T06* [Fall V1]", "Solar Case & 50m\nPatch Clusters*", "#fef9c3", "#ca8a04"),
            ("T07 [Winter]", "Hourly ERA5/NASA\nAlignment", "#f3e8ff", "#7e22ce"),
        ]),
        ("WP-04 (150 h)", "Grid & Cost Cases\n[In Progress]", "#fef9c3", "#ca8a04", [
            ("T08 [Done]", "Public Grid &\nSubstation Context", "#dcfce7", "#15803d"),
            ("T09 [Active]", "Routes & Shared\nCorridors <= 15km", "#fef9c3", "#ca8a04"),
            ("T10–T11 [Win]", "Flow Checks & 2025\nATB Shared Cost", "#f3e8ff", "#7e22ce"),
        ]),
        ("WP-05 (220 h)", "GIS & Integration\n[In Progress]", "#fef9c3", "#ca8a04", [
            ("T12* [Done]", "50m GIS Screen &\nExplorer HTML*", "#dcfce7", "#15803d"),
            ("T13* [V1 Done]", "V1 Optimizer* Done\nV2 Hourly (Winter)", "#fef9c3", "#ca8a04"),
            ("T14 [Winter]", "Final Code Freeze\n& Full Integration", "#f3e8ff", "#7e22ce"),
        ]),
        ("WP-06 (160 h)", "Testing & Review\n[Winter V&V]", "#f3e8ff", "#7e22ce", [
            ("T15 [Winter]", "Formal VT-01..12\nTests (Feb 15–Mar 19)", "#f3e8ff", "#7e22ce"),
            ("T16 [Winter]", "Review, Parity & Fixes\n(Mar 22–Apr 9)", "#f3e8ff", "#7e22ce"),
        ]),
        ("WP-07 (100 h)", "PM & Reporting\n[Ongoing]", "#e0f2fe", "#0284c7", [
            ("T17–T18 [Done]", "Meetings, PR1, Mini\n& Fall Final Report", "#dcfce7", "#15803d"),
            ("T19–T20 [Win]", "Winter Reports &\nCapstone Day (Apr 23)", "#f3e8ff", "#7e22ce"),
        ]),
    ]

    xs = [1.8, 16.3, 30.8, 45.3, 59.8, 74.3, 88.8]
    w_col = 13.2
    for x, (t1, s1, fc1, ec1, children) in zip(xs, cols):
        cx = x + w_col / 2
        ax.plot([52.5, cx], [51.5, 45.8], color="#64748b", lw=1.0)
        box(x, 38.8, w_col, 7.0, t1, s1, fc1, ec1)
        y_curr = 27.5
        for tid, tbody, fcc, ecc in children:
            ax.plot([cx, cx], [y_curr + 8.4, y_curr + 11.3], color="#64748b", lw=0.9)
            box(x, y_curr, w_col, 8.4, tid, tbody, fcc, ecc)
            y_curr -= 10.8

    legend_items = [
        mpatches.Patch(fc="#dcfce7", ec="#15803d", label="Completed in Fall (Verified)"),
        mpatches.Patch(fc="#fef9c3", ec="#ca8a04", label="Active / *Expanded Fall V1 (OSM Fix, Explorer, V1 Optimizer)"),
        mpatches.Patch(fc="#f3e8ff", ec="#7e22ce", label="Scheduled Winter Work (Jan–Apr 2027)"),
    ]
    ax.legend(handles=legend_items, loc="lower center", ncol=3, fontsize=8.0, frameon=True, bbox_to_anchor=(0.5, -0.02))
    fig.tight_layout()
    fig.savefig(out_path, dpi=200, bbox_inches="tight", pad_inches=0.16)
    plt.close(fig)


def _date_to_month_pos(year: int, month: int, day: int) -> float:
    """Convert a calendar date between Sep 2026 and May 2027 to fractional axis months."""
    month_days = {
        (2026, 9): (0, 30),
        (2026, 10): (1, 31),
        (2026, 11): (2, 30),
        (2026, 12): (3, 31),
        (2027, 1): (4, 31),
        (2027, 2): (5, 28),
        (2027, 3): (6, 31),
        (2027, 4): (7, 30),
        (2027, 5): (8, 31),
    }
    idx, days = month_days[(year, month)]
    return idx + (day - 1) / days


def generate_gantt_chart(out_path: Path) -> None:
    """Render Figure 7.2: Exact Group 17 Gantt Schedule (Gantt_chart.xlsx) with Fall Updates."""
    p = _date_to_month_pos
    tasks = [
        ("WP-01 (T01–T02): Problem, Scope & 27 Reqs", p(2026, 9, 21), p(2026, 11, 10), "done", False),
        ("WP-02 (T03–T04*): Research, Public Data & OSM*", p(2026, 9, 21), p(2026, 12, 4), "done", True),
        ("WP-03 (T05–T06*): Wind/Solar 50m Screening & Cases", p(2026, 11, 9), p(2026, 12, 18), "active", False),
        ("WP-03 (T07): Hourly Wind/Solar Comparison", p(2027, 1, 8), p(2027, 2, 5), "winter", False),
        ("WP-04 (T08–T09): Grid Context & Connection Routes", p(2026, 11, 9), p(2027, 2, 5), "active", False),
        ("WP-04 (T10–T11): Electrical Flow & Shared Costs", p(2027, 2, 8), p(2027, 3, 12), "winter", True),
        ("WP-05 (T12*): 50m GIS Pipeline & Explorer*", p(2026, 11, 9), p(2026, 12, 4), "done", True),
        ("WP-05 (T13*): V1 Optimizer* Done; V2 Hourly", p(2026, 12, 5), p(2027, 2, 5), "active", True),
        ("WP-05 (T14): Final Tool Integration", p(2027, 2, 8), p(2027, 3, 12), "winter", True),
        ("WP-06 (T15–T16): Formal V&V (VT-01..12) & Fixes", p(2027, 2, 15), p(2027, 4, 9), "winter", True),
        ("WP-07 (T17–T18): Meetings, PR1, Mini & Fall Final", p(2026, 9, 21), p(2026, 12, 6), "done", True),
        ("WP-07 (T19–T20): Winter Reports & Capstone Day", p(2027, 1, 8), p(2027, 4, 23), "winter", False),
    ]

    fig, ax = plt.subplots(figsize=(11.6, 6.4), dpi=200)
    y_pos = np.arange(len(tasks))

    for i, (label, start, end, state, crit) in enumerate(tasks):
        dur = max(0.08, end - start)
        if state == "done":
            fc = "#15803d"
        elif state == "active":
            fc = "#d97706"
        else:
            fc = "#dc2626" if crit else "#2563eb"
        ec = "#991b1b" if crit else "#1e293b"
        lw = 1.6 if crit else 0.9
        ax.barh(i, dur, left=start, height=0.58, color=fc, edgecolor=ec, linewidth=lw, alpha=0.88)
        status_txt = "Done" if state == "done" else ("Active / Early V1" if state == "active" else ("Critical Path" if crit else "Planned"))
        ax.text(end + 0.08, i, status_txt, va="center", fontsize=7.5, color="#0f172a", fontweight="bold" if crit else "normal")

    # Staggered milestone labels in header band (two clean rows above bars)
    milestones = [
        (p(2026, 11, 8), "Nov 8\nPR1", "#0f294f", "center", 0.0, -0.72),
        (p(2026, 12, 6), "Dec 4–6\nFall Final", "#15803d", "center", 0.0, -0.72),
        (p(2027, 2, 12), "Feb 12\nWin. Review", "#1d4ed8", "right", -0.05, -0.72),
        (p(2027, 3, 12), "Mar 12\nInt. Freeze", "#b91c1c", "center", 0.0, -1.62),
        (p(2027, 4, 9), "Apr 9\nV&V Done", "#b91c1c", "center", 0.0, -0.72),
        (p(2027, 4, 23), "Apr 23\nCapstone", "#7e22ce", "center", 0.0, -1.62),
    ]
    for mx, mlabel, mc, ha_val, dx_off, y_lbl in milestones:
        ax.axvline(mx, color=mc, ls="--", lw=1.1, alpha=0.72)
        ax.text(mx + dx_off, y_lbl, mlabel, ha=ha_val, va="bottom", fontsize=7.3, fontweight="bold", color=mc, clip_on=False)

    ax.set_yticks(y_pos)
    ax.set_yticklabels([t[0] for t in tasks], fontsize=8.3)
    ax.set_ylim(len(tasks) - 0.35, -0.55)
    ax.set_xlim(0, 8.85)
    ax.set_xticks([0, 1, 2, 3, 4, 5, 6, 7, 8])
    ax.set_xticklabels(["Sep 26", "Oct 26", "Nov 26", "Dec 26", "Jan 27", "Feb 27", "Mar 27", "Apr 27", "May 27"], fontsize=8.5)
    ax.grid(True, axis="x", alpha=0.3)
    ax.set_title("Group 17 Waterfall Gantt Schedule & Critical Path (Sep 21, 2026 – Apr 23, 2027)", fontsize=12, fontweight="bold", color="#0f294f", pad=48)

    legend_handles = [
        mpatches.Patch(fc="#15803d", ec="#1e293b", lw=1.0, label="Completed in Fall (T01–04, T12, T17–18)"),
        mpatches.Patch(fc="#d97706", ec="#991b1b", lw=1.4, label="In Progress / Early V1 Delivered (T05–06, T08–09, T13*)"),
        mpatches.Patch(fc="#dc2626", ec="#991b1b", lw=1.5, label="Winter Critical Path (T10–11, T14–16)"),
        mpatches.Patch(fc="#2563eb", ec="#1e293b", lw=0.9, label="Winter Scheduled (T07, T19–20)"),
    ]
    ax.legend(handles=legend_handles, loc="upper center", bbox_to_anchor=(0.45, -0.09), fontsize=7.8, frameon=True, ncol=2)
    fig.tight_layout()
    fig.savefig(out_path, dpi=200, bbox_inches="tight", pad_inches=0.16)
    plt.close(fig)


def generate_risk_matrix(out_path: Path) -> None:
    """Render Figure 7.3: Group 17 Probability x Impact (R = P x I) Risk Matrix (R1-R10)."""
    fig, ax = plt.subplots(figsize=(8.8, 6.2), dpi=200)

    # Smooth R = P x I heatmap for Impact in [5, 10.65] and Probability in [0.05, 0.90]
    imp_vals = np.linspace(5.0, 10.65, 200)
    prob_vals = np.linspace(0.05, 0.90, 200)
    I_grid, P_grid = np.meshgrid(imp_vals, prob_vals)
    R_grid = P_grid * I_grid
    zone = np.where(R_grid < 2.5, 1, np.where(R_grid < 4.5, 2, np.where(R_grid < 6.0, 3, 4)))

    cmap = ListedColormap(["#dcfce7", "#fef9c3", "#fed7aa", "#fecaca"])
    ax.imshow(zone, cmap=cmap, origin="lower", extent=[5.0, 10.65, 0.05, 0.90], aspect="auto", alpha=0.88)

    # ISO-risk dashed reference contours placed cleanly away from top-left legend
    for r_level in (2.5, 4.5, 6.0):
        xs_c = np.linspace(max(5.0, r_level / 0.89), 10.65, 120)
        ys_c = r_level / xs_c
        ax.plot(xs_c, ys_c, color="#64748b", ls=":", lw=1.0, alpha=0.8)
    ax.text(5.15, 2.5 / 5.15 + 0.015, "R = 2.5", fontsize=7.6, color="#475569")
    ax.text(10.50, 4.5 / 10.50 + 0.016, "R = 4.5", ha="right", fontsize=7.6, color="#475569")
    ax.text(10.50, 6.0 / 10.50 + 0.032, "R = 6.0 (High)", ha="right", fontsize=7.6, fontweight="bold", color="#991b1b")

    # Actual Group 17 risks (id, I, P, status, jitter_x, jitter_y, label_dx, label_dy, ha)
    risks = [
        ("R2 (1.6)\nRetired", 8.0, 0.20, "retired", 0.0, 0.0, 0.0, -0.045, "center"),
        ("R1 (2.4)", 8.0, 0.30, "active", 0.0, 0.0, 0.22, 0.01, "left"),
        ("R8 (2.4)", 6.0, 0.40, "active", 0.0, 0.0, 0.0, 0.035, "center"),
        ("R4 (2.8)", 7.0, 0.40, "active", -0.14, 0.0, -0.22, 0.025, "right"),
        ("R6 (2.8)", 7.0, 0.40, "active", 0.14, 0.0, 0.22, -0.025, "left"),
        ("R10 (3.2)", 8.0, 0.40, "active", 0.0, 0.0, 0.20, 0.02, "left"),
        ("R5 (3.6)", 9.0, 0.40, "active", 0.0, 0.0, 0.18, -0.025, "left"),
        ("R7 (4.0)", 8.0, 0.50, "active", 0.0, 0.0, 0.0, 0.035, "center"),
        ("R3 (7.0)", 10.0, 0.70, "high", -0.16, 0.0, -0.22, 0.035, "right"),
        ("R9 (7.0)", 10.0, 0.70, "high", 0.16, 0.0, 0.18, -0.045, "left"),
    ]

    for lbl, imp, prob, st, jx, jy, ldx, ldy, ha_val in risks:
        x = imp + jx
        y = prob + jy
        if st == "retired":
            ax.scatter([x], [y], s=110, marker="o", fc="#64748b", ec="#0f172a", lw=1.1, zorder=5)
        elif st == "high":
            ax.scatter([x], [y], s=140, marker="D", fc="#b91c1c", ec="#ffffff", lw=1.3, zorder=6)
        else:
            ax.scatter([x], [y], s=105, marker="D", fc="#ea580c", ec="#ffffff", lw=1.1, zorder=5)
        ax.text(
            x + ldx, y + ldy, lbl, ha=ha_val, va="center", fontsize=8.0,
            fontweight="bold", color="#0f172a" if st != "high" else "#7f1d1d",
        )

    ax.set_xlim(5.0, 10.65)
    ax.set_ylim(0.05, 0.90)
    ax.set_xticks([5, 6, 7, 8, 9, 10])
    ax.set_yticks([0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9])
    ax.set_xlabel("Impact / Consequence Score (I, 1–10 Scale)", fontsize=10, fontweight="bold", color="#0f294f")
    ax.set_ylabel("Probability Factor (P, 0–1 Scale)", fontsize=10, fontweight="bold", color="#0f294f")
    ax.set_title("Group 17 Risk Matrix (R = P × I) — Retired vs. Active Risks", fontsize=11.8, fontweight="bold", color="#0f294f", pad=12)
    ax.grid(True, alpha=0.35, color="#94a3b8")

    handles = [
        plt.Line2D([0], [0], marker="o", color="w", label="Retired Risk (R2: P=0.2, I=8 -> R=1.6)", markerfacecolor="#64748b", markeredgecolor="#0f172a", markersize=8.5),
        plt.Line2D([0], [0], marker="D", color="w", label="Active Monitored Risk (R1, R4–R8, R10)", markerfacecolor="#ea580c", markeredgecolor="#ffffff", markersize=8.5),
        plt.Line2D([0], [0], marker="D", color="w", label="High-Priority Active Risk (R3 & R9: R=7.0)", markerfacecolor="#b91c1c", markeredgecolor="#ffffff", markersize=9.0),
    ]
    ax.legend(handles=handles, loc="upper left", fontsize=8.0, frameon=True)
    fig.tight_layout()
    fig.savefig(out_path, dpi=200, bbox_inches="tight", pad_inches=0.16)
    plt.close(fig)


def generate_all() -> dict[str, Path]:
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    _setup_style()
    outputs = {
        "architecture": FIG_DIR / "fig_3_1_architecture.png",
        "optimizer": FIG_DIR / "fig_4_1_optimizer_results.png",
        "wbs": FIG_DIR / "fig_7_1_wbs.png",
        "gantt": FIG_DIR / "fig_7_2_gantt.png",
        "risk_matrix": FIG_DIR / "fig_7_3_risk_matrix.png",
    }
    generate_architecture_diagram(outputs["architecture"])
    generate_optimizer_figure(outputs["optimizer"])
    generate_wbs_diagram(outputs["wbs"])
    generate_gantt_chart(outputs["gantt"])
    generate_risk_matrix(outputs["risk_matrix"])
    return outputs


if __name__ == "__main__":
    paths = generate_all()
    for name, path in paths.items():
        print(f"{name}: {path} ({path.stat().st_size // 1024} KB)")
