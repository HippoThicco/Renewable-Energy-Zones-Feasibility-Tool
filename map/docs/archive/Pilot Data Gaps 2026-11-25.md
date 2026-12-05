# Public-data readiness and remaining gaps

Review date: 2026-11-25. Study: the Wellington–Dufferin regional pilot. No internal IESO sources are admitted. A usable public download establishes availability, not necessarily completeness, currency, legal suitability or engineering accuracy.

## What the pilot can establish

The local library can support reproducible geographic calculations from the published public geometry and numeric rasters. Each run can identify the exact source files, hashes, transformations, scoring assumptions and missing inputs. It can find areas that satisfy those **provisional** assumptions.

It cannot establish current LT2 eligibility, available grid capacity, land control, community support, Indigenous consent, environmental clearance, final turbine layout or deliverable MW. Candidate polygons must retain that distinction even when every computational input is present.

## Priority gap register

| Priority | Evidence gap | Finding and practical consequence | Required next evidence |
| --- | --- | --- | --- |
| Critical | Current official-plan agricultural designations | The 2018 GGH land-base snapshot is regional and historic. It is not a current statutory designation layer for every municipality. Solar exclusions based on it are conservative proxies, not certified LT2 eligibility. | Obtain current openly licensed municipal designation polygons and amendment status; reconcile county/local roles and confirm candidate sites against adopted schedules. |
| Critical | Agricultural coverage outside GGH | No feature outside an input's coverage is not evidence of non-agricultural land. The pilot rectangle crosses Grey and other neighbouring jurisdictions. | Explicit source coverage mask and current local-plan designations. Keep unverified coverage unknown. |
| Critical | Wind receptors | Building footprints do not identify dwelling/school/health-care use, participating receptors, vacant receptor lots or every occupied structure. A 550 m all-buildings proxy can be conservative in one place and miss a receptor elsewhere. | Public address/building-use records where licensed, receptor classification and candidate-site verification; technology-specific noise assessment. |
| Critical | Electrical connection and deliverability | Public line/station geography has no verified site-specific headroom or shared export model. The nearest feature might not be a suitable connection. | Current public IESO/distributor guidance and public network attributes where available, followed by project-specific connection assessment. No internal data is substituted. |
| Critical | Habitat and species | Broad wetlands, ANSI and natural-heritage layers do not enumerate all relevant habitat. Some species information is sensitive or unavailable publicly. | Public habitat/critical-habitat and bird/bat resources, conservation-authority records where open, seasonal site investigation. Missing sensitive records must not count as absence. |
| High | Land control, parcels and tenure | Public display polygons and Crown policy areas do not establish ownership, access rights or available leases. | Openly licensed tenure/parcel information where available and project-specific land authority checks. Do not assume all Crown or reserve land is unavailable or available. |
| High | Indigenous rights and engagement | Reserve boundaries omit off-reserve rights, interests and potentially affected communities. They cannot measure support or determine consultation. | Appropriate early engagement and the applicable public rights/consultation information; project-specific determination. |
| High | Municipal support | The dated WCO wind-host list is contextual, third-party evidence. No match is not willingness, and wind views cannot be transferred to solar. | Current, project-specific public municipal resolutions and official-plan interpretation. |
| High | Aviation, radar and communications | Airport footprints do not define all obstacle limitation surfaces, navigation/radar constraints, weather radar or solar glare effects. | Public aviation/radar review criteria and project-specific assessments. Avoid a fabricated universal airport-radius ban. |
| High | Flood hazards and conservation regulation | Water and wetland polygons are not floodplain, erosion-hazard or conservation-authority regulation boundaries. | Public flood/hazard/regulation data covering the candidate; record currency and terms. |
| High | Roads, railways and rights-of-way | Road centrelines lack complete ROW width, bridge capacity, turning constraints and transport suitability. Rail/corridor occupancy is not comprehensively represented by the 24-layer stack. | Public transportation/corridor geometry and rights-of-way where openly available; access/haul study for wind. |
| High | Actual operational footprints | Generation and turbines are points; airport polygons may include land outside operational use. | Verified public site boundaries or site-specific interpretation. Avoid calling a point inventory a complete occupation mask. |
| Moderate | Resource accuracy and production | Wind source resolution is roughly 250 m and solar roughly 10 km. Resource means do not provide hourly generation, turbine loading or site energy yield. | Site measurements/designs and common-period weather/production modelling for later feasibility. Preserve source uncertainty when resampling. |
| Moderate | Terrain and geotechnical conditions | DEM/slope grids cannot establish foundations, drainage, soils engineering or local slope extremes at each pad/panel. | Finer openly available terrain where needed, plus site survey/geotechnical work. |
| Moderate | Scoring calibration | Trial weights and buffers are deliberately explicit but uncalibrated. There is no evidence yet that a score of 70 predicts a successful development. | Sensitivity results, independent review of sample sites and comparison with documented real siting outcomes. |

## Local planning-source investigation

### Dufferin

