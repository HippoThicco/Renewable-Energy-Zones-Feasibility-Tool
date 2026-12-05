// Pure tile/inspection/control tests with doubles. No browser or external requests.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const zlib = require('node:zlib');
const Siting = require('../src/siting_results.js');
const root = path.resolve(__dirname, '..');
let checks = 0;
function check(label, callback) { return Promise.resolve().then(callback).then(() => { checks++; console.log('ok - ' + label); }); }
function pixel(id, alpha = 255) { return [Math.floor(id / 65536), Math.floor(id / 256) % 256, id % 256, alpha]; }
function tile(id, size = 256) {
  const data = new Uint8ClampedArray(size * size * 4);
  for (let i = 0; i < data.length; i += 4) data.set(pixel(id), i);
  return {width: size, height: size, data};
}
function bundle() {
  return {tileSize: 256, minZoom: 0, maxNativeZoom: 1,
    boundsWGS84: [-180, -85, 180, 85], runId: 'saved-run', matrixVersion: 'siting-v2', cellSizeM: 250,
    tiles: {wind: {'1/1/1': 'wind'}, solar: {'1/1/1': 'solar'}},
    profiles: {wind: [null, {status: 2, reasons: ['missing_receptors']}], solar: [null, {status: 1, reasons: ['built_up']}]},
    reasonCatalog: {wind: {missing_receptors: {label: 'Receptor evidence missing', state: 'unknown', basis: 'legal', source_ids: ['REA'], evidence: {data_date: '2026-11-25'}}},
      solar: {built_up: {label: 'Built-up study exclusion', state: 'no', basis: 'study', evidence: {source_url: 'https://example.gov/land', public: true}}}},
    sources: {REA: {title: 'Applicable regulation', url: 'https://example.gov/regulation'}},
    cellCounts: {wind: {'1': 5, '2': 50, '3': 0}, solar: {'1': 10, '2': 45, '3': 0}}};
}

// Independent decoder for the export's non-interlaced 8-bit RGBA PNGs. It uses
// only Node's standard library, so this contract check needs no browser/canvas.
function decodeExportPNG(encoded) {
  const png = Buffer.from(encoded.replace(/^data:image\/png;base64,/, ''), 'base64');
  assert.equal(png.subarray(0, 8).toString('hex'), '89504e470d0a1a0a');
  const parts = []; let width, height;
  for (let offset = 8; offset < png.length;) {
    const length = png.readUInt32BE(offset), name = png.toString('ascii', offset + 4, offset + 8);
    const chunk = png.subarray(offset + 8, offset + 8 + length);
    if (name === 'IHDR') {
      width = chunk.readUInt32BE(0); height = chunk.readUInt32BE(4);
      assert.deepEqual([...chunk.subarray(8)], [8, 6, 0, 0, 0]);
    }
    if (name === 'IDAT') parts.push(chunk);
    assert(!['iCCP', 'gAMA'].includes(name), 'Profile-ID PNGs must not require color correction');
    offset += length + 12;
  }
  const raw = zlib.inflateSync(Buffer.concat(parts)), stride = width * 4;
  assert.equal(raw.length, (stride + 1) * height);
  const data = new Uint8ClampedArray(width * height * 4);
  for (let y = 0; y < height; y++) {
    const filter = raw[y * (stride + 1)]; assert(filter <= 4);
    for (let x = 0; x < stride; x++) {
      const i = y * stride + x, a = x >= 4 ? data[i - 4] : 0;
      const b = y ? data[i - stride] : 0, c = y && x >= 4 ? data[i - stride - 4] : 0;
      const p = a + b - c, pa = Math.abs(p - a), pb = Math.abs(p - b), pc = Math.abs(p - c);
      const prediction = [0, a, b, Math.floor((a + b) / 2), pa <= pb && pa <= pc ? a : pb <= pc ? b : c][filter];
      data[i] = (raw[y * (stride + 1) + 1 + x] + prediction) % 256;
    }
  }
  return {width, height, data};
}

