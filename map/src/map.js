"use strict";

const catalogue = JSON.parse(document.getElementById("catalogue").textContent);
const byId = new Map(catalogue.layers.map(layer => [layer.id, layer]));
const displayed = new Map();
const statusLabels = new Map();
const statuses = new Map();
const sources = document.getElementById("sources");
const layersMenu = layerControl.getContainer();
const settings = document.getElementById("layer-settings");
const sourceList = document.getElementById("source-list");
const referenceList = document.getElementById("reference-list");
const opacity = document.getElementById("opacity");
const opacityRow = document.getElementById("opacity-row");
const resourceNote = document.getElementById("resource-note");
const coordinates = document.getElementById("coordinates");
const legend = document.getElementById("map-legend");
const legendContent = document.getElementById("legend-content");
const sitingStore = catalogue.sitingBundle ? SitingResults.createStore(catalogue.sitingBundle) : null;
let sitingControls;
if (sitingStore) SitingResults.configureLegend(catalogue.layers, catalogue.sitingBundle);
let resource = "";

map.attributionControl.setPrefix(false);
L.control.scale({imperial: false, position: "bottomleft"}).addTo(map);
const zoom = L.control.zoom({position: "topright"}).addTo(map);
layersMenu.before(zoom.getContainer());
map.getContainer().setAttribute("aria-label", "Ontario map");

const ontarioBoundary = catalogue.focus;
const ontarioFocusPane = map.createPane("ontario-focus");
ontarioFocusPane.style.zIndex = "450";
ontarioFocusPane.style.pointerEvents = "none";
const ontarioFocusOptions = {
  pane: "ontario-focus",
  renderer: L.svg({pane: "ontario-focus"}),
  interactive: false
};
const provinceRings = [];
for (const {geometry} of ontarioBoundary.geojson.features) {
  const polygons = geometry.type === "MultiPolygon" ? geometry.coordinates : [geometry.coordinates];
  for (const polygon of polygons) {
    for (const ring of polygon) provinceRings.push(ring.map(([lon, lat]) => [lat, lon]));
  }
}
// All Ontario rings cut out of the shaded world polygon under the even-odd fill rule.
const outsideOntario = L.polygon([], {
  ...ontarioFocusOptions, attribution: ontarioBoundary.credit,
  stroke: false, fillColor: "#080e17", fillOpacity: 0.65, fillRule: "evenodd"
}).addTo(map);
function updateOntarioFocus() {
  const view = map.getBounds();
  const west = Math.min(-180, view.getWest() - 360);
  const east = Math.max(180, view.getEast() + 360);
  const world = [[85.05112878, west], [85.05112878, east], [-85.05112878, east], [-85.05112878, west]];
  outsideOntario.setLatLngs([world, ...provinceRings]);
}
updateOntarioFocus();
map.on("moveend zoomend resize", updateOntarioFocus);

const regions = {
  ontario: [[41.55, -95.35], [57.03, -74.24]],
  southwest: [[41.65, -83.20], [45.35, -79.45]],
  central: [[43.25, -82.1], [46.65, -77.55]],
  east: [[43.94, -80.02], [46.1, -74.23]],
  north: [[46.1, -95.27], [57.03, -79.2]],
  pilot_wd: [[43.69, -80.76], [44.31, -79.99]],
  pilot_huntsville: [[45.275, -79.29], [45.378, -79.145]]
};

function fitRegion(id) {
  map.fitBounds(regions[id], {paddingTopLeft: [19, 38], paddingBottomRight: [19, 29], animate: false});
}

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function link(title, url) {
  const node = element("a", title);
  node.href = url;
  node.target = "_blank";
  node.rel = "noopener noreferrer";
  return node;
}

function showSource(id) {
  if (!sources.open) sources.showModal();
  if (!id) return;
  const card = document.getElementById("source-" + id);
  card.open = true;
  card.scrollIntoView({block: "nearest"});
  card.querySelector("summary").focus({preventScroll: true});
}

