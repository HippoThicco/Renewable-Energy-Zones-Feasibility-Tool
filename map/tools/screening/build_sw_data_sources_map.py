"""Build a standalone, verified Southwestern Ontario Exclusion vs. Non-Exclusion
Data Sources Inventory (CSV + JSON) and interactive Leaflet/Folium explorer
(`SW Ontario Data Sources Map.html`).

Reads ONLY local saved SW Ontario screening/clustering artifacts and source
manifests; performs zero network calls and never modifies existing maps or baselines.
"""
from __future__ import annotations

import base64
import csv
from html import escape
from io import BytesIO
import json
from pathlib import Path
import re
import sys

import folium
from branca.element import Element
import geopandas as gpd
import numpy as np
import pandas as pd
from PIL import Image
import pyogrio
from pyproj import Transformer
import rasterio
from rasterio.transform import Affine, array_bounds
from rasterio.warp import Resampling, calculate_default_transform, reproject
import shapely
from shapely.geometry import mapping, shape
from shapely.ops import transform as project

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools/screening"))

from build_map import carto_browser_key, data_url  # noqa: E402
from common import check_map_unchanged, owned, read_json, relative, utc_now, write_json  # noqa: E402

CRS = "EPSG:26917"
SCREEN_DIR = ROOT / "outputs/screening/2026-11-29-sw-ontario-osm-01"
CLUST_STRICT_DIR = ROOT / "outputs/clustering/2026-11-29-sw-ontario-osm-01"
CLUST_NO550_DIR = ROOT / "outputs/clustering/2026-11-29-sw-ontario-osm-02-wind-no550m"
OUT_DIR = ROOT / "outputs/screening/2026-11-29-sw-ontario-data-sources"
BND_GPKG = ROOT / "data/screening/prepared/sw_ontario/sw_ontario_boundary.gpkg"
WCO_PATH = ROOT / "data/public_sources/wco-september-2025.json"


def round_coords(obj, decimals: int = 4):
    if isinstance(obj, list):
        return [round_coords(item, decimals) for item in obj]
    if isinstance(obj, tuple):
        return [round_coords(item, decimals) for item in obj]
    if isinstance(obj, float):
        v = round(obj, decimals)
        return 0.0 if v == -0.0 else v
    return obj


def hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return tuple(int(h[i : i + 2], 16) for i in (0, 2, 4))


def warp_binary_to_3857(
    src_mask: np.ndarray,
    src_transform,
    src_crs,
    dst_transform,
    dst_width: int,
    dst_height: int,
) -> np.ndarray:
    dst = np.zeros((dst_height, dst_width), dtype="uint8")
    reproject(
        source=src_mask.astype("uint8"),
        destination=dst,
        src_transform=src_transform,
        src_crs=src_crs,
        dst_transform=dst_transform,
        dst_crs="EPSG:3857",
        src_nodata=0,
        dst_nodata=0,
        resampling=Resampling.nearest,
    )
    return dst


def binary_mask_to_data_url(mask_3857: np.ndarray, color_hex: str) -> str:
    r, g, b = hex_to_rgb(color_hex)
    img = Image.fromarray(np.where(mask_3857 > 0, 1, 0).astype("uint8"), mode="P")
    palette = [0, 0, 0, r, g, b] + [0] * (256 * 3 - 6)
    img.putpalette(palette)
    buf = BytesIO()
    img.save(buf, format="PNG", transparency=0, optimize=True)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def multi_palette_to_data_url(idx_3857: np.ndarray, colors_hex: list[str]) -> str:
    img = Image.fromarray(idx_3857.astype("uint8"), mode="P")
    palette = [0, 0, 0]
    for hx in colors_hex:
        palette.extend(hex_to_rgb(hx))
    palette.extend([0] * (256 * 3 - len(palette)))
    img.putpalette(palette)
    buf = BytesIO()
    img.save(buf, format="PNG", transparency=0, optimize=True)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def ramp_rgba_to_data_url(
    src_path: Path,
    band: int,
    land_3857: np.ndarray,
    dst_transform,
    dst_width: int,
    dst_height: int,
    vmin: float,
    vmax: float,
    stops_rgb: list[tuple[int, int, int]],
) -> tuple[str, dict]:
    dst = np.full((dst_height, dst_width), np.nan, dtype="float32")
    with rasterio.open(src_path) as ds:
        src_arr = ds.read(band, masked=True).filled(np.nan).astype("float32")
        reproject(
            source=src_arr,
            destination=dst,
            src_transform=ds.transform,
            src_crs=ds.crs,
            dst_transform=dst_transform,
            dst_crs="EPSG:3857",
            src_nodata=np.nan,
            dst_nodata=np.nan,
            resampling=Resampling.bilinear,
        )
    valid = land_3857 & np.isfinite(dst)
    vals = dst[valid]
    stats = {
        "min": round(float(np.min(vals)), 3) if len(vals) else None,
        "median": round(float(np.median(vals)), 3) if len(vals) else None,
        "p95": round(float(np.percentile(vals, 95)), 3) if len(vals) else None,
        "max": round(float(np.max(vals)), 3) if len(vals) else None,
    }
    t = np.clip((np.where(valid, dst, vmin) - vmin) / max(vmax - vmin, 1e-9), 0.0, 1.0)
    n_seg = len(stops_rgb) - 1
    scaled = t * n_seg
    seg_idx = np.clip(np.floor(scaled).astype(int), 0, n_seg - 1)
    frac = scaled - seg_idx
    stops_arr = np.asarray(stops_rgb, dtype="float32")
    c0 = stops_arr[seg_idx]
    c1 = stops_arr[seg_idx + 1]
    rgb = np.round(c0 + (c1 - c0) * frac[..., None]).astype("uint8")

    rgba = np.zeros((dst_height, dst_width, 4), dtype="uint8")
    rgba[..., :3] = rgb
    rgba[..., 3] = np.where(valid, 225, 0)
    buf = BytesIO()
    Image.fromarray(rgba, mode="RGBA").save(buf, format="PNG", optimize=True)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii"), stats


def build_wco_munis_geojson() -> dict:
    munis = pyogrio.read_dataframe(BND_GPKG, layer="municipalities").to_crs(CRS)
    wco = read_json(WCO_PATH)
    listed_ids = {
        str(e["official_boundary_match"]["id"]): e
        for e in wco["entries"]
        if e.get("official_boundary_match") and e["official_boundary_match"]["tier"] != "Upper Tier Municipality"
    }
    munis["mid_str"] = munis["MUNID"].astype(str).str.replace(r"\.0$", "", regex=True)

    c_strict = pd.read_csv(CLUST_STRICT_DIR / "County Summary.csv")
    c_no550 = pd.read_csv(CLUST_NO550_DIR / "County Summary.csv")

    sol_map = c_strict[c_strict["technology"] == "solar"].set_index("municipality")["viable_km2"].to_dict()
    wnd_strict_map = c_strict[c_strict["technology"] == "wind"].set_index("municipality")["viable_km2"].to_dict()
    wnd_no550_map = c_no550[c_no550["technology"] == "wind"].set_index("municipality")["viable_km2"].to_dict()

    tr_wgs = Transformer.from_crs(CRS, "EPSG:4326", always_xy=True)
    features = []
    for mid, grp in munis.groupby("mid_str", sort=True):
        raw_g = shapely.union_all(grp.geometry.array)
        sg = raw_g.simplify(100.0, preserve_topology=True)
        if sg is None or sg.is_empty:
            sg = raw_g
        if not sg.is_valid:
            sg = shapely.make_valid(sg)
        gw = project(tr_wgs.transform, sg)
        m = mapping(gw)
        m["coordinates"] = round_coords(m["coordinates"], 4)

        m_name = str(grp.iloc[0]["MUNICIPAL_NAME"])
        up_raw = grp.iloc[0].get("UPPER_TIER_MUNICIPALITY")
        up_name = str(up_raw) if up_raw and str(up_raw) != "None" and not pd.isna(up_raw) else m_name
        is_unw = mid in listed_ids
        features.append({
            "type": "Feature",
            "geometry": m,
            "properties": {
                "munid": mid,
                "name": m_name,
                "upper_tier": up_name,
                "wco_status": "Direct-listed unwilling (Wind excluded)" if is_unw else "Not on WCO Sept 2025 list (Willing for screening)",
                "unwilling": is_unw,
                "land_km2": round(float(raw_g.area) / 1e6, 2),
                "solar_viable_km2": round(float(sol_map.get(m_name, 0.0)), 3),
                "wind_strict_km2": round(float(wnd_strict_map.get(m_name, 0.0)), 3),
                "wind_no550m_km2": round(float(wnd_no550_map.get(m_name, 0.0)), 3),
            },
        })
    return {"type": "FeatureCollection", "features": features}


