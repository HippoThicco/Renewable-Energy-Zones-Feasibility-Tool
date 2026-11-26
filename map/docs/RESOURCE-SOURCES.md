# Wind and solar resources

| Display layer | Official source and edition | Units and source grid | Licence |
| --- | --- | --- | --- |
| Mean wind speed at 100 m | Global Wind Atlas 4.0 Canada GeoTIFF. The modelling uses 2008–2017 ECMWF ERA5 reanalysis. [Download documentation](https://globalwindatlas.info/en/download/gis-files) · [Modelling method](https://globalwindatlas.info/en/about/method) · [Canada GeoTIFF API](https://globalwindatlas.info/api/gis/country/CAN/wind-speed/100) | m/s at 100 m above ground on 0.0025° calculation nodes, nominally 250 m | [CC BY 4.0 and Global Wind Atlas terms](https://globalwindatlas.info/about/TermsOfUse) |
| Global horizontal irradiation | Natural Resources Canada’s Daily Average Solar Irradiance on Tilted Surfaces for All of Canada, 1998–2022. Use horizontal-surface raster H+00_S+00, band 1, the annual average across days. [Catalogue](https://open.canada.ca/data/dataset/1ab9f334-1e24-468b-bdc5-c086b3c19c8a) · [GeoTIFF ZIP](https://ftp.maps.canada.ca/pub/nrcan_rncan/Solar-energy_Energie-solaire/average%20daily%20insolation/GeoTIFFs/NRCan_Canada_Daily-Average_Insolation_1998-2022_H+00_S+00.tif.aux.zip) | kWh/m²/day on a 0.1° grid, nominally 10 km | [Open Government Licence – Canada](https://open.canada.ca/en/open-government-licence-canada) |

Wind shows the long-term strength of the wind resource at a reference height. Project energy estimates also need a turbine power curve and assumptions about hub height, losses and availability. Solar shows incoming energy on a horizontal plane. Project electric yield also depends on plant orientation and design, temperature, snow, losses and the AC output boundary. Use both for regional screening. For an hourly generation model, derive compatible hourly production profiles over a common weather period. Missing resource pixels are transparent.

## Credits

The wind layer uses Global Wind Atlas 4.0 data from the Technical University of Denmark (DTU), which develops, owns and operates the free application. GWA 4.0 was released in partnership with the World Bank Group using Vortex data and funding from the Energy Sector Management Assistance Program (ESMAP). The data were cropped, resampled, projected, clipped and recoloured for this map. [Global Wind Atlas](https://globalwindatlas.info/) · [Davis et al., 2023](https://doi.org/10.1175/BAMS-D-21-0075.1)

The solar layer contains information licensed under the Open Government Licence – Canada. Data are from Natural Resources Canada. The annual horizontal-surface band was reprojected, clipped and recoloured for this map. [Publisher record](https://open.canada.ca/data/dataset/1ab9f334-1e24-468b-bdc5-c086b3c19c8a)

## Verification and preparation

The Global Wind Atlas API redirected to a working, ranged Canada Cloud Optimized GeoTIFF on 18 November 2026. The national download is 1,292,765,109 bytes. The display preparation uses HTTP byte-range reads for the Ontario window. The provider returned object ETag `e1adc0897206c05143889d1aab1225bd-39`. The GeoTIFF has 37,340 × 15,988 float32 pixels, 512 × 512 blocks, seven internal overviews and NaN nodata. An official Ontario display-boundary mask is applied after projection.

The Natural Resources Canada ZIP returned HTTP 200 on 18 November 2026 with 23,310,842 bytes and SHA-256 `b8ef59e89b56d5dfe39e7bbba5748f6386bda88173fadf266e74a4b065061e08`. It contains a 891 × 450 float64 GeoTIFF with 13 bands, NaN nodata and a south-up geographic transform. The working file was checked using read samples from central, southern and northern Ontario. The Ontario mask is the same one used for wind.

The PNGs use identical EPSG:3857 display extents with 1,660 × 1,900 pixels. Leaflet bounds in latitude and longitude are southwest 41.6°, −95.25° and northeast 57.05°, −74.3°. Interpolated display colours saturate at the ramp endpoints. Source accuracy does not increase with map zoom. The mask and the display statistics and checksums are recorded in the companion JSON files.

The two rebuild scripts use Python 3, NumPy, Pillow and rasterio. Pass the project’s Ontario EPSG:4326 FeatureCollection via `--boundary`. The optional `--height` controls display height and computes the corresponding width. Retrieve the solar ZIP using the official GeoTIFF link above before running its script. The wind builder reads the public CDN directly and needs an internet connection on rebuild.

## Click inspection

The map also embeds numerical wind and solar grids from the same clipped, reprojected pixels as the display previews. The map samples the clicked grid cell directly. The readout uses 0.1 m/s for wind and 0.01 kWh/m²/day for GHI. The values are resampled regional screening estimates and their accuracy depends on the original source resolution and climatology. The numerical grids preserve values beyond the display colour ramp and use the original nodata mask. Checksums and encoding details are stored in the raster provenance JSON files. The optional `--values-output` arguments regenerate those grids.
