(function (rootScope) {
  "use strict";

  const GAMMA_1_5 = Math.sqrt(Math.PI) / 2.0;
  const SWEEP_FRACTIONS = [0.20, 0.35, 0.50, 0.65, 0.80, 1.00];
  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

  function clamp(val, lo, hi) {
    return val < lo ? lo : val > hi ? hi : val;
  }

  function roundN(val, decimals) {
    const scale = Math.pow(10, decimals);
    return Math.round((val + Number.EPSILON) * scale) / scale;
  }

  function crf(discountRate, years) {
    if (discountRate <= 0) return 1.0 / years;
    const factor = Math.pow(1.0 + discountRate, years);
    return (discountRate * factor) / (factor - 1.0);
  }

  function txTier(capacityMw, costs) {
    const tiers = costs.transmission.tiers;
    for (let i = 0; i < tiers.length; i++) {
      if (capacityMw <= Number(tiers[i].max_mw)) return tiers[i];
    }
    return tiers[tiers.length - 1];
  }

  function connectionCostMcad(capacityMw, distanceKm, costs) {
    const tier = txTier(capacityMw, costs);
    const totalMcad = Number(tier.substation_mcad) + Number(tier.line_mcad_per_km) * Math.max(0.0, distanceKm);
    const perMw = capacityMw > 0 ? totalMcad / capacityMw : 0.0;
    return { totalMcad, perMw, voltageKv: String(tier.voltage_kv) };
  }

  function turbinePowerCurve(ratingMw, rotorDiameterM, costs) {
    const w = costs.wind;
    const rho = Number(w.air_density_kg_m3);
    const cp = Number(w.cp_max);
    const vIn = Number(w.cut_in_mps);
    const vOut = Number(w.cut_out_mps);
    const sweptArea = Math.PI * Math.pow(rotorDiameterM / 2.0, 2);
    const vRatedRaw = Math.pow((ratingMw * 1e6) / (0.5 * rho * sweptArea * cp), 1.0 / 3.0);
    const vRated = clamp(vRatedRaw, 10.0, 13.5);

    function powerAt(v) {
      if (v < vIn || v >= vOut) return 0.0;
      if (v >= vRated) return ratingMw;
      return ratingMw * ((Math.pow(v, 3) - Math.pow(vIn, 3)) / (Math.pow(vRated, 3) - Math.pow(vIn, 3)));
    }

    const points = [];
    for (let i = 0; i < 53; i++) {
      const v = i * 0.5;
      points.push({ v, p: roundN(powerAt(v), 4) });
    }
    return { vRated: roundN(vRated, 3), points };
  }

  function windGrossCf(v100Mps, hubHeightM, ratingMw, rotorDiameterM, costs) {
    const w = costs.wind;
    const vHub = v100Mps * Math.pow(hubHeightM / Number(w.hub_height_ref_m), Number(w.shear_alpha));
    if (vHub <= 0.0) return 0.0;
    const rho = Number(w.air_density_kg_m3);
    const cp = Number(w.cp_max);
    const vIn = Number(w.cut_in_mps);
    const vOut = Number(w.cut_out_mps);
    const sweptArea = Math.PI * Math.pow(rotorDiameterM / 2.0, 2);
    const vRated = clamp(Math.pow((ratingMw * 1e6) / (0.5 * rho * sweptArea * cp), 1.0 / 3.0), 10.0, 13.5);
    const k = Number(w.weibull_k);
    const c = vHub / GAMMA_1_5;

    const dv = 0.25;
    let grossMw = 0.0;
    for (let i = 0; i < 120; i++) {
      const v0 = i * dv;
      const v1 = (i + 1) * dv;
      const vMid = 0.5 * (v0 + v1);
      if (vMid < vIn || vMid >= vOut) continue;
      const p = vMid >= vRated ? ratingMw : ratingMw * ((Math.pow(vMid, 3) - Math.pow(vIn, 3)) / (Math.pow(vRated, 3) - Math.pow(vIn, 3)));
      const prob = Math.exp(-Math.pow(v0 / c, k)) - Math.exp(-Math.pow(v1 / c, k));
      grossMw += prob * p;
    }
    return clamp(grossMw / ratingMw, 0.0, 0.99);
  }

  function wakeLossFraction(spacingD, nTurbines, costs) {
    if (nTurbines <= 1) return 0.0;
    const w = costs.wind;
    const raw =
      Number(w.wake_base_at_7d) *
      Math.pow(7.0 / Math.max(2.5, spacingD), Number(w.wake_exponent)) *
      (1.0 - 0.35 * Math.exp(-(nTurbines - 2) / 5.0));
    return clamp(raw, 0.015, 0.30);
  }

  function solarShadingLoss(gcr, tracking) {
    const base = 0.01 + 0.24 * Math.pow(Math.max(0.0, gcr - 0.25), 1.65);
    return clamp(base * (tracking === "single_axis" ? 1.15 : 1.0), 0.005, 0.25);
  }

  function solarClippingLoss(dcAcRatio) {
    return clamp(0.065 * Math.pow(Math.max(0.0, dcAcRatio - 1.15), 1.7), 0.0, 0.15);
  }

  function solarDensityMwPerKm2(gcr, costs) {
    return Number(costs.solar.mw_ac_per_km2_at_gcr_0p40) * (gcr / 0.40);
  }

  function solarGrossCf(ghiKwhM2Day, tracking, dcAcRatio, costs) {
    const s = costs.solar;
    const gain = tracking === "single_axis" ? 1.0 + Number(s.tracker_yield_gain) : 1.0;
    const poaFactor = Number(s.poa_tilt_factor != null ? s.poa_tilt_factor : 1.22);
    const cfAc =
      (ghiKwhM2Day / 24.0) *
      poaFactor *
      Number(s.performance_ratio_base) *
      gain *
      Math.pow(dcAcRatio / Number(s.dc_ac_ref), 0.55);
    return clamp(cfAc, 0.0, 0.45);
  }

  function windSiteScore(cell) {
    return cell.wind_mps * 2.0 - 0.05 * cell.grid_site_km - 0.10 * cell.slope_deg;
  }

  function solarSiteScore(cell) {
    return cell.ghi * 10.0 - 0.05 * cell.grid_site_km - 0.10 * cell.slope_deg;
  }

  function placeTurbines(zone, spacingM, maxGridDistanceKm) {
    const cells = zone.cells;
    const eligible = new Map();
    for (let i = 0; i < cells.length; i++) {
      if (cells[i].grid_site_km <= maxGridDistanceKm) {
        eligible.set(i, windSiteScore(cells[i]));
      }
    }
    if (eligible.size === 0) return [];

    const candidates = zone.wind_points.filter((pt) => eligible.has(pt[4]));
    candidates.sort((a, b) => {
      const sa = eligible.get(a[4]);
      const sb = eligible.get(b[4]);
      if (sa !== sb) return sb - sa;
      if (a[2] !== b[2]) return a[2] - b[2];
      return a[3] - b[3];
    });

    const placed = [];
    const minSq = spacingM * spacingM;
    for (let i = 0; i < candidates.length; i++) {
      const pt = candidates[i];
      const eM = pt[2];
      const nM = pt[3];
      let ok = true;
      for (let j = 0; j < placed.length; j++) {
        const dx = eM - placed[j].e_m;
        const dy = nM - placed[j].n_m;
        if (dx * dx + dy * dy < minSq) {
          ok = false;
          break;
        }
      }
      if (ok) {
        placed.push({
          lon: pt[0],
          lat: pt[1],
          e_m: eM,
          n_m: nM,
          cell_idx: pt[4],
        });
      }
    }
    return placed;
  }

  function evaluateWindCandidate(turbines, zone, params, costs) {
    const w = costs.wind;
    const fin = costs.financial;
    const cells = zone.cells;
    const n = turbines.length;
    const ratingMw = Number(params.turbine_rating_mw);
    const rotorD = Number(params.rotor_diameter_m);
    const hubH = Number(params.hub_height_m);
    const spacingD = Number(params.spacing_d);

    const installedMw = n * ratingMw;
    let sumV100 = 0.0;
    let sumSlope = 0.0;
    let sumGrid = 0.0;
    let sumGrossCf = 0.0;
    const selectedSet = new Set();

    for (let i = 0; i < n; i++) {
      const cell = cells[turbines[i].cell_idx];
      sumV100 += cell.wind_mps;
      sumSlope += cell.slope_deg;
      sumGrid += cell.grid_site_km;
      sumGrossCf += windGrossCf(cell.wind_mps, hubH, ratingMw, rotorD, costs);
      selectedSet.add(turbines[i].cell_idx);
    }

    const meanV100 = sumV100 / n;
    const meanSlope = sumSlope / n;
    const meanGridKm = sumGrid / n;
    const grossCf = sumGrossCf / n;
    const grossGwh = installedMw * 8.76 * grossCf;

    const wakeLoss = wakeLossFraction(spacingD, n, costs);
    const availLoss = Number(w.availability_loss);
    const elecLoss = Number(w.electrical_loss);
    const distLoss = Math.min(0.08, meanGridKm * Number(costs.transmission.distance_loss_per_km));
    const curtLoss = Math.min(0.15, Number(w.curtailment_base) + Number(w.curtailment_per_100mw) * (installedMw / 100.0));

    const netFactor = (1.0 - wakeLoss) * (1.0 - availLoss) * (1.0 - elecLoss) * (1.0 - distLoss) * (1.0 - curtLoss);
    const netGwh = grossGwh * netFactor;
    const netCf = grossCf * netFactor;

    const baseKw =
      Number(w.capex_cad_per_kw) +
      Number(w.internal_collector_base_cad_per_kw) +
      (spacingD - 7.0) * Number(w.internal_collector_spacing_adder_per_d) +
      Math.max(0.0, hubH - Number(w.hub_height_ref_m)) * Number(w.hub_height_adder_cad_per_kw_per_m);

    const genCapexKw = baseKw * (1.0 + Number(w.slope_civil_adder_pct_per_deg) * meanSlope);
    const genCapexMcad = (installedMw * 1000.0 * genCapexKw) / 1e6;
    const conn = connectionCostMcad(installedMw, meanGridKm, costs);
    const opexMcadYr = (installedMw * 1000.0 * Number(w.fixed_opex_cad_per_kw_yr)) / 1e6;

    const crfVal = crf(Number(fin.discount_rate), Number(fin.wind_life_years));
    const annualGenMcad = crfVal * genCapexMcad;
    const annualTxMcad = crfVal * conn.totalMcad;
    const totalAnnualMcad = annualGenMcad + annualTxMcad + opexMcadYr;

    const netMwh = netGwh * 1000.0;
    const lcoe = netMwh > 0 ? (totalAnnualMcad * 1e6) / netMwh : 9999.0;
    const mwhPer1k = lcoe > 0 ? 1000.0 / lcoe : 0.0;

    return {
      n_turbines: n,
      installed_mw: roundN(installedMw, 2),
      gross_gwh: roundN(grossGwh, 2),
      net_gwh: roundN(netGwh, 2),
      gross_cf_pct: roundN(grossCf * 100.0, 2),
      net_cf_pct: roundN(netCf * 100.0, 2),
      wake_loss_pct: roundN(wakeLoss * 100.0, 2),
      grid_distance_km: roundN(meanGridKm, 2),
      mean_resource: roundN(meanV100, 2),
      mean_slope_deg: roundN(meanSlope, 2),
      voltage_kv: conn.voltageKv,
      gen_capex_mcad: roundN(genCapexMcad, 2),
      tx_capex_mcad: roundN(conn.totalMcad, 2),
      tx_mcad_per_mw: roundN(conn.perMw, 3),
      opex_mcad_yr: roundN(opexMcadYr, 2),
      lcoe_cad_mwh: roundN(lcoe, 2),
      mwh_per_1k: roundN(mwhPer1k, 2),
      gen_capex_cad_mwh: netMwh > 0 ? roundN((annualGenMcad * 1e6) / netMwh, 2) : 0.0,
      tx_capex_cad_mwh: netMwh > 0 ? roundN((annualTxMcad * 1e6) / netMwh, 2) : 0.0,
      opex_cad_mwh: netMwh > 0 ? roundN((opexMcadYr * 1e6) / netMwh, 2) : 0.0,
      selected_cell_indices: Array.from(selectedSet).sort((a, b) => a - b),
      turbines,
    };
  }

  function selectCandidate(candidates, objective) {
    let best = candidates[0];
    for (let i = 1; i < candidates.length; i++) {
      const c = candidates[i];
      if (objective === "max_energy") {
        if (c.net_gwh > best.net_gwh || (c.net_gwh === best.net_gwh && c.lcoe_cad_mwh < best.lcoe_cad_mwh)) {
          best = c;
        }
      } else {
        if (c.lcoe_cad_mwh < best.lcoe_cad_mwh || (c.lcoe_cad_mwh === best.lcoe_cad_mwh && c.net_gwh > best.net_gwh)) {
          best = c;
        }
      }
    }
    return best;
  }

  function optimizeWindZone(zone, params, costs) {
    const cfg = Object.assign({
      turbine_rating_mw: 5.0,
      rotor_diameter_m: 160.0,
      hub_height_m: 120.0,
      spacing_d: 7.0,
      max_grid_distance_km: 20.0,
      objective: "min_lcoe",
    }, params || {});

    const spacingM = Number(cfg.spacing_d) * Number(cfg.rotor_diameter_m);
    const placed = placeTurbines(zone, spacingM, Number(cfg.max_grid_distance_km));
    const curveObj = turbinePowerCurve(Number(cfg.turbine_rating_mw), Number(cfg.rotor_diameter_m), costs);

    if (placed.length === 0) {
      return {
        status: "empty",
        message: "No screened cells within " + cfg.max_grid_distance_km + " km of a mapped substation.",
        technology: "wind",
        zone_id: zone.id,
        zone_name: zone.name,
        params: cfg,
        v_rated_mps: curveObj.vRated,
        power_curve: curveObj.points,
        selected: null,
        candidates: [],
        wake_curve: [],
        tx_curve: [],
      };
    }

    const nMax = placed.length;
    const countSet = new Set(SWEEP_FRACTIONS.map((f) => Math.max(1, Math.floor(f * nMax + 0.5))));
    if (nMax >= 4 && countSet.size < 4) {
      countSet.add(1);
      countSet.add(Math.max(1, Math.floor(nMax / 3)));
      countSet.add(Math.max(2, Math.floor((2 * nMax) / 3)));
      countSet.add(nMax);
    }
    const counts = Array.from(countSet).sort((a, b) => a - b);

    const candidates = counts.map((n) => evaluateWindCandidate(placed.slice(0, n), zone, cfg, costs));
    const selected = selectCandidate(candidates, String(cfg.objective));

    const wakeCurve = [];
    for (let d = 3; d <= 10; d++) {
      wakeCurve.push({
        d,
        loss_pct: roundN(wakeLossFraction(d, Math.max(2, selected.n_turbines), costs) * 100.0, 2),
      });
    }

    const txCurve = [];
    for (let dist = 2; dist <= 30; dist += 2) {
      const c = connectionCostMcad(selected.installed_mw, dist, costs);
      txCurve.push({ km: dist, mcad_per_mw: roundN(c.perMw, 3) });
    }

    return {
      status: "ok",
      technology: "wind",
      zone_id: zone.id,
      zone_name: zone.name,
      params: cfg,
      max_placed_turbines: nMax,
      v_rated_mps: curveObj.vRated,
      power_curve: curveObj.points,
      selected,
      candidates: candidates.map((cand) => {
        const copy = Object.assign({}, cand);
        delete copy.turbines;
        return copy;
      }),
      wake_curve: wakeCurve,
      tx_curve: txCurve,
    };
  }

  function evaluateSolarCandidate(targetMw, eligible, zone, params, costs) {
    const s = costs.solar;
    const fin = costs.financial;
    const tracking = String(params.tracking);
    const gcr = Number(params.gcr);
    const dcAc = Number(params.dc_ac_ratio);
    const density = solarDensityMwPerKm2(gcr, costs);

    let remaining = targetMw;
    let usedMw = 0.0;
    let usedArea = 0.0;
    let sumGhiMw = 0.0;
    let sumSlopeMw = 0.0;
    let sumGridMw = 0.0;
    const selectedIndices = [];

    for (let i = 0; i < eligible.length; i++) {
      if (remaining <= 1e-6) break;
      const idx = eligible[i].idx;
      const cell = eligible[i].cell;
      const cellCap = cell.area_km2 * density;
      const takeMw = Math.min(remaining, cellCap);
      if (takeMw <= 0.0) continue;
      const frac = takeMw / cellCap;
      selectedIndices.push(idx);
      usedMw += takeMw;
      usedArea += cell.area_km2 * frac;
      sumGhiMw += cell.ghi * takeMw;
      sumSlopeMw += cell.slope_deg * takeMw;
      sumGridMw += cell.grid_site_km * takeMw;
      remaining -= takeMw;
    }

    const meanGhi = sumGhiMw / usedMw;
    const meanSlope = sumSlopeMw / usedMw;
    const meanGridKm = sumGridMw / usedMw;
    const grossCf = solarGrossCf(meanGhi, tracking, dcAc, costs);
    const grossGwh = usedMw * 8.76 * grossCf;

    const shadeLoss = solarShadingLoss(gcr, tracking);
    const clipLoss = solarClippingLoss(dcAc);
    const availLoss = Number(s.availability_loss);
    const elecLoss = Number(s.electrical_loss);
    const distLoss = Math.min(0.08, meanGridKm * Number(costs.transmission.distance_loss_per_km));
    const curtLoss = Math.min(0.15, Number(s.curtailment_base) + Number(s.curtailment_per_250mw) * (usedMw / 250.0));

    const netFactor = (1.0 - shadeLoss) * (1.0 - clipLoss) * (1.0 - availLoss) * (1.0 - elecLoss) * (1.0 - distLoss) * (1.0 - curtLoss);
    const netGwh = grossGwh * netFactor;
    const netCf = grossCf * netFactor;

    const baseKw =
      Number(tracking === "single_axis" ? s.capex_cad_per_kw_ac_tracker : s.capex_cad_per_kw_ac_fixed) +
      ((dcAc - Number(s.dc_ac_ref)) / 0.1) * Number(s.dc_capex_adder_per_0p1_ratio);
    const genCapexKw = baseKw * (1.0 + Number(s.slope_civil_adder_pct_per_deg) * meanSlope);
    const genCapexMcad = (usedMw * 1000.0 * genCapexKw) / 1e6;
    const conn = connectionCostMcad(usedMw, meanGridKm, costs);
    const opexMcadYr = (usedMw * 1000.0 * Number(s.fixed_opex_cad_per_kw_yr)) / 1e6;

    const crfVal = crf(Number(fin.discount_rate), Number(fin.solar_life_years));
    const annualGenMcad = crfVal * genCapexMcad;
    const annualTxMcad = crfVal * conn.totalMcad;
    const totalAnnualMcad = annualGenMcad + annualTxMcad + opexMcadYr;

    const netMwh = netGwh * 1000.0;
    const lcoe = netMwh > 0 ? (totalAnnualMcad * 1e6) / netMwh : 9999.0;
    const mwhPer1k = lcoe > 0 ? 1000.0 / lcoe : 0.0;

    return {
      installed_mw: roundN(usedMw, 2),
      used_area_km2: roundN(usedArea, 2),
      gross_gwh: roundN(grossGwh, 2),
      net_gwh: roundN(netGwh, 2),
      gross_cf_pct: roundN(grossCf * 100.0, 2),
      net_cf_pct: roundN(netCf * 100.0, 2),
      shading_loss_pct: roundN(shadeLoss * 100.0, 2),
      clipping_loss_pct: roundN(clipLoss * 100.0, 2),
      grid_distance_km: roundN(meanGridKm, 2),
      mean_resource: roundN(meanGhi, 2),
      mean_slope_deg: roundN(meanSlope, 2),
      voltage_kv: conn.voltageKv,
      gen_capex_mcad: roundN(genCapexMcad, 2),
      tx_capex_mcad: roundN(conn.totalMcad, 2),
      tx_mcad_per_mw: roundN(conn.perMw, 3),
      opex_mcad_yr: roundN(opexMcadYr, 2),
      lcoe_cad_mwh: roundN(lcoe, 2),
      mwh_per_1k: roundN(mwhPer1k, 2),
      gen_capex_cad_mwh: netMwh > 0 ? roundN((annualGenMcad * 1e6) / netMwh, 2) : 0.0,
      tx_capex_cad_mwh: netMwh > 0 ? roundN((annualTxMcad * 1e6) / netMwh, 2) : 0.0,
      opex_cad_mwh: netMwh > 0 ? roundN((opexMcadYr * 1e6) / netMwh, 2) : 0.0,
      selected_cell_indices: selectedIndices,
    };
  }

  function optimizeSolarZone(zone, params, costs) {
    const cfg = Object.assign({
      tracking: "single_axis",
      gcr: 0.40,
      dc_ac_ratio: 1.30,
      max_capacity_mw: 250.0,
      max_grid_distance_km: 20.0,
      objective: "min_lcoe",
    }, params || {});

    const maxGrid = Number(cfg.max_grid_distance_km);
    const eligible = [];
    for (let i = 0; i < zone.cells.length; i++) {
      if (zone.cells[i].grid_site_km <= maxGrid) {
        eligible.push({ idx: i, cell: zone.cells[i], score: solarSiteScore(zone.cells[i]) });
      }
    }
    eligible.sort((a, b) => {
      if (a.score !== b.score) return b.score - a.score;
      return a.cell.cell_id < b.cell.cell_id ? -1 : a.cell.cell_id > b.cell.cell_id ? 1 : 0;
    });

    if (eligible.length === 0) {
      return {
        status: "empty",
        message: "No screened cells within " + maxGrid + " km of a mapped substation.",
        technology: "solar",
        zone_id: zone.id,
        zone_name: zone.name,
        params: cfg,
        selected: null,
        candidates: [],
        monthly_profile: [],
        shading_curve: [],
        tx_curve: [],
      };
    }

    const density = solarDensityMwPerKm2(Number(cfg.gcr), costs);
    const availMw = eligible.reduce((acc, item) => acc + item.cell.area_km2 * density, 0.0);
    const capMax = Math.min(Number(cfg.max_capacity_mw), availMw);

    let candidates = [];
    for (let i = 0; i < SWEEP_FRACTIONS.length; i++) {
      const target = capMax * SWEEP_FRACTIONS[i];
      if (target >= 1.0) candidates.push(evaluateSolarCandidate(target, eligible, zone, cfg, costs));
    }
    if (candidates.length === 0) {
      candidates = [evaluateSolarCandidate(capMax, eligible, zone, cfg, costs)];
    }

    const selected = selectCandidate(candidates, String(cfg.objective));
    const weights = costs.solar.monthly_ghi_weights;
    const monthlyProfile = MONTHS.map((m, idx) => ({
      month: m,
      gwh: roundN(selected.net_gwh * Number(weights[idx]), 2),
    }));

    const shadingCurve = [];
    for (let i = 0; i < 8; i++) {
      const g = roundN(0.25 + 0.05 * i, 2);
      shadingCurve.push({
        gcr: g,
        loss_pct: roundN(solarShadingLoss(g, String(cfg.tracking)) * 100.0, 2),
      });
    }

    const txCurve = [];
    for (let dist = 2; dist <= 30; dist += 2) {
      const c = connectionCostMcad(selected.installed_mw, dist, costs);
      txCurve.push({ km: dist, mcad_per_mw: roundN(c.perMw, 3) });
    }

    return {
      status: "ok",
      technology: "solar",
      zone_id: zone.id,
      zone_name: zone.name,
      params: cfg,
      max_available_mw: roundN(capMax, 2),
      selected,
      candidates,
      monthly_profile: monthlyProfile,
      shading_curve: shadingCurve,
      tx_curve: txCurve,
    };
  }

  function computeAllZonesSummary(catalog, costs) {
    const rows = [];
    for (let i = 0; i < catalog.zones.length; i++) {
      const z = catalog.zones[i];
      const res = z.technology === "wind" ? optimizeWindZone(z, {}, costs) : optimizeSolarZone(z, {}, costs);
      const sel = res.selected;
      if (!sel) continue;
      rows.push({
        zone_id: z.id,
        zone_name: z.name,
        region: z.region_label,
        technology: z.technology === "wind" ? "Wind" : "Solar",
        scenario: z.scenario,
        area_km2: z.area_km2,
        installed_mw: sel.installed_mw,
        net_gwh: sel.net_gwh,
        net_cf_pct: sel.net_cf_pct,
        loss_pct: sel.wake_loss_pct != null ? sel.wake_loss_pct : sel.shading_loss_pct,
        grid_distance_km: sel.grid_distance_km,
        voltage_kv: sel.voltage_kv,
        lcoe_cad_mwh: sel.lcoe_cad_mwh,
        mwh_per_1k: sel.mwh_per_1k,
      });
    }
    rows.sort((a, b) => (a.technology !== b.technology ? (a.technology < b.technology ? -1 : 1) : a.lcoe_cad_mwh - b.lcoe_cad_mwh));
    return rows;
  }

  function csvCell(val) {
    const s = String(val == null ? "" : val);
    return /[",\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
  }

  function summaryToCsv(rows) {
    const cols = [
      "zone_id", "zone_name", "region", "technology", "scenario", "area_km2",
      "installed_mw", "net_gwh", "net_cf_pct", "loss_pct", "grid_distance_km",
      "voltage_kv", "lcoe_cad_mwh", "mwh_per_1k",
    ];
    const lines = [cols.join(",")];
    for (let i = 0; i < rows.length; i++) {
      lines.push(cols.map((c) => csvCell(rows[i][c])).join(","));
    }
    return lines.join("\n") + "\n";
  }

  rootScope.__OPTIMIZER_API__ = {
    crf,
    connectionCostMcad,
    turbinePowerCurve,
    windGrossCf,
    wakeLossFraction,
    solarShadingLoss,
    solarClippingLoss,
    solarDensityMwPerKm2,
    solarGrossCf,
    placeTurbines,
    optimizeWindZone,
    optimizeSolarZone,
    computeAllZonesSummary,
    summaryToCsv,
  };
})(typeof window !== "undefined" ? window : globalThis);