def build_grid_context_geojson(bounds_26917: list[float]) -> tuple[dict, dict]:
    sw_box = shapely.box(bounds_26917[0] - 5000, bounds_26917[1] - 5000, bounds_26917[2] + 5000, bounds_26917[3] + 5000)
    tr_wgs = Transformer.from_crs(CRS, "EPSG:4326", always_xy=True)

    features = []
    # 1. OSM HV lines already snapped to SW
    osm_hv = read_json(ROOT / "data/snapshots/sw-ontario-osm-hv-lines.geojson")
    for feat in osm_hv["features"]:
        p = feat["properties"]
        features.append({
            "type": "Feature",
            "geometry": feat["geometry"],
            "properties": {
                "kind": "osm_line",
                "name": p["name"],
                "detail": p["osm_voltage"],
                "voltage_band": p["voltage_band"],
                "source": "OpenStreetMap contributors (ODbL)",
            },
        })

    # 2. LIO Hydro lines clipped to SW halo and grouped
    lio_ln = pyogrio.read_dataframe(ROOT / "data/snapshots/hydro_lines.geojson").to_crs(CRS)
    lio_ln = lio_ln[lio_ln.intersects(sw_box)]
    if len(lio_ln):
        merged_lio = shapely.line_merge(shapely.union_all(lio_ln.geometry.array)).simplify(75.0, preserve_topology=True)
        ml_wgs = mapping(project(tr_wgs.transform, merged_lio))
        ml_wgs["coordinates"] = round_coords(ml_wgs["coordinates"], 4)
        features.append({
            "type": "Feature",
            "geometry": ml_wgs,
            "properties": {
                "kind": "lio_line",
                "name": f"Geospatial Ontario Hydro Lines ({len(lio_ln)} segments in SW)",
                "detail": "Provincial Utility Line transmission network (voltage unattributed in LIO)",
                "voltage_band": "LIO",
                "source": "Geospatial Ontario",
            },
        })

    # 3. LIO Hydro stations inside SW
    lio_st = pyogrio.read_dataframe(ROOT / "data/snapshots/hydro_sites.geojson").to_crs(CRS)
    lio_st = lio_st[lio_st.intersects(sw_box)]
    for _, row in lio_st.iterrows():
        pt = project(tr_wgs.transform, row.geometry)
        m = mapping(pt)
        m["coordinates"] = round_coords(m["coordinates"], 4)
        features.append({
            "type": "Feature",
            "geometry": m,
            "properties": {
                "kind": "lio_station",
                "name": str(row.get("source_description") or row.get("type") or "LIO Hydro Station"),
                "detail": f"LIO Electrical Station (ID {row.get('source_id', '')})",
                "voltage_band": "Station",
                "source": "Geospatial Ontario",
            },
        })

    # 4. OSM Substations (points + polygon centroids)
    osm_gpkg = SCREEN_DIR / "osm_power_context.gpkg"
    osm_sub_count = 0
    for lyr in ("substation_points", "power_polygons"):
        df = pyogrio.read_dataframe(osm_gpkg, layer=lyr).to_crs(CRS)
        for _, row in df.iterrows():
            osm_sub_count += 1
            geom = row.geometry if lyr == "substation_points" else row.geometry.centroid
            m = mapping(project(tr_wgs.transform, geom))
            m["coordinates"] = round_coords(m["coordinates"], 4)
            features.append({
                "type": "Feature",
                "geometry": m,
                "properties": {
                    "kind": "osm_station",
                    "name": f"OSM {row.get('osm_power') or 'substation/power site'} ({row.get('osm_voltage') or 'voltage unlisted'})",
                    "detail": "OSM power station / substation context point",
                    "voltage_band": "Station",
                    "source": "OpenStreetMap contributors (ODbL)",
                },
            })

    stats = {
        "osm_hv_features": len(osm_hv["features"]),
        "lio_line_segments": int(len(lio_ln)),
        "lio_stations": int(len(lio_st)),
        "osm_power_sites": osm_sub_count,
    }
    return {"type": "FeatureCollection", "features": features}, stats


SOURCES_SCRIPT = r"""
const D=__PAYLOAD__;
const map=map_sw_sources;
const layersById=new Map(D.layers.map(l=>[l.id,l]));
const leafletLayers=new Map();
const canvasCache=new Map();
let rasterOpacity=0.68;
let markerLayer=null;

const fullBounds=L.latLngBounds(D.boundsWGS84);
map.fitBounds(fullBounds,{padding:[16,16]});
L.control.zoom({position:'bottomright'}).addTo(map);
map.createPane('raster-ex');map.getPane('raster-ex').style.zIndex=340;
map.createPane('raster-nonex');map.getPane('raster-nonex').style.zIndex=350;
map.createPane('vec-munis');map.getPane('vec-munis').style.zIndex=370;
map.createPane('vec-grid');map.getPane('vec-grid').style.zIndex=410;
map.createPane('vec-rez');map.getPane('vec-rez').style.zIndex=430;
map.createPane('inspect-pin');map.getPane('inspect-pin').style.zIndex=460;

const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

function preloadCanvas(layer){
  if(layer.kind!=='raster'||canvasCache.has(layer.id))return;
  if(typeof Image==='undefined'||typeof document==='undefined')return;
  const img=new Image();
  img.onload=()=>{
    const c=document.createElement('canvas');
    if(!c||!c.getContext)return;
    c.width=img.width||D.gridWidth;
    c.height=img.height||D.gridHeight;
    const ctx=c.getContext('2d',{willReadFrequently:true});
    if(!ctx)return;
    ctx.drawImage(img,0,0);
    canvasCache.set(layer.id,{ctx,width:c.width,height:c.height});
  };
  img.src=layer.image;
}

function buildLeafletLayer(layer){
  if(layer.kind==='raster'){
    preloadCanvas(layer);
    return L.imageOverlay(layer.image,D.boundsWGS84,{pane:layer.pane,opacity:rasterOpacity,interactive:false});
  }
  if(layer.id==='ex_wco_munis'){
    return L.geoJSON(D.geojson[layer.geojsonKey],{
      pane:'vec-munis',
      style:f=>({
        color:f.properties.unwilling?'#b91c1c':'#1d4ed8',
        weight:1.0,
        opacity:0.85,
        fillColor:f.properties.unwilling?'#ef4444':'#3b82f6',
        fillOpacity:0.26
      }),
      onEachFeature:(f,l)=>{
        const p=f.properties;
        l.bindTooltip('<strong>'+esc(p.name)+'</strong> ('+esc(p.upper_tier)+')<br>'+esc(p.wco_status),{sticky:true});
        l.on('click',e=>inspectAt(e.latlng));
      }
    });
  }
  if(layer.id==='nonex_grid_context'){
    return L.geoJSON(D.geojson[layer.geojsonKey],{
      pane:'vec-grid',
      pointToLayer:(f,latlng)=>L.circleMarker(latlng,{radius:3.8,color:'#3b0764',weight:1,fillColor:f.properties.kind==='lio_station'?'#9333ea':'#c084fc',fillOpacity:0.9}),
      style:f=>{
        const vb=f.properties.voltage_band;
        const col=vb==='500 kV'?'#dc2626':vb==='230 kV'?'#d97706':vb==='115 kV'?'#0284c7':vb==='LIO'?'#7c3aed':'#64748b';
        return {color:col,weight:vb==='LIO'?1.8:2.2,opacity:0.88,dashArray:vb==='LIO'?'4 3':null};
      },
      onEachFeature:(f,l)=>{
        const p=f.properties;
        l.bindTooltip('<strong>'+esc(p.name)+'</strong><br>'+esc(p.detail)+'<br>Source: '+esc(p.source),{sticky:true});
      }
    });
  }
  // REZ vector outlines
  return L.geoJSON(D.geojson[layer.geojsonKey],{
    pane:'vec-rez',
    style:f=>{
      const isOut=String(f.properties.zone_type||'').includes('outlier')&&layer.id!=='ref_wind_strict';
      return {
        color:layer.strokeColor||layer.color,
        weight:isOut?1.1:1.8,
        dashArray:isOut?'4 3':null,
        opacity:0.95,
        fillColor:layer.color,
        fillOpacity:isOut?0.25:0.48
      };
    },
    onEachFeature:(f,l)=>{
      const p=f.properties;
      l.bindTooltip('<strong>'+esc(p.name)+'</strong><br>'+esc(p.area_km2)+' km² (~'+esc(p.est_capacity_mw)+' MW)',{sticky:true});
      l.on('click',e=>inspectAt(e.latlng));
    }
  });
}

function setLayerVisible(id,visible){
  const layer=layersById.get(id);
  if(!layer)return;
  if(visible){
    if(!leafletLayers.has(id))leafletLayers.set(id,buildLeafletLayer(layer));
    const ll=leafletLayers.get(id);
    if(!map.hasLayer(ll))ll.addTo(map);
  }else if(leafletLayers.has(id)){
    const ll=leafletLayers.get(id);
    if(map.hasLayer(ll))map.removeLayer(ll);
  }
  const cb=document.getElementById('cb-'+id);
  if(cb)cb.checked=visible;
}

function applyPreset(name){
  for(const l of D.layers){
    let on=false;
    if(name==='default')on=Boolean(l.defaultOn);
    else if(name==='solar_ex')on=(l.excludesSolar===true)||l.id==='ref_solar_rez';
    else if(name==='wind_strict_ex')on=(l.excludesWindStrict===true)||l.id==='ref_wind_strict';
    else if(name==='wind_no550_ex')on=(l.excludesWindNo550===true)||l.id==='ref_wind_no550m';
    else if(name==='non_ex')on=(l.group==='C')||l.id==='ex_wco_munis'||l.id==='ref_wind_no550m'||l.id==='ref_solar_rez';
    setLayerVisible(l.id,on);
  }
}

function pointInRing(pt,ring){
  let inside=false;
  const x=pt[0],y=pt[1];
  for(let i=0,j=ring.length-1;i<ring.length;j=i++){
    const xi=ring[i][0],yi=ring[i][1],xj=ring[j][0],yj=ring[j][1];
    if(((yi>y)!==(yj>y))&&(x<(xj-xi)*(y-yi)/(yj-yi+1e-18)+xi))inside=!inside;
  }
  return inside;
}
function pointInPoly(pt,rings){
  if(!pointInRing(pt,rings[0]))return false;
  for(let k=1;k<rings.length;k++)if(pointInRing(pt,rings[k]))return false;
  return true;
}
function pointInGeom(pt,geom){
  if(!geom)return false;
  if(geom.type==='Polygon')return pointInPoly(pt,geom.coordinates);
  if(geom.type==='MultiPolygon')return geom.coordinates.some(poly=>pointInPoly(pt,poly));
  return false;
}
function findMunicipality(lat,lng){
  const fc=D.geojson.wco_munis;
  for(const f of fc.features){
    if(pointInGeom([lng,lat],f.geometry))return f.properties;
  }
  return null;
}

function pixelHitsLayer(id,px,py){
  const rec=canvasCache.get(id);
  if(!rec||px<0||py<0||px>=rec.width||py>=rec.height)return false;
  const d=rec.ctx.getImageData(px,py,1,1).data;
  return d[3]>0;
}

function inspectAt(latlng){
  const lat=Number(latlng.lat),lng=Number(latlng.lng);
  if(markerLayer)map.removeLayer(markerLayer);
  markerLayer=L.circleMarker([lat,lng],{pane:'inspect-pin',radius:6,color:'#0f172a',weight:2,fillColor:'#fde047',fillOpacity:1}).addTo(map);
  const muni=findMunicipality(lat,lng);
  const mercX=lng*20037508.342789244/180;
  const mercY=Math.log(Math.tan((90+lat)*Math.PI/360))*(20037508.342789244/Math.PI);
  const [w,s,e,n]=D.bounds3857;
  const px=Math.floor((mercX-w)/(e-w)*D.gridWidth);
  const py=Math.floor((n-mercY)/(n-s)*D.gridHeight);

  const hitEx=[],hitNon=[];
  if(muni&&muni.unwilling)hitEx.push('WCO Sept 2025 Unwilling Municipality (Wind only)');
  for(const l of D.layers){
    if(l.kind!=='raster')continue;
    if(pixelHitsLayer(l.id,px,py)){
      if(l.group==='A'||l.group==='B')hitEx.push(l.shortTitle+(l.group==='B'?' ('+l.techBadge+')':''));
      else hitNon.push(l.shortTitle);
    }
  }
  const el=document.getElementById('inspect-output');
  let html='<div class="inspect-card"><strong>'+lat.toFixed(5)+', '+lng.toFixed(5)+'</strong>';
  if(muni){
    html+='<div>'+esc(muni.name)+' ('+esc(muni.upper_tier)+')</div>';
    html+='<div class="muted">'+esc(muni.wco_status)+' · Solar: '+muni.solar_viable_km2+' km² · Wind strict: '+muni.wind_strict_km2+' km² · Wind no-550m: '+muni.wind_no550m_km2+' km²</div>';
  }else{
    html+='<div class="muted">Outside Southwestern Ontario land domain (or Lake water)</div>';
  }
  html+='<div style="margin-top:6px"><strong>Hard Exclusions at this pixel:</strong> '+(hitEx.length?hitEx.map(esc).join(' · '):'<span class="muted">None detected (or raster still decoding)</span>')+'</div>';
  html+='<div style="margin-top:4px"><strong>Non-Excluding Context / Review here:</strong> '+(hitNon.length?hitNon.map(esc).join(' · '):'<span class="muted">None flagged</span>')+'</div></div>';
  el.innerHTML=html;
}

function renderSidebar(){
  const container=document.getElementById('groups-container');
  const groups=[
    {key:'A',title:'Group A · Hard Exclusions (Both Wind & Solar)',open:true},
    {key:'B',title:'Group B · Technology-Specific Exclusions',open:true},
    {key:'C',title:'Group C · Non-Excluding Sources (Review & Clustering Inputs)',open:true},
    {key:'D',title:'Group D · Resulting Viable REZ Outlines',open:true},
  ];
  container.innerHTML=groups.map(g=>{
    const items=D.layers.filter(l=>l.group===g.key);
    const rows=items.map(l=>{
      const urls=(l.sourceUrls||[]).map(u=>'<a href="'+esc(u)+'" target="_blank" rel="noopener">'+esc(u)+'</a>').join(' · ');
      return `<div class="src-item">
        <label class="src-row">
          <input type="checkbox" id="cb-${esc(l.id)}" data-id="${esc(l.id)}" ${l.defaultOn?'checked':''}>
          <span class="swatch" style="background:${esc(l.color)}"></span>
          <span class="src-title">${esc(l.shortTitle)} <span class="badge badge-${esc(l.roleCategory)}">${esc(l.badge)}</span></span>
        </label>
        <div class="src-stat">${esc(l.statText)}</div>
        <details class="src-meta"><summary>Source, rule &amp; link</summary>
          <div><strong>Rule / Buffer:</strong> ${esc(l.bufferOrRule)}</div>
          <div><strong>Publishers:</strong> ${esc(l.publishers)} (${esc(l.license)})</div>
          <div class="src-notes">${esc(l.notes)}</div>
          ${urls?'<div class="src-urls">'+urls+'</div>':''}
        </details>
      </div>`;
    }).join('');
    return `<details class="grp-box" ${g.open?'open':''}><summary>${esc(g.title)} (${items.length})</summary><div class="grp-body">${rows}</div></details>`;
  }).join('');

  for(const l of D.layers){
    if(l.kind==='raster')preloadCanvas(l);
    const cb=document.getElementById('cb-'+l.id);
    if(cb)cb.onchange=()=>setLayerVisible(l.id,cb.checked);
  }
}

document.getElementById('opacity-slider').oninput=e=>{
  rasterOpacity=Number(e.target.value)/100;
  document.getElementById('opacity-val').textContent=e.target.value+'%';
  for(const l of D.layers){
    if(l.kind==='raster'&&leafletLayers.has(l.id))leafletLayers.get(l.id).setOpacity(rasterOpacity);
  }
};
document.getElementById('zoom-area').onchange=e=>{
  const b=D.areaBounds[e.target.value];
  if(b)map.fitBounds(b,{padding:[20,20]});
};
document.querySelectorAll('[data-preset]').forEach(btn=>{
  btn.onclick=()=>applyPreset(btn.dataset.preset);
});
map.on('click',e=>inspectAt(e.latlng));
map.on('baselayerchange',e=>{
  const gb=document.getElementById('google-brand');
  if(gb)gb.style.display=e.name==='Google Satellite'?'block':'none';
});

renderSidebar();
applyPreset('default');
"""


