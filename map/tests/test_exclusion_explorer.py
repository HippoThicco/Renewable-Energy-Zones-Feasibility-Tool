"""Verify consolidated Exclusion Sensitivity Explorer HTML, Open/Reference/Limited/Custom modes, online links & bitmasks."""
from __future__ import annotations

import base64
from io import BytesIO
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

import numpy as np
from PIL import Image
import pyogrio

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/screening"))

from common import check_map_unchanged, read_json  # noqa: E402

EXPLORER_DIR = ROOT / "outputs/screening/2026-11-30-exclusion-explorer"
EXPLORER_HTML = EXPLORER_DIR / "Exclusion Sensitivity Explorer.html"
MANIFEST_PATH = EXPLORER_DIR / "manifest.json"
JSC_BIN = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc")


def _extract_payload(html: str) -> dict:
    match = re.search(r"const D\s*=\s*(\{.*?\});\n", html, flags=re.S)
    if not match:
        raise AssertionError("Could not locate embedded const D payload in Explorer HTML")
    return json.loads(match.group(1))


def _decode_region_bitmask(region: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    b64 = region["image"].split(",", 1)[1]
    img = Image.open(BytesIO(base64.b64decode(b64)))
    rgba = np.array(img, dtype=np.uint8)
    assert rgba.ndim == 3 and rgba.shape[2] == 4
    alpha_vals = {int(v) for v in np.unique(rgba[..., 3])}
    assert alpha_vals <= {0, 255}, f"Non-binary alpha detected: {alpha_vals}"
    dom = rgba[..., 3] == 255
    masks = (
        rgba[..., 0].astype(np.uint32)
        | (rgba[..., 1].astype(np.uint32) << np.uint32(8))
        | (rgba[..., 2].astype(np.uint32) << np.uint32(16))
    )
    row_areas = np.asarray(region["rowAreaKm2"], dtype=np.float64)
    return masks, dom, row_areas


def _area_km2(bool_mask: np.ndarray, row_areas: np.ndarray) -> float:
    return float((bool_mask.sum(axis=1) * row_areas).sum())


class ExclusionExplorerTest(unittest.TestCase):
    def test_explorer_build_modes_links_and_protected_baseline(self) -> None:
        self.assertTrue(EXPLORER_HTML.exists(), "Explorer HTML missing")
        self.assertTrue(MANIFEST_PATH.exists(), "Explorer manifest missing")
        size_mb = EXPLORER_HTML.stat().st_size / 1e6
        self.assertLess(size_mb, 10.0, f"Explorer HTML too large: {size_mb:.2f} MB")

        manifest = read_json(MANIFEST_PATH)
        self.assertEqual(manifest["default_region"], "ontario_all")
        self.assertEqual(set(manifest["regions"].keys()), {"ontario_all", "central_shield", "sw_ontario"})
        self.assertEqual(manifest["regions"]["ontario_all"]["layers_count"], 14)
        self.assertEqual(manifest["regions"]["ontario_all"]["modes_count"], 4)
        self.assertEqual(manifest["regions"]["central_shield"]["layers_count"], 13)
        self.assertEqual(manifest["regions"]["central_shield"]["modes_count"], 4)
        self.assertEqual(manifest["regions"]["sw_ontario"]["layers_count"], 13)
        self.assertEqual(manifest["regions"]["sw_ontario"]["modes_count"], 4)
        self.assertEqual(check_map_unchanged()["file_count"], 125)

        payload = _extract_payload(EXPLORER_HTML.read_text(encoding="utf-8"))
        for reg_id, reg in payload["regions"].items():
            self.assertEqual(set(reg["modes"].keys()), {"open", "reference", "limited"})
            for m_id, mode_obj in reg["modes"].items():
                self.assertIn("wind", mode_obj, f"{reg_id}/{m_id} missing wind bits")
                self.assertIn("solar", mode_obj, f"{reg_id}/{m_id} missing solar bits")
            for layer in reg["layers"]:
                links = layer.get("links") or []
                self.assertGreaterEqual(len(links), 1, f"{reg_id}/{layer['key']} missing online source links")
                for lnk in links:
                    self.assertTrue(lnk.get("label"), f"Empty link label in {reg_id}/{layer['key']}")
                    self.assertRegex(lnk.get("url", ""), r"^https://\S+$", f"Invalid URL in {reg_id}/{layer['key']}: {lnk}")

    def test_ontario_all_bitmask_lossless_and_modes(self) -> None:
        html = EXPLORER_HTML.read_text(encoding="utf-8")
        payload = _extract_payload(html)
        self.assertEqual(payload["defaultRegionId"], "ontario_all")

        ont = payload["regions"]["ontario_all"]
        modes = ont["modes"]
        masks, dom, row_areas = _decode_region_bitmask(ont)

        domain_km2 = _area_km2(dom, row_areas)
        self.assertAlmostEqual(domain_km2, 986005.2, delta=986005.2 * 0.005)
        self.assertEqual(ont["totalMunisCount"], 414)

        wco = read_json(ROOT / "data/public_sources/wco-september-2025.json")
        listed_ids = {
            str(e["official_boundary_match"]["id"])
            for e in wco["entries"]
            if e.get("official_boundary_match") and e["official_boundary_match"]["tier"] != "Upper Tier Municipality"
        }
        munis_df = pyogrio.read_dataframe(ROOT / "data/snapshots/ontario-municipalities-land.geojson")
        uniq_mids = set(munis_df["MUNID"].astype(str).str.replace(r"\.0$", "", regex=True))
        self.assertEqual(ont["unwillingMunisCount"], len(uniq_mids & listed_ids))

        def _mode_km2(m_id: str, tech: str) -> float:
            mk = np.uint32(0)
            for b in modes[m_id][tech]:
                mk |= np.uint32(1 << b)
            return _area_km2(dom & ((masks & mk) == 0), row_areas)

        for tech in ("wind", "solar"):
            open_km2 = _mode_km2("open", tech)
            ref_km2 = _mode_km2("reference", tech)
            lim_km2 = _mode_km2("limited", tech)
            self.assertGreater(open_km2, ref_km2)
            self.assertGreater(ref_km2, lim_km2)
            self.assertAlmostEqual(open_km2, 472238.9, delta=472238.9 * 0.02)

        self.assertAlmostEqual(_mode_km2("reference", "wind"), 400185.9, delta=400185.9 * 0.03)
        self.assertAlmostEqual(_mode_km2("limited", "wind"), 29057.1, delta=29057.1 * 0.03)

    def test_central_shield_bitmask_lossless_and_modes(self) -> None:
        html = EXPLORER_HTML.read_text(encoding="utf-8")
        payload = _extract_payload(html)
        cs = payload["regions"]["central_shield"]
        modes = cs["modes"]
        masks, dom, row_areas = _decode_region_bitmask(cs)

        domain_km2 = _area_km2(dom, row_areas)
        self.assertAlmostEqual(domain_km2, 42098.6, delta=250.0)
        self.assertEqual(cs["totalMunisCount"], 80)
        self.assertEqual(cs["unwillingMunisCount"], 28)

        def _mode_km2(m_id: str, tech: str) -> float:
            mk = np.uint32(0)
            for b in modes[m_id][tech]:
                mk |= np.uint32(1 << b)
            return _area_km2(dom & ((masks & mk) == 0), row_areas)

        self.assertAlmostEqual(_mode_km2("reference", "wind"), 7445.4, delta=7445.4 * 0.025)
        self.assertGreater(_mode_km2("reference", "solar"), _mode_km2("limited", "solar") * 10.0)
        self.assertLess(_mode_km2("limited", "wind"), 200.0)
        self.assertGreater(_mode_km2("open", "wind"), 15000.0)

    def test_sw_ontario_bitmask_lossless_and_unwilling_area(self) -> None:
        html = EXPLORER_HTML.read_text(encoding="utf-8")
        payload = _extract_payload(html)
        sw = payload["regions"]["sw_ontario"]
        masks, dom, row_areas = _decode_region_bitmask(sw)

        domain_km2 = _area_km2(dom, row_areas)
        self.assertAlmostEqual(domain_km2, 38085.6, delta=200.0)
        self.assertEqual(sw["totalMunisCount"], 105)
        self.assertEqual(sw["unwillingMunisCount"], 66)

        sw_run = read_json(ROOT / "outputs/screening/2026-11-29-sw-ontario-osm-01/run.json")
        expected_unw_km2 = sw_run["counts"]["wind"]["exclusion_reasons"]["unwilling_municipality"] * 0.0025
        actual_unw_km2 = _area_km2(dom & ((masks & np.uint32(1 << 8)) != 0), row_areas)
        self.assertAlmostEqual(actual_unw_km2, expected_unw_km2, delta=expected_unw_km2 * 0.015)

    def test_explorer_js_runtime_via_jsc(self) -> None:
        if not JSC_BIN.exists():
            self.skipTest("JavaScriptCore jsc binary not available")
        html = EXPLORER_HTML.read_text(encoding="utf-8")
        self.assertNotIn("__PAYLOAD__", html)
        scripts = re.findall(r"<script\b[^>]*>([\s\S]*?)</script>", html)
        self.assertGreaterEqual(len(scripts), 2)
        explorer_src = next((s for s in scripts if "window.__EXPLORER_API__" in s), None)
        self.assertIsNotNone(explorer_src, "Explorer runtime script missing from HTML")

        syntax_checks = "\n".join(
            f"new Function({json.dumps(scr)});" for scr in scripts
        )

        assertions_js = r"""
function assert(cond, msg) { if (!cond) throw new Error(msg || 'Assertion failed'); }
assert.equal = (a, b, m) => { if (a !== b) throw new Error((m || 'Not equal') + ': ' + a + ' !== ' + b); };
assert.notEqual = (a, b, m) => { if (a === b) throw new Error((m || 'Should differ') + ': ' + a); };
assert.deepEqual = (a, b, m) => { if (JSON.stringify(a) !== JSON.stringify(b)) throw new Error((m || 'Deep mismatch') + ': ' + JSON.stringify(a) + ' vs ' + JSON.stringify(b)); };

const api = window.__EXPLORER_API__;
assert(api, 'window.__EXPLORER_API__ exposed');
const D = JSON.parse(__PAYLOAD_JSON__);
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

// 1. Default opening region = ontario_all, mode = reference, tech = wind
let st = api.getState();
assert.equal(st.regionId, 'ontario_all');
assert.equal(st.modeId, 'reference');
assert.equal(st.tech, 'wind');
assert.equal(st.hasSlopeSwitch, false);
assert.equal(st.slopeBits, null);
assert.deepEqual(st.modes, ['open', 'reference', 'limited', 'custom']);
assert.equal(api.getRegionCatalog().length, 14);
assert(!st.activeBits.includes(0), 'Reference Access should not blanket-exclude Forest');
assert(st.activeBits.includes(5) && st.activeBits.includes(7), 'Wind Reference includes 550m and WCO');

// Verify external links are outside <label> and sources directory populated
const groupsHtml = document.getElementById('groups-container').innerHTML;
const labelTags = groupsHtml.match(/<label\b[^>]*>[\s\S]*?<\/label>/gi) || [];
assert(labelTags.length > 0 && labelTags.every(lbl => !/<a\b/i.test(lbl)), 'Links must sit outside <label>');
assert(groupsHtml.includes('target="_blank" rel="noopener noreferrer"'), 'Clickable links present');
assert(!groupsHtml.includes('javascript:'), 'No javascript: URLs');
const dirHtml = document.getElementById('sources-directory').innerHTML;
const srcCountText = document.getElementById('sources-count').textContent;
assert(dirHtml.includes('https://') && /\d+ online datasets/.test(srcCountText), 'Sources directory populated');

// 2. Direct 14-bit computeWithMasks test on synthetic 10x10 grid
{
  const W = 10, H = 10;
  const cMasks = new Uint32Array(W * H);
  const cDom = new Uint8Array(W * H);
  const cOut = new Uint32Array(W * H);
  const cAreas = new Array(H).fill(0.1);
  for (let i = 0; i < 90; i++) cDom[i] = 1;
  for (let b = 0; b < 14; b++) cMasks[b] = (1 << b) >>> 0;
  for (let i = 14; i < 40; i++) cMasks[i] = ((1 << 0) | (1 << 5) | (1 << 7)) >>> 0;
  let allBitsMask = 0;
  for (let b = 0; b < 14; b++) allBitsMask = (allBitsMask | (1 << b)) >>> 0;
  const res = api.computeWithMasks(cMasks, cDom, cAreas, W, H, allBitsMask, -1, 'viable_blocked', cOut);
  assert(Math.abs(res.totalDomainKm2 - 9.0) < 1e-9);
  assert(Math.abs(res.viableKm2 - 5.0) < 1e-9);
  for (let b = 0; b < 14; b++) {
    assert(Math.abs(res.soleKm2[b] - 0.1) < 1e-9, 'Bit ' + b + ' soleKm2 mismatch');
  }
  assert.equal(cOut[95], 0, 'Out-of-domain pixel stays transparent 0');
}

// 3. Full-grid ontario_all synthetic buffer -> test Open / Reference / Limited / Make My Own / Tech toggle / soleUnlockKm2
const oW = ontMeta.width, oH = ontMeta.height;
const oMasks = new Uint32Array(oW * oH);
const oDom = new Uint8Array(oW * oH);
const ottawaIdx = latLngToIdx(ontMeta, 45.35, -75.75);
const farNorthIdx = latLngToIdx(ontMeta, 53.50, -88.00);
for (let i = 5000; i < 5200; i++) oDom[i] = 1;
for (let b = 0; b < 14; b++) oMasks[5000 + b] = (1 << b) >>> 0;
for (let i = 5014; i < 5060; i++) oMasks[i] = ((1 << 0) | (1 << 5) | (1 << 7)) >>> 0;
oDom[ottawaIdx] = 1;
oMasks[ottawaIdx] = ((1 << 0) | (1 << 5) | (1 << 12)) >>> 0; // blocked in limited (0,5); only 5 in reference; airport_6km (12) unchecked
oDom[farNorthIdx] = 1;
oMasks[farNorthIdx] = (1 << 10) >>> 0;

const oOutData = { data: new Uint8ClampedArray(oW * oH * 4) };
const oOut32 = new Uint32Array(oOutData.data.buffer);
let putCalls = 0;
api.registerDecodedRegion('ontario_all', {
  width: oW, height: oH, masks: oMasks, domain: oDom, totalRuleKm2: new Float64Array(24),
  outCanvas: { tagName: 'CANVAS', width: oW, height: oH, style: {} },
  outCtx: { putImageData() { putCalls++; } },
  imgData: oOutData, out32: oOut32,
});
assert(putCalls >= 1, 'putImageData invoked');

// Open >= Reference > Limited monotonicity
api.setMode('open');
const openKm2 = api.getState().lastResult.viableKm2;
api.setMode('reference');
const refKm2 = api.getState().lastResult.viableKm2;
api.setMode('limited');
const limKm2 = api.getState().lastResult.viableKm2;
assert(openKm2 > refKm2 && refKm2 > limKm2, 'Expected open > reference > limited');

// Switching tech Wind <-> Solar in Reference Access updates activeBits (drops 550m & WCO for solar)
api.setMode('reference');
api.setTech('solar');
st = api.getState();
assert.equal(st.tech, 'solar');
assert.equal(st.modeId, 'reference');
assert(!st.activeBits.includes(5) && !st.activeBits.includes(7), 'Solar drops 550m and WCO');
api.setTech('wind');
assert(api.getState().activeBits.includes(5) && api.getState().activeBits.includes(7));

// Exact soleUnlockKm2 identity on Limited Access
for (const bitToDrop of [0, 2, 5, 6, 7, 9]) {
  api.setMode('limited');
  const before = api.getState().lastResult;
  const expectedUnlock = before.soleKm2[bitToDrop];
  assert(expectedUnlock > 0, 'Expected positive sole unlock for bit ' + bitToDrop);
  api.setBit(bitToDrop, false);
  const after = api.getState();
  assert.equal(after.modeId, 'custom', 'Editing a checkbox activates Make My Own (custom) mode');
  assert(Math.abs((after.lastResult.viableKm2 - before.viableKm2) - expectedUnlock) < 1e-9, 'Unlock identity mismatch bit ' + bitToDrop);
}

// Make My Own preserves saved customBits when toggling away to Limited and back to Custom
api.copyModeToCustom('open');
api.setBit(13, true); // custom = Open + Far from grid (>25km)
const savedCustom = api.getState().activeBits.slice();
assert.equal(api.getState().modeId, 'custom');
assert(savedCustom.includes(13) && !savedCustom.includes(0));
api.setMode('limited');
assert.equal(api.getState().modeId, 'limited');
assert(api.getState().activeBits.includes(0));
api.setMode('custom');
assert.equal(api.getState().modeId, 'custom');
assert.deepEqual(api.getState().activeBits, savedCustom, 'Restored Make My Own selection');

// Clear All in Custom makes 100% domain viable
api.clearAllCustom();
assert.equal(api.getState().modeId, 'custom');
assert(Math.abs(api.getState().lastResult.viableKm2 - api.getState().lastResult.totalDomainKm2) < 1e-9);

// Display modes & spotlight
api.setMode('limited');
api.setSpotlight(0);
api.setDisplayMode('viable_blocked');
assert.notEqual(oOut32[5000], 0);
assert.notEqual(oOut32[5000], oOut32[5014]);
assert.equal(oOut32[10], 0);
api.setSpotlight(-1);
api.setDisplayMode('viable_only');
assert.equal(oOut32[5000], 0);
assert.notEqual(oOut32[5150], 0);

// Click inspector + Markdown export with mode name and online links
api.setMode('limited');
const ottInsp = api.inspectLatLng({ lat: 45.35, lng: -75.75 });
assert.equal(ottInsp.inDomain, true);
assert(ottInsp.activeRules.includes('forest') && ottInsp.activeRules.includes('wind_setback_550m'));
assert(ottInsp.inactiveRules.includes('airport_6km'));
assert(ottInsp.municipality.includes('OTTAWA'), 'Expected OTTAWA, got ' + ottInsp.municipality);

const fnInsp = api.inspectLatLng({ lat: 53.50, lng: -88.00 });
assert.equal(fnInsp.inDomain, true);
assert.equal(fnInsp.activeRules.length, 0);
assert(fnInsp.inactiveRules.includes('crown_all'));
assert(fnInsp.municipality.includes('Unorganized Territory'), 'Expected Unorganized, got ' + fnInsp.municipality);
assert.equal(api.inspectLatLng({ lat: 45.50, lng: -73.57 }).inDomain, false);

const decisionTxt = api.exportDecisionText();
assert(decisionTxt.includes('All of Ontario'));
assert(decisionTxt.includes('Access Mode: Limited Access'));
assert(decisionTxt.includes('Technology: Wind (~4 MW/km²)'));
assert(decisionTxt.includes('https://open.canada.ca/'));

// 4. Switch to central_shield -> Reference starts with Slope >15 deg (12) & no Forest (0), Solar uses 50m (6)
const fitsBefore = fits;
api.setMode('reference');
api.setRegion('central_shield');
st = api.getState();
assert.equal(st.regionId, 'central_shield');
assert.equal(st.modeId, 'reference');
assert.equal(st.hasSlopeSwitch, true);
assert.deepEqual(st.slopeBits, { gt10: 11, gt15: 12 });
assert(st.activeBits.includes(12) && !st.activeBits.includes(0));
assert(fits > fitsBefore, 'fitBounds called on switch');
assert(document.getElementById('sources-directory').innerHTML.includes('openstreetmap.org'));

api.setTech('solar');
assert(api.getState().activeBits.includes(6) && !api.getState().activeBits.includes(5), 'Solar uses 50m clearance bit 6');

api.setSlopeMode('gt10');
assert.equal(api.getState().modeId, 'custom');
assert.equal(api.getState().slopeMode, 'gt10');
assert(api.getState().activeBits.includes(11) && !api.getState().activeBits.includes(12));
api.setSlopeMode('off');
assert(!api.getState().activeBits.includes(11) && !api.getState().activeBits.includes(12));

const csW = csMeta.width, csH = csMeta.height;
const csMasks = new Uint32Array(csW * csH);
const csDom = new Uint8Array(csW * csH);
const huntsvilleIdx = latLngToIdx(csMeta, 45.32, -79.22);
csDom[huntsvilleIdx] = 1;
csMasks[huntsvilleIdx] = ((1 << 0) | (1 << 5)) >>> 0;
const csOut = { data: new Uint8ClampedArray(csW * csH * 4) };
api.registerDecodedRegion('central_shield', {
  width: csW, height: csH, masks: csMasks, domain: csDom, totalRuleKm2: new Float64Array(24),
  outCanvas: { tagName: 'CANVAS', width: csW, height: csH, style: {} },
  outCtx: { putImageData() {} }, imgData: csOut, out32: new Uint32Array(csOut.data.buffer),
});
const csInsp = api.inspectLatLng({ lat: 45.32, lng: -79.22 });
assert.equal(csInsp.inDomain, true);
assert(csInsp.municipality.includes('HUNTSVILLE'), 'Expected HUNTSVILLE, got ' + csInsp.municipality);

api.setRegion('sw_ontario');
assert.equal(api.getState().regionId, 'sw_ontario');
print('JSC_PASS');
"""

        payload_match = re.search(r"const D\s*=\s*(\{.*?\});\n", explorer_src, flags=re.S)
        self.assertIsNotNone(payload_match)
        payload_json_literal = json.dumps(payload_match.group(1))

        harness_prefix = """
if (typeof console === 'undefined') { globalThis.console = { log: print, warn: print, error: print }; }
var elements = {};
function makeEl(id) {
  return {
    id: id,
    value: id === 'opacity-slider' ? '74' : id === 'display-mode' ? 'viable_blocked' : '',
    checked: id === 'ov-munis' || id === 'ov-box',
    textContent: '',
    innerHTML: '',
    style: {},
    dataset: {},
    classList: { toggle() {}, add() {}, remove() {} },
    onclick: null, onchange: null, oninput: null,
    focus() {}, select() {},
  };
}
var activeLayers = new Set();
var fits = 0;
var mockMap = {
  panes: {}, events: {},
  fitBounds() { fits++; },
  createPane(name) { this.panes[name] = { style: {} }; },
  getPane(name) { return this.panes[name]; },
  hasLayer(layer) { return activeLayers.has(layer); },
  addLayer(layer) { activeLayers.add(layer); },
  removeLayer(layer) { activeLayers.delete(layer); },
  on(name, fn) { this.events[name] = fn; },
};
var window = { mock_map: mockMap };
window.window = window;
var Image = undefined;
var navigator = {};
var document = {
  getElementById(id) { return (elements[id] ??= makeEl(id)); },
  querySelector(sel) { return sel === '.folium-map' ? { id: 'mock_map' } : null; },
  querySelectorAll() { return []; },
  createElement() { return { getContext() { return null; } }; },
};
var L = {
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
        _updateOpacity() {},
        _updateZIndex() {},
        setOpacity(v) { this.options.opacity = v; return this; },
        setBounds(b) { this._bounds = b; return this; },
        addTo(m) { m.addLayer(this); return this; },
      };
      return Overlay;
    },
    prototype: {
      initialize(url, bounds, options = {}) {
        this._url = url;
        this._bounds = bounds;
        this.options = options;
      },
    },
  },
};
"""
        full_js = (
            harness_prefix
            + "\n"
            + syntax_checks
            + "\n"
            + explorer_src
            + "\n"
            + assertions_js.replace("__PAYLOAD_JSON__", payload_json_literal)
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            js_file = Path(tmpdir) / "run_explorer_jsc_test.js"
            js_file.write_text(full_js, encoding="utf-8")
            res = subprocess.run([str(JSC_BIN), str(js_file)], capture_output=True, text=True, check=False)
        self.assertEqual(res.returncode, 0, f"jsc test failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
        self.assertIn("JSC_PASS", res.stdout)


if __name__ == "__main__":
    unittest.main()
