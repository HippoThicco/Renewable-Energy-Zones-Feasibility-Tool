# Huntsville: 100 km² reviewed test

Date: 27 November 2026. Public data only; no suitability scores or site ranking.

## Latest: airport grounds, building footprints and all roads (comparison 02)

Open **Open Huntsville REZ Test** or [comparison 02](<../../outputs/archive/clustering/2026-11-27-huntsville-100km2-02/REZ Screened Clustering.html>). The [review page](<../../outputs/archive/screening/2026-11-27-huntsville-100km2-02/Screening Review.html>) compares it directly with the preserved initial test below.

The user removed the blanket 10 km airport exclusion, kept mapped airport grounds excluded, made every mapped building footprint excluded with no extra setback, and made all physical roads excluded. Other reviewed exclusions are retained. The initial suggestion to remove small areas was withdrawn; no minimum-size filter is applied. Aviation review remains a nonblocking flag, not clearance.

| Technology | Excluded | Unresolved | Potential under mapped rules |
| --- | ---: | ---: | ---: |
| Wind | 90.2692 km² | 0.0000 km² | 9.7308 km² |
| Solar | 90.2692 km² | 0.0000 km² | 9.7308 km² |

The new public building inventory contains 7,765 ODB and 250 LIO source features intersecting the square; these counts include overlaps, which are not double-counted as area. All mapped building types are treated alike because residential use is not reliably classified. Their exact source-polygon union covers 1.4361 km²; the conservative 20 m touched-cell mask covers 7.1400 km². Within previously green land, actual buildings occupy 0.4658 km² while the touched-cell mask removes 1.9976 km². **No geometric buffer is added, but the processing grid can still remove adjacent land.** Immediate ground-level clearance at an individual house edge requires finer geometry treatment; this is a regional comparison.

All 758 physical ORN road elements are excluded through their 20 m crossed cells. Ferry and virtual-connector lines are not treated as occupied roads. No width was guessed. The proxy may include adjacent ground or fail to cover all of a wider road, so it is not a road-pavement or right-of-way survey. Missing or unrecorded buildings and roads remain source limitations. The new source bundle is separate and sealed; initial Huntsville data is unchanged.

Rebuild a new comparison from local inputs without changing older outputs:

```sh
python -B tools/screening/run_reviewed_pilot.py --output outputs/screening/NEW-FOOTPRINT-RUN --study-config data/screening/config/huntsville_footprints_2026-11-27.json
python -B tools/screening/verify_reviewed_pilot.py --run outputs/screening/NEW-FOOTPRINT-RUN --old-run outputs/screening/2026-11-27-huntsville-100km2-01
python -B tools/screening/build_regional_review.py --run outputs/screening/NEW-FOOTPRINT-RUN --cluster-output outputs/clustering/NEW-FOOTPRINT-RUN
python -B tools/clustering/run_screened_prototype.py --output outputs/clustering/NEW-FOOTPRINT-RUN --screening-run outputs/screening/NEW-FOOTPRINT-RUN --study-config data/screening/config/huntsville_footprints_2026-11-27.json
```

Do not add `--set-current`. Frozen base decisions remain in Reviewed Matrix.json; Scenario Decisions.json and Study Config.json explicitly record this run's overriding user decisions. New reason bits are appended without renumbering older runs. Original source masks, precedence, roads, buildings and saved-result integrity are independently checked.

## Preserved initial test (comparison 01)

The sections below describe the original airport-buffer test, which remains available for comparison. The root launcher now opens comparison 02 above.

## Open the results

To inspect the original, [open comparison 01](<../../outputs/archive/clustering/2026-11-27-huntsville-100km2-01/REZ Screened Clustering.html>). Select Solar and move from Screening to Geographic groups to Feature groups. Wind remains available as a separately screened result, with no fitted clusters because no land survives that original airport safeguard.

The [screening review](<../../outputs/archive/screening/2026-11-27-huntsville-100km2-01/Screening Review.html>) explains the method, source gaps, reason areas and representative checks. Each technology's output folder contains its candidate table and parent screening audit. Where candidates survive, Location Clusters.csv contains both grouping IDs.

## Fixed extent and rules

