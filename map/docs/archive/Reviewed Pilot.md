# Reviewed Wellington–Dufferin test

Date: 27 November 2026. This is a separate research run using public data. It does not replace the Ontario map, active pointers, saved drawings or earlier prototypes.

## Open and review

Open **Open Reviewed REZ Test** from the project root, or [the test map](<../../outputs/archive/clustering/2026-11-27-wellington-dufferin-reviewed-02/REZ Screened Clustering.html>). Switch between Wind and Solar. Start at Screening, then Geographic groups, then Feature groups. Click a fragment to inspect its area and attributes. Read [Screening Review](<../../outputs/archive/screening/2026-11-27-wellington-dufferin-reviewed-02/Screening Review.html>) for source-backed examples, rule reasons and old/new comparison.

The wind and solar folders contain Candidate Locations.csv, Parent Screening Audit.csv, Location Clusters.csv and Cluster Summary.csv. The location table keeps review-flag keys and labels as context. Those flags are not fitted similarity features or suitability scores.

## The five steps

1. **Apply the agreed rules.** Known exclusions take precedence over missing-data and later-review flags. Municipal unwillingness excludes wind only. Dense built-up areas exclude both technologies. Ordinary roads, isolated buildings, unclear Crown policy, missing cover/soils and slopes remain nonblocking. The 550 m building barrier is absent. The separate agricultural/soil rules and the temporary mixed-soil exception are preserved.
2. **Check usable public geometry.** Public source records, licence references and hashes are retained. Native road-class events identify 202 major-highway segments without assuming their width. Three CanVec station-site polygons add historical mapped occupation evidence. Highway/line corridor widths, turbine foundations and generation equipment polygons remain incomplete. No invented buffers or whole-property exclusions substitute for them.
3. **Screen wind and solar separately.** The original 60 × 66 km study rectangle is divided into a 20 m processing grid. Every cell touched by a mapped exclusion polygon is conservatively excluded. Native 30 m land cover is sampled at cell centres; it gains no new detail. The 10 km wind airport buffer is applied before clipping, including nearby airports outside the rectangle. Red means study-excluded; amber identifies unresolved geometry; green passes the mapped study rules. Source dates and legal/ownership limits remain material.
4. **Check the results.** Compare the old and new statuses at identical cell centres. Inspect municipal, built-up, soil, agricultural and isolated-building examples. Independently reconstruct all grid rules from inputs and verify that reason bits match statuses. Exclusion reasons overlap, so their individual areas must not be added together.
5. **Create locations, then cluster.** Remove excluded and unresolved cells first. Split each original 1 km parent into its four-connected retained fragments, preserving holes. Recompute attributes and means using retained pixels only. First form 10 illustrative coordinate groups; then perform area-weighted Ward merging within each geographic group and connected retained patch. Feature families are normalized to comparable influence. Groups describe similarity, not merit. No hull fills excluded land, and diagonal contact alone does not connect patches.

The feature stage uses technology-specific resource context, terrain, land cover, categorical soil and grid geography. Distance to a line is not hosting capacity. No access cost, yield threshold, suitability score, economic ranking or interconnection approval is calculated. The chosen group count is an experiment; the saved sensitivity results compare 5, 10 and 15 geographic groups.

## Interpretation

The run retains **41.86 km² for wind** and **195.6776 km² for solar**, compared with 0 and 114.8476 km² in the old screen sampled on the same grid. Much of the uncertainty reduction follows the newly agreed nonblocking rules; it is not evidence that all missing public geometry has been solved.

Green includes small fragments. No minimum project size or turbine layout has been imposed. A retained fragment is not automatically a usable wind farm or solar project. The full rectangle includes portions of neighbouring municipalities; it is the original pilot extent, not exact county boundaries. Areas are processing-grid estimates, with conservative polygon-edge overhang.

Unresolved point/line cells are indicators, not measurements of the true footprint or corridor. Unknown widths and unmapped infrastructure may extend into green land. CanVec station-site polygons date from 1989–1990 and do not verify present equipment. Local built-up polygons also have older observations. Detailed development, environmental, aviation, ownership and connection review remains necessary.

## Rebuild in a new folder

Use the project dependencies described in requirements-clustering.txt. Run from this project root. Supply new output names; existing runs are intentionally not overwritten. All normal inputs are now local and public.

```sh
python -B -m tools.screening.acquire_reviewed_infrastructure
python -B tools/screening/run_reviewed_pilot.py --output outputs/screening/NEW-REVIEWED-RUN
python -B tools/screening/verify_reviewed_pilot.py --run outputs/screening/NEW-REVIEWED-RUN
python -B tools/screening/build_reviewed_pilot_report.py --run outputs/screening/NEW-REVIEWED-RUN --cluster-output outputs/clustering/NEW-REVIEWED-RUN
python -B tools/clustering/run_screened_prototype.py --output outputs/clustering/NEW-REVIEWED-RUN --screening-run outputs/screening/NEW-REVIEWED-RUN
```

Do not use `--set-current` for separate experiments. The reviewed-01 screening output is a retained preliminary calculation with an overly strong station label; reviewed-02 corrects the wording and preserves the same numerical results. Only reviewed-02 is the linked reviewed test.

The screening run contains frozen decisions, reason catalog, input hashes, evidence geometry, statuses and reason rasters. The clustering run snapshots its code, validates original-map protection and independently audits the fragments, attributes, adjacency and merge history. Browser/Windows validation is recorded separately from numerical verification; do not infer native Windows execution from static checks.
