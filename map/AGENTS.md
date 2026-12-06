# AGENTS.md — Ontario REZ Screening Map & Feasibility Tool (ENG 4000 Group 17)

**Snapshot Date:** 2026-12-05
**Institution / Course:** York University, Lassonde School of Engineering — ENG 4000 Capstone Project (Waterfall Methodology)
**Team:** Group 17 — *Ontario Renewable Energy Zones (Wind and Solar Feasibility Tool)*
**Selected Architecture:** **Concept C** (`GIS Screening + Representative Engineering Cases`, weighted score `4.35 / 5.00`)
**Workspace Root (local macOS):** `/Users/hamoodi/Desktop/IESO/WORK/01 Projects/Ontario REZ Screening Map`
**GitHub Repository:** `https://github.com/HippoThicco/Renewable-Energy-Zones-Feasibility-Tool` (workspace root maps to `map/` inside the GitHub repo; `map/outputs/` tracks key-free active outputs while `outputs/archive/` stays excluded)

---

## 1. Project Overview

Group 17 is building an open, public-data geospatial screening and preliminary engineering tool for onshore wind and utility-scale solar Renewable Energy Zones (REZs) across Ontario. Rather than relying on proprietary utility models or opaque weighted suitability scores, the tool combines rule-based GIS exclusion screening, patch-coherent HDBSCAN zone clustering, live constraint-sensitivity bitmask exploration, and a deterministic layout and Screening LCOE optimizer (`CAD/MWh` and `MWh/$1k`).

**Current Maturity (End of Fall Term):**
- Provincial `250 m` (`EPSG:10820`) and regional `50 m` (`EPSG:26917`) OpenStreetMap + federal/provincial hybrid land screens are complete with `0.0000` developed-land overlap.
- Interactive `7.82 MB` Exclusion Sensitivity Explorer (`24-bit RGBA` bitmask PNGs) and `3.34 MB` V1 REZ Zone Optimizer (`43` real HDBSCAN zones: `27` Wind, `16` Solar) are built and verified in headless Node/JavaScriptCore and Python tests.
- The rebuilt Fall Final Report (`ENG4000_Group17_Fall_Final_Report.docx` / `.md`, plus 5 figures) is generated deterministically in Python and awaits team input for remaining human-only sign-offs before **Sunday, December 6, 2026**.

---

## 2. Non-Negotiable Guardrails & Working Rules

1. **Preliminary Screening Scope Only (`SAFE-01`):**
   - Preserve the verbatim notice across all UIs, CSVs, manifests, and reports:
     `"Grid hosting capacity unverified — preliminary screening only."`
   - Keep `scoring_enabled: false` and `ranking_enabled: false` globally. Do **not** introduce opaque weighted suitability scores.
   - Never present green pixels, proximity to transmission lines/substations, HDBSCAN clusters, or V1 LCOE estimates as spare grid headroom, municipal/Indigenous consent, or regulatory/IESO approval (`O. Reg. 359/09`).
2. **Protected Baseline Map (`125` Immutable Files):**
   - Never modify any file tracked in `data/screening/manifests/active_map_baseline.json` (`125` files; root `outputs/Ontario REZ Screening Map.html` `sha256`: `2f012ab1e45f9d5213754d610a035c1f5ae8a61770701c62a1b3f6f1fe7cd3ce`).
   - Run `common.check_map_unchanged()` before finishing any code or build task.
3. **Secrets & Repository Hygiene:**
   - Never commit, copy into HTML reports, or echo secrets from `assets/carto_basemaps.json` (excluded from Git; see `assets/carto_basemaps.example.json` or `REZ_CARTO_KEY`). Maps fall back cleanly to OpenStreetMap without it, and GitHub copies of built HTML viewers under `map/outputs/` strip `?key=...` so zero CARTO keys enter Git.
   - Never commit heavy raw/prepared GIS archives or archived pilot runs excluded by `.gitignore`: `data/screening/raw/` (`~20 GB`), `data/screening/prepared/` (`~1.7 GB`), and `outputs/archive/` (`~578 MB`). Key-free active deliverables in `outputs/` (`~461 MB`, max file `87.73 MB` < GitHub `100 MB` limit) are tracked under `map/outputs/`.
