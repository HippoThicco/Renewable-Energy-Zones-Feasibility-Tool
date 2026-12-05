const resourceCanvases = new Map();
const inspectableServices = new Set(["arcgis", "imageServer", "wms"]);
let locationInspection;

function featureDetails(feature, entry) {
  const items = Object.entries(entry.fields || {}).flatMap(([key, label]) => {
    const value = feature.properties?.[key];
    return value === undefined || value === null || value === "" ? [] : [{label, value}];
  });
  return {title: entry.title, items, specificationSource: feature.properties?.iec_source};
}

function featureHover(feature, entry) {
  const properties = feature.properties || {};
  const title = properties.name || properties.source_description || properties.type || entry.title;
  const category = properties.iec_label || properties[entry.classField];
  return category && category !== title ? title + " · " + category : title;
}

function inspectionSection(section) {
  const result = element("section", undefined, "inspection-section");
  result.append(element("h3", section.title));
  if (section.note) result.append(element("p", section.note, "inspection-note"));
  if (section.items?.length) {
    const list = element("dl");
    for (const {label, value} of section.items) {
      list.append(element("dt", label), element("dd", String(value)));
    }
    result.append(list);
  }
  if (section.sitingStatus) result.dataset.sitingStatus = String(section.sitingStatus);
  if (section.reasonDetails?.length) {
    result.append(element("h4", "Reasons and remaining checks"));
    const reasons = element("ul", undefined, "siting-reasons");
    for (const reason of section.reasonDetails) {
      const item = element("li");
      item.append(element("span", reason.label));
      const detail = element("details", undefined, "siting-evidence");
      detail.append(element("summary", [SitingResults.stateNames[reason.state] || "Review", reason.basis].filter(Boolean).join(" · ")));
      if (reason.evidenceText) detail.append(element("p", reason.evidenceText, "inspection-note"));
      for (const source of reason.links) detail.append(link(source.title + " ↗", source.url));
      item.append(detail); reasons.append(item);
    }
    result.append(reasons);
  }
  if (section.dueDiligence?.length) {
    const remaining = element("details", undefined, "siting-evidence");
    remaining.append(element("summary", "Site checks still required before choosing a location"));
    const list = element("ul");
    for (const item of section.dueDiligence) list.append(element("li", item));
    remaining.append(list);
    result.append(remaining);
  }
  const entry = catalogue.layers.find(layer => layer.title === section.title);
  if (entry && entry.type !== "siting") {
    if (entry.source) result.append(link("Publisher record ↗", entry.source));
    for (const source of entry.relatedSources || []) {
      result.append(document.createTextNode(" · "), link(source.title + " ↗", source.url));
    }
  }
  if (section.specificationSource) {
    result.append(document.createTextNode(" · "), link("IEC model specification ↗", section.specificationSource));
  }
  return result;
}

async function resourceCanvas(entry) {
  if (!resourceCanvases.has(entry.id)) {
    const load = (async () => {
      const image = new Image();
      image.src = entry.inspectionImage;
      await image.decode();
      const canvas = document.createElement("canvas");
      canvas.width = image.naturalWidth;
      canvas.height = image.naturalHeight;
      const context = canvas.getContext("2d", {willReadFrequently: true});
      if (!context) throw new Error("Inspection image unavailable");
      context.drawImage(image, 0, 0);
      return context;
    })();
    resourceCanvases.set(entry.id, load);
    load.catch(() => resourceCanvases.delete(entry.id));
  }
  return resourceCanvases.get(entry.id);
}

async function inspectResource(entry, latlng) {
  const result = {title: entry.title, items: []};
  const coord = L.CRS.EPSG3857.project(latlng);
  const [left, bottom, right, top] = entry.inspectionBounds;
  const xFraction = (coord.x - left) / (right - left);
  const yFraction = (top - coord.y) / (top - bottom);
  result.note = "No resource sample at this location.";
  if (xFraction < 0 || xFraction >= 1 || yFraction < 0 || yFraction >= 1) return result;
  try {
    const context = await resourceCanvas(entry);
    const x = Math.floor(xFraction * context.canvas.width);
    const y = Math.floor(yFraction * context.canvas.height);
    const [high, low, , alpha] = context.getImageData(x, y, 1, 1).data;
    if (!alpha) return result;
    const number = (high * 256 + low) / 100;
    const solar = entry.resource === "solar";
    result.items.push({label: solar ? "Annual mean daily GHI" : "Mean speed at 100 m",
      value: solar ? number.toFixed(2) + " kWh/m²/day" : number.toFixed(1) + " m/s"});
    result.note = [entry.vintage, entry.scale, "Resampled screening value"].join(" · ");
  } catch {
    result.note = "The resource sample could not be read.";
  }
  return result;
}

