# REZ location table and clustering prototype

## Huntsville 100 km² test — 27 November 2026

The [latest Huntsville comparison](<../../outputs/archive/clustering/2026-11-27-huntsville-100km2-02/REZ Screened Clustering.html>) uses the same **10 km × 10 km** square near Town Hall and `HV` location IDs. At the user's direction, it removes the blanket airport safeguard, retains airport grounds, and excludes mapped building footprints and all physical road crossings. Other exclusions remain and there is no minimum-area removal. Both technologies retain 9.7308 km². The 20 m road/building cell representation has explicit boundary limitations. Existing Ontario, Wellington–Dufferin and initial Huntsville outputs are preserved. See the [Huntsville guide](<../archive/Huntsville Test.md>) and [latest review](<../../outputs/archive/screening/2026-11-27-huntsville-100km2-02/Screening Review.html>).

## Reviewed pilot with separate screening input — 27 November 2026

The completed rule review is now applied in a separate [Wellington–Dufferin test](<../../outputs/archive/clustering/2026-11-27-wellington-dufferin-reviewed-02/REZ Screened Clustering.html>). Its [screening review](<../../outputs/archive/screening/2026-11-27-wellington-dufferin-reviewed-02/Screening Review.html>) contains the five-step methodology, old/new area comparison, representative source checks, Crown policy audit and public infrastructure limitations. See [Reviewed Pilot](<../archive/Reviewed Pilot.md>) for reproducible commands and interpretation. This run retains 41.86 km² of wind and 195.6776 km² of solar screening area; it does not replace either the current Ontario map or the earlier prototypes below.

Equipment and corridor rules are implemented for usable geometry, with missing footprints explicitly recorded. Three historical station-site polygons are excluded under the mapped-site proxy; unmeasured road/transmission routes and equipment points have localized uncertainty indicators. Their unknown wider footprints remain unverified. No point buffer or guessed corridor width is used. Source age and processing resolution are kept distinct from current site accuracy.

## Future offshore context — recorded 27 November 2026

Water is a physical observation, while exclusion is technology-specific. The user confirmed water exclusion for the current onshore wind and ground-mounted solar scope, with the option to revisit that parameter. Offshore wind is **disabled and not assessed**, with named water evidence retained for later research.

The [public waterbody catalogue](../../data/clustering/offshore_waterbody_catalog.json) identifies 36 native source polygons for Lake Ontario (11), Lake Huron (10), and Georgian Bay (15), preserving names, name IDs, OGF IDs, waterbody type, permanence, accuracy and source-geometry references. These are research-interest records, not developable areas. They have no assigned MW or jurisdiction clearance. The saved full Ontario hydrography archive is distinct from the small pilot's clipped water inventory.

The [all-location context table](<../../outputs/archive/clustering/2026-11-27-offshore-context-01/Location Water Context.csv>) joins to all 3,960 original rows by `cell_id`, including 2,357 rows with some mapped water. It preserves water names/types/fractions and reserves unknown bathymetry, shore distance and water-jurisdiction fields. The inland pilot does not sample the requested Great Lakes areas; their source catalogue is retained separately. No source layer absence is interpreted as dry land or legal clearance.

[Technology scope context](../../data/clustering/technology_scope_context.json) separates water observations, onshore exclusions, future offshore interest, missing inputs and dated policy evidence. The public IESO Toronto response from July 2025 reports a provincial offshore moratorium; a new policy review is required before any future offshore analysis. The current land/cartographic analytical boundary excludes Great Lakes interiors, so it must not silently clip a future offshore study. A verified water-jurisdiction extent is still needed.

The context is not a fitted feature or a screening override. Existing reviewed maps, models and run folders are preserved. Future `run_screened_prototype.py` runs export the companion under `future_context/`. Export it independently with:

```sh
python tools/clustering/build_offshore_context.py --output outputs/clustering/new-offshore-context
```

