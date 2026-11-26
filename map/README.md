# Ontario REZ Screening Map

> **First-time setup after cloning:** the CARTO key and the built HTML are not stored in git. Copy `assets/carto_basemaps.example.json` to `assets/carto_basemaps.json` and add the team's CARTO browser key (or set `REZ_CARTO_KEY`), then run **Build REZ Screening Map** to generate `outputs/Ontario REZ Screening Map.html`.

Open the [single-file HTML](<outputs/Ontario REZ Screening Map.html>) directly or use **Open REZ Screening Map** on Mac or Windows. Grey Light is the default in both. Live basemaps and publisher-served overlays require internet access. The launcher provides the HTTP referrer for OpenStreetMap.

Open **Layers** at the top right. Use **Find a layer** to search, open a category to see its checkboxes, or use **Clear overlays** to turn them off together. Open **Basemaps** to switch backgrounds. The ten basemap choices follow the IESO Energy map’s names and order, with Grey Light selected on startup. The Lines and Generation map’s dark surround highlights Ontario using the verified Geospatial Ontario boundary. Wind and solar are listed together, and enabling either switches the resource overlay and reveals its opacity slider. Use **Zoom to a region** for a closer view. **Go to coordinates** accepts a latitude and longitude and opens the inspection popup at that point. Hover over a mapped line, station, power site or wind turbine for its name or type. Click a feature or any map location to see its coordinates and available details from selected layers. The location popup can show published feature attributes, crop class, terrain slope and resampled wind or solar values. Live overlay images stay in place while the next view loads. The layer picker reports when a checked layer needs a closer zoom.

Visible overlays share one legend at the bottom centre. Click **Legend** to collapse or expand it. Your choice is retained as you change layers. Use **Sources** or a layer’s **Info** link to see its publisher, licence and interpretation. The [source catalogue](<docs/Source Catalogue.md>) documents the ten basemap options and 24 screening overlays. The [wind and solar notes](docs/RESOURCE-SOURCES.md) include the original raster sources, units and preparation records.

Grid symbols match across the map, layer picker and legend. Electrical stations use purple squares. Generation diamonds use blue for hydro, gold for solar, green for wind, brown for biomass and purple for nuclear. Power lines distinguish the published Hydro Line category from submerged lines, which are blue and dashed. Wind turbine triangles use orange for IEC Class I, blue for II, green for III, purple for S, and grey for unverified models or unresolved variants. The current model lookup matches 1,888 Class II, 70 Class III and 10 Class S records. It leaves 744 unverified, with zero verified Class I matches. Click a turbine for its published designation and specification link. The [IEC source lookup](data/public_sources/turbine-iec-classes.json) records the model matches and public manufacturer documents. These are model-specification matches, with individual installation certificates unverified.

Greenbelt specialty crops distinguish Holland Marsh and Niagara's tender fruit and grape area. Wetlands show six published types. ANSI colours distinguish Earth Science, Life Science and their candidate categories. Crown policy areas show ten named designations and an unspecified category. These live category images come from the existing public services, using the fields and render checks in the [public category styles](data/public_sources/public-layer-categories.json). They use POST requests to accommodate the services' URL limits. The live-source verifier checks the same renderer definitions.

Built-up areas, building footprints, airports, First Nation reserve areas and natural heritage systems have see-through fills with darker borders. Urban areas, airports and reserves use 35% fill opacity, buildings 60%, and natural heritage 32%. The basemap remains visible beneath the fills. Their legend swatches use the same colours and opacity.

This map supports regional screening for the Renewable Energy Zones capstone. Public hydro geography represents mapped lines and stations. The governing electrical capability, shared export constraints, planning designations, public and Indigenous engagement, local receptors and land tenure require site-level work. The public planning references in the map include the LT2 Window 2 guidance and the Ontario Energy Board’s distribution capacity viewer.

## Municipalities and agriculture

These layers appear first under **Municipalities & agriculture** in the overlay menu. Turn on the municipality or agricultural land-base checkbox to see filled polygons and a compact colour key along the bottom. Hover to see the overlapping selected planning layers together. Click to keep the details open and access the publisher records. Crop and soil layers fetch the value after the pointer settles at a visible zoom.