function sourceCard(entry) {
  const card = element("details", undefined, "source");
  card.id = "source-" + entry.id;
  const details = [entry.license, entry.vintage, entry.scale].filter(Boolean).join(" · ");
  const links = element("p", undefined, "links");
  if (entry.source) links.append(link(entry.type === "reference" ? "Official reference ↗" : "Publisher record ↗", entry.source));
  if (entry.endpoint) links.append(link("Data endpoint ↗", entry.endpoint));
  for (const source of entry.relatedSources || []) links.append(link(source.title + " ↗", source.url));
  card.append(element("summary", entry.title), element("p", entry.publisher, "publisher"));
  if (details) card.append(element("p", details, "meta"));
  card.append(element("p", entry.note));
  if (entry.check) card.append(element("p", entry.check, "meta"));
  if (links.childElementCount) card.append(links);
  return card;
}

const pointSymbolShapes = {
  square: [[-1, -1], [1, -1], [1, 1], [-1, 1]],
  diamond: [[0, -1], [1, 0], [0, 1], [-1, 0]],
  triangle: [[0, -1], [1, 1], [-1, 1]]
};

// Use the same pixel-sized shapes with Leaflet's canvas and SVG renderers.
class GridPointMarker extends L.CircleMarker {
  _updatePath() {
    const {x, y} = this._point;
    this._parts = [pointSymbolShapes[this.options.shape].map(([dx, dy]) =>
      L.point(x + dx * this._radius, y + dy * this._radius))];
    this._renderer._updatePoly(this, true);
  }

  _containsPoint(point) {
    return L.Polygon.prototype._containsPoint.call(this, point);
  }
}

function applySymbol(node, part) {
  if (part.image) {
    node.style.backgroundImage = "url(" + part.image + ")";
  } else if (pointSymbolShapes[part.shape]) {
    node.style.width = "12px";
    node.style.height = "12px";
    node.style.background = part.color;
    node.style.clipPath = "polygon(" + pointSymbolShapes[part.shape]
      .map(([x, y]) => (x + 1) * 50 + "% " + (y + 1) * 50 + "%").join(", ") + ")";
  } else if (part.shape === "line") {
    node.style.height = "2px";
    node.style.background = part.dashArray
      ? "repeating-linear-gradient(to right, " + part.color + " 0 4px, transparent 4px 8px)"
      : part.color;
  } else if (part.shape === "outline") {
    node.style.border = "1.5px solid " + part.color;
  } else if (part.shape === "point") {
    node.style.width = "8px";
    node.style.height = "8px";
    node.style.margin = "0 2.5px";
    node.style.borderRadius = "50%";
    node.style.background = part.color;
  } else if (part.shape === "polygon") {
    const alpha = Math.round(255 * part.fillOpacity).toString(16).padStart(2, "0");
    node.style.background = part.color + alpha;
    node.style.border = "1px solid " + part.strokeColor;
  } else if (part.color) {
    node.style.background = part.color;
  }
}

function renderCatalogue() {
  document.getElementById("catalogue-note").textContent =
    "Publisher and access checked " + catalogue.checked + ". Open a layer to see its licence, source and screening limits.";
  for (const entry of catalogue.layers) sourceList.append(sourceCard(entry));
  for (const entry of catalogue.basemaps) {
    document.getElementById("basemap-sources").append(sourceCard(entry));
  }
  referenceList.append(sourceCard(catalogue.focus));
  for (const entry of catalogue.references) referenceList.append(sourceCard(entry));
}

function setStatus(entry, message = "", kind = "") {
  statuses.set(entry.id, [message, kind]);
  const status = statusLabels.get(entry.id);
  if (status) {
    status.textContent = message;
    status.dataset.status = kind;
  }
  if (entry.resource && resource === entry.resource) {
    resourceNote.textContent = [entry.short, message].filter(Boolean).join(" · ");
    resourceNote.dataset.status = kind;
  }
}

function renderLegend(visible) {
  const sections = [];
  const singleSymbols = element("div", undefined, "legend-swatches");
  for (const entry of visible) {
    const {context, ramp: scale, legend: parts = []} = entry;
    if (!parts.length && !scale) continue;

    const hasHeading = context || scale || parts.length > 1;
    const section = hasHeading ? element("section") : singleSymbols;
    if (hasHeading) section.append(element("h3", context?.legendTitle || entry.legendTitle || entry.title));
    if (scale?.colors) {
      const ramp = element("div", undefined, "legend-ramp");
      ramp.style.background = "linear-gradient(to right, " + scale.colors.join(", ") + ")";
      const range = element("div", undefined, "legend-range");
      range.append(element("span", scale.min), element("span", scale.max));
      section.append(ramp, range);
    }
    if (scale?.image) {
      const img = element("img", undefined, "legend-image");
      img.src = scale.image;
      img.alt = scale.alt || "Publisher legend";
      section.append(img);
    }

    const swatches = hasHeading ? element("div", undefined, "legend-swatches") : singleSymbols;
    for (const part of parts) {
      const row = element("div", undefined, "legend-row");
      const swatch = element("span", "", "legend-key");
      applySymbol(swatch, part);
      row.append(swatch, element("span", part.label || entry.title));
      swatches.append(row);
    }
    if (hasHeading) {
      if (parts.length) section.append(swatches);
      const note = context?.legendNote || entry.legendNote;
      if (note) section.append(element("p", note));
      sections.push(section);
    }
  }
  if (singleSymbols.childElementCount) sections.push(singleSymbols);
  legendContent.replaceChildren(...sections);
  legend.hidden = !sections.length;
}

