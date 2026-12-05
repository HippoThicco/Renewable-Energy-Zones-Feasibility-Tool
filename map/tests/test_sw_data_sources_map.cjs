// Validate the standalone SW Ontario Data Sources Map HTML & interactive controls
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');

const root = path.resolve(__dirname, '..');
const htmlPath = path.join(root, 'outputs/screening/2026-11-29-sw-ontario-data-sources/SW Ontario Data Sources Map.html');
const html = fs.readFileSync(htmlPath, 'utf8');

const scripts = [...html.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/g)].map(m => m[1]);
assert(scripts.length >= 2, 'Expected Leaflet + viewer scripts');
scripts.forEach(s => new vm.Script(s));
assert(!/__PAYLOAD__/.test(html), 'Unexpanded __PAYLOAD__ token');

const source = scripts.find(s => s.includes('const D='));
assert(source, 'Data sources viewer script present');

const elements = {};
const presetButtons = ['default', 'solar_ex', 'wind_strict_ex', 'wind_no550_ex', 'non_ex', 'clear'].map(preset => ({
  dataset: { preset },
  onclick: null,
}));

function getEl(id) {
  return (elements[id] ??= {
    id,
    value: id === 'opacity-slider' ? '68' : id === 'zoom-area' ? 'all' : '',
    checked: false,
    textContent: '',
    innerHTML: '',
    style: {},
    onchange: null,
    oninput: null,
  });
}

const activeLayers = new Set();
let fits = 0;
const mockMap = {
  panes: {},
  events: {},
  fitBounds() { fits++; },
  createPane(name) { this.panes[name] = { style: {} }; },
  getPane(name) { return this.panes[name]; },
  hasLayer(layer) { return activeLayers.has(layer); },
  addLayer(layer) { activeLayers.add(layer); },
  removeLayer(layer) { activeLayers.delete(layer); },
  on(name, fn) { this.events[name] = fn; },
};

const L = {
  latLngBounds(v) { return v; },
  control: { zoom() { return { addTo() {} }; } },
  imageOverlay(url, bounds, options) {
    let opacity = options?.opacity ?? 1;
    return {
      kind: 'imageOverlay', url, bounds, options,
      addTo(m) { m.addLayer(this); return this; },
      setOpacity(v) { opacity = v; },
      getOpacity() { return opacity; },
    };
  },
  circleMarker(latlng, options) {
    return {
      kind: 'circleMarker', latlng, options,
      addTo(m) { m.addLayer(this); return this; },
    };
  },
  geoJSON(fc, options = {}) {
    const children = (fc.features || []).map(f => ({
      feature: f,
      handlers: {},
      on(ev, fn) { this.handlers[ev] = fn; },
      bindTooltip(txt) { this.tooltip = txt; },
    }));
    children.forEach(c => options.onEachFeature?.(c.feature, c));
    return {
      kind: 'geoJSON', children, options,
      addTo(m) { m.addLayer(this); return this; },
    };
  },
};

const document = {
  getElementById: getEl,
  querySelectorAll(sel) {
    return sel === '[data-preset]' ? presetButtons : [];
  },
  createElement() { return { getContext() { return null; } }; },
};

const ctx = { document, L, map_sw_sources: mockMap, console, Number, Math, Set, Map, Array, Object, String, Boolean };
vm.runInNewContext(source + ';globalThis.D_OUT=D;globalThis.INSPECT_OUT=inspectAt;', ctx);

const D = ctx.D_OUT;
assert.equal(D.layers.length, 31, 'Expected 31 plotted layers');

const expectedIds = [
  'ex_dense_built_up', 'ex_osm_occupied', 'ex_aafc_developed', 'ex_bldg_0m',
  'ex_highway_rail', 'ex_local_roads', 'ex_airports', 'ex_energy_grid',
  'ex_water', 'ex_wetlands', 'ex_forest', 'ex_protected',
  'ex_ansi', 'ex_nhs', 'ex_reserve', 'ex_soil_cli13',
  'ex_wco_munis', 'ex_wind_bldg_550m', 'ex_solar_bldg_50m', 'ex_ggh_ag',
  'nonex_streams', 'nonex_soil_review', 'nonex_clupa', 'nonex_open_cover',
  'nonex_wind_speed', 'nonex_solar_ghi', 'nonex_slope', 'nonex_grid_context',
  'ref_solar_rez', 'ref_wind_strict', 'ref_wind_no550m',
];
const presentIds = new Set(D.layers.map(l => l.id));
for (const id of expectedIds) {
  assert(presentIds.has(id), `Missing layer ${id}`);
}

for (const l of D.layers) {
  if (l.kind === 'raster') {
    assert(l.image.startsWith('data:image/png;base64,'), `Missing PNG for ${l.id}`);
  } else {
    assert(D.geojson[l.geojsonKey].features.length > 0, `Empty GeoJSON for ${l.id}`);
  }
}

// Test preset buttons
const btnByName = Object.fromEntries(presetButtons.map(b => [b.dataset.preset, b]));
btnByName.solar_ex.onclick();
assert(getEl('cb-ex_ggh_ag').checked, 'Solar exclusions preset enables GGH ag');
assert(!getEl('cb-ex_wind_bldg_550m').checked, 'Solar exclusions preset excludes 550m wind setback');

btnByName.wind_strict_ex.onclick();
assert(getEl('cb-ex_wind_bldg_550m').checked, 'Strict wind preset enables 550m setback');
assert(getEl('cb-ex_wco_munis').checked, 'Strict wind preset enables WCO munis');

btnByName.non_ex.onclick();
assert(getEl('cb-nonex_wind_speed').checked, 'Non-excluding preset enables wind speed');
assert(!getEl('cb-ex_soil_cli13').checked, 'Non-excluding preset hides CLI 1-3');

btnByName.clear.onclick();
assert.equal(activeLayers.size, 0, 'Clear preset removes all overlays');

btnByName.default.onclick();
assert(activeLayers.size >= 4, 'Default view restores initial overlays');

// Test opacity, zoom, and point click inspector
getEl('opacity-slider').value = '45';
getEl('opacity-slider').oninput({ target: getEl('opacity-slider') });
assert.equal(getEl('opacity-val').textContent, '45%');

const prevFits = fits;
getEl('zoom-area').value = 'kw';
getEl('zoom-area').onchange({ target: getEl('zoom-area') });
assert.equal(fits, prevFits + 1, 'Area zoom triggers fitBounds');

ctx.INSPECT_OUT({ lat: 43.46, lng: -80.49 });
assert(getEl('inspect-output').innerHTML.includes('KITCHENER'), 'Inspector identifies clicked municipality in KW');

console.log('PASS: SW Ontario Data Sources Map verified across all 31 layers, presets, and click inspector');
