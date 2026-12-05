# Ontario wind and solar regional screening results

The current methodology is an **unranked preliminary regional screen**, separately for onshore wind and new ground-mounted solar. It identifies mapped conflicts and places worth investigating next. A potential result means **no mapped regional conflict**, not confirmed legal buildability or project approval.

## Open and inspect

- Open the [Ontario REZ Screening Map](<../../outputs/Ontario REZ Screening Map.html>) with the usual launcher. The top **Siting** selector switches Wind, Solar or Off; wind starts selected. The 24 public context layers remain alongside the two result overlays.
- Click a location for its status, reasons and public source evidence. Use the bottom collapsible legend and context layers to investigate.
- The [matrix](<Screening Matrix.md>) and [regional evidence review](<Regional Screening Evidence Review.md>) explain regional inventories, local review and project approvals.
- The [active-run pointer](../../data/screening/config/current_siting_run.json) identifies the result embedded in the viewer. Historical runs remain unchanged.

The new regional run is **2026-11-25-ontario-siting-02**. Its [saved report](<../../outputs/screening/2026-11-25-ontario-siting-02/Ontario Siting Results.html>), [run record](../../outputs/screening/2026-11-25-ontario-siting-02/run.json) and [applied matrix](../../outputs/screening/2026-11-25-ontario-siting-02/matrix_applied.json) retain the final analytical evidence.

The completed run contains **15,846,793 Ontario cells** per technology:

| Technology | Excluded cells | Uncertain / local review | Preliminary potential cells |
| --- | ---: | ---: | ---: |
| Wind | 6,436,207 | 8,080,812 | 1,329,774 |
| Ground-mounted solar | 5,784,997 | 8,250,530 | 1,811,266 |

These are cell counts, not numbers of viable projects or usable hectares. The [independent verification](../../outputs/screening/2026-11-25-ontario-siting-02/independent_verification.json) checked every result cell, source fingerprints and every stored native display tile. The active-run pointer identifies which completed run the map currently embeds.

| Map colour | Regional meaning |
| --- | --- |
| Red — Excluded | A mapped physical conflict or explicitly adopted study exclusion removes the cell from this regional search. The reason states its basis. |
| Amber — Uncertain / local review | A required regional input is unavailable here, or a mapped feature/proximity condition needs closer examination. Reasons distinguish missing evidence from review conditions. |
| Green — Potentially buildable — no mapped regional conflict | Required regional inventories were evaluated and no mapped exclusion or unresolved local review trigger was found. Proceed to detailed investigation. |

All reasons are retained even when red takes precedence. Green locations still need current planning and agricultural designation, tenure, engagement, receptors, ecological field work, aviation and engineering review. The screen does not assert those checks passed. Missing required extracts, unclassified raster values and failed preparation cannot become green.

## What changed from the first provincial run

Run 01 required eleven broad siting checks to be fully resolved and showed no green cells. Run 02 separates **available regional inventory coverage** from **project clearance**. This changes the assessment stage; it does not claim previously missing approvals have been obtained.

The geographic evidence is also stronger: complete native public water/wetland/road and regulated protected-area sources, small-building points, newer building footprints, and national land cover for northern gaps. These acquisitions are separate from the change in how outstanding project work is displayed.

The user's municipal rule is explicit: **the entire directly listed red municipality is excluded for wind**. The source remains Wind Concerns Ontario's September 2025 compilation. The recorded user adoption makes this a study exclusion, not a newly verified legal ban. No listing does not establish willingness; upper-tier listings are not silently expanded beyond the adopted direct matches. Wind opposition is not transferred to solar.

## Physical conflicts and local review

The 250 m equal-area grid includes Ontario's unorganized territory. A full cell is 6.25 ha, but cell totals are not usable hectares, parcels, turbine positions or solar layouts. Boundary cells remain distinguishable.

- Any official built-up polygon overlap, or at least 50% classified urban cover, excludes a regional cell. Dense urban land does not become uncertain because individual building records are incomplete.
- Actual mapped road elements and waterbody overlaps exclude touched cells conservatively. Virtual roads and ferry connections are filtered out. This does not mean the entire cell is paved/water or that a surveyed legal ROW equals the cell.
- An isolated building triggers footprint review rather than rejecting every part of its cell. A mapped building footprint occupying the cell is a physical conflict.
- Wind uses a **550 m building-proximity review proxy** and a **6 km aerodrome-proximity review proxy**. Both produce review, not statutory exclusion or clearance. Building use, receptor status, actual runway/height surfaces and final design remain unresolved. Solar does not inherit these wind buffers; airport footprints still need occupation/glare review.
- Mapped agricultural areas, specialty crops, wetlands, protected areas and relevant natural features retain local review. Ordinary crop/forest classes and generic Crown policy context do not by themselves make an area amber. Specific restrictive policies and known sensitive features remain relevant.