function geojsonLayer(entry, {attribution, ...options}) {
  const pathOptions = {...options, ...entry.style, interactive: !entry.context && Boolean(entry.fields), bubblingMouseEvents: false};
  const shape = entry.legend?.[0]?.shape;
  function featureStyle(feature) {
    if (entry.context) return {...pathOptions, ...contextPolygonStyle(entry, feature)};
    const symbol = entry.classField && (entry.legend.find(part =>
      part.value === feature.properties?.[entry.classField]) || entry.legend.find(part => part.default));
    return {
      ...pathOptions,
      fillColor: symbol?.color || pathOptions.fillColor,
      color: symbol?.shape === "line" ? symbol.color : (symbol?.strokeColor || pathOptions.color),
      fillOpacity: symbol?.fillOpacity ?? pathOptions.fillOpacity,
      dashArray: symbol?.dashArray || pathOptions.dashArray
    };
  }
  const layer = L.geoJSON(entry.geojson, {
    ...options,
    style: featureStyle,
    pointToLayer: (feature, point) => {
      const markerOptions = {...featureStyle(feature), shape};
      return pointSymbolShapes[shape]
        ? new GridPointMarker(point, markerOptions)
        : L.circleMarker(point, markerOptions);
    },
    onEachFeature: (feature, featureLayer) => {
      if (!pathOptions.interactive) return;
      featureLayer.bindTooltip(element("span", featureHover(feature, entry)), {sticky: true});
      featureLayer.on("click", event => {
        // Canvas paths dispatch a Leaflet click and can also bubble a native map click.
        L.DomEvent.stopPropagation(event);
        event.originalEvent?.stopPropagation();
        inspectLocation(event.latlng, {feature, entry});
      });
    }
  });
  // The publisher credit belongs to the collection, rather than each individual path.
  layer.options.attribution = attribution;
  return layer;
}

function exportViewport() {
  const size = map.getSize();
  if (!size.x || !size.y) return null;
  const padding = size.multiplyBy(0.18).round();
  const dimensions = size.add(padding.multiplyBy(2));
  const ratio = Math.min(1, 1280 / Math.max(dimensions.x, dimensions.y));
  const bounds = L.latLngBounds(
    map.containerPointToLatLng(padding.multiplyBy(-1)),
    map.containerPointToLatLng(size.add(padding))
  );
  return {
    bounds,
    zoom: map.getZoom(),
    width: Math.max(1, Math.round(dimensions.x * ratio)),
    height: Math.max(1, Math.round(dimensions.y * ratio))
  };
}

function exportUrl(entry, viewport) {
  const {bounds, width, height} = viewport;
  const projection = L.CRS.EPSG3857;
  const leftBottom = projection.project(bounds.getSouthWest());
  const rightTop = projection.project(bounds.getNorthEast());
  const bbox = [leftBottom.x, leftBottom.y, rightTop.x, rightTop.y].join(",");
  if (entry.type === "wms") {
    const params = new URLSearchParams({
      service: "WMS", request: "GetMap", version: "1.3.0", layers: entry.layerName,
      styles: entry.styleName || "", crs: "EPSG:3857", bbox, width, height,
      format: "image/png", transparent: true
    });
    return entry.service + (entry.service.includes("?") ? "&" : "?") + params;
  }
  const params = {
    bbox, bboxSR: 3857, imageSR: 3857, size: [width, height].join(","),
    format: "png32", transparent: true, f: "image"
  };
  if (entry.type === "arcgis") {
    params.layers = "show:" + entry.sublayers.join(",");
    if (entry.dynamicLayers) params.dynamicLayers = JSON.stringify(entry.dynamicLayers);
    if (entry.where) params.layerDefs = JSON.stringify(entry.where);
  }
  if (entry.renderingRule) params.renderingRule = JSON.stringify(entry.renderingRule);
  return entry.service + (entry.type === "imageServer" ? "/exportImage?" : "/export?") + new URLSearchParams(params);
}

