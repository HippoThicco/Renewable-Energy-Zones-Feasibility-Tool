# Public-data screening matrix and pilot assumptions

Version: 2026-11-25. Scope: onshore wind and new ground-mounted solar. This is a research screening model, separate from the existing map. It does not establish approvals, land availability, grid connection capacity or LT2 eligibility.

The executable starting values are in [`pilot_rules.json`](../../data/screening/config/pilot_rules.json). The source downloads and their retrieval/validation records are separate from display snapshots. This document explains the rule choices; a run's reports identify which inputs were successfully applied.

## Meaning of the treatments

- **Exclude:** remove land for the specified physical scope or a confirmed applicable restriction.
- **Exclude\*:** deliberately avoid it in this conservative study scenario. This is not a statement that every such location is legally prohibited.
- **Score:** compare remaining land using a transparent 0–100 preference scale.
- **Flag:** retain the condition or unknown for review, separately from the numeric score.
- **Context:** retain information without adding a suitability reward or penalty.

An exclusion takes precedence over a score. A missing required layer is unknown, not an empty exclusion layer. No score can turn missing coverage into verified suitability. Outstanding site-level matters mean that every candidate produced by this pilot is **provisional**.

## Matrix for all 24 existing public layers

| Layer ID and layer | Wind | Ground-mounted solar | Rule and interpretation |
| --- | --- | --- | --- |
| `municipal` — Lower-/single-tier municipalities | Flag | Flag | Associate municipality and review project-specific support and current official-plan rules. Wind Concerns Ontario's dated wind-host list does not establish current consent; its absence does not mean willing. Do not transfer wind opposition to solar. |
| `agricultural_land_base` — Prime, candidate and specialty agriculture | Exclude confirmed specialty crop designation under LT2; flag prime/candidate areas | Exclude confirmed prime/specialty designation under LT2; flag candidate/uncertain areas | Current legal designation is a gap. For this pilot only, use the historic 2018 GGH classes as conservative exclusion proxies: specialty for wind, prime and specialty for solar. Keep current-designation status unknown everywhere. |
| `specialty_crops` — Greenbelt specialty crops | Exclude under the LT2 profile, subject to current designation | Same | Apply mapped specialty footprints as a conservative pilot proxy. Combine overlapping agricultural exclusions once. |
| `soil_cli` — Soil capability | Flag | Flag | Soil capability identifies agricultural sensitivity. A soil class is not an official prime-agricultural designation. It does not independently trigger the LT2 exclusion or a second agricultural score. |
| `crop_cover` — Crop and land cover | Score + flag | Score + flag | Prefer lower land-conversion requirements. Agriculture is not automatically disallowed; the separate designation rule applies. Open natural grassland and shrubland can have habitat value and are not cleared for development by a high score. |
| `wind` — Mean wind at 100 m | Score | Context | Long-term mean speed is a resource proxy, not a capacity factor, energy yield or site/turbine certification. |
| `solar` — Annual mean daily GHI | Context | Score | Regional solar resource proxy. Approximately 10 km native knowledge cannot be made 100 m accurate by resampling. No plant energy yield is calculated. |
| `hydro_lines` — Mapped power lines | Score + flag | Score + flag | Proximity proxy only. Line voltage, status, ownership, interconnection suitability and deliverability are unresolved. |
| `hydro_sites` — Mapped electrical stations | Score + flag | Score + flag | Use within the same grid-proximity factor as lines, not as an additional independent reward. A nearby station may be unsuitable or have no capacity. |
| `clean_generation` — Existing clean generation | Flag/context | Flag/context | Existing activity and potential land-use conflicts. A 1 km proximity flag is an illustrative review trigger only. Historical point records neither define plant footprints nor imply spare grid capacity. No proximity bonus. |
| `wind_turbines` — Existing turbines | Flag | Flag | Wind: layout, wakes and cumulative noise review. Solar: infrastructure conflict review. A 500 m proximity flag is an illustrative review trigger only. No blanket exclusion around points and no use of IEC class as site certification. |
| `protected` — Protected/conserved areas | Exclude\* | Exclude\* | Avoid mapped footprints in the baseline. Actual restrictions depend on designation and component; the composite layer is not one universal legal ban. |
| `wetlands` — Wetlands | Exclude\* + flag | Exclude\* + flag | Avoid mapped footprints. Significance, additional unmapped wetlands and surrounding assessment requirements remain for review. |
| `water` — Waterbodies | Exclude + flag | Exclude + flag | Water is outside the land-based project scope. An extra 30 m trial buffer is a conservative model assumption, not a universal regulatory setback. |
| `streams` — Watercourses | Exclude\* proxy + flag | Exclude\* proxy + flag | A 30 m trial buffer from the mapped line represents preliminary avoidance. The centreline is not a surveyed bank or channel edge. Crossing and component-specific requirements remain unresolved. |
| `ansi` — Natural/scientific interest areas | Flag | Flag | Distinguish earth/life science and confirmed/candidate status. Do not blanket-exclude every polygon from this layer alone. |
| `natural_heritage` — Natural heritage systems | Flag | Flag | Broad system polygons need plan-specific and feature-specific review. Actual prohibited footprints become exclusions only after verification. |
| `slope` — Terrain slope | Score; trial cutoff | Score; trial cutoff | Wind considers pads, foundations and access; solar considers array layout and grading. Use different provisional maximum slopes. These are study choices, not engineering certification. |
| `roads` — Road network | Score + flag | Score + flag | Access benefit, with an illustrative 15 m centreline avoidance strip. This is not a verified right-of-way. Wind also needs bridge, turning-radius and heavy-haul checks. |
| `built_up` — Built-up areas | Exclude\* | Exclude\* | Initial utility-scale greenfield scope avoids mapped built-up polygons. A separate brownfield/urban scenario could use different rules. |
| `buildings` — Building footprints | Exclude footprint and 550 m proxy buffer; flag | Exclude footprint; flag | Wind buffer treats all mapped buildings as potential sensitive receptors for the trial. It may be overly conservative for some buildings and incomplete where receptors are unmapped. It does not demonstrate noise compliance. Solar equipment-noise/receptor checks remain outstanding. |
| `airports` — Airports/aerodromes | Exclude\* mapped footprint + flag | Exclude\* mapped footprint + flag | Conservatively avoid the mapped airport polygon in this baseline. The source may include non-operational land. Review wind height/radar/navigation and solar glare/navigation separately; no universal surrounding exclusion radius. |
| `crown` — Crown policy areas | Flag | Flag | Join policy identifiers to the applicable public policy reports and verify tenure/permissions. Category names alone do not establish available land. No automatic numerical disadvantage. |
| `reserve` — First Nation reserve boundaries | Flag | Flag | Identify land authority and engagement context. No automatic exclusion or numerical penalty. Indigenous rights and potentially affected communities are not limited to reserve polygons. |

