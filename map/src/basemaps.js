async function configureBasemaps() {
  const status = document.getElementById("base-status");
  const logo = document.getElementById("google-maps-logo");
  const viewport = document.querySelector(".map-viewport");
  const basemaps = new Map(catalogue.basemaps.map(entry => [baseLayers[entry.id].group, entry]));
  const grey = catalogue.basemaps.find(entry => entry.default);
  let current = grey;
  let copyright = "";
  let googleRequest;
  let access = {};
  const localViewer = location.protocol === "http:" && ["localhost", "127.0.0.1"].includes(location.hostname);

  function message(text = "") {
    status.textContent = text;
    status.hidden = !text;
  }

  function addGoogleMapsLink() {
    const satellite = link("Open Google Maps in satellite view ↗", "https://www.google.com/maps/");
    function updateLink() {
      const center = map.getCenter();
      const params = new URLSearchParams({
        api: 1, map_action: "map", basemap: "satellite",
        center: center.lat.toFixed(5) + "," + center.lng.toFixed(5), zoom: Math.round(map.getZoom())
      });
      satellite.href = "https://www.google.com/maps/@?" + params;
    }
    updateLink();
    satellite.addEventListener("click", updateLink);
    status.append(satellite);
  }

  function watchTiles(tile, entry) {
    let failed = false;
    let lastWarning = "";
    tile.on("loading", () => { failed = false; });
    tile.on("tileerror", () => { failed = true; });
    tile.on("load", () => {
      if (entry !== current) return;
      if (failed) {
        const hasImagery = [...(tile.getContainer()?.querySelectorAll("img") || [])].some(img => img.complete && img.naturalWidth > 0);
        lastWarning = hasImagery ? "Some " + entry.title + " tiles are unavailable." : entry.title + " tiles are currently unavailable.";
        message(lastWarning);
        if (entry.provider === "google") addGoogleMapsLink();
      } else if (lastWarning && status.firstChild?.textContent === lastWarning) {
        message();
        lastWarning = "";
      }
    });
  }

  function googleCredits(text = "") {
    if (copyright) map.attributionControl.removeAttribution(copyright);
    copyright = text ? element("span", text).outerHTML : "";
    if (copyright) map.attributionControl.addAttribution(copyright);
    viewport.classList.toggle("google-imagery", Boolean(text));
    logo.hidden = !text;
  }

  async function updateGoogleViewport() {
    if (current.provider !== "google" || !access.google) return;
    const {group, tile} = baseLayers[current.id];
    googleRequest?.abort();
    const request = new AbortController();
    googleRequest = request;
    const bounds = map.getBounds();
    const params = new URLSearchParams({
      zoom: Math.round(map.getZoom()),
      north: Math.min(bounds.getNorth(), 90),
      south: Math.max(bounds.getSouth(), -90),
      east: Math.min(bounds.getEast(), 180),
      west: Math.max(bounds.getWest(), -180)
    });
    try {
      const response = await fetch("/_map_basemap/google/copyright?" + params, {
        signal: AbortSignal.any([request.signal, AbortSignal.timeout(15000)])
      });
      if (!response.ok) throw new Error("Attribution unavailable");
      const data = await response.json();
      if (request.signal.aborted || current.provider !== "google") return;
      googleCredits(data.copyright);
      if (!group.hasLayer(tile)) group.addLayer(tile);
      if (status.textContent === "Loading Google Satellite…" || status.textContent.startsWith("Google Satellite attribution")) {
        message();
      }
    } catch {
      if (request.signal.aborted) return;
      group.removeLayer(tile);
      googleCredits();
      message("Google Satellite attribution could not load. Check the configured key or change basemap.");
    }
  }

  for (const entry of catalogue.basemaps) watchTiles(baseLayers[entry.id].tile, entry);

  if (localViewer) {
    try {
      const response = await fetch("/_map_basemap/status", {signal: AbortSignal.timeout(2000)});
      if (response.ok) access = await response.json();
    } catch {
      // Google Satellite can use its direct tiles in the standalone map.
    }
  }

  for (const entry of catalogue.basemaps) {
    const {group, tile} = baseLayers[entry.id];
    if (entry.provider === "google") {
      if (access.google) {
        tile.setUrl(entry.authenticatedTemplate);
        tile.options.attribution = "Google Maps";
      } else {
        group.addLayer(tile);
      }
    }
  }
  function onBasemapChange(event) {
    const entry = basemaps.get(event.layer);
    if (!entry) return;
    decorateLayersMenu();
    if (current.provider === "google" && access.google && entry !== current) {
      googleRequest?.abort();
      const {group, tile} = baseLayers[current.id];
      group.removeLayer(tile);
      googleCredits();
    }
    current = entry;
    message(current.provider === "google" && access.google ? "Loading Google Satellite…" : "");
    updateGoogleViewport();
  }
  map.on("baselayerchange", onBasemapChange);
  const selected = [...basemaps.keys()].find(group => map.hasLayer(group));
  if (selected && selected !== baseLayers[grey.id].group) onBasemapChange({layer: selected});
  map.on("moveend", updateGoogleViewport);
}

configureBasemaps();