The [regional evidence review](<Regional Screening Evidence Review.md>) links official sources and explains exceptions, proxy limitations and the difference between source coverage and real-world completeness. No exclusion buffer from the old scored pilot is silently inherited.

## Agriculture and procurement

The active result is **general Ontario regional screening**. Historic 2018 GGH agricultural polygons are review evidence, not current province-wide official-plan designations. Crop classes, vineyards and soil capability cannot establish prime/specialty designation or planning permission.

Current designation, applicable plans and approval routes remain outstanding for shortlisted sites. The published LT2 agricultural profile is a separate procurement assessment with technology-specific conditions and a defined Project Site/property test. This regional run does not produce an LT2 eligibility pass. A green cell cannot substitute for procurement designation, parcel or support evidence.

Resource quality, energy yield, road/grid proximity, access cost and connection economics do not affect classification. Physical infrastructure conflicts and relevant safety requirements remain distinct from proximity preferences.

## Public input scope and dates

All acquisitions are public. Manifests retain URLs, dates, licences, native files, scopes and hashes; raw geometry and attributes are preserved.

| Input | Evidence in this revision | Important limit |
| --- | --- | --- |
| Ontario domain, built-up and original building polygons | Independent Statistics Canada boundary and public provincial-service records; [provincial manifest](../../data/screening/manifests/provincial_sources.json). | Complete queries do not prove every real-world feature is mapped. The provincial large-building layer is historical and omits many small buildings. |
| Water, wetlands, roads, parks/reserves, conservation and building points | Complete acquired native publisher sources; [additional sources](../../data/screening/manifests/additional_sources.json). | Inventory completeness is not field completeness; historic building points do not establish present use. |
| Additional building footprints | All three Ontario StatCan ODB v3 packages: **5,695,485** features, released April 15, 2025; [manifest](../../data/screening/manifests/additional_buildings.json). | Coverage is incomplete, especially outside larger cities. **4,910,256** type values are missing (`..`). Collection dates are not observation dates; overlapping source counts are not unique buildings. |
| Crown policy | Complete available CLUPA primary/overlay records and public commercial-power policy evidence; [manifest](../../data/screening/manifests/additional_crown.json). | Generic policy-area geography is context. No/Maybe rows and unresolved overlays trigger local review, not a verified legal ban or ownership claim. Yes is not project approval. |
| Land cover | AAFC **2025** where available, with NRCan **2020** filling cells without valid AAFC support; [merge manifest](../../data/screening/manifests/additional_landcover.json). | Different observation vintages. Mixed primary no-data remains unresolved; older fill is not current field verification. Minority physical/unknown pixels remain in flags. |
| Agriculture and retained context | Full historic 2018 GGH archive, specialty crops and other public snapshots. | No complete current official-plan designation inventory. Some retained natural-heritage and stream context remains geographically limited; positive features help review, but absence is not clearance. |

Regional coverage means a declared inventory was acquired and processed over the relevant area. It does not mean every wetland, house, receptor, hazard or restriction has been mapped. These omissions remain visible in source limitations and project due diligence.

## Rebuild, checks and history

Use **Run Ontario Siting** with [requirements-screening.txt](../../requirements-screening.txt) for the current offline workflow. Acquisition is a separate deliberate step; ordinary analysis does not install packages or fetch sources. Native Windows execution and actual browser rendering for this revision remain unverified.

Prepared data stay in **data/screening/prepared/ontario_siting/**, original acquisitions in **data/screening/raw/2026-11-25/** and saved runs in **outputs/screening/**. Completed runs must not be overwritten. The active map baseline and active-run pointer identify the authorized viewer version.

Focused tests cover local missing coverage, wind-only municipal exclusions, city/highway rules, isolated buildings, the urban threshold, context retention, technology-specific proxies, block independence and failed/stale input rejection. Geometry preparation tests cover halo and boundary behavior. The 28 focused regional tests passed. The independent run audit checked 997 source/preparation/output fingerprints, all result cells and all 2,812 native zoom-9 display tiles (184,287,232 pixels). It also checked Toronto, Ottawa, an identified Highway 401 segment and a directly listed municipality interior. Every displayed pixel matched nearest-neighbour sampling of the source profile TIFF; rare reason combinations can disappear at that display resolution, and the audit lists them. These checks do not constitute legal or field validation.

The [first provincial run](<../../outputs/archive/screening/2026-11-25-ontario-siting-01/Ontario Siting Results.html>) remains historical: 319,808 excluded, 15,526,985 uncertain and zero potential cells for each technology under its earlier evidence-clearance method. The [scored pilot](<../../outputs/archive/screening/2026-11-25-pilot-01/Pilot Screening Report.html>) and [ten-location review](<../../outputs/archive/screening/2026-11-25-ten-location-review/Ten Location Review.html>) also remain unchanged. **Run Screening Pilot** runs the older scored model, not this regional screen.