Basemap imagery and Ontario's display shading do not enter the analytical score.

## Trial numeric settings

These values are chosen to exercise the screening workflow and make its behaviour reviewable. They have **not** been calibrated against accepted project siting outcomes. They are neither IESO planning limits nor legal setbacks. Keep them versioned rather than tuning them silently until an attractive result appears.

| Factor | Wind starting value | Solar starting value | Meaning |
| --- | --- | --- | --- |
| Resource weight | 40% | 25% | Preference for stronger published resource. |
| Grid-proximity weight | 25% | 25% | One geographic access factor, not connection headroom. |
| Terrain weight | 15% | 25% | Preference for gentler terrain. |
| Road-access weight | 10% | 10% | Preliminary geographic access. |
| Land-cover weight | 10% | 15% | Preliminary land-conversion preference. |
| Resource score endpoints | 5.5 to 8.5 m/s | 2.8 to 4.0 kWh/m²/day | Linearly scale between 0 and 100, clamped outside the range. A low resource score alone is not a legal exclusion. |
| Terrain score | Full score at ≤2°, declining toward 20° | Full score at ≤2°, declining toward 10° | Above the maximum is removed in the trial scenario. Use the maximum source slope when aggregating to 100 m; terrain finer than the source remains unresolved. |
| Grid distance | Full score at ≤1 km, zero at ≥20 km | Same | Nearest mapped line or station; no claim that either is connectable. |
| Road distance | Full score at ≤250 m, zero at ≥5 km | Same | Keep the occupation strip separate from the access reward. |
| Candidate score threshold | 70/100 | 70/100 | Compare alternative cutoffs of 60 and 80. |
| Preliminary grouping/filter | Fixed 5 km metric windows with ≥100 ha total qualifying cells, then ≥5 illustrative spaced positions | ≥20 ha contiguous screening patch, four-neighbour connectivity | Area thresholds are trial filters, not proven plant size requirements. |
| Illustrative wind spacing | 600 m; minimum 5 feasible test positions | Not used | Geometry feasibility check only; no wake study or installed MW claim. |

For wind, the zone envelope, eligible pad positions and permanently disturbed land are different measures. The pilot groups potentially fragmented qualifying cells within fixed 5 km windows and tests greedy 100 m sampled positions separated by 600 m. The output polygon includes only qualifying cells, not the entire window or the excluded holes between them. It does not require one continuous 100 ha wind parcel. These windows are alternative screening groupings, not engineered farms or MW estimates. For solar, contiguous usable panel land is more directly relevant; the pilot uses four-neighbour connected cells. A grid patch is still not a parcel or final site layout.