4. **Google Drive Read-Only Rule:**
   - Treat the shared Google Drive folder as strictly **read-only** unless explicitly asked to write or upload.
5. **Engineering Tone & Verification Honesty:**
   - Use plain, direct technical prose (no AI-filler or promotional claims).
   - Never fabricate test results, timesheet confirmations, peer-evaluation scores, or meeting minutes. Keep explicit placeholders when teammate input is missing, and never mark Winter `VT-01`–`VT-12` checks as complete before they actually run.

---

## 3. Course, Team Roster, Governance & External Links

- **Faculty Supervisor:** Prof. Hany Farag (Dept. of Electrical Engineering & Computer Science)
- **Teaching Assistant:** Dylan Gaspar
- **Project Budget:** `$200.00 CAD` ENG 4000 allocation (`$50.00` poster/printing reserve, `$75.00` optional cloud/data supplies, `$75.00` contingency); **`$0.00 CAD` spent** in Fall (`$200.00` remaining).

### Group 17 Roster & Planned Effort (`888 hrs` Two-Term Baseline)

| Member | Student ID | Email | Program & Primary Ownership | Planned Hrs |
| --- | --- | --- | --- | --- |
| Muhammed Abou-Hantash | `219460856` | `mhantash@my.yorku.ca` | Electrical Eng. — Coordination, reporting & IESO alignment (`WP-01`, `WP-07`) | `145 h` |
| Aaser Al-Hamoud | `219814508` | `aser@my.yorku.ca` | Electrical Eng. — Public sources, verification plan & docs (`WP-02`, `WP-06`) | `152 h` |
| Hussein Amin | `219923259` | `hamin20@my.yorku.ca` | Mechanical Eng. — Wind resources, siting constraints & layouts (`WP-03`) | `136 h` |
| Julian John Kansiuse | `220263471` | `julianjk@my.yorku.ca` | Electrical Eng. — Solar resources, layouts & stakeholders (`WP-01`, `WP-03`; joined Oct 2) | `132 h` |
| Derek Morocho Bolanos | `220597738` | `dkmrch@my.yorku.ca` | Electrical Eng. — Requirements, grid connection & cost alternatives (`WP-01`, `WP-04`) | `170 h` |
| Oscar Ye | `218665752` | `oscarye8860@gmail.com` | Software Eng. — GIS pipelines, architecture, UI & tests (`WP-05`) | `153 h` |

### External Repositories & Shared Google Drive Records

| Artifact | Verified URL | Notes |
| --- | --- | --- |
| GitHub Repository | `https://github.com/HippoThicco/Renewable-Energy-Zones-Feasibility-Tool` | Synced under `map/` (`AGENTS.md`, `tools/reports/`, and key-free active `outputs/` tracked) |
| Shared Drive Folder | `https://drive.google.com/drive/folders/1WlN_aoeb1eW7YMnUr8JGgX7xA_F4zGIX` | Root Capstone Drive folder |
| Fall Final Report Doc | `https://docs.google.com/document/d/1Qy5G1I7JSHKOr3O7x0AlyR3FZkTJvjvIzd2lCfr7msw` | Shared editable Google Doc |
| Progress Report 1 PDF | `https://drive.google.com/file/d/1GBp25GEY1i6pSeTx8bVru_2MeRPZfBi_` | Submitted Nov 8, 2026 (includes 10 pre-PR1 meetings) |
| Trade Studies Workbook | `https://drive.google.com/file/d/1EYHToXlLAU-Uk1jHDcLhL6qo5edMnwH3` | `ENG4000_G17_Trade_Studies.xlsx` |
| Work Breakdown Structure | `https://drive.google.com/file/d/1JQxwhnYdhi2KboXXZKB-i6NmhIlpe53u` | `ENG4000_G17_WBS.xlsx` |
| Work Package Descriptions | `https://drive.google.com/file/d/1I-FwlvIw6WbkSg8B48iLE8XqcE28UTN9` | `ENG4000_G17_WPDs.docx` |
| RAM & RACI Matrix | `https://drive.google.com/file/d/1SRrmqqMBaQlVI-1kir53ok5EhYMjVILw` | `ENG4000_G17_Resource_Allocation_RACI_T18.xlsx` |
| Gantt Chart | `https://drive.google.com/file/d/1MGFe8QKdznOqPY4SEJUBqL-hZVQ_YR6p` | `ENG4000_G17_Gantt_chart.xlsx` |
| Requirements Traceability | `https://drive.google.com/file/d/1VgflsiNCpLGcx1FyMtLjHAtBBEb4tj8Q` | `ENG4000_G17_Requirements_Traceability.docx` |
| Verification Plan | `https://drive.google.com/file/d/1CIeJmoxS_82yWOFz3rZVhrohrYz3a7XT` | `ENG4000_G17_Verification_Plan.docx` |
| Risks & Review Log | `https://drive.google.com/file/d/1GU3qbukNZEXa_HBnUle8qX4texyX0IDh` | `ENG4000_G17_Risks_And_Review.docx` |
| Weekly Meeting Minutes | `https://drive.google.com/file/d/1P-wnluRdJCOlWukAlzeCK6NetlOECmnT` | `ENG4000_G17_Meeting_Minutes.docx` |

