(function () {
  "use strict";

  const API = window.__OPTIMIZER_API__;
  const DATA = OPTIMIZER_DATA;
  const ZONES = DATA.zones || [];
  const ZONE_BY_ID = new Map(ZONES.map((z) => [z.id, z]));
  const COSTS = DATA.costs;
  const DEFAULT_ZONE_ID = DATA.defaultZoneId || (ZONES[0] ? ZONES[0].id : "");

  const els = {
    zoneSelect: document.getElementById("zone-select"),
    windControls: document.getElementById("wind-controls"),
    solarControls: document.getElementById("solar-controls"),
    windRating: document.getElementById("wind-rating"),
    windDiameter: document.getElementById("wind-diameter"),
    windHub: document.getElementById("wind-hub"),
    windSpacing: document.getElementById("wind-spacing"),
    solarTracking: document.getElementById("solar-tracking"),
    solarGcr: document.getElementById("solar-gcr"),
    solarDcAc: document.getElementById("solar-dc-ac"),
    solarCap: document.getElementById("solar-cap"),
    maxGridDist: document.getElementById("max-grid-dist"),
    objective: document.getElementById("objective-select"),
    btnRun: document.getElementById("btn-run"),
    zoneFacts: document.getElementById("zone-facts"),
    statusBanner: document.getElementById("status-banner"),
    mapTitle: document.getElementById("map-title"),
    legendTurbines: document.getElementById("legend-turbines"),
    kpiMw: document.getElementById("kpi-mw"),
    kpiMwSub: document.getElementById("kpi-mw-sub"),
    kpiGwh: document.getElementById("kpi-gwh"),
    kpiGwhSub: document.getElementById("kpi-gwh-sub"),
    kpiCf: document.getElementById("kpi-cf"),
    kpiCfSub: document.getElementById("kpi-cf-sub"),
    kpiLossLabel: document.getElementById("kpi-loss-label"),
    kpiLoss: document.getElementById("kpi-loss"),
    kpiLossSub: document.getElementById("kpi-loss-sub"),
    kpiGrid: document.getElementById("kpi-grid"),
    kpiGridSub: document.getElementById("kpi-grid-sub"),
    kpiLcoe: document.getElementById("kpi-lcoe"),
    kpiLcoeSub: document.getElementById("kpi-lcoe-sub"),
    chart1Title: document.getElementById("chart1-title"),
    chart1Meta: document.getElementById("chart1-meta"),
    chart2Title: document.getElementById("chart2-title"),
    chart2Meta: document.getElementById("chart2-meta"),
    chart3Meta: document.getElementById("chart3-meta"),
    chart4Meta: document.getElementById("chart4-meta"),
    chart1: document.getElementById("chart-1"),
    chart2: document.getElementById("chart-2"),
    chart3: document.getElementById("chart-3"),
    chart4: document.getElementById("chart-4"),
    lcoeSplit: document.getElementById("lcoe-split"),
    compareModal: document.getElementById("compare-modal"),
    compareTbody: document.getElementById("compare-tbody"),
    costsModal: document.getElementById("costs-modal"),
    costsBody: document.getElementById("costs-modal-body"),
  };

  let allZonesSummary = API.computeAllZonesSummary(DATA, COSTS);
  let compareFilter = "all";
  let compareSortKey = "lcoe_cad_mwh";
  let compareSortAsc = true;
  let lastZoneId = "";

  /* ---------------- Leaflet Map Setup ---------------- */
  const map = L.map("optimizer-map", {
    center: [44.2, -80.4],
    zoom: 9,
    preferCanvas: true,
    zoomControl: true,
  });
  map.attributionControl.setPrefix(false);
  L.control.scale({ metric: true, imperial: false, position: "bottomleft" }).addTo(map);

  const baseLayers = {};
  for (const key of ["grey", "satellite", "osm"]) {
    const cfg = BASEMAPS[key];
    if (!cfg) continue;
    baseLayers[key] = L.tileLayer(cfg.template, {
      attribution: cfg.credit || "",
      maxNativeZoom: cfg.maxNativeZoom || 18,
      maxZoom: 18,
      noWrap: true,
    });
  }
  let activeBasemap = "grey";
  if (baseLayers.grey) baseLayers.grey.addTo(map);

  const gridLayer = L.layerGroup().addTo(map);
  const subLayer = L.layerGroup().addTo(map);
  const baseCellsLayer = L.layerGroup().addTo(map);
  const selectedCellsLayer = L.layerGroup().addTo(map);
  const tieLineLayer = L.layerGroup().addTo(map);
  const turbineLayer = L.layerGroup().addTo(map);

  document.querySelectorAll("[data-basemap]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const next = btn.dataset.basemap;
      if (!baseLayers[next] || next === activeBasemap) return;
      map.removeLayer(baseLayers[activeBasemap]);
      baseLayers[next].addTo(map);
      activeBasemap = next;
      document.querySelectorAll("[data-basemap]").forEach((b) => b.classList.toggle("active", b.dataset.basemap === next));
    });
  });

  /* ---------------- SVG Chart Helpers ---------------- */
  const NS = "http://www.w3.org/2000/svg";

  function svgEl(tag, attrs, textContent) {
    const el = document.createElementNS(NS, tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        el.setAttribute(k, String(v));
      }
    }
    if (textContent != null) el.textContent = String(textContent);
    return el;
  }

  function niceTicks(minV, maxV, count) {
    let lo = minV;
    let hi = maxV;
    if (!Number.isFinite(lo) || !Number.isFinite(hi)) return [0, 1];
    if (hi <= lo) {
      hi = lo + (Math.abs(lo) > 0 ? Math.abs(lo) * 0.2 : 1);
    }
    const span = hi - lo;
    const rawStep = span / Math.max(2, count - 1);
    const pow10 = Math.pow(10, Math.floor(Math.log10(rawStep)));
    const mult = rawStep / pow10;
    const niceMult = mult <= 1 ? 1 : mult <= 2 ? 2 : mult <= 5 ? 5 : 10;
    const step = niceMult * pow10;
    const start = Math.floor(lo / step) * step;
    const end = Math.ceil(hi / step) * step;
    const ticks = [];
    for (let v = start; v <= end + step * 0.001; v += step) {
      ticks.push(Math.round(v * 1000) / 1000);
    }
    return ticks;
  }

  function formatTick(v) {
    if (Math.abs(v) >= 100) return String(Math.round(v));
    if (Math.abs(v) >= 10) return Number.isInteger(v) ? String(v) : v.toFixed(1);
    return Number.isInteger(v) ? String(v) : v.toFixed(2).replace(/0$/, "");
  }

  function drawCallout(svg, x, y, lines, width, height, pad) {
    const boxW = Math.min(182, Math.max(...lines.map((l) => l.length * 5.7 + 16)));
    const boxH = lines.length * 14 + 10;
    const preferRight = x + 12 + boxW <= width - pad.right;
    const preferUp = y - 12 - boxH >= pad.top;
    const bx = preferRight ? x + 10 : Math.max(pad.left + 4, x - 10 - boxW);
    const by = preferUp ? y - 10 - boxH : Math.min(height - pad.bottom - boxH - 4, y + 10);

    svg.appendChild(svgEl("line", {
      x1: x, y1: y,
      x2: preferRight ? bx : bx + boxW,
      y2: by + boxH / 2,
      stroke: "#ea580c", "stroke-width": 1.2, "stroke-dasharray": "3,2",
    }));
    svg.appendChild(svgEl("rect", {
      x: bx, y: by, width: boxW, height: boxH, rx: 4, ry: 4,
      fill: "rgba(255,255,255,0.96)", stroke: "#94a3b8", "stroke-width": 1,
    }));
    lines.forEach((line, idx) => {
      svg.appendChild(svgEl("text", {
        x: bx + 8, y: by + 14 + idx * 14,
        "font-size": 10.5, "font-weight": idx === 0 ? "700" : "600",
        fill: "#0f172a",
      }, line));
    });
  }

  function drawLineChart(svg, cfg) {
    while (svg.firstChild) svg.removeChild(svg.firstChild);
    const vb = svg.viewBox.baseVal;
    const W = vb && vb.width ? vb.width : 460;
    const H = vb && vb.height ? vb.height : 195;
    const pad = { top: 14, right: 18, bottom: 36, left: 52 };
    const plotW = W - pad.left - pad.right;
    const plotH = H - pad.top - pad.bottom;

    const pts = cfg.points || [];
    if (pts.length === 0) {
      svg.appendChild(svgEl("text", { x: W / 2, y: H / 2, "text-anchor": "middle", fill: "#64748b", "font-size": 12 }, "No data for current filter"));
      return;
    }

    const xs = pts.map((p) => p.x);
    const ys = pts.map((p) => p.y);
    const xTicks = cfg.xTicks || niceTicks(Math.min(...xs), Math.max(...xs), 6);
    const yTicks = niceTicks(cfg.yMin != null ? cfg.yMin : Math.min(...ys) * 0.92, Math.max(...ys) * 1.08, 5);
    const xMin = xTicks[0];
    const xMax = xTicks[xTicks.length - 1];
    const yMin = yTicks[0];
    const yMax = yTicks[yTicks.length - 1];

    const sx = (x) => pad.left + ((x - xMin) / Math.max(1e-9, xMax - xMin)) * plotW;
    const sy = (y) => pad.top + plotH - ((y - yMin) / Math.max(1e-9, yMax - yMin)) * plotH;

    yTicks.forEach((t) => {
      const py = sy(t);
      svg.appendChild(svgEl("line", { x1: pad.left, y1: py, x2: W - pad.right, y2: py, stroke: "#e2e8f0", "stroke-width": 1 }));
      svg.appendChild(svgEl("text", { x: pad.left - 7, y: py + 3.5, "text-anchor": "end", fill: "#475569", "font-size": 10.5 }, formatTick(t)));
    });

    xTicks.forEach((t) => {
      const px = sx(t);
      svg.appendChild(svgEl("line", { x1: px, y1: pad.top, x2: px, y2: H - pad.bottom, stroke: "#f1f5f9", "stroke-width": 1 }));
      const label = cfg.xTickFormatter ? cfg.xTickFormatter(t) : formatTick(t);
      svg.appendChild(svgEl("text", { x: px, y: H - pad.bottom + 14, "text-anchor": "middle", fill: "#475569", "font-size": 10.5 }, label));
    });

    svg.appendChild(svgEl("rect", { x: pad.left, y: pad.top, width: plotW, height: plotH, fill: "none", stroke: "#94a3b8", "stroke-width": 1 }));
    svg.appendChild(svgEl("text", { x: pad.left + plotW / 2, y: H - 5, "text-anchor": "middle", fill: "#1e293b", "font-size": 11, "font-weight": "600" }, cfg.xLabel));
    svg.appendChild(svgEl("text", {
      x: 13, y: pad.top + plotH / 2,
      transform: `rotate(-90 13 ${pad.top + plotH / 2})`,
      "text-anchor": "middle", fill: "#1e293b", "font-size": 11, "font-weight": "600",
    }, cfg.yLabel));

    if (cfg.vMarker != null) {
      const vx = sx(cfg.vMarker);
      svg.appendChild(svgEl("line", { x1: vx, y1: pad.top, x2: vx, y2: H - pad.bottom, stroke: "#ea580c", "stroke-width": 1.2, "stroke-dasharray": "4,3" }));
      svg.appendChild(svgEl("text", { x: Math.min(W - pad.right - 4, vx + 4), y: pad.top + 12, fill: "#c2410c", "font-size": 10, "font-weight": "700" }, cfg.vMarkerLabel || ""));
    }

    if (cfg.connect !== false) {
      const dStr = pts.map((p, i) => `${i === 0 ? "M" : "L"}${sx(p.x).toFixed(1)},${sy(p.y).toFixed(1)}`).join(" ");
      svg.appendChild(svgEl("path", { d: dStr, fill: "none", stroke: "#1d4ed8", "stroke-width": 2.2 }));
    }

    if (cfg.showDots) {
      pts.forEach((p) => {
        svg.appendChild(svgEl("circle", { cx: sx(p.x), cy: sy(p.y), r: 3.6, fill: "#1d4ed8", stroke: "#fff", "stroke-width": 1 }));
      });
    }

    if (cfg.highlight) {
      const hx = sx(cfg.highlight.x);
      const hy = sy(cfg.highlight.y);
      svg.appendChild(svgEl("circle", { cx: hx, cy: hy, r: 5.5, fill: "#ea580c", stroke: "#fff", "stroke-width": 1.5 }));
      if (cfg.calloutLines && cfg.calloutLines.length) {
        drawCallout(svg, hx, hy, cfg.calloutLines, W, H, pad);
      }
    }
  }

  function drawBarChart(svg, items, yLabel) {
    while (svg.firstChild) svg.removeChild(svg.firstChild);
    const vb = svg.viewBox.baseVal;
    const W = vb && vb.width ? vb.width : 460;
    const H = vb && vb.height ? vb.height : 195;
    const pad = { top: 14, right: 14, bottom: 34, left: 50 };
    const plotW = W - pad.left - pad.right;
    const plotH = H - pad.top - pad.bottom;

    if (!items || items.length === 0) return;
    const yTicks = niceTicks(0, Math.max(...items.map((d) => d.value)) * 1.15, 5);
    const yMax = yTicks[yTicks.length - 1];
    const sy = (y) => pad.top + plotH - (y / Math.max(1e-9, yMax)) * plotH;

    yTicks.forEach((t) => {
      const py = sy(t);
      svg.appendChild(svgEl("line", { x1: pad.left, y1: py, x2: W - pad.right, y2: py, stroke: "#e2e8f0", "stroke-width": 1 }));
      svg.appendChild(svgEl("text", { x: pad.left - 6, y: py + 3.5, "text-anchor": "end", fill: "#475569", "font-size": 10.5 }, formatTick(t)));
    });
    svg.appendChild(svgEl("rect", { x: pad.left, y: pad.top, width: plotW, height: plotH, fill: "none", stroke: "#94a3b8", "stroke-width": 1 }));
    svg.appendChild(svgEl("text", {
      x: 13, y: pad.top + plotH / 2,
      transform: `rotate(-90 13 ${pad.top + plotH / 2})`,
      "text-anchor": "middle", fill: "#1e293b", "font-size": 11, "font-weight": "600",
    }, yLabel));

    const slotW = plotW / items.length;
    const barW = Math.max(8, slotW * 0.65);
    items.forEach((item, idx) => {
      const bx = pad.left + idx * slotW + (slotW - barW) / 2;
      const by = sy(item.value);
      const bh = Math.max(1, pad.top + plotH - by);
      svg.appendChild(svgEl("rect", { x: bx, y: by, width: barW, height: bh, rx: 2, fill: "#2563eb" }));
      svg.appendChild(svgEl("text", { x: bx + barW / 2, y: H - pad.bottom + 14, "text-anchor": "middle", fill: "#475569", "font-size": 10 }, item.label));
    });
  }

  /* ---------------- Form & Controls ---------------- */
  function populateZoneDropdown() {
    const groupsOrder = [
      "SW Ontario|No-550m Sensitivity|wind",
      "SW Ontario|Strict 550m|wind",
      "Central Shield|No-550m Sensitivity|wind",
      "Central Shield|Strict 550m|wind",
      "SW Ontario|Baseline|solar",
      "Central Shield|Baseline|solar",
    ];
    const groupLabels = {
      "SW Ontario|No-550m Sensitivity|wind": "SW Ontario — Wind (No-550 m Sensitivity)",
      "SW Ontario|Strict 550m|wind": "SW Ontario — Wind (Strict 550 m)",
      "Central Shield|No-550m Sensitivity|wind": "Central Shield — Wind (No-550 m Sensitivity)",
      "Central Shield|Strict 550m|wind": "Central Shield — Wind (Strict 550 m)",
      "SW Ontario|Baseline|solar": "SW Ontario — Solar (Baseline)",
      "Central Shield|Baseline|solar": "Central Shield — Solar (Baseline)",
    };

    const grouped = new Map();
    for (const key of groupsOrder) grouped.set(key, []);
    for (const z of ZONES) {
      const k = `${z.region_label}|${z.scenario}|${z.technology}`;
      if (!grouped.has(k)) grouped.set(k, []);
      grouped.get(k).push(z);
    }

    els.zoneSelect.innerHTML = "";
    for (const [k, list] of grouped.entries()) {
      if (list.length === 0) continue;
      const og = document.createElement("optgroup");
      og.label = groupLabels[k] || k;
      for (const z of list) {
        const opt = document.createElement("option");
        opt.value = z.id;
        opt.textContent = z.name;
        og.appendChild(opt);
      }
      els.zoneSelect.appendChild(og);
    }

    if (DEFAULT_ZONE_ID && ZONE_BY_ID.has(DEFAULT_ZONE_ID)) {
      els.zoneSelect.value = DEFAULT_ZONE_ID;
    }
  }

  function selectedTechnology() {
    const checked = document.querySelector('input[name="tech"]:checked');
    return checked ? checked.value : "wind";
  }

  function setTechnologyRadio(tech) {
    document.querySelectorAll('input[name="tech"]').forEach((r) => {
      r.checked = r.value === tech;
    });
    els.windControls.hidden = tech !== "wind";
    els.solarControls.hidden = tech !== "solar";
  }

  function readParams(tech) {
    const base = {
      max_grid_distance_km: Number(els.maxGridDist.value) || 20,
      objective: els.objective.value || "min_lcoe",
    };
    if (tech === "wind") {
      return Object.assign(base, {
        turbine_rating_mw: Number(els.windRating.value) || 5.0,
        rotor_diameter_m: Number(els.windDiameter.value) || 160.0,
        hub_height_m: Number(els.windHub.value) || 120.0,
        spacing_d: Number(els.windSpacing.value) || 7.0,
      });
    }
    return Object.assign(base, {
      tracking: els.solarTracking.value || "single_axis",
      gcr: Number(els.solarGcr.value) || 0.40,
      dc_ac_ratio: Number(els.solarDcAc.value) || 1.30,
      max_capacity_mw: Number(els.solarCap.value) || 250.0,
    });
  }

  /* ---------------- Rendering ---------------- */
  function renderZoneFacts(zone) {
    const resLine = zone.technology === "wind"
      ? `<span>Mean 100 m wind</span><span>${zone.mean_wind_mps.toFixed(2)} m/s</span>`
      : `<span>Mean solar GHI</span><span>${zone.mean_ghi.toFixed(2)} kWh/m²/d</span>`;
    const subName = zone.nearest_substation ? zone.nearest_substation[2] : "Unmapped";
    els.zoneFacts.innerHTML = `
      <div class="zone-facts-title">Selected Zone Summary</div>
      <div class="zone-facts-row"><span>Screened area</span><span>${zone.area_km2.toFixed(2)} km² (${zone.cell_count} cells)</span></div>
      ${resLine}
      <div class="zone-facts-row"><span>Mean slope</span><span>${zone.mean_slope_deg.toFixed(2)}°</span></div>
      <div class="zone-facts-row"><span>Mean grid distance</span><span>${zone.mean_grid_site_km.toFixed(1)} km</span></div>
      <div class="zone-facts-row"><span>Region</span><span>${zone.counties.slice(0, 2).join(", ")}${zone.counties.length > 2 ? " +" + (zone.counties.length - 2) : ""}</span></div>
      <div class="zone-facts-row"><span>Nearest substation</span><span>${subName.slice(0, 28)}</span></div>
    `;
  }

  function renderMap(zone, result, shouldFit) {
    gridLayer.clearLayers();
    subLayer.clearLayers();
    baseCellsLayer.clearLayers();
    selectedCellsLayer.clearLayers();
    tieLineLayer.clearLayers();
    turbineLayer.clearLayers();

    els.mapTitle.textContent = `${zone.name} — Screened Layout & Grid Context`;
    els.legendTurbines.style.display = zone.technology === "wind" ? "flex" : "none";

    const regGrid = (DATA.grid && DATA.grid[zone.region]) || { lines: [], substations: [] };
    for (const line of regGrid.lines) {
      for (const seg of line.segs) {
        const latLngs = seg.map((pt) => [pt[1], pt[0]]);
        L.polyline(latLngs, { color: "#7e22ce", weight: 2.0, opacity: 0.78 })
          .bindTooltip(`${line.name} (${line.band})`)
          .addTo(gridLayer);
      }
    }

    for (const sub of regGrid.substations) {
      const icon = L.divIcon({
        className: "",
        html: '<div style="width:9px;height:9px;background:#6b21a8;border:1.5px solid #ffffff;box-shadow:0 0 2px rgba(0,0,0,0.4);"></div>',
        iconSize: [9, 9],
        iconAnchor: [4.5, 4.5],
      });
      L.marker([sub[1], sub[0]], { icon })
        .bindTooltip(`${sub[2]} (${sub[3]})`)
        .addTo(subLayer);
    }

    const selSet = new Set(result.selected ? result.selected.selected_cell_indices : []);
    let sumLat = 0.0;
    let sumLon = 0.0;
    let sumWeight = 0.0;

    zone.cells.forEach((cell, idx) => {
      const isSelected = selSet.has(idx);
      const latLngRings = cell.rings.map((ring) => ring.map((pt) => [pt[1], pt[0]]));
      const poly = L.polygon(latLngRings, isSelected
        ? { color: "#14532d", weight: 2.0, fillColor: "#84cc16", fillOpacity: 0.72 }
        : { color: "#65a30d", weight: 1.0, fillColor: "#d9f99d", fillOpacity: 0.42 }
      );
      poly.bindPopup(
        `<strong>${cell.cell_id}</strong><br>` +
        `Municipality: ${cell.muni}<br>` +
        `Area: ${cell.area_km2.toFixed(3)} km²<br>` +
        `Wind: ${cell.wind_mps.toFixed(2)} m/s · Solar GHI: ${cell.ghi.toFixed(2)}<br>` +
        `Slope: ${cell.slope_deg.toFixed(2)}° · Nearest substation: ${cell.grid_site_km.toFixed(2)} km`
      );
      if (isSelected) {
        poly.addTo(selectedCellsLayer);
        sumLat += cell.lat * cell.area_km2;
        sumLon += cell.lon * cell.area_km2;
        sumWeight += cell.area_km2;
      } else {
        poly.addTo(baseCellsLayer);
      }
    });

    if (result.selected && zone.technology === "wind" && result.selected.turbines) {
      result.selected.turbines.forEach((t, idx) => {
        const cell = zone.cells[t.cell_idx];
        L.circleMarker([t.lat, t.lon], {
          radius: 4.5,
          color: "#ffffff",
          weight: 1.3,
          fillColor: "#0f172a",
          fillOpacity: 1.0,
        })
          .bindTooltip(`T${idx + 1} (${result.params.turbine_rating_mw} MW) · ${cell.wind_mps.toFixed(2)} m/s · ${cell.grid_site_km.toFixed(1)} km to sub`)
          .addTo(turbineLayer);
      });
    }

    if (sumWeight > 0 && zone.nearest_substation) {
      const cLat = sumLat / sumWeight;
      const cLon = sumLon / sumWeight;
      const sub = zone.nearest_substation;
      L.polyline([[cLat, cLon], [sub[1], sub[0]]], {
        color: "#9333ea",
        weight: 2.4,
        dashArray: "6 5",
        opacity: 0.9,
      })
        .bindTooltip(`Indicative tie-in to ${sub[2]} (~${result.selected.grid_distance_km.toFixed(1)} km avg)`)
        .addTo(tieLineLayer);
    }

    if (shouldFit && zone.bounds) {
      map.fitBounds(zone.bounds, { padding: [22, 22], maxZoom: 13 });
    }
  }

  function renderDashboard(zone, result, shouldFit) {
    renderZoneFacts(zone);
    renderMap(zone, result, shouldFit);

    if (result.status !== "ok" || !result.selected) {
      els.statusBanner.hidden = false;
      els.statusBanner.textContent = result.message || "No feasible layout found for current constraints.";
      els.kpiMw.textContent = "0 MW";
      els.kpiMwSub.textContent = "No eligible area";
      els.kpiGwh.textContent = "0 GWh/yr";
      els.kpiGwhSub.textContent = "Relax grid distance limit";
      els.kpiCf.textContent = "—";
      els.kpiCfSub.textContent = "—";
      els.kpiLoss.textContent = "—";
      els.kpiLossSub.textContent = "—";
      els.kpiGrid.textContent = "—";
      els.kpiGridSub.textContent = "—";
      els.kpiLcoe.textContent = "—";
      els.kpiLcoeSub.textContent = "—";
      els.lcoeSplit.innerHTML = "";
      drawLineChart(els.chart2, { points: [], xLabel: "", yLabel: "" });
      drawLineChart(els.chart3, { points: [], xLabel: "", yLabel: "" });
      drawLineChart(els.chart4, { points: [], xLabel: "", yLabel: "" });
      return;
    }

    els.statusBanner.hidden = true;
    const sel = result.selected;
    const isWind = result.technology === "wind";

    els.kpiMw.textContent = `${sel.installed_mw.toFixed(0)} MW`;
    els.kpiMwSub.textContent = isWind
      ? `${sel.n_turbines} × ${result.params.turbine_rating_mw} MW turbines (max ${result.max_placed_turbines})`
      : `${sel.used_area_km2.toFixed(2)} km² solar array`;
    els.kpiGwh.textContent = `${sel.net_gwh.toFixed(1)} GWh/yr`;
    els.kpiGwhSub.textContent = `Gross: ${sel.gross_gwh.toFixed(1)} GWh/yr`;
    els.kpiCf.textContent = `${sel.net_cf_pct.toFixed(1)} %`;
    els.kpiCfSub.textContent = `Gross CF: ${sel.gross_cf_pct.toFixed(1)} %`;

    const primaryLoss = isWind ? sel.wake_loss_pct : sel.shading_loss_pct;
    const netRatio = sel.gross_gwh > 0 ? (1.0 - sel.net_gwh / sel.gross_gwh) * 100.0 : 0.0;
    els.kpiLossLabel.textContent = isWind ? "Wake Loss" : "Row Shading Loss";
    els.kpiLoss.textContent = `${primaryLoss.toFixed(1)} %`;
    els.kpiLossSub.textContent = `All losses + curt: ${netRatio.toFixed(1)} %`;

    els.kpiGrid.textContent = `${sel.grid_distance_km.toFixed(1)} km`;
    els.kpiGridSub.textContent = `${sel.voltage_kv} · $${sel.tx_capex_mcad.toFixed(1)}M tx`;
    els.kpiLcoe.textContent = `${sel.lcoe_cad_mwh.toFixed(1)} $/MWh`;
    els.kpiLcoeSub.textContent = `${sel.mwh_per_1k.toFixed(2)} MWh / $1,000 CAD`;

    /* Chart 1 */
    if (isWind) {
      els.chart1Title.textContent = `Turbine Power Curve (${result.params.turbine_rating_mw} MW, D = ${result.params.rotor_diameter_m} m)`;
      els.chart1Meta.textContent = `Hub: ${result.params.hub_height_m} m · Rated: ${result.v_rated_mps.toFixed(1)} m/s`;
      drawLineChart(els.chart1, {
        points: result.power_curve.map((p) => ({ x: p.v, y: p.p })),
        xTicks: [0, 5, 10, 15, 20, 25],
        yMin: 0,
        xLabel: "Wind speed (m/s)",
        yLabel: "Power (MW)",
        vMarker: result.v_rated_mps,
        vMarkerLabel: `V_rated ${result.v_rated_mps.toFixed(1)} m/s`,
      });
    } else {
      els.chart1Title.textContent = `Monthly Net Solar Generation (${result.params.tracking === "single_axis" ? "Single-Axis" : "Fixed-Tilt"})`;
      els.chart1Meta.textContent = `DC/AC: ${Number(result.params.dc_ac_ratio).toFixed(2)} · Clipping: ${sel.clipping_loss_pct.toFixed(1)}%`;
      drawBarChart(
        els.chart1,
        result.monthly_profile.map((m) => ({ label: m.month, value: m.gwh })),
        "Net energy (GWh/mo)"
      );
    }

    /* Chart 2 */
    if (isWind) {
      els.chart2Title.textContent = "Wake Loss vs. Turbine Spacing";
      els.chart2Meta.textContent = `Selected: ${result.params.spacing_d}D (${(result.params.spacing_d * result.params.rotor_diameter_m).toFixed(0)} m)`;
      drawLineChart(els.chart2, {
        points: result.wake_curve.map((p) => ({ x: p.d, y: p.loss_pct })),
        xTicks: [3, 4, 5, 6, 7, 8, 9, 10],
        xTickFormatter: (v) => `${v}D`,
        yMin: 0,
        showDots: true,
        xLabel: "Spacing (turbine diameters)",
        yLabel: "Power loss (%)",
        highlight: { x: Number(result.params.spacing_d), y: sel.wake_loss_pct },
        calloutLines: [
          `Selected spacing: ${result.params.spacing_d}D`,
          `Wake loss: ${sel.wake_loss_pct.toFixed(1)}%`,
        ],
      });
    } else {
      els.chart2Title.textContent = "Row Shading Loss vs. Ground Coverage Ratio";
      els.chart2Meta.textContent = `Selected GCR: ${Number(result.params.gcr).toFixed(2)}`;
      drawLineChart(els.chart2, {
        points: result.shading_curve.map((p) => ({ x: p.gcr, y: p.loss_pct })),
        xTicks: [0.25, 0.30, 0.35, 0.40, 0.45, 0.50, 0.55, 0.60],
        yMin: 0,
        showDots: true,
        xLabel: "Ground Coverage Ratio (GCR)",
        yLabel: "Shading loss (%)",
        highlight: { x: Number(result.params.gcr), y: sel.shading_loss_pct },
        calloutLines: [
          `Selected GCR: ${Number(result.params.gcr).toFixed(2)}`,
          `Shading loss: ${sel.shading_loss_pct.toFixed(1)}%`,
        ],
      });
    }

    /* Chart 3 */
    els.chart3Meta.textContent = `Tier: ${sel.voltage_kv} · CapEx: $${sel.tx_capex_mcad.toFixed(1)}M`;
    drawLineChart(els.chart3, {
      points: result.tx_curve.map((p) => ({ x: p.km, y: p.mcad_per_mw })),
      xTicks: [2, 6, 10, 14, 18, 22, 26, 30],
      yMin: 0,
      showDots: true,
      xLabel: "Grid distance (km)",
      yLabel: "Connection cost (M$/MW)",
      highlight: { x: Math.min(30, sel.grid_distance_km), y: sel.tx_mcad_per_mw },
      calloutLines: [
        `Grid distance: ${sel.grid_distance_km.toFixed(1)} km`,
        `Cost: ${sel.tx_mcad_per_mw.toFixed(2)} M$/MW`,
      ],
    });

    /* Chart 4 */
    els.chart4Meta.textContent = `${result.candidates.length} candidate build-outs evaluated`;
    drawLineChart(els.chart4, {
      points: result.candidates.map((c) => ({ x: c.net_gwh, y: c.lcoe_cad_mwh })),
      connect: true,
      showDots: true,
      xLabel: "Net annual energy (GWh/year)",
      yLabel: "Screening LCOE (CAD/MWh)",
      highlight: { x: sel.net_gwh, y: sel.lcoe_cad_mwh },
      calloutLines: [
        `Selected (${sel.installed_mw.toFixed(0)} MW)`,
        `${sel.net_gwh.toFixed(1)} GWh/yr`,
        `LCOE: ${sel.lcoe_cad_mwh.toFixed(1)} CAD/MWh`,
      ],
    });

    /* LCOE Split Bar */
    const totalC = Math.max(0.01, sel.gen_capex_cad_mwh + sel.tx_capex_cad_mwh + sel.opex_cad_mwh);
    const pctGen = (sel.gen_capex_cad_mwh / totalC) * 100;
    const pctTx = (sel.tx_capex_cad_mwh / totalC) * 100;
    const pctOpex = (sel.opex_cad_mwh / totalC) * 100;
    els.lcoeSplit.innerHTML = `
      <div class="split-bar" title="LCOE cost component breakdown">
        <div style="width:${pctGen.toFixed(1)}%;background:#2563eb"></div>
        <div style="width:${pctTx.toFixed(1)}%;background:#7e22ce"></div>
        <div style="width:${pctOpex.toFixed(1)}%;background:#0f766e"></div>
      </div>
      <div class="split-legend">
        <span class="split-chip"><span class="split-dot" style="background:#2563eb"></span>Gen CapEx: <strong>$${sel.gen_capex_cad_mwh.toFixed(1)}/MWh</strong> (${pctGen.toFixed(0)}%)</span>
        <span class="split-chip"><span class="split-dot" style="background:#7e22ce"></span>Grid &amp; Tx: <strong>$${sel.tx_capex_cad_mwh.toFixed(1)}/MWh</strong> (${pctTx.toFixed(0)}%)</span>
        <span class="split-chip"><span class="split-dot" style="background:#0f766e"></span>Fixed O&amp;M: <strong>$${sel.opex_cad_mwh.toFixed(1)}/MWh</strong> (${pctOpex.toFixed(0)}%)</span>
      </div>
    `;
  }

  function runCurrentOptimization(forceFit) {
    const zone = ZONE_BY_ID.get(els.zoneSelect.value) || ZONES[0];
    if (!zone) return;
    if (selectedTechnology() !== zone.technology) {
      setTechnologyRadio(zone.technology);
    }
    const params = readParams(zone.technology);
    const result = zone.technology === "wind"
      ? API.optimizeWindZone(zone, params, COSTS)
      : API.optimizeSolarZone(zone, params, COSTS);
    const shouldFit = Boolean(forceFit || zone.id !== lastZoneId);
    lastZoneId = zone.id;
    renderDashboard(zone, result, shouldFit);
    return result;
  }

  /* ---------------- Modals & Exports ---------------- */
  function renderCompareTable() {
    const filtered = allZonesSummary.filter((r) => compareFilter === "all" || r.technology === compareFilter);
    filtered.sort((a, b) => {
      const av = a[compareSortKey];
      const bv = b[compareSortKey];
      const cmp = typeof av === "string" ? av.localeCompare(bv) : av - bv;
      return compareSortAsc ? cmp : -cmp;
    });

    els.compareTbody.innerHTML = "";
    for (const row of filtered) {
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td>${row.zone_name}</td>
        <td>${row.technology}</td>
        <td class="num">${row.area_km2.toFixed(2)}</td>
        <td class="num">${row.installed_mw.toFixed(1)}</td>
        <td class="num">${row.net_gwh.toFixed(1)}</td>
        <td class="num">${row.net_cf_pct.toFixed(1)}%</td>
        <td class="num">${row.grid_distance_km.toFixed(1)}</td>
        <td class="num"><strong>${row.lcoe_cad_mwh.toFixed(1)}</strong></td>
        <td class="num">${row.mwh_per_1k.toFixed(2)}</td>
      `;
      tr.addEventListener("click", () => {
        els.zoneSelect.value = row.zone_id;
        setTechnologyRadio(row.technology.toLowerCase());
        els.compareModal.hidden = true;
        runCurrentOptimization(true);
      });
      els.compareTbody.appendChild(tr);
    }
  }

  function renderCostAssumptions() {
    const f = COSTS.financial;
    const w = COSTS.wind;
    const s = COSTS.solar;
    const tiers = COSTS.transmission.tiers;
    els.costsBody.innerHTML = `
      <div class="cost-grid">
        <div class="cost-box">
          <h3>Financial &amp; Reference Basis</h3>
          <div class="cost-row"><span>Currency</span><span>${COSTS.meta.currency}</span></div>
          <div class="cost-row"><span>Real discount rate</span><span>${(f.discount_rate * 100).toFixed(1)}%</span></div>
          <div class="cost-row"><span>Wind project life</span><span>${f.wind_life_years} years</span></div>
          <div class="cost-row"><span>Solar project life</span><span>${f.solar_life_years} years</span></div>
          <div class="cost-row"><span>Sources</span><span>NREL ATB · IESO · AEMO</span></div>
        </div>
        <div class="cost-box">
          <h3>Onshore Wind Benchmarks</h3>
          <div class="cost-row"><span>Base CapEx</span><span>$${w.capex_cad_per_kw} / kW</span></div>
          <div class="cost-row"><span>Fixed O&amp;M</span><span>$${w.fixed_opex_cad_per_kw_yr} / kW-yr</span></div>
          <div class="cost-row"><span>Wind shear α / Weibull k</span><span>${w.shear_alpha} / ${w.weibull_k}</span></div>
          <div class="cost-row"><span>Base wake loss (7D)</span><span>${(w.wake_base_at_7d * 100).toFixed(1)}%</span></div>
          <div class="cost-row"><span>Availability / Electrical loss</span><span>${(w.availability_loss * 100).toFixed(1)}% / ${(w.electrical_loss * 100).toFixed(1)}%</span></div>
        </div>
        <div class="cost-box">
          <h3>Utility Solar Benchmarks</h3>
          <div class="cost-row"><span>Tracker CapEx (AC)</span><span>$${s.capex_cad_per_kw_ac_tracker} / kW</span></div>
          <div class="cost-row"><span>Fixed-Tilt CapEx (AC)</span><span>$${s.capex_cad_per_kw_ac_fixed} / kW</span></div>
          <div class="cost-row"><span>Fixed O&amp;M</span><span>$${s.fixed_opex_cad_per_kw_yr} / kW-yr</span></div>
          <div class="cost-row"><span>Performance ratio / Tracker gain</span><span>${s.performance_ratio_base} / +${(s.tracker_yield_gain * 100).toFixed(0)}%</span></div>
          <div class="cost-row"><span>Density at GCR 0.40</span><span>${s.mw_ac_per_km2_at_gcr_0p40} MW/km²</span></div>
        </div>
        <div class="cost-box">
          <h3>Grid Connection &amp; Spur Tiers</h3>
          ${tiers.map((t) => `
            <div class="cost-row">
              <span>${t.voltage_kv} (≤ ${t.max_mw > 9000 ? "500+" : t.max_mw} MW)</span>
              <span>$${t.substation_mcad}M sub + $${t.line_mcad_per_km}M/km</span>
            </div>
          `).join("")}
          <div class="cost-row"><span>Line loss per km</span><span>${(COSTS.transmission.distance_loss_per_km * 100).toFixed(3)}% / km</span></div>
        </div>
      </div>
      <p style="margin:12px 0 0;color:#475569;font-size:12px;"><strong>Note:</strong> ${COSTS.meta.disclaimer} All cost assumptions come from <code>data/optimizer/cost_assumptions.json</code>.</p>
    `;
  }

  /* ---------------- Event Wiring ---------------- */
  els.zoneSelect.addEventListener("change", () => {
    const z = ZONE_BY_ID.get(els.zoneSelect.value);
    if (z) setTechnologyRadio(z.technology);
    runCurrentOptimization(true);
  });

  document.querySelectorAll('input[name="tech"]').forEach((radio) => {
    radio.addEventListener("change", () => {
      const targetTech = selectedTechnology();
      setTechnologyRadio(targetTech);
      const curr = ZONE_BY_ID.get(els.zoneSelect.value);
      if (!curr || curr.technology !== targetTech) {
        const sameRegion = ZONES.find((z) => z.technology === targetTech && curr && z.region === curr.region);
        const fallback = sameRegion || ZONES.find((z) => z.technology === targetTech);
        if (fallback) els.zoneSelect.value = fallback.id;
      }
      runCurrentOptimization(true);
    });
  });

  document.querySelectorAll("[data-step-target]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const input = document.getElementById(btn.dataset.stepTarget);
      if (!input) return;
      const step = Number(btn.dataset.step);
      const min = input.min !== "" ? Number(input.min) : -Infinity;
      const max = input.max !== "" ? Number(input.max) : Infinity;
      const next = Math.min(max, Math.max(min, Math.round((Number(input.value) + step) * 1000) / 1000));
      input.value = String(next);
      runCurrentOptimization(false);
    });
  });

  [
    els.windRating, els.windDiameter, els.windHub, els.windSpacing,
    els.solarTracking, els.solarGcr, els.solarDcAc, els.solarCap,
    els.maxGridDist, els.objective,
  ].forEach((input) => {
    input.addEventListener("change", () => runCurrentOptimization(false));
  });

  els.btnRun.addEventListener("click", () => runCurrentOptimization(false));

  document.getElementById("btn-compare").addEventListener("click", () => {
    renderCompareTable();
    els.compareModal.hidden = false;
  });

  document.getElementById("btn-costs").addEventListener("click", () => {
    renderCostAssumptions();
    els.costsModal.hidden = false;
  });

  document.getElementById("btn-export-csv").addEventListener("click", () => {
    const csv = API.summaryToCsv(allZonesSummary);
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "Ontario_REZ_Optimizer_Summary.csv";
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  });

  document.getElementById("btn-print").addEventListener("click", () => window.print());

  document.querySelectorAll("[data-close-modal]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const m = document.getElementById(btn.dataset.closeModal);
      if (m) m.hidden = true;
    });
  });

  [els.compareModal, els.costsModal].forEach((backdrop) => {
    backdrop.addEventListener("click", (e) => {
      if (e.target === backdrop) backdrop.hidden = true;
    });
  });

  document.querySelectorAll("[data-filter-tech]").forEach((btn) => {
    btn.addEventListener("click", () => {
      compareFilter = btn.dataset.filterTech;
      document.querySelectorAll("[data-filter-tech]").forEach((b) => b.classList.toggle("active", b.dataset.filterTech === compareFilter));
      renderCompareTable();
    });
  });

  document.querySelectorAll("#compare-table th[data-sort]").forEach((th) => {
    th.addEventListener("click", () => {
      const key = th.dataset.sort;
      if (compareSortKey === key) {
        compareSortAsc = !compareSortAsc;
      } else {
        compareSortKey = key;
        compareSortAsc = key === "zone_name" || key === "technology" || key === "lcoe_cad_mwh" || key === "grid_distance_km";
      }
      renderCompareTable();
    });
  });

  /* ---------------- Boot ---------------- */
  populateZoneDropdown();
  runCurrentOptimization(true);
})();
