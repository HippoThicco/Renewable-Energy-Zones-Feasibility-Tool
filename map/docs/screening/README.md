# Public-data siting and historical pilot

The current Ontario-wide siting results are available in the Ontario REZ Screening Map as separate wind and solar overlays. The analysis uses public datasets only and keeps its source, prepared and saved-run evidence separate from the viewer's display inputs. The earlier scored pilot and ten-location review remain historical **provisional candidate search areas**, not approved or confirmed viable sites.

The pilot covers parts of Wellington and Dufferin inside longitude −80.75 to −80.00 and latitude 43.70 to 44.30. The exact study area intersects the rectangle with the public land municipal polygons for these two upper tiers. Surrounding data are retained for distance and buffer calculations.

## Current Ontario-wide siting matrix — no scores

The current task is an unranked land screen for onshore wind and ground-mounted solar. Municipal no-go areas, dense development and applicable siting restrictions govern the result. Lack of roads, grid proximity, generation potential and cost do not reject land. General Ontario siting and optional LT2 procurement conditions are kept separate.

- [Readable siting matrix](<../../outputs/archive/screening/2026-11-25-siting-matrix/Ontario Siting Matrix.html>) or [editable Markdown](<Screening Matrix.md>): all 24 layers and the source-linked agriculture/approval findings.
- [Ontario Siting Results guide](<Ontario Siting Results.md>): regional interpretation, coverage and reproducibility. The [completed regional report](<../../outputs/screening/2026-11-25-ontario-siting-02/Ontario Siting Results.html>) contains **1,329,774 preliminary wind cells and 1,811,266 preliminary solar cells** with no mapped regional conflict; full raster and native display checks passed. Cell counts are not viable-project counts. The [active-run pointer](../../data/screening/config/current_siting_run.json) identifies the map's currently embedded result.
- [Regional evidence review](<Regional Screening Evidence Review.md>): current official sources, local mapped triggers and project checks still required for preliminary potential locations.
- [Current rules specification](../../data/screening/config/siting_matrix.json): preliminary regional inventory gates, with scoring/ranking disabled. Completed runs snapshot the applied matrix and record execution separately. It is not connected to the old scored pilot engine.
- [Ontario-wide data gaps](<Data Gaps.md>): province coverage, current designations, municipal positions and required siting evidence.
- [Source manifests](../../data/screening/manifests/): retained public inputs and integrity evidence.

The preliminary regional method uses red for physical/study exclusions, amber for missing required regional inputs or local review triggers, and green for **no mapped regional conflict**. Green starts detailed investigation; it is not legal clearance. Current designation, receptors, field conditions, land rights and aviation remain explicit project due diligence. Directly listed unwilling municipalities are excluded for wind under the user's adopted study policy. No listing is not support, and the wind list does not decide solar. Dense built-up and actual road intersections cannot become potential because detailed building records are absent. Ordinary crop/forest/Crown context is retained without a blanket amber rule.

Use the map's top **Siting** selector to switch Wind, Solar or Off. There are 24 public context overlays plus two results. The historical [first provincial run](<../../outputs/archive/screening/2026-11-25-ontario-siting-01/Ontario Siting Results.html>) remains unchanged with 319,808 excluded, 15,526,985 uncertain and zero potential cells per technology under its earlier method. The old **Run Screening Pilot** launchers, scored outputs and review pack remain preserved.

To regenerate the static matrix document after editing its narrative or specification, run `python -B tools/screening/render_siting_matrix.py`. This updates the 24-layer table from the specification and writes a script-free HTML document. It does not perform a geographic analysis.

## Historical scored pilot and review material

- [Scored Pilot Matrix 2026-11-25](<../archive/Scored Pilot Matrix 2026-11-25.md>) and [historical gap register](<../archive/Pilot Data Gaps 2026-11-25.md>) preserve the earlier methodology.
- [Completed scored pilot report](<../../outputs/archive/screening/2026-11-25-pilot-01/Pilot Screening Report.html>): 92 wind search areas and 57 solar patches under the former scoring/grouping rules.
- [Ten-location review pack](<../../outputs/archive/screening/2026-11-25-ten-location-review/Ten Location Review.html>): examples selected from that scored run, with saved figures and notes. This is not the revised eligibility review set.
- [Historical executable rules](../../data/screening/config/pilot_rules.json) and [validation record](Validation.md): reproducibility and checks for the old pilot.

## Re-run the historical pilot locally

The review pack is separate from the original map and immutable pilot run. Its selection intentionally spans strong, middle and borderline candidates rather than the ten highest scores. Decisions and notes stay in browser storage where supported; **Download review notes** provides a portable JSON record and **Load saved notes** resumes it. A decision never changes the source results. Browser storage is separated by pack and source-run hash; unreadable prior notes are preserved rather than overwritten. Satellite/street backgrounds require internet; saved figures, boundaries and metrics are local. All ten selected features retain their original geometry and metrics, and the source/figure fingerprints are recorded in `review_data.json` and `review_pack_build.json`.

