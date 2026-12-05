# Regional screening evidence and remaining gaps

Updated 25 November 2026 for `2026-11-25-siting-v3-regional`. The current run is recorded in [current_siting_run.json](../../data/screening/config/current_siting_run.json). The earlier strict run01 and its source receipts remain preserved.

## What has been added

| Evidence | New admitted public inputs | Remaining limitation |
| --- | --- | --- |
| Ontario domain | Detailed independent Statistics Canada 2026 cartographic boundary, including unorganized territory | A land-screen boundary, not cadastral ownership or a project site |
| Land cover | Native 30 m NRCan 2020 Ontario window, with valid AAFC 2025 evidence retained first | Mapped known coverage rises from about 48.17% to 99.966%; 11,588 mixed AAFC cells retain unknown portions. Land cover is not a legal designation |
| Water | Full native OHN waterbody archive: 1,407,380 features | Published inventory, not field verification of every waterbank, small channel or seasonal feature |
| Wetlands | Full native provincial inventory: 3,633,332 features | Publisher does not claim every wetland is mapped; significance, applicable prohibitions and assessment pathways remain site checks |
| Protected land | 2,872 Ontario protected/conserved records, 347 regulated provincial parks and 306 conservation reserves | Designations and permitted activities differ; avoid treating every category as the same legal prohibition |
| Roads | Full native ORN archive: 585,332 elements; retain 582,227 actual road elements, omit 3,078 virtual and 27 ferry elements | Centrelines are not pavement or legal ROW polygons. Archive is one record behind the observed live service. Red road-crossing cells are a conservative grid screening policy |
| Buildings | 201,238 mapped LIO footprints, 2,783,068 building symbols and 5,695,485 Ontario ODB v3 footprints | LIO sources are historical; ODB combines incomplete provider coverage and varied reference dates. Many uses are unclassified. None proves complete/current occupied-receptor coverage |
| Municipal wind exclusions | User explicitly adopts whole directly listed red municipalities from the existing matched September 2025 WCO layer | Study exclusion, not independent certification of a current legal ban. Wind-only list does not establish a solar position or willingness elsewhere |
| Agricultural sensitivity | Complete 2018 GGH archive: 2,776 candidate/prime/specialty features, plus the existing Greenbelt specialty layer and crop-cover context | Historical/regional designation mapping does not establish current Ontario-wide official-plan designations or LT2 Project Site eligibility |
| Crown policy | 1,261 primary policy polygons, 36 overlays and 1,429 policy records, with commercial-generation permission rows and guidelines | Policy areas are not ownership boundaries. No/Maybe, missing records and unresolved overlays require localized review; Yes is subject to approvals |
| Aviation and electrical infrastructure | Existing complete public-source airport, turbine, station, generation and line snapshots retained | Vintages and missing operating/design details remain relevant; mapped inventory does not establish flight safety, actual occupation, ROW width or grid capacity |

The [additional source manifest](../../data/screening/manifests/additional_sources.json), [building manifest](../../data/screening/manifests/additional_buildings.json), [land-cover manifest](../../data/screening/manifests/additional_landcover.json) and [Crown policy manifest](../../data/screening/manifests/additional_crown.json) retain official URLs, licences, dates, original archives/native geometry, receipts and hashes. Existing raw inputs and historical runs are unchanged.

## What still makes a cell amber

Missing declared regional inventory coverage; unknown native land-cover portions; unresolved partial footprints; mapped wetland/protected/natural-heritage/agricultural review areas; reserve-specific authority; restrictive or unresolved Crown policy; and relevant local receptor, infrastructure or aviation review triggers. Known exclusions take precedence over uncertainty.

The wind building review uses a 550 m study proxy around available buildings; the airport review uses a 6 km study proxy around mapped airport footprints. These are amber review zones, not certified statutory setback or clearance surfaces. Solar does not inherit those wind-specific radii. Generic forest, crop and Crown-policy cover remain context unless an actual mapped constraint is triggered.

## Checks that remain on every candidate

Green means **no mapped regional conflict found**, not proven legal buildability. Before a location is selected, check:

- Current official-plan and zoning designations, applicable approval route and project-specific municipal support. A public provincial layer cannot substitute for current municipal planning decisions.
- Actual parcel boundaries, ownership/tenure, land agreements, Crown permissions, Indigenous rights/engagement and infrastructure rights-of-way.
- Current receptor uses, participation, building permits/vacant lots, turbine dimensions and final cumulative acoustic/safety requirements. The minimum statutory wind setback depends on the applicable class/conditions and does not turn an unclassified building inventory into verified receptors.
- Natural-feature significance, species/habitat, waterbanks, flood/erosion hazards, archaeology/heritage and required field investigations. Complete download coverage is not complete real-world coverage.
- Actual airport zoning/obstacle surfaces, NAV CANADA and Transport Canada requirements, facility heights and solar glare.
- Procurement-defined site, designation and support conditions if an LT2 or other procurement scenario is chosen. The general Ontario regional result does not certify procurement eligibility.

See [Regional Screening Evidence Review](<Regional Screening Evidence Review.md>) for verified official guidance and the distinction between regional screening and project approval.

## What the screen deliberately does not decide

No wind/solar resource score, production estimate, grid-distance preference, access-distance preference, cost estimate or ranking is used. Lack of an existing access road does not reject land. Actual mapped occupied road corridors are a separate spatial conflict.

The 250 m cells are conservative regional screening units. Dense built-up, road and water intersections can exclude a cell even when some of that cell remains unoccupied. The original feature geometry is retained for finer review; the percentage of red cells is not a surveyed percentage of land that is legally unavailable.
