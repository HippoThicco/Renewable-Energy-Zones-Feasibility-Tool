# Ontario REZ Screening Map

> **First-time setup after cloning:** active viewers, CSVs, and capstone report artifacts under `outputs/` are tracked directly in git (with CARTO browser keys stripped so CARTO public tiles and OpenStreetMap work out of the box). Your private `assets/carto_basemaps.json`, archived pilot runs (`outputs/archive/`), large raw/prepared screening datasets (`data/screening/raw/`, `data/screening/prepared/`), and local run pointers (`current_siting_run.json`, `current_screened_run.json`) remain excluded from git. Copy `assets/carto_basemaps.example.json` to `assets/carto_basemaps.json` (or set `REZ_CARTO_KEY`) only if you want to rebuild maps locally with a CARTO browser key.

Public-data geospatial screening, interactive exclusion exploration, and Renewable Energy Zone (REZ) clustering toolkit for onshore wind and ground-mounted utility-scale solar across Ontario.

> **Preliminary screening only.** Outputs are early-stage regional screening results derived from public inventories. They do not represent project approvals, municipal or Indigenous consent, land tenure, environmental/aviation clearances, or confirmed transmission/distribution headroom.

---

## Quick Start — Launchers & Viewers

### Core Launchers (Project Root)

| Launcher (Mac `.command` / Windows `.bat`) | Target Output / Action |
|---|---|
| `Open REZ Screening Map` | Serves and opens the main single-file viewer ([Ontario REZ Screening Map.html](<outputs/Ontario REZ Screening Map.html>)) |
| `Open Exclusion Sensitivity Explorer` | Opens the interactive real-time exclusion bitmask explorer ([Exclusion Sensitivity Explorer.html](<outputs/screening/2026-11-30-exclusion-explorer/Exclusion Sensitivity Explorer.html>)) |
| `Open REZ Zone Optimizer` | Opens the post-clustering Wind & Solar layout and LCOE optimizer ([REZ Zone Optimizer.html](<outputs/optimizer/REZ Zone Optimizer.html>)) |
| `Build REZ Screening Map` | Rebuilds `outputs/Ontario REZ Screening Map.html` from `build_map.py`, `data/catalogue.json`, and `src/` |

### Regional Viewers (`launchers/regional/`)

| Launcher | Target Output |
|---|---|
| `Open SW Ontario OSM REZ Test` | [SW Ontario strict baseline clustering viewer](<outputs/clustering/2026-11-29-sw-ontario-osm-01/REZ Screened Clustering.html>) |
| `Open SW Ontario Wind No-550m Test` | [SW Ontario Wind No-550 m sensitivity clustering viewer](<outputs/clustering/2026-11-29-sw-ontario-osm-02-wind-no550m/REZ Screened Clustering.html>) |
| `Open SW Ontario Data Sources Map` | [SW Ontario Data Sources Map](<outputs/screening/2026-11-29-sw-ontario-data-sources/SW Ontario Data Sources Map.html>) |
| `Open Central Shield OSM REZ Test` | [Central Shield strict baseline clustering viewer](<outputs/clustering/2026-11-29-central-shield-osm-01/REZ Screened Clustering.html>) |
| `Open Central Shield Wind No-550m Test` | [Central Shield Wind No-550 m sensitivity clustering viewer](<outputs/clustering/2026-11-29-central-shield-osm-02-wind-no550m/REZ Screened Clustering.html>) |

### Offline Pipeline Runner (`launchers/pipeline/`)

- `Run Ontario Siting`: Runs the offline 250 m provincial siting workflow ([provincial.py](tools/screening/provincial.py)).

*(Superseded Nov 25–28 pilot launchers and viewers remain preserved in `launchers/legacy/` and `outputs/archive/`.)*

---

## Latest Capabilities & Regional Results

### 1. Renewable Energy Zone Optimizer (V1)

Built by [engine.py](tools/optimizer/engine.py) and [build_optimizer.py](tools/optimizer/build_optimizer.py) using verified benchmark assumptions in [cost_assumptions.json](data/optimizer/cost_assumptions.json) across all real Southwestern Ontario and Central Shield HDBSCAN REZ clusters:
- **Wind & Solar Design Modes**: Places turbines strictly inside screened polygons respecting UTM `3D–10D` spacing, hub-height wind shear, Rayleigh speed integration, wake losses, and tiered grid connection costs; or sizes utility-scale solar arrays by GCR, tracking type, and DC/AC ratio.
- **Optimization & LCOE Output**: Sweeps candidate build-out sizes to minimize **Screening LCOE (`CAD/MWh`)** (and maximize **`MWh / $1,000 CAD`**) or maximize net energy, exporting [All Zones Screening LCOE Summary.csv](<outputs/optimizer/All Zones Screening LCOE Summary.csv>).