---

## 4. System Architecture & Codebase Map

### Concept Selection (`ENG4000_G17_Trade_Studies.xlsx`)
- **Concept C (`4.35 / 5.00`, Selected):** GIS Screening + Representative Engineering Cases.
- **Concept B (`4.05`, Documented Fallback):** GIS Screening Only. Under a sensitivity shift (`+10%` Schedule Practicality, `-10%` Engineering Breadth), Concept B (`4.25`) outscores Concept C (`4.15`) — hence the full GIS baseline was completed and locked first before layering engineering optimization.
- **Concept A (`2.85`):** Resource Viewer only.
- **Concept D (`3.20*`, Excluded):** Full Ontario power-flow model; eliminated by the public-data hard gate because confidential IESO/Hydro One topology is unavailable.

### 7-Subsystem Decomposition & Active Files

| Subsystem | Key Code & Data Modules | Outputs / Interface Role |
| --- | --- | --- |
| **1. Data Preparation & Governance** | `tools/download_grid.py`, `tools/extract_wco.py`, `tools/screening/{download_rasters.py, download_vectors.py, acquire_sw_ontario.py, acquire_central_shield.py}` | `21.7 GB` local public archive (`OGL-ON`, `OGL-CA`, `ODbL 1.0`, WCO Sep 2025 PDF), `data/provenance/`, `data/screening/manifests/` |
| **2. Land Screening** | `tools/screening/{provincial_run.py, regional_run.py, run_sw_ontario_screen.py, run_central_shield_screen.py, run_sw_wind_no550m_scenario.py, build_exclusion_explorer.py}` | `wind_status.tif`, `solar_status.tif` (`1=Red`, `2=Amber`, `3=Green`), `outputs/screening/2026-11-25-ontario-siting-02/Ontario Siting Results.html`, `outputs/screening/2026-11-30-exclusion-explorer/Exclusion Sensitivity Explorer.html` (`7.82 MB`) |
| **3. Wind/Solar Assessment & Clustering** | `tools/clustering/{cluster_screened.py, run_sw_ontario_clustering.py, run_osm_screened_clustering.py}` | `Location Clusters.csv` (45 cols), `cells.geojson` (`EPSG:4326`), regional `REZ Screened Clustering.html` viewers under `outputs/clustering/` |
| **4. Connection Comparison** | `tools/clustering/cluster_screened.py`, `tools/optimizer/engine.py` | Pairs each REZ with mapped Hydro One/LIO/OSM substations (`<= 60 km`) and flags Wind+Solar shared grid pairs (`<= 15 km`, `Shared Grid Corridors.csv`) |
| **5. Electrical Analysis** | `tools/optimizer/{engine.py, optimizer_core.js}` | V1 `115 / 230 / 500 kV` voltage tiers, `0.04%/km` distance loss, scale curtailment. *Winter (`T10`):* combined export limit (`VT-05`, `VT-06`) & `pandapower` check (`VT-08`) |
| **6. Cost & Scenario Assessment** | `data/optimizer/cost_assumptions.json`, `tools/optimizer/engine.py` | Screening Delivered LCOE (`CAD/MWh`) and `MWh/$1k` over `25 yr` Wind / `30 yr` Solar at `r = 7%`. *Winter (`T11`):* 2025 ATB refresh & shared-asset split (`VT-07`) |
| **7. Viewers, Baseline Guard & V&V** | `build_map.py`, `src/*`, `tools/optimizer/build_optimizer.py`, `tools/screening/common.py`, `Open/Build *.{command,bat}`, `tests/*` | Protected `outputs/Ontario REZ Screening Map.html`, `outputs/optimizer/REZ Zone Optimizer.html` (`3.34 MB`), `All Zones Screening LCOE Summary.csv`, `manifest.json`, `125`-file SHA-256 guard |
| **Capstone Report Pipeline** | `tools/reports/{docx_writer.py, generate_figures.py, build_capstone_report.py}` | `outputs/reports/ENG4000_Group17_Fall_Final_Report.{docx,md}` and 5 PNG figures (`outputs/reports/figures/*.png`); pure-Python OOXML |

