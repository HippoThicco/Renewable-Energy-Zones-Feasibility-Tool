# Regional screening evidence review

Reviewed **25 November 2026**. This is a recommendation for a distinct **preliminary regional screen**, not a finding that any site can obtain approval. It does not itself alter the matrix, classifier, saved runs or map. The machine-readable companion is [regional_evidence_recommendations.json](../../data/screening/config/regional_evidence_recommendations.json).

## Recommended meaning of potential

**Potentially buildable — no mapped regional conflict** means that the declared regional input inventories were processed for the location, no adopted exclusion or mapped review trigger was found, and the location can proceed to a more detailed screen. It does not mean that every planning requirement, receptor, ecological feature, ownership interest or aviation limit has been resolved. Display the outstanding project checks alongside every potential result.

Use two separate evidence records:

- **Regional coverage:** the declared source covers the area, the complete requested extract was acquired, the layer was processed successfully, and raster values are valid. A missing required extract, no-data cell or failed request remains amber. Empty results are admissible only after checking source scope and query completeness.
- **Project clearance:** current applicable permission, classified receptors, final layout, legal property boundaries, field work and approvals. An inventory download never establishes these. They remain unresolved due diligence without automatically making every cell amber in this preliminary mode.

The old strict legal-evidence result should remain reproducible. Do not achieve the new regional result by setting its eleven clearance flags to true. Name and version the new mode explicitly. This changes the question being answered; it does not discover that the previously missing evidence was complete.

## Treatment of the existing eleven checks

| Existing check | Regional treatment | Outstanding project work |
| --- | --- | --- |
| Current agricultural designations | Known designation and historic/candidate polygons trigger local review. Ordinary crop pixels do not establish designations. General Ontario current-designation uncertainty is disclosed as unresolved planning work; the separate LT2 overlay remains unknown without its required designation evidence. | Current official plan, amendments, applicable provincial plan and relevant project/property extent. |
| Planning rules | Apply an actually verified mapped restriction where available; do not infer permission elsewhere. | Zoning confirmation, amendment/approval pathway and permitted component/use. |
| Municipal positions | Use the user's explicitly adopted listed-wind study exclusion. A match is NO for wind; absence means position not established, not willing. | Current resolution, scope, rescission and project-specific support. No transfer of wind opposition to solar. |
| Physical cover | Required regional gate. Water, urban/developed land and occupied physical footprints are mapped conflicts. Preserve coverage/no-data masks. | Current site inspection and exact component footprint. |
| Protected/wetland classification | Required coverage of declared public inventories; mapped features or unresolved classifications trigger local review. Verified applicable restrictions, or separately adopted avoidance policies, can be NO. | Feature significance, boundary verification and component-specific exceptions. |
| Ecology/hazards | Required coverage for the regional feature inventories actually declared in this run; known features trigger local review. Do not equate every forest pixel with significant woodland. | Records/site investigation, habitat/species, flood/erosion, conservation-authority and other applicable assessment. |
| Receptors | Process the declared building/known-institution inventories and flag nearby mapped evidence. Missing a required regional inventory is amber; incomplete real-world classification is disclosed due diligence. | Dwelling/institutional use, permits, relevant vacant lots, participation, layout and cumulative noise. |
| Property/ROW | Actual mapped road/infrastructure conflict or adopted corridor-cell avoidance can be NO. Known nearby conflict can be amber. | Surveyed parcels/ROWs, turbine dimensions, agreements and component clearances. |
| Aviation | Required regional airport/infrastructure inventory processing. Mapped airport or specified review envelope is local review. | Applicable zoning surfaces, obstacle heights, navigation/radar effects and solar glare. |
| Occupied infrastructure | Required regional processing of declared physical site/corridor inventories; a point location supports review, not an invented operating-site perimeter. | Exact site footprint, easements, crossings and operational clearance. |
| Land jurisdiction | Known Crown/reserve/other authority areas receive the applicable local policy flag. | Title/lease availability, land-use policy, consent and engagement. Missing consent is not proof of refusal, and a map pass is not consent. |

For a practical first release, require valid regional **land cover/water/built-up**, **protected/wetland/natural-feature**, **building**, **transport/aviation/occupied-infrastructure** and **municipal geometry** inputs. Record the source and accepted geographic scope of each. Current official-plan designation mapping is not a verified province-wide input: keep available agriculture polygons as review evidence and explicitly defer unverified designation in the general regional mode. This is not acceptable as an LT2 agricultural eligibility pass.

## Public evidence that changes the interpretation

### Agriculture: designation is different from a visible crop

