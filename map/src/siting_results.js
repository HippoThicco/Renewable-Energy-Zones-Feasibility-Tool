// Embedded local siting tiles. RGB stores a profile ID, never a suitability score.
const SitingResults = (() => {
  const statusNames = {1: "Excluded", 2: "Uncertain — missing evidence or review", 3: "Potentially buildable — passes mapped checks"};
  const defaultColors = {1: [202, 63, 65, 210], 2: [230, 172, 53, 172], 3: [35, 145, 95, 205]};
  const stateNames = {no: "Exclusion", unknown: "Missing or unverified evidence", conditional: "Review required", context: "Context / site follow-up"};
  const basisNames = {legal: "Applicable rule / planning review", procurement: "Procurement condition", study: "Study rule", context: "Context evidence"};

  function profileId(rgba, offset = 0) {
    return rgba[offset + 3] === 0 ? null : rgba[offset] * 65536 + rgba[offset + 1] * 256 + rgba[offset + 2];
  }

  function validBounds(bundle) {
    const b = bundle.boundsWGS84 || bundle.bounds;
    return Array.isArray(b) && b.length === 4 && b.every(Number.isFinite)
      && b[0] < b[2] && b[1] < b[3] ? b : null;
  }

  function contains(bundle, latlng) {
    const b = validBounds(bundle);
    return !b || (latlng.lng >= b[0] && latlng.lng <= b[2] && latlng.lat >= b[1] && latlng.lat <= b[3]);
  }

  function tileAddress(latlng, z, size = 256) {
    if (!Number.isFinite(latlng.lat) || !Number.isFinite(latlng.lng)
        || latlng.lat < -90 || latlng.lat > 90 || latlng.lng < -180 || latlng.lng > 180) return null;
    const n = 2 ** z, world = n * size;
    const lat = Math.max(-85.0511287798, Math.min(85.0511287798, latlng.lat)) * Math.PI / 180;
    const x = Math.max(0, Math.min(world - 1, Math.floor((latlng.lng + 180) / 360 * world)));
    const y = Math.max(0, Math.min(world - 1, Math.floor((1 - Math.asinh(Math.tan(lat)) / Math.PI) / 2 * world)));
    return {z, x: Math.floor(x / size), y: Math.floor(y / size), px: x % size, py: y % size};
  }

  function decodeEmbeddedPNG(encoded, size) {
    return new Promise((resolve, reject) => {
      if (typeof encoded !== "string" || !encoded.length
          || (encoded.includes(":") && !encoded.startsWith("data:image/png;base64,"))) {
        reject(new Error("Siting tile must be an embedded PNG"));
        return;
      }
      const image = new Image();
      image.onload = () => {
        try {
          if (image.naturalWidth !== size || image.naturalHeight !== size) throw new Error("Unexpected siting tile size");
          const canvas = document.createElement("canvas");
          canvas.width = canvas.height = size;
          const ctx = canvas.getContext("2d", {willReadFrequently: true});
          if (!ctx) throw new Error("Siting tile inspection unavailable");
          ctx.imageSmoothingEnabled = false;
          ctx.drawImage(image, 0, 0);
          resolve({width: size, height: size, data: ctx.getImageData(0, 0, size, size).data});
        } catch (error) { reject(error); }
        image.onload = image.onerror = null;
      };
      image.onerror = () => { image.onload = image.onerror = null; reject(new Error("Embedded siting tile unavailable")); };
      image.src = encoded.startsWith("data:") ? encoded : "data:image/png;base64," + encoded;
    });
  }

  function createStore(bundle, {decoder = decodeEmbeddedPNG, maxCache = 64} = {}) {
    const cache = new Map();
    const limit = Math.max(1, Math.min(256, Number(maxCache) || 64));
    const size = bundle.tileSize || 256;
    function read(technology, coords) {
      const tileKey = coords.z + "/" + coords.x + "/" + coords.y;
      const encoded = bundle.tiles?.[technology]?.[tileKey];
      if (encoded === undefined) return Promise.resolve(null);
      const key = technology + "/" + tileKey;
      if (cache.has(key)) {
        const current = cache.get(key);
        cache.delete(key); cache.set(key, current);
        return current;
      }
      const request = Promise.resolve().then(() => decoder(encoded, size));
      cache.set(key, request);
      while (cache.size > limit) cache.delete(cache.keys().next().value);
      request.catch(() => { if (cache.get(key) === request) cache.delete(key); });
      return request;
    }
    async function sample(technology, latlng) {
      if (!contains(bundle, latlng)) return {kind: "outside"};
      const at = tileAddress(latlng, bundle.maxNativeZoom ?? 9, size);
      if (!at) return {kind: "unavailable"};
      try {
        const decoded = await read(technology, at);
        // A missing/corrupt tile within the bounding rectangle is NOT an
        // absence claim. Only an encoded transparent native pixel is outside.
        if (!decoded) return {kind: "unavailable"};
        const id = profileId(decoded.data, (at.py * size + at.px) * 4);
        if (id === null) return {kind: "outside"};
        const profile = bundle.profiles?.[technology]?.[id];
        if (!profile || ![1, 2, 3].includes(profile.status)) return {kind: "unavailable"};
        return {kind: "result", profileId: id, profile};
      } catch { return {kind: "unavailable"}; }
    }
    return {bundle, read, sample, clear: () => cache.clear(), get cacheSize() { return cache.size; }};
  }

  function paintProfiles(decoded, profiles, colors = defaultColors) {
    const result = new Uint8ClampedArray(decoded.data.length);
    let invalid = 0;
    for (let i = 0; i < result.length; i += 4) {
      const id = profileId(decoded.data, i);
      if (id === null) continue;
      const status = profiles?.[id]?.status;
      if (![1, 2, 3].includes(status)) { invalid++; continue; }
      result.set(colors[status] || defaultColors[status], i);
    }
    return {data: result, invalid};
  }

  function createLayer(entry, options, store, reportStatus) {
    const bundle = store.bundle, size = bundle.tileSize || 256;
    const layer = new (L.GridLayer.extend({
      createTile(coords, done) {
        const tile = document.createElement("canvas");
        tile.width = tile.height = size;
        tile.className = "siting-grid-tile";
        tile.setAttribute("aria-hidden", "true");
        store.read(entry.siting, coords).then(decoded => {
          if (decoded) {
            const ctx = tile.getContext("2d");
            if (!ctx) throw new Error("Siting display unavailable");
            const painted = paintProfiles(decoded, bundle.profiles?.[entry.siting], bundle.colors);
            const pixels = ctx.createImageData(size, size);
            pixels.data.set(painted.data);
            ctx.imageSmoothingEnabled = false;
            ctx.putImageData(pixels, 0, 0);
            if (painted.invalid) reportStatus?.("Some saved results are unavailable.", "error");
          }
          done(null, tile);
        }).catch(error => {
          reportStatus?.("Saved results could not be displayed. Click for details.", "error");
          done(error, tile);
        });
        return tile;
      }
    }))({
      ...options, tileSize: size, minZoom: bundle.minZoom ?? 3,
      minNativeZoom: bundle.minZoom ?? 3, maxNativeZoom: bundle.maxNativeZoom ?? 9,
      maxZoom: 17, noWrap: true, keepBuffer: 1, updateWhenIdle: true,
      bounds: validBounds(bundle) ? [[validBounds(bundle)[1], validBounds(bundle)[0]], [validBounds(bundle)[3], validBounds(bundle)[2]]] : undefined,
    });
    return layer;
  }

  function safeURL(value) {
    if (typeof value !== "string") return null;
    try { const url = new URL(value); return ["http:", "https:"].includes(url.protocol) ? url.href : null; }
    catch { return null; }
  }

  function reasonInfo(bundle, technology, key) {
    const dictionary = bundle.reasonCatalog?.[technology] || {};
    const reason = Array.isArray(dictionary) ? dictionary.find(item => item.id === key || item.key === key) : dictionary[key];
    if (!reason) return {key, label: "A saved review reason needs its source record", state: "unknown", basis: "", links: [], evidenceText: "Reason record unavailable: " + key};
    const evidence = reason.evidence || {};
    const links = [], seen = new Set();
    function add(value, title) {
      const url = safeURL(typeof value === "string" ? value : value?.url || value?.source_url);
      if (!url || seen.has(url)) return;
      seen.add(url); links.push({url, title: title || value?.title || "Public source"});
    }
    add(evidence.source_url, evidence.title || "Dataset / evidence");
    for (const source of evidence.source_urls || []) add(source);
    for (const source of evidence.sources || []) add(source);
    for (const id of reason.source_ids || []) add(bundle.sources?.[id], bundle.sources?.[id]?.title);
    const facts = [];
    for (const [field, title] of [["data_date", "Data date"], ["publication_month", "Published"],
      ["effective_date", "Effective"], ["as_of_date", "Reviewed"], ["verified_current_as_of", "Current-status check"],
      ["decision_date", "Decision"], ["rule_identifier", "Rule"], ["geographic_or_project_scope", "Scope"]]) {
      if (evidence[field]) facts.push(title + ": " + String(evidence[field]));
    }
    if (evidence.note) facts.push(String(evidence.note));
    // Acquisition records are nested in the exported bundle. A retrieval date
    // is deliberately labelled as such; it is not the source's legal vintage.
    for (const input of evidence.inputs || []) {
      if (input.scope) facts.push("Source coverage: " + String(input.scope));
      if (input.retrieved_utc) facts.push("Retrieved: " + String(input.retrieved_utc).slice(0, 10));
      for (const limitation of input.limitations || []) facts.push(String(limitation));
    }
    if (!facts.length && !links.length) facts.push("No admitted evidence completes this check.");
    return {key, label: reason.label || key, state: reason.state,
      basis: basisNames[reason.basis] || reason.basis || "", links, evidenceText: [...new Set(facts)].join(" · ")};
  }

  async function inspect(store, entry, latlng) {
    const result = {title: entry.title, items: [], reasonDetails: []};
    const sample = await store.sample(entry.siting, latlng);
    if (sample.kind === "outside") {
      result.note = "Outside the analysed Ontario land at this location. This is not a siting decision.";
    } else if (sample.kind !== "result") {
      result.note = "The saved result is unavailable here. No siting conclusion can be made from a missing result.";
    } else {
      result.sitingStatus = sample.profile.status;
      result.items.push({label: "Siting result", value: sample.profile.status === 3 && store.bundle.assessmentLevel === "regional_preliminary"
        ? "Potentially buildable — no mapped regional conflict" : statusNames[sample.profile.status]});
      result.note = store.bundle.assessmentLevel === "regional_preliminary"
        ? "Regional screening candidate check. Green means no mapped regional conflict; site verification and approvals are still required. No scores."
        : "General Ontario siting screen. No scores. This is not project approval or a confirmed buildable site.";
      if (sample.profile.status === 1) result.note += " Other review needs remain recorded below.";
      result.reasonDetails = (sample.profile.reasons || []).map(key => reasonInfo(store.bundle, entry.siting, key));
      result.dueDiligence = store.bundle.dueDiligence?.[entry.siting] || [];
    }
    if (store.bundle.cellSizeM) result.items.push({label: "Screening scale", value: store.bundle.cellSizeM + " m analysis grid; zooming in does not add detail"});
    result.items.push({label: "Saved run", value: store.bundle.runId || "Unspecified"});
    if (store.bundle.matrixVersion) result.items.push({label: "Rules", value: store.bundle.matrixVersion});
    return result;
  }

  function configureLegend(layers, bundle) {
    for (const entry of layers.filter(item => item.type === "siting")) {
      entry.legendTitle = (entry.siting === "wind" ? "Wind" : "Solar") + " siting";
      entry.legend = [1, 2, 3].map(status => {
        const rgba = bundle.colors?.[status] || defaultColors[status];
        const label = status === 3 && bundle.assessmentLevel === "regional_preliminary"
          ? "Potentially buildable — no mapped regional conflict" : statusNames[status];
        return {label, color: "#" + rgba.slice(0, 3).map(v => v.toString(16).padStart(2, "0")).join(""),
          shape: "polygon", fillOpacity: rgba[3] / 255, strokeColor: "#ffffff"};
      });
      const green = Number(bundle.cellCounts?.[entry.siting]?.[3]);
      entry.legendNote = (green === 0 ? "No green candidates in this run. " : "Green candidates still need site verification. ")
        + "Amber marks missing regional evidence or local review. Red includes conservative footprint/corridor cells. Click for reasons.";
    }
  }

  function installControls({bundle, selector, summary, map, layers, groups}) {
    const entries = layers.filter(entry => entry.type === "siting");
    const label = selector?.closest("label");
    if (!bundle || !entries.length) { if (label) label.hidden = true; if (summary) summary.hidden = true; return null; }
    if (label) label.hidden = false;
    function sync() {
      const selected = entries.find(entry => map.hasLayer(groups[entry.id]));
      selector.value = selected?.siting || "";
      summary.hidden = !selected;
      if (!selected) return;
      const title = selected.siting === "wind" ? "Wind" : "Solar";
      const noGreen = Number(bundle.cellCounts?.[selected.siting]?.[3]) === 0;
      summary.textContent = title + " siting: " + (noGreen
        ? "no green areas yet. Amber needs evidence or review; red is excluded. Click for reasons."
        : "green has no mapped regional conflict; site verification remains. Amber needs review; red is excluded. Click for reasons.");
    }
    function select(technology) {
      for (const entry of entries) {
        const group = groups[entry.id], wanted = entry.siting === technology;
        if (!wanted && map.hasLayer(group)) map.removeLayer(group);
      }
      const selected = entries.find(entry => entry.siting === technology);
      if (selected && !map.hasLayer(groups[selected.id])) map.addLayer(groups[selected.id]);
      sync();
    }
    selector.addEventListener("change", () => select(selector.value));
    sync();
    return {sync, select};
  }

  return {profileId, tileAddress, createStore, paintProfiles, createLayer, inspect,
    configureLegend, installControls, reasonInfo, stateNames, statusNames};
})();
if (typeof module !== "undefined" && module.exports) module.exports = SitingResults;