CSS_STYLE = """
html, body { margin:0; padding:0; height:100%; font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif; color:#0f172a; background:#f8fafc; }
.wrap { display:flex; height:100vh; width:100vw; overflow:hidden; }
aside { width:395px; min-width:340px; max-width:44vw; height:100%; overflow-y:auto; background:#ffffff; border-right:1px solid #cbd5e1; padding:12px 14px 18px; box-sizing:border-box; z-index:900; }
main { flex:1; position:relative; height:100%; }
#map_sw_sources { width:100%; height:100%; }
h1 { font-size:15.5px; margin:0 0 4px; color:#0f2942; }
.sub { font-size:12px; color:#475569; margin:0 0 10px; line-height:1.35; }
.dl-row { display:flex; gap:8px; flex-wrap:wrap; margin-bottom:10px; font-size:12px; }
.dl-row a { background:#eff6ff; color:#1d4ed8; padding:4px 8px; border-radius:4px; text-decoration:none; border:1px solid #bfdbfe; font-weight:600; }
.presets { display:grid; grid-template-columns:1fr 1fr; gap:5px; margin-bottom:10px; }
.presets button { background:#f1f5f9; border:1px solid #cbd5e1; border-radius:5px; padding:5px 7px; font-size:11.5px; font-weight:600; cursor:pointer; color:#0f172a; text-align:left; }
.presets button:hover { background:#e2e8f0; }
.ctrl-row { margin-bottom:9px; font-size:12px; }
.ctrl-row select { width:100%; margin-top:3px; padding:5px 6px; border:1px solid #cbd5e1; border-radius:4px; font-size:12px; }
.grp-box { border:1px solid #e2e8f0; border-radius:6px; margin-bottom:8px; background:#f8fafc; }
.grp-box summary { padding:7px 9px; font-size:12.5px; font-weight:700; cursor:pointer; color:#0f2942; background:#f1f5f9; border-radius:5px; }
.grp-body { padding:6px 8px; display:flex; flex-direction:column; gap:6px; }
.src-item { background:#fff; border:1px solid #e2e8f0; border-radius:5px; padding:6px 7px; }
.src-row { display:flex; align-items:flex-start; gap:6px; cursor:pointer; font-size:12px; font-weight:600; }
.src-row input { margin-top:2px; }
.swatch { display:inline-block; width:11px; height:11px; min-width:11px; border-radius:2px; margin-top:2px; border:1px solid rgba(0,0,0,0.25); }
.src-stat { font-size:11px; color:#475569; margin:2px 0 0 21px; }
.badge { font-size:10px; padding:1px 5px; border-radius:3px; font-weight:700; margin-left:3px; vertical-align:middle; }
.badge-HARD_EXCLUSION_BOTH { background:#fee2e2; color:#991b1b; }
.badge-HARD_EXCLUSION_WIND { background:#fce7f3; color:#9d174d; }
.badge-HARD_EXCLUSION_SOLAR { background:#fef3c7; color:#92400e; }
.badge-NON_EXCLUDING_REVIEW { background:#e0f2fe; color:#075985; }
.badge-NON_EXCLUDING_CLUSTERING { background:#dcfce7; color:#166534; }
.badge-REFERENCE_OUTPUT { background:#ede9fe; color:#5b21b6; }
.src-meta { margin:3px 0 0 21px; font-size:11px; color:#334155; }
.src-meta summary { cursor:pointer; color:#2563eb; font-weight:600; }
.src-notes { color:#475569; margin-top:2px; line-height:1.35; }
.src-urls { margin-top:3px; word-break:break-all; }
.src-urls a { color:#1d4ed8; }
.inspect-box { margin-top:10px; border:1px solid #bfdbfe; background:#eff6ff; border-radius:6px; padding:8px 9px; font-size:11.5px; }
.inspect-box h2 { font-size:12.5px; margin:0 0 5px; color:#1e3a8a; }
.inspect-card { line-height:1.4; }
.muted { color:#475569; }
#google-brand { display:none; position:absolute; bottom:10px; left:10px; z-index:800; pointer-events:none; }
#google-brand img { height:18px; }
"""


