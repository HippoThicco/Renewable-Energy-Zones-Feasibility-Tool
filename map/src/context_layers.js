// Land context polygons are noninteractive drawings. A shared hit test lets
// overlapping municipality and agriculture layers answer the same pointer.
const contextPolygonIndexes = new WeakMap();

function contextPolygonStyle(entry, feature) {
  const {key, categories} = entry.context;
  const value = feature.properties?.[key];
  const category = (Object.hasOwn(categories, value) ? categories[value] : categories.default)
    || {color: "#aab4ba", stroke: "#778591", opacity: 0.32};
  return {
    weight: 1,
    ...entry.style,
    fill: true,
    fillColor: category.color,
    color: category.stroke || category.color,
    fillOpacity: category.opacity ?? entry.style?.fillOpacity ?? 0.45
  };
}

function contextPolygonIndex(collection) {
  if (contextPolygonIndexes.has(collection)) return contextPolygonIndexes.get(collection);
  const grid = new Map();
  for (const feature of collection.features) {
    const {type, coordinates} = feature.geometry || {};
    const polygons = type === "Polygon" ? [coordinates] : type === "MultiPolygon" ? coordinates : [];
    for (const rings of polygons) {
      if (!rings[0] || rings[0].length < 3) continue;
      let west = Infinity, south = Infinity, east = -Infinity, north = -Infinity;
      for (const [longitude, latitude] of rings[0]) {
        west = Math.min(west, longitude);
        east = Math.max(east, longitude);
        south = Math.min(south, latitude);
        north = Math.max(north, latitude);
      }
      if (![west, south, east, north].every(Number.isFinite)) continue;
      const part = {feature, rings, west, south, east, north};
      for (let longitude = Math.floor(west); longitude <= Math.floor(east); longitude++) {
        for (let latitude = Math.floor(south); latitude <= Math.floor(north); latitude++) {
          const cell = longitude + "," + latitude;
          if (!grid.has(cell)) grid.set(cell, []);
          grid.get(cell).push(part);
        }
      }
    }
  }
  contextPolygonIndexes.set(collection, grid);
  return grid;
}

function contextRingContains(ring, longitude, latitude) {
  let inside = false;
  for (let index = 0, previous = ring.length - 1; index < ring.length; previous = index++) {
    const [ax, ay] = ring[previous];
    const [bx, by] = ring[index];
    const cross = (longitude - ax) * (by - ay) - (latitude - ay) * (bx - ax);
    if (Math.abs(cross) <= 1e-10 &&
        longitude >= Math.min(ax, bx) - 1e-10 && longitude <= Math.max(ax, bx) + 1e-10 &&
        latitude >= Math.min(ay, by) - 1e-10 && latitude <= Math.max(ay, by) + 1e-10) {
      return true;
    }
    if ((ay > latitude) !== (by > latitude) &&
        longitude < ax + (latitude - ay) * (bx - ax) / (by - ay)) {
      inside = !inside;
    }
  }
  return inside;
}

function contextFeaturesAt(latlng) {
  if (!Number.isFinite(latlng?.lat) || !Number.isFinite(latlng?.lng)) return [];
  const {lat, lng} = latlng;
  const cell = Math.floor(lng) + "," + Math.floor(lat);
  const hits = [];
  for (const entry of catalogue.layers) {
    if (!displayed.has(entry.id) || !entry.context || !entry.geojson) continue;
    const candidates = contextPolygonIndex(entry.geojson).get(cell) || [];
    for (const {feature, rings, west, south, east, north} of candidates) {
      if (lng < west || lng > east || lat < south || lat > north) continue;
      if (!contextRingContains(rings[0], lng, lat)) continue;
      let inHole = false;
      for (let index = 1; index < rings.length; index++) {
        if (contextRingContains(rings[index], lng, lat)) {
          inHole = true;
          break;
        }
      }
      if (inHole) continue;
      hits.push({entry, feature});
      break;
    }
  }
  return hits;
}