### Interface Control Contracts (`ICD-1`–`ICD-6`)
- `ICD-1`: Prepared `EPSG:26917` GeoPackages + NRCan MRDEM 30 m slope GeoTIFFs -> Screening.
- `ICD-2`: `uint8`/`uint32` `EPSG:26917` screening masks -> Clustering (only `Status 3` enters clustering; `0.0000` overlap with urban/buildings).
- `ICD-3`: `24-bit RGBA` PNG bitmasks (`Bitmask = R + (G << 8) + (B << 16)`) in `EPSG:3857` -> Explorer UI (`<= 0.12%` domain area diff vs. native UTM).
- `ICD-4`: `Location Clusters.csv` + `cells.geojson` + substations/`hydro_sites.geojson` -> Optimizer Engine (all placed turbines checked inside `Status 3` polygons).
- `ICD-5`: `REZ Zone Optimizer.html` (`3.34 MB`) + `All Zones Screening LCOE Summary.csv` (`43` rows) + `manifest.json` -> Optimizer UI (`jsc` parity `<= 0.5%`, `MWh/$1k = 1000/LCOE`).
- `ICD-6`: `data/screening/manifests/active_map_baseline.json` (`125` SHA-256 hashes) -> `common.check_map_unchanged()`.

---

## 5. Verified Quantitative Results & V1 Model Parameters

### Land Screening & HDBSCAN Clustering (`α = 0.35`, `>= 5 ha` Solar / `>= 25 ha` Wind)
- **Nov 27 Huntsville Audit & Fix:** Pilot inspection caught `~83%` LIO built-up omissions. Fixed via 50 m hybrid (`Geofabrik OSM PBF`: `94,916` landuse, `772,388` buildings, `264,602` road/rail segments + `4.31M` StatCan ODB v3 + `122k` LIO buildings + StatCan 2021 Pop Centres + AAFC 2025 + `53,553` OMAFA CLI soils excluding Classes `1–3` + NRCan MRDEM 30 m + WCO Sep 2025).
- **Provincial 250 m (`EPSG:10820`, `986,005 km²`, `15.85M` cells):** `1,329,774` Wind / `1,811,266` Solar potential cells (`414` municipalities, `148` WCO unwilling-host listings).
- **SW Ontario (`105` municipalities, `37,974.1 km²` land, `66` WCO unwilling):** `0.0000` developed overlap.
- **Central Shield (`80` municipalities, `42,098.6 km²`, `28` WCO unwilling):** `0.0000` developed overlap.
- **Exclusion Sensitivity Explorer:** `14` Ontario (`~857 m` Web Mercator, `0.86 MB` PNG), `13` SW Ontario (`~230 m`), `13` Central Shield (`~131 m`) toggleable bitmask layers; domain area diff `<= 0.12%`.