function watchTiles(layer, entry) {
  let errored = false;
  layer.on("loading", () => {
    errored = false;
    setStatus(entry, "Loading…");
  });
  layer.on("tileerror", () => { errored = true; });
  layer.on("load", () => {
    if (errored) setStatus(entry, "Some map tiles are unavailable.", "error");
    else setStatus(entry);
  });
  return layer;
}

function exportLayer(entry, options) {
  const group = L.layerGroup();
  const order = catalogue.layers.indexOf(entry) + 1;
  let active;
  let pending;

  function cancelPending() {
    if (!pending) return;
    clearTimeout(pending.timer);
    pending.controller?.abort();
    if (pending.objectUrl) URL.revokeObjectURL(pending.objectUrl);
    pending.image.onload = pending.image.onerror = null;
    pending.image.removeAttribute("src");
    pending = null;
  }

  function coversView(viewport) {
    return viewport?.zoom === map.getZoom() && viewport.bounds.contains(map.getBounds());
  }

  group.updateViewport = () => {
    if (coversView(active)) {
      cancelPending();
      if (statuses.get(entry.id)?.[1] === "error") setStatus(entry);
      return;
    }
    if (coversView(pending)) return;
    cancelPending();
    const viewport = exportViewport();
    if (!viewport) return;
    const image = new Image();
    const request = {...viewport, image};
    pending = request;
    if (!active) setStatus(entry, "Loading…");
    image.onload = () => {
      if (pending !== request) return;
      clearTimeout(request.timer);
      if (request.objectUrl) URL.revokeObjectURL(request.objectUrl);
      pending = null;
      if (!map.hasLayer(group) || !coversView(request)) return;
      // A detached image loads at the new bounds before replacing the visible image.
      const overlay = L.imageOverlay(image, request.bounds, {...options, zIndex: order}).addTo(group);
      if (active) group.removeLayer(active.overlay);
      active = {...viewport, overlay};
      setStatus(entry);
    };
    const fail = () => {
      if (pending !== request) return;
      cancelPending();
      const message = active
        ? "Public service unavailable for this view. Recent imagery is still displayed."
        : "Public service unavailable. Pan or zoom to retry.";
      setStatus(entry, message, "error");
    };
    image.onerror = fail;
    request.timer = setTimeout(fail, 12000);
    const url = exportUrl(entry, viewport);
    if (entry.dynamicLayers) {
      const endpoint = new URL(url);
      request.controller = new AbortController();
      // POST keeps detailed category renderers within the public service's URL limits.
      fetch(endpoint.origin + endpoint.pathname, {
        method: "POST", body: endpoint.searchParams, credentials: "omit", signal: request.controller.signal
      }).then(response => {
        if (!response.ok) throw new Error("Publisher image unavailable");
        return response.blob();
      }).then(blob => {
        if (pending !== request) return;
        request.objectUrl = URL.createObjectURL(blob);
        image.src = request.objectUrl;
      }).catch(() => {
        if (pending === request) fail();
      });
    } else {
      image.src = url;
    }
  };

  group.on("add", group.updateViewport);
  group.on("remove", cancelPending);
  return group;
}

function buildOverlay(entry) {
  const options = {
    pane: entry.pane,
    attribution: entry.credit,
    opacity: entry.resource ? Number(opacity.value) / 100 : (entry.opacity ?? 1),
    interactive: false
  };
  if (entry.type === "siting") {
    if (!sitingStore) return L.layerGroup();
    return SitingResults.createLayer(entry, options, sitingStore, (message, kind) => setStatus(entry, message, kind));
  }
  if (entry.type === "geojson") return geojsonLayer(entry, options);
  if (entry.type === "raster") return L.imageOverlay(entry.image, entry.bounds, options);
  if (entry.type === "tile") {
    return watchTiles(L.tileLayer(entry.template, {...options, noWrap: true,
      minNativeZoom: entry.minNativeZoom, maxNativeZoom: entry.maxNativeZoom}), entry);
  }
  return exportLayer(entry, options);
}

