# Airport and turbine-height review — 27 November 2026

Airport footprints are excluded for both wind and ground-mounted solar under the user's adopted screening rule. The requested wind comparisons are **200 m, 250 m and 300 m**, measured from the ground to the highest blade tip. Published maps and completed clustering runs remain unchanged during this rule review.

**The public rules have been checked, but actual height fit around the pilot airports remains unresolved.** We have terrain and historical airport polygons, but no verified current airport-specific protected-airspace height surfaces for the eight records inside the pilot. This report does not declare those surrounding locations either cleared or universally prohibited.

## Interim screening decision — 10 km wind buffer

The user subsequently requested a practical adjustable buffer using the historical data and delegated the choice of distance. **Use a 10 km outward wind exclusion from each saved airport polygon**, including the footprint and the distance boundary, for all three blade-tip heights. The user then explicitly confirmed adopting this rule before moving to the next layer. It remains a study assumption, not an official prescribed or validated safe separation. The airport review is sufficiently specified to continue the layer-by-layer screening discussion; exact height assessment remains later work.

Include all saved airport types (airports, heliports, hospital heliports and seaplane bases), retaining unknown-status records. Include nearby airports outside the study boundary before buffering and clipping. Outside 10 km, a location passes this distance check only and retains an aviation-review flag; other exclusions and any verified aviation conflicts still apply. Missing local height surfaces alone should not automatically make every location outside the buffer uncertain. Solar retains the airport-footprint exclusion without this wind buffer.

The 10 km distance is a precautionary expansion of the former 6 km proxy, not a conversion of a notification threshold into law. No reviewed official source establishes a universal safe airport distance for these heights. Increasing the radius cannot repair a missing or relocated airport. The same buffer is used for 200/250/300 m because current evidence cannot support separate height-dependent distances.

The [local buffer sensitivity calculation](<../../outputs/archive/screening/2026-11-27-airport-buffer-review-01/Buffer Sensitivity.json>) compares the gross 3,960 km² study rectangle, counting overlapping buffers once:

| Buffer outward from mapped footprints | Gross study area inside buffers | Share of study rectangle |
| --- | --- | --- |
| 10 km — selected | approximately 1,926 km² | 48.6% |
| 20 km — comparison only | approximately 3,627 km² | 91.6% |
| 30 km — comparison only | 3,960 km² | 100% |

These are area-impact comparisons, not safety validation or the amount of otherwise buildable land lost. All other screening rules remain to be applied. The source hashes, projected geometry method and checks are saved with the calculation. One invalid North Bay source polygon lies outside these local calculations and remains unchanged; it requires geometry handling before a future province-wide buffer run.