| Study Domain & Scenario | Screened Land & Patches | HDBSCAN Clusters | Capacity / Grid Pairs / V1 Highlights |
| --- | --- | --- | --- |
| **SW Ontario Solar (50 m)** | `1,191.68 km²` (`4,680` patches `>= 5 ha`; `246.68 km²` slivers) | `13` REZs (`593.91 km²`) + `2,760` outliers | `~41,708.9 MW` illustrative; Top `sw_solar_rez_7`: `108.43 CAD/MWh` (`9.22 MWh/$1k`); `sw_solar_rez_1`: `250 MW`, `355.12 GWh/yr`, `16.22%` CF, `114.12 CAD/MWh` |
| **SW Ontario Wind Strict (`550 m`)** | `1.705 km²` (`6` pockets `>= 25 ha`) | `0` clusters (`6` pockets) | `~6.82 MW` illustrative; `3` shared grid pairs (`<= 15 km`); `sw_wind_strict_all`: `85.29 CAD/MWh` |
| **SW Ontario Wind No-550m (`0 m`)** | `94.46 km²` (`177` patches `>= 25 ha`) | `16` REZs + `35` outliers | `~377.84 MW` illustrative; `11` shared grid pairs; default `sw_wind_no550m_rez_1`: `11 × 5 MW = 55 MW`, `207.36 GWh/yr` (`243.77` gross), `43.04%` net CF, `7.54%` wake (`7D`), `7.27 km` `115 kV` (`$13.99M`), `75.43 CAD/MWh` (`13.26 MWh/$1k`) |
| **Central Shield Solar (50 m)** | `147.88 km²` (`1,060` patches `>= 5 ha`) | `3` REZs + `187` outliers | `~5,175.7 MW` illustrative; `cs_solar_rez_1`: `111.99 CAD/MWh` |
| **Central Shield Wind (Strict → No-550m)** | `6.55 km²` → `42.28 km²` (`18` → `98` patches) | `3` → `5` REZs (`2` → `14` outliers) | `~26.2 MW` → `~169.1 MW`; `3` → `6` shared grid pairs; `cs_wind_no550m_rez_1`: `96.81 CAD/MWh` |

### V1 REZ Zone Optimizer Assumptions (`data/optimizer/cost_assumptions.json`)
- **Financial:** `r = 7%` real discount rate; `25 yr` Wind / `30 yr` Solar lifetime; all benchmark values in **CAD** (preliminary screening only; Winter replaces USD-converted benchmarks with 2025 ATB unsubsidized values).
- **Wind Physics & Costs:** `$2,150/kW` CAPEX + `$52/kW-yr` OPEX + `1.5%/deg` slope civil adder + `$4.5/kW/m` hub-height adder (ref `100 m`) + `$140/kW` collector base + `$14/D` spacing adder. Shear `α = 0.16`, Weibull `k = 2.0` (120-bin Rayleigh integration), `ρ = 1.225 kg/m³`, `C_p,max = 0.45`, cut-in/out `3.0 / 25.0 m/s`, wake base `8%` at `7D` (`exp = 1.45`), availability `3.0%`, electrical `2.5%`, curtailment `2.0% + 0.8%/100MW`. Greedy UTM siting score `S_w = 2*v_100 - 0.05*d_grid - 0.10*slope` enforcing Euclidean spacing `d * D` (`3D–10D`).
- **Solar Physics & Costs:** `$1,350/kW_ac` fixed / `$1,520/kW_ac` tracker CAPEX + `$24/kW-yr` OPEX + `2.5%/deg` slope adder + `$45/kW` per `+0.1` DC/AC above `1.30`. Density `35.0 MW_ac/km²` at `GCR = 0.40`, `POA tilt factor = 1.22`, `PR = 0.82`, tracker gain `+16%`, availability `1.5%`, electrical `2.5%`, curtailment `2.0% + 1.0%/250MW`, monthly Ontario GHI weights.
- **Transmission Tiers:** `<= 60 MW`: `115 kV` (`$1.10M/km + $6.0M` sub); `<= 250 MW`: `230 kV` (`$1.85M/km + $14.0M` sub); `> 250 MW`: `230/500 kV` (`$3.10M/km + $28.0M` sub); distance loss `0.04%/km`.
- **Parity:** Python (`engine.py`) to browser JavaScript (`optimizer_core.js`) agrees within `< 0.5%` in macOS JavaScriptCore (`jsc`).