### 2. Exclusion Sensitivity Explorer (1 December 2026)

Built by [build_exclusion_explorer.py](tools/screening/build_exclusion_explorer.py) from local saved screening rasters and manifests with lossless 24-bit `EPSG:3857` RGBA bitmask PNGs, allowing real-time toggling across four rule presets and individual constraint layers:
- **All of Ontario** (`986,005 km²` native, `~857 m` Web Mercator, `14` consolidated exclusion layers, `414` municipalities, `148` WCO unwilling-host listings).
- **Central Shield** (`42,099 km²` UTM 50 m, `~131 m` Web Mercator, `13` layers including NRCan MRDEM 30 m slope, `80` municipalities, `28` WCO unwilling-host listings).
- **Southwestern Ontario** (`38,086 km²` UTM 50 m, `~230 m` Web Mercator, `13` layers including slope, `105` municipalities, `66` WCO unwilling-host listings).

### 3. Southwestern Ontario 50 m Hybrid OSM REZ Study & Data Sources Map (29 November 2026)

Covers **105 Southwestern Ontario municipalities (`37,974.1 km²` land across 16 counties / 24 upper- and single-tier regions)** on a `50 m` `EPSG:26917` grid:
- **Hybrid OSM + Official Inputs**: Geofabrik Ontario OSM PBF (`94,916` occupied landuse polygons, `772,388` OSM buildings, `264,602` road/rail segments, `1,224` power lines, `2,159` wind turbines), unified with `4.31M` StatCan ODB v3 + `122k` LIO buildings (`50 m` Solar / `550 m` O. Reg. 359/09 Wind clearances), StatCan 2021 Population Centres, AAFC 2025 developed cover, `53,553` OMAFA CLI soil polygons (excluding Classes `1–3`), NRCan MRDEM 30 m slope, GGH prime agriculture (Solar), and September 2025 WCO unwilling-host exclusions (`66` of `105` municipalities for Wind).
- **Solar (`≥ 5 ha` patches)**: `1,191.68 km²` viable across `4,680` contiguous patches (`246.68 km²` `< 5 ha` filtered slivers; `~41,708.9 MW` illustrative at `~35 MW/km²`, not project approvals). Patch-coherent HDBSCAN (`α = 0.35`) groups dense pockets into **13 regional Solar REZ corridors (`593.91 km²`)** led by Grey, Bruce, Huron, Middlesex, Perth, and Oxford, plus `2,760` standalone outlier patches (`597.77 km²`).
- **Wind Strict Baseline (`550 m` setback, `≥ 25 ha` patches)**: **`1.705 km²` (`170.5 ha`) across 6 standalone contiguous pockets** (`~6.82 MW` illustrative at `~4 MW/km²`; `7.41 km²` `< 25 ha` slivers) in Leamington (`2` pockets), Chatham-Kent, Melancthon, Brant, and Thames Centre, with **3 Wind+Solar shared-grid co-location pairs (`≤ 15 km`)**. Zero overlap with developed land, building footprints, or unwilling wind hosts (`0.0000`). See [County Summary CSV](<outputs/clustering/2026-11-29-sw-ontario-osm-01/County Summary.csv>) and [Shared Grid Corridors CSV](<outputs/clustering/2026-11-29-sw-ontario-osm-01/Shared Grid Corridors.csv>).
- **Wind No-550 m Building Setback Sensitivity (`0 m` physical buildings only)**: **`94.46 km²` across `177` Wind patches (`≥ 25 ha`, `16` HDBSCAN Wind REZs, `~377.84 MW` illustrative)** while preserving `0 m` physical building footprints, `66/105` WCO unwilling-host exclusions, CLI `1–3` soils, and `O. Reg. 359/09` receptor review flags. See [Sensitivity County Summary CSV](<outputs/clustering/2026-11-29-sw-ontario-osm-02-wind-no550m/County Summary.csv>) and [Sensitivity Corridors CSV](<outputs/clustering/2026-11-29-sw-ontario-osm-02-wind-no550m/Shared Grid Corridors.csv>).
- **SW Ontario Data Sources Map**: Interactive source-coverage viewer ([SW Ontario Data Sources Map.html](<outputs/screening/2026-11-29-sw-ontario-data-sources/SW Ontario Data Sources Map.html>)) and [inventory CSV](<outputs/screening/2026-11-29-sw-ontario-data-sources/Data Sources Inventory.csv>).

