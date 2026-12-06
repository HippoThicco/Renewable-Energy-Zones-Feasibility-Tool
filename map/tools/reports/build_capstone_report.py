#!/usr/bin/env python3
"""Build the complete ENG 4000 Fall Semester Final Report (.docx and .md) for Group 17."""
from __future__ import annotations

import csv
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools/screening"))

from common import check_map_unchanged  # noqa: E402
from tools.reports.docx_writer import DocxDocument  # noqa: E402
from tools.reports.generate_figures import generate_all  # noqa: E402

OUT_DIR = ROOT / "outputs/reports"
DOCX_PATH = OUT_DIR / "ENG4000_Group17_Fall_Final_Report.docx"
MD_PATH = OUT_DIR / "ENG4000_Group17_Fall_Final_Report.md"

TEAM_MEMBERS = [
    ("Muhammed Abou-Hantash", "219460856", "mhantash@my.yorku.ca", "Electrical Eng.", "Project coordination, reporting & IESO alignment (WP-01, WP-07)", 145),
    ("Aaser Al-Hamoud", "219814508", "aser@my.yorku.ca", "Electrical Eng.", "Public sources, verification plan & documentation (WP-02, WP-06)", 152),
    ("Hussein Amin", "219923259", "hamin20@my.yorku.ca", "Mechanical Eng.", "Wind resources, siting constraints & layouts (WP-03)", 136),
    ("Julian John Kansiuse", "220263471", "julianjk@my.yorku.ca", "Electrical Eng.", "Solar resources, layouts & stakeholder analysis (WP-01, WP-03; joined Oct 2)", 132),
    ("Derek Morocho Bolanos", "220597738", "dkmrch@my.yorku.ca", "Electrical Eng.", "Requirements, grid connection & cost alternatives (WP-01, WP-04)", 170),
    ("Oscar Ye", "218665752", "oscarye8860@gmail.com", "Software Eng.", "GIS pipelines, software architecture, UI & tests (WP-05)", 153),
]

DRIVE_URLS = {
    "folder": "https://drive.google.com/drive/folders/1WlN_aoeb1eW7YMnUr8JGgX7xA_F4zGIX",
    "draft_doc": "https://docs.google.com/document/d/1Qy5G1I7JSHKOr3O7x0AlyR3FZkTJvjvIzd2lCfr7msw",
    "pr1_pdf": "https://drive.google.com/file/d/1GBp25GEY1i6pSeTx8bVru_2MeRPZfBi_",
    "gantt": "https://drive.google.com/file/d/1MGFe8QKdznOqPY4SEJUBqL-hZVQ_YR6p",
    "minutes": "https://drive.google.com/file/d/1P-wnluRdJCOlWukAlzeCK6NetlOECmnT",
    "rtm": "https://drive.google.com/file/d/1VgflsiNCpLGcx1FyMtLjHAtBBEb4tj8Q",
    "ram": "https://drive.google.com/file/d/1SRrmqqMBaQlVI-1kir53ok5EhYMjVILw",
    "risks": "https://drive.google.com/file/d/1GU3qbukNZEXa_HBnUle8qX4texyX0IDh",
    "trades": "https://drive.google.com/file/d/1EYHToXlLAU-Uk1jHDcLhL6qo5edMnwH3",
    "vv": "https://drive.google.com/file/d/1CIeJmoxS_82yWOFz3rZVhrohrYz3a7XT",
    "wbs": "https://drive.google.com/file/d/1JQxwhnYdhi2KboXXZKB-i6NmhIlpe53u",
    "wpds": "https://drive.google.com/file/d/1I-FwlvIw6WbkSg8B48iLE8XqcE28UTN9",
    "github": "https://github.com/HippoThicco/Renewable-Energy-Zones-Feasibility-Tool",
}

