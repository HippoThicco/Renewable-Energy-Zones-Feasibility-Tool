# Documentation Index

Guide to the Ontario REZ Screening Map documentation, methodology reviews, pipeline scripts, and archived pilot records.

## Core Map & Resource Sources

- [Source Catalogue](<Source Catalogue.md>) — Documentation of all ten basemap choices, 24 provincial screening overlays, live service checks, and turbine IEC lookups.
- [Resource Sources](RESOURCE-SOURCES.md) — Original Global Wind Atlas and Global Solar Atlas raster sources, units, resampling, and preparation records.

## Active Screening Methodology & Reviews

- [Screening Overview](screening/README.md) — Overview of the unranked 250 m provincial siting matrix, source/output ownership, and refresh commands.
- [Screening Matrix](<screening/Screening Matrix.md>) — Full 24-layer provincial rule specification and source-linked agriculture/approval findings.
- [Ontario Siting Results](<screening/Ontario Siting Results.md>) — Regional interpretation, coverage summary, and audit details for the active 250 m provincial siting run.
- [Regional Screening Evidence Review](<screening/Regional Screening Evidence Review.md>) — Official public sources, local triggers, and remaining site-level due diligence checks.
- [Data Gaps](<screening/Data Gaps.md>) — Ontario-wide data coverage gaps, municipal positions, and unresolved inputs.
- [Airport Height Review](<screening/Airport Height Review.md>) — Airport footprint exclusions and interim 10 km wind buffer sensitivity notes.
- [Validation](screening/Validation.md) — Integrity audits, raster/vector verification records, and historical validation evidence.

## Clustering & OpenStreetMap Hybrid Pipelines

- [OSM Hybrid Fix](<clustering/OSM Hybrid Fix.md>) — Hybrid OpenStreetMap + official Ontario 50 m screening clearances, minimum contiguous patch filters, and side-by-side Ward / HDBSCAN clustering methodology.
- [Clustering Overview](clustering/README.md) — Detailed clustering methodology, offshore context boundaries, feature families, and archived pilot summaries.

## Historical Pilot Archive

- [Huntsville Test](<archive/Huntsville Test.md>) — 27 November 2026 10 km × 10 km Huntsville footprint and road comparison guide.
- [Reviewed Pilot](<archive/Reviewed Pilot.md>) — 27 November 2026 reviewed Wellington–Dufferin 3,960 km² pilot guide.
- [Scored Pilot Matrix (25 Nov 2026)](<archive/Scored Pilot Matrix 2026-11-25.md>) — Superseded scored pilot rules matrix retained for reference.
- [Pilot Data Gaps (25 Nov 2026)](<archive/Pilot Data Gaps 2026-11-25.md>) — Historical gap register from the 25 November 2026 pilot.
- [Windows Download Review (25 Nov 2026)](<archive/Windows Download Review 2026-11-25.md>) — Windows launcher download review notes.

## Key Pipeline Scripts

| Area | Script | Purpose |
|---|---|---|
| Main map | [build_map.py](../build_map.py) | Build the single-file `outputs/Ontario REZ Screening Map.html` viewer |
| Exclusion Explorer | [build_exclusion_explorer.py](../tools/screening/build_exclusion_explorer.py) | Build `Exclusion Sensitivity Explorer.html` across All Ontario, Central Shield, and SW Ontario |
| SW Ontario acquisition | [acquire_sw_ontario.py](../tools/screening/acquire_sw_ontario.py) | Acquire and prepare Southwestern Ontario OSM + official inputs |
| SW Ontario screening | [run_sw_ontario_screen.py](../tools/screening/run_sw_ontario_screen.py) | Run 50 m Southwestern Ontario strict baseline (`550 m` wind setback) screen |
| SW Ontario Wind No-550m | [run_sw_wind_no550m_scenario.py](../tools/screening/run_sw_wind_no550m_scenario.py) | Run Southwestern Ontario Wind no-550 m building-setback sensitivity |
| SW Ontario Data Sources | [build_sw_data_sources_map.py](../tools/screening/build_sw_data_sources_map.py) | Build `SW Ontario Data Sources Map.html` inventory viewer |
| Central Shield acquisition | [acquire_central_shield.py](../tools/screening/acquire_central_shield.py) | Acquire and prepare Central Shield OSM + official inputs |
| Central Shield screening | [run_central_shield_screen.py](../tools/screening/run_central_shield_screen.py) | Run 50 m Central Shield baseline and Wind no-550 m screens |
| Regional clustering | [run_sw_ontario_clustering.py](../tools/clustering/run_sw_ontario_clustering.py) | Run 4-stage clustering and build regional `REZ Screened Clustering.html` viewers |
| Zone optimizer engine | [engine.py](../tools/optimizer/engine.py) | Post-clustering Wind/Solar physics, UTM placement, and LCOE optimizer ([cost_assumptions.json](../data/optimizer/cost_assumptions.json)) |
| Zone optimizer UI | [build_optimizer.py](../tools/optimizer/build_optimizer.py) | Build `outputs/optimizer/REZ Zone Optimizer.html` interactive dashboard |
| Zone optimizer tests | [test_rez_optimizer.py](../tests/test_rez_optimizer.py) | Physics, placement containment/spacing, and Python-to-JSC parity verification |
| Provincial 250 m siting | [provincial.py](../tools/screening/provincial.py) | Run the offline provincial 250 m siting screen and update map bundle |

## Active Verification Commands

```sh
./tools/run_python.sh -m unittest tests/test_rez_optimizer.py tests/test_exclusion_explorer.py tests/test_sw_ontario_rez.py tests/test_central_shield_rez.py
node tests/test_exclusion_explorer.cjs && node tests/test_sw_data_sources_map.cjs
```