---

## 6. Requirements, PM Baseline, Risks & Verification

### 27 Requirements (`ENG4000_G17_Requirements_Traceability.docx`)
- `DATA-01..03`: Public licences only, SHA-256 provenance manifests, explicit units/gaps (**Verified Fall**).
- `GIS-01..03`: Non-double-counted exclusions (`0.0000` developed overlap), explicit missing-layer flags, projection/patch checks (**Verified Fall**; formal `VT-01..03` Winter).
- `GEN-01..04`: Dual-tech 43 REZs, stated temporal basis (V1 Rayleigh/monthly -> V2 hourly Winter), wind shear/spacing, PV GCR/tracker/shading (**V1 Active**).
- `CON-01..03`: Multi-tier tie-ins + `<= 15 km` Wind+Solar pairs, grid attribution, no capacity claims (**Verified Fall**).
- `ELE-01..02`: Combined shared thermal/export limit (`VT-05`, `VT-06`) & independent/`pandapower` cross-check (`VT-08`) (**V1 Tiers Done; Combined Winter**).
- `ENE-01..02`: Separate gross, loss breakdown, and net GWh (`VT-04`); distinct MW vs. GWh units (**V1 Active; VT-04 Winter**).
- `CST-01..03`: CRF LCOE + `MWh/$1k` (`VT-09`), single-counting shared infrastructure (`VT-07`, Risk `R10`), zero-energy undefined-LCOE safety guard (`VT-10`) (**V1 Single-Zone; VT-07/09/10 Winter**).
- `UNC-01..02`: Live exclusion/setback/spacing/cost sensitivities (`VT-12`), non-blocking gap flags (**Verified Fall**).
- `REP-01..02`, `UX-01`, `VNV-01`, `SAFE-01`: SHA-256 manifests (`125` files), determinism/`jsc <= 0.5%` (`VT-11`), offline HTMLs `<= 7.82 MB` & zero leaked secrets, full test ledger, global `scoring_enabled: false` & disclaimers (**Verified Fall; formal V&V Winter**).

### Trade-Off Decisions (`DS-01..06`, `FT-1..3`)
- `DS-01` Geometry: Common UTM/national grid + patch polygons. `DS-02` Resource: Static GWA/GSA screening + Winter hourly calibration. `DS-03` Grid: Public guidance + representative cases. `DS-04` Constraints: Strict exclusions + yellow review flags (`4.85`). `DS-05` Comparison: Rule tiers + separate metrics (`scoring_enabled: false`). `DS-06` UI: Evolved from QGIS (`4.65`) to self-contained Leaflet+SVG HTML viewers.
- Fall Prototype Trades (`FT-1..3`): Switched to `50 m` OSM+ODBv3+StatCan2021 hybrid (`0.0000` overlap); picked HDBSCAN `α=0.35` alongside K-Means/Ward; standardized dual Strict vs. No-550m wind reporting with `7D` & Tracker defaults.

### WBS (`7` WPs / `20` Tasks) & Milestones
- `WP-01 (48h)` Requirements — **Complete** (`T01–T02`)
- `WP-02 (80h)` Research & Data — **Complete** (`T03–T04*`, added OSM PBF/ODBv3)
- `WP-03 (130h)` Wind & Solar Cases — **In Progress** (`T05*–T06*` 50 m REZs done; `T07` hourly alignment `Jan 8 – Feb 5`)
- `WP-04 (150h)` Grid & Cost Cases — **In Progress** (`T08` pairs/V1 LCOE done; `T09–T11` routes, combined flow, shared cost `Jan 15 – Mar 12`)
- `WP-05 (220h)` GIS & Integration — **In Progress** (`T12*` Explorer, early `T13*` V1 Optimizer done; `T14` config freeze `Mar 12`)
- `WP-06 (160h)` Testing & Review — **Early tests active** (125-file guard + 18 tests; formal `VT-01..12` `T15–T16` run `Feb 15 – Apr 9`)
- `WP-07 (100h)` PM & Reporting — **Ongoing** (Nov 6 Peer Review, Nov 8 PR1, Nov 13/20 site visits, Dec 4 Mini Capstone, Dec 6 Fall Final Report; Feb 12 Winter Peer Review, Apr 5 Final Presentation, Apr 23 Capstone Day)

