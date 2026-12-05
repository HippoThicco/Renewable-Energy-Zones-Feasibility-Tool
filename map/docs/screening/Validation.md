# Pilot validation — 25 November 2026

Run: [2026-11-25-pilot-01](../../outputs/archive/screening/2026-11-25-pilot-01/). Open the [Pilot Screening Report](<../../outputs/archive/screening/2026-11-25-pilot-01/Pilot Screening Report.html>) for maps, candidate tables, sensitivities and source details.

The checks establish that the saved public inputs and draft rules were applied consistently. They do not establish site viability, regulatory compliance, municipal or Indigenous support, or grid connection capacity.

## Data and preparation

- Acquired 20 public vector datasets and four numerical raster datasets. Provincial downloads and regional extracts are distinguished in the source manifests. The larger vector extracts include a surrounding area for buffers and distances; elevation covers the pilot and a smaller surrounding margin.
- Saved original archives, source geometries, numerical rasters, metadata, query parameters, source dates, licence references and SHA-256 fingerprints. Derived slope is explicitly identified and its source elevation is retained.
- Prepared all 24 analytical layers in a common metric coordinate system. Repaired 90 selected invalid geometries only in generated copies. Original combined source geometries remain unchanged.
- Verified numerical coverage for all 276,636 pilot grid cells. No numeric gaps were found within this pilot. This does not demonstrate complete building, habitat, rights, agricultural-designation or electrical-network information.
- Preserved small water, wetland and occupied-cover pixels using separate maximum-resampled masks; the modal crop class is used only for preference scoring. Unknown classes remain distinct from excluded or suitable land.
- Checked service counts against returned object IDs and tested geographic filtering. One protected-area service returns a larger envelope after reprojection; all 361 true surrounding-area intersections were present in the 497 downloaded features, and preparation clips the surplus.

The [Data Inventory](<../../data/screening/prepared/wellington_dufferin/Data Inventory.csv>) and [source manifests](../../data/screening/manifests/) are the detailed acquisition and preparation record. Public municipal planning PDFs are retained as references with their reproduction restrictions; they are not treated as open-licensed current agricultural polygons.

The final [local integrity audit](../../data/screening/manifests/final_local_integrity.json) verified 66 combined inputs, prepared layers, auxiliary masks and reference documents against their recorded fingerprints. The separate [raster archive audit](../../data/screening/manifests/raster_integrity_audit.json) checked all 24 retained raster-related files (594,559,599 bytes): 12 payloads and 12 provenance records. All 26 recorded payload-hash comparisons passed, both ZIP archives passed CRC validation, and the solar, crop-classification and crop-confidence TIFFs matched their original ZIP members. No raster payloads or partial downloads were missing or unrecorded.

The final [vector archive audit](../../data/screening/raw/2026-11-25/vectors/post_restoration_validation.json) independently verified all 919 saved HTTP response payloads against their historical fingerprints, all 919 request receipts, and the unchanged hashes of all 20 combined GeoJSONs. There were no missing files or mismatches. The combined sources contain 334,784 features; 101 invalid original geometries are retained, with repairs restricted to selected preparation copies. No source geometries were null or empty.

During this task, a one-off cleanup mistakenly compared relative and absolute paths and deleted referenced raw HTTP response copies. The combined datasets, metadata, object-ID lists and original agricultural archive were unaffected. Every missing response was downloaded again using its saved query and matched the original SHA-256; none was reconstructed from combined data. New receipts record the actual restoration times and response headers. The restoration logs and a resolved gateway retry are retained alongside the final audit. Raw-deletion logic was removed from the downloader, and a regression test checks preservation of earlier raw attempts. The final vector audit supersedes the earlier ingestion audit without deleting its historical record.

## Draft pilot results

The exact study geometry covers 2,766.67 km² of Wellington and Dufferin within the configured rectangle. The 100 m grid represents 2,766.36 km² using cell centres. The difference is boundary discretization, and exported candidate polygons are clipped to the exact study geometry.

| Result under the saved trial rules | Wind | Solar |
| --- | ---: | ---: |
| Provisional candidates | 92 search areas | 57 connected patches |
| Qualifying area within grouped candidates | 35,692.09 ha | 1,938.74 ha |
| Above-threshold cells before minimum-size/grouping tests | 36,715 ha | 5,143 ha |

Wind search areas may contain separated pieces; unsuitable holes and gaps are preserved. The 2,272 separated trial positions across these alternatives are not a combined turbine layout or a capacity estimate. Solar patches use edge-connected cells. Neither technology has a calculated energy yield or MW potential.

Wind above-threshold area changes from 69,881 ha at a 300 m building proxy buffer to 36,715 ha at 550 m and 18,396 ha at 750 m. These are sensitivity assumptions, not a determination of required setbacks. Historical prime-agriculture exclusions strongly affect the solar result. The report also compares score thresholds, water buffers and alternate weights.

## Verification performed

- **26 automated tests passed** with the existing mapping Python environment. These cover source count/ID and cache-integrity failures, preservation of earlier raw downloads, south-up raster reprojection, nodata, slope units, small excluded crop pixels, exclusion precedence, missing data, separate wind/solar agricultural treatment, connected patches, turbine spacing and exact study-boundary clipping.
- **All 149 exported candidates passed the run's grid checks:** no selected cells were excluded, unknown or below the configured score threshold; all candidate geometries were valid.
- [Independent verification](../../outputs/archive/screening/2026-11-25-pilot-01/independent_verification.json) checked every exported polygon against eight vector constraint types, exact study boundaries, reported areas and provisional labels. It also checked the top ten representative locations per technology against the status rasters and every wind alternative's trial-position spacing.
- Reprojection through longitude/latitude produced only numerical boundary slivers: the largest aggregate constraint overlap was 0.088 m² for wind/buildings. The explicit tolerance is 1 m², or 0.01% of a single analysis cell. Minimum wind spacing was 600 m within numerical precision.
- The report was inspected in a browser and its figures were visually checked. Local report links resolve. It is a static offline report with embedded figures and no external scripts or browser API keys.
- **All 95 existing map files covered by the baseline remain byte-identical**, including the existing HTML, display inputs, assets and source files. HTML SHA-256: `b53832f53d54025959da043c559a008184f6357c4f3cc0ea6248cd48465a5a34`.

The run retains its configuration, source/preparation manifests, software versions, execution-time code hashes and output fingerprints. The acquisition downloader was subsequently hardened to preserve all earlier raw attempts; its execution-time hash in the run is retained as historical evidence. The analysis and report code did not change after this final run.

## Limits and next work

All candidates remain provisional. Current official-plan agricultural designations, a complete and classified wind receptor inventory, ecological/flood/aviation constraints, land rights and engagement, and electrical suitability/capacity need further investigation. A nearby mapped line or station does not demonstrate a connection opportunity. A 100 m calculation grid does not improve the roughly 10 km solar source resolution.

The download coverage supports this regional pilot, not a complete Ontario-wide screening run. The [Data Gaps](<Data Gaps.md>) document identifies the outstanding information and public references. Windows launchers are provided but native Windows execution has not been verified. Affine and Shapely deprecation warnings were non-failing in the tested environment.