def main() -> None:
    before_map = check_map_unchanged()

    catalog = read_json(SCREEN_DIR / "Reason Catalog.json")
    evidence = read_json(SCREEN_DIR / "Evidence Inventory.json")
    sw_manifest = read_json(owned("data/screening/manifests/sw_ontario_2026-11-29.json"))
    prov = read_json(owned("data/screening/manifests/provincial_sources.json"))["layers"]
    add = read_json(owned("data/screening/manifests/additional_sources.json"))["layers"]
    crown = read_json(owned("data/screening/manifests/additional_crown.json"))["layers"]
    rasters = read_json(owned("data/screening/manifests/rasters.json"))["layers"]
    study_cfg = read_json(SCREEN_DIR / "Study Config.json")

    OUT_DIR.mkdir(parents=True, exist_ok=True)

    print("[SW Sources Map] Reading screening bitmasks ...", flush=True)
    with rasterio.open(SCREEN_DIR / "solar_status.tif") as ds_st:
        land_src = ds_st.read(1) > 0
        src_tf = ds_st.transform
        src_crs = ds_st.crs
        src_w, src_h = ds_st.width, ds_st.height
        src_bounds = ds_st.bounds

    land_px = int(np.count_nonzero(land_src))
    with rasterio.open(SCREEN_DIR / "solar_exclusions.tif") as ds_se:
        solar_ex = ds_se.read(1)
    with rasterio.open(SCREEN_DIR / "wind_exclusions.tif") as ds_we:
        wind_ex = ds_we.read(1)
    with rasterio.open(SCREEN_DIR / "solar_reviews.tif") as ds_sr:
        rev_arr = ds_sr.read(1)
    with rasterio.open(SCREEN_DIR / "building_footprint_mask.tif") as ds_bm:
        bldg_mask_src = ds_bm.read(1) > 0

    all_ex = solar_ex | wind_ex

    # Compute ONE shared EPSG:3857 display transform (max_dim = 1200 px)
    dst_tf, dst_w, dst_h = calculate_default_transform(src_crs, "EPSG:3857", src_w, src_h, *src_bounds)
    max_dim = max(dst_w, dst_h)
    if max_dim > 1200:
        sc = max_dim / 1200.0
        nw, nh = max(1, int(round(dst_w / sc))), max(1, int(round(dst_h / sc)))
        dst_tf = dst_tf * Affine.scale(dst_w / nw, dst_h / nh)
        dst_w, dst_h = nw, nh

    w3857, s3857, e3857, n3857 = array_bounds(dst_h, dst_w, dst_tf)
    lons, lats = Transformer.from_crs("EPSG:3857", "EPSG:4326", always_xy=True).transform([w3857, e3857], [s3857, n3857])
    bounds_wgs = [[float(lats[0]), float(lons[0])], [float(lats[1]), float(lons[1])]]
    bounds_3857 = [float(w3857), float(s3857), float(e3857), float(n3857)]

    land_3857 = warp_binary_to_3857(land_src, src_tf, src_crs, dst_tf, dst_w, dst_h) > 0

    def bit_mask_url(ex_keys: list[str], color_hex: str, use_reviews: bool = False) -> tuple[str, float, float]:
        mask_val = np.uint64(0)
        for k in ex_keys:
            mask_val |= np.uint64(1 << int(catalog[k]["bit"]))
        arr = rev_arr if use_reviews else all_ex
        hit = land_src & ((arr & mask_val) != 0)
        km2 = round(float(np.count_nonzero(hit)) * 0.0025, 2)
        pct = round(100.0 * float(np.count_nonzero(hit)) / land_px, 2)
        warped = warp_binary_to_3857(hit, src_tf, src_crs, dst_tf, dst_w, dst_h)
        return binary_mask_to_data_url(warped, color_hex), km2, pct

    print("[SW Sources Map] Encoding individual exclusion & non-exclusion rasters ...", flush=True)
    # Prepare Group A (16) + Group B (3 rasters) + Group C (4 review rasters + 3 continuous rasters)
    osm_url = "https://www.openstreetmap.org/copyright"
    ggh_url = "https://www.arcgis.com/home/item.html?id=dcd2ec8a0da34f3fae280103a46b6a63"
    orn_url = add["roads"]["source_url"]
    soil_url = sw_manifest["external_acquisitions"]["soil_cli"]["endpoint"]
    nhs_url = sw_manifest["external_acquisitions"]["natural_heritage"]["endpoint"]
    wco_url = "https://www.windconcernsontario.ca/wp-content/uploads/2025/09/Unwilling-Hosts-September-2025.pdf"
    statcan_pop_url = "https://www12.statcan.gc.ca/census-recensement/2021/geo/sip-pis/boundary-limit/index2021-eng.cfm?year=21"
    statcan_odb_url = "https://www.statcan.gc.ca/en/lode/databases/odb"

    layers_meta: list[dict] = []

    def add_raster_entry(
        lid: str, group: str, role_cat: str, badge: str,
        ex_sol: bool, ex_w1: bool, ex_w2: bool,
        short_title: str, full_title: str, buffer_rule: str,
        ex_keys: list[str] | None, color_hex: str,
        feat_res: str, publishers: str, lic: str, urls: list[str], notes: str,
        default_on: bool = False, use_reviews: bool = False,
        override_mask: np.ndarray | None = None,
    ) -> None:
        if override_mask is not None:
            hit = land_src & override_mask
            km2 = round(float(np.count_nonzero(hit)) * 0.0025, 2)
            pct = round(100.0 * float(np.count_nonzero(hit)) / land_px, 2)
            url_img = binary_mask_to_data_url(warp_binary_to_3857(hit, src_tf, src_crs, dst_tf, dst_w, dst_h), color_hex)
        else:
            url_img, km2, pct = bit_mask_url(ex_keys or [], color_hex, use_reviews=use_reviews)
        layers_meta.append({
            "id": lid,
            "kind": "raster",
            "pane": "raster-ex" if group in ("A", "B") else "raster-nonex",
            "group": group,
            "roleCategory": role_cat,
            "badge": badge,
            "excludesSolar": ex_sol,
            "excludesWindStrict": ex_w1,
            "excludesWindNo550": ex_w2,
            "shortTitle": short_title,
            "title": full_title,
            "bufferOrRule": buffer_rule,
            "swAreaKm2": km2,
            "swPctLand": pct,
            "statText": f"{km2:,.1f} km² ({pct:.1f}% of SW land)",
            "featureCountOrRes": feat_res,
            "publishers": publishers,
            "license": lic,
            "sourceUrls": urls,
            "notes": notes,
            "color": color_hex,
            "defaultOn": default_on,
            "image": url_img,
        })

    # Group A — 16 Hard Exclusions (Both Wind & Solar)
    a_specs = [
        ("ex_dense_built_up", "StatCan Pop Centres + LIO Built-Up", "Built-up settlement polygons (StatCan 2021 + LIO)", "0 m polygon footprint (all-touched 50 m)", ["dense_built_up"], "#dc2626", "152 StatCan + 15,742 LIO", "Statistics Canada · Geospatial Ontario", "OGL Canada / OGL Ontario", [statcan_pop_url, prov["built_up"]["source_url"]], "Excludes incorporated towns, cities, and LIO built-up zones across both technologies.", True),
        ("ex_osm_occupied", "OpenStreetMap Occupied Land Use", "OSM residential/commercial/industrial/park/quarry/cemetery", "0 m polygon footprint (all-touched 50 m)", ["osm_occupied_landuse"], "#b91c1c", "94,916 OSM polygons", "OpenStreetMap contributors (Geofabrik PBF)", "ODbL 1.0", [osm_url], "Captures rural subdivisions, golf courses, schools, industrial yards, quarries, and recreation lands.", False),
        ("ex_aafc_developed", "AAFC 2025 Developed & Greenhouses", "AAFC Annual Crop Inventory codes 34 (Urban/Dev) & 35 (Greenhouses)", "30 m native satellite classification", ["aafc_developed"], "#ef4444", "30 m raster (codes 34, 35)", "Agriculture and Agri-Food Canada", "OGL Canada", [rasters["crop_cover"]["source_reference"]], "Catches newly built subdivisions and large commercial greenhouse complexes (e.g., Essex/Leamington).", False),
        ("ex_bldg_0m", "Physical Building Footprints (0 m)", "Combined StatCan ODB v3 + LIO + OSM Buildings (0 m core)", "0 m physical footprint (all-touched 50 m)", None, "#7f1d1d", "5,201,418 building polygons", "Statistics Canada · Geospatial Ontario · OSM", "OGL Canada / OGL Ontario / ODbL 1.0", [statcan_odb_url, prov["buildings"]["source_url"], osm_url], "Direct footprint of all mapped houses, barns, commercial structures, and farm outbuildings.", False),
        ("ex_highway_rail", "Major Highways & Active Rail (+50 m)", "ORN Freeways/Expressways + OSM Trunk/Motorway & Railways", "+50 m safety / ROW corridor buffer", ["highway_railway_corridor_50m"], "#ea580c", "4,804 ORN + 10,478 OSM segments", "Geospatial Ontario · OpenStreetMap", "OGL Ontario / ODbL 1.0", [orn_url, osm_url], "Excludes 400-series highways, expressways, and active rail corridors with a 50 m corridor.", False),
        ("ex_local_roads", "Local / Concession Roads (+20 m)", "ORN Road Elements + OSM secondary/residential/unclassified/service", "+20 m road ROW corridor buffer", ["local_road_corridor_20m"], "#f97316", "293,692 ORN + 254,124 OSM", "Geospatial Ontario · OpenStreetMap", "OGL Ontario / ODbL 1.0", [orn_url, osm_url], "Excludes every concession road, municipal street, and mapped driveway lane plus 20 m width proxy.", False),
        ("ex_airports", "Airport & Aerodrome Grounds (0 m)", "LIO Airports + OSM aeroways/runways/helipads", "0 m outward blanket (airport grounds + 30 m runway/helipad strip)", ["airport_footprint"], "#9a3412", "146 LIO + 351 poly + 504 lines + 8 helipads", "Geospatial Ontario · OpenStreetMap", "OGL Ontario / ODbL 1.0", [prov["airports"]["source_url"], osm_url], "Excludes airport property footprints without a blanket 10 km radius; Transport Canada review applies site-wide.", False),
        ("ex_energy_grid", "Substations, Turbines (+100 m) & HV ROW (+30 m)", "CanVec/OSM substations, existing wind turbines (+100 m), LIO/OSM HV ROW (+30 m)", "+100 m turbines; +40 m stations; +30 m HV lines", ["energy_grid_footprint"], "#7e22ce", "153 CanVec + OSM/LIO grid + 2,159 OSM/LIO turbines", "NRCan · Geospatial Ontario · OSM", "OGL Canada / OGL Ontario / ODbL 1.0", [prov["hydro_lines"]["source_url"], prov["hydro_sites"]["source_url"], prov["wind_turbines"]["source_url"], osm_url], "Prevents siting directly inside existing generation footprints, substations, or transmission ROWs.", False),
        ("ex_water", "Waterbodies & Rivers", "OHN Waterbodies + OSM water polygons + AAFC water (20) + Soil W", "0 m mapped shoreline/polygon (Great Lakes excluded from domain)", ["water"], "#0284c7", "62,186 OHN + 24,570 OSM + AAFC 20", "Geospatial Ontario · OSM · AAFC", "OGL Ontario / ODbL 1.0 / OGL Canada", [add["water"]["source_url"], osm_url, rasters["crop_cover"]["source_reference"]], "Excludes inland lakes, reservoirs, rivers, and ponds; note narrow unpolygoned creeks fall under Streams review.", False),
        ("ex_wetlands", "Mapped Wetlands", "OHN Wetlands + OSM wetlands + AAFC wetlands (80, 85)", "0 m polygon / 30 m satellite footprint", ["wetlands"], "#0d9488", "117,587 OHN + 7,315 OSM + AAFC", "Geospatial Ontario · OSM · AAFC", "OGL Ontario / OGL Canada / ODbL 1.0", [add["wetlands"]["source_url"], osm_url, rasters["crop_cover"]["source_reference"]], "Excludes provincially evaluated wetlands, bogs, marshes, fens, and swamps.", False),
        ("ex_forest", "Forest & Woodland", "AAFC Woodland (codes 200–230) unioned with OSM wood polygons", "30 m satellite + OSM polygons", ["forest_woodland"], "#15803d", "AAFC 200-230 + 48,171 OSM wood", "AAFC · OpenStreetMap", "OGL Canada / ODbL 1.0", [rasters["crop_cover"]["source_reference"], osm_url], "Excludes deciduous, coniferous, mixed forest stands, and mapped woodlots.", False),
        ("ex_protected", "Protected Areas, Parks & Conservation Reserves", "CPCAD Protected Areas + Ontario Provincial Parks + Conservation Reserves", "0 m legal boundary", ["protected"], "#166534", "CPCAD + LIO Parks + Reserves", "ECCC · Government of Ontario", "OGL Canada / OGL Ontario", [add["protected"]["source_url"], add["provincial_parks"]["source_url"], add["conservation_reserves"]["source_url"]], "Legally protected federal, provincial, and conservation lands prohibited from utility siting.", False),
        ("ex_ansi", "Areas of Natural & Scientific Interest (ANSI)", "LIO Life & Earth Science ANSI boundaries", "0 m polygon boundary", ["ansi"], "#0f766e", "726 ANSI polygons", "Geospatial Ontario", "OGL Ontario", [prov["ansi"]["source_url"]], "Excludes provincially significant natural heritage and geological ANSI features.", False),
        ("ex_nhs", "Provincial Natural Heritage System (NHS)", "LIO Growth Plan / Provincial Natural Heritage System", "0 m mapped corridor boundary", ["natural_heritage"], "#047857", "1,096 NHS polygons", "Geospatial Ontario", "OGL Ontario", [nhs_url], "Excludes Growth Plan Natural Heritage linkages and valley corridors across GGH-adjacent counties.", False),
        ("ex_reserve", "First Nation Reserve Boundaries", "Geospatial Ontario First Nation Reserve boundaries", "0 m boundary exclusion", ["reserve"], "#be185d", "26 intersecting features", "Geospatial Ontario", "OGL Ontario", [prov["reserve"]["source_url"]], "Excluded from regional provincial-grid siting screening pending Indigenous nation-led planning.", False),
        ("ex_soil_cli13", "OMAFA CLI Soil Capability Classes 1–3", "OMAFA Canada Land Inventory Soils (Classes 1–3 prime farmland)", "Excludes Classes 1–3; preserves mixed 1–3/4–7 polygons for review", ["soil_classes_1_3"], "#b45309", "36,052 excluded of 53,553 polygons", "OMAFA (AIA MapServer/29)", "OGL Ontario", [soil_url], "Dominant exclusion across SW Ontario (76.1% of land). Enforced strictly for both Solar and Wind here.", True),
    ]
    for lid, stitle, ftitle, brule, keys, col, fres, pub, lic, urls, note, def_on in a_specs:
        add_raster_entry(
            lid, "A", "HARD_EXCLUSION_BOTH", "Excludes Both",
            True, True, True, stitle, ftitle, brule, keys, col, fres, pub, lic, urls, note,
            default_on=def_on, override_mask=bldg_mask_src if lid == "ex_bldg_0m" else None,
        )

    # Group B — 4 Technology-Specific Exclusions
    wco_fc = build_wco_munis_geojson()
    wco_unw_km2 = round(sum(f["properties"]["land_km2"] for f in wco_fc["features"] if f["properties"]["unwilling"]), 1)
    wco_unw_pct = round(100.0 * wco_unw_km2 / study_cfg["land_area_km2"], 1)
    layers_meta.append({
        "id": "ex_wco_munis",
        "kind": "geojson",
        "geojsonKey": "wco_munis",
        "pane": "vec-munis",
        "group": "B",
        "roleCategory": "HARD_EXCLUSION_WIND",
        "badge": "Wind Only",
        "excludesSolar": False,
        "excludesWindStrict": True,
        "excludesWindNo550": True,
        "shortTitle": "WCO Sept 2025 Municipal Wind Host Status",
        "title": "Geospatial Ontario Lower-/Single-Tier Municipalities × WCO Sept 2025 Unwilling List",
        "bufferOrRule": "66 directly listed municipalities excluded for Wind; 39 not listed kept open (Solar unaffected)",
        "swAreaKm2": round(float(evidence["unwilling_municipality"]["area_km2"]), 2),
        "swPctLand": round(100.0 * float(evidence["unwilling_municipality"]["area_km2"]) / study_cfg["land_area_km2"], 1),
        "statText": f"{evidence['unwilling_municipality']['area_km2']:,.1f} km² ({wco_unw_pct:.1f}%) excluded in 66/105 munis",
        "featureCountOrRes": "105 municipalities (66 unwilling Red, 39 willing Blue)",
        "publishers": "Geospatial Ontario · Wind Concerns Ontario (Sept 2025)",
        "license": "OGL Ontario / Public Compilation",
        "sourceUrls": [prov["municipal"]["source_url"], wco_url],
        "notes": "Red municipalities are excluded for Wind under Sept 2025 WCO direct municipal resolutions; Blue municipalities allow Wind screening.",
        "color": "#ef4444",
        "defaultOn": True,
    })

    add_raster_entry(
        "ex_wind_bldg_550m", "B", "HARD_EXCLUSION_WIND", "Wind Strict Only",
        False, True, False,
        "Wind 550 m Building Setback (Strict Run)",
        "550 m O. Reg. 359/09 Setback Around All 5.20M Buildings",
        "550 m radius around all ODB+LIO+OSM buildings (Removed -> Review in -02 scenario)",
        ["building_setback_wind_550m"], "#e11d48",
        "5,201,418 footprints × 550 m",
        "Statistics Canada · Geospatial Ontario · OSM",
        "OGL Canada / OGL Ontario / ODbL 1.0",
        [statcan_odb_url, prov["buildings"]["source_url"], osm_url],
        "Excluded in strict -01 (79.8% of SW Ontario). Removed in sensitivity run -02 (becomes site-level O. Reg. 359/09 non-participating receptor review).",
        default_on=False,
    )
    add_raster_entry(
        "ex_solar_bldg_50m", "B", "HARD_EXCLUSION_SOLAR", "Solar Only",
        True, False, False,
        "Solar 50 m Building Yard Clearance",
        "50 m Yard & Property Clearance Around All 5.20M Buildings",
        "50 m radius around all mapped ODB+LIO+OSM buildings",
        ["building_clearance_solar_50m"], "#f43f5e",
        "5,201,418 footprints × 50 m",
        "Statistics Canada · Geospatial Ontario · OSM",
        "OGL Canada / OGL Ontario / ODbL 1.0",
        [statcan_odb_url, prov["buildings"]["source_url"], osm_url],
        "Prevents solar panel placement over yards, driveways, and immediate adjacent building structures.",
        default_on=False,
    )
    add_raster_entry(
        "ex_ggh_ag", "B", "HARD_EXCLUSION_SOLAR", "Solar Only",
        True, False, False,
        "GGH Prime & Candidate Agricultural Areas",
        "OMAFA 2018 Greater Golden Horseshoe Agricultural Land Base",
        "Excludes Prime, Candidate, and Specialty Crop areas for Solar (permitted for Wind + AIA review)",
        ["prime_agricultural_area", "candidate_agricultural_area", "specialty_crops"], "#d97706",
        "1,593 SW polygons (512 Prime, 1,067 Candidate, 14 Spec. Crop)",
        "Ontario Ministry of Agriculture, Food & Agribusiness (OMAFA)",
        "OGL Ontario",
        [ggh_url, prov["specialty_crops"]["source_url"]],
        "Covers Wellington, Dufferin, Guelph, Waterloo, Brant, Brantford, Haldimand for Solar exclusion (IESO LT2 prohibition on ground-mount solar on prime ag).",
        default_on=False,
    )

    # Group C — 8 Non-Excluding Layers (Review Flags & Clustering Inputs)
    add_raster_entry(
        "nonex_streams", "C", "NON_EXCLUDING_REVIEW", "Review Only",
        False, False, False,
        "Watercourses & Streams (Riparian Review)",
        "OpenStreetMap Linear Waterways (Rivers, Streams, Canals, Drains)",
        "NON-EXCLUDING: Flagged for riparian setback & culvert crossing engineering review",
        ["streams"], "#38bdf8",
        "94,228 OSM waterway lines",
        "OpenStreetMap contributors (Geofabrik PBF)",
        "ODbL 1.0",
        [osm_url],
        "Does not reject candidate land by itself because agricultural drains and intermittent ditches can often be spanned or offset inside parcels.",
        default_on=False, use_reviews=True,
    )

    # Soil 3-category review mask (Mixed=1, Organic=2, Missing=3)
    b_mix = np.uint64(1 << int(catalog["soil_mixed"]["bit"]))
    b_org = np.uint64(1 << int(catalog["soil_organic"]["bit"]))
    b_mis = np.uint64(1 << int(catalog["soil_missing"]["bit"]))
    srev_src = np.zeros(land_src.shape, dtype="uint8")
    srev_src[land_src & ((rev_arr & b_mis) != 0)] = 3
    srev_src[land_src & ((rev_arr & b_org) != 0)] = 2
    srev_src[land_src & ((rev_arr & b_mix) != 0)] = 1  # Priority on mixed complex
    srev_km2 = round(float(np.count_nonzero(srev_src > 0)) * 0.0025, 2)
    srev_pct = round(100.0 * float(np.count_nonzero(srev_src > 0)) / land_px, 2)
    layers_meta.append({
        "id": "nonex_soil_review",
        "kind": "raster",
        "pane": "raster-nonex",
        "group": "C",
        "roleCategory": "NON_EXCLUDING_REVIEW",
        "badge": "Review + Cluster",
        "excludesSolar": False,
        "excludesWindStrict": False,
        "excludesWindNo550": False,
        "shortTitle": "Soil Reviews: Mixed CLI (1–3/4–7), Organic & Missing",
        "title": "OMAFA CLI Soils Retained for Context & Feature Clustering",
        "bufferOrRule": "NON-EXCLUDING: Mixed polygons retained (Yellow) + Organic (Purple) + Unclassified (Grey); dominant CLI1 used in clustering",
        "swAreaKm2": srev_km2,
        "swPctLand": srev_pct,
        "statText": f"{srev_km2:,.1f} km² ({srev_pct:.1f}%): Yellow=Mixed, Purple=Organic, Grey=Missing",
        "featureCountOrRes": "17,501 retained/mixed/organic/missing soil polygons",
        "publishers": "OMAFA (AIA MapServer/29)",
        "license": "OGL Ontario",
        "sourceUrls": [soil_url],
        "notes": "Retains pockets of poorer Class 4–7 soil inside mixed agricultural complexes rather than blank-excluding the whole polygon; passed into clustering as categorical soil_cli1_dominant_polygon.",
        "color": "#eab308",
        "defaultOn": False,
        "image": multi_palette_to_data_url(
            warp_binary_to_3857(srev_src, src_tf, src_crs, dst_tf, dst_w, dst_h),
            ["#eab308", "#8b5cf6", "#64748b"],
        ),
    })

    add_raster_entry(
        "nonex_clupa", "C", "NON_EXCLUDING_REVIEW", "Review Only",
        False, False, False,
        "CLUPA Crown Land Policy Areas",
        "Ontario Crown Land Use Policy Atlas (CLUPA Primary Areas)",
        "NON-EXCLUDING: Flagged for Crown tenure & land-use permission verification",
        ["crown_policy_unresolved"], "#a855f7",
        "130 intersecting SW polygons",
        "Ontario Ministry of Natural Resources (MNR)",
        "OGL Ontario",
        [crown["clupa_primary"]["source_url"]],
        "Flags provincial Crown parcels (e.g. Bruce Peninsula, Lake Erie shorelines) for tenure confirmation without auto-excluding private land.",
        default_on=False, use_reviews=True,
    )
    add_raster_entry(
        "nonex_open_cover", "C", "NON_EXCLUDING_REVIEW", "Review Only",
        False, False, False,
        "Open Grassland / Shrub / Bare Cover",
        "AAFC 2025 Native Grassland, Shrubland & Bare Land Cover",
        "NON-EXCLUDING: Flagged for species-at-risk grassland habitat check & used in land-cover clustering",
        ["open_cover"], "#84cc16",
        "30 m AAFC codes (30, 50, 60, 110)",
        "Agriculture and Agri-Food Canada",
        "OGL Canada",
        [rasters["crop_cover"]["source_reference"]],
        "Identifies open alvar, shrub, fallow, or pasture cover; enters clustering as lc_shrub_grass_bare_fraction.",
        default_on=False, use_reviews=True,
    )

    # 3 Continuous Non-Excluding Clustering Inputs (Wind 100 m, Solar GHI, Slope 30 m)
    print("[SW Sources Map] Rendering continuous Wind / Solar / Slope layers ...", flush=True)
    wind_url, wind_stats = ramp_rgba_to_data_url(
        owned(rasters["wind"]["raster"]), 1, land_3857, dst_tf, dst_w, dst_h,
        4.5, 8.5, [(37, 99, 235), (20, 184, 166), (250, 204, 21), (249, 115, 22), (220, 38, 38)],
    )
    layers_meta.append({
        "id": "nonex_wind_speed",
        "kind": "raster",
        "pane": "raster-nonex",
        "group": "C",
        "roleCategory": "NON_EXCLUDING_CLUSTERING",
        "badge": "Clustering Only",
        "excludesSolar": False,
        "excludesWindStrict": False,
        "excludesWindNo550": False,
        "shortTitle": "Global Wind Atlas 4.0 (100 m Wind Speed m/s)",
        "title": "Mean Wind Speed at 100 m Hub Height (2008–2017 Climatology)",
        "bufferOrRule": "NON-EXCLUDING: Never filters land out; used only in Wind HDBSCAN/Ward feature clustering",
        "swAreaKm2": round(study_cfg["land_area_km2"], 1),
        "swPctLand": 100.0,
        "statText": f"100% SW coverage · Median {wind_stats['median']} m/s (Max {wind_stats['max']} m/s)",
        "featureCountOrRes": "~250 m native resolution (0.0025°)",
        "publishers": "DTU Wind & Energy Systems / World Bank (GWA 4.0)",
        "license": "CC BY 4.0",
        "sourceUrls": [rasters["wind"]["source_reference"]],
        "notes": "Pure resource attribute for clustering similar wind regimes; avoids biasing hard legal/physical exclusions.",
        "color": "#0ea5e9",
        "defaultOn": False,
        "image": wind_url,
    })

    solar_url, solar_stats = ramp_rgba_to_data_url(
        owned(rasters["solar"]["raster"]), 1, land_3857, dst_tf, dst_w, dst_h,
        3.5, 4.0, [(254, 240, 138), (251, 146, 60), (220, 38, 38)],
    )
    layers_meta.append({
        "id": "nonex_solar_ghi",
        "kind": "raster",
        "pane": "raster-nonex",
        "group": "C",
        "roleCategory": "NON_EXCLUDING_CLUSTERING",
        "badge": "Clustering Only",
        "excludesSolar": False,
        "excludesWindStrict": False,
        "excludesWindNo550": False,
        "shortTitle": "NRCan Annual Solar GHI (kWh/m²/day)",
        "title": "NRCan Daily-Average Global Horizontal Insolation (1998–2022)",
        "bufferOrRule": "NON-EXCLUDING: Never filters land out; used only in Solar HDBSCAN/Ward feature clustering",
        "swAreaKm2": round(study_cfg["land_area_km2"], 1),
        "swPctLand": 100.0,
        "statText": f"100% SW coverage · Median {solar_stats['median']} kWh/m²/d (Max {solar_stats['max']})",
        "featureCountOrRes": "~10 km native NRCan climatology grid",
        "publishers": "Natural Resources Canada (NRCan)",
        "license": "OGL Canada",
        "sourceUrls": [rasters["solar"]["source_reference"]],
        "notes": "Captures north-to-south solar irradiance gradient across Southwestern Ontario (~3.65 to 3.91 kWh/m²/day).",
        "color": "#f59e0b",
        "defaultOn": False,
        "image": solar_url,
    })

    slope_url, slope_stats = ramp_rgba_to_data_url(
        owned(sw_manifest["external_acquisitions"]["mrdem_slope"]["slope_path"]), 1, land_3857, dst_tf, dst_w, dst_h,
        0.0, 12.0, [(220, 252, 231), (250, 204, 21), (249, 115, 22), (190, 24, 93)],
    )
    layers_meta.append({
        "id": "nonex_slope",
        "kind": "raster",
        "pane": "raster-nonex",
        "group": "C",
        "roleCategory": "NON_EXCLUDING_CLUSTERING",
        "badge": "Clustering + Review",
        "excludesSolar": False,
        "excludesWindStrict": False,
        "excludesWindNo550": False,
        "shortTitle": "NRCan MRDEM 30 m Terrain Slope (°)",
        "title": "NRCan Medium Resolution DEM Derived Terrain Slope",
        "bufferOrRule": "NON-EXCLUDING: Flags grading engineering review + clusters flat vs. sloped terrain",
        "swAreaKm2": round(study_cfg["land_area_km2"], 1),
        "swPctLand": 100.0,
        "statText": f"100% SW coverage · Median {slope_stats['median']}° (95th pct {slope_stats['p95']}°)",
        "featureCountOrRes": "30 m native DTM -> slope in degrees",
        "publishers": "Natural Resources Canada (Copernicus / CanElevation)",
        "license": "OGL Canada",
        "sourceUrls": ["https://open.canada.ca/data/en/dataset/18752265-bda3-498c-a4ba-9dfe68cb98da"],
        "notes": "Drives slope_mean_deg in Ward/HDBSCAN clustering; Niagara Escarpment & moraine ridges appear in orange/magenta.",
        "color": "#22c55e",
        "defaultOn": False,
        "image": slope_url,
    })

    # Grid proximity GeoJSON (non-excluding clustering context)
    grid_fc, grid_stats = build_grid_context_geojson(study_cfg["bounds"])
    layers_meta.append({
        "id": "nonex_grid_context",
        "kind": "geojson",
        "geojsonKey": "grid_context",
        "pane": "vec-grid",
        "group": "C",
        "roleCategory": "NON_EXCLUDING_CLUSTERING",
        "badge": "Clustering Context",
        "excludesSolar": False,
        "excludesWindStrict": False,
        "excludesWindNo550": False,
        "shortTitle": "LIO + OSM HV Transmission Lines & Substations (Distance)",
        "title": "Planar Grid Proximity Context Network (LIO + OSM)",
        "bufferOrRule": "NON-EXCLUDING beyond 30-40 m ROW: Computes nearest_grid_line_km & nearest_grid_site_km for clustering",
        "swAreaKm2": 0.0,
        "swPctLand": 0.0,
        "statText": f"{grid_stats['osm_hv_features']} OSM HV bands + {grid_stats['lio_line_segments']} LIO lines + {grid_stats['lio_stations'] + grid_stats['osm_power_sites']} stations",
        "featureCountOrRes": f"{len(grid_fc['features'])} interactive SW features",
        "publishers": "Geospatial Ontario · OpenStreetMap contributors",
        "license": "OGL Ontario / ODbL 1.0",
        "sourceUrls": [prov["hydro_lines"]["source_url"], prov["hydro_sites"]["source_url"], osm_url],
        "notes": "While physical substation yards (+40 m) and HV ROWs (+30 m) exclude overlap in Group A, proximity outside those strips acts purely as a clustering attribute and co-location metric.",
        "color": "#9333ea",
        "defaultOn": False,
    })

    # Group D — 3 Reference REZ Output Layers
    sol_fc = read_json(ROOT / "data/snapshots/sw-ontario-solar-hdbscan.geojson")
    wnd1_fc = read_json(ROOT / "data/snapshots/sw-ontario-wind-hdbscan.geojson")
    wnd2_fc = read_json(ROOT / "data/snapshots/sw-ontario-wind-no550m-hdbscan.geojson")

    layers_meta.extend([
        {
            "id": "ref_solar_rez",
            "kind": "geojson",
            "geojsonKey": "solar_rez",
            "pane": "vec-rez",
            "group": "D",
            "roleCategory": "REFERENCE_OUTPUT",
            "badge": "Surviving Output",
            "excludesSolar": False,
            "excludesWindStrict": False,
            "excludesWindNo550": False,
            "shortTitle": "Surviving Solar HDBSCAN REZs (≥5 ha)",
            "title": "Surviving Ground-Mounted Solar Candidates (1,191.68 km²)",
            "bufferOrRule": "Output passing Group A + Solar Group B + ≥5 ha contiguous filter (~41,709 MW illustrative)",
            "swAreaKm2": 1191.68,
            "swPctLand": round(100.0 * 1191.68 / study_cfg["land_area_km2"], 2),
            "statText": "1,191.68 km² across 4,680 patches (13 HDBSCAN REZs + 2,760 outliers)",
            "featureCountOrRes": "14 GeoJSON zone features",
            "publishers": "Derived from SW Ontario Hybrid 50 m Pipeline",
            "license": "OGL / ODbL Derived",
            "sourceUrls": [],
            "notes": "Compare against Exclusions above: every green/grey Solar REZ avoids all 16 Group A layers plus 50 m buildings and GGH Prime/Candidate Ag.",
            "color": "#1b8a5a",
            "strokeColor": "#0f5132",
            "defaultOn": False,
        },
        {
            "id": "ref_wind_strict",
            "kind": "geojson",
            "geojsonKey": "wind_strict",
            "pane": "vec-rez",
            "group": "D",
            "roleCategory": "REFERENCE_OUTPUT",
            "badge": "Surviving Output",
            "excludesSolar": False,
            "excludesWindStrict": False,
            "excludesWindNo550": False,
            "shortTitle": "Surviving Wind Pockets — Strict 550 m (≥25 ha)",
            "title": "Surviving Wind Pockets Under Strict 550 m Setback (1.71 km²)",
            "bufferOrRule": "Output passing Group A + WCO + 550 m bldg setback + ≥25 ha filter (~6.82 MW illustrative)",
            "swAreaKm2": 1.71,
            "swPctLand": round(100.0 * 1.705 / study_cfg["land_area_km2"], 3),
            "statText": "1.705 km² (170.5 ha) across 6 standalone pockets",
            "featureCountOrRes": "6 GeoJSON pocket features",
            "publishers": "Derived from SW Ontario Strict 50 m Pipeline (-01)",
            "license": "OGL / ODbL Derived",
            "sourceUrls": [],
            "notes": "Shows the 6 tiny pockets surviving both CLI 1–3 and the 550 m all-buildings blanket setback in willing municipalities.",
            "color": "#0284c7",
            "strokeColor": "#0369a1",
            "defaultOn": False,
        },
        {
            "id": "ref_wind_no550m",
            "kind": "geojson",
            "geojsonKey": "wind_no550m",
            "pane": "vec-rez",
            "group": "D",
            "roleCategory": "REFERENCE_OUTPUT",
            "badge": "Surviving Output",
            "excludesSolar": False,
            "excludesWindStrict": False,
            "excludesWindNo550": False,
            "shortTitle": "Surviving Wind HDBSCAN REZs — No-550m Setback (≥25 ha)",
            "title": "Surviving Wind REZs With 550 m Blanket Removed (94.46 km²)",
            "bufferOrRule": "Output passing Group A + WCO + 0 m bldg footprint + ≥25 ha filter (~377.84 MW illustrative; O. Reg. 359/09 site receptor review)",
            "swAreaKm2": 94.46,
            "swPctLand": round(100.0 * 94.46 / study_cfg["land_area_km2"], 2),
            "statText": "94.46 km² across 177 patches (16 HDBSCAN Wind REZs + 35 outliers)",
            "featureCountOrRes": "17 GeoJSON zone features",
            "publishers": "Derived from SW Ontario Wind No-550m Scenario (-02)",
            "license": "OGL / ODbL Derived",
            "sourceUrls": [],
            "notes": "Demonstrates how lifting only the 550 m blanket opens 94.46 km² in Waterloo, Dufferin, Wellington, Middlesex, Essex, and Brant.",
            "color": "#2563eb",
            "strokeColor": "#1e3a8a",
            "defaultOn": True,
        },
    ])

    # Export Data Sources Inventory.csv + Data Sources Inventory.json (31 plotted + 3 study-wide non-excluding review records)
    csv_cols = [
        "layer_id", "group", "role_category", "excludes_solar", "excludes_wind_strict",
        "excludes_wind_no550m", "title", "buffer_or_rule", "sw_area_km2", "sw_percent_land",
        "feature_count_or_resolution", "publishers", "license", "source_urls", "notes",
    ]
    inventory_rows = []
    for l in layers_meta:
        inventory_rows.append({
            "layer_id": l["id"],
            "group": l["group"],
            "role_category": l["roleCategory"],
            "excludes_solar": l["excludesSolar"],
            "excludes_wind_strict": l["excludesWindStrict"],
            "excludes_wind_no550m": l["excludesWindNo550"],
            "title": l["title"],
            "buffer_or_rule": l["bufferOrRule"],
            "sw_area_km2": l["swAreaKm2"],
            "sw_percent_land": l["swPctLand"],
            "feature_count_or_resolution": l["featureCountOrRes"],
            "publishers": l["publishers"],
            "license": l["license"],
            "source_urls": "; ".join(l["sourceUrls"]),
            "notes": l["notes"],
        })

    # Add 3 study-wide / threshold non-rasterized review rows for completeness
    extra_rows = [
        {
            "layer_id": "review_aviation_navcanada",
            "group": "C-StudyWide",
            "role_category": "NON_EXCLUDING_REVIEW",
            "excludes_solar": False,
            "excludes_wind_strict": False,
            "excludes_wind_no550m": False,
            "title": "NAV CANADA / Transport Canada Obstacle & Glare Review",
            "buffer_or_rule": "NON-EXCLUDING: Site-wide aviation review replacing fixed 10 km airport circle",
            "sw_area_km2": round(float(evidence["aviation_review"]["area_km2"]), 2),
            "sw_percent_land": 100.0,
            "feature_count_or_resolution": "100% SW domain study-wide flag",
            "publishers": "NAV CANADA / Transport Canada / Geospatial Ontario",
            "license": "Regulatory Screening Assumption",
            "source_urls": prov["airports"]["source_url"],
            "notes": "Airport property grounds are excluded in Group A; aviation lighting/radar/glare height review travels with every candidate fragment.",
        },
        {
            "layer_id": "review_non_ggh_agriculture",
            "group": "C-StudyWide",
            "role_category": "NON_EXCLUDING_REVIEW",
            "excludes_solar": False,
            "excludes_wind_strict": False,
            "excludes_wind_no550m": False,
            "title": "Municipal Official Plan Prime Ag Review (Outside GGH) & Wind AIA",
            "buffer_or_rule": "NON-EXCLUDING: Municipal OP designation check outside GGH (plus AIA check for Wind on prime ag)",
            "sw_area_km2": round(float(evidence["agriculture_review"]["area_km2"]), 2),
            "sw_percent_land": 96.3,
            "feature_count_or_resolution": "GGH extent vs. 9 non-GGH SW counties",
            "publishers": "OMAFA · Local Municipal Official Plans",
            "license": "OGL Ontario / Municipal Plans",
            "source_urls": "https://www.ontario.ca/page/prime-agricultural-areas",
            "notes": "GGH Agricultural Land Base ends outside Wellington/Dufferin/Waterloo/Brant; CLI Class 1-3 enforces prime-soil protection across all 16 SW counties.",
        },
        {
            "layer_id": "filter_minimum_patch_slivers",
            "group": "C-Filter",
            "role_category": "NON_EXCLUDING_REVIEW",
            "excludes_solar": False,
            "excludes_wind_strict": False,
            "excludes_wind_no550m": False,
            "title": "Contiguous Minimum Patch Threshold (< 5 ha Solar / < 25 ha Wind Slivers)",
            "buffer_or_rule": "Demotes small isolated open pockets to Amber status 2 before clustering (246.68 km² Solar / 7.41–138.43 km² Wind)",
            "sw_area_km2": 246.68,
            "sw_percent_land": 0.65,
            "feature_count_or_resolution": "50 m 4-connected component filter (>= 20 px Solar / >= 100 px Wind)",
            "publishers": "Derived Utility-Scale Siting Geometry Rule",
            "license": "Pipeline Design Rule",
            "source_urls": "",
            "notes": "Does not mark land as legally prohibited; filters narrow road-edge slivers from utility-scale REZ clustering tables while keeping them visible in Amber.",
        },
    ]
    inventory_rows.extend(extra_rows)

    csv_path = OUT_DIR / "Data Sources Inventory.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=csv_cols)
        writer.writeheader()
        writer.writerows(inventory_rows)

    json_inv_path = OUT_DIR / "Data Sources Inventory.json"
    write_json(json_inv_path, {
        "generated_utc": utc_now(),
        "study": "Southwestern Ontario (16 counties / 105 municipalities, 37,974.1 km² land)",
        "plotted_layers_count": len(layers_meta),
        "total_inventory_rows": len(inventory_rows),
        "rows": inventory_rows,
    })

    # Build Folium/Leaflet Map HTML
    centre_lon, centre_lat = Transformer.from_crs(CRS, "EPSG:4326", always_xy=True).transform(
        (study_cfg["bounds"][0] + study_cfg["bounds"][2]) / 2,
        (study_cfg["bounds"][1] + study_cfg["bounds"][3]) / 2,
    )
    m = folium.Map(location=[centre_lat, centre_lon], zoom_start=8, tiles=None, prefer_canvas=True, zoom_control=False)
    m._id = "sw_sources"
    m.default_js = []
    m.default_css = []
    figure = m.get_root()
    figure._id = "sw_sources_figure"

    leaflet_css = re.sub(
        r"""url\((["']?)(images/[^)"']+)\1\)""",
        lambda match: "url(" + data_url("assets/vendor/" + match.group(2)) + ")",
        (ROOT / "assets/vendor/leaflet.css").read_text(),
    )
    figure.header.add_child(Element("<style>" + leaflet_css + "</style>"))
    figure.header.add_child(Element("<script>" + (ROOT / "assets/vendor/leaflet.js").read_text().split("//# sourceMappingURL=")[0] + "</script>"))

    for idx, base in enumerate(read_json(ROOT / "data/basemaps.json")):
        url = base["template"]
        if base.get("provider") == "carto":
            url += "?key=" + carto_browser_key()
        tile = folium.TileLayer(
            tiles=url, name=base["title"], attr=base["credit"],
            max_native_zoom=base.get("maxNativeZoom", 19), max_zoom=19,
            show=bool(base.get("default")), overlay=False,
        )
        tile._id = f"swsrc_base_{idx}"
        tile.add_to(m)

    control = folium.LayerControl(position="topright", collapsed=True)
    control._id = "swsrc_basemaps"
    control.add_to(m)

    figure.header.add_child(Element(
        f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Southwestern Ontario REZ — Exclusion vs. Non-Exclusion Data Sources Map</title>"
        f"<style>{CSS_STYLE}</style>"
    ))

    # Restructure Folium's map container inside <main> by injecting sidebar around body
    area_bounds = {
        "all": bounds_wgs,
        "st_marys": [[43.13, -81.32], [43.39, -80.96]],
        "london": [[42.82, -81.46], [43.14, -81.04]],
        "london_woodstock": [[42.90, -81.22], [43.22, -80.78]],
        "vienna_port_burwell": [[42.55, -80.96], [42.80, -80.64]],
        "brantford": [[42.99, -80.45], [43.28, -80.07]],
        "kw": [[43.30, -80.70], [43.62, -80.28]],
        "guelph": [[43.41, -80.43], [43.69, -80.07]],
        "grey_bruce": [[44.00, -81.75], [45.28, -80.25]],
    }
    payload = {
        "boundsWGS84": bounds_wgs,
        "bounds3857": bounds_3857,
        "gridWidth": dst_w,
        "gridHeight": dst_h,
        "areaBounds": area_bounds,
        "layers": layers_meta,
        "geojson": {
            "wco_munis": wco_fc,
            "grid_context": grid_fc,
            "solar_rez": sol_fc,
            "wind_strict": wnd1_fc,
            "wind_no550m": wnd2_fc,
        },
    }

    json_str = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).replace("<", "\\u003c")

    google_logo = base64.b64encode((ROOT / "assets/vendor/google-maps-logo.png").read_bytes()).decode("ascii")
    sidebar_html = f"""<aside>
<h1>SW Ontario REZ Data Sources</h1>
<p class="sub">All <strong>{len(layers_meta)}</strong> spatial sources split into Hard Exclusions (<strong>20</strong>) vs. Non-Excluding Review &amp; Clustering Inputs (<strong>8</strong>) + Resulting REZs (<strong>3</strong>) across 105 municipalities (37,974.1 km²).</p>
<div class="dl-row">
  <a href="Data%20Sources%20Inventory.csv">Download Inventory (CSV)</a>
  <a href="Data%20Sources%20Inventory.json">Inventory (JSON)</a>
</div>
<div class="presets">
  <button type="button" data-preset="default">Default View</button>
  <button type="button" data-preset="solar_ex">All Solar Exclusions</button>
  <button type="button" data-preset="wind_strict_ex">All Wind Excl. (Strict)</button>
  <button type="button" data-preset="wind_no550_ex">Wind No-550m Excl.</button>
  <button type="button" data-preset="non_ex">Non-Excluding Only</button>
  <button type="button" data-preset="clear">Clear All</button>
</div>
<div class="ctrl-row">
  <label for="zoom-area"><strong>Zoom to corridor:</strong></label>
  <select id="zoom-area">
    <option value="all">Southwestern Ontario (All 16 Counties)</option>
    <option value="st_marys">Around St. Marys</option>
    <option value="london">Around London</option>
    <option value="london_woodstock">Between London &amp; Woodstock</option>
    <option value="vienna_port_burwell">Vienna &amp; Port Burwell</option>
    <option value="brantford">Around Brantford</option>
    <option value="kw">Kitchener &amp; Waterloo</option>
    <option value="guelph">Around Guelph</option>
    <option value="grey_bruce">Grey &amp; Bruce Solar Belt</option>
  </select>
</div>
<div class="ctrl-row">
  <label for="opacity-slider"><strong>Overlay opacity:</strong> <span id="opacity-val">68%</span></label>
  <input id="opacity-slider" type="range" min="15" max="95" value="68" style="width:100%">
</div>
<div id="groups-container"></div>
<div class="inspect-box">
  <h2>Click Anywhere on Map to Inspect Sources</h2>
  <div id="inspect-output" class="muted">Click any point in Southwestern Ontario to list its municipality, WCO status, active hard exclusions, and non-excluding context/review layers.</div>
</div>
</aside>"""

    raw_html = figure.render()
    # Wrap body contents cleanly in .wrap flex container alongside aside and main
    raw_html = raw_html.replace("<body>", "<body>\n<div class='wrap'>\n" + sidebar_html + "\n<main>", 1)
    google_div = '<div id="google-brand"><img alt="Google Maps" src="data:image/png;base64,' + google_logo + '"></div>\n</main>\n</div>'
    raw_html = raw_html.replace("</body>", google_div + "\n</body>", 1)
    final_html = raw_html.replace("</html>", "<script>" + SOURCES_SCRIPT.replace("__PAYLOAD__", json_str) + "</script>\n</html>", 1)

    html_path = OUT_DIR / "SW Ontario Data Sources Map.html"
    html_path.write_text(final_html, encoding="utf-8")

    after_map = check_map_unchanged()
    if before_map != after_map:
        raise RuntimeError("Protected main map files changed unexpectedly")

    mb = round(html_path.stat().st_size / 1e6, 2)
    print(f"[SW Sources Map] Built {relative(html_path)} ({mb} MB) | {len(layers_meta)} plotted layers | {len(inventory_rows)} inventory rows", flush=True)


if __name__ == "__main__":
    main()
