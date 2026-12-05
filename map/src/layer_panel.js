const layerGroupOpen = new Map();

function layerSearchText(value) {
  return value.normalize("NFD").replace(/[\u0300-\u036f]/g, "")
    .toLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ").trim();
}

function makeLayerGroup(title, initiallyOpen, overlay) {
  const group = element("details", undefined, overlay ? "layer-group overlay-group" : "layer-group");
  group.dataset.layerGroup = title;
  if (!layerGroupOpen.has(title)) layerGroupOpen.set(title, initiallyOpen);
  group.open = layerGroupOpen.get(title);
  const summary = element("summary", undefined, "layer-summary");
  const count = element("span", "", "layer-group-count");
  summary.append(element("span", title), count);
  group.append(summary);
  summary.addEventListener("click", () => {
    // Leaflet can rebuild its lists before the native details toggle event runs.
    if (!layerSearchText(document.getElementById("layer-filter").value)) layerGroupOpen.set(title, !group.open);
  });
  group.addEventListener("toggle", () => {
    if (group.isConnected && layersMenu.classList.contains("leaflet-control-layers-expanded")) layerControl.expand();
  });
  return group;
}

function decorateOverlayRow(node, entry) {
  const label = node.closest("label");
  if (label.parentElement.classList.contains("rez-layer-row")) return label.parentElement;

  const row = element("div", undefined, "rez-layer-row");
  label.before(row);
  row.dataset.layerTitle = entry.title;
  const button = element("button", "Info", "info-button");
  button.type = "button";
  button.setAttribute("aria-label", "Source for " + entry.title);
  button.addEventListener("click", () => showSource(entry.id));
  row.append(label, button);

  const symbol = element("span", "", "layer-symbol");
  symbol.setAttribute("aria-hidden", "true");
  if (entry.type === "siting") {
    symbol.style.background = "linear-gradient(to right, #ca3f41 0 33%, #e6ac35 33% 66%, #23915f 66%)";
  } else if (entry.ramp?.colors) {
    symbol.style.background = "linear-gradient(to right, " + entry.ramp.colors.join(", ") + ")";
  } else if (entry.classField) {
    applySymbol(symbol, entry.legend[0]);
    symbol.style.background = "linear-gradient(to right, " + entry.legend.map(part => part.color).join(", ") + ")";
  } else if (entry.legend?.[0]) {
    applySymbol(symbol, entry.legend[0]);
  } else {
    symbol.style.background = "#7b929d";
  }
  node.prepend(symbol);
  const status = element("small", "", "layer-status");
  status.id = "layer-status-" + entry.id;
  status.setAttribute("role", "status");
  node.append(status);
  statusLabels.set(entry.id, status);
  const prior = statuses.get(entry.id);
  if (prior) setStatus(entry, ...prior);
  const input = label.querySelector("input");
  input.setAttribute("aria-label", entry.title);
  input.setAttribute("aria-describedby", status.id);
  return row;
}

function applyLayerFilter() {
  const query = layerSearchText(document.getElementById("layer-filter").value);
  const terms = query.split(" ").filter(Boolean);
  let matching = 0;
  for (const group of layersMenu.querySelectorAll(".layer-group")) {
    let groupMatches = 0;
    const rows = group.querySelectorAll(group.classList.contains("overlay-group") ? ".rez-layer-row" : "label");
    for (const row of rows) {
      const title = row.dataset.layerTitle || row.textContent.trim();
      const words = layerSearchText(group.dataset.layerGroup + " " + title);
      const match = terms.every(term => words.includes(term));
      row.hidden = !match;
      if (match) groupMatches++;
    }
    group.hidden = groupMatches === 0;
    group.open = query ? groupMatches > 0 : layerGroupOpen.get(group.dataset.layerGroup);
    matching += groupMatches;
  }
  document.getElementById("layer-panel-empty").hidden = matching !== 0;
  if (layersMenu.classList.contains("leaflet-control-layers-expanded")) layerControl.expand();
}