Retain navigation, radar and military-airfield review beyond the study buffer. For example, DND publishes a 56 km military-airfield consultation zone, relevant to checking nearby Borden; this is not a blanket exclusion. [DND public guidance](https://www.canada.ca/en/air-force/services/wind-turbine-impact-assessment-for-industry.html)

This decision supersedes the planned use of a 6 km wind uncertainty proxy in the next reviewed screening run. It does not update any published map or completed run now.

## What determines whether a turbine fits?

At a specified location, compare the ground elevation plus turbine height against the lowest applicable binding height surface, using the same vertical reference. A negative margin means that height scenario exceeds that restriction. A positive margin only passes the checked surface; it does not clear all aviation issues. Near-boundary cases need the accuracy of the source data and a survey considered. Final design must assess the rotor envelope, cranes, instrument procedures and navigation effects too.

Federal airport zoning applies to specifically described off-airport land. Airport property is controlled separately. An airport polygon does not provide those height limits, and a missing federal zoning record does not establish an absence of operational or local restrictions. [Transport Canada airport zoning](https://tc.canada.ca/en/aviation/operating-airports-aerodromes/airport-zoning-regulations) · [TP 1247](https://tc.canada.ca/en/aviation/publications/aviation-land-use-vicinity-aerodromes-tp-1247)

## The three height scenarios

| Blade-tip height | Basic TC notification threshold exceeded? | CAR height-above-150-m obstacle trigger? | Actual fit outside pilot airport footprints |
| --- | --- | --- | --- |
| 200 m | Yes | Yes | Unresolved — applicable height surfaces missing |
| 250 m | Yes | Yes | Unresolved — applicable height surfaces missing |
| 300 m | Yes | Yes | Unresolved — applicable height surfaces missing |

TC's current notification guidance uses more than **60 m above ground**, measured to the vertical blade tip. Near aerodromes, its notification surface varies by facility type and runway/FATO distance. Notification is not a no-build rule. [AC 601-007, section 4.8](https://tc.canada.ca/en/aviation/reference-centre/advisory-circulars/advisory-circular-ac-no-601-007)

CAR 601.23 separately defines obstacle triggers, including more than **150 m above ground**. Being an obstacle brings aviation requirements; it does not alone mean construction is prohibited. [CAR 601.23](https://laws-lois.justice.gc.ca/eng/regulations/SOR-96-433/section-601.23.html)

The existing map's 6 km wind review mask is a study proxy around airport polygons. It is not a legal height surface. A 15 km reference in TP 1247 concerns wind assessment around a VOR navigation facility, not a universal airport exclusion. Neither distance is proof of safety outside it.

NAV CANADA checks navigation-system effects. Its assessment does not replace other approvals and is not a construction permit. No proposal was submitted and no authority was contacted during this research. [NAV CANADA Land Use Program](https://www.navcanada.ca/en/aeronautical-information/land-use-program.aspx)

## A numerical example, not a pilot-site result

Waterloo's airport-specific regulation places its ordinary outer surface at 356.5 m in CGVD28 (1978 adjustment): airport reference elevation 311.5 m plus 45 m. At a **hypothetical off-airport point inside that surface with ground at 311.5 m in the same datum**, the available height is 45 m:

| Turbine height | Tip elevation | Margin below that outer surface |
| --- | --- | --- |
| 200 m | 511.5 m | −155 m: exceeds |
| 250 m | 561.5 m | −205 m: exceeds |
| 300 m | 611.5 m | −255 m: exceeds |

This illustrates why total elevation matters. It is not a claim about an actual pilot location or every airport. The regulation has a high-ground exception and additional approach/transitional surfaces. Its 45 m offset is not a province-wide height allowance. [Waterloo airport zoning regulation, section 1(2), section 3 and Schedule Part 3](https://laws.justice.gc.ca/eng/regulations/SOR-2006-78/FullText.html)

## What our local data can establish

The [saved inventory audit](<../../outputs/archive/screening/2026-11-27-airport-review-01/Airport Inventory.json>) examined all 403 saved provincial airport polygons. Eight intersect the Wellington–Dufferin study rectangle, and 49 are within 30 km of its edge. The 30 km search extent is an inventory convenience, not a regulatory influence limit or completeness guarantee.

| Saved name | Identifier | Finding |
| --- | --- | --- |
| Orangeville / Murray Wesley Kot Field | CPV2 | Current status and height surfaces unverified |
| Arthur / Walter's Field | CPC3 | Current York Soaring operator activity; height surfaces unverified |
| Orton / Smith Field | CPS7 | Current status and height surfaces unverified |
| Fergus / Juergensen Field | CPG7 | Current status and height surfaces unverified |
| Mansfield | CPV4 | Current status and height surfaces unverified |
| Shelburne / Fisher Field | CNN3 | Current status and height surfaces unverified |
| Mount Forest / Louise Marshall Hospital | CPA2 | Current footprint and height surfaces unverified |
| Fergus / Groves Memorial Community Hospital | CPB2 | Reconcile historical polygon with the replacement hospital's helipad |

The source's effective-date fields are March 2012, although downloaded in November 2026. All 403 status fields are `Unknown`. Pilot location-accuracy attributes state within 100 m. The airport elevation field has no verified units or vertical reference in the saved metadata, so it is not used in height calculations. These polygons are not verified runway or obstacle-surface geometry. [Public Ontario airport source](https://data.ontario.ca/en/dataset/official-airports)

York Soaring's [operator page](https://yorksoaring.com/operations/) supplies evidence of runway operations, not permissible turbine heights. Groves Hospital Foundation's [2020/21 report](https://www.grovesfoundation.com/REST/module-files/859/original/Annual%20Report%202020-2021.pdf) records a new onsite helipad opening in December 2020. The 2012 polygon needs reconciliation; this does not establish whether the old pad formally closed. An expired CFS or informal runway length must not be used as a current legal surface.

Terrain is available at all 3,960 original parent-cell centres. The MRDEM publisher specifies metres in CGVD2013, verified in sections 6.2–6.2.1. That must be reconciled with each restriction's vertical reference; it cannot be silently mixed with CGVD28. Thirty-metre terrain and centre coverage do not provide surveyed turbine-base elevations. [NRCan specification](https://download-telecharger.services.geo.ca/pub/elevation/dem_mne/MRDEM_MNEMR/CanElevation-MRDEM-Product-Specifications.pdf)

## Application in the next reviewed run

1. Apply the airport-footprint exclusion to both technologies and the selected 10 km outward study exclusion to wind. Record historical-geometry limitations, handle source geometry issues, and include relevant airports beyond the study edge before clipping.
2. Retain aviation-review flags outside the wind buffer without treating routine notification alone as a province-wide uncertainty mask. Actual known conflicts still take precedence. Continue the remaining screening-rule review independently of obtaining exact height surfaces.
3. For later refinement, obtain current runway/FATO locations, applicable height surfaces and their reference elevations/datums. Keep navigation, radar and instrument-procedure checks separate.
4. When those inputs are available, evaluate each selected turbine height against local terrain and applicable surfaces. Preserve the source, surface, tip elevation and height margin for every calculated result; do not silently replace the study buffer without documenting the revised rule.
5. For solar outside airports, assess its actual equipment height and glare separately; do not inherit wind heights or the wind proxy radius.

The [machine-readable research record](../../data/screening/config/airport_height_review_2026-11-27.json) retains the requested scenarios, sources and unresolved inputs. No exact permitted-height map or cleared turbine-location result has been generated.

Reproduce the saved-source inventory with the project's mapping environment and a new output path:

```sh
python tools/screening/audit_airport_inventory.py --output outputs/screening/new-airport-review/Airport-Inventory.json
```