_SUPERSCRIPT_MAP = str.maketrans("0123456789+-=()nN", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿᴺ")


def _md_clean(text: str) -> str:
    """Convert braced _{sub} and ^{sup} markup into readable Markdown text."""
    def repl(m: re.Match[str]) -> str:
        kind, body = m.group(1), m.group(2)
        if kind == "^":
            if set(body) <= set("0123456789+-=()nN"):
                return body.translate(_SUPERSCRIPT_MAP)
            return f"^{body}"
        return f"_{body}"

    return re.sub(r"([_^])\{([^{}\n]+)\}", repl, text)


def _abbr_region(region: str, scenario: str) -> str:
    reg = region.replace("SW Ontario", "SW Ont.").replace("Central Shield", "C. Shield")
    scen = scenario.replace("No-550m Sensitivity", "No-550m").replace("Strict 550m", "Strict")
    return f"{reg} ({scen})"


class DualReportWriter:
    """Writes styled OOXML Word paragraphs/tables and a clean Markdown companion."""

    def __init__(self, header_text: str) -> None:
        self.docx = DocxDocument(header_text=header_text)
        self.md: list[str] = []

    def title_line(
        self,
        text: str,
        *,
        size_pt: float = 14.0,
        bold: bool = True,
        italic: bool = False,
        underline: bool = False,
        after_pt: float = 6.0,
    ) -> None:
        self.docx.add_paragraph(
            text,
            align="center",
            bold=bold,
            italic=italic,
            size_pt=size_pt,
            color="0f294f" if bold else "1e293b",
            after_pt=after_pt,
        )
        self.md.append(f"**{text}**" if underline else (f"### {text}" if bold else text))

    def divider(self, color: str = "163a70", after_pt: float = 12.0) -> None:
        self.docx.add_divider(color=color, after_pt=after_pt)
        self.md.append("\n---\n")

    def heading(self, text: str, level: int = 1, *, page_break: bool = False) -> None:
        self.docx.add_heading(text, level=level, page_break=page_break)
        self.md.append("")
        self.md.append(f"{'#' * level} {_md_clean(text)}")
        self.md.append("")

    def p(self, text: str, **kwargs) -> None:
        self.docx.add_paragraph(text, **kwargs)
        self.md.append(_md_clean(text))
        self.md.append("")

    def bullet(self, text: str, level: int = 0, after_pt: float = 4.0) -> None:
        self.docx.add_bullet(text, level=level, after_pt=after_pt)
        self.md.append(f"{'  ' * level}- {_md_clean(text)}")

    def end_list(self) -> None:
        self.md.append("")

    def numbered_step(self, step_num: int | str, text: str, after_pt: float = 4.5) -> None:
        self.docx.add_numbered_step(step_num, text, after_pt=after_pt)
        self.md.append(f"{step_num}. {_md_clean(text)}")

    def eq(self, eq_text: str, eq_num: str) -> None:
        self.docx.add_equation(eq_text, eq_num)
        self.md.append(f"> **Equation ({eq_num}):** `{_md_clean(eq_text)}`")
        self.md.append("")

    def callout(self, title: str, text: str, *, fill: str = "f1f5f9", accent: str = "163a70") -> None:
        self.docx.add_callout(title, text, fill=fill, accent=accent)
        self.md.append(f"> **{title}:** {_md_clean(text)}")
        self.md.append("")

    def kpi_strip(self, items: list[tuple[str, str, str]]) -> None:
        self.docx.add_kpi_strip(items)
        self.md.append("| " + " | ".join(lbl for _, lbl, _ in items) + " |")
        self.md.append("| " + " | ".join("---" for _ in items) + " |")
        self.md.append("| " + " | ".join(f"**{m}** ({s})" for m, _, s in items) + " |")
        self.md.append("")

    def page_break(self) -> None:
        self.docx.add_page_break()
        self.md.append("\n---\n")

    def section_break_to_main(self) -> None:
        self.docx.add_section_break_to_main()
        self.md.append("\n---\n")

    def figure(self, image_path: Path, caption: str, max_width_in: float = 6.2) -> None:
        self.docx.add_figure(image_path, caption, max_width_in=max_width_in)
        rel = image_path.relative_to(ROOT)
        self.md.append(f"![{caption}](../../{rel})")
        self.md.append(f"*{caption}*")
        self.md.append("")

    def table(self, headers: list[str] | None, rows: list[list[str]], **kwargs) -> None:
        self.docx.add_table(headers, rows, **kwargs)
        cap = kwargs.get("caption")
        if cap:
            self.md.append(f"**{cap}**")
        hdr = headers if headers else [f"Col {i+1}" for i in range(len(rows[0]))]
        self.md.append("| " + " | ".join(_md_clean(h).replace("\n", " ") for h in hdr) + " |")
        self.md.append("| " + " | ".join("---" for _ in hdr) + " |")
        for r in rows:
            self.md.append("| " + " | ".join(_md_clean(str(c)).replace("\n", " / ") for c in r) + " |")
        self.md.append("")


def load_metrics() -> dict:
    opt_manifest = json.loads((ROOT / "outputs/optimizer/manifest.json").read_text(encoding="utf-8"))
    exp_manifest = json.loads((ROOT / "outputs/screening/2026-11-30-exclusion-explorer/manifest.json").read_text(encoding="utf-8"))
    sw_strict = json.loads((ROOT / "outputs/clustering/2026-11-29-sw-ontario-osm-01/run.json").read_text(encoding="utf-8"))
    sw_no550 = json.loads((ROOT / "outputs/clustering/2026-11-29-sw-ontario-osm-02-wind-no550m/run.json").read_text(encoding="utf-8"))
    cs_strict = json.loads((ROOT / "outputs/clustering/2026-11-29-central-shield-osm-01/run.json").read_text(encoding="utf-8"))
    cs_no550 = json.loads((ROOT / "outputs/clustering/2026-11-29-central-shield-osm-02-wind-no550m/run.json").read_text(encoding="utf-8"))
    prov_val = json.loads((ROOT / "outputs/screening/2026-11-25-ontario-siting-02/validation_summary.json").read_text(encoding="utf-8"))
    costs = json.loads((ROOT / "data/optimizer/cost_assumptions.json").read_text(encoding="utf-8"))
    with (ROOT / "outputs/optimizer/All Zones Screening LCOE Summary.csv").open(encoding="utf-8") as handle:
        opt_rows = list(csv.DictReader(handle))
    return {
        "opt_manifest": opt_manifest,
        "exp_manifest": exp_manifest,
        "sw_strict": sw_strict,
        "sw_no550": sw_no550,
        "cs_strict": cs_strict,
        "cs_no550": cs_no550,
        "prov_val": prov_val,
        "costs": costs,
        "opt_rows": opt_rows,
        "baseline": check_map_unchanged(),
    }


def build_report() -> dict:
    figs = generate_all()
    m = load_metrics()
    opt_m = m["opt_manifest"]
    w_def = opt_m["default_wind_selected"]
    s_def = opt_m["sample_solar_selected"]
    sw_sol7 = next(r for r in m["opt_rows"] if r["zone_id"] == "sw_solar_rez_7")
    exp_r = m["exp_manifest"]["regions"]
    sw1 = m["sw_strict"]["diagnostics"]
    sw2 = m["sw_no550"]["diagnostics"]
    cs1 = m["cs_strict"]["diagnostics"]
    cs2 = m["cs_no550"]["diagnostics"]
    prov = m["prov_val"]

    w = DualReportWriter("ENG 4000 Group 17 | Fall Final Report — Ontario Wind & Solar REZ Tool")

    # =========================================================================
    # FRONT MATTER (Cover Page + TOC + List of Figures + List of Tables)
    # =========================================================================
    w.p("", after_pt=12.0)
    w.title_line("York University — Lassonde School of Engineering", size_pt=13.5, bold=True, underline=True)
    w.title_line("ENG 4000: Capstone Project", size_pt=13.0, bold=True)
    w.title_line("Project Team 17: Ontario Renewable Energy Zones (Wind and Solar Feasibility Tool)", size_pt=16.5, bold=True, after_pt=8.0)
    w.title_line("Fall Semester Final Report — Waterfall Methodology: Prototype Design", size_pt=12.5, bold=True, italic=True, after_pt=8.0)
    w.divider(after_pt=12.0)

    w.p("**Faculty Supervisor:** Prof. Hany Farag (Department of Electrical Engineering & Computer Science)  |  **Teaching Assistant:** Dylan Gaspar", align="center", after_pt=5.0)
    w.p(f"**GitHub Repository:** {DRIVE_URLS['github']}", align="center", after_pt=5.0)
    w.p(f"**Shared Project Drive:** {DRIVE_URLS['folder']}", align="center", after_pt=5.0)
    w.p("**Submission Date:** December 6, 2026", align="center", after_pt=14.0)

    cover_rows = [[name, sid, email, f"{prog} — {role}"] for name, sid, email, prog, role, _ in TEAM_MEMBERS]
    w.table(
        ["Team Member", "Student ID", "Email", "Program & Technical Lead Role"],
        cover_rows,
        col_widths_in=[1.45, 0.9, 1.55, 2.6],
        caption="Group 17 Project Roster (Alphabetical by Last Name)",
        font_pt=9.0,
        center_align_cols={1},
    )

    w.p("", after_pt=6.0)
    w.callout(
        "Preliminary Screening Notice",
        "This report presents our Fall baseline design and prototype results using public datasets. Screening outputs, REZ clusters, and cost indicators do not confirm available transmission capacity, landowner consent, Indigenous consultation, or environmental and municipal approvals.",
    )
    w.page_break()

    # Table of Contents
    w.heading("Table of Contents", level=1)
    w.callout(
        "Word TOC Refresh Note",
        "All section titles and table/figure lists below align with the report layout. Before exporting your final PDF in Word, press Ctrl+A / Cmd+A and F9 if you add dynamic Word page fields.",
    )
    toc_rows = [
        ["1.)", "Executive Summary", "Main Body (p. 1)"],
        ["2.)", "Updated Requirements (Waterfall Methodology)", "Main Body"],
        ["3.)", "Baseline Design (Waterfall Methodology)", "Main Body"],
        ["4.)", "Baseline Design Compliance Analysis (Waterfall Methodology)", "Main Body"],
        ["5.)", "Trade-off Study Identification (Waterfall Methodology)", "Main Body"],
        ["6.)", "Sustainability and Unintended Consequence Analysis", "Main Body"],
        ["7.)", "Project Management Updates (Waterfall Methodology)", "Main Body"],
        ["7.1)", "Project Task Management Status (WBS Updates)", "Main Body"],
        ["7.2)", "Resource Allocation Matrix (RAM) & RACI", "Main Body"],
        ["7.3)", "Project Schedule (Gantt Chart Updates)", "Main Body"],
        ["7.4)", "Project Budget, Procurement, Equipment & Travel List", "Main Body"],
        ["7.5)", "Risk Register & Risk Matrix", "Main Body"],
        ["8.)", "Team Reflections", "Main Body"],
        ["9.)", "Conclusions and Future Work", "Main Body"],
        ["10.)", "References", "Main Body"],
        ["11.1.)", "List of Meeting Minutes Since the Progress Report", "Appendix A"],
        ["11.2.)", "Updated Work Package Descriptions (WPDs)", "Appendix B"],
        ["11.3.)", "Shared External Links to Supporting Files", "Appendix C"],
        ["11.4.)", "Appendix D: Complete 43-Zone V1 Optimizer Screening LCOE Summary", "Appendix D"],
    ]
    w.table(["Section", "Title", "Location"], toc_rows, col_widths_in=[0.85, 4.35, 1.3], font_pt=10.0, compact=True)
    w.page_break()

    # List of Figures & Tables
    w.heading("List of Figures", level=2)
    lof_rows = [
        ["Figure 3.1", "7-Subsystem Software Architecture & ICD Bus Diagram", "Sec. 3.4"],
        ["Figure 3.2", "Provincial 250 m Ontario Siting Screen Overview (Wind & Solar)", "Sec. 3.6"],
        ["Figure 3.3", "Southwestern Ontario 50 m Hybrid OSM REZ Clustering Comparison (Strict 550 m)", "Sec. 3.6"],
        ["Figure 3.4", "Southwestern Ontario Wind No-550 m Sensitivity Clustering Comparison", "Sec. 3.6"],
        ["Figure 4.1", "V1 REZ Optimizer Quantitative Physics, Wake, Layout LCOE & Zone Comparison", "Sec. 4.3"],
        ["Figure 7.1", "Updated Group 17 Work Breakdown Structure (WP-01 to WP-07, 888 Hours)", "Sec. 7.1"],
        ["Figure 7.2", "Updated Group 17 Waterfall Gantt Schedule & Critical Path (Sep 2026 – Apr 2027)", "Sec. 7.3"],
        ["Figure 7.3", "Probability × Impact Risk Matrix (R1–R10, Retired vs. Active Risks)", "Sec. 7.5"],
    ]
    w.table(["Figure #", "Title", "Section"], lof_rows, col_widths_in=[1.0, 4.6, 0.9], font_pt=10.0, compact=True)

    w.heading("List of Tables", level=2)
    lot_rows = [
        ["Table 2.1", "Complete 27-Requirement Specification, Fall Refinements & Traceability Matrix", "Sec. 2.2"],
        ["Table 2.2", "Requirements Change & Scope Impact Analysis (Sep–Dec 2026)", "Sec. 2.3"],
        ["Table 3.1", "Technical, Economic, Legal & Operational Feasibility Assessment", "Sec. 3.2"],
        ["Table 3.2", "System Decomposition Across the 7 Subsystems & Active Repository Modules", "Sec. 3.4"],
        ["Table 3.3", "Subsystem Interface Control Document (ICD-1 through ICD-6)", "Sec. 3.4"],
        ["Table 4.1", "Baseline Design Requirements Compliance & Verification Evidence (VT-01 to VT-12)", "Sec. 4.1"],
        ["Table 4.2", "System Performance, File Footprint & Computational Budgets", "Sec. 4.2"],
        ["Table 4.3", "Consolidated Provincial, Regional Clustering & V1 Optimizer Metrics", "Sec. 4.3"],
        ["Table 5.1", "System Concept Weighted Decision Matrix (Concepts A–D) & Sensitivity Check", "Sec. 5.1"],
        ["Table 5.2", "Subsystem Design & Fall Prototype Trade-Off Studies (DS-01 to DS-06, FT-1 to FT-3)", "Sec. 5.2"],
        ["Table 6.1", "Sustainability, UN SDG, Ethics & Unintended Consequence Mitigation Matrix", "Sec. 6"],
        ["Table 7.1", "WBS Work Package Status & Fall Scope Updates Since Progress Report 1", "Sec. 7.1"],
        ["Table 7.2", "Planned Resource Allocation (888 Hours) & RACI Responsibility Matrix", "Sec. 7.2"],
        ["Table 7.3", "Course Milestone Schedule, Variances & Next Gates (Sep 2026 – Apr 2027)", "Sec. 7.3"],
        ["Table 7.4", "Project Budget ($200 Allocation vs. $0.00 Fall Spend) & Equipment List", "Sec. 7.4"],
        ["Table 7.5", "Updated Risk Register (R1–R10) With P / I / R Scores & Status", "Sec. 7.5"],
        ["Table 8.1", "Individual Team Reflections & ITP Metrics Peer Evaluation Summary", "Sec. 8.2"],
        ["Table 9.1", "Winter Semester Test Readiness & Verification Plan (Jan–Apr 2027)", "Sec. 9.2"],
        ["Table C.1", "Shared Links to Group 17 Google Drive Files & GitHub Repository", "App. 11.3"],
        ["Table D.1", "Complete 43-Zone V1 REZ Optimizer Screening LCOE & Energy Table", "App. 11.4"],
    ]
    w.table(["Table #", "Title", "Section"], lot_rows, col_widths_in=[1.0, 4.6, 0.9], font_pt=9.5, compact=True)

    w.section_break_to_main()

    # =========================================================================
    # 1.) EXECUTIVE SUMMARY
    # =========================================================================
    w.heading("1.) Executive Summary", level=1)
    w.p(
        "Ontario's Independent Electricity System Operator (IESO) projects annual electricity demand growing by roughly 65% to about 250 TWh by 2050 [1], [2]. Following Midgard Consulting's review and IESO's public planning response [3], [4], along with the Australian Energy Market Operator (AEMO) REZ precedent [5], Group 17 is building an open, public-data screening tool to compare candidate wind and solar zones alongside land restrictions, nearby grid infrastructure, and indicative costs."
    )

    w.kpi_strip([
        ("0.0000", "Developed-Land Overlap", "50 m OSM hybrid, SW & Shield"),
        ("43 REZs", "Screened Candidate Zones", "27 Wind + 16 Solar, HDBSCAN"),
        ("$75.43 / MWh", "Top Wind V1 LCOE (No-550 m)", "Solar from $108.43/MWh"),
        ("$0.00 / $200", "Fall Spend vs. Budget", "888-hr plan; 125-file guard"),
    ])

    w.heading("Technical Progress & Baseline Design", level=3)
    w.bullet(
        "**250 m Provincial Screen & Modular Viewer:** We screened all 15.85 million cells across Ontario (`EPSG:10820`) using explicit binary/three-state rules instead of subjective weighted suitability scores, identifying 1,329,774 candidate wind cells and 1,811,266 candidate solar cells with no mapped conflict and bundling 43 map layers into a single offline HTML interface."
    )
    w.bullet(
        "**50 m OSM Hybrid Fix & Regional REZ Clustering:** Zoomed November 27 pilot checks in Huntsville (100 km²) and Wellington–Dufferin (3,960 km²) showed that provincial built-up polygons missed many suburban streets and houses. We added a 50 m OpenStreetMap + federal/provincial hybrid pipeline (`EPSG:26917`) combining StatCan 2021 Population Centres [6], StatCan ODB v3 buildings [7], LIO layers [8], OMAFA CLI soils [9], NRCan 30 m MRDEM slope [10], September 2025 Wind Concerns Ontario (WCO) municipal records [11], and Geofabrik OSM extracts [12]. Across 105 SW Ontario (37,974.1 km²) and 80 Central Shield municipalities (42,098.6 km²), this reduced urban overlap to **0.0000** and formed 13 SW Solar REZs (1,191.68 km²), 3 Central Shield Solar REZs (147.88 km²), and 3 strict Shield Wind REZs (6.55 km²)."
    )
    w.bullet(
        "**Setback Sensitivity & Real-Time Exclusion Explorer:** Strict 550 m O. Reg. 359/09 building setbacks [13] leave only 1.71 km² for wind in SW Ontario. Running a 0 m physical-building sensitivity reveals 94.46 km² (16 Wind REZs) in SW Ontario and expands Central Shield wind from 6.55 km² to 42.28 km² (5 REZs). Users can also toggle all constraint rules live in our 7.82 MB 24-bit RGBA Exclusion Sensitivity Explorer."
    )
    w.bullet(
        "**V1 REZ Zone Optimizer:** We built an offline 3.34 MB HTML and Python optimizer (`tools/optimizer/engine.py`) across all 43 HDBSCAN zones, producing baseline V1 Screening LCOE starting at **75.43 CAD/MWh** (13.26 MWh/$1,000, 55 MW, 43.04% net CF) for SW Ontario Wind REZ 1 (No-550 m) and **108.43–114.12 CAD/MWh** (8.76–9.22 MWh/$1,000) for top SW Ontario Solar REZs. Hourly time-series alignment, combined electrical flow checks, and shared-asset cost allocation remain scheduled for Winter."
    )
    w.end_list()

    w.heading("Project Management & Waterfall Status", level=3)
    w.p(
        "We managed Fall work under seven work packages (WP-01 through WP-07, 888 planned hours) following our Waterfall sequence: problem definition, 27 formal requirements, concept selection (Concept C), baseline implementation, and initial automated checks. We submitted Progress Report 1 on November 8, completed our Software and Prototype site visits (Nov 13 and Nov 20), presented at Mini Capstone Day on December 4, and remain on schedule for December 6 submission. Actual Fall expenses are $0.00 out of the $200.00 ENG 4000 budget, Risk R2 (GIS projection mismatch) has been retired, and Risks R3 (transmission misinterpretation) and R9 (result misuse) remain our top monitored priorities (score 7.0)."
    )

    w.heading("Team Collaboration & Key Lessons Learned", level=3)
    w.bullet("**Early Pilot Audits Caught Public Data Gaps:** Checking small test tiles by eye caught missing suburban boundaries immediately, allowing our 1-week November OSM fix before regional clustering.")
    w.bullet("**Automated Regression & Parity Guards:** Protecting 125 baseline files via `active_map_baseline.json` and verifying Python-to-JavaScript calculation agreement in JavaScriptCore (`jsc`) prevented UI regressions and rounding drift.")
    w.end_list()

    # =========================================================================
    # 2.) UPDATED REQUIREMENTS (WATERFALL METHODOLOGY)
    # =========================================================================
    w.heading("2.) Updated Requirements (Waterfall Methodology)", level=1)
    w.heading("2.1 Formalizing Requirements From Progress Report 1", level=2)
    w.p(
        "After Progress Report 1 (November 8), we reviewed all 27 requirements in `ENG4000_G17_Requirements_Traceability.docx` and locked measurable thresholds wherever prototypes were built this term:"
    )
    w.bullet("**Replaced Vague Terms With Numerical Limits:** Rather than saying \"fast\" or \"accurate,\" we now specify a 50 m NAD83/UTM Zone 17N (`EPSG:26917`) regional grid, ≤ 0.25% bitmask area discrepancy vs. `EPSG:3857`, 0.0000 overlap against urban/building exclusions, ≥ 5 ha Solar / ≥ 25 ha Wind minimum patches, and ≤ 0.5% Python-to-JavaScript numeric error.")
    w.bullet("**Separated Verified Work From Winter Targets:** Land screening, clustering, and V1 single-zone cost checks are implemented today (`VT-01`–`VT-02`, `VT-11`–`VT-12` prototypes), whereas formal Winter tests (`VT-03`–`VT-10`, hourly profile matching, combined export limits, and shared-trunk allocation) remain explicitly flagged as Winter work until formal `Feb 15 – Apr 9` verification.")
    w.bullet("**What Engineering Expression Taught Us:** Converting planning ideas into unambiguous \"shall\" statements forced us to define what public data *cannot* prove — especially that transmission proximity does not verify spare thermal or voltage capacity.")
    w.end_list()

    w.heading("2.2 Updated 27-Requirement Specification & Traceability Matrix", level=2)
    req_headers = ["Req ID", "Formal \"Shall\" Specification & Fall Numerical Thresholds", "Traceability (Need → Design → Verify)", "TAID & Current Stage"]
    req_rows = [
        ["DATA-01", "Only public or otherwise permitted datasets shall be used (`OGL-ON`, `OGL-CA`, `ODbL 1.0`, zero confidential IESO/HONI models).", "**Need:** Public licensing\n**Design:** S1 source lists\n**Verify:** Licence audit", "Inspection / Fall Complete"],
        ["DATA-02", "Active datasets shall record source URL, version/vintage, licence, and SHA-256 checksums for every artifact.", "**Need:** Traceability\n**Design:** S1 provenance JSONs\n**Verify:** Manifest check", "Inspection / Fall Complete"],
        ["DATA-03", "The tool shall state units, spatial/temporal coverage, and known gaps for all displayed layers and model outputs.", "**Need:** Data QA\n**Design:** Source tables & UI\n**Verify:** Content inspection", "Inspection / Fall Complete"],
        ["GIS-01", "Land screening shall subtract overlapping exclusions once and maintain 0.0000 overlap with urban cover, buildings, water, wetlands, and CLI 1–3 soils.", "**Need:** Unbiased usable area\n**Design:** S2 binary masks\n**Verify:** VT-01, VT-02", "Test & Analysis / Fall Verified (Formal VT-01 Winter)"],
        ["GIS-02", "The software shall flag missing or unavailable constraint layers explicitly instead of treating unknown cells as buildable.", "**Need:** Safety & ethics\n**Design:** S2 reason flags & UI\n**Verify:** VT-03", "Test / Winter Formal Check"],
        ["GIS-03", "Spatial processing shall enforce `EPSG:26917` (50 m) / `EPSG:10820` (250 m) with ≤ 0.25% viewer area diff and filter slivers (< 5 ha Solar / < 25 ha Wind).", "**Need:** Valid area & distance\n**Design:** S2/S3 cluster pipeline\n**Verify:** Area & patch tests", "Test & Analysis / Fall Verified"],
        ["GEN-01", "The tool shall evaluate representative wind and utility-scale solar REZ cases across study regions (43 HDBSCAN zones active).", "**Need:** Dual-tech scope\n**Design:** S3/S5 REZ catalog\n**Verify:** Demo & zone checks", "Demo & Test / Fall V1 Complete"],
        ["GEN-02", "Wind and solar comparisons shall state their temporal basis (V1: Rayleigh + monthly GHI; Winter V2: aligned hourly ERA5 / NASA POWER).", "**Need:** Fair yield basis\n**Design:** S5 `engine.py`\n**Verify:** Temporal audit", "Analysis / V1 Fall, V2 Winter"],
        ["GEN-03", "Wind generation shall use documented 100 m wind speeds, shear (α = 0.16), Rayleigh k = 2, and UTM array spacing (3D–10D, tolerance ≤ 2.0 m).", "**Need:** Valid wind layout\n**Design:** S5 wind placer\n**Verify:** Containment & spacing", "Analysis & Test / Fall V1 Verified"],
        ["GEN-04", "Solar generation shall use documented resource inputs, GCR (MW_{AC}/km² scaling), tracking selection, and row-shading assumptions.", "**Need:** Valid PV yield\n**Design:** S5 solar model\n**Verify:** Monotonicity tests", "Analysis & Test / Fall V1 Verified"],
        ["CON-01", "The tool shall compare multiple grid tie-in distances/voltages per REZ and identify Wind+Solar shared grid pairs (≤ 15.0 km).", "**Need:** Grid tie-in options\n**Design:** S4 corridors & S5 tie-in\n**Verify:** Distance audit", "Analysis / Fall V1 Verified"],
        ["CON-02", "Displayed transmission lines and stations shall carry source, date, and operator attributes in maps and exports.", "**Need:** Honest attribution\n**Design:** S4 popups & legends\n**Verify:** UI inspection", "Inspection / Fall Complete"],
        ["CON-03", "The interface and report shall never present line or station proximity as proof of available connection capacity.", "**Need:** Prevent misuse\n**Design:** Banner & footer notes\n**Verify:** Wording inspection", "Inspection / Fall Complete"],
        ["ELE-01", "Where wind and solar share a modelled corridor, the Winter module shall apply one combined thermal/export limit (VT-05, VT-06).", "**Need:** Shared-limit integrity\n**Design:** S5 Winter flow check\n**Verify:** VT-05, VT-06", "Analysis & Test / V1 Tiers Done, Combined Winter"],
        ["ELE-02", "Electrical calculations shall be cross-checked against an independent hand/reference calculation (e.g., `pandapower`) with pre-agreed tolerance.", "**Need:** Electrical correctness\n**Design:** S5 Winter checks\n**Verify:** VT-08", "Analysis & Test / Winter Formal Check"],
        ["ENE-01", "Outputs shall separately report gross available energy, wake/shading/electrical/curtailment losses (%), and net delivered GWh/yr (VT-04).", "**Need:** Energy accounting\n**Design:** S5 KPI breakdown\n**Verify:** VT-04 & JSC parity", "Test / Fall V1 Active, VT-04 Winter"],
        ["ENE-02", "Capacity (MW) and energy (GWh/yr) quantities shall keep distinct units and stated loss boundaries across all views.", "**Need:** Unit clarity\n**Design:** UI cards & CSV schema\n**Verify:** Schema inspection", "Inspection / Fall Complete"],
        ["CST-01", "Cost comparisons shall list included generation + spur assets, discount rate (r = 7%), lifetime (25/30 yr), and CAD/MWh + MWh/$1k (VT-09).", "**Need:** Transparent LCOE\n**Design:** `cost_assumptions.json`\n**Verify:** VT-09 & formula check", "Analysis & Test / Fall V1 Verified"],
        ["CST-02", "Shared spur or substation infrastructure shall never be double-counted in combined Wind+Solar cost allocations (VT-07).", "**Need:** No double-counting\n**Design:** S6 Winter allocator\n**Verify:** VT-07", "Test / Scoped Winter (R10)"],
        ["CST-03", "Zero delivered energy cases shall flag CAD/MWh as undefined rather than reporting $0.00/MWh or crashing (VT-10).", "**Need:** Numerical safety\n**Design:** S6 zero-energy guard\n**Verify:** VT-10", "Test / V1 Guarded, VT-10 Formal"],
        ["UNC-01", "Users shall be able to vary exclusion rules, setbacks (Strict vs. No-550m), spacing, and cost inputs transparently (VT-12).", "**Need:** Sensitivity testing\n**Design:** Explorer & V1 Opt\n**Verify:** VT-12", "Test & Demo / Fall Verified"],
        ["UNC-02", "Outputs shall identify missing inputs and unverified grid or municipal constraints alongside quantitative results.", "**Need:** Uncertainty honesty\n**Design:** Non-blocking flags\n**Verify:** Schema & UI check", "Inspection / Fall Complete"],
        ["REP-01", "Exports, runs, and HTML builds shall preserve data versions, parameters, and immutable SHA-256 manifests (`active_map_baseline.json`).", "**Need:** Auditability\n**Design:** S7 125-file guard\n**Verify:** Pre-run hash check", "Test & Insp. / Fall Verified"],
        ["REP-02", "Re-running from unchanged inputs shall yield identical outputs (Python-to-`jsc` ≤ 0.5% parity; VT-11).", "**Need:** Reproducibility\n**Design:** `optimizer_core.js` + `engine.py`\n**Verify:** VT-11 & `jsc` suite", "Test / Fall Verified"],
        ["UX-01", "HTML tools (Explorer 7.82 MB, Optimizer 3.34 MB) shall display zone ID, sources, units, and limits offline with zero CARTO keys in Git.", "**Need:** Usability & security\n**Design:** Single-file HTML + `.gitignore`\n**Verify:** Size & secret scan", "Inspection & Test / Fall Verified"],
        ["VNV-01", "All 27 requirements shall map to a tracked test (`VT-01`–`VT-12` or automated test) recording inputs, expected, actual, and pass status.", "**Need:** ENG 4000 evidence\n**Design:** S7 test suite + logs\n**Verify:** Test ledger audit", "Inspection / Active & Ongoing"],
        ["SAFE-01", "Every viewer, CSV, and report shall carry clear preliminary-screening notices and forbid ranking/approval/capacity claims (`scoring_enabled: false`).", "**Need:** Legal/ethical boundary\n**Design:** Fixed banners & schema\n**Verify:** String/manifest audit", "Inspection / Fall Verified"],
    ]
    w.table(
        req_headers,
        req_rows,
        col_widths_in=[0.65, 2.45, 2.1, 1.3],
        caption="Table 2.1: Updated 27-Requirement Baseline & End-to-End Traceability Matrix",
        font_pt=8.4,
        compact=True,
        center_align_cols={0},
    )

    w.heading("2.3 Scope Changes & Requirements Impact Since September", level=2)
    chg_headers = ["Scope Change / Refinement", "Trigger & Evidence", "Design & Interface Impact", "Schedule, Cost & Risk Effect"]
    chg_rows = [
        ["Wind-Only → Wind & Solar Comparison (Nov 6)", "Peer review & course feedback formalized dual-technology and shared-limit comparisons.", "Expanded WP-03/04/05 schemas for PV cases, combined limits (ELE-01), and asset allocation (CST-02).", "Added 130 h to WP-03/04 plan; $0 cost; introduced Risk R10 (double-counting)."],
        ["Removed Unverified Numerical Targets (Nov 8)", "Appendix G noted peer-review precision numbers lacked an independent calibration model.", "Deferred formal tolerances until benchmark cases (`VT-01`–`VT-12`) are agreed; locked GIS/parity checks first.", "Kept V&V honest (`VT-01`–`VT-12` slated Feb 15 – Apr 9)."],
        ["Added 50 m OSM Hybrid & Min-Patch Filter (Nov 27–29)", "Huntsville pilot showed provincial built-up polygons left 83% suburban fragment overlap.", "Added OSM PBF (94,916 landuse, 772,388 buildings) + StatCan 2021 Pop Centres + ODB v3 to `EPSG:26917` masks.", "Absorbed in 1 week via parallel runs (no slip to Dec 6); retired GIS risk R2."],
        ["Added No-550m Sensitivity, Exclusion Explorer & V1 Optimizer (Nov 30 – Dec 5)", "Strict 550 m wind left 1.71 km² in SW Ontario; team needed interactive rule checks and baseline LCOE metrics.", "Built 24-bit RGBA Explorer (7.82 MB) and S5/S6 V1 Optimizer (3.34 MB) matching Python within ≤ 0.5% in `jsc`.", "Delivered V1 ahead of T13 Winter schedule; $0 spend; protected 125 baseline map files."],
    ]
    w.table(
        chg_headers,
        chg_rows,
        col_widths_in=[1.4, 1.5, 1.85, 1.75],
        caption="Table 2.2: Requirements & Scope Change Impact Analysis (Sep–Dec 2026)",
        font_pt=8.8,
    )

    # =========================================================================
    # 3.) BASELINE DESIGN (WATERFALL METHODOLOGY)
    # =========================================================================
    w.heading("3.) Baseline Design (Waterfall Methodology)", level=1, page_break=True)
    w.heading("3.1 Design Problem & Objectives", level=2)
    w.p(
        "Information needed for early Ontario REZ planning—wind and solar resources, municipal records, agricultural soil classes, environmental buffers, and transmission corridors—is spread across separate agencies using incompatible formats, map projections, and public licences [1], [8], [14], [15]. Public utility maps also omit available substation headroom, making it easy to confuse proximity with real connection capacity [3]. To address Objectives O1–O8 from Progress Report 1, our software baseline delivers four core functions:"
    )
    w.numbered_step(1, "**Screen Conflict-Free Land (O1):** Subtract urban areas, buildings, water, wetlands, protected land, and prime soils without double-counting overlaps.")
    w.numbered_step(2, "**Group Contiguous Candidate REZs (O2):** Filter out tiny slivers (< 5 ha solar / < 25 ha wind) and cluster coherent parcels near grid lines.")
    w.numbered_step(3, "**Test Rule & Setback Sensitivities (O7):** Compare strict 550 m wind setbacks against physical-only 0 m masks and let users toggle exclusion layers live.")
    w.numbered_step(4, "**Compare Energy, Connections & Indicative Cost (O3–O6, O8):** Estimate V1 generation, grid tie-in distances, and Screening LCOE (`CAD/MWh` and `MWh/$1k`), setting up Winter hourly and network validation.")
    w.end_list()

    w.heading("3.2 Feasibility Analysis Across Four Dimensions", level=2)
    feas_headers = ["Dimension", "Fall Baseline Evidence", "Identified Constraints & Mitigations"]
    feas_rows = [
        ["Technical", "250 m provincial run evaluated 15.85M cells; 50 m regional runs covered 37,974 km² (SW Ontario) and 42,099 km² (Central Shield) on student laptops. V1 Optimizer solves all 43 REZs in under 10 s.", "Raw GIS snapshots total 21.7 GB and exceed browser limits. Mitigated via offline `EPSG:26917` rasterization, polygon simplification (0.00015°), and 24-bit `EPSG:3857` PNG bitmasks."],
        ["Economic", "Direct software and data spending is $0.00 CAD out of the $200 ENG 4000 budget using Python, Leaflet, and open datasets. Screening benchmarks use published ATB [16], IESO [17], and AEMO [18] inputs.", "CARTO basemap rate limits and zero cloud budget. Mitigated with self-contained local HTML viewers and OpenStreetMap fallback tiles."],
        ["Legal & Ethical", "Every dataset carries verified Open Government Licence – Ontario [14], Open Government Licence – Canada [15], or ODbL 1.0 [12] terms. Restricted utility models are excluded; First Nation reserves are excluded and shaded separately.", "Private CARTO key must stay out of Git. Mitigated via `.gitignore` rules and an automated pre-push secret check."],
        ["Operational", "Non-specialists open prebuilt HTML tools in any browser via one-click `.command` (macOS) or `.bat` (Windows) launchers without installing GIS software.", "Contributors without full Python environments cannot re-run raw rasters. Mitigated by pinning `requirements*.txt` files and documenting clean-clone builds."],
    ]
    w.table(feas_headers, feas_rows, col_widths_in=[1.1, 2.7, 2.7], caption="Table 3.1: Four-Dimension Feasibility Summary", font_pt=9.2)

    w.heading("3.3 Concept Selection Strategy", level=2)
    w.p(
        "During conceptual design, we screened four concepts: Concept A (Resource Viewer), Concept B (GIS Screening Only), Concept C (GIS Screening with Representative Engineering Cases), and Concept D (Full Ontario Power-Flow Network). Concept D was rejected because confidential IESO and Hydro One network topology is unavailable publicly. We selected **Concept C** (4.35 / 5.00 in our weighted decision matrix, detailed in Section 5) because it keeps land screening strictly rule-based while adding transparent yield, grid tie-in, and LCOE comparisons, with Concept B kept as our documented fallback."
    )

    w.heading("3.4 System Architecture, 7 Subsystems & Interface Control", level=2)
    w.p(
        "The software follows a 7-subsystem modular architecture (**Figure 3.1**) derived from Progress Report 1 Figure 6.1 and our team design draft, connected through six file-level Interface Control Contracts (**Table 3.2** and **Table 3.3**)."
    )
    w.figure(figs["architecture"], "Figure 3.1: Seven-Subsystem Architecture & Interface Bus Linking Fall Screening and Winter Phase 2 Modules")

    sub_headers = ["Subsystem (PR1 / Draft)", "Active Code & Data Modules", "Current Fall Scope & Planned Winter Extension"]
    sub_rows = [
        ["1. Data Preparation & Governance", "`tools/screening/{download_grid.py, download_vectors.py, download_rasters.py}`, `tools/clustering/{acquire_sw_ontario.py, acquire_central_shield.py, extract_wco.py}`", "**Fall Done:** Ingests public LIO, StatCan, OSM PBF, NRCan MRDEM, AAFC/OMAFA, GWA/GSA, and Sept 2025 WCO PDF; records SHA-256 provenance manifests."],
        ["2. Land Screening", "`tools/screening/{provincial_run.py, regional_run.py}`, `tools/clustering/{run_sw_ontario_screen.py, run_central_shield_screen.py, run_sw_wind_no550m_scenario.py}`", "**Fall Done:** Builds separate Wind & Solar 3-state masks (1 = Red, 2 = Amber, 3 = Green) at 250 m (`EPSG:10820`) and 50 m (`EPSG:26917`) + 24-bit Exclusion Explorer (`build_exclusion_explorer.py`)."],
        ["3. Wind & Solar Assessment", "`tools/clustering/run_sw_ontario_clustering.py`, `tools/clustering/run_osm_screened_clustering.py`, `tools/optimizer/engine.py`", "**Fall V1:** Groups patches (≥ 5 ha Solar / ≥ 25 ha Wind) via K-Means, Ward & HDBSCAN (α = 0.35) into 43 REZs; computes V1 shear/Weibull & PV yield. **Winter:** Hourly alignment (`T07`)."],
        ["4. Connection Comparison", "`tools/clustering/cluster_screened.py` (corridors), `tools/optimizer/engine.py` (substation tie-in)", "**Fall V1:** Pairs every REZ with mapped Hydro One/LIO/OSM substations (≤ 60 km) and flags Wind+Solar co-location pairs (≤ 15 km). **Winter:** Compare alternative connection routes (`T09`)."],
        ["5. Electrical Analysis", "`tools/optimizer/{engine.py, optimizer_core.js}` (voltage tiers & losses)", "**Fall V1 Tiered:** Applies 115 / 230 / 500 kV tiers, 0.04%/km distance loss, and scale curtailment. **Winter (T10):** Combined shared-limit flow checks (`VT-05`, `VT-06`) & `pandapower` cross-check (`VT-08`)."],
        ["6. Cost & Scenario Assessment", "`data/optimizer/cost_assumptions.json`, `tools/optimizer/engine.py`", "**Fall V1:** Calculates Screening Delivered LCOE (`CAD/MWh`) and `MWh/$1k` over 25/30 yr lifetimes plus Strict vs. No-550m comparisons. **Winter (T11):** Update to 2025 ATB & split shared assets (`VT-07`)."],
        ["7. Viewers, Integration & V&V", "`build_map.py`, `src/*`, `tools/optimizer/build_optimizer.py`, `tools/screening/common.py`, `tests/*`", "**Fall Done:** Generates `Ontario REZ Screening Map.html`, `Exclusion Sensitivity Explorer.html`, and `REZ Zone Optimizer.html`; runs 125-file SHA-256 guard & 18 automated Python/`jsc` checks. **Winter:** `VT-01`–`VT-12`."],
    ]
    w.table(sub_headers, sub_rows, col_widths_in=[1.35, 2.25, 2.9], caption="Table 3.2: System Decomposition Across 7 Subsystems & Built Codebase", font_pt=8.7)

    icd_headers = ["ICD ID", "Producer → Consumer", "Data Contract / File Schema & CRS", "Validation Rule"]
    icd_rows = [
        ["ICD-1", "1. Data Prep → 2. Screening", "Prepared GeoPackages (`osm_*.gpkg`, `canvec_*.gpkg`) & GeoTIFFs (`mrdem30-slope-*.tif`) in `EPSG:26917`.", "Non-empty geometries, SHA-256 manifest match, valid CRS."],
        ["ICD-2", "2. Screening → 3. REZ Assessment", "`wind_status.tif`, `solar_status.tif`, `*_reasons.tif` (uint8/uint32, 50 m `EPSG:26917`).", "Only Status 3 enters clustering; 0.0000 overlap with urban/buildings."],
        ["ICD-3", "2. Screening → 7. Explorer UI", "24-bit RGBA PNG bitmasks + `EPSG:3857` bounding boxes bundled inside Explorer HTML.", "Domain area diff vs. native UTM ≤ 0.12% across all 3 regions."],
        ["ICD-4", "3. REZ Clusters → 4–6. Opt Engine", "`Location Clusters.csv` (45 cols), `cells.geojson` (`EPSG:4326`), substations & `hydro_sites.geojson`.", "Unique `cell_id` join; placed turbines inside Status-3 polygons."],
        ["ICD-5", "6. Cost/Engine → 7. Optimizer UI", "`REZ Zone Optimizer.html` (3.34 MB), `All Zones Screening LCOE Summary.csv` (43 rows), `manifest.json`.", "`jsc` parity ≤ 0.5%, `MWh/$1k = 1000/LCOE ± 0.02`, zero secrets."],
        ["ICD-6", "7. Baseline Guard → All Pipelines", "`data/screening/manifests/active_map_baseline.json` (125 protected SHA-256 entries).", "`common.check_map_unchanged()` returns `unchanged: True`."],
    ]
    w.table(icd_headers, icd_rows, col_widths_in=[0.65, 1.35, 2.55, 1.95], caption="Table 3.3: Subsystem Interface Control Document (ICD-1 through ICD-6)", font_pt=8.8, center_align_cols={0})

    w.heading("Operational Concept Across Stakeholders", level=3)
    w.bullet("**Energy Planner / Reviewer:** Opens prebuilt local HTML files via desktop launchers (`Open REZ Screening Map.command`, `Open Exclusion Sensitivity Explorer.command`, `Open REZ Zone Optimizer.command`) to inspect constraints and test assumptions with no installation.")
    w.bullet("**Research Operator:** Re-runs regional screening, clustering, and optimizer pipelines (`run_sw_ontario_screen.py`, `run_sw_ontario_clustering.py`, `build_optimizer.py`) against the locally cached 21.7 GB public archive.")
    w.bullet("**Maintainer / QA:** Runs the automated `unittest` + JavaScriptCore (`jsc`) parity suite and verifies `common.check_map_unchanged()` before committing updates.")
    w.end_list()

    w.heading("3.5 Core Engineering Equations & Analytical Models", level=2)
    w.p(
        "The V1 generation and cost engine (`tools/optimizer/engine.py` and `optimizer_core.js`) evaluates wind and solar potential from Global Wind Atlas 4.0 [19] and Global Solar Atlas [20] inputs using standard atmospheric boundary-layer and solar-radiation fundamentals [21], benchmark economic parameters [16], [17], [18], bitmask algebra, and blended clustering. Winter Phase 2 will extend this steady-state formulation with hourly ERA5 single-levels reanalysis (`u100`, `v100`, `ssrd`, `t2m`) [22] and NASA POWER hourly series [23]."
    )

    w.heading("3.5.1 Wind Aerodynamics, Power Curve & Wake Losses", level=3)
    w.p("We scale 100 m mean wind speed to turbine hub height, integrate a Rayleigh speed distribution (k = 2.0) over 120 velocity bins against a generic pitch-regulated power curve, and apply a rotor-spacing wake penalty:")
    w.eq("v_{hub} = v_{100} · (H_{hub} / 100)^{α},    α = 0.16", "1")
    w.eq("v_{rated} = clamp( [ (P_{rated} · 10^{6}) / (0.5 · ρ · π · (D / 2)^{2} · C_{p,max}) ]^{1/3}, 10.0, 13.5 )  [m/s]", "2")
    w.eq("CF_{wind,gross} = (1 / P_{rated}) · Σ_{i=0}^{119} [ exp(−(v_{i} / c)^{k}) − exp(−(v_{i+1} / c)^{k}) ] · P(v_{mid,i}),    k = 2.0", "3")
    w.eq("L_{wake}(d, N) = clamp( 0.08 · (7 / d)^{1.45} · (1 − 0.35 · exp(−(N − 2) / 5)), 0.015, 0.30 )    (N ≥ 2)", "4")
    w.bullet("**Symbols & Greedy Siting:** Here v_{100} is mean 100 m wind speed (m/s) [19], ρ = 1.225 kg/m³ is air density, C_{p,max} = 0.45, c = v_{hub} / Γ(1 + 1/k), and d ∈ [3, 10] is turbine spacing in rotor diameters D. Candidate points inside Status-3 UTM cells are ranked by S_{w} = 2 v_{100} − 0.05 d_{grid} − 0.10 θ_{slope} and placed greedily subject to Euclidean UTM separation ≥ d · D.")
    w.end_list()

    w.heading("3.5.2 Solar Density, Shading & Net Delivered Energy", level=3)
    w.p("Utility PV layout density scales linearly with Ground Coverage Ratio (GCR), trading higher MW/km² against row shading before applying plant availability, electrical, distance, and curtailment factors:")
    w.eq("ρ_{solar} = 35.0 · (GCR / 0.40)  [MW_{AC} / km²];    L_{shade} = clamp( (0.01 + 0.24 · max(0, GCR − 0.25)^{1.65}) · f_{track}, 0.005, 0.25 )", "5")
    w.eq("E_{net} = P_{MW} · 8.76 · CF_{gross} · (1 − L_{wake/shade}) · (1 − L_{clip}) · (1 − L_{avail}) · (1 − L_{elec}) · (1 − L_{dist}) · (1 − L_{curt})  [GWh/yr]", "6")

    w.heading("3.5.3 Discounted Cash Flow & Screening LCOE", level=3)
    w.p("We annualize generation capital and voltage-tiered substation/line tie-in costs over 25-year (wind) or 30-year (solar) project lifetimes at r = 7% to compute Screening LCOE (CAD/MWh) and MWh delivered per $1,000 invested:")
    w.eq("CRF(r, N) = [ r · (1 + r)^{N} ] / [ (1 + r)^{N} − 1 ];    CapEx_{tx} = C_{sub}(tier) + C_{line}(tier) · d_{grid,km}", "7")
    w.eq("LCOE_{delivered} = [ CRF · (CapEx_{gen} + CapEx_{tx}) + OpEx_{annual} ] / (E_{net} · 1000)  [CAD/MWh];    MWh/$1k = 1000 / LCOE_{delivered}", "8")

    w.heading("3.5.4 24-Bit Exclusion Bitmask & Blended HDBSCAN Distance", level=3)
    w.p("In the Exclusion Sensitivity Explorer, up to 14 binary constraint masks pack into the RGB channels of Web Mercator PNG tiles for instant bitwise toggling, while REZ clustering balances spatial proximity with standardized site features:")
    w.eq("Bitmask(x, y) = R(x, y) + (G(x, y) << 8) + (B(x, y) << 16);    Blocked(x, y) = (Bitmask(x, y) & ActiveMask) ≠ 0", "9")
    w.eq("D_{blended}(i, j) = (1 − α) · D_{spatial}(i, j) + α · D_{feature}(i, j),    α = 0.35", "10")

    w.heading("3.6 Reproducibility Procedure & Visual Outputs", level=2)
    w.p("A reviewer can rebuild the Fall deliverables from a clean repository clone using Python 3.9+ and pinned requirement manifests (`requirements.txt`, `requirements-screening.txt`, `requirements-clustering.txt`):")
    w.numbered_step(1, "**Configure Local Basemap Key (Optional):** Copy `map/assets/carto_basemaps.example.json` to `carto_basemaps.json` or set `REZ_CARTO_KEY` (maps fall back cleanly to OpenStreetMap if omitted).")
    w.numbered_step(2, "**Build Main Screening Map:** Run `python3 build_map.py` to generate `Ontario REZ Screening Map.html`.")
    w.numbered_step(3, "**Build Explorer & V1 Optimizer:** With cached prepared rasters, run `./tools/run_python.sh tools/screening/build_exclusion_explorer.py` and `./tools/run_python.sh tools/optimizer/build_optimizer.py`.")
    w.numbered_step(4, "**Run Automated Tests:** Execute `./tools/run_python.sh -m unittest tests/test_rez_optimizer.py tests/test_exclusion_explorer.py tests/test_sw_ontario_rez.py tests/test_central_shield_rez.py`. **Figures 3.2–3.4** show key outputs.")
    w.end_list()

    w.figure(ROOT / "outputs/screening/2026-11-25-ontario-siting-02/Ontario Siting Overview.png", "Figure 3.2: Provincial 250 m Ontario Siting Screen Overview — Wind (1,329,774 Potential Cells) & Solar (1,811,266 Potential Cells)", max_width_in=6.0)
    w.figure(ROOT / "outputs/clustering/2026-11-29-sw-ontario-osm-01/Screened Clustering Comparison.png", "Figure 3.3: Southwestern Ontario 50 m Hybrid OSM REZ Clustering (Strict 550 m Wind vs. 13 HDBSCAN Solar REZs)", max_width_in=6.0)
    w.figure(ROOT / "outputs/clustering/2026-11-29-sw-ontario-osm-02-wind-no550m/Screened Clustering Comparison.png", "Figure 3.4: Southwestern Ontario Wind No-550 m Building Setback Sensitivity (16 HDBSCAN Wind REZs, 94.46 km²)", max_width_in=6.0)

    # =========================================================================
    # 4.) BASELINE DESIGN COMPLIANCE ANALYSIS
    # =========================================================================
    w.heading("4.) Baseline Design Compliance Analysis (Waterfall Methodology)", level=1)
    w.heading("4.1 Requirements Compliance Matrix (Including Planned VT-01 to VT-12)", level=2)
    w.callout(
        "Verification Honesty Policy (Verification Plan)",
        "Only checks that have actually run against current Fall code are marked Verified or V1 Active below. Controlled verification tests VT-01 through VT-12 that require Winter hourly/network completion or independent sign-off remain marked \"Not Run (Winter)\" — including our controlled 100 ha overlapping-exclusion reference case (100 − (30 + 20 − 10) = 60 ha) and pandapower [24] electrical cross-checks.",
    )
    comp_headers = ["Req Group", "Status Today", "Verified Fall Evidence & Scheduled Winter Verification (VT-01 to VT-12)"]
    comp_rows = [
        ["DATA-01..03", "**Verified (Fall)**", "100% public inputs logged in `data/provenance/` & `data/screening/manifests/`; 34 SW Ontario sources mapped in `SW Ontario Data Sources Map.html`."],
        ["GIS-01..03", "**Verified (Fall)**\n(VT-01..03 Winter)", "250 m screen checked 997 fingerprints & 184.3M display pixels (`validation_summary.json`). 50 m SW/Shield runs verified 0.0000 developed overlap and 100% patch compliance (≥ 5 / ≥ 25 ha). Formal VT-01 (100 ha − 30/20/10 overlap = 60 ha benchmark), VT-02, & VT-03 scheduled Feb–Apr."],
        ["GEN-01..04", "V1 Active (Fall)\n(Winter V2 Hourly)", "V1 Optimizer computes shear/Weibull wind CF (43.04% net in SW REZ 1), PV GCR/tracker CF (16.22%), and checks 100% UTM polygon containment & pairwise spacing. Winter adds hourly ERA5/NASA POWER profiles (`T07`)."],
        ["CON-01..03", "**Verified (Fall)**", "All 43 REZs matched to Hydro One/LIO/OSM substations; 3 strict and 11 No-550m shared grid pairs (≤ 15 km) found in SW Ontario (3/6 in Shield). Capacity-claim disclaimers verified."],
        ["ELE-01..02", "V1 Tiered\n(VT-05/06/08 Win)", "V1 applies 115 / 230 / 500 kV tiers and 0.04%/km loss. Combined Wind+Solar shared limits (`VT-05`, `VT-06`) and independent hand/`pandapower` [24] checks (`VT-08`) run in Winter WP-04/WP-06."],
        ["ENE-01..02", "**Verified (Fall V1)**\n(VT-04 Winter)", "Gross GWh, wake/shading/electrical/curtailment losses, and Net GWh display separately in V1 UI & CSVs. Zero-generation interval test (`VT-04`) slated for Winter hourly suite."],
        ["CST-01..03", "V1 Single-Zone\n(VT-07/09/10 Win)", "V1 computes CRF LCOE & MWh/$1k across all 43 REZs (`cost_assumptions.json`). Shared-asset single counting (`VT-07`), independent ledger (`VT-09`), and zero-energy guard (`VT-10`) verify in Winter."],
        ["UNC-01..02", "**Verified (Fall)**\n(VT-12 Formal)", "Explorer toggles 14 Ontario & 13 regional constraint layers; No-550m wind scenario quantified; non-blocking flags kept (`VT-12` formal scenario log in Winter)."],
        ["REP-01..02", "**Verified (Fall)**\n(VT-11 Formal)", "`common.check_map_unchanged()` confirmed all 125 baseline map files unchanged (`2f012ab1...`). Python-to-`jsc` parity passed `< 0.5%` across Wind & Solar KPIs."],
        ["UX-01, VNV-01, SAFE-01", "**Verified (Fall)**\n(VNV Ongoing)", "Offline HTML viewers ≤ 7.82 MB; 0 CARTO secrets in Git; `scoring_enabled: false` and disclaimers verified in all manifests and HTML outputs; formal `VT-01`–`VT-12` sign-off in Winter."],
    ]
    w.table(
        comp_headers,
        comp_rows,
        col_widths_in=[0.95, 1.35, 4.2],
        caption="Table 4.1: Requirements Compliance & Verification Status Matrix",
        font_pt=8.7,
        center_align_cols={0, 1},
    )

    w.heading("4.2 System Performance & Resource Budgets", level=2)
    perf_headers = ["Resource / Performance Parameter", "Target Budget", "Measured Fall Baseline", "Margin / Status"]
    perf_rows = [
        ["GitHub Tracked Repository Size (`map/`)", "≤ 50 MB (GitHub friendly)", "21.43 MB (336 files; max file 3.80 MB GeoJSON)", "57% below limit (Pass)"],
        ["Local Raw & Prepared GIS Archive", "≤ 30 GB workstation disk", "21.7 GB (`raw` 20 GB + `prepared` 1.7 GB; gitignored)", "28% margin (Pass)"],
        ["Exclusion Sensitivity Explorer HTML", "≤ 15 MB self-contained", f"{m['exp_manifest']['html_mb']} MB (Ontario bitmask {exp_r['ontario_all']['png_mb']} MB)", "48% below limit (Pass)"],
        ["V1 REZ Zone Optimizer HTML", "≤ 15 MB self-contained", f"{opt_m['html_mb']} MB (all {opt_m['zones_total']} real zones + grid context)", "78% below limit (Pass)"],
        ["Urban / Building Overlap in Clusters", "0.0000 overlap fraction", "0.0000 across all 50 m SW Ontario & Central Shield REZs", "Exact zero conflict (Pass)"],
        ["Automated Verification Execution Time", "≤ 10 s active regression", "3.64 s across 18 Python + `jsc` unit & geometry checks", "64% time margin (Pass)"],
    ]
    w.table(
        perf_headers,
        perf_rows,
        col_widths_in=[2.05, 1.4, 1.9, 1.15],
        caption="Table 4.2: Measured Fall Performance & File Footprint Budgets",
        font_pt=9.0,
        center_align_cols={3},
    )

    w.heading("4.3 Quantitative Prototype Results, Strengths & Limitations", level=2)
    res_headers = ["Study Domain & Scenario", "Land / Patch Scale", "HDBSCAN REZs", "Est. / Optimal V1 Output Highlight"]
    res_rows = [
        ["All Ontario 250 m Provincial Screen", "986,005 km² domain (15.85M cells)", "N/A (Grid screen)", f"{prov['cell_counts']['wind']['3']:,} Wind / {prov['cell_counts']['solar']['3']:,} Solar potential cells"],
        ["SW Ontario Solar (50 m Hybrid)", f"{sw1['solar']['candidate_area_km2']:.2f} km² ({sw1['solar']['connected_component_count']} patches ≥ 5 ha)", f"{sw1['solar']['hdbscan_rez_count']} REZs + {sw1['solar']['hdbscan_outlier_patches']} outliers", f"~41,709 MW total; Top SW Solar (REZ 7): {sw_sol7['lcoe_cad_mwh']} CAD/MWh ({sw_sol7['mwh_per_1k']} MWh/$1k); REZ 1: {s_def['lcoe_cad_mwh']} CAD/MWh"],
        ["SW Ontario Wind Strict (550 m Setback)", f"{sw1['wind']['candidate_area_km2']:.2f} km² ({sw1['wind']['connected_component_count']} patches ≥ 25 ha)", "0 clusters (6 pockets)", "~6.82 MW total; 3 Wind+Solar shared grid pairs (≤ 15 km)"],
        ["SW Ontario Wind No-550m Sensitivity", f"{sw2['wind']['candidate_area_km2']:.2f} km² ({sw2['wind']['connected_component_count']} patches ≥ 25 ha)", f"{sw2['wind']['hdbscan_rez_count']} REZs + {sw2['wind']['hdbscan_outlier_patches']} outliers", f"~377.84 MW total; REZ 1 Opt: {w_def['installed_mw']:.0f} MW, {w_def['net_gwh']} GWh/yr, {w_def['lcoe_cad_mwh']} CAD/MWh ({w_def['mwh_per_1k']} MWh/$1k)"],
        ["Central Shield Solar (50 m Hybrid)", f"{cs1['solar']['candidate_area_km2']:.2f} km² ({cs1['solar']['connected_component_count']} patches ≥ 5 ha)", f"{cs1['solar']['hdbscan_rez_count']} REZs + {cs1['solar']['hdbscan_outlier_patches']} outliers", "~5,175.7 MW total; V1 Optimizer screens 3 regional Solar REZs"],
        ["Central Shield Wind (Strict / No-550m)", f"{cs1['wind']['candidate_area_km2']:.2f} → {cs2['wind']['candidate_area_km2']:.2f} km²", f"{cs1['wind']['hdbscan_rez_count']} → {cs2['wind']['hdbscan_rez_count']} REZs", "~26.2 → ~169.1 MW total; 3 → 6 shared grid corridor pairs"],
    ]
    w.table(res_headers, res_rows, col_widths_in=[1.65, 1.5, 1.15, 2.2], caption="Table 4.3: Consolidated Provincial, Regional Clustering & V1 Optimizer Results", font_pt=9.0)

    w.figure(figs["optimizer"], "Figure 4.1: V1 REZ Optimizer Quantitative Output — Power Curve, Wake Curve, SW Ontario REZ 1 LCOE Sweet Spot, and Top 10 Zone Comparison")

    w.heading("Design Strengths & Remaining Winter Gaps", level=3)
    w.bullet("**Key Strengths Built in Fall:** Zero developed-land overlap across 80,073 km² of 50 m regional screens, 100% reproducible manifests, zero software cost, and instant offline HTML portability.")
    w.bullet("**Steady-State Generation Only (V1):** V1 uses annual Weibull wind curves and monthly solar weights; Winter adds 8,760-hour ERA5 [22] / NASA POWER [23] series aligned between technologies.")
    w.bullet("**Representative Transmission Limits:** V1 prices tiered single-zone spur lines (`115/230/500 kV`) without AC contingency or shared trunk splitting; Winter implements combined export limits (`VT-05`, `VT-06`, `VT-07`, `VT-08`).")
    w.bullet("**Pending Windows & Formal Test Sign-Off:** Cross-platform `.bat` verification and all 12 controlled `VT-01`–`VT-12` test records run during `Feb 15 – Apr 9`.")
    w.end_list()

    # =========================================================================
    # 5.) TRADE-OFF STUDY IDENTIFICATION
    # =========================================================================
    w.heading("5.) Trade-off Study Identification (Waterfall Methodology)", level=1)
    w.heading("5.1 System Concept Selection & Sensitivity Check", level=2)
    w.p(
        "After establishing requirements, we scored four system architectures in `ENG4000_G17_Trade_Studies.xlsx` across five weighted criteria (`Table 5.1`). **Concept C** (GIS Screening with Representative Engineering Cases) scored **4.35 / 5.00**, ahead of Concept B (4.05) and Concept A (2.85). Concept D (Detailed Ontario Grid Model, 3.20*) failed our public-data hard gate because restricted IESO and Hydro One models are unavailable."
    )
    pugh_headers = ["Evaluation Criterion", "Weight", "Concept A:\nViewer", "Concept B:\nGIS Screen", "Concept C:\nGIS + Cases (Sel.)", "Concept D:\nFull Grid"]
    pugh_rows = [
        ["Planning Usefulness (land, gen, grid, cost)", "25%", "2", "4", "5", "5"],
        ["Engineering Breadth & Interface Depth", "25%", "1", "3", "5", "5"],
        ["Independent Testability & Reproducibility", "20%", "3", "4", "4", "2"],
        ["Public Data Availability", "15%", "5", "5", "4", "1"],
        ["Schedule Practicality (ENG 4000)", "15%", "5", "5", "3", "1"],
        ["Weighted Total (out of 5.00)", "100%", "2.85", "4.05", "4.35 (Selected)", "3.20* (Excluded)"],
    ]
    w.table(
        pugh_headers,
        pugh_rows,
        col_widths_in=[2.1, 0.65, 0.85, 0.9, 1.05, 0.95],
        caption="Table 5.1: Weighted System Concept Decision Matrix (Source: ENG4000_G17_Trade_Studies.xlsx)",
        font_pt=8.8,
        center_align_cols={1, 2, 3, 4, 5},
        bold_last_row=True,
    )
    w.callout(
        "Schedule-Sensitivity Check",
        "As documented in our Trade Studies workbook, shifting 10% weight from Engineering Breadth (25% → 15%) to Schedule Practicality (15% → 25%) raises Concept B (4.05 → 4.25) above Concept C (4.35 → 4.15). That is why we built and locked our full GIS screening layer first (Concept B milestone complete in November) before adding the V1 Optimizer and Winter engineering cases.",
    )

    w.heading("5.2 Subsystem Design & Fall Prototype Trade-Offs", level=2)
    w.p(
        "Table 5.2 summarizes the six baseline subsystem trade-offs (`DS-01`–`DS-06`, scored 40% engineering fit, 25% public data, 20% testing, 15% schedule) alongside three Fall prototype trades (`FT-1`–`FT-3`) made after testing early pilots."
    )
    ts_headers = ["Decision ID", "Options Evaluated (Weighted Scores)", "Selected Choice & Engineering Evolution"]
    ts_rows = [
        ["DS-01: Analysis Geometry", "Existing polygons (4.20) / Common grid (4.45) / Hybrid (4.25)", "**Selected Common Grid + Patch Polygons.** 250 m national grid & 50 m regional UTM grid keep area calculations consistent; polygons report cluster boundaries."],
        ["DS-02: Wind & Solar Resource Inputs", "Maps only (4.20) / Full hourly only (3.85) / Hybrid maps + aligned profiles (4.25)", "**Selected Hybrid.** Global Wind/Solar Atlases provide spatial screening; hourly ERA5 [22] / NASA POWER [23] series calibrate representative Winter cases."],
        ["DS-03: Grid Connection Context", "Proximity only (3.80) / Public guidance (4.25) / Detailed model (3.85)", "**Selected Public Guidance + Representative Cases.** Avoids false capacity claims while still comparing 115 / 230 / 500 kV tie-in costs."],
        ["DS-04: Constraint Handling", "Hard exclusion (3.30) / Weighted penalty (3.35) / Flag + defer (4.85)", "**Selected Verified Exclusions + Non-Blocking Flags.** Strict statutory layers exclude land; unconfirmed constraints remain yellow review flags."],
        ["DS-05: Zone Comparison Method", "Separate indicators (4.60) / Rule-based tiers (4.65) / Weighted score (3.40)", "**Selected Rule Tiers + Separate Metrics.** Disabled black-box scoring (`scoring_enabled: false`) so trade-offs stay inspectable."],
        ["DS-06: User Result Interface", "Report tables (4.20) / Desktop QGIS (4.65) / Interactive web UI (4.10)", "**Evolved to Self-Contained HTML.** Initially targeted desktop QGIS (`4.65`), then shifted to single-file Leaflet + SVG HTML viewers (Explorer & Optimizer) so stakeholders need zero setup."],
        ["FT-1: Urban Screening Source (Nov 27)", "LIO Built-Up only (~83% Huntsville error) vs. 50 m OSM + ODB v3 + StatCan 2021 + AAFC hybrid", "**Selected Hybrid OSM.** Dropped false-positive suburban fragments to exact 0.0000 developed-land overlap across 80,073 km²."],
        ["FT-2: REZ Clustering Algorithm", "Coordinate K-Means vs. Spatial Ward vs. Patch-Coherent HDBSCAN (α = 0.35)", "**Selected HDBSCAN (with K-Means & Ward also plotted).** Keeps 2,760 lone SW Solar patches as outliers instead of forcing distant towns together."],
        ["FT-3: Wind Setback & Layout Defaults", "Strict 550 m only (1.71 km² SW) vs. Dual No-550m (94.46 km²); 3D vs. 7D (7.54% wake) vs. 10D; Fixed ($1,350/kW) vs. Tracker ($1,520/kW)", "**Selected Dual Reporting + 7D / Tracker Defaults.** Exposes full policy effect while letting users step 3D–10D spacing and fixed vs. tracker modes live."],
    ]
    w.table(ts_headers, ts_rows, col_widths_in=[1.45, 2.05, 3.0], caption="Table 5.2: Subsystem Design (`DS-01`–`DS-06`) & Fall Prototype (`FT-1`–`FT-3`) Trade-Offs", font_pt=8.6)

    # =========================================================================
    # 6.) SUSTAINABILITY AND UNINTENDED CONSEQUENCE ANALYSIS
    # =========================================================================
    w.heading("6.) Sustainability and Unintended Consequence Analysis", level=1)
    w.p(
        "Following our Progress Report 1 SDG review [25], the IEEE Code of Ethics [26], and Ontario Regulation 359/09 [13], we evaluated how the software influences planning outcomes and what harm could occur if outputs are misread:"
    )
    w.bullet("**UN SDGs & Product Sustainability (SDGs 7, 9, 11, 13, 15):** By grouping wind and solar parcels alongside transmission corridors (`Shared Grid Corridors.csv` — up to 11 pairs in SW Ontario No-550m and 6 in Central Shield), the tool supports lower-impact corridor sharing under SDG 7 (Clean Energy) and SDG 9 (Infrastructure) and protects CLI Class 1–3 farmland [9], wetlands, and provincial parks under SDGs 11 and 15. Because software alone builds zero turbines or solar panels, we do not claim quantified carbon reductions.")
    w.bullet("**Process & Computational Sustainability:** Running offline open-source Python scripts against a local data snapshot rather than continuous cloud instances eliminates recurring server energy use and hosting expenses.")
    w.bullet("**Indigenous Rights & Municipal Consent Boundaries:** First Nation reserves are excluded from candidate land, and Wind Concerns Ontario municipal listings [11] (148 of 414 municipalities provincially; 66 of 105 in SW Ontario) are shown as factual records without treating un-listed municipalities or Indigenous communities as having given project consent. Rights-holders are never treated as numerical weighting penalties.")
    w.end_list()

    sust_headers = ["Sustainability / Ethics Risk", "Potential Harm or Misuse", "Design Safeguard Built Into Fall Baseline"]
    sust_rows = [
        ["Capacity & Approval Misreading (R3, R9)", "Users treating green zones or Screening LCOE as legal permits or available Hydro One/IESO connection headroom.", "Global `scoring_enabled: false` and `ranking_enabled: false`; permanent disclaimers on every map, CSV, and Optimizer screen."],
        ["Community & Indigenous Consultation", "Assuming an un-flagged parcel is locally acceptable or overriding municipal / Indigenous processes.", "Excluded reserve polygons; retained WCO municipal flags and mandatory consultation / setback notes (O. Reg. 359/09)."],
        ["Data Privacy, Credentials & Licensing", "Leaking private browser tile keys (`CARTO`) or hiding source dates and licence conditions.", "Isolated `carto_basemaps.json` and 21.7 GB data via `.gitignore`; ran pre-push secret scans; cited all licences cleanly."],
        ["Environmental & Lifecycle Factors", "Overlooking slope erosion (MRDEM) or turbine blade / PV panel decommissioning at end of life.", "Applied terrain slope civil cost adders (`1.5–2.5%/deg`) and engineering review flags; documented lifecycle limits for Winter reviews."],
    ]
    w.table(sust_headers, sust_rows, col_widths_in=[1.5, 2.25, 2.75], caption="Table 6.1: Sustainability, Ethics & Unintended Consequence Mitigation Matrix", font_pt=9.0)

    # =========================================================================
    # 7.) PROJECT MANAGEMENT UPDATES (WATERFALL METHODOLOGY)
    # =========================================================================
    w.heading("7.) Project Management Updates (Waterfall Methodology)", level=1, page_break=True)

    w.heading("7.1 Project Task Management Status (WBS Updates)", level=2)
    w.p(
        "Our project retains the 7-package, 20-task WBS baseline (888 total planned hours) from `ENG4000_G17_WBS.xlsx` (**Figure 7.1**). **Table 7.1** summarizes status changes since November 8, including the expanded Fall OSM fix (`T04*`), 50 m regional screens (`T05*`, `T06*`), Exclusion Explorer (`T12*`), and early V1 REZ Zone Optimizer (`T13*`)."
    )
    w.figure(figs["wbs"], "Figure 7.1: Updated Group 17 Work Breakdown Structure (WP-01 to WP-07, T01–T20, 888 Planned Hours)")
    wbs_chg_headers = ["WBS ID (Hrs)", "Fall Status (Dec 6)", "Completed Work & Scope Updates Since Progress Report 1"]
    wbs_chg_rows = [
        ["WP-01 (48 h)", "**Complete**", "T01–T02 closed: finalized wind+solar problem statement and formalized all 27 requirements in Table 2.1."],
        ["WP-02 (80 h)", "**Complete**", "T03–T04* closed: completed IESO/AEMO research and added Geofabrik OSM PBF + StatCan ODB v3 + Pop Centres (`T04*`) to fix built-up omissions."],
        ["WP-03 (130 h)", "In Progress", "T05*–T06* delivered 50 m Wind/Solar regional screening, 43 HDBSCAN REZs, and No-550m sensitivity; hourly ERA5/NASA alignment (`T07`) runs Jan 8 – Feb 5."],
        ["WP-04 (150 h)", "In Progress", "T08 mapped public grid context and 14 shared corridor pairs; V1 single-zone tie-in sizing complete. Route comparison (`T09`) & combined flow/shared cost (`T10–T11`) run Winter."],
        ["WP-05 (220 h)", "In Progress", "T12* completed main map (88 MB local build) and 24-bit Explorer (7.82 MB); T13* delivered early V1 Optimizer (3.34 MB) + `jsc` tests. T14 full integration completes Mar 12."],
        ["WP-06 (160 h)", "Scheduled Winter\n(Early unit checks active)", "Maintained SHA-256 baseline guard (125 files) and 18 unit/`jsc` tests; formal `VT-01`–`VT-12` execution (`T15–T16`) runs Feb 15 – Apr 9."],
        ["WP-07 (100 h)", "Ongoing (Fall Done)", "T17–T18 closed on schedule (10 pre-PR1 minutes, Nov 6 Peer Review, Nov 8 PR1, Dec 4 Mini Capstone, Dec 6 Fall Report); Winter T19–T20 run Jan–Apr."],
    ]
    w.table(wbs_chg_headers, wbs_chg_rows, col_widths_in=[0.95, 1.25, 4.3], caption="Table 7.1: Updated WBS Work Package Status (888 Planned Team Hours)", font_pt=8.9, center_align_cols={0, 1})

    w.heading("7.2 Resource Allocation Matrix (RAM) & RACI", level=2)
    w.p(
        "**Table 7.2** shows planned team-hours across WP-01 to WP-07 and RACI ownership taken directly from `ENG4000_G17_Resource_Allocation_RACI_T18.xlsx` (888 hours total across the full two-term schedule; Julian's hours begin Oct 2). During late November, effort leaned more heavily toward software integration (Oscar) to resolve the 50 m OSM fix and build the Explorer/V1 Optimizer ahead of Winter; workload shifts heavily toward Hussein & Julian (`WP-03` hourly profiles), Derek (`WP-04` electrical/cost checks), and Aaser (`WP-06` formal `VT-01`–`VT-12` V&V) between January and April."
    )
    ram_headers = ["Work Package", "Muhammed\n(Coord)", "Aaser\n(V&V)", "Hussein\n(Wind)", "Julian\n(Solar)", "Derek\n(Grid)", "Oscar\n(GIS/UI)", "Planned\nTotal"]
    ram_rows = [
        ["WP-01 Requirements", "10 (A)", "5 (C)", "5 (I)", "6 (C*)", "18 (R/A)", "4 (R)", "48 h"],
        ["WP-02 Research & Data", "15 (C)", "25 (A/R)", "15 (C)", "12 (C)", "8 (I)", "5 (C)", "80 h"],
        ["WP-03 Wind & Solar Cases", "5 (I)", "6 (C)", "45 (A/R)", "45 (A/R)", "12 (C)", "17 (C)", "130 h"],
        ["WP-04 Grid & Cost Cases", "22 (C)", "16 (R/C)", "10 (I)", "9 (I)", "65 (A/R)", "28 (R/C)", "150 h"],
        ["WP-05 GIS & Integration", "45 (I)", "22 (C)", "25 (R/C)", "22 (R/C)", "36 (R/C)", "70 (A/R)", "220 h"],
        ["WP-06 Testing & Review", "18 (C)", "60 (A/R)", "22 (C)", "22 (C)", "16 (C)", "22 (R)", "160 h"],
        ["WP-07 PM & Reporting", "30 (A/R)", "18 (R)", "14 (R/C)", "16 (R*)", "15 (R/C)", "7 (R/C)", "100 h"],
        ["Total Full-Year Plan", "145 h", "152 h", "136 h", "132 h", "170 h", "153 h", "888 h"],
    ]
    w.table(
        ram_headers,
        ram_rows,
        col_widths_in=[1.48, 0.72, 0.72, 0.72, 0.72, 0.72, 0.72, 0.7],
        caption="Table 7.2: Planned Resource Allocation (Hours) & RACI Summary (*Julian joined Oct 2, 2026)",
        font_pt=8.4,
        center_align_cols={1, 2, 3, 4, 5, 6, 7},
        bold_last_row=True,
    )
    w.callout(
        "Actual Fall Hours Confirmation",
        "[TO BE FILLED BY TEAM: Confirm whether individual Fall timesheet hours match the WP-01/WP-02/WP-05 allocations above before final submission.]",
    )

    w.heading("7.3 Project Schedule & Milestone Variance Tracking", level=2)
    w.p(
        "**Figure 7.2** maps all 20 tasks across our September 21, 2026 – April 23, 2027 course timeline (`ENG4000_G17_Gantt_chart.xlsx`), and **Table 7.3** logs completed Fall milestones and upcoming Winter gates. Adding the 1-week OSM fix in late November was absorbed cleanly without delaying Mini Capstone Day (Dec 4) or this report (Dec 6), while V1 of Task T13 (REZ Optimizer) finished two months early."
    )
    w.figure(figs["gantt"], "Figure 7.2: Updated Group 17 Waterfall Gantt Schedule & Critical Path (Sep 21, 2026 – Apr 23, 2027)")
    gantt_headers = ["Course Milestone", "Schedule Date", "Fall Variance / Status", "Deliverable & Next Gate"]
    gantt_rows = [
        ["Fall Peer Review & PR1", "Nov 6 / Nov 8, 2026", "Complete (On Time)", "Presented scope/design cases; submitted 40-page Progress Report 1."],
        ["Software & Prototype Site Visits", "Nov 13 / Nov 20, 2026", "Complete (On Time)", "Demonstrated modular pipeline; pilot audit triggered 50 m OSM hybrid fix (Nov 27–29)."],
        ["Mini Capstone Day & Fall Final Report", "Dec 4 / Dec 6, 2026", "Complete (On Time; +V1 Opt)", "Delivered 50 m regional REZs, Explorer, V1 Optimizer, & unified Fall report."],
        ["Winter Casework & Peer Review", "Jan 8 – Feb 12, 2027", "Scheduled", "Complete hourly wind/solar alignment (T07), connection alternatives (T09), & V2 yield; present testing plan Feb 12."],
        ["Integration & Formal V&V Window", "Feb 15 – Apr 9, 2027", "Scheduled (Critical Path)", "Freeze integrated tool Mar 12 (T14); complete & sign off VT-01–VT-12 (T15–T16)."],
        ["Final Presentation & Capstone Day", "Apr 5 / Apr 23, 2027", "Final Milestone", "Present full verified results, poster, and live software demo booth."],
    ]
    w.table(gantt_headers, gantt_rows, col_widths_in=[1.6, 1.15, 1.35, 2.4], caption="Table 7.3: Course Milestone Schedule & Fall Variance Summary", font_pt=8.8, center_align_cols={1})

    w.heading("7.4 Project Budget, Procurement, Equipment & Travel List", level=2)
    w.p(
        "ENG 4000 provides an initial **$200.00 CAD** project budget [27]. Because our tool runs exclusively on open-source software and public datasets using team-owned laptops, **actual Fall spending is $0.00 CAD** (**Table 7.4**), leaving the full **$200.00 CAD** available for Capstone Day poster printing and Winter contingency."
    )
    proc_headers = ["Resource / Budget Line", "Source / Category", "Planned Allocation", "Actual Fall Spend", "Remaining / Status"]
    proc_rows = [
        ["Python GIS/ML Stack & HTML Viewers", "Open-source PyPI / Conda / Leaflet", "$0.00", "$0.00", "Installed & Verified"],
        ["Public GIS, Climate & Grid Datasets", "LIO, StatCan, OSM, NRCan, GWA/GSA, WCO", "$0.00", "$0.00", "21.7 GB Cached Locally"],
        ["Workstations & GitHub Repository", "6 Student Laptops + GitHub Free Tier", "$0.00", "$0.00", "Active (Secrets Gitignored)"],
        ["Field Travel & Logistics", "None Required (Remote GIS Analysis)", "$0.00", "$0.00", "$0.00 Needed"],
        ["Presentation & Poster Printing", "Capstone Allocation (York / Print)", "$50.00", "$0.00", "$50.00 Reserved for Apr 2027"],
        ["Optional Cloud / Data Supplies", "Capstone Allocation", "$75.00", "$0.00", "$75.00 Unspent (Free Stack)"],
        ["Project Contingency Reserve", "Capstone Allocation", "$75.00", "$0.00", "$75.00 Intact"],
        ["Total ENG 4000 Project Budget", "Complete Fall Accounting", "$200.00", "$0.00", "$200.00 Remaining"],
    ]
    w.table(
        proc_headers,
        proc_rows,
        col_widths_in=[1.75, 1.75, 0.9, 0.9, 1.2],
        caption="Table 7.4: Fall Budget ($200 Allocation vs. $0.00 Actual Spend) & Resource List",
        font_pt=8.7,
        right_align_cols={2, 3},
        bold_last_row=True,
    )

    w.heading("7.5 Updated Risk Register & P × I Risk Matrix", level=2)
    w.p(
        "We updated all project risks (`ENG4000_G17_Risks_And_Review.docx`) using probability factor P ∈ [0, 1], impact I ∈ [1, 10], and score R = P × I (**Figure 7.3**, **Table 7.5**). Risk **R2** (GIS projection/geometry alignment) dropped from 4.0 to 1.6 and is now **Retired** following the 50 m `EPSG:26917` hybrid pipeline and automated area checks. Risk **R1** decreased from 4.8 to 2.4 after caching 21.7 GB locally, while **R3** (transmission capacity misreading) and **R9** (approval misinterpretation) remain our highest-priority risks at **7.0**, alongside **R10** (double-counting shared infrastructure costs, 3.2) added after Progress Report 1."
    )
    w.figure(figs["risk_matrix"], "Figure 7.3: Group 17 Probability × Impact Risk Matrix (R = P × I) — Retired R2 vs. Active Risks R1, R3–R10", max_width_in=5.4)
    risk_headers = ["Risk", "Description", "P / I / R", "Mitigation & Contingency", "Status"]
    risk_rows = [
        ["R1", "Public datasets unavailable or inaccessible.", "0.3 / 8 / 2.4", "Downloaded 21.7 GB locally; fallback to alternate open sources.", "Active (Reduced)"],
        ["R2", "GIS layers misaligned or incompatible across projections.", "0.2 / 8 / 1.6", "Enforced `EPSG:26917`, fixed OSM urban overlap (0.0000), & passed area checks (≤ 0.12%).", "**Retired**"],
        ["R3", "Public transmission proximity misread as spare grid capacity.", "0.7 / 10 / 7.0", "Separate context from capacity in UI; cite limits clearly on all pages.", "**Active (High)**"],
        ["R4", "Wind/solar inputs fail to match site conditions.", "0.4 / 7 / 2.8", "Document GWA/GSA sources; Winter bias-corrects ERA5/NASA hourly series to 250 m means.", "Active"],
        ["R5", "Unmapped environmental or municipal limits alter suitability.", "0.4 / 9 / 3.6", "Apply strict exclusions, retain review flags, and run live Explorer toggles.", "Active"],
        ["R6", "Zones ranked wrongly due to assumptions or weights.", "0.4 / 7 / 2.8", "Disabled weighted scores (`scoring_enabled: false`); show sensitivity curves.", "Active"],
        ["R7", "Schedule slip from integration, V&V, or reporting.", "0.5 / 8 / 4.0", "Track milestones weekly, enforce ICD contracts, and cut optional scope if needed.", "Active"],
        ["R8", "Results cannot be verified independently.", "0.4 / 6 / 2.4", "Run `jsc` parity (< 0.5%) + Winter `VT-01`–`VT-12` against hand/reference cases.", "Active"],
        ["R9", "Users mistake screening or V1 LCOE for site approval.", "0.7 / 10 / 7.0", "Fixed SAFE-01 banners/footers on every viewer, CSV export, and report page.", "**Active (High)**"],
        ["R10", "Shared grid assets or export limits double-counted.", "0.4 / 8 / 3.2", "Verify explicit asset ledgers & combined export limits (`VT-06`, `VT-07`) in Winter.", "Active"],
    ]
    w.table(
        risk_headers,
        risk_rows,
        col_widths_in=[0.45, 1.85, 0.85, 2.35, 1.0],
        caption="Table 7.5: Updated Group 17 Risk Register (Source: Risks & Review + Dec 5 Draft)",
        font_pt=8.4,
        center_align_cols={0, 2, 4},
    )

    # =========================================================================
    # 8.) TEAM REFLECTIONS
    # =========================================================================
    w.heading("8.) Team Reflections", level=1)
    w.heading("8.1 Waterfall Phase Reflections", level=2)
    w.bullet("**Requirements & Concept Phase (Sep 21 – Nov 8):** Writing testable requirements from qualitative energy-planning goals forced our team to settle scope boundaries early. In-person TA consultations with Dylan Gaspar (Oct 23 and Oct 30) and our Nov 6 Peer Review clarified the difference between initial screening and utility interconnection studies, preventing unsupported capacity claims.")
    w.bullet("**Detailed Design & Prototyping Phase (Nov 9 – Nov 30):** Inspecting the Nov 27 Huntsville pilot tile by tile taught us never to trust a government boundary file without local verification. Instead of defending an inaccurate 83% false-positive map, the team pivoted in one week to build the OSM + ODB v3 + StatCan 2021 hybrid screen (`0.0000` overlap).")
    w.bullet("**Integration & Early Verification Phase (Dec 1 – Dec 6):** Splitting work across six team members required organizing clean folders (`launchers/`, `docs/archive/`), locking 125 baseline map files under SHA-256 checksums, and automating `jsc` parity tests so our Exclusion Explorer and V1 Optimizer shipped cleanly on time.")
    w.end_list()

    w.heading("8.2 Individual Reflections & ITP Metrics Summary", level=2)
    ref_headers = ["Team Member", "Primary Fall Contributions", "Personal Reflection & Winter Growth Goal", "ITP Metrics Score"]
    ref_rows = [
        [name, role, "[TO BE FILLED BY TEAM: 2–3 sentences reflecting on personal Fall learning & Winter goal]", "[TO BE FILLED BY TEAM: ITP Score]"]
        for name, _, _, _, role, _ in TEAM_MEMBERS
    ]
    w.table(ref_headers, ref_rows, col_widths_in=[1.3, 1.65, 2.5, 1.05], caption="Table 8.1: Individual Team Reflections & ITP Metrics Peer Evaluation Summary", font_pt=8.8)

    # =========================================================================
    # 9.) CONCLUSIONS AND FUTURE WORK
    # =========================================================================
    w.heading("9.) Conclusions and Future Work", level=1)
    w.heading("9.1 Fall Semester Synthesis", level=2)
    w.p(
        "Following the Waterfall sequence (Requirements → Design → Implementation → Verification), Group 17 has moved from conceptual scoping to an operating Fall software baseline ahead of Winter testing:"
    )
    w.bullet("**Technical:** Completed provincial 250 m and regional 50 m OSM-hybrid land screening (`0.0000` urban overlap across 80,073 km²), grouped 43 coherent HDBSCAN REZs, delivered the interactive 7.82 MB Exclusion Sensitivity Explorer, and shipped the V1 REZ Zone Optimizer (3.34 MB, starting at 75.43 CAD/MWh Wind No-550m and 108.43 CAD/MWh Solar), with 125 baseline map files protected by SHA-256 checksums.")
    w.bullet("**Management:** Completed `WP-01`, `WP-02`, and Fall reporting milestones on schedule within our 888-hour plan at `$0.00` actual spend out of the `$200` ENG 4000 budget, retired Risk `R2`, and kept high-priority Risks `R3` and `R9` bounded by explicit UI disclaimers.")
    w.bullet("**Team Review:** Early pilot checks, TA consultations, and cross-language `jsc` testing strengthened our codebase; Winter shifts focus to hourly climate alignment, combined grid-limit analysis, and formal verification.")
    w.end_list()

    w.heading("9.2 Winter Semester Test Readiness & Verification Plan", level=2)
    w.p(
        "Winter development concludes at the **February 12 Winter Peer Review**, followed by the formal **February 15 – April 9 Verification Window** (**Table 9.1**). Before entering formal testing, four readiness criteria must be met: (1) hourly weather [22], [23] and updated 2025 ATB cost files [16] frozen with checksums, (2) independent reference solutions finalized (`100 ha` geometry case + hand/`pandapower` [24] network examples), (3) `VT-01`–`VT-12` procedures and pass tolerances signed off, and (4) repository configuration tagged cleanly on macOS and Windows."
    )
    vv_headers = ["Winter Stage", "Target Dates", "Entry / Readiness Criteria", "Verification Activities & Exit Criteria", "Owner(s)"]
    vv_rows = [
        ["1. Hourly Wind/Solar & 2025 ATB Update (T07, T13)", "Jan 8 – Feb 5, 2027", "V1 optimizer baseline locked; ERA5/NASA schemas & 2025 ATB unsubsidized CSV staged.", "Align hourly wind/solar series bias-corrected to 250 m GWA/GSA means; verify Stull boundary-layer shear/radiation notes [21].", "Hussein & Julian"],
        ["2. Routes, Combined Flow & Shared Cost (T09–T11)", "Jan 15 – Mar 12, 2027", "Hourly V2 profiles complete; `Shared Grid Corridors.csv` verified.", "Compare candidate tie-in routes; check combined export limit (VT-05/06) & single asset count (VT-07); benchmark against `pandapower` [24] (VT-08).", "Derek & Oscar"],
        ["3. Winter Review & Config Freeze (T14)", "Feb 12 & Mar 12, 2027", "All Winter modules merged to GitHub `main` cleanly.", "Present test strategy Feb 12; tag configuration freeze Mar 12 with clean build verified on macOS & Windows.", "Oscar & Muhammed"],
        ["4. Formal V&V Suite (T15–T16: VT-01..12)", "Feb 15 – Apr 9, 2027", "Frozen build + written VT-01–VT-12 test sheets & independent expected answers.", "Execute & log all 12 controlled tests (incl. 100 ha overlap VT-01, missing layer VT-03, zero energy VT-04/10, repeat run VT-11, sensitivity VT-12); 100% pass or open issues documented.", "Aaser & All Leads"],
        ["5. Final Pres. & Capstone Day (T19–T20)", "Apr 5 & Apr 23, 2027", "All test logs signed off; SAFE-01 disclaimers verified.", "Deliver final report, printed poster (using reserved $50), and offline Capstone Day booth demo.", "Muhammed & Team"],
    ]
    w.table(vv_headers, vv_rows, col_widths_in=[1.25, 0.95, 1.35, 2.0, 0.95], caption="Table 9.1: Winter Test Readiness Plan & Formal Verification Schedule (Jan–Apr 2027)", font_pt=8.5)

    # =========================================================================
    # 10.) REFERENCES (IEEE FORMAT — STRICT FIRST-CITATION ORDER 1..27)
    # =========================================================================
    w.heading("10.) References", level=1, page_break=True)
    refs = [
        "[1] Independent Electricity System Operator (IESO), \"2026 Annual Planning Outlook in 5 Graphs and a Map,\" Toronto, ON, Canada, 2026. [Online]. Available: https://www.ieso.ca/Sector-Participants/Planning-and-Forecasting/Annual-Planning-Outlook/2026-APO-Summary",
        "[2] Independent Electricity System Operator (IESO), \"2026 Annual Planning Outlook,\" Toronto, ON, Canada, Mar. 20, 2026. [Online]. Available: https://www.ieso.ca/-/media/Files/IESO/Document-Library/planning-forecasts/apo/2026/2026-Annual-Planning-Outlook.pdf",
        "[3] Midgard Consulting Inc., \"Review of IESO's Planning and Procurement Processes,\" Technical Report, secs. 6–8, Mar. 14, 2025. [Online]. Available: https://www.ieso.ca/-/media/Files/IESO/Document-Library/corporate/applications/Report-Independent-Process-Review-Planning-Procurement-Processes.pdf",
        "[4] Independent Electricity System Operator (IESO), \"IESO Responses to Recommendations for IESO's Planning and Procurement Processes,\" pp. 2–3, Apr. 1, 2025. [Online]. Available: https://www.ieso.ca/-/media/Files/IESO/Document-Library/corporate/applications/IESO-Responses-to-Midgard-Recommendations.pdf",
        "[5] Australian Energy Market Operator (AEMO), \"2026 Integrated System Plan,\" Melbourne, VIC, Australia, Jun. 25, 2026. [Online]. Available: https://www.aemo.com.au/energy-systems/major-publications/integrated-system-plan-isp/2026-integrated-system-plan-isp",
        "[6] Statistics Canada, \"Population Centre Boundary Files, 2021 Census,\" Catalogue no. 92-166-X, Ottawa, ON, Canada, 2021.",
        "[7] Statistics Canada, \"Open Database of Buildings (ODB) v3,\" Linkable Open Data Environment (LODE), Ottawa, ON, Canada, Apr. 15, 2025. [Online]. Available: https://www.statcan.gc.ca/en/lode/databases/odb",
        "[8] Ontario Ministry of Natural Resources (Geospatial Ontario), \"Building to Scale, Ontario Road Network (ORN), Ontario Hydro Network (OHN), Wetlands, Provincial Parks & Utility Line,\" Open Government Portal, 2025. [Online]. Available: https://geohub.lio.gov.on.ca",
        "[9] Ontario Ministry of Agriculture, Food and Agribusiness (OMAFA), \"Canada Land Inventory (CLI) Soil Capability for Agriculture & Prime Agricultural Areas Mapping,\" Queen's Printer for Ontario, 2025.",
        "[10] Natural Resources Canada (NRCan), \"Medium Resolution Digital Elevation Model (MRDEM) 30 m & Canadian Wind Turbine Database,\" Open Government Portal, 2024–2025. [Online]. Available: https://open.canada.ca/data/en/dataset/79fdad93-9025-49ad-ba16-c26d718cc070",
        "[11] Wind Concerns Ontario (WCO), \"Unwilling Hosts Compilation — Ontario Municipalities, September 2025,\" Ottawa, ON, Canada, Sep. 2025. [Online]. Available: https://www.windconcernsontario.ca/wp-content/uploads/2025/09/Unwilling-Hosts-September-2025.pdf",
        "[12] OpenStreetMap Contributors and Geofabrik GmbH, \"Ontario OpenStreetMap Extract (ontario-latest.osm.pbf),\" Open Database Licence (ODbL) 1.0, Nov. 2026. [Online]. Available: https://www.openstreetmap.org/copyright",
        "[13] Government of Ontario, \"Renewable Energy Approvals under Ontario Regulation 359/09 (Environmental Protection Act),\" Ministry of the Environment, Conservation and Parks, Toronto, ON, Canada, 2024.",
        "[14] Government of Ontario, \"Open Government Licence – Ontario,\" Version 1.0, Toronto, ON, Canada. [Online]. Available: https://www.ontario.ca/page/open-government-licence-ontario",
        "[15] Government of Canada, \"Open Government Licence – Canada,\" Version 2.0, Ottawa, ON, Canada. [Online]. Available: https://open.canada.ca/en/open-government-licence-canada",
        "[16] National Renewable Energy Laboratory / National Laboratory of the Rockies (NREL/NLR), \"2024–2025 Electricity Annual Technology Baseline (ATB): Land-Based Wind & Utility-Scale PV Cost and Performance Data,\" Golden, CO, USA, 2024–2025. [Online]. Available: https://atb.nlr.gov/electricity/2025/data",
        "[17] Independent Electricity System Operator (IESO), \"Second Long-Term (LT2) Request for Proposals: Window 2 Preliminary Connection Guidance,\" Oct. 15, 2026. [Online]. Available: https://www.ieso.ca/Sector-Participants/Resource-Acquisition-and-Contracts/Long-Term-2-RFP",
        "[18] Australian Energy Market Operator (AEMO), \"2026 Integrated System Plan Appendix A3: Renewable Energy Zones,\" Jun. 25, 2026. [Online]. Available: https://www.aemo.com.au/-/media/files/major-publications/isp/2026/appendices/a3-renewable-energy-zones.pdf",
        "[19] Technical University of Denmark and World Bank (N. N. Davis et al.), \"Global Wind Atlas (GWA 4.0): A High-Resolution Dataset of Climatologies,\" Bull. Amer. Meteor. Soc., vol. 104, no. 8, pp. E1507–E1525, 2023. [Online]. Available: https://globalwindatlas.info/en/download/",
        "[20] World Bank / ESMAP, \"Global Solar Atlas Application,\" solar resource and GIS layers. [Online]. Available: https://datacatalog.worldbank.org/search/dataset/0038509/global-solar-atlas-application",
        "[21] R. Stull, \"Meteorology for Scientists and Engineers, 3rd Edition / Practical Meteorology: An Algebra-based Survey of Atmospheric Science,\" Dept. of Earth, Ocean and Atmospheric Sciences, Univ. of British Columbia, Vancouver, BC, CC BY-NC-SA. [Online]. Available: https://www.eoas.ubc.ca/books/Practical_Meteorology/mse3.html",
        "[22] European Centre for Medium-Range Weather Forecasts (ECMWF), \"ERA5 Hourly Data on Single Levels from 1940 to Present,\" Copernicus Climate Change Service (C3S) Climate Data Store (CDS). [Online]. Available: https://cds.climate.copernicus.eu/datasets/reanalysis-era5-single-levels?tab=download",
        "[23] National Aeronautics and Space Administration (NASA), \"POWER Hourly API Documentation,\" NASA Langley Research Center. [Online]. Available: https://power.larc.nasa.gov/docs/services/api/temporal/hourly/",
        "[24] pandapower Development Team, \"Run a Power Flow,\" pandapower Documentation. [Online]. Available: https://pandapower.readthedocs.io/en/stable/powerflow/run.html",
        "[25] United Nations, \"The 17 Goals: Sustainable Development Goals,\" UN Dept. of Economic and Social Affairs. [Online]. Available: https://sdgs.un.org/goals",
        "[26] Institute of Electrical and Electronics Engineers (IEEE), \"IEEE Code of Ethics,\" Piscataway, NJ, USA, 2020. [Online]. Available: https://www.ieee.org/about/corporate/governance/p7-8.html",
        "[27] York University Lassonde School of Engineering, \"ENG 4000 Fall 2026 Progress Report and Final Report Waterfall Templates ($200 Allocation Guidelines),\" Course Materials, 2026–2027.",
    ]
    for ref in refs:
        w.p(ref, size_pt=10.8, left_indent_in=0.35, hanging_in=0.35, after_pt=4.5)

    # =========================================================================
    # 11.) APPENDICES
    # =========================================================================
    w.heading("11.) Appendices", level=1, page_break=True)

    # 11.1 Meeting Minutes Since Progress Report 1 (Pre-filled roster/IDs/emails + 4 clean weekly shells)
    w.heading("11.1.) List of Meeting Minutes Since the Progress Report", level=2)
    w.p(
        f"The 10 earlier meeting records covering September 21 through November 5, 2026 were submitted in Progress Report 1 ({DRIVE_URLS['pr1_pdf']}) and are archived in `ENG4000_G17_Meeting_Minutes.docx`. Complete the four weekly entries below for meetings and site visits held after Progress Report 1."
    )
    post_pr1_weeks = [
        ("Week of Friday, November 13, 2026 (Software Site Visit)", "Initial software workflow demonstration & WP-02/WP-05 review"),
        ("Week of Friday, November 20, 2026 (Prototype Site Visit)", "Early screening prototype review & WP-03/04 alignment"),
        ("Week of November 27 – 30, 2026 (50 m Hybrid & Explorer Sprint)", "Huntsville/WD false-positive audit, 50 m OSM fix, & Exclusion Explorer"),
        ("Week of December 4 – 5, 2026 (Mini Capstone Day & V1 Optimizer)", "Mini Capstone presentation debrief, V1 Optimizer checks, & Fall report review"),
    ]
    for wk_idx, (wk_date, wk_topic) in enumerate(post_pr1_weeks, start=1):
        w.heading(f"Post-PR1 Meeting {wk_idx}: {wk_date}", level=3)
        w.table(
            None,
            [
                ["**Project Name**", "Ontario Wind and Solar Renewable Energy Zone Screening Tool — Group 17"],
                ["**Date & Time of Meeting**", f"{wk_date} — [TO BE FILLED BY TEAM: Exact Time]"],
            ],
            col_widths_in=[2.2, 4.3],
            style="green",
            font_pt=9.5,
            compact=True,
        )
        att_rows = [[str(i + 1), name, sid, email] for i, (name, sid, email, _, _, _) in enumerate(TEAM_MEMBERS)]
        w.table(["#", "Name", "Student ID", "Username (email)"], att_rows, col_widths_in=[0.4, 2.0, 1.8, 2.3], caption="Attendees", style="green", font_pt=9.2, compact=True, center_align_cols={0, 2})
        w.table(
            ["Decision Made / Agenda / Objectives / Plan for the Coming Week"],
            [[f"**Topic Focus:** {wk_topic}.\n[TO BE FILLED BY TEAM: Paste decisions, supervisor feedback from Prof. Hany Farag / TA Dylan Gaspar, and next actions]"]],
            col_widths_in=[6.5],
            style="green",
            font_pt=9.5,
            compact=True,
        )
        resp_rows = [[str(i + 1), name, f"[TO BE FILLED BY TEAM: Assigned action items for {name.split()[0]}]"] for i, (name, _, _, _, _, _) in enumerate(TEAM_MEMBERS)]
        w.table(["#", "Name", "Responsibility"], resp_rows, col_widths_in=[0.4, 2.0, 4.1], caption="Team Responsibilities for the Coming Week", style="green", font_pt=9.2, compact=True, center_align_cols={0})
        prog_rows = [[str(i + 1), name, "[TO BE FILLED BY TEAM: %]", "[TO BE FILLED BY TEAM: Completion note if <100%]"] for i, (name, _, _, _, _, _) in enumerate(TEAM_MEMBERS)]
        w.table(["#", "Name", "% Completed", "Comment (provide reasoning only if 100% is not completed)"], prog_rows, col_widths_in=[0.4, 1.75, 1.25, 3.1], caption="Progress Report on Last Week's Activities", style="green", font_pt=9.2, compact=True, center_align_cols={0, 2})

    # 11.2 Updated Work Package Descriptions (All 7 WPDs from Drive updated for Dec 6)
    w.heading("11.2.) Updated Work Package Descriptions (WPDs)", level=2, page_break=True)
    wpds = [
        ("WP-01", "Problem, stakeholder needs and requirements", "48 hrs (est.)", "Derek Morocho Bolanos; Muhammed Abou-Hantash",
         "**Complete (100%).** Finalized dual wind+solar scope on Nov 6 and locked 27 formal requirements with Fall thresholds (`Table 2.1`).",
         "Julian John Kansiuse (from Oct 2); Oscar Ye", "Sep 21, 2026", "Nov 10, 2026",
         "Sept–Oct meeting minutes, ENG 4000 template, TA feedback, IESO/Midgard reports.",
         "Define project problem, stakeholder power-interest matrix, and 27 requirements with traceability links.",
         "Problem statement, stakeholder register, 27-requirement baseline, and RTM (`Requirements_Traceability.docx`)."),
        ("WP-02", "REZ research and public data sources", "80 hrs (est.)", "Aaser Al-Hamoud",
         "**Complete (100%).** Added OSM PBF (`T04*`), StatCan ODB v3 (4.31M Ontario footprints), StatCan Pop Centres, NRCan MRDEM 30 m, CLI soils, and Sept 2025 WCO PDF.",
         "Muhammed Abou-Hantash; Hussein Amin; Julian John Kansiuse; Oscar Ye", "Sep 21, 2026", "Dec 4, 2026",
         "AEMO/IESO/Midgard publications, OGL-ON, OGL-CA, ODbL portals, Geofabrik extract.",
         "Benchmark AEMO REZ methods, verify source licences/vintages, record SHA-256 manifests, and flag coverage gaps.",
         "21.7 GB local public archive, `Source Catalogue.md`, `SW Ontario Data Sources Map.html`, provenance JSONs."),
        ("WP-03", "Wind, solar and usable-land case studies", "130 hrs (est.)", "Hussein Amin; Julian John Kansiuse",
         "**In Progress (~65% Fall).** Completed 50 m regional Wind/Solar screening, 43 HDBSCAN REZs, and No-550m sensitivity (`T05*`, `T06*`). Hourly alignment (`T07`) runs Jan 8 – Feb 5.",
         "Oscar Ye; Derek Morocho Bolanos", "Nov 9, 2026", "Feb 5, 2027",
         "Verified WP-02 layers, GWA 4.0 / GSA rasters, ERA5 & NASA POWER hourly series (Winter).",
         "Screen SW Ontario & Central Shield, size preliminary wind/solar layouts, and align hourly generation profiles.",
         "43 REZ zones CSV/GeoJSON, `Location Clusters.csv`, V1 Wind/Solar layout outputs, and Winter hourly profiles."),
        ("WP-04", "Transmission and infrastructure cost comparisons", "150 hrs (est.)", "Derek Morocho Bolanos",
         "**In Progress (~35% Fall).** Mapped public substations and 14 Wind+Solar shared corridor pairs (`T08`), delivered V1 tiered tie-in LCOE; Winter completes route alternatives (`T09`), flow checks (`T10`), & 2025 ATB shared costing (`T11`).",
         "Muhammed Abou-Hantash; Oscar Ye; Aaser Al-Hamoud", "Nov 9, 2026", "Mar 12, 2027",
         "Hydro One/LIO/OSM transmission layers, `Shared Grid Corridors.csv`, NREL/NLR ATB & IESO LT2 cost guidance.",
         "Match REZs to substations, model representative combined export limits, compare tie-in routes, and prevent shared-asset double-counting.",
         "`Shared Grid Corridors.csv`, V1 Screening LCOE table, and Winter electrical/shared-cost comparison modules."),
        ("WP-05", "GIS software development and integration", "220 hrs (est.)", "Oscar Ye",
         "**In Progress (~65% Fall).** Completed Main Map, 50 m OSM hybrid screens, Exclusion Explorer (`T12*`, 7.82 MB), and early V1 Optimizer (`T13*`, 3.34 MB). Winter adds V2 hourly engine & final integration (`T14`).",
         "Hussein Amin; Julian John Kansiuse; Derek Morocho Bolanos", "Nov 9, 2026", "Mar 12, 2027",
         "Verified WP-02 datasets, WP-03/04 layout & cost rules, `cost_assumptions.json`.",
         "Maintain modular Python/Leaflet pipeline, pack 24-bit bitmasks, build V1/V2 Optimizer UI, and preserve SHA-256 baseline locks.",
         "`Ontario REZ Screening Map.html`, `Exclusion Sensitivity Explorer.html`, `REZ Zone Optimizer.html`, `tools/*`."),
        ("WP-06", "Testing and review of results", "160 hrs (est.)", "Aaser Al-Hamoud",
         "**Early Tests Active (~20%).** Implemented SHA-256 125-file baseline guard & 18 passing Python/`jsc` parity tests. Formal `VT-01`–`VT-12` test suite (`T15–T16`) executes Feb 15 – Apr 9.",
         "Oscar Ye; Hussein Amin; Julian John Kansiuse; Derek Morocho Bolanos", "Feb 15, 2027", "Apr 9, 2027",
         "Requirements RTM, frozen WP-05 software, controlled reference benchmarks (`100 ha` geometry, `pandapower`).",
         "Execute VT-01 through VT-12, verify Windows `.bat` execution, log expected vs. actual tolerances, and audit `SAFE-01` wording.",
         "Signed V&V test ledger, repeatability report, and documented tool limitations."),
        ("WP-07", "Project management and reporting", "100 hrs (est.)", "Muhammed Abou-Hantash",
         "**Ongoing (Fall Milestones Done).** Logged 10 pre-PR1 meetings, Nov 6 Peer Review, Nov 8 PR1, Nov 13/20 site visits, Dec 4 Mini Capstone, & Dec 6 Fall Report (`T17–T18`). Winter T19–T20 continue to Apr 23.",
         "All Team Members", "Sep 21, 2026", "Apr 23, 2027",
         "Course schedule, meeting logs, RACI/Gantt workbooks, Risk Register, and subsystem metrics.",
         "Track schedule/budget/risks, maintain Drive/GitHub records, and compile course reports, posters, and Capstone Day demo.",
         "PR1, Fall Final Report (`.docx`/`.md`), updated Gantt/WBS/RAM/Risks, Final Report & Capstone booth."),
    ]
    for wpid, wpname, hrs, mgr, st, supp, sdate, edate, inp, tsk, outg in wpds:
        w.table(
            None,
            [
                [f"**WP ID:** {wpid}", f"**WP Name:** {wpname}"],
                [f"**Expected effort in hours:** {hrs}", f"**WP Managers:** {mgr}"],
                [f"**Status (Dec 6):** {st}", f"**Support:** {supp}"],
                [f"**Expected start date:** {sdate}", f"**Expected end date:** {edate}"],
                [f"**Inputs needed:**\n{inp}"],
                [f"**Tasks to be performed:**\n{tsk}"],
                [f"**Outputs generated:**\n{outg}"],
            ],
            col_widths_in=[3.25, 3.25],
            style="plain",
            font_pt=8.9,
            header_row_count=0,
        )

    # 11.3 Shared External Links (100% Real Verified URLs — Zero Placeholders!)
    w.heading("11.3.) Shared External Links to Supporting Files", level=2)
    links_headers = ["Supporting Artifact", "Verified Repository / Google Drive URL", "Version / Date"]
    links_rows = [
        ["GitHub Codebase, Provenance & Tests", DRIVE_URLS["github"], "Commit `9d5626d`\n(Dec 5, 2026)"],
        ["Shared Capstone Google Drive Folder", DRIVE_URLS["folder"], "Active Root Folder\n(Dec 5, 2026)"],
        ["Trade-Off Studies Workbook (`Trade_Studies.xlsx`)", DRIVE_URLS["trades"], "Working Baseline\n(Nov 9, 2026)"],
        ["Work Breakdown Structure (`WBS.xlsx`)", DRIVE_URLS["wbs"], "7-WP Baseline\n(Nov 9, 2026)"],
        ["Work Package Descriptions (`WPDs.docx`)", DRIVE_URLS["wpds"], "7-WP Baseline\n(Nov 9, 2026)"],
        ["Resource Allocation Matrix / RACI (`Resource_Allocation_RACI_T18.xlsx`)", DRIVE_URLS["ram"], "888-Hr Plan\n(Nov 9, 2026)"],
        ["Gantt Chart & Critical Path (`Gantt_chart.xlsx`)", DRIVE_URLS["gantt"], "20-Task Schedule\n(Nov 9, 2026)"],
        ["Requirements Traceability (`Requirements_Traceability.docx`)", DRIVE_URLS["rtm"], "27-Req Baseline\n(Nov 9, 2026)"],
        ["Verification Plan (`Verification_Plan.docx`)", DRIVE_URLS["vv"], "VT-01–VT-12 Plan\n(Nov 9, 2026)"],
        ["Risk Register & Change Log (`Risks_And_Review.docx`)", DRIVE_URLS["risks"], "R1–R10 Baseline\n(Nov 13, 2026)"],
        ["Weekly Meeting Minutes (`Meeting_Minutes.docx`)", DRIVE_URLS["minutes"], "10 Pre-PR1 Records\n(Nov 9, 2026)"],
    ]
    w.table(
        links_headers,
        links_rows,
        col_widths_in=[2.25, 3.05, 1.2],
        caption="Table C.1: Supporting Google Drive & GitHub Links",
        font_pt=8.7,
        compact=True,
        center_align_cols={2},
    )

    # 11.4 Appendix D: Complete 43-Zone V1 Optimizer Summary Table
    w.heading("11.4.) Appendix D: Complete 43-Zone V1 Optimizer Screening LCOE Summary", level=2, page_break=True)
    w.p(
        "Table D.1 reproduces all 43 candidate REZ rows from `outputs/optimizer/All Zones Screening LCOE Summary.csv` generated by `tools/optimizer/build_optimizer.py` on December 5, 2026 under preliminary benchmark assumptions (`data/optimizer/cost_assumptions.json`)."
    )
    app_headers = ["Zone ID", "Region (Scenario)", "Tech", "Area\n(km²)", "Opt\nMW", "Net\nGWh/yr", "Net\nCF%", "Grid\nkm", "LCOE\n($/MWh)", "MWh/\n$1k"]
    app_rows = [
        [
            r["zone_id"],
            _abbr_region(r["region"], r["scenario"]),
            r["technology"],
            f"{float(r['area_km2']):.2f}",
            f"{float(r['installed_mw']):.0f}",
            f"{float(r['net_gwh']):.1f}",
            f"{float(r['net_cf_pct']):.1f}",
            f"{float(r['grid_distance_km']):.1f}",
            f"{float(r['lcoe_cad_mwh']):.2f}",
            f"{float(r['mwh_per_1k']):.2f}",
        ]
        for r in m["opt_rows"]
    ]
    w.table(
        app_headers,
        app_rows,
        col_widths_in=[1.48, 1.32, 0.45, 0.5, 0.45, 0.52, 0.45, 0.43, 0.48, 0.42],
        caption="Table D.1: Complete 43-Zone V1 REZ Optimizer Screening LCOE & Energy Table",
        font_pt=8.2,
        compact=True,
        center_align_cols={2},
        right_align_cols={3, 4, 5, 6, 7, 8, 9},
    )

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    w.docx.save(DOCX_PATH)
    MD_PATH.write_text("\n".join(w.md) + "\n", encoding="utf-8")

    return {
        "docx_path": str(DOCX_PATH.relative_to(ROOT)),
        "docx_kb": round(DOCX_PATH.stat().st_size / 1024, 1),
        "md_path": str(MD_PATH.relative_to(ROOT)),
        "figures_count": len(figs) + 3,
        "map_protection": m["baseline"],
    }


if __name__ == "__main__":
    result = build_report()
    print(json.dumps(result, indent=2))