function installContextHover() {
  const container = map.getContainer();
  const onlineIds = new Set(["soil_cli", "crop_cover"]);
  const overlayControl = ".leaflet-control, .leaflet-popup";
  const onlineCache = new Map();
  const lookupDelay = 300;
  let tooltip;
  let pointer;
  let pointerFrame;
  let timer;
  let controller;
  let onlineKey;
  let onlineSections = [];
  let lastLocal = [];
  let lastOnline;
  let moving = false;
  let popupOpen = false;

  function hide() {
    if (tooltip && map.hasLayer(tooltip)) tooltip.remove();
  }

  function cancelLookup() {
    if (timer !== undefined) clearTimeout(timer);
    controller?.abort();
    timer = undefined;
    controller = undefined;
    onlineKey = undefined;
    onlineSections = [];
  }

  function clear() {
    pointer = undefined;
    if (pointerFrame !== undefined) cancelAnimationFrame(pointerFrame);
    pointerFrame = undefined;
    cancelLookup();
    hide();
  }

  function invalidate() {
    onlineCache.clear();
    clear();
  }

  function sameFeatures(a, b) {
    return a.length === b.length && a.every(({entry, feature}, index) =>
      entry === b[index].entry && feature === b[index].feature);
  }

  function paint() {
    if (!pointer) return;
    const local = contextFeaturesAt(pointer.latlng);
    if (!local.length && !onlineSections.length) {
      hide();
      return;
    }
    if (!tooltip) {
      tooltip = L.tooltip({
        direction: "auto",
        offset: [12, 0],
        interactive: false,
        opacity: 0.98,
        className: "context-hover-card"
      });
    }
    if (!sameFeatures(local, lastLocal) || onlineSections !== lastOnline) {
      const content = element("div", undefined, "context-hover-content");
      const sections = [
        ...local.map(({entry, feature}) => featureDetails(feature, entry)),
        ...onlineSections
      ];
      for (const {title, items, note} of sections) {
        const section = element("section", undefined, "context-hover-section");
        section.append(element("h3", title));
        if (items.length) {
          const list = element("dl");
          for (const {label, value} of items) {
            list.append(element("dt", label), element("dd", String(value)));
          }
          section.append(list);
        }
        if (note) section.append(element("p", note, "context-hover-note"));
        content.append(section);
      }
      tooltip.setContent(content);
      lastLocal = local;
      lastOnline = onlineSections;
    }
    tooltip.setLatLng(pointer.latlng);
    if (!map.hasLayer(tooltip)) tooltip.addTo(map);
  }

  function requestOnline() {
    const entries = catalogue.layers.filter(entry => onlineIds.has(entry.id) && displayed.has(entry.id));
    if (!entries.length) {
      if (onlineKey !== undefined) cancelLookup();
      return;
    }
    const latlng = pointer.latlng;
    const key = [map.getZoom(), latlng.lat.toFixed(5), latlng.lng.toFixed(5),
      ...entries.map(entry => entry.id)].join(",");
    if (key === onlineKey) return;
    cancelLookup();
    onlineKey = key;
    if (onlineCache.has(key)) {
      onlineSections = onlineCache.get(key);
      return;
    }

    timer = setTimeout(async () => {
      timer = undefined;
      if (moving || popupOpen || onlineKey !== key) return;
      const request = new AbortController();
      controller = request;
      try {
        const sections = await inspectPublicLayers(entries, latlng, map, request.signal);
        if (request.signal.aborted || onlineKey !== key) return;
        onlineSections = sections.filter(section => section.items?.length);
        if (onlineSections.length === entries.length) {
          if (onlineCache.size >= 64) onlineCache.delete(onlineCache.keys().next().value);
          onlineCache.set(key, onlineSections);
        }
        paint();
      } catch {
        // The map's click inspector remains available if a hover lookup fails.
      } finally {
        if (controller === request) controller = undefined;
      }
    }, lookupDelay);
  }

  map.on("mousemove", event => {
    if (moving || popupOpen || event.originalEvent?.target?.closest?.(overlayControl)) {
      clear();
      return;
    }
    pointer = event;
    if (pointerFrame !== undefined) return;
    pointerFrame = requestAnimationFrame(() => {
      pointerFrame = undefined;
      requestOnline();
      paint();
    });
  });
  map.on("movestart zoomstart dragstart", () => {
    moving = true;
    invalidate();
  });
  // Drag end can precede an inertial pan. Only moveend confirms a stable view.
  map.on("moveend", () => {
    moving = false;
    invalidate();
  });
  map.on("resize overlayadd overlayremove baselayerchange", invalidate);
  map.on("popupopen popupclose", event => {
    popupOpen = event.type === "popupopen";
    clear();
  });
  container.addEventListener("mouseleave", clear);
  container.addEventListener("mouseover", event => {
    if (event.target?.closest?.(overlayControl)) clear();
  });
}