The county publicly posts a **2025 consolidated Official Plan**, including Schedule C dated October 9, 2024, and the OPA3 approval decision. The decision modifies the agricultural and natural-heritage schedules. These references were downloaded for local review; they were not automatically digitized into analytical polygons. [County consolidation](https://www.dufferincounty.ca/wp-content/uploads/2025/09/DCOP-Consolidated_2025-1.pdf), [approval decision](https://www.dufferincounty.ca/wp-content/uploads/2024/10/Notice-of-Decision-OPA-3.pdf).

A discoverable public ArcGIS item named **Dufferin County Official Plan Schedule C Agricultural and Rural Lands** is owned by `DufferinGIS`. Its item timestamps and the examined Prime Agricultural Areas/Melancthon layer edit timestamps are from August 2017. Those metadata cannot demonstrate incorporation of OPA3 or later amendments, and the inspected item has no populated licence statement. The service was therefore **not admitted as a current analytical designation layer**. Raw item/service/layer metadata are retained in the reference folder. [Public item](https://www.arcgis.com/home/item.html?id=f8f87414c36443bbb55df7dfe98e2dd4).

Dufferin's own mapping guidance says displayed official-plan designations may not reflect current changes and directs users to verify them with the appropriate municipality. Its open-data portal identifies which layers are offered under its open-data terms; public visibility alone is not blanket permission to reuse every partner dataset. [County mapping guidance](https://www.dufferincounty.ca/mapping/), [open-data guidance](https://www.dufferincounty.ca/mapping/open-data/).

### Wellington

The county's public plan index lists its current office-consolidation text and separate land-use schedules. The locally downloaded Schedule B6 states **last revised July 2026** and includes prime agriculture, core greenlands, greenlands and Earth Science ANSI. Schedules B1 and B4 were also retained for the pilot. These maps reserve reproduction rights and are retained only as research references; they are not being treated as openly licensed analytical polygons. [County plan index](https://www.wellington.ca/business-development/planning-development/official-plan-land-use), [Schedule B6](https://www.wellington.ca/media/file/schedule-b6wellington-northland-usepdf).

The county still separately links the 2018 provincial GGH agricultural/natural-heritage mapping for convenience. That helps explain why the provincial layer and current municipal plan must not be assumed interchangeable. Centre Wellington's own official plan applies to its urban centres; other areas use the county plan. These jurisdiction differences remain part of candidate review. [County index](https://www.wellington.ca/business-development/planning-development/official-plan-land-use), [Centre Wellington planning guidance](https://www.centrewellington.ca/township-services/planning-and-permits/).

A public Centre Wellington county-plan map-service metadata request failed TLS certificate verification in the download environment. It was recorded as unavailable; certificate verification was not disabled. Independent search-index metadata indicated a limited extent and an empty licence field. No feature data from that service were admitted, and no current provincial-scale coverage was inferred.

### Study boundary

The rectangle `[-80.75,43.70,-80.00,44.30]` intersects portions of Wellington, Dufferin, Grey, Simcoe, Peel and Halton in the existing public municipality snapshot. The pilot configuration therefore intersects the rectangle with Wellington and Dufferin upper-tier municipality polygons. This covers portions of those counties, not their full boundaries. Neighbouring areas remain in the data halo for distance calculations. The actual study mask must be recorded in the run manifest. This review does not establish complete current-plan coverage for either pilot county or neighbouring jurisdictions.

## Admission and unknown-data rules

1. Preserve downloaded originals, public URLs, retrieved date, published date if available, licence/terms, CRS, extent, units, nodata convention and hash. Record when a file is a source-window extraction rather than a complete national download.
2. Retain all meaningful public attributes when fetching geometry. Verify record counts/IDs and pagination. A service error or partial query is not a zero-feature layer.
3. Keep raw source geometry separate from projected/clipped analytical copies. Document repairs, resampling and any simplification. Existing display geometry is not automatically suitable for narrow buffers.
4. Distinguish source coverage from a feature's footprint. A zero count can mean no mapped feature only inside verified query and dataset coverage; it does not prove field absence.
5. Use a documented categorical method for crop codes and numerical methods for continuous rasters. The pilot uses modal crop class for scoring, maximum source slope, bilinear wind and nearest-neighbour solar on its 100 m grid. Separate native-class physical/unknown masks use maximum resampling so minority excluded cover and unknown source pixels survive aggregation. Upsampling does not improve source knowledge. Do not interpret colour-rendered images as data values.
6. Carry unknowns through the calculation rather than replacing them with zero distance, zero restriction, favourable land cover or a renormalized score that conceals missing inputs.
7. Clip exported candidate polygons to the exact study boundary. Keep clipped geometry hectares (`qualifying_area_ha`) distinct from full selected-cell hectares (`selected_cell_area_ha`) and from ungrouped sensitivity-cell area.
8. Keep legal/current-designation uncertainty separate from computational completeness. Even a complete pilot run yields only provisional candidates.

## What was retained

The reference manifest records each successful download, SHA-256 and any failed request. It includes public IESO guidance, the clearly marked Window 2 draft, the May 2026 Ontario natural-heritage decision/current guidance, Dufferin plan references and stale-layer metadata, and Wellington plan references. These support the rule choices and expose gaps. They are not all open-licence geospatial datasets and should not be automatically bundled in a public data redistribution package.

See [`references.json`](../../data/screening/manifests/references.json), [Screening Matrix](<../screening/Screening Matrix.md>) and the source/raster manifests for the machine-readable evidence. No emails were sent, no internal sources were accessed and no external file-scanning/upload service was used.