### Risks (`R1–R10`, `R = P × I`)
- `R2 (1.6, GIS misalignment)` — **Retired** (fixed via `EPSG:26917` + 50 m OSM hybrid, `0.0000` overlap, `<= 0.12%` diff).
- `R3 (7.0)` & `R9 (7.0)` — **Active High**: misreading grid proximity as spare capacity / screening LCOE as legal approval.
- `R1 (2.4)` reduced after `21.7 GB` local cache; `R4 (2.8)` hourly bias; `R5 (3.6)` unmapped constraints; `R6 (2.8)` subjective ranking; `R7 (4.0)` Winter V&V schedule pressure; `R8 (2.4)` independent V&V; `R10 (3.2)` double-counting shared assets/limits (`VT-06`, `VT-07`).

### Verification Scope (`VT-01..VT-12` + Fall Automated Tests)
- **Active Fall Automated Suite (`18` Python + `jsc` tests passing in `3.64 s`):** Optimizer physics/layout/containment/parity (`tests/test_rez_optimizer.py`), Exclusion Explorer bitmask parity (`tests/test_exclusion_explorer.py` + `.cjs`), SW Ontario & Central Shield REZ integrity (`tests/test_sw_ontario_rez.py`, `tests/test_central_shield_rez.py`), plus data sources viewer check (`tests/test_sw_data_sources_map.cjs`).
- **Controlled Winter Tests (`VT-01`–`VT-12`, scheduled Feb 15 – Apr 9):** `VT-01` overlapping-exclusion union benchmark (`100 - (30 + 20 - 10) = 60 ha`), `VT-02` siting/patch geometry, `VT-03` missing-layer flagging, `VT-04` zero-generation energy balance, `VT-05`/`VT-06` combined Wind+Solar export cap, `VT-07` shared-asset single-counting, `VT-08` independent hand + `pandapower` power-flow check, `VT-09` LCOE/CRF ledger check, `VT-10` zero-energy undefined-LCOE safety guard, `VT-11` deterministic repeat-run parity, `VT-12` formal sensitivity log.

---

## 7. Environment, Commands & Known Gotchas

- **Not a Local `.git` Worktree:** The local Desktop folder has **no `.git` directory** and **no `.gitignore`**. Git pushes happen via a separate clone where this directory is nested under `map/`. Verify changes carefully before copying to the Git clone so raw data (`data/screening/{raw,prepared}`), `outputs/`, and `assets/carto_basemaps.json` are never staged.
- **External Python Environment:** GIS/ML/matplotlib packages (`rasterio`, `geopandas`, `shapely`, `pyproj`, `hdbscan`, `matplotlib`) live outside the workspace at `$HOME/Code/mapping/.venv/bin/python` (overridable via `MAP_PYTHON`). Always invoke Python via `./tools/run_python.sh ...`. (Note to sandboxed coding agents: accessing `$HOME/Code/mapping/.venv` requires running outside a workspace-only sandbox.)
- **Document Tooling Quirk:** `python-docx`, `pandoc`, `soffice`, and `reportlab` are **not** installed. The capstone `.docx` generator (`tools/reports/docx_writer.py`) builds pure-Python OOXML directly. Keep backtick code spans **outside** `**...**` bold markers in `tools/reports/build_capstone_report.py` so the inline markdown parser does not emit literal asterisks.