(async () => {
  await check('RGB big-endian profile IDs and transparent outside', () => {
    assert.equal(Siting.profileId(pixel(66051)), 66051);
    assert.equal(Siting.profileId(pixel(66051, 0)), null);
    assert.equal(Siting.profileId(pixel(0)), 0);
  });
  await check('XYZ native pixels and Mercator edges', () => {
    assert.deepEqual(Siting.tileAddress({lat: 0, lng: 0}, 1), {z: 1, x: 1, y: 1, px: 0, py: 0});
    assert.deepEqual(Siting.tileAddress({lat: 0, lng: 180}, 1), {z: 1, x: 1, y: 1, px: 255, py: 0});
    assert.equal(Siting.tileAddress({lat: NaN, lng: -80}, 9), null);
    assert.equal(Siting.tileAddress({lat: 100, lng: -80}, 9), null);
  });
  await check('status painting does not interpolate or confuse a profile ID with status', () => {
    const decoded = {data: new Uint8ClampedArray([...pixel(66051), ...pixel(2), ...pixel(1, 0), ...pixel(404)])};
    const painted = Siting.paintProfiles(decoded, {66051: {status: 1}, 2: {status: 3}});
    assert.deepEqual([...painted.data], [202, 63, 65, 210, 35, 145, 95, 205, 0, 0, 0, 0, 0, 0, 0, 0]);
    assert.equal(painted.invalid, 1);
  });
  await check('native sample is exact and technologies remain separate', async () => {
    const store = Siting.createStore(bundle(), {decoder: async () => tile(1)});
    const wind = await store.sample('wind', {lat: 0, lng: 0});
    const solar = await store.sample('solar', {lat: 0, lng: 0});
    assert.equal(wind.profile.status, 2); assert.equal(solar.profile.status, 1);
    assert.deepEqual(wind.profile.reasons, ['missing_receptors']);
  });
  await check('missing/corrupt tiles and profiles cannot become outside or passing', async () => {
    const b = bundle();
    const store = Siting.createStore(b, {decoder: async () => tile(404)});
    assert.equal((await store.sample('wind', {lat: 0, lng: 0})).kind, 'unavailable');
    assert.equal((await store.sample('wind', {lat: 20, lng: 10})).kind, 'unavailable');
    const failed = Siting.createStore(b, {decoder: async () => { throw Error('bad PNG'); }});
    assert.equal((await failed.sample('wind', {lat: 0, lng: 0})).kind, 'unavailable');
    const transparent = Siting.createStore(b, {decoder: async () => ({...tile(0), data: new Uint8ClampedArray(256 * 256 * 4)})});
    assert.equal((await transparent.sample('wind', {lat: 0, lng: 0})).kind, 'outside');
    b.boundsWGS84 = [-95, 41, -74, 57];
    assert.equal((await store.sample('wind', {lat: 0, lng: 0})).kind, 'outside');
  });
  await check('bounded LRU and concurrent reads share a decode', async () => {
    const b = bundle(); let decoded = 0;
    b.tiles.wind['1/0/0'] = 'other';
    const store = Siting.createStore(b, {maxCache: 1, decoder: async () => { decoded++; return tile(1); }});
    const a = {z: 1, x: 1, y: 1}, other = {z: 1, x: 0, y: 0};
    await Promise.all([store.read('wind', a), store.read('wind', a)]);
    assert.equal(decoded, 1);
    await store.read('wind', other); assert.equal(store.cacheSize, 1);
    await store.read('wind', a); assert.equal(decoded, 3);
    store.clear(); assert.equal(store.cacheSize, 0);
  });
  await check('failed cached decode can be retried', async () => {
    let calls = 0;
    const store = Siting.createStore(bundle(), {decoder: async () => { if (++calls === 1) throw Error('failed'); return tile(1); }});
    assert.equal((await store.sample('wind', {lat: 0, lng: 0})).kind, 'unavailable');
    assert.equal((await store.sample('wind', {lat: 0, lng: 0})).kind, 'result');
    assert.equal(calls, 2);
  });
  await check('inspection retains reasons, source/date and honest scope', async () => {
    const store = Siting.createStore(bundle(), {decoder: async () => tile(1)});
    const section = await Siting.inspect(store, {siting: 'wind', title: 'Wind siting'}, {lat: 0, lng: 0});
    assert.equal(section.sitingStatus, 2);
    assert.match(section.note, /not project approval/);
    assert.equal(section.reasonDetails[0].label, 'Receptor evidence missing');
    assert.match(section.reasonDetails[0].evidenceText, /2026-11-25/);
    assert.equal(section.reasonDetails[0].links[0].url, 'https://example.gov/regulation');
    const bad = await Siting.inspect(store, {siting: 'wind', title: 'Wind siting'}, {lat: 20, lng: 10});
    assert.match(bad.note, /unavailable/); assert.equal(bad.sitingStatus, undefined);
  });
  await check('untrusted source URLs stay text, safe public links deduplicate', () => {
    const b = bundle();
    b.reasonCatalog.wind.missing_receptors.evidence.source_url = 'javascript:alert(1)';
    b.reasonCatalog.wind.missing_receptors.evidence.source_urls = ['https://example.gov/regulation', {url: 'file:///secret', title: 'bad'}];
    const info = Siting.reasonInfo(b, 'wind', 'missing_receptors');
    assert.equal(info.links.length, 1);
    assert.equal(info.links[0].url, 'https://example.gov/regulation');
    assert.equal(Siting.reasonInfo(b, 'wind', 'missing_key').state, 'unknown');
  });
  await check('wind/solar/off controls sync with map-layer changes and expose no-green summary', () => {
    const entries = [{id: 'siting_wind', siting: 'wind', type: 'siting'}, {id: 'siting_solar', siting: 'solar', type: 'siting'}];
    const groups = {siting_wind: {}, siting_solar: {}}, active = new Set([groups.siting_wind]);
    const map = {hasLayer: x => active.has(x), addLayer: x => active.add(x), removeLayer: x => active.delete(x)};
    const label = {}, selector = {value: '', closest: () => label, addEventListener(name, fn) { this[name] = fn; }}, summary = {};
    const controls = Siting.installControls({bundle: bundle(), selector, summary, map, layers: entries, groups});
    assert.equal(selector.value, 'wind'); assert.match(summary.textContent, /no green areas/);
    selector.value = 'solar'; selector.change();
    assert.equal(active.size, 1); assert.equal(active.has(groups.siting_solar), true);
    controls.select(''); assert.equal(active.size, 0); assert.equal(summary.hidden, true);
    map.addLayer(groups.siting_wind); controls.sync(); assert.equal(selector.value, 'wind');
    Siting.configureLegend(entries, bundle());
    assert.equal(entries[0].legend.length, 3); assert.match(entries[0].legendNote, /No green candidates|No areas pass/);
    assert.equal(entries[0].legend[2].label, 'Potentially buildable — passes mapped checks');
    assert.match(entries[0].legendNote, /No green candidates|No areas pass/);
  });
  await check('actual bundled Leaflet layer-event order never leaves both siting results active', () => {
    const leaflet = fs.readFileSync(path.join(root, 'assets/vendor/leaflet.js'), 'utf8');
    const source = fs.readFileSync(path.join(root, 'src/map.js'), 'utf8');
    // Execute the two actual bundled Leaflet methods against an eventful map
    // double. This verifies removal-before-addition and reentrant overlay events.
    const inputMethod = leaflet.match(/_onInputClick:(function\(\)\{[\s\S]*?\}),_checkDisabledLayers/)[1];
    const changeMethod = leaflet.match(/_onLayerChange:(function\(t\)\{[\s\S]*?\}),_createRadioElement/)[1];
    const entries = [{id: 'siting_wind', siting: 'wind', type: 'siting'},
      {id: 'siting_solar', siting: 'solar', type: 'siting'}, {id: 'water', type: 'geojson'}];
    const groups = Object.fromEntries(entries.map(e => [e.id, {id: e.id}]));
    const records = entries.map(e => ({name: e.id, layer: groups[e.id], overlay: true}));
    const active = new Set([groups.siting_wind, groups.water]), queued = [];
    let overlayHandler, captureClick, controls;
    const map = {hasLayer: x => active.has(x),
      on(types, fn) { assert.equal(types, 'overlayadd overlayremove'); overlayHandler = fn; },
      fire(type, record) { overlayHandler({type, ...record}); },
      addLayer(layer) { if (!active.has(layer)) { active.add(layer); control._onLayerChange({type: 'add', target: layer}); } },
      removeLayer(layer) { if (active.delete(layer)) control._onLayerChange({type: 'remove', target: layer}); }, closePopup() {}};
    const control = {_map: map, _handlingClick: false,
      _getLayer(id) { return records.find(r => r.layer.id === id); }, _refocusOnMap() {},
      _update() { this._layerControlInputs = records.map(record => ({layerId: record.layer.id, type: 'checkbox', checked: active.has(record.layer)})); }};
    control._onInputClick = vm.runInNewContext('(' + inputMethod + ')');
    control._onLayerChange = vm.runInNewContext('(' + changeMethod + ')', {h: layer => layer.id});
    control._update();
    function label(input) { return {querySelector(query) { return query === 'input' ? input : {dataset: {layer: input.layerId}}; }}; }
    const menu = {addEventListener(type, fn, capture) { assert.equal(type, 'click'); assert.equal(capture, true); captureClick = fn; },
      querySelectorAll() { return control._layerControlInputs.map(input => ({dataset: {layer: input.layerId}, closest: () => label(input)})); }};
    const environment = {map, catalogue: {layers: entries}, layerGroups: groups, layersMenu: menu,
      byId: new Map(entries.map(e => [e.id, e])), locationInspection: undefined,
      queueMicrotask: fn => queued.push(fn), decorateLayersMenu() {}, syncLayers() { controls?.sync(); }};
    const start = source.indexOf('layersMenu.addEventListener("click", event => {');
    const end = source.indexOf('opacity.addEventListener', start);
    vm.runInNewContext(source.slice(start, end), environment);
    const selector = {closest: () => ({}), addEventListener(name, fn) { this[name] = fn; }}, summary = {};
    controls = Siting.installControls({bundle: bundle(), selector, summary, map, layers: entries, groups});
    const flush = () => { while (queued.length) queued.shift()(); };
    const solar = control._layerControlInputs.find(i => i.layerId === 'siting_solar');
    solar.checked = true; solar.closest = () => label(solar);
    captureClick({target: solar}); control._onInputClick(); flush();
    assert.equal(active.has(groups.siting_solar), true); assert.equal(active.has(groups.siting_wind), false);
    assert.equal(active.has(groups.water), true); assert.equal(selector.value, 'solar');
    map.addLayer(groups.siting_wind); flush();
    assert.equal(active.has(groups.siting_wind), true); assert.equal(active.has(groups.siting_solar), false);
    assert.equal(selector.value, 'wind');
    selector.value = 'solar'; selector.change(); flush();
    assert.equal(active.has(groups.siting_solar), true); assert.equal(active.has(groups.siting_wind), false);
    selector.value = ''; selector.change(); flush();
    assert.deepEqual([...active], [groups.water]); assert.equal(summary.hidden, true);
  });
  await check('GridLayer uses embedded tiles, native nearest overzoom and bounded retention', async () => {
    global.L = {GridLayer: {extend(methods) { return class { constructor(options) { this.options = options; Object.assign(this, methods); } }; }}};
    let written;
    global.document = {createElement(tag) { assert.equal(tag, 'canvas'); return {setAttribute() {}, getContext() { return {
      createImageData: (w, h) => ({data: new Uint8ClampedArray(w * h * 4)}), putImageData: pixels => { written = pixels.data; }
    }; }}; }};
    const store = Siting.createStore(bundle(), {decoder: async () => tile(1)});
    const layer = Siting.createLayer({siting: 'wind'}, {pane: 'siting'}, store);
    assert.equal(layer.options.maxZoom, 17); assert.equal(layer.options.maxNativeZoom, 1);
    assert.equal(layer.options.noWrap, true); assert.equal(layer.options.keepBuffer, 1);
    await new Promise((resolve, reject) => layer.createTile({z: 1, x: 1, y: 1}, (error, canvas) => {
      if (error) return reject(error);
      assert.equal(canvas.width, 256); assert.deepEqual([...written.slice(0, 4)], [230, 172, 53, 172]); resolve();
    }));
    delete global.L; delete global.document;
  });
  await check('template loading, popup integration and collapsed shared legend remain intact', () => {
    const html = fs.readFileSync(path.join(root, 'src/map.html'), 'utf8');
    const map = fs.readFileSync(path.join(root, 'src/map.js'), 'utf8');
    const inspect = fs.readFileSync(path.join(root, 'src/inspect_map.js'), 'utf8');
    const script = fs.readFileSync(path.join(root, 'src/siting_results.js'), 'utf8');
    assert(html.indexOf('@@SITING_RESULTS_JS@@') < html.indexOf('@@MAP_JS@@'));
    assert.match(html, /id="siting-selector"/); assert.match(html, /<details id="map-legend"/);
    assert.match(map, /entry\.type === "siting"/); assert.match(map, /entry\[family\]/);
    assert.match(inspect, /controller\.signal\.aborted/); assert.match(inspect, /SitingResults\.inspect/);
    assert.doesNotMatch(script, /\bfetch\s*\(|XMLHttpRequest|eval\s*\(/);
  });
  const actualPath = process.argv[2] || path.join(root, 'outputs/screening/2026-11-25-ontario-siting-01/map_bundle.json');
  if (process.argv[2] || fs.existsSync(actualPath)) {
    await check('actual saved bundle profiles, source reasons, counts and high-ID colors agree', async () => {
      const b = JSON.parse(fs.readFileSync(actualPath, 'utf8'));
      const run = JSON.parse(fs.readFileSync(path.join(path.dirname(actualPath), 'run.json'), 'utf8'));
      assert.deepEqual(b.cellCounts, run.cell_counts);
      assert.equal(b.matrixVersion, run.matrix_version); assert.equal(b.agriculturalProfile, 'general_ontario');
      assert.equal(b.tileSize, 256); assert.equal(b.minZoom, 3); assert.equal(b.maxNativeZoom, 9);
      for (const tech of ['wind', 'solar']) {
        const profiles = b.profiles[tech], catalog = b.reasonCatalog[tech];
        assert(profiles.length > 256, 'Exercise profile IDs crossing the low byte');
        const rgb = new Uint8ClampedArray((profiles.length - 1) * 4);
        for (let id = 1; id < profiles.length; id++) {
          const profile = profiles[id]; let bits = 0n;
          assert([1, 2, 3].includes(profile.status));
          for (const key of profile.reasons) {
            assert(catalog[key]?.label, `Missing ${tech} reason ${key}`);
            bits |= BigInt(catalog[key].mask);
            const info = Siting.reasonInfo(b, tech, key); assert.equal(info.label, catalog[key].label);
            const retrieved = catalog[key].evidence?.inputs?.[0]?.retrieved_utc;
            if (retrieved) assert(info.evidenceText.includes('Retrieved: ' + retrieved.slice(0, 10)));
          }
          assert.equal(bits.toString(), profile.reason_bits);
          const states = profile.reasons.map(key => catalog[key].state);
          const expected = states.includes('no') ? 1 : states.some(s => s === 'unknown' || s === 'conditional') ? 2 : 3;
          assert.equal(profile.status, expected);
          if (tech === 'solar') assert(!profile.reasons.includes('wco_direct_listing'));
          rgb.set(pixel(id), (id - 1) * 4);
        }
        const painted = Siting.paintProfiles({data: rgb}, profiles, b.colors); assert.equal(painted.invalid, 0);
        for (let id = 1; id < profiles.length; id++) {
          assert.deepEqual([...painted.data.slice((id - 1) * 4, id * 4)], b.colors[profiles[id].status]);
        }
        const entries = [{type: 'siting', siting: tech}]; Siting.configureLegend(entries, b);
        if (b.cellCounts[tech]['3'] === 0) assert.match(entries[0].legendNote, /No green candidates|No areas pass/);
        if (b.assessmentLevel === 'regional_preliminary') {
          assert(b.cellCounts[tech]['3'] > 0, 'The regional run contains mapped candidates');
          assert.equal(entries[0].legend[2].label, 'Potentially buildable — no mapped regional conflict');
          const greenId = profiles.findIndex(p => p?.status === 3);
          assert(greenId > 0);
          assert(b.dueDiligence[tech].length > 0, 'Site checks remain visible for green candidates');
          const section = await Siting.inspect({bundle: b, sample: async () => ({kind: 'result', profile: profiles[greenId]})},
            {siting: tech, title: tech + ' siting'}, {lat: 50, lng: -85});
          assert.equal(section.items[0].value, 'Potentially buildable — no mapped regional conflict');
          assert.deepEqual(section.dueDiligence, b.dueDiligence[tech]);
          assert.match(section.note, /site verification and approvals are still required/);
        } else {
          assert.equal(b.cellCounts[tech]['3'], 0, 'The historical strict run records required unresolved checks everywhere');
        }
      }
    });
    await check('actual embedded PNG samples decode to exact native click profiles without a browser', async () => {
      const b = JSON.parse(fs.readFileSync(actualPath, 'utf8'));
      for (const tech of ['wind', 'solar']) {
        const store = Siting.createStore(b, {decoder: async encoded => decodeExportPNG(encoded)});
        let clicksChecked = 0;
        const native = Object.keys(b.tiles[tech]).filter(key => key.startsWith(b.maxNativeZoom + '/'));
        const selected = [...new Set([0, 1, Math.floor(native.length / 4), Math.floor(native.length / 2),
          Math.floor(3 * native.length / 4), native.length - 2, native.length - 1])].map(i => native[i]);
        for (const key of selected) {
          const [z, x, y] = key.split('/').map(Number), decoded = await store.read(tech, {z, x, y});
          assert.equal(decoded.width, 256); assert.equal(decoded.height, 256);
          const painted = Siting.paintProfiles(decoded, b.profiles[tech], b.colors); assert.equal(painted.invalid, 0);
          let sampleOffset = -1;
          for (let i = 0; i < decoded.data.length; i += 4) {
            assert([0, 255].includes(decoded.data[i + 3]));
            const id = Siting.profileId(decoded.data, i);
            if (id !== null) { assert(b.profiles[tech][id]); if (sampleOffset < 0) sampleOffset = i; }
          }
          if (sampleOffset < 0) continue;
          const point = sampleOffset / 4, px = point % 256, py = Math.floor(point / 256), world = 256 * 2 ** z;
          const lng = (x * 256 + px + .5) / world * 360 - 180;
          const lat = Math.atan(Math.sinh(Math.PI * (1 - 2 * (y * 256 + py + .5) / world))) * 180 / Math.PI;
          const found = await store.sample(tech, {lat, lng});
          assert.equal(found.kind, 'result'); assert.equal(found.profileId, Siting.profileId(decoded.data, sampleOffset));
          clicksChecked++;
        }
        assert(clicksChecked > 0, 'At least one opaque native profile must be inspected per technology');
      }
    });
  } else {
    console.log('skip - saved bundle contract checks (no output bundle supplied)');
  }
  console.log(`${checks} siting frontend checks passed.`);
})().catch(error => { console.error(error); process.exitCode = 1; });