function updateExports() {
  for (const layer of displayed.values()) layer.updateViewport?.();
}

function syncLayers() {
  const chosen = catalogue.layers.filter(entry => map.hasLayer(layerGroups[entry.id]));
  for (const [id, [message]] of statuses) {
    if (message && !map.hasLayer(layerGroups[id])) setStatus(byId.get(id));
  }
  resource = chosen.find(entry => entry.resource)?.resource || "";
  const visible = chosen.filter(entry => !entry.minZoom || map.getZoom() >= entry.minZoom);
  const visibleIds = new Set(visible.map(entry => entry.id));
  for (const [id, layer] of displayed) {
    if (visibleIds.has(id)) continue;
    layerGroups[id].removeLayer(layer);
    displayed.delete(id);
    setStatus(byId.get(id));
  }
  for (const entry of chosen) {
    if (!visibleIds.has(entry.id)) {
      setStatus(entry, "Zoom in to display this layer.");
      continue;
    }
    if (displayed.has(entry.id)) continue;
    setStatus(entry);
    const layer = buildOverlay(entry).addTo(layerGroups[entry.id]);
    displayed.set(entry.id, layer);
  }
  const resourceEntry = chosen.find(entry => entry.resource);
  if (resourceEntry) setStatus(resourceEntry, ...(statuses.get(resourceEntry.id) || []));
  opacityRow.hidden = resource === "";
  resourceNote.hidden = resource === "";
  renderLegend(visible);
  sitingControls?.sync();
}

document.getElementById("open-sources").addEventListener("click", () => showSource());
// Synchronize resource checkboxes before Leaflet processes the clicked layer.
layersMenu.addEventListener("click", event => {
  const input = event.target;
  if (input.type !== "checkbox" || !input.checked) return;
  const layerId = input.closest("label").querySelector(".rez-layer-name")?.dataset.layer;
  const selected = byId.get(layerId);
  const family = selected?.siting ? "siting" : selected?.resource ? "resource" : "";
  if (!family) return;
  for (const node of layersMenu.querySelectorAll(".rez-layer-name")) {
    const entry = byId.get(node.dataset.layer);
    if (entry.id !== layerId && entry[family]) node.closest("label").querySelector("input").checked = false;
  }
}, true);
let overlaySyncPending = false;
map.on("overlayadd overlayremove", event => {
  if (event.type === "overlayadd") {
    const selected = catalogue.layers.find(entry => entry.siting && layerGroups[entry.id] === event.layer);
    if (selected) {
      for (const entry of catalogue.layers) {
        if (entry.siting && entry.id !== selected.id && map.hasLayer(layerGroups[entry.id])) map.removeLayer(layerGroups[entry.id]);
      }
    }
  }
  if (overlaySyncPending) return;
  overlaySyncPending = true;
  queueMicrotask(() => {
    overlaySyncPending = false;
    if (locationInspection) map.closePopup(locationInspection.popup);
    decorateLayersMenu();
    syncLayers();
  });
});
opacity.addEventListener("input", () => {
  const entry = catalogue.layers.find(layer => layer.resource && layer.resource === resource);
  if (entry) displayed.get(entry.id)?.setOpacity(Number(opacity.value) / 100);
});

document.getElementById("ontario-view").addEventListener("click", () => {
  document.getElementById("region").value = "";
  fitRegion("ontario");
});
document.getElementById("region").addEventListener("change", event => fitRegion(event.target.value || "ontario"));
map.on("click", event => inspectLocation(event.latlng));

renderCatalogue();
sitingControls = SitingResults.installControls({bundle: catalogue.sitingBundle,
  selector: document.getElementById("siting-selector"), summary: document.getElementById("siting-summary"),
  map, layers: catalogue.layers, groups: layerGroups});
installContextHover();
installLayerPanel();
installCoordinateSearch();
settings.hidden = false;

fitRegion("ontario");
let synchronizedZoom = map.getZoom();
let exportTimer;
map.on("movestart", () => clearTimeout(exportTimer));
map.on("moveend", () => {
  const zoom = map.getZoom();
  if (zoom !== synchronizedZoom) {
    synchronizedZoom = zoom;
    syncLayers();
  }
  clearTimeout(exportTimer);
  exportTimer = setTimeout(updateExports, 120);
});
new ResizeObserver(() => map.invalidateSize({pan: false, debounceMoveend: true})).observe(map.getContainer());
syncLayers();