The completed [layer-rule review](../../data/screening/config/rule_review_2026-11-27.json) records the accepted screening decisions separately from published results. All 24 named context layers are covered by these decisions or the previously agreed deferred-resource scope. These are adjustable study rules, with source data retained; they are not claims of universal legal prohibitions. No surrounding buffer is added unless a rule explicitly specifies one, as in the interim wind-airport rule below.

- Mapped wetlands, protected/conserved areas, ANSI, entire natural heritage systems (including connecting land) and specialty crop areas are excluded for both wind and solar. The specialty-crop decision does not exclude all farms or vineyards.
- Mapped forest and woodland footprints are excluded for both technologies under a conservative clearing-avoidance study rule. Open land outside those footprints is assessed separately; an entire property is not excluded simply because it contains woodland. Other land-cover categories are not changed by this decision.
- Prime and candidate agricultural areas (the source's separate `Prime Agricultural Area` and `Candidate Area` categories) pass the agricultural-area rule for wind with later designation, agricultural-impact, municipal-support and approval review, and are excluded for solar. Candidate status remains distinct from a confirmed prime designation. These decisions do not activate an LT2 procurement profile.
- CLI soil Classes 1–3 are excluded for both technologies, subject to the temporary mixed-polygon exception below; Classes 4–7 pass the soil check only. The Classes 1–3 exclusion otherwise applies even where the prime/candidate-area rule allows wind. Classes 4–7 do not override solar's prime/candidate-area exclusions or any other exclusion. Organic `O` is context-only; genuinely missing/unclassified ratings are potentially feasible with later review. Neither is assigned an invented numeric class. Preserve original component classes/proportions, water and other known excluded evidence; do not average classes.
- Mapped watercourse lines do not block either technology at this screening stage; actual channels/banks, crossings, layout and applicable setbacks/approvals remain later review flags. This does not override other exclusions, including the separately reviewed waterbody-footprint rule.
- Airport footprints are excluded for both technologies. Under the user's delegated choice of an interim distance, wind also receives an adjustable **10 km outward exclusion from every saved airport polygon**, applying equally to **200 m, 250 m and 300 m blade-tip heights**. Outside it, locations pass this distance check only with later aviation review; all other exclusions and known aviation conflicts still apply. Solar does not inherit this buffer. The [airport height review](<../screening/Airport Height Review.md>) documents why this is a study assumption rather than a verified safe distance. Current height surfaces remain missing, and the 2012 airport polygons have unknown operating status. The future reviewed run will replace the saved 6 km wind uncertainty proxy with this rule.

- Crown policy permits the relevant development: potentially feasible for both wind and solar, with later land-access and approval review. A verified prohibition applicable to the land and technology excludes it. Missing or unclear policy also remains potentially feasible for both, with a later policy-review flag instead of an uncertainty barrier. This includes missing primary records, absent commercial-power rows, Maybe/ambiguous rows and unresolved overlays; none overrides a separately verified applicable prohibition or another layer's exclusion. Policy polygons do not establish Crown ownership, and generic or hydro-specific permission labels do not establish wind/solar permission. Actual policy, tenure, authority, conditions and engagement still need review. This decision does not change the separate reserve-land rule.

- Mapped First Nation reserve footprints are excluded for both wind and solar under the user's adjustable study rule, with no added surrounding buffer. This is not a claim of universal legal prohibition, does not extend the exclusion to other Indigenous lands or rights areas, and does not imply that land outside the boundaries is free of Indigenous rights or engagement requirements. Crown-policy allowances do not override this exclusion.

- Ordinary farm, local and rural roads do not exclude candidate land for either technology or automatically divide candidate clusters; lack of road access also does not exclude or score a location. Road layout, rights, access construction/costs and applicable setbacks remain later review. Major highway occupied corridors are excluded, without excluding the surrounding farm or property. The initial source interpretation uses ORN `Freeway` and `Expressway / Highway` classes, with associated ramps verified separately; it does not treat every arterial, collector or MTO-administered road as a major highway. The native class table must be joined by road-element ID and its measure intervals. These are centreline records, so exact highway widths/rights-of-way remain unverified and no extra buffer is adopted. This rule supersedes the current blanket exclusion of every 250 m cell touched by any physical road, including inherited ordinary-road-only proxies; other exclusions remain intact. Land purchase is not treated as permission to close or relocate a public road. [Public ORN definitions](https://www.publicdocs.mnr.gov.on.ca/mirb/ORN%20Road%20Net%20Element%20-%20Data%20Description.pdf)

- Confirmed land occupied by existing generation-plant equipment is excluded for both wind and solar. Nearby land remains potentially feasible under this layer, subject to other exclusions and later project review. No surrounding buffer, whole-property exclusion or proximity score is added. Historical generation points do not establish current equipment status or occupied area; obtain verified public footprint evidence before drawing these exclusions rather than inventing circles or treating entire 250 m cells as occupied. The separate existing-wind-turbine rule is recorded below.

- Confirmed existing turbine and associated equipment footprints are excluded for both wind and solar. Surrounding farmland and unoccupied land between turbines remain potentially feasible under this layer, with later layout, noise, safety, permissions and footprint review. No additional buffer or whole-farm/wind-farm exclusion is adopted. The point inventory does not establish occupied footprints or clearances: verify public footprint evidence before drawing exclusions, without converting points into entire excluded 250 m cells. IEC classes do not establish spacing, and wake losses, generation yield and layout optimization do not gate this location screen.

- Confirmed land occupied by station and substation equipment is excluded for both wind and solar. Surrounding land remains potentially feasible under this layer, with later layout, safety-clearance, footprint and permission review. No additional buffer, whole-property exclusion or distance score is adopted. Station points do not establish occupied footprints; verify public geometry before drawing exclusions rather than inflating points into entire 250 m cells. Station distance, connection capacity and connection costs do not gate this location screen, and proximity does not imply available capacity. The separate power-line corridor rule follows.

- Confirmed tower/pole equipment footprints **and the wider confirmed transmission corridor** are excluded for both wind and solar under the user's study rule. Land outside the corridor remains potentially feasible under this layer, with later boundary, clearance and permission review; no extra buffer or whole-adjacent-property exclusion is adopted. The user's explicit statement that the wider corridor is not feasible is recorded along with the equipment exclusion. Public line routes do not establish corridor widths or equipment footprints, so exact exclusion geometry remains unresolved until verified public boundaries are obtained; do not invent a width or treat an entire line-crossed 250 m cell as the corridor. Preserve line types, including submerged lines, without assuming every line has a verified onshore transmission corridor. Grid distance, capacity and connection cost remain deferred.

- Sloping land remains potentially feasible for both wind and solar under the slope layer, with later engineering review of foundations, ground conditions, grading, layout and access. No maximum-slope exclusion, slope score or historical 20°/10° trial cutoff is adopted. Missing slope evidence remains recorded for later review and does not create a slope-only screening barrier. This is not a finding of constructibility, and other exclusions retain precedence.

- Mapped grassland, shrubland and bare ground remain potentially feasible for both wind and solar under the crop/land-cover layer, with later habitat, ground-condition, occupancy and permission review. Soil Classes 1–3, the technology-specific agricultural rules, protected areas, wetlands and every other adopted exclusion retain precedence. These cover categories do not establish vacancy or land availability, and missing/unclassified cover must not be treated as bare ground. Other land-cover categories are unchanged.

- Organic-soil classification (`O`) has **no effect on feasibility for either wind or solar**. Retain the organic label as context; do not create an exclusion, uncertainty barrier or score from it, and do not relabel it as Class 4–7 or an agricultural Class 8. Other exclusions, including mapped wetlands and agricultural restrictions, remain in force. Organic components do not override excluded numeric components; mixed-component spatial handling remains to be resolved. This does not decide missing/unclassified ratings or water codes.

- Genuinely missing or unclassified soil ratings remain potentially feasible for both technologies, with a later soil-review flag. Retain the original unclassified/missing state and survey-coverage gap; do not assign Class 4–7 or claim a verified soil capability. This removes soil missingness alone as a screening barrier. The numeric soil rule, including its separately adopted mixed-polygon exception below, still applies; water (`W`), built-up evidence and all other exclusions retain precedence. Organic `O` keeps its separate context-only treatment; null secondary fields with zero component percentage are unused rather than missing evidence. Missing land-cover treatment is unchanged.

- Mixed numeric soil polygons containing positive shares of **both Classes 1–3 and Classes 4–7**, without separately mapped internal component locations, have **no screening effect for now for either technology**. Retain their classes, percentages and evidence of excluded soil as context for later refinement. This is an explicit temporary study exception: do not exclude or mark the whole polygon uncertain solely because of that mixture, average its classes, use only its dominant class, or invent the internal location of an eligible fraction. Polygons containing only excluded classes (including a Class 1/Class 2 mixture) remain excluded. Finer verified Class 1–3 geometry and all other adopted exclusions retain precedence. Other mixed compositions are not newly reclassified by this decision.

- Genuinely missing or unclassified land-cover areas remain potentially feasible for both wind and solar, with a later land-cover review flag. Keep their original missing/unclassified labels and coverage state rather than relabelling them as grassland, bare ground or vacant land. Other adopted exclusions take precedence; this does not waive missing evidence in unrelated layers. Processing/download failures must be reported and resolved, not silently converted into passing land.

The record also retains the accepted municipal, dense-development, isolated-building, wind-buffer and water decisions. **The review is applied in the separate reviewed pilot above; published provincial results and earlier prototypes are preserved.** Wind and solar resource suitability, generation yield, access costs and connection costs remain deferred as eligibility/ranking criteria. Exact airport height clearance, current equipment footprints and corridor widths remain data-verification work, not new layer approvals.

The reviewed pilot follows the five-step handoff: encode rules and precedence, verify public geometry and record gaps, screen each technology, check representative locations and old/new differences, then rebuild tables and two-stage clusters. Its explicit screening-run argument prevents silent reuse of the provincial screen. The rule-review record remains the immutable pre-implementation decision record; application and test evidence live with the new run.

## Current experiment: filter first, coordinates second, features third

The **27 November 2026 screened test** implements the meeting's two-stage proposal in the same Wellington–Dufferin rectangle. Open [REZ Screened Clustering](<../../outputs/archive/clustering/2026-11-27-wellington-dufferin-screened-01/REZ Screened Clustering.html>) or the project's **Open Screened Clustering** launcher. The original November 25 experiment below and the main Ontario map remain separate and unchanged.

1. Read the existing public-data `2026-11-25-ontario-siting-02` classifications separately for wind and solar. Only status 3 enters the candidate population; excluded and uncertain samples remain visible and recorded in the parent-cell audit.
2. Sample the original source pixels at projected 20 m centres using an exact coordinate transform and native-cell lookup. Within each original 1 km parent, retain each four-edge-connected candidate fragment as a separate row. Partial cells are not classified by their centre alone. The 20 m lattice does not improve the 250 m screening evidence or make boundary slivers precise clearance.
3. Recalculate resource means and land-cover shares on each retained fragment. Measure vector intersections over its retained area, and use an interior representative point for location and nearest mapped electrical geography. Preserve source units, categorical soil classes and missingness.
4. Form ten broad geographic groups using **area-weighted K-means on projected coordinates only**, seed 17, 20 initializations. These broad groups can contain separate patches; their displayed geometries are the retained fragments, never filled hulls across gaps.
5. Within each geographic group, identify the connected candidate patches. Apply **area-weighted Ward** to the retained features separately in each patch. The illustrative setting splits patches containing at least four fragments into two feature groups; smaller patches remain one group. No connection across an excluded/uncertain gap or diagonal-only contact is admitted. The final number is not forced to ten.
6. Fit numeric scaling on eligible land only, using fragment area as weight, then balance each retained family's total weighted variance. The five declared families are technology-specific resource (wind for wind, solar for solar), terrain, forest/agriculture/shrub-grass-bare cover, categorical soil, and mapped electrical distances. Hard-constraint fields remain audit context rather than acquiring full statistical influence from tiny boundary overlaps. All summary means use retained-area weights.

For this run, solar contains **1,473 fragments across 734 connected patches**, covering **114.8476 km²**. The largest patch is **1.4376 km²**. Ten coordinate groups lead to **833 connected feature groups**, including **348 single-fragment groups**. This is a demonstration of the method on highly fragmented land, not 833 recommended project sites. Wind has no status-3 land in this region; it produces an empty candidate table and explicit no-cluster result without relaxing uncertainty.

The algorithm records exact weighted Ward merge costs and membership histories. Here the mass in `mA*mB/(mA+mB) * squared_centroid_distance` is eligible **area**, rather than the equal cell counts used in the original example. These costs remain statistical variation, not dollars, permission or rankings.

The initial geographic boundaries are a test assumption. A feature-only connected comparison gives 832 groups and adjusted Rand agreement **0.9875** with the two-stage result. Trying five and fifteen geographic groups gives 836 and 835 feature groups respectively. The high fragmentation limits how much the first stage can change membership; agreement measures sensitivity, not validation against real REZs.

Review files:

- [Solar location table and both group IDs](<../../outputs/archive/clustering/2026-11-27-wellington-dufferin-screened-01/solar/Location Clusters.csv>) — opens in Excel; original parent IDs remain traceable.
- [Solar group summaries](<../../outputs/archive/clustering/2026-11-27-wellington-dufferin-screened-01/solar/Cluster Summary.csv>) and [all parent-cell screening shares](<../../outputs/archive/clustering/2026-11-27-wellington-dufferin-screened-01/solar/parent_summary.json>).
- [Three-stage comparison figure](<../../outputs/archive/clustering/2026-11-27-wellington-dufferin-screened-01/Screened Clustering Comparison.png>).
- [Independent numerical and geometry checks](<../../outputs/archive/clustering/2026-11-27-wellington-dufferin-screened-01/independent_verification.json>), [public-source fingerprints](<../../outputs/archive/clustering/2026-11-27-wellington-dufferin-screened-01/source_manifest.json>) and [saved run record](<../../outputs/archive/clustering/2026-11-27-wellington-dufferin-screened-01/run.json>).

The independent check compares all analysis status samples directly with native source pixels, reconstructs every retained geometry, verifies stage nesting and connected final groups, recalculates native resource means, and independently replays every Ward merge. It also records small finer-source water/building/wetland/road overlaps that the coarser regional screen does not resolve. Those overlaps remain visible review flags; no project clearance is implied. The exact sampling correction made during development is documented in `sampling_correction.json`; the original experiment was not silently rewritten.

Rebuild offline into a **new** output folder with the existing clustering dependencies:

```sh
python tools/clustering/run_screened_prototype.py --output outputs/clustering/my-screened-test
```

The builder refuses to replace completed results. `--set-current` updates the optional navigation pointer; the dated Mac/Windows launchers intentionally keep opening the reviewed November 27 release until deliberately updated. Live browser rendering and native Windows execution remain unverified; local map libraries and all ten basemap options are embedded as in the original prototype. Basemap tiles need internet access.

## Original experiment — 25 November 2026

This pilot asks: **can neighbouring locations with similar public-data attributes be grouped into useful regional research zones?** It builds the reusable location table discussed in the November 25 meeting, then compares two ways of grouping its rows. The cluster colours and numbers identify groups; they are not feasibility categories or ranks.

## Open the results

The current saved run is `2026-11-25-wellington-dufferin-01`.

- [Interactive prototype and explanation](<../../outputs/archive/clustering/2026-11-25-wellington-dufferin-01/REZ Clustering Prototype.html>) — compare methods and cluster counts, inspect locations and review the methodology.
- [Excel location workbook](<../../outputs/archive/clustering/2026-11-25-wellington-dufferin-01/Location Table.xlsx>) — filter the original attributes and inspect the accompanying dictionary, zone summaries and method comparisons.
- [Original location table, CSV](<../../outputs/archive/clustering/2026-11-25-wellington-dufferin-01/Location Table.csv>) and [column dictionary](<../../outputs/archive/clustering/2026-11-25-wellington-dufferin-01/Column Dictionary.csv>).
- [Location table with the two primary cluster labels](<../../outputs/archive/clustering/2026-11-25-wellington-dufferin-01/location_clusters.csv>).
- [Comparison figure](<../../outputs/archive/clustering/2026-11-25-wellington-dufferin-01/Clustering Comparison.png>) — a static figure for discussing the results.
- [Independent verification](<../../outputs/archive/clustering/2026-11-25-wellington-dufferin-01/independent_verification.json>) and [public source manifest](<../../outputs/archive/clustering/2026-11-25-wellington-dufferin-01/source_manifest.json>).

The prototype is a separate analysis in the existing REZ project. The main Ontario screening map, saved regional screening results and historical review materials are preserved.

## 1. Define the locations

The study window is a **60 × 66 kilometre projected rectangle near Wellington–Dufferin**, including parts of neighbouring municipalities. It contains **3,960 complete 1 km × 1 km cells** in EPSG:26917. Each row has a stable cell ID, its grid position, centre coordinates and nominal projected area. The rectangle is recorded in [grid.json](../../outputs/archive/clustering/2026-11-25-wellington-dufferin-01/grid.json).

This is a study window, not a Wellington–Dufferin administrative boundary. Its 3,960 km² is nominal grid area, not usable land or available development area. Decimal coordinate precision does not define the size or uncertainty of a cell; the explicit projected grid does.

**Every cell remains in the table**, including water, developed areas and municipalities directly listed as unwilling wind hosts. This lets us describe the landscape before deciding which parts of a zone might be relevant to a particular technology.

## 2. Attach public evidence to each cell

The table has **55 columns**. Some identify locations, some describe source evidence, and some retain the existing wind and solar screening context. The dictionary records each column's units, source, interpretation and role.

Raster aggregation uses a **20 m sampling lattice inside each 1 km cell: 50 × 50 equally weighted sample centres**. Wind, slope, land-cover categories and the existing screening statuses are read from their nearest native source pixels at those sample centres. Means and fractions are therefore area-sampling estimates, not exact native-pixel intersections. The 20 m sampling interval creates no new source detail.

Solar is handled separately: its annual GHI value is taken from the native **0.1-degree source pixel at the cell centre**. Several 1 km rows consequently share the same solar pixel. We retain that pixel identifier rather than claiming finer solar observations. Global Wind Atlas wind speed refers to **100 m above ground**; it is not electricity production or a capacity factor.

Vector-area fractions use unions and intersections of retained geometries with each cell. Unioning avoids counting overlapping building polygons twice. Road length and distance to mapped electrical geography remain physical descriptions, not access-cost or connection-capacity estimates.

Key interpretation limits:

- A direct match to the September 2025 Wind Concerns Ontario compilation is a dated wind-list observation. No direct match does **not** mean willing. The record does not establish a solar position or current project-specific council approval.
- “No mapped development detected” does **not** establish vacancy, availability, ownership or current occupancy. The pilot records mapped development/infrastructure in 3,678 cells and none detected in 282 cells. A detected building or road does not, by itself, mean that a cell is densely urban.
- Soil CLI components, observed crop cover and historical agricultural-land-base mapping are distinct fields. They do not establish a current prime-agriculture or specialty-crop planning designation. Soil class is treated categorically; unreported source components remain explicit.
- The existing red/amber/green screening fractions are retained as context. They are not fitted clustering attributes and do not become a whole-cluster feasibility decision.

Source dates, retained file hashes, public URLs and licences are in the manifest. The prototype uses the saved public inventories; ordinary rebuilds make no data downloads.

## 3. Choose and prepare the similarity attributes

The declared clustering input has seven feature families:

| Family | Included attributes |
| --- | --- |
| Resources | Mean wind speed and annual solar GHI |
| Terrain | Mean slope |
| Land cover | Fractions of water, developed cover, forest, wetland, agriculture and shrub/grass/bare cover |
| Development | Built-up fraction, building-footprint fraction and road length |
| Municipal record | Fraction intersecting directly listed unwilling wind municipalities |
| Agriculture | Historical prime-agricultural fraction and the primary CLI class of the dominant soil polygon |
| Grid geography | Distance to the nearest mapped hydro line and hydro site |

The raw table stays in understandable units. A separate matrix prepares the attributes for comparing similarity:

1. Standardize each variable numeric column: `z = (value − column mean) / column standard deviation`.
2. Represent a categorical soil value with a separate indicator for each category. A class number does not become an assumed numerical distance between soil types.
3. Divide each family's complete block by `sqrt(sum of its column variances)`. Each retained family then has total variance one, so a family with more columns does not automatically dominate.

The final matrix has **26 transformed dimensions**. Equal family influence is an explicit research assumption, not a set of suitability weights. Distance means dissimilarity; there is no preferred direction such as “higher wind is always a better cluster.”

The preparation code preserves missing values in the original table. If a numeric column has partial gaps, its learning copy uses a recorded median plus a missing-value indicator. Constant and entirely missing columns are omitted and documented; an unknown is never changed to evidence of clearance. Coordinates, IDs, source text and existing feasibility outcomes are not silently included as similarity features. Exact transformations are saved in [clustering.json](../../outputs/archive/clustering/2026-11-25-wellington-dufferin-01/clustering.json).

## 4. Compare two grouping methods

Both methods receive the same transformed attributes.

- **K-means:** groups similar rows regardless of whether they touch geographically. This is the baseline suggested in the meeting. A single label can appear in many separated places.
- **Adjacent-cell Ward:** starts with individual cells and repeatedly joins neighbouring groups with a small increase in within-group variation. Only cells/groups connected through shared grid edges can merge. The input graph must be connected; the implementation rejects disconnected inputs rather than silently bridging gaps.

Centre coordinates are not additional numeric features in either method. Ward gets its spatial information through the four-edge neighbour graph. This makes the difference between the methods explicit. The [scikit-learn documentation](https://scikit-learn.org/stable/modules/clustering.html#adding-connectivity-constraints) describes these connectivity constraints; its [scaling documentation](https://scikit-learn.org/stable/modules/generated/sklearn.preprocessing.StandardScaler.html) explains why raw units can otherwise dominate comparisons.

We run **6, 10 and 14 clusters** and show 10 as the illustrative primary comparison. Ten was not selected as an optimum or tuned to produce a preferred zone. Each boundary is the exact union of its member-cell footprints; no convex hull fills the gaps between separated cells. There is no minimum-area filter or forced enlargement.

## 5. Read the initial results

| Method | Labels | Separate geographic pieces | Smallest–largest group, nominal km² |
| --- | ---: | ---: | ---: |
| Ward | 6 | 6 | 19–1,197 |
| Ward | 10 | 10 | 6–1,064 |
| Ward | 14 | 14 | 4–871 |
| K-means | 6 | 81 | 47–1,085 |
| K-means | 10 | 175 | 46–847 |
| K-means | 14 | 195 | 23–840 |

At the primary setting, Ward produces **10 connected zones**, with a median nominal area of **269 km²**. K-means produces ten attribute labels distributed across **175 geographic pieces**. This illustrates why geographic connectivity matters when the output needs to be regional boundaries.

The tradeoff is visible in the diagnostics. K-means has a higher sampled silhouette value (**0.240**, versus **0.213** for Ward at ten clusters), meaning greater separation in the selected attribute space under that diagnostic. Ward enforces the additional requirement of connected geography. Neither diagnostic establishes legal feasibility or proves one method is universally best.

The final experiment also records sensitivity:

- K-means with seeds 29 and 43 has adjusted Rand agreement of **0.927** and **0.869** with seed 17.
- Removing the resource family from the ten-zone Ward experiment gives agreement of **0.582** with the primary result. That is a substantial change in membership and a reason to investigate feature choices further.

The [adjusted Rand index](https://scikit-learn.org/stable/modules/generated/sklearn.metrics.adjusted_rand_score.html) compares partitions independently of their label names; 1 means identical group membership. Agreement is not evidence that either partition is correct. The current experiments examine seed, cluster-count and one feature-family change; they do not establish stability across every resolution or data vintage.

## 6. Explain two actual locations

These examples come from the saved primary Ward representatives. A representative is the observed cell closest to its group's transformed attribute mean, not a recommended project site.

| Example | Saved observations | What to say |
| --- | --- | --- |
| **WD-R040-C051**, Orangeville, Ward group 9 | 58.6% built-up footprint, 11.5% building footprint and 8.87 km of mapped road per 1 km cell. Existing wind and solar screens are each 100% excluded within the sampled cell. | “The table retains developed locations so their characteristics help describe groups. Being assigned a cluster does not make this a development candidate.” |
| **WD-R017-C018**, Southgate, Ward group 2 | 74.7% agricultural land cover, no mapped built-up footprint, 0.082% building footprint, 1.04 km of mapped road, and mean wind speed 7.63 m/s at 100 m. The cell is fully within directly listed unwilling wind municipality coverage; its existing wind screen is 100% excluded. | “A rural-looking cell can have different restrictions from an urban one. Similarity, wind resource and land cover do not cancel the municipal study exclusion.” |

The overlap fractions describe separate inventories and must not be added together as if they were mutually exclusive. The table also retains water fractions, types and names; keeping water records supports later questions without implying that onshore or offshore development is permitted.

## A short presentation sequence

1. “We defined 3,960 locations as explicit 1 km cells in one manageable study window.”
2. “We attached public resource, land-use, infrastructure and municipal evidence to each location, retaining source limitations.”
3. “We kept every cell and separated descriptive attributes from feasibility outcomes.”
4. “We put the similarity attributes on comparable scales and compared K-means with a method that joins only neighbours.”
5. “At ten labels, K-means formed 175 separate pieces; the adjacency-constrained method formed ten connected zones.”
6. “These are research zones. Their boundaries change with modelling choices, and technology-specific feasibility, energy potential and costs remain later analyses.”

## Verification and rebuild

The independent audit passed on **3,960 rows, 55 columns, 29 input files, 98 protected main-map files and all 60 exported cluster geometries**. Structural and assignment checks cover the full table; source geometry and native raster arithmetic use the scope and tolerances recorded in the audit. Solar values, municipality joins and primary soil categories were checked across all rows. Eleven focused clustering tests cover adjacency, rejected gaps, retained rows, reproducibility, scaling, missingness and label invariance.

During QA, averaging across differently oriented grids was corrected before the final model run. The [aggregation correction record](../../outputs/archive/clustering/2026-11-25-wellington-dufferin-01/aggregation_correction_record.json) distinguishes that working draft from the final 20 m sampling method. This remains an approximation with documented validation tolerances; it does not constitute field verification.

**Live browser rendering and native Windows execution remain unverified.** The Excel workbook is an export of the saved analysis, not a second model that recomputes the spatial inputs. The comparison figure and workbook provide readable views for further review alongside the numerical audit.

Use a suitable Python environment with [requirements-clustering.txt](../../requirements-clustering.txt). The checked Mac setup reuses the existing mapping environment and keeps the four added clustering libraries in the project-local `.clustering_dependencies` directory. Existing environments were not modified. The clustering module uses that isolated directory when present; otherwise normal installed dependencies are used.

From the project folder, the supported offline pipeline writes a new run folder:

```sh
python tools/clustering/run_prototype.py --output outputs/clustering/my-new-run
```

The implementation is split into [table construction](../../tools/clustering/build_location_table.py), [clustering](../../tools/clustering/cluster_locations.py), [report generation](../../tools/clustering/build_prototype_report.py), [independent checks](../../tools/clustering/verify_prototype.py) and the [pipeline](../../tools/clustering/run_prototype.py). None of these needs a live data service for an ordinary rebuild. Source inputs and saved user review notes should not be edited to regenerate the prototype.

The optional [workbook exporter](../../tools/clustering/build_workbook.mjs) takes the run folder as its first argument and a temporary preview folder as its second. It requires a JavaScript environment with `@oai/artifact-tool`; that authoring dependency is separate from the Python pipeline. The delivered XLSX and CSV files can be opened without that library. Normal builds do not install software or download new data.