The user confirmed **100 km² total**, not a 100 km-wide region. The square extends 5 km in each projected direction from the approximate Town Hall address coordinate, **45.32670185, −79.21761764**, obtained from NRCan's public address service using the Town's published 37 Main Street East address. It is a downtown reference, not a municipal centroid or administrative boundary.

The exact centre, public geolocation response, NAD83 / UTM zone 17N bounds and source manifests are recorded in [the study configuration](../../data/screening/config/huntsville_100km2.json). There are 100 one-kilometre parent cells and 250,000 analysis cells of 20 m × 20 m.

The reviewed rules are the same as in the separate Wellington–Dufferin run. Exclusion takes precedence; uncertain geometry stays outside clustering; later-review flags remain nonblocking. Only retained land is used for location attributes and area-weighted averages. Coordinate groups precede connected feature groups. Excluded holes are not filled, diagonal contact alone does not join patches, and no minimum project area or project layout has been imposed.

## Huntsville-specific evidence and result

| Technology | Excluded | Unresolved | Potential under mapped rules |
| --- | ---: | ---: | ---: |
| Wind | 100.0000 km² | 0.0000 km² | 0.0000 km² |
| Solar | 85.5916 km² | 0.5056 km² | 13.9028 km² |

The adopted 10 km safeguard applies to all saved airport types, including hospital heliports and seaplane bases. It covers this entire square. This is the existing conservative study assumption, not a new legal prohibition or airport-specific height assessment. The extent or rule was not tuned to produce wind candidates.

The original LIO built-up inventory has no local polygons. The test supplements it with two CanVec mapped residential areas (1994 observations) and Statistics Canada's **2021 Huntsville population centre, PCUID 0383**, as an explicit density-defined settlement proxy. It is not an individual-building footprint or a municipal/planning boundary. Its digital polygon includes water. The original public geometries have an 11.0811 km² union within the square; conservative all-touched rasterization covers 11.3436 km². Overlapping water and other exclusions are counted once in final status.

Successful public queries returned no soil-survey polygons here, and the historical Greater Golden Horseshoe agricultural-land-base source is outside its mapping scope. Those conditions remain review flags, as agreed; they do not prove poor soils or absence of agricultural designations. New local MRDEM terrain and slope rasters cover the study; original wind, solar and crop rasters also cover it fully. Download completeness is distinct from current ground-condition accuracy.

Thirty-eight public major-highway class segments cover 29.275 km, but occupied corridor widths remain unavailable. No historical station polygon, hydro-site/line, turbine or generation record intersects the square in the retained infrastructure inventories. These inventories are sparse: no local record is not evidence of no infrastructure. Distance attributes refer to the nearest mapped public record, not a verified current network connection. The Crown policy audit finds no verified technology-specific prohibition in G362 or its mapped DR1 modifier; later policy and habitat review remains necessary.

## Rebuild without changing older maps

Normal rebuilds use the sealed local inputs. Do not refresh or overwrite them to regenerate a saved run. Choose unused output folders for every new calculation:

```sh
python -B tools/screening/run_reviewed_pilot.py --output outputs/screening/NEW-HUNTSVILLE-RUN --study-config data/screening/config/huntsville_100km2.json
python -B tools/screening/verify_reviewed_pilot.py --run outputs/screening/NEW-HUNTSVILLE-RUN
python -B tools/screening/build_regional_review.py --run outputs/screening/NEW-HUNTSVILLE-RUN --cluster-output outputs/clustering/NEW-HUNTSVILLE-RUN
python -B tools/clustering/run_screened_prototype.py --output outputs/clustering/NEW-HUNTSVILLE-RUN --screening-run outputs/screening/NEW-HUNTSVILLE-RUN --study-config data/screening/config/huntsville_100km2.json
```

Do not add `--set-current`. The new regional table has `HV` identifiers and its own 100-parent grid; it does not reuse Wellington–Dufferin coordinates or its table. Regional reports and maps use the recorded study name and bounds. Offshore analysis remains disabled; the older offshore research catalogue is preserved.

The data preparation helper verifies and reuses its sealed 269 input files on ordinary reruns. Independent checks reconstruct all screening predicates, verify the original urban-source geometry, road-class segments and source hashes, and audit candidate geometry, means and clustering merges. Automated viewer interaction checks are separate from live browser rendering and native Windows execution.