`tools/screening/review_pack_data.py` generates the review selection and figures; `tools/screening/build_review_pack.py` builds the separate interface from those saved inputs. Notes logic is checked with `node tests/test_review_notes.cjs`. Static figures and data/link integrity were checked. The in-app browser blocks local `file://` previews, so actual browser rendering and download behaviour remain unverified for this review interface. No preview restriction was bypassed.

Use **Run Screening Pilot.command** on Mac or **Run Screening Pilot.bat** on Windows from the project root. This prepares saved local inputs and writes a new, timestamped run folder. No network requests, package installations or map rebuilds occur during these ordinary runs. The Windows entry point is supplied; native Windows execution has not been verified.

The configured Python needs the packages in `requirements-screening.txt`. Select an existing environment through `MAP_PYTHON`, a project-local `.venv`, or the standard project interpreter discovery. A one-time installation into a chosen environment can use:

```sh
python -m pip install -r requirements-screening.txt
```

Individual commands from the project root:

```sh
python -B tools/screening/prepare.py
python -B tools/screening/run_pilot.py
python -B -m unittest discover -s tests -p 'test_screening*.py'
```

`prepare.py` creates new analysis copies under `data/screening/prepared/`. If the rules change, run preparation again before the analysis so the manifest records the exact configuration. `run_pilot.py --output <new-directory>` can specify a separate run destination. Existing populated run directories are not overwritten. Each run hashes its configuration, preparation manifest and code, and verifies the viewer against its recorded active protection baseline. The original baseline remains separately preserved as historical evidence.

## Source and output ownership

- `data/screening/raw/2026-11-25/`: original downloads, native raster windows, raw service responses, metadata and public reference documents. Preserve these source records. Derived slope is explicitly labelled, and its source elevation is retained separately.
- `data/screening/manifests/`: download, coverage, licence, date and integrity records. A complete HTTP response does not establish complete real-world coverage or current legal designations.
- `data/screening/config/`: editable research assumptions, independent of the viewer catalogue.
- `data/screening/prepared/wellington_dufferin/`: generated GeoPackages and GeoTIFFs, clipped/projected from the raw data. These can be rebuilt from the saved inputs.
- `data/screening/prepared/ontario_siting/`: the new 250 metre provincial grid, public cover evidence and vector intersection masks. This is separate from the historical 100 metre pilot.
- `outputs/screening/<run>/`: saved run evidence. Historical `*_score.tif` files are diagnostic scores **before exclusions**, with grouped provisional `*_candidates.geojson` after exclusion/score tests. New Ontario siting runs contain technology-specific status/reason/profile rasters, with no score or candidate ranking.

The authorized viewer revision adds two computed result overlays to the existing public source layers. Historical pilot/review outputs, original acquisitions and the original protection baseline remain preserved; the active map-protection baseline is tracked separately for future runs. The static pilot report and siting matrix contain no API keys or external scripts; the separate historical interactive review pack reuses the viewer basemap configuration. Publicly accessible municipal PDFs retained for local review may have reproduction restrictions; the reference manifest records this, and they are not silently promoted to open-licensed analytical datasets.

## Historical model interpretation

The common grid is 100 m in NAD83 / UTM zone 17N. It does not increase the accuracy of the sources: wind is nominally 250 m, solar roughly 10 km, crop and elevation roughly 30 m. Boundary cells and narrow exclusions need finer site-level investigation.

Continuous wind is bilinearly resampled; solar uses nearest original values; slope uses maximum source slope within the analysis cell. Crop preference uses the modal class, while separate maximum-resampled physical/unknown masks preserve any source pixel identified as water, wetland, occupied cover or unknown. Vector exclusions mark every grid cell touched by the buffered geometry; this deliberately overstates narrow exclusions at coarse resolution. All original source geometry is retained. Geometry repairs occur only in prepared copies and are counted.

Solar candidates require edge-connected qualifying cells and at least the configured area. Wind uses fixed 5 km search windows, sums qualifying cells even when fragmented, and tests a configured number of separated trial positions. The wind geometry retains unsuitable holes and gaps; the entire window is not assumed buildable. Each window is an alternative, and positions from adjacent windows are not a combined wind-farm layout. No MW potential, wake losses, yield, cost or electrical headroom is inferred.

Every candidate remains provisional because current official-plan designations, complete receptor inventories, species/habitat work, rights/engagement and connection studies are unresolved. Empty layers, missing coverage, and confirmed exclusions remain distinct. Sensitivities test score thresholds, water/building proxy buffers, and alternate weights; they do not validate regulatory acceptability or optimize project design.

## Refreshing public sources

Refresh intentionally and keep different dated acquisitions separate. The acquisition scripts have their own `--help` describing supported selection/cache options:

```sh
python -B tools/screening/download_vectors.py --help
python -B tools/screening/download_rasters.py --help
```

A refresh requires internet access to the public publisher services. The vector downloader verifies requested object IDs against source counts and returned IDs, retains raw request parameters and checks service-query coverage. The raster downloader retains original archives/native windows and checks numerical values, units, source transforms and nodata. Detailed terrain and some vectors are regional extracts, so a different pilot or province-wide run requires extending their coverage first.