The AAFC numeric class lookup is retained with the raster downloads. Scores use explicitly listed publisher codes only. Missing, cloud or unrecognized codes remain unknown rather than inheriting a favourable default. Water, urban/developed and wetland classes can corroborate physical avoidance, but neither crop class nor colour is substituted for current official-plan designation. The pilot uses modal crop class at 100 m **for the preference score only**, maximum source slope at 100 m, bilinear wind resampling and nearest-neighbour solar resampling.

Two auxiliary crop masks are derived directly from native classes and resampled with the maximum operation. `crop_physical_mask` retains any contributing source water, wetland/peatland, developed or greenhouse class as an exclusion, even if it is a minority inside the 100 m cell. `crop_unknown_mask` similarly preserves any contributing unknown/cloud/unlisted source class as unknown. Modal resampling therefore cannot erase these physical exclusions or missing-value flags. Separate full-resolution vector exclusions remain in use, and the original class raster is retained for closer inspection.

## Pilot and sensitivity checks

The pilot rectangle is WGS84 longitude/latitude `[-80.75, 43.70, -80.00, 44.30]`. The configured study mask intersects this rectangle with municipalities whose upper-tier name contains Wellington or Dufferin. It therefore covers portions of those counties, not their entire area. Nearby jurisdictions remain useful as a download halo. The configured projected grid is NAD83 / UTM zone 17N (`EPSG:26917`) at 100 m. This is a common calculation grid, not a claim that each source is accurate at 100 m. Sources and proximity calculations need a surrounding download halo so that features just outside the study edge are not lost.

The first comparisons vary candidate score thresholds (60/70/80), wind building proxies (300/550/750 m), water/stream proxies (0/30/60 m), and alternative factor weights. The sensitivity calculation reports qualifying-cell area, gained/lost area and Jaccard overlap with baseline selected cells. Candidate grouping/count/size is calculated for the baseline, not re-run for every sensitivity trial. A result that changes drastically with small assumptions needs closer review. The run report must say which comparisons actually completed. Sensitivity to the 100 m grid placement/resolution, fixed 5 km wind-window boundaries and greedy position ordering has not yet been validated; an apparent separation of neighbouring windows must not be interpreted as an independently feasible farm boundary.

Vector avoidance masks use any-intersection (`all_touched`) rasterization, so any 100 m cell touched by the selected footprint or buffered feature is removed. Effective avoidance is therefore more conservative than the exact distance alone at some cell edges. Candidate polygons are then clipped to the exact configured study boundary. `qualifying_area_ha` measures that clipped polygon; `selected_cell_area_ha` separately reports the sum of full selected grid-cell areas. Summary and sensitivity cell-area measures can therefore differ slightly from clipped candidate geometry area. Both remain screening measures, not surveyed developable hectares.

Check deliberately selected water, built-up, wetland, agricultural and open-land locations against raw source geometry. Check that excluded cells never become candidates, missing input cells do not gain a default score, distances use metres, weights sum to one, and boundary/halo handling is explicit. These are software/geographic consistency checks, not independent field validation.

## Policy basis and limitations

The agricultural profile follows the published LT2 restrictions distinguishing designated specialty crops, designated prime agricultural areas and project technology. Municipal confirmation and agricultural assessment matter; historic GGH map classes are only a pilot proxy. See the [public IESO municipal guide, June 2026](https://www.ieso.ca/-/media/Files/IESO/Document-Library/engage/long-term-rfp-community/Municipal-Guide-LT2-Post-Contract-June-2026.pdf) and the [October 2026 Window 2 draft, section 2.1(d)](https://www.ieso.ca/-/media/Files/IESO/Document-Library/long-term-rfp/energy/LT2-e-2-RFP-20261009-draft.pdf). The latter is a draft and is not represented as a finalized new procurement rule.

Ontario's 2026 natural heritage guidance distinguishes feature identification, significance, assessment, prohibitions and exceptions. Its process includes site investigation; a public GIS layer does not complete that process. See [the 2026 guide](https://www.ontario.ca/document/natural-heritage-assessment-renewable-energy-projects-third-edition-2026/renewable-energy) and [the May 2026 decision](https://ero.ontario.ca/notice/025-1146). The 30/550/15 m buffers above are scenario proxies and are not a reproduction of all rules in the regulation.

Wind aviation/radar and solar glare are different review matters. [Transport Canada TP1247](https://tc.canada.ca/en/aviation/publications/aviation-land-use-vicinity-aerodromes-tp-1247) supports that distinction. Crown land requires a separate authorization process, and reserve maps cannot determine consultation. See [Ontario Crown land guidance](https://www.ontario.ca/page/renewable-energy-crown-land) and [ATRIS's stated limitations](https://www.cirnac.gc.ca/eng/1100100014686/1706128627473).

See [Data Gaps](<../screening/Data Gaps.md>) for the evidence still needed. Downloaded policy references are indexed by [`references.json`](../../data/screening/manifests/references.json). They are local research references; copyright-restricted municipal schedules are not an open-data analytical layer or a redistribution permission.