The municipality layer uses Geospatial Ontario land and island boundaries. Red represents a direct listing in Wind Concerns Ontario’s September 2025 compilation. Blue indicates no direct listing matched. A county listing appears separately in the details where applicable. Current council support is project-specific. Agricultural Land Base shows the 2018 Greater Golden Horseshoe footprint. The separate Greenbelt specialty crop layer adds the names Holland Marsh and Niagara Peninsula Tender Fruit and Grape Area. [Published wind-host list](https://www.windconcernsontario.ca/wp-content/uploads/2025/09/Unwilling-Hosts-September-2025.pdf) · [Ontario prime agriculture guidance](https://www.ontario.ca/page/prime-agricultural-areas)

## Basemap access

The builder embeds the same CARTO browser key used by the other IESO maps into the HTTPS tile URLs for Voyager, Dark Mode, Grey Light and Grey No Labels. It reads `assets/carto_basemaps.json` by default. To use a different configuration at build time, set `REZ_CARTO_KEY_FILE` to a JSON file with an `api_key` field or set `REZ_CARTO_KEY`.

Google Satellite loads directly inside the map using the HTTPS tile source from the Ontario Lines and Generation Map. If the tiles fail to load, the map offers a link to open the current view in Google Maps. An authorized `REZ_GOOGLE_MAPS_TILE_KEY` in the launcher environment selects the authenticated Maps Tiles API in the local viewer. Start a new local viewer after changing credentials.

## Build and refresh

The HTML is built with Folium and includes the local Leaflet library, Source Sans 3 fonts, header and verified snapshots. Use the Build REZ Screening Map launcher or run the following from this folder with Python 3.9 or later. Install the dependencies once in the chosen Python environment.

```sh
python3 -m pip install -r requirements.txt
python3 build_map.py
```

The launchers honor `MAP_PYTHON` and a project-local `.venv`. Use `--output /path/to/map.html` for a separate output. Check reproducibility by building into a temporary folder and comparing the output with the delivered HTML.

The prebuilt HTML and the local viewer do not need Folium. Only the builder needs the packages in `requirements.txt`. The viewer serves generated outputs on this computer. It can run another local port when the preferred one is occupied.

The public snapshots and their preparation records are in `data/snapshots/` and `data/provenance/`. Refresh intentionally because publisher records and services can change. Save the retrieved outputs and checksums together. If the official boundary changes, regenerate both resource PNGs against it.

- Grid and generation snapshots use the public REST queries in `tools/download_grid.py`. Run `python3 tools/download_grid.py /path/to/scratch ontario hydro_lines hydro_sites clean_generation wind_turbines`. Review the result before replacing the GeoJSON files and `grid_provenance.json`.
- Resource refresh uses `tools/prepare_wind.py` and `tools/prepare_solar.py`. Pass `--values-output` to refresh the numeric inspection grid alongside each display PNG. Run either with `--help` for arguments. Install the optional dependencies with `python3 -m pip install -r requirements-refresh.txt`.
- `tools/verify_live.py` probes the public tile and imagery services from `data/catalogue.json`. Run it with Python and the optional requirements. The script reports representative Ontario extents, received image content and publisher legends. HTTPS access is required.

For a planning data refresh, install `requirements-context.txt`. Run `tools/prepare_public_context.py` with a scratch output directory to fetch and prepare the three datasets from their publishers. Review the feature counts and copy the GeoJSON snapshots and provenance manifest together. `tools/extract_wco.py` extracts the dated publisher PDF and accepts official lower- and upper-tier boundary query responses for its join. Review name aliases and unmatched records each time the published list changes. The normal map build uses the bundled matched list, snapshots and Folium dependencies.

Leaflet is included locally under its [licence](assets/vendor/leaflet-LICENSE.txt). Ontario datasets carry the [Open Government Licence – Ontario](https://www.ontario.ca/page/open-government-licence-ontario), and federal datasets carry the [Open Government Licence – Canada](https://open.canada.ca/en/open-government-licence-canada), subject to layer-specific attribution. The map links to public IESO guidance and does not copy IESO geometry or request-gated data.