### 4. Central Shield 50 m Hybrid OSM REZ Study (29 November 2026)

Applies the same 50 m OSM + official hybrid methodology across **Parry Sound–Pembroke–North Bay–Orillia (`80` municipalities, `42,099 km²`, `28` WCO unwilling-host listings)**:
- **Strict Baseline (`550 m` Wind setback)**: `147.88 km²` Solar across `1,060` patches (`3` HDBSCAN REZs, `187` outliers, `~5,175.71 MW` illustrative) and `6.55 km²` Wind across `18` patches (`3` HDBSCAN REZs, `2` outliers, `~26.21 MW` illustrative), with `3` shared-grid corridor pairs. See [County Summary CSV](<outputs/clustering/2026-11-29-central-shield-osm-01/County Summary.csv>).
- **Wind No-550 m Building Setback Sensitivity**: `42.28 km²` Wind across `98` patches (`5` HDBSCAN REZs, `14` outliers, `~169.13 MW` illustrative), with `6` shared-grid corridor pairs. See [Sensitivity County Summary CSV](<outputs/clustering/2026-11-29-central-shield-osm-02-wind-no550m/County Summary.csv>).

### 5. Provincial Ontario REZ Screening Map & 250 m Siting Screen

Open [Ontario REZ Screening Map.html](<outputs/Ontario REZ Screening Map.html>) (or run `Open REZ Screening Map`) to explore:
- **24 original provincial overlays & 10 basemaps** (Grey Light default; IESO Energy map basemap ordering; live public ArcGIS/ImageServer/WMS overlays; wind/solar resource rasters with opacity slider; coordinate search; click inspection).
- **250 m Provincial Siting Results** (`Siting` selector: Wind / Solar / Off) backed by the [completed regional siting report](<outputs/screening/2026-11-25-ontario-siting-02/Ontario Siting Results.html>) (**1,329,774 preliminary wind cells** and **1,811,266 preliminary solar cells** with no mapped regional conflict; unranked preliminary screening only).
- **11 OSM Pilot Layers (Nov 28)** for **Pilot: Wellington–Dufferin (OSM)** (`128.40 km²` solar across 13 HDBSCAN REZs, `0.89 km²` wind) and **Pilot: Huntsville 100 km² (OSM)** (`1.58 km²` solar across 2 HDBSCAN REZs + 2 outliers, `0 km²` wind).
- **8 Southwestern Ontario 50 m Regional Layers (Nov 29)** framed via **Zoom to a region → Southwest**.
- **Municipalities, Agriculture & Grid Context**: Geospatial Ontario boundaries joined with Wind Concerns Ontario's September 2025 compilation, 2018 GGH Agricultural Land Base, Greenbelt specialty crops (Holland Marsh and Niagara Peninsula tender fruit/grape area), and wind turbine IEC classes (`1,888` Class II, `70` Class III, `10` Class S, `744` unverified).

---

## Project Structure

```text
.
├── Open REZ Screening Map.{command,bat}
├── Open Exclusion Sensitivity Explorer.{command,bat}
├── Open REZ Zone Optimizer.{command,bat}
├── Build REZ Screening Map.{command,bat}
├── launchers/
│   ├── regional/          # SW Ontario & Central Shield viewers and data sources map
│   ├── pipeline/          # Run Ontario Siting launcher
│   └── legacy/            # Preserved Nov 25–28 pilot launchers
├── build_map.py           # Main single-file Folium HTML map builder
├── map_project.json       # Viewer title, output path, and preferred port (8774)
├── src/                   # Viewer HTML, CSS, and client-side JS modules
├── assets/                # Branding, Leaflet vendor files, legends, review-pack UI, CARTO config
├── data/
│   ├── catalogue.json     # Overlay & reference catalogue
│   ├── basemaps.json      # 10 basemap definitions
│   ├── snapshots/         # Embedded GeoJSON & resource PNG snapshots
│   ├── provenance/        # Download, check, and layer provenance manifests
│   ├── public_sources/    # Category renderers, IEC turbine lookup, WCO Sept 2025 table
│   ├── clustering/        # Offshore waterbody catalog, scope context, screened pointer
│   ├── optimizer/         # Benchmark CAD cost & physics assumptions (cost_assumptions.json)
│   └── screening/         # Rules config, manifests, raw downloads, and prepared rasters/vectors
├── tools/
│   ├── screening/         # Acquisition, regional/provincial screening, explorer & report builders
│   ├── clustering/        # Location tables, Ward/HDBSCAN clustering, workbook & viewer builders
│   ├── optimizer/         # Post-clustering Wind/Solar physics engine & interactive dashboard builder
│   └── *.py / *.sh / *.bat# Map viewer server, context/grid/resource refreshers, live probe
├── docs/
│   ├── INDEX.md           # Categorized guide to all documentation and pipeline scripts
│   ├── screening/         # Provincial siting matrix, evidence review, data gaps, validation
│   ├── clustering/        # OSM Hybrid Fix and clustering methodology
│   └── archive/           # Historical Nov 25–27 pilot guides and notes
├── outputs/
│   ├── Ontario REZ Screening Map.html
│   ├── screening/         # Active provincial siting, Nov 29 regional screens, SW sources, Explorer
│   ├── clustering/        # Active Nov 29 SW Ontario & Central Shield clustering runs
│   ├── optimizer/         # Generated REZ Zone Optimizer HTML, CSV summary, and manifest
│   └── archive/           # Preserved Nov 25–28 pilot screening & clustering outputs
└── tests/                 # Python unit/integration tests and Node.js viewer tests
```