### Core Commands
```sh
# 1. Verify the 125 protected baseline map files are untouched
./tools/run_python.sh -c "import sys; sys.path.insert(0, 'tools/screening'); import common; print(common.check_map_unchanged())"

# 2. Rebuild V1 REZ Zone Optimizer HTML + CSV + manifest (3.34 MB, 43 zones)
./tools/run_python.sh tools/optimizer/build_optimizer.py

# 3. Rebuild Exclusion Sensitivity Explorer HTML (7.82 MB)
./tools/run_python.sh tools/screening/build_exclusion_explorer.py

# 4. Run Fall verification tests (Python + JavaScriptCore jsc + Node)
./tools/run_python.sh -m unittest tests/test_rez_optimizer.py tests/test_exclusion_explorer.py tests/test_sw_ontario_rez.py tests/test_central_shield_rez.py
node tests/test_exclusion_explorer.cjs && node tests/test_sw_data_sources_map.cjs

# 5. Rebuild Fall Final Report figures and .docx / .md + inspect Word text
./tools/run_python.sh tools/reports/generate_figures.py
./tools/run_python.sh tools/reports/build_capstone_report.py
/usr/bin/textutil -convert txt -stdout outputs/reports/ENG4000_Group17_Fall_Final_Report.docx | wc -w
```

---

## 8. Immediate Actions & Winter Phase 2 Roadmap

### Before Sunday, December 6, 2026 Submission
1. Fill the `93` yellow-highlighted human-input placeholders in `outputs/reports/ENG4000_Group17_Fall_Final_Report.docx` (`1` RAM Fall-hours confirmation in Sec. 7.2; `12` Table 8.1 personal reflections & ITP Metrics scores; `80` fields across the 4 post-PR1 weekly meeting shells in Sec. 11.1). Close Word so no `~$` lock file remains before PDF export, and refresh Word TOC/fields (`Cmd+A` / `Ctrl+A` then `F9`).
2. Keep `AGENTS.md`, `tools/reports/`, and key-free active `outputs/` synced to the GitHub clone under `map/` after final report edits.

### Winter Phase 2 (`Jan 8 – Apr 23, 2027`) Technical Plan & Approved References
1. **Atmospheric Boundary Layer & Solar Physics Reference (`WP-03`, `T07`):**
   - Roland Stull, *Meteorology for Scientists and Engineers (3rd Ed.) / Practical Meteorology* (`https://www.eoas.ubc.ca/books/Practical_Meteorology/mse3.html`) — Ch. 18 log/power wind profiles and moist/temperature-corrected air density `ρ`; Ch. 2 solar geometry and irradiance decomposition.
2. **Hourly Climate Reanalysis (`WP-03`, `T07`, `GEN-02`):**
   - ECMWF Copernicus **ERA5 Hourly Data on Single Levels** (`https://cds.climate.copernicus.eu/datasets/reanalysis-era5-single-levels?tab=download`, `~31 km` grid: `u100`, `v100`, `ssrd` converting `J/m²` over 1 hr by `/ 3600` -> `W/m²`, `t2m`, `sp`) alongside NASA POWER hourly series, **bias-corrected to the high-resolution `250 m` GWA 4.0 and GSA long-term means**.
3. **2025 Cost Benchmark Refresh (`WP-04`, `T11`, `CST-01`):**
   - NREL/NLR **2025 Electricity ATB** (`https://atb.nlr.gov/electricity/2025/data`) — update `data/optimizer/cost_assumptions.json` using the **Without Tax Credits** US-dollar series converted explicitly to CAD so U.S. tax subsidies do not distort Ontario planning comparisons.
4. **Electrical Flow, Shared Assets & Cross-Platform Freeze (`T09–T11`, `T14`, `Feb 12` / `Mar 12`):**
   - Implement combined Wind+Solar thermal/export corridor capping (`ELE-01`, `VT-05`, `VT-06`), single-count shared spur/substation allocation (`CST-02`, `VT-07`), and `pandapower` steady-state verification (`ELE-02`, `VT-08`); test all `.bat` launchers on Windows cleanly ahead of the `Mar 12` configuration freeze.
5. **Formal V&V Window (`Feb 15 – Apr 9`) & Final Gates (`Apr 5`, `Apr 23`):**
   - Execute and sign off all `VT-01`–`VT-12` verification sheets, deliver Final Presentation (`Apr 5`), print Capstone poster using the `$50` budget reserve, and run the offline Capstone Day live demo (`Apr 23`).
