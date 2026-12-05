# Hybrid OpenStreetMap + Official Ontario REZ Screening & Clustering (28 November 2026)

## Why Earlier Prototypes Placed Zones Over Cities and Suburbs

Auditing the 27 November 2026 pilot runs (`2026-11-27-huntsville-100km2-02` and `2026-11-27-wellington-dufferin-reviewed-02`) identified three interacting root causes:

1. **Incomplete Provincial `Built-Up Area` Polygons:** Geospatial Ontario's `Built-Up Area` (`LIO_Open01/35`) had **zero local polygons** in Huntsville and lacked newer subdivisions, villages, commercial plazas, golf courses, quarries, schools, and cemeteries in Wellington–Dufferin (leaving 510 candidate fragments containing mapped buildings in `wellington-dufferin-reviewed-02`).
2. **Disabled Satellite `Urban / Developed` Exclusion:** AAFC 2025 Crop & Land Cover codes `34` (*Urban and Developed*) and `35` (*Greenhouses*) were treated as context-only, allowing 2,209 fragments in Huntsville (`83%`) and 955 fragments in Wellington–Dufferin with `>50%` satellite-classified urban cover to pass as candidate land.
3. **Zero Clearances & Zero Minimum Area (`0.04 ha` Confetti):** Excluding only unbuffered roof pixels and 20 m road centerlines left suburban lawns, backyards, parking lots, and golf fairways as candidate pixels (`95%` of Huntsville fragments were `< 1 ha`, median `0.04 ha`), which coordinate K-Means then grouped across town centres.

---

## Hybrid OpenStreetMap + Official Ontario Rules (`run_osm_reviewed_pilot.py`)

This pipeline combines **OpenStreetMap's parcel-scale human land-use and infrastructure mapping** with **authoritative Ontario/Federal environmental, agricultural, soil, and municipal-bylaw inventories**:

- **Settlements & Human Land Use (Excluded for Both):**
  - OpenStreetMap `multipolygons` for `landuse` (`residential`, `commercial`, `retail`, `industrial`, `institutional`, `education`, `quarry`, `landfill`, `construction`, `cemetery`, `military`, `railway`, `recreation_ground`, etc.), `leisure` (`park`, `golf_course`, `pitch`, `stadium`, `sports_centre`, `marina`, `camp_site`, `resort`, `nature_reserve`, etc.), `amenity` (`school`, `college`, `university`, `hospital`, `parking`, `wastewater_plant`, etc.), and `tourism` (`camp_site`, `resort`, `hotel`, `zoo`, `theme_park`).
  - Statistics Canada **2021 Population Centres** (`298` Ontario settlement polygons) + Geospatial Ontario `Built-Up Areas`. *(Note: OSM `place=town/city` administrative relations are intentionally omitted because rural Ontario municipalities such as Town of Huntsville, Town of Mono, and Town of Erin tag their entire rural municipal boundary with `place=town`.)*
  - AAFC 2025 Crop & Land Cover codes `34` (*Urban/Developed*) and `35` (*Greenhouses*).
- **Unified Buildings + Technology-Specific Setbacks:**
  - Unions **Statistics Canada ODB v3 + Geospatial Ontario Building-to-Scale + OpenStreetMap `building=*`**.
  - **Ground-mounted solar:** `50 m` building/yard clearance.
  - **Onshore wind:** `550 m` statutory noise-receptor setback proxy (*O. Reg. 359/09*).
- **Unified Roads, Active Railways, Airports & Grid Corridors:**
  - **Major highways & active railways** (ORN `Freeway`/`Expressway` + OSM `motorway`/`trunk`/`primary` + active `railway=rail`): `50 m` half-width (`100 m` corridor).
  - **Local/secondary/service physical roads** (ORN `ROAD ELEMENT` + OSM `secondary`..`service`): `20 m` half-width (`40 m` corridor).
  - **Airports:** Mapped airport grounds, runways, taxiways, and helipads excluded (`0 m` blanket 10 km circle; nonblocking aviation review retained).
  - **Existing Grid & Generation:** Substations/plants (OSM `power=substation`/`plant` + CanVec), existing wind turbines (`100 m` pad/rotor clearance), and onshore HV transmission lines (`30 m` half-width ROW).
- **Retained Official Ontario Environmental, Soil, Agricultural & Bylaw Layers:**
  - Waterbodies, wetlands, woodland/forest, protected/conserved areas, provincial parks, conservation reserves, ANSIs, Natural Heritage Systems, Greenbelt specialty crops, First Nation reserves, CLI Soil Classes `1–3` (preserving the mixed-polygon rule), GGH Prime & Candidate Agricultural Areas (solar-only exclusion), and September 2025 Wind Concerns Ontario unwilling-host municipalities (wind-only exclusion).
- **Continuous Minimum Contiguous Patch Filter (Before Clustering):**
  - Measured across 4-connected `20 m` pixels over the full study window before 1 km grid sub-fragmentation so patches crossing 1 km grid lines are never artificially split:
    - **Ground-mounted solar:** `>= 5.0 ha` (`0.05 km²`, ~2 MW+ utility scale)
    - **Onshore wind:** `>= 25.0 ha` (`0.25 km²`)
  - Open slivers below threshold are retained in the screening map as **Amber (`Status 2`)** audit context and excluded from clustering.

---

## Side-by-Side Clustering Models (`run_osm_screened_clustering.py`)

1. **Geographic Groups (`geographic`):** Area-weighted K-Means on projected `(easting, northing)` coordinates only.
2. **Connected Spatial Ward (`two_stage`):** Area-weighted Ward hierarchical clustering within each connected patch across 5 variance-balanced feature families (resource, terrain slope, land-cover shares, categorical CLI soil, and grid distances), subdividing large continuous corridors without bridging excluded gaps.
3. **Patch-Coherent Blended HDBSCAN (`hdbscan`):** Groups nearby contiguous patches that share similar resource, terrain, soil, and grid-distance profiles ($\alpha = 0.35$ attribute weight vs. $0.65$ spatial weight) into **multi-patch Renewable Energy Zones**, while automatically isolating distant lone patches as **Standalone Outliers (`0`)**.

---

## Reproducible Commands

```sh
# 1. Acquire/verify cached OpenStreetMap & StatCan 2021 Population Centres
python -B tools/screening/acquire_osm_pilot.py

# 2. Run Huntsville 100 km² hybrid screen + clustering
python -B tools/screening/run_osm_reviewed_pilot.py --study huntsville --output outputs/screening/NEW-HV-OSM
python -B tools/clustering/run_osm_screened_clustering.py --screening-run outputs/screening/NEW-HV-OSM --output outputs/clustering/NEW-HV-OSM

# 3. Run Wellington–Dufferin 3,960 km² hybrid screen + clustering
python -B tools/screening/run_osm_reviewed_pilot.py --study wellington_dufferin --output outputs/screening/NEW-WD-OSM
python -B tools/clustering/run_osm_screened_clustering.py --screening-run outputs/screening/NEW-WD-OSM --output outputs/clustering/NEW-WD-OSM
```
