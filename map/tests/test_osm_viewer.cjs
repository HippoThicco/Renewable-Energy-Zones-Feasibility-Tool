// Validate generated OSM + Connected Ward + HDBSCAN interactive Folium viewer
const fs = require('node:fs'), path = require('node:path'), vm = require('node:vm'), assert = require('node:assert/strict');
const root = path.resolve(__dirname, '..');
const run = process.argv[2] || path.join(root, 'outputs/clustering/2026-11-28-huntsville-osm-01');
const html = fs.readFileSync(path.join(run, 'REZ Screened Clustering.html'), 'utf8');
const scripts = [...html.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/g)].map(m => m[1]);
scripts.forEach(s => new vm.Script(s));
assert(!/__PAYLOAD__/.test(html), 'Unexpanded payload token');
const source = scripts.find(s => s.includes('const P='));
assert(source, 'Viewer script block present');

const elements = {};
function element(id) {
  return elements[id] ??= (() => {
    let text = '';
    return {
      id,
      value: id === 'technology' ? 'solar' : id === 'stage' ? 'hdbscan' : '',
      checked: true,
      disabled: false,
      hidden: false,
      textContent: '',
      style: {},
      get selectedIndex() { return this.value === 'wind' ? 1 : 0; },
      options: [{ text: 'Ground-mounted solar' }, { text: 'Onshore wind' }],
      set innerHTML(v) { text = v; if (['groups', 'geographic-filter'].includes(id)) this.value = ''; },
      get innerHTML() { return text; },
    };
  })();
}

const layers = [];
let fits = 0;
const viewer = {
  panes: {}, events: {},
  fitBounds() { fits++; },
  removeLayer(layer) { layer.removed = true; },
  createPane(name) { this.panes[name] = { style: {} }; },
  getPane(name) { return this.panes[name]; },
  on(name, fn) { this.events[name] = fn; },
};
const L = {
  DomEvent: { stopPropagation() {} },
  latLngBounds(v) { return v; },
  control: { zoom() { return { addTo() {} }; } },
  imageOverlay(url, bounds, options) {
    return { kind: 'image', url, bounds, options, addTo() { layers.push(this); return this; } };
  },
  geoJSON(fc, options = {}) {
    const children = (fc.type === 'FeatureCollection' ? fc.features : [fc]).map(feature => ({
      feature, handlers: {},
      on(name, fn) { this.handlers[name] = fn; },
      bindTooltip(text) { this.tooltip = text; },
      setStyle() {},
      getBounds() { return {}; },
    }));
    children.forEach(l => options.onEachFeature?.(l.feature, l));
    return { kind: 'geo', children, options, addTo() { layers.push(this); return this; }, getBounds() { return {}; } };
  },
};

const context = { document: { getElementById: element }, L, map_rez_screened: viewer, console };
vm.runInNewContext(source + ';globalThis.testPayload=P;', context);

for (const tech of ['solar', 'wind']) {
  const table = JSON.parse(fs.readFileSync(path.join(run, tech, 'location_table.json'), 'utf8'));
  for (const stage of ['screening', 'geographic', 'two_stage', 'hdbscan']) {
    element('technology').value = tech;
    element('stage').value = stage;
    element('stage').onchange();
    const active = layers.filter(l => !l.removed);
    const fragments = active.find(l => l.options?.pane === 'fragments');
    assert.equal(fragments.children.length, table.rows.length, `${tech}/${stage} fragment count matches`);
    if (table.rows.length > 0) {
      fragments.children[0].handlers.click({});
      assert.equal(element('selection-title').textContent, table.rows[0].cell_id);
      assert(element('selection').innerHTML.includes('HDBSCAN'));
    }
  }
}
console.log('PASS: OSM + Ward + HDBSCAN interactive viewer verified for', path.basename(run));
