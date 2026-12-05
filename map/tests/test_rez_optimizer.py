"""Automated physics, placement geometry, deliverable, and JSC parity tests for the REZ Optimizer."""
from __future__ import annotations

import csv
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

from pyproj import Transformer
from shapely.geometry import Point, shape

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools/screening"))

from common import check_map_unchanged  # noqa: E402
from tools.optimizer.engine import (  # noqa: E402
    build_zone_catalog,
    compute_all_zones_summary,
    connection_cost_mcad,
    crf,
    load_cost_assumptions,
    optimize_solar_zone,
    optimize_wind_zone,
    place_turbines,
    solar_gross_cf,
    solar_shading_loss,
    turbine_power_curve,
    wake_loss_fraction,
    wind_gross_cf,
)

JSC_BIN = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc")
HTML_PATH = ROOT / "outputs/optimizer/REZ Zone Optimizer.html"
SUMMARY_CSV = ROOT / "outputs/optimizer/All Zones Screening LCOE Summary.csv"
MANIFEST_PATH = ROOT / "outputs/optimizer/manifest.json"


class RezOptimizerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.costs = load_cost_assumptions()
        cls.catalog = build_zone_catalog(ROOT)
        cls.by_id = {z["id"]: z for z in cls.catalog["zones"]}

    def test_physics_invariants(self) -> None:
        v_rated, curve = turbine_power_curve(5.0, 160.0, self.costs)
        self.assertGreaterEqual(v_rated, 10.0)
        self.assertLessEqual(v_rated, 13.5)
        self.assertEqual(curve[0]["p"], 0.0)
        self.assertEqual(curve[-1]["p"], 0.0)  # >= 25 m/s cut-out
        for i in range(len(curve) - 1):
            self.assertGreaterEqual(curve[i]["p"], 0.0)
            self.assertLessEqual(curve[i]["p"], 5.0)
            if curve[i + 1]["v"] < 25.0:
                self.assertGreaterEqual(curve[i + 1]["p"], curve[i]["p"])

        # Hub-height shear monotonicity
        cf100 = wind_gross_cf(7.5, 100.0, 5.0, 160.0, self.costs)
        cf120 = wind_gross_cf(7.5, 120.0, 5.0, 160.0, self.costs)
        cf140 = wind_gross_cf(7.5, 140.0, 5.0, 160.0, self.costs)
        self.assertLess(cf100, cf120)
        self.assertLess(cf120, cf140)

        # Wake-loss monotonicity
        w3 = wake_loss_fraction(3.0, 15, self.costs)
        w5 = wake_loss_fraction(5.0, 15, self.costs)
        w7 = wake_loss_fraction(7.0, 15, self.costs)
        w10 = wake_loss_fraction(10.0, 15, self.costs)
        self.assertGreater(w3, w5)
        self.assertGreater(w5, w7)
        self.assertGreater(w7, w10)
        self.assertEqual(wake_loss_fraction(7.0, 1, self.costs), 0.0)

        # Solar shading & tracker invariants
        s25 = solar_shading_loss(0.25, "single_axis")
        s40 = solar_shading_loss(0.40, "single_axis")
        s60 = solar_shading_loss(0.60, "single_axis")
        self.assertLess(s25, s40)
        self.assertLess(s40, s60)

        cf_fixed = solar_gross_cf(3.7, "fixed_tilt", 1.30, self.costs)
        cf_track = solar_gross_cf(3.7, "single_axis", 1.30, self.costs)
        self.assertGreater(cf_track, cf_fixed)

        # Connection cost & CRF invariants
        c5, p5, _ = connection_cost_mcad(100.0, 5.0, self.costs)
        c20, p20, _ = connection_cost_mcad(100.0, 20.0, self.costs)
        self.assertGreater(c20, c5)
        self.assertGreater(p20, p5)
        self.assertAlmostEqual(crf(0.07, 25), (0.07 * 1.07 ** 25) / (1.07 ** 25 - 1.0), places=9)

    def test_real_turbine_placement_containment_and_spacing(self) -> None:
        to_utm = Transformer.from_crs("EPSG:4326", "EPSG:26917", always_xy=True)
        run_cell_sources = [
            ("sw_wind_no550m_rez_1", "outputs/clustering/2026-11-29-sw-ontario-osm-02-wind-no550m/wind/cells.geojson"),
            ("sw_wind_no550m_rez_2", "outputs/clustering/2026-11-29-sw-ontario-osm-02-wind-no550m/wind/cells.geojson"),
            ("cs_wind_no550m_rez_1", "outputs/clustering/2026-11-29-central-shield-osm-02-wind-no550m/wind/cells.geojson"),
        ]
        spacing_d = 7.0
        rotor_d = 160.0
        spacing_m = spacing_d * rotor_d

        for zid, rel_cells in run_cell_sources:
            zone = self.by_id[zid]
            gj = json.loads((ROOT / rel_cells).read_text(encoding="utf-8"))
            geom_by_id = {f["properties"]["cell_id"]: shape(f["geometry"]) for f in gj["features"]}
            placed = place_turbines(zone, spacing_m, 25.0)
            self.assertGreater(len(placed), 0, f"No turbines placed for {zid}")

            for t in placed:
                cid = zone["cells"][t["cell_idx"]]["cell_id"]
                poly = geom_by_id[cid]
                self.assertTrue(
                    poly.contains(Point(t["lon"], t["lat"])) or poly.buffer(1e-5).contains(Point(t["lon"], t["lat"])),
                    f"Turbine {t} outside cell {cid}",
                )

            for i in range(len(placed)):
                e1, n1 = to_utm.transform(placed[i]["lon"], placed[i]["lat"])
                for j in range(i + 1, len(placed)):
                    e2, n2 = to_utm.transform(placed[j]["lon"], placed[j]["lat"])
                    dist = math.hypot(e2 - e1, n2 - n1)
                    self.assertGreaterEqual(dist, spacing_m - 2.0, f"Spacing violated in {zid}: {dist:.2f} < {spacing_m}")

    def test_deliverables_launchers_and_baseline_protection(self) -> None:
        self.assertTrue(HTML_PATH.is_file())
        self.assertLess(HTML_PATH.stat().st_size, 15_000_000)
        html = HTML_PATH.read_text(encoding="utf-8")
        self.assertNotIn("@@", html)
        self.assertNotIn("javascript:", html)
        for token in ("sw_wind_no550m_rez_1", "sw_wind_strict_all", "sw_solar_rez_1", "cs_solar_rez_1"):
            self.assertIn(token, html)

        self.assertTrue(SUMMARY_CSV.is_file())
        with SUMMARY_CSV.open(encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(len(rows), 43)
        for r in rows:
            lcoe = float(r["lcoe_cad_mwh"])
            mwh_1k = float(r["mwh_per_1k"])
            self.assertAlmostEqual(mwh_1k, 1000.0 / lcoe, delta=0.02)

        self.assertTrue(MANIFEST_PATH.is_file())
        manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        self.assertEqual(manifest["zones_total"], 43)

        cmd = ROOT / "Open REZ Zone Optimizer.command"
        bat = ROOT / "Open REZ Zone Optimizer.bat"
        self.assertTrue(cmd.is_file() and os.access(cmd, os.X_OK))
        self.assertNotIn(b"\r\n", cmd.read_bytes())
        self.assertTrue(bat.is_file())

        baseline = check_map_unchanged()
        self.assertTrue(baseline["unchanged"])
        self.assertEqual(baseline["file_count"], 125)

    def test_python_to_jsc_parity_and_ui_execution(self) -> None:
        if not JSC_BIN.exists():
            self.skipTest("JavaScriptCore jsc helper not found on this host")

        html = HTML_PATH.read_text(encoding="utf-8")
        scripts = re.findall(r"<script>(.*?)</script>", html, flags=re.S)
        self.assertEqual(len(scripts), 4)
        _, data_js, core_js, ui_js = scripts

        py_wind = optimize_wind_zone(self.by_id["sw_wind_no550m_rez_1"], None, self.costs)["selected"]
        py_solar = optimize_solar_zone(self.by_id["sw_solar_rez_1"], None, self.costs)["selected"]
        py_summary_count = len(compute_all_zones_summary(self.catalog, self.costs))

        assertions = f"""
const assert = (cond, msg) => {{ if (!cond) throw new Error("ASSERT FAIL: " + msg); }};
const api = window.__OPTIMIZER_API__;
assert(api && typeof api.optimizeWindZone === "function", "Optimizer API exported");
const byId = new Map(OPTIMIZER_DATA.zones.map(z => [z.id, z]));

// 1. Python <-> JS parity on Wind default zone
const wRes = api.optimizeWindZone(byId.get("sw_wind_no550m_rez_1"), {{}}, OPTIMIZER_DATA.costs);
assert(wRes.status === "ok" && wRes.selected, "Wind status ok");
const ws = wRes.selected;
const pyW = {json.dumps({k: v for k, v in py_wind.items() if k not in ("turbines", "selected_cell_indices")})};
for (const key of ["installed_mw", "net_gwh", "net_cf_pct", "wake_loss_pct", "grid_distance_km", "lcoe_cad_mwh", "mwh_per_1k"]) {{
  const rel = Math.abs(ws[key] - pyW[key]) / Math.max(1e-6, Math.abs(pyW[key]));
  assert(rel < 0.005, "Wind parity mismatch for " + key + ": js=" + ws[key] + " py=" + pyW[key]);
}}

// 2. Wind parameter monotonicity in JS
const w5 = api.optimizeWindZone(byId.get("sw_wind_no550m_rez_1"), {{ spacing_d: 5 }}, OPTIMIZER_DATA.costs).selected;
const w9 = api.optimizeWindZone(byId.get("sw_wind_no550m_rez_1"), {{ spacing_d: 9 }}, OPTIMIZER_DATA.costs).selected;
assert(w5.wake_loss_pct > ws.wake_loss_pct && ws.wake_loss_pct > w9.wake_loss_pct, "JS wake monotonicity");
const wHub140 = api.optimizeWindZone(byId.get("sw_wind_no550m_rez_1"), {{ hub_height_m: 140 }}, OPTIMIZER_DATA.costs).selected;
const wHub100 = api.optimizeWindZone(byId.get("sw_wind_no550m_rez_1"), {{ hub_height_m: 100 }}, OPTIMIZER_DATA.costs).selected;
assert(wHub140.net_cf_pct > wHub100.net_cf_pct, "JS hub-height shear monotonicity");
const wMaxE = api.optimizeWindZone(byId.get("sw_wind_no550m_rez_1"), {{ objective: "max_energy" }}, OPTIMIZER_DATA.costs).selected;
assert(wMaxE.net_gwh >= ws.net_gwh, "JS max_energy objective");

// 3. Python <-> JS parity on Solar zone + parameter checks
const sRes = api.optimizeSolarZone(byId.get("sw_solar_rez_1"), {{}}, OPTIMIZER_DATA.costs);
assert(sRes.status === "ok" && sRes.selected, "Solar status ok");
const ss = sRes.selected;
const pyS = {json.dumps({k: v for k, v in py_solar.items() if k != "selected_cell_indices"})};
for (const key of ["installed_mw", "net_gwh", "net_cf_pct", "shading_loss_pct", "grid_distance_km", "lcoe_cad_mwh", "mwh_per_1k"]) {{
  const rel = Math.abs(ss[key] - pyS[key]) / Math.max(1e-6, Math.abs(pyS[key]));
  assert(rel < 0.005, "Solar parity mismatch for " + key + ": js=" + ss[key] + " py=" + pyS[key]);
}}
const sFixed = api.optimizeSolarZone(byId.get("sw_solar_rez_1"), {{ tracking: "fixed_tilt" }}, OPTIMIZER_DATA.costs).selected;
assert(ss.net_cf_pct > sFixed.net_cf_pct, "JS single_axis > fixed_tilt CF");

// 4. All-zones summary & CSV
const summary = api.computeAllZonesSummary(OPTIMIZER_DATA, OPTIMIZER_DATA.costs);
assert(summary.length === {py_summary_count}, "Summary length mismatch: " + summary.length);
const csvText = api.summaryToCsv(summary);
assert(csvText.split("\\n").length > {py_summary_count}, "CSV rows generated");

// 5. Boot UI harness against real OPTIMIZER_UI_JS
assert(document.getElementById("kpi-lcoe").textContent.includes("$/MWh"), "KPI LCOE populated");
assert(document.getElementById("kpi-mw").textContent.includes("MW"), "KPI MW populated");
assert(document.getElementById("chart-1").children.length > 0, "Chart 1 SVG rendered");
assert(document.getElementById("chart-2").children.length > 0, "Chart 2 SVG rendered");
assert(document.getElementById("chart-3").children.length > 0, "Chart 3 SVG rendered");
assert(document.getElementById("chart-4").children.length > 0, "Chart 4 SVG rendered");
print("JSC_OPTIMIZER_PASS");
"""

        harness = """
var window = globalThis;
var elements = {};
function makeNode(tag, id) {
  return {
    tagName: (tag || "DIV").toUpperCase(),
    id: id || "",
    value: "",
    min: "", max: "", step: "",
    checked: false,
    hidden: false,
    textContent: "",
    innerHTML: "",
    style: {},
    dataset: {},
    children: [],
    firstChild: null,
    classList: { toggle() {}, add() {}, remove() {} },
    viewBox: { baseVal: { width: 460, height: 195 } },
    setAttribute(k, v) { this[k] = v; },
    appendChild(child) { this.children.push(child); this.firstChild = this.children[0] || null; return child; },
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx >= 0) this.children.splice(idx, 1);
      this.firstChild = this.children[0] || null;
    },
    addEventListener() {},
    click() {},
    remove() {},
  };
}
var document = {
  getElementById(id) { return (elements[id] ??= makeNode("div", id)); },
  createElement(tag) { return makeNode(tag, ""); },
  createElementNS(_ns, tag) { return makeNode(tag, ""); },
  querySelector(sel) {
    if (sel.includes('name="tech"')) return elements["__tech_wind"] ??= Object.assign(makeNode("input", "__tech_wind"), { value: "wind", checked: true });
    return null;
  },
  querySelectorAll(sel) {
    if (sel.includes('name="tech"')) {
      return [
        elements["__tech_wind"] ??= Object.assign(makeNode("input", "__tech_wind"), { value: "wind", checked: true }),
        elements["__tech_solar"] ??= Object.assign(makeNode("input", "__tech_solar"), { value: "solar", checked: false }),
      ];
    }
    return [];
  },
  body: makeNode("body", "body"),
};
// Seed default input values
document.getElementById("wind-rating").value = "5";
document.getElementById("wind-diameter").value = "160";
document.getElementById("wind-hub").value = "120";
document.getElementById("wind-spacing").value = "7";
document.getElementById("solar-tracking").value = "single_axis";
document.getElementById("solar-gcr").value = "0.40";
document.getElementById("solar-dc-ac").value = "1.30";
document.getElementById("solar-cap").value = "250";
document.getElementById("max-grid-dist").value = "20";
document.getElementById("objective-select").value = "min_lcoe";
var URL = { createObjectURL: () => "blob:mock", revokeObjectURL() {} };
var Blob = function() {};
function mockLayer() {
  return {
    addTo() { return this; },
    clearLayers() {},
    bindTooltip() { return this; },
    bindPopup() { return this; },
  };
}
var L = {
  map: () => ({
    attributionControl: { setPrefix() {} },
    removeLayer() {},
    fitBounds() {},
  }),
  control: { scale: () => ({ addTo() {} }) },
  tileLayer: () => mockLayer(),
  layerGroup: () => mockLayer(),
  polyline: () => mockLayer(),
  polygon: () => mockLayer(),
  marker: () => mockLayer(),
  circleMarker: () => mockLayer(),
  divIcon: (o) => o,
};
"""

        full_js = "\n".join([harness, data_js, core_js, ui_js, assertions])
        with tempfile.TemporaryDirectory() as tmpdir:
            js_file = Path(tmpdir) / "test_optimizer.js"
            js_file.write_text(full_js, encoding="utf-8")
            res = subprocess.run([str(JSC_BIN), str(js_file)], capture_output=True, text=True, check=False)
        self.assertEqual(res.returncode, 0, f"jsc failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
        self.assertIn("JSC_OPTIMIZER_PASS", res.stdout)


if __name__ == "__main__":
    unittest.main()