---

## Basemap Access, Build & Refresh

### Basemap Access

The builder embeds the CARTO browser key into HTTPS tile URLs for Voyager, Dark Mode, Grey Light, and Grey No Labels by reading `assets/carto_basemaps.json` (or `REZ_CARTO_KEY_FILE` / `REZ_CARTO_KEY`).

Google Satellite loads directly via HTTPS tiles, with a fallback link to Google Maps if tiles fail to load. Setting `REZ_GOOGLE_MAPS_TILE_KEY` in the launcher environment selects the authenticated Maps Tiles API in `tools/map_viewer.py`.

### Build the Main Map

```sh
python3 -m pip install -r requirements.txt
python3 build_map.py
```

The launchers honor `MAP_PYTHON` and a project-local `.venv`. Use `python3 build_map.py --output /path/to/map.html` to write to a separate destination without touching `outputs/Ontario REZ Screening Map.html`.

### Refresh Public Inputs & Run Tests

- **Optional dependency files**: `requirements-refresh.txt` (resource PNGs & live verification), `requirements-context.txt` (municipal/agricultural snapshots), `requirements-screening.txt` (offline screening pipelines), `requirements-clustering.txt` (Ward/HDBSCAN clustering).
- **Grid & generation snapshots**: `python3 tools/download_grid.py /path/to/scratch ontario hydro_lines hydro_sites clean_generation wind_turbines`
- **Wind & solar rasters**: `tools/prepare_wind.py` and `tools/prepare_solar.py` (pass `--values-output` to refresh numeric inspection PNGs).
- **Public planning context**: `tools/prepare_public_context.py` and `tools/extract_wco.py`.
- **Live service checks**: `python3 tools/verify_live.py` (requires HTTPS access).
- **Active verification suites**:
  ```sh
  ./tools/run_python.sh -m unittest tests/test_rez_optimizer.py tests/test_exclusion_explorer.py tests/test_sw_ontario_rez.py tests/test_central_shield_rez.py
  node tests/test_exclusion_explorer.cjs && node tests/test_sw_data_sources_map.cjs
  ```

### Licences

Leaflet is bundled under [assets/vendor/leaflet-LICENSE.txt](assets/vendor/leaflet-LICENSE.txt). Ontario datasets carry the [Open Government Licence – Ontario](https://www.ontario.ca/page/open-government-licence-ontario), federal datasets carry the [Open Government Licence – Canada](https://open.canada.ca/en/open-government-licence-canada), and OpenStreetMap extracts carry ODbL 1.0, subject to layer-specific attribution. The map links to public IESO guidance and does not copy IESO geometry or request-gated data.

---

## Documentation & Historical Archive

- Start with the [Documentation Index](docs/INDEX.md) for a complete map of guides, methodology documents, and pipeline entry points.
- Core references: [Source Catalogue](<docs/Source Catalogue.md>), [Resource Sources](docs/RESOURCE-SOURCES.md), [Screening Overview](docs/screening/README.md), [Screening Matrix](<docs/screening/Screening Matrix.md>), [OSM Hybrid Fix](<docs/clustering/OSM Hybrid Fix.md>), and [Clustering Overview](docs/clustering/README.md).
- Superseded Nov 25–28 pilot artifacts and documentation are preserved under `docs/archive/`, `launchers/legacy/`, and `outputs/archive/`.
