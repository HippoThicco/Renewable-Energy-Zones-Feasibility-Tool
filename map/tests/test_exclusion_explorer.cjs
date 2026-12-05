// Validate Consolidated Exclusion Sensitivity Explorer HTML (Open, Reference, Limited & Make My Own modes + inline links)
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');

const root = path.resolve(__dirname, '..');
const htmlPath = path.join(root, 'outputs/screening/2026-11-30-exclusion-explorer/Exclusion Sensitivity Explorer.html');
const html = fs.readFileSync(htmlPath, 'utf8');

const scripts = [...html.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/g)].map(m => m[1]);
assert(scripts.length >= 2, 'Expected Leaflet + explorer scripts');
scripts.forEach(s => new vm.Script(s));
assert(!/__PAYLOAD__/.test(html), 'Unexpanded __PAYLOAD__ token');

const explorerSource = scripts.find(s => s.includes('window.__EXPLORER_API__'));
assert(explorerSource, 'Explorer API script present');

const elements = {};
function makeEl(id) {
  return {
    id,
    value: id === 'opacity-slider' ? '74' : id === 'display-mode' ? 'viable_blocked' : '',
    checked: id === 'ov-munis' || id === 'ov-box',
    textContent: '',
    innerHTML: '',
    style: {},
    dataset: {},
    classList: { toggle() {}, add() {}, remove() {} },
    onclick: null, onchange: null, oninput: null, focus() {}, select() {},
  };
}
function getEl(id) {
  return (elements[id] ??= makeEl(id));
}

const activeLayers = new Set();
let fits = 0;
const mockMap = {
  panes: {}, events: {},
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
  DomUtil: { addClass() {} },
  Util: { falseFn: () => false },
  circleMarker(latlng, options) {
    return { kind: 'circleMarker', latlng, options, addTo(m) { m.addLayer(this); return this; } };
  },
  geoJSON(fc, options = {}) {
    return { kind: 'geoJSON', features: fc.features || [], options, addTo(m) { m.addLayer(this); return this; } };
  },
  layerGroup(items) {
    return { kind: 'layerGroup', items, addTo(m) { m.addLayer(this); return this; } };
  },
  ImageOverlay: {
    extend(proto) {
      function Overlay(...args) {
        this.options = {};
        if (proto.initialize) proto.initialize.apply(this, args);
      }
      Overlay.prototype = {
        ...proto,
        _updateOpacity() {}, _updateZIndex() {},
        setOpacity(v) { this.options.opacity = v; return this; },
        setBounds(b) { this._bounds = b; return this; },
        addTo(m) { m.addLayer(this); return this; },
      };
      return Overlay;
    },
    prototype: { initialize(url, bounds, options = {}) { this._url = url; this._bounds = bounds; this.options = options; } },
  },
};

const document = {
  getElementById: getEl,
  querySelector(sel) { return sel === '.folium-map' ? { id: 'mock_map' } : null; },
  querySelectorAll() { return []; },
  createElement() { return { getContext() { return null; } }; },
};

const sandbox = {
  window: { mock_map: mockMap }, document, L, navigator: {}, Image: undefined, console,
  Map, Set, Array, Uint8Array, Uint8ClampedArray, Uint32Array, Float64Array, ArrayBuffer, DataView, Math, Number, String, Boolean,
};
sandbox.window.window = sandbox.window;
sandbox.globalThis = sandbox;

vm.runInNewContext(explorerSource, sandbox);
const api = sandbox.window.__EXPLORER_API__;
assert(api, 'window.__EXPLORER_API__ exposed');

const D = JSON.parse(explorerSource.match(/const D = (\{[\s\S]*?\});\n/)[1]);
const ontMeta = D.regions.ontario_all;
const csMeta = D.regions.central_shield;

function latLngToIdx(region, lat, lng) {
  const R = 6378137.0;
  const mx = R * (lng * Math.PI / 180.0);
  const s = Math.sin(lat * Math.PI / 180.0);
  const my = 0.5 * R * Math.log((1 + s) / (1 - s));
  const [xmin, ymin, xmax, ymax] = region.bounds3857;
  const col = Math.floor((mx - xmin) / (xmax - xmin) * region.width);
  const row = Math.floor((ymax - my) / (ymax - ymin) * region.height);
  return row * region.width + col;
}

let st = api.getState();
assert.equal(st.regionId, 'ontario_all');
assert.equal(st.modeId, 'reference');
assert.equal(st.tech, 'wind');
assert.deepEqual(st.modes, ['open', 'reference', 'limited', 'custom']);
assert.equal(api.getRegionCatalog().length, 14);

const groupsHtml = getEl('groups-container').innerHTML;
const labelTags = groupsHtml.match(/<label\b[^>]*>[\s\S]*?<\/label>/gi) || [];
assert(labelTags.length > 0 && labelTags.every(lbl => !/<a\b/i.test(lbl)), 'Links must sit outside <label>');

const oW = ontMeta.width, oH = ontMeta.height;
const oMasks = new Uint32Array(oW * oH);
const oDom = new Uint8Array(oW * oH);
const ottawaIdx = latLngToIdx(ontMeta, 45.35, -75.75);
for (let i = 5000; i < 5200; i++) oDom[i] = 1;
for (let b = 0; b < 14; b++) oMasks[5000 + b] = (1 << b) >>> 0;
oDom[ottawaIdx] = 1;
oMasks[ottawaIdx] = ((1 << 0) | (1 << 5) | (1 << 12)) >>> 0;
const oOutData = { data: new Uint8ClampedArray(oW * oH * 4) };
api.registerDecodedRegion('ontario_all', {
  width: oW, height: oH, masks: oMasks, domain: oDom, totalRuleKm2: new Float64Array(24),
  outCanvas: { tagName: 'CANVAS', width: oW, height: oH, style: {} },
  outCtx: { putImageData() {} }, imgData: oOutData, out32: new Uint32Array(oOutData.data.buffer),
});

api.setMode('open');
const openKm2 = api.getState().lastResult.viableKm2;
api.setMode('reference');
const refKm2 = api.getState().lastResult.viableKm2;
api.setMode('limited');
const limKm2 = api.getState().lastResult.viableKm2;
assert(openKm2 > refKm2 && refKm2 > limKm2);

api.copyModeToCustom('open');
api.setBit(13, true);
const saved = api.getState().activeBits.slice();
api.setMode('limited');
api.setMode('custom');
assert.deepEqual(api.getState().activeBits, saved);

api.setMode('limited');
assert(api.exportDecisionText().includes('Access Mode: Limited Access'));

api.setMode('reference');
api.setRegion('central_shield');
assert.equal(api.getState().hasSlopeSwitch, true);
api.setTech('solar');
assert(api.getState().activeBits.includes(6) && !api.getState().activeBits.includes(5));

console.log('PASS: Consolidated Exclusion Explorer modes (Open/Reference/Limited/Custom), online links & inspector verified');