function decorateLayersMenu() {
  const baseMenu = layersMenu.querySelector(".leaflet-control-layers-base");
  let basemapGroup = baseMenu.querySelector(".layer-group");
  if (!basemapGroup) {
    const rows = [...baseMenu.querySelectorAll("label")];
    basemapGroup = makeLayerGroup("Basemaps", false, false);
    basemapGroup.append(...rows);
    baseMenu.append(basemapGroup);
  }
  const selectedBase = basemapGroup.querySelector("input:checked")?.closest("label");
  basemapGroup.querySelector(".layer-group-count").textContent = selectedBase?.textContent.trim() || "";

  const overlayMenu = layersMenu.querySelector(".leaflet-control-layers-overlays");
  const groups = new Map([...overlayMenu.querySelectorAll(".overlay-group")].map(group =>
    [group.dataset.layerGroup, group]));
  let lastResourceRow;
  for (const node of overlayMenu.querySelectorAll(".rez-layer-name")) {
    const entry = byId.get(node.dataset.layer);
    const title = entry.group || "Wind & solar resources";
    if (!groups.has(title)) {
      const initiallyOpen = catalogue.groups.find(group => group.title === title)?.open ?? true;
      const group = makeLayerGroup(title, initiallyOpen, true);
      groups.set(title, group);
      overlayMenu.append(group);
    }
    const row = decorateOverlayRow(node, entry);
    const group = groups.get(title);
    if (row.parentElement !== group) group.append(row);
    if (entry.resource) lastResourceRow = row;
  }
  if (lastResourceRow && lastResourceRow.nextElementSibling !== settings) lastResourceRow.after(settings);
  for (const group of groups.values()) {
    const count = group.querySelectorAll("input[type=checkbox]:checked").length;
    group.querySelector(".layer-group-count").textContent = count ? count + " on" : "";
  }
  document.getElementById("clear-overlays").disabled =
    !catalogue.layers.some(entry => map.hasLayer(layerGroups[entry.id]));
  applyLayerFilter();
}

function installLayerPanel() {
  const tools = document.getElementById("layer-panel-tools");
  const filter = document.getElementById("layer-filter");
  const list = layersMenu.querySelector(".leaflet-control-layers-list");
  const toggle = layersMenu.querySelector(".leaflet-control-layers-toggle");
  list.prepend(tools);
  list.id = "rez-layer-panel";
  tools.hidden = false;
  settings.hidden = false;

  function isOpen() {
    return layersMenu.classList.contains("leaflet-control-layers-expanded");
  }

  function setOpen(open, keyboard = false) {
    if (open) layerControl.expand();
    else layerControl.collapse();
    toggle.setAttribute("aria-expanded", String(open));
    if (keyboard) (open ? filter : toggle).focus();
  }

  function activate(event) {
    event.preventDefault();
    event.stopImmediatePropagation();
    setOpen(!isOpen(), event.type === "keydown" || event.detail === 0);
  }

  toggle.setAttribute("aria-controls", list.id);
  toggle.setAttribute("aria-label", "Layers");
  toggle.addEventListener("click", activate, true);
  toggle.addEventListener("keydown", event => {
    if (event.key === "Enter" || event.key === " ") activate(event);
  }, true);
  layersMenu.addEventListener("keydown", event => {
    if (event.key !== "Escape" || !isOpen()) return;
    event.preventDefault();
    event.stopPropagation();
    setOpen(false, true);
  });
  document.getElementById("close-layers")?.addEventListener("click", () => setOpen(false, true));
  filter.addEventListener("input", applyLayerFilter);
  document.getElementById("clear-overlays").addEventListener("click", () => {
    filter.value = "";
    for (const entry of catalogue.layers) {
      const group = layerGroups[entry.id];
      if (map.hasLayer(group)) map.removeLayer(group);
    }
    filter.focus();
  });

  decorateLayersMenu();
  setOpen(false);
}