Ontario says municipalities designate prime agricultural areas in official plans. Its provincial 2018 agricultural mapping is regional, and municipal refinements/current amendments matter. No single complete, current, openly reusable Ontario-wide official-plan designation layer was established by this review. That is a search finding, not proof that no such data could ever exist. [Ontario: prime agricultural areas](https://www.ontario.ca/page/prime-agricultural-areas).

PPS 2024 policy 4.3.5 provides a conditional route for certain limited non-residential uses in prime areas, subject to its tests; that route excludes specialty crop areas. It is not automatic utility-scale permission. The on-farm diversified-use category is limited and secondary to farming, not a general licence for a large wind/solar project. [PPS 2024, sections 4.3.2 and 4.3.5 and definitions](https://ero.ontario.ca/public/2025-08/Provincial%20Planning%20Statement%20-%20EN%20%281%29.pdf).

Greenbelt infrastructure policies have their own conditional pathway and avoidance/assessment requirements. Therefore neither the whole Greenbelt nor all Niagara land is an automatic general-ontario prohibition. Applicable planning/approval review is essential; an exception must not be assumed to apply. [Greenbelt Plan, section 4.2.1](https://www.ontario.ca/document/greenbelt-plan/general-policies-protected-countryside).

Holland Marsh and the Niagara Peninsula Tender Fruit and Grape Area are provincially designated specialty areas. Other municipal designations exist, including examples in Grey and Lambton counties. A vineyard pixel is not itself the legal designation; a Greenbelt-only layer misses other designations. [Ontario: specialty crop areas](https://www.ontario.ca/page/specialty-crop-areas).

The published LT2(e-1) rule is different: section 2.1(d) excludes designated specialty-crop land from the defined Project Site for both technologies, and designated prime land for non-rooftop solar; other technology on prime land has specified AIA requirements. Its Project Site includes relevant Properties and excludes its defined Connection Line. A cell pass is not this parcel/project test. The October 2026 LT2(e-2) draft is not automatically a final active profile. [Final LT2(e-1), September 5, 2025](https://www.ieso.ca/-/media/Files/IESO/Document-Library/long-term-rfp/energy/LT2e-1-20250905-RFP-Consolidated-with-Addendum-1.pdf), [IESO LT2 procurement documents](https://www.ieso.ca/Sector-Participants/Resource-Acquisition-and-Contracts/Long-Term-2-RFP).

Do not revive the former universal solar siting restriction in O. Reg. 274/18: it was revoked effective July 1, 2021. [Revoking O. Reg. 378/21](https://www.ontario.ca/laws/regulation/r21378).

**Recommendation:** local amber for mapped designated/candidate agriculture; crop/soil classes remain sensitivity evidence. Record current designation as outstanding for all general regional potential areas. Keep LT2 outcome separate and unknown where its required current designation or Project Site evidence is absent.

### Natural heritage and wetlands

The current 2026 NHA guide requires records review and site investigation; existing geospatial layers are inputs, not a substitute for that work. It specifically calls for GeoHub wetland information, municipal/conservation-authority records where applicable, and significant/candidate habitat assessment. [NHA third edition, Part C](https://www.ontario.ca/document/natural-heritage-assessment-renewable-energy-projects-third-edition-2026/renewable-energy).

Review distances and legal conditions depend on the feature/component. The 120 m adjacency distance is not a universal no-build buffer; the guide also distinguishes other distances and assessment routes. [NHA third edition, Part A](https://www.ontario.ca/document/natural-heritage-assessment-renewable-energy-projects-third-edition-2026/part-introduction).

O. Reg. 359/09 section 37 addresses provincially significant southern/coastal wetlands and parks/reserves, with specified component exceptions and applicable park law. Use verified classifications and scope before labelling a legal prohibition. [Current regulation](https://www.ontario.ca/laws/regulation/090359).

The public wetland catalogue explicitly warns that not all wetlands are mapped and that accuracy/currency vary. A full Ontario extract is useful inventory coverage, not proof of ecological absence. [Ontario Wetlands dataset](https://data.ontario.ca/en/dataset/wetlands).

**Recommendation:** positive wetland/peatland, protected-area, significant natural-feature and actual hazard evidence remains amber unless a verified legal or adopted study exclusion applies. Do not require completed field work across Ontario before showing regional potential. Preserve unmapped-feature due diligence on every potential result. Do not use Crown land-use policy areas as a substitute for protected-area or ownership boundaries; the publisher expressly warns against that. [Crown policy dataset limitation](https://data.ontario.ca/dataset/crown-land-use-policy-area-provincial).

Ordinary Crown jurisdiction or a forest land-cover class should not recreate a blanket northern amber mask. Retain tenure, permission and clearing assessment as due diligence; an identified restrictive policy or mapped sensitive feature supplies the local trigger. Keep reserve-specific authority and engagement visible without inferring consent or a universal legal ban.

### Wind receptors and road/property setbacks

Current O. Reg. 359/09 section 54(1) applies the 550 m minimum to the specified turbines: capacity at least 50 kW, the specified non-surface-water siting, and either sound power at least 102 dBA or height excluding blades at least 70 m. Receptor definitions and exceptions matter. Section 55 addresses additional noise-dependent requirements; section 53 uses blade length plus 10 m from road/rail ROWs and a property-boundary rule with specified alternatives. [Current regulation, sections 1, 33 and 53–55](https://www.ontario.ca/laws/regulation/090359).

Participating status requires actual facility components on the relevant parcel, rather than a payment or unused lease option alone. Ontario guidance also explains the narrow ambient-road-noise exception and why a 550 m clearance alone does not establish acoustic compliance. [REA technical guide, chapter 3, sections 2.1–2.4 and 3](https://www.ontario.ca/document/technical-guide-renewable-energy-approvals-0/chapter-3-required-setback-wind-turbines).

**Recommendation:** a 550 m buffer around available building points/footprints may identify a **building-proximity review proxy** for wind. It cannot prove a statutory violation or clearance without classified receptors and relevant project information. Use amber, preserve the actual buildings, and carry full receptor/noise work into due diligence. No wind receptor buffer is transferred to solar.

ORN is principally centreline geometry. Number of lanes and functional class do not establish surveyed ROW widths; example typical widths in capture guidance are not parcel boundaries. [ORN data description](https://data.ontario.ca/dataset/c8719fa7-f09c-46fa-a928-f13dd3b613e5/resource/b2f7e36e-9a2e-46ee-9ccb-78b0bb8b539c/download/orn_road_net_element_-_data_description.pdf).

**Recommendation:** the user's highway/built-up avoidance can be implemented as an explicit conservative study rule at the chosen cell resolution. A road-touched 250 m cell then means excluded from this regional search, not that all 6.25 ha are legally road land. Filter ferry connections and virtual roads before interpreting a composite line as physical road occupation. Keep exact ROW/turbine clearance unresolved. [ORN Composite geometry and attributes](https://data.ontario.ca/dataset/ontario-road-network-orn-composite).

### Aviation: notification is not prohibition

Transport Canada AC 601-007 (effective February 27, 2024) describes notification surfaces: away from aerodromes, structures over 60 m AGL; near certified/IAP runways, 1% to 6 km; other registered runways, 2% to 3 km; heliports, 4% to 1.5 km. Actual geometry, elevation and structure height matter. The circular is guidance, not a new prohibition. [TC AC 601-007, sections 1.0 and 4.4–4.9](https://tc.canada.ca/en/aviation/reference-centre/advisory-circulars/advisory-circular-ac-no-601-007).

Federal airport zoning regulates particular lands and height surfaces. Airport property polygons/points are not those surfaces. The official federal index links individual legal regulations; a complete ready-to-use open Ontario surface dataset was not established in this review. [TC airport zoning overview and regulation index](https://tc.canada.ca/en/aviation/operating-airports-aerodromes/airport-zoning-regulations).

NAV CANADA reviews structures for navigation effects, and its assessment does not replace other approvals. The current site says the web submission portal replaced paper/email applications in August 2025. [NAV CANADA Land Use Program](https://www.navcanada.ca/en/aeronautical-information/land-use-program.aspx).

For solar, glare depends on approach/circling paths, tower sight lines and panel orientation. TC's solar guidance gives no blanket 3 km or 6 km glare-safe boundary. [TC TP 1247, Part VIII](https://tc.canada.ca/en/aviation/publications/aviation-land-use-vicinity-aerodromes-tp-1247).

**Recommendation:** wind within 6 km of an available airport location/footprint can be an explicitly conservative **nearby aerodrome review proxy**, not the exact runway-based surface or legal exclusion. For solar, prefer mapped airport/surface intersection plus project glare due diligence; do not silently import the wind radius. If a common radius is adopted for practical review, label it a study choice and state that outside it is not aviation/glare clearance. Radar and navigation assessment remains necessary beyond proximity circles.

## Official public data priorities

| Input | Available public evidence and limitation | Recommended use |
| --- | --- | --- |
| Current agriculture | Municipal official plans and amendments; no complete current provincial designation dataset established. The retained Wellington/Dufferin documents and stale-service findings remain relevant. | Improve candidate-specific planning evidence; never rebrand 2018 GGH mapping or AAFC crop classes as current designation. |
| Building polygons | [Ontario Building to Scale](https://data.ontario.ca/dataset/building-to-scale): one dimension over 50 m at 1:20,000 or 30 m at 1:10,000; catalogue date range 1977–2010. A 2025 validation date is not a 2025 survey. | Mapped footprint conflict; insufficient as an all-building or receptor inventory. |
| Small building points | [Ontario Building as Symbol](https://data.ontario.ca/dataset/building-as-symbol): historic 1977–2011 range; generally omits structures below 50 m² unless landmarks. | Add positive building evidence; still incomplete and not current occupancy classification. |
| Newer building features | [StatCan ODB v3](https://www150.statcan.gc.ca/n1/pub/34-26-0001/342600012018001-eng.htm), released April 15, 2025, Ontario in three zipped GeoPackages. Provider/type/address/height fields where supplied; source dates and coverage vary. | Retain native data and metadata; combine/deduplicate with other sources, retain provenance, and audit local coverage. |
| Institutional locations | [Healthcare v2, September 24, 2026](https://www150.statcan.gc.ca/n1/pub/13-26-0001/132600012020001-eng.htm) and [Education v3, December 13, 2024](https://www150.statcan.gc.ca/n1/pub/37-26-0001/372600012022001-eng.htm). Neither guarantees exhaustive receptor coverage. | Improve known sensitive-use review; geocoded facility points are not automatically building centres. |
| Airport locations | [Ontario Official Airports](https://data.ontario.ca/en/dataset/official-airports), derived from NAV CANADA. | Inventory/proximity context; verify aerodrome type/runways and independent legal surfaces. |
| Protected boundaries | [Provincial Park Regulated](https://data.ontario.ca/en/dataset/provincial-park-regulated) and [Conservation Reserve Regulated](https://data.ontario.ca/en/dataset/conservation-reserve-land). | Current acquired snapshots and actual classifications, rather than a Crown-policy proxy. |
| Wetlands | [Ontario Wetlands](https://data.ontario.ca/en/dataset/wetlands). | Province-wide acquisition and mapped local triggers, with the publisher's incompleteness warning. |
| Roads | [ORN Road Net Element](https://data.ontario.ca/en/dataset/ontario-road-network-road-net-element), weekly update frequency; [ORN Composite](https://data.ontario.ca/dataset/ontario-road-network-orn-composite), monthly. | Actual road classes/geometry; distinguish source retrieval, source release and feature observation dates. |

### Additional buildings acquired

The three original Ontario ODB v3 packages were downloaded on November 25, 2026 and retained alongside their native GeoPackages, provider/licence CSVs and official metadata PDFs. They contain **5,695,485** features in EPSG:3347: 2,000,000, 2,000,000 and 1,695,485 by part. All three passed SQLite integrity checks; archive extraction, byte counts and SHA-256 hashes are recorded in the [additional buildings manifest](../../data/screening/manifests/additional_buildings.json). No GeoJSON expansion or variable deletion was performed.

These are publisher feature counts, not a count of confirmed unique occupied buildings after combining other project sources. There are 47 source labels; **4,910,256** records have the publisher's `..` value for building type. Positive dwelling/institutional descriptions can improve follow-up, but most records cannot be treated as classified receptors. The bundled metadata explicitly describes incomplete coverage, primarily larger cities, and warns against interpreting provider download dates as observation dates. [ODB methodology, sections 3 and 7](https://www150.statcan.gc.ca/n1/pub/34-26-0001/2018001/metadata-eng.htm).

## Interpretation checks before publishing

- A built-up city cell must not appear potential because individual building records are missing.
- A red highway-touched cell must identify the conservative cell policy, not a fictitious surveyed ROW.
- A single house is a footprint/proximity issue, not proof that every portion of its cell is permanently unusable.
- A directly listed unwilling municipality is NO for wind under the user's study choice. Keep the third-party listing date and matching scope; do not claim a current legal ban or solar opposition.
- A valid, inventoried cell with no known mapped trigger may be preliminary potential while still displaying unresolved planning, tenure, habitat, aviation and engineering checks.
- A cell outside required land-cover coverage or in a failed extract remains amber. Do not extrapolate the former pilot halo to Ontario.
- A general regional potential result must not silently become an LT2 procurement pass.

## Research access notes

Current official pages and indexed official text were checked on November 25, 2026. Direct opens of the consolidated Ontario regulation and REA chapter returned HTTP 403; current official indexed text supplied the cited provisions, not historical `/v…` copies. Some Ontario catalogue direct opens returned HTTP 429 while indexed official catalogue records remained available. The indexed NAV CANADA June 17, 2025 detailed-guidelines PDF returned HTTP 404 and is not relied upon for a current numerical rule. No public source was uploaded for review and no internal IESO source was used.