function copyLocationButton(location, locationNode) {
  const button = element("button", "Copy coordinates", "copy-button");
  button.type = "button";
  button.addEventListener("click", async () => {
    if (navigator.clipboard?.writeText) {
      try {
        await navigator.clipboard.writeText(location);
        button.textContent = "Copied";
        return;
      } catch {
        // Clipboard permissions can be denied even when the API is available.
      }
    }
    const selection = window.getSelection();
    if (!selection) return;
    const range = document.createRange();
    range.selectNodeContents(locationNode);
    selection.removeAllRanges();
    selection.addRange(range);
    button.textContent = "Coordinates selected";
  });
  return button;
}

function inspectLocation(latlng, selectedFeature) {
  locationInspection?.controller.abort();
  locationInspection?.marker.remove();
  const location = latlng.lat.toFixed(5) + ", " + latlng.lng.toFixed(5);
  coordinates.textContent = location;
  const content = element("div", undefined, "inspection-popup");
  const title = element("h2", "Location details");
  const locationNode = element("div", location, "inspection-coordinates");
  content.append(title, locationNode);
  content.append(copyLocationButton(location, locationNode));
  const sitingUpdates = element("div", undefined, "inspection-siting-results");
  content.append(sitingUpdates);
  if (selectedFeature) {
    content.append(inspectionSection(featureDetails(selectedFeature.feature, selectedFeature.entry)));
  }

  const planningFeatures = contextFeaturesAt(latlng);
  for (const {entry, feature} of planningFeatures) {
    content.append(inspectionSection(featureDetails(feature, entry)));
  }

  const entries = catalogue.layers.filter(entry => displayed.has(entry.id));
  const services = entries.filter(entry => inspectableServices.has(entry.type));
  const activeResource = entries.find(entry => entry.resource && entry.inspectionImage);
  const activeSiting = entries.find(entry => entry.type === "siting");
  const updates = element("div", undefined, "inspection-results");
  const progress = element("p", "", "inspection-note");
  progress.setAttribute("role", "status");
  if (services.length) progress.textContent = "Checking selected layers…";
  else if (!activeResource && !activeSiting && !selectedFeature && !planningFeatures.length) {
    progress.textContent = entries.some(entry => entry.context)
      ? "No selected planning polygon at this location."
      : "Turn on a screening layer or click a mapped line, station, or power site.";
  }
  if (progress.textContent) content.append(progress);
  content.append(updates);

  const controller = new AbortController();
  const marker = L.circleMarker(latlng, {radius: 5, color: "white", weight: 2, fillColor: "#135c53",
    fillOpacity: 1, interactive: false}).addTo(map);
  const popup = L.popup({className: "location-details-popup",
    maxHeight: Math.max(175, Math.min(360, map.getSize().y - 155))})
    .setLatLng(latlng).setContent(content);
  locationInspection = {controller, marker, popup};
  popup.openOn(map);

  if (activeSiting && sitingStore) {
    sitingUpdates.append(element("p", "Reading saved siting result…", "inspection-note"));
    SitingResults.inspect(sitingStore, activeSiting, latlng).then(section => {
      if (controller.signal.aborted) return;
      sitingUpdates.replaceChildren(inspectionSection(section));
      popup.update();
    }).catch(() => {
      if (controller.signal.aborted) return;
      sitingUpdates.replaceChildren(element("p", "Saved siting details are unavailable here; no conclusion can be made.", "inspection-note"));
      popup.update();
    });
  }

  if (activeResource) {
    inspectResource(activeResource, latlng).then(section => {
      if (controller.signal.aborted) return;
      updates.prepend(inspectionSection(section));
      popup.update();
    });
  }
  if (services.length) {
    inspectPublicLayers(services, latlng, map, controller.signal).then(sections => {
      if (controller.signal.aborted) return;
      progress.remove();
      updates.append(...sections.map(inspectionSection));
      popup.update();
    }).catch(() => {
      if (!controller.signal.aborted) progress.textContent = "Publisher details could not be loaded.";
    });
  }
}

map.on("popupclose", event => {
  if (event.popup !== locationInspection?.popup) return;
  locationInspection.controller.abort();
  locationInspection.marker.remove();
  locationInspection = undefined;
});
