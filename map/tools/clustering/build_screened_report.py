"""Build the separate, local viewer for screened two-stage clustering.

Inputs are saved public-data results. This renderer does not refit the model,
change screening categories, or contact a data publisher.
"""
from __future__ import annotations

import argparse
import base64
from html import escape
from io import BytesIO
import json
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from urllib.parse import quote

import folium
from branca.element import Element
import numpy as np
from PIL import Image
from pyproj import Transformer
import rasterio
from rasterio.warp import calculate_default_transform, reproject, Resampling

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from build_map import carto_browser_key, data_url

COLORS = ['#3275b5', '#bd6638', '#7752a8', '#218a82', '#ad4c82', '#8b853b',
          '#76533f', '#278eaf', '#a7669a', '#ae862c', '#536ea8', '#b45f67',
          '#5e8339', '#76579c', '#228a67', '#a15f25', '#527a83', '#b1568e']
STATUS_RGB = np.array([[0, 0, 0], [197, 77, 76], [225, 169, 55], [66, 148, 111]], dtype='uint8')


def load(path):
    return json.loads(path.read_text())


def write(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + '\n')


def resolution_description(metadata):
    resolution = metadata.get('screening_resolution_m')
    if resolution:
        grid = ' × '.join(f'{float(value):g}' for value in resolution)
        return f'Saved screening analysis grid: {grid} m. ' + metadata['resolution_limit']
    return metadata.get('resolution_limit', 'Analysis pixels do not establish exact clearance or increase native source precision.')


def scenario_notes(metadata):
    """Prefer the frozen screening choice, never assume all runs share rules."""
    manifest=metadata.get('screening_run_manifest')
    frozen=(ROOT/manifest).parent/'Study Config.json' if manifest else None
    config=load(frozen) if frozen and frozen.exists() else load(ROOT/metadata['study_config']) if metadata.get('study_config') else {}
    overrides=config.get('screening_overrides') or {}
    buildings=overrides.get('exclude_building_footprints',False)
    roads=overrides.get('exclude_all_physical_roads',False)
    active=bool(overrides)
    if not active:
        return {'active':False,'notice':'',
                'overlap_warning':'Public inventories overlap part of this fragment. Review the overlap fields below: analysis pixels do not establish exact clearance boundaries. Buildings and minor roads may be permitted review context under the chosen rules.',
                'boundary_note':'Fragment outlines are sampled screening footprints, not cadastral boundaries. Overlaps with other inventories remain visible for review; buildings and minor roads are not automatic exclusions when the selected screening rules permit them.'}
    airport=('The blanket 10 km airport buffer is removed; airport grounds remain excluded. '
             if overrides.get('airport_buffer_m',10000)==0 else 'The recorded airport safeguard remains in force. ')
    objects=[]
    if buildings:objects.append('mapped buildings')
    if roads:objects.append('all physical road classes')
    notice=airport+('This comparison excludes '+' and '.join(objects)+' on the 20 m screening grid. ' if objects else '')
    notice+='Red boundary cells can include land outside a building polygon; road widths are not measured. Small areas are retained.'
    warning=('Public source geometry overlaps this sampled fragment. In this comparison, mapped building footprints and physical roads are exclusions. '
             'A 20 m boundary cell can extend into adjacent ground, and a road-crossing cell is not a measured pavement width. '
             'Review the original geometry before interpreting immediate clearance around a house or road.')
    boundary=('Fragment outlines follow the 20 m analysis grid. Building polygons have no added setback, but every touched cell is excluded, including any adjacent ground in that cell. '
              'Roads use excluded centreline-crossing cells because public pavement widths are unavailable. These are conservative screening approximations, not exact immediate clearance boundaries. '
              'The other exclusions remain in force and no minimum-area filter is applied.')
    return {'active':True,'notice':notice,'overlap_warning':warning,'boundary_note':boundary}


def screening_links(run, metadata):
    manifest = metadata.get('screening_run_manifest')
    if not manifest and metadata.get('status_source'):
        manifest = str(Path(metadata['status_source']).parent / 'run.json')
    if not manifest:
        return []
    source = ROOT / manifest
    links = []
    for path, title in [(source, 'Source screening run: rules and public-data record'),
                        (source.parent/'Screening Review.html', 'Screening review: rule changes and spot checks')]:
        if path.exists():
            links.append({'href': quote(os.path.relpath(path, run), safe='/'), 'title': title})
    return links


def screening_images(path):
    """Warp categorical display pixels to Web Mercator with nearest sampling."""
    with rasterio.open(path) as ds:
        transform, width, height = calculate_default_transform(ds.crs, 'EPSG:3857', ds.width, ds.height, *ds.bounds)
        screen = np.zeros((height, width), dtype='uint8')
        reproject(rasterio.band(ds, 1), screen, src_transform=ds.transform, src_crs=ds.crs,
                  dst_transform=transform, dst_crs='EPSG:3857', src_nodata=0, dst_nodata=0,
                  resampling=Resampling.nearest)
    if not np.isin(screen, [0, 1, 2, 3]).all():
        raise ValueError('Unexpected screening class in display raster')
    west, south, east, north = rasterio.transform.array_bounds(height, width, transform)
    lon, lat = Transformer.from_crs('EPSG:3857', 'EPSG:4326', always_xy=True).transform([west, east], [south, north])
    images = {}
    for name, show_candidates in [('all', True), ('restrictions', False)]:
        rgba = np.zeros((*screen.shape, 4), dtype='uint8')
        rgba[:, :, :3] = STATUS_RGB[screen]
        rgba[:, :, 3] = np.where((screen > 0) & ((screen != 3) | show_candidates), 195, 0)
        buf = BytesIO()
        Image.fromarray(rgba).save(buf, format='PNG', optimize=True)
        images[name] = 'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode('ascii')
    return {'bounds': [[lat[0], lon[0]], [lat[1], lon[1]]], 'images': images}


def parent_geojson(meta, summaries):
    xmin, ymin, xmax, ymax = meta['bounds_projected']
    size = meta.get('cell_size_m', 1000)
    transformer = Transformer.from_crs(meta.get('crs', 'EPSG:26917'), 'EPSG:4326', always_xy=True)
    features = []
    for item in summaries:
        left, top = xmin + item['col'] * size, ymax - item['row'] * size
        xy = [(left, top), (left + size, top), (left + size, top - size), (left, top - size), (left, top)]
        coordinates = [list(transformer.transform(x, y)) for x, y in xy]
        features.append({'type': 'Feature', 'properties': item,
                         'geometry': {'type': 'Polygon', 'coordinates': [coordinates]}})
    return {'type': 'FeatureCollection', 'features': features}


def make_figure(run, payload):
    with TemporaryDirectory(prefix='rez-screened-figure-') as temp:
        os.environ['MPLCONFIGDIR'] = temp
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        from matplotlib.colors import ListedColormap
        from matplotlib.patches import Patch
        from matplotlib.colors import to_rgb

        fig, axes = plt.subplots(2, 3, figsize=(15, 11), facecolor='#f5f8fa')
        for row_index, technology in enumerate(['wind', 'solar']):
            data = payload[technology]
            meta = data['table']['metadata']
            with rasterio.open(run / technology / 'status.tif') as ds:
                status = ds.read(1)
            with rasterio.open(run / technology / 'node_labels.tif') as ds:
                nodes = ds.read(1)
            bounds = meta['bounds_projected']
            extent = [bounds[0]/1000, bounds[2]/1000, bounds[1]/1000, bounds[3]/1000]
            for col_index, stage in enumerate(['screening', 'geographic', 'two_stage']):
                ax = axes[row_index, col_index]
                if stage == 'screening':
                    ax.imshow(status, cmap=ListedColormap(['white', '#c54d4c', '#e1a937', '#42946f']),
                              vmin=0, vmax=3, extent=extent, interpolation='nearest')
                else:
                    ax.imshow(np.where(status == 3, 0, status),
                              cmap=ListedColormap(['#edf3f5', '#ead3d2', '#f2e3bd']),
                              vmin=0, vmax=2, extent=extent, interpolation='nearest')
                    labels = data['clustering'].get('models', {}).get(stage, {}).get('labels', [])
                    if labels:
                        lookup = np.asarray([0, *labels], dtype='int32')
                        labelled = lookup[nodes]
                        masked = np.ma.masked_where(nodes == 0, (labelled - 1) % len(COLORS))
                        ax.imshow(masked, cmap=ListedColormap(COLORS), vmin=0, vmax=len(COLORS)-1,
                                  extent=extent, interpolation='nearest')
                    else:
                        ax.text(.5, .5, 'No candidate land\nin the saved regional screen',
                                ha='center', va='center', transform=ax.transAxes, fontsize=13,
                                color='#223e51', bbox={'facecolor':'white', 'alpha':.94, 'edgecolor':'#c4d0d8', 'pad':11})
                stage_title = {'screening': '1 · Screening', 'geographic': '2 · Geographic groups', 'two_stage': '3 · Feature groups'}[stage]
                groups = len(set(data['clustering'].get('models', {}).get(stage, {}).get('labels', [])))
                title = technology.title() + ' · ' + stage_title
                if stage != 'screening':
                    title += f' ({groups:,})'
                ax.set_title(title, fontsize=12, color='#123c5c', fontweight='bold', pad=10)
                ax.set_xlabel('Easting (km)', fontsize=9)
                if col_index == 0:
                    ax.set_ylabel('Northing (km)', fontsize=9)
                ax.tick_params(labelsize=8)
                for spine in ax.spines.values():
                    spine.set_color('#bdcbd5')
        fig.suptitle('Filter first, then group by geography and features', fontsize=21,
                     fontweight='bold', color='#123c5c', y=.97)
        fig.text(.5, .931, meta.get('study_name','Wellington–Dufferin') + ' test window · separate wind and solar screens · saved public data',
                 ha='center', color='#506879', fontsize=11)
        fig.legend(handles=[Patch(color='#c54d4c', label='Excluded'), Patch(color='#e1a937', label='Uncertain'),
                            Patch(color='#42946f', label='Potentially buildable under the regional screen')],
                   loc='lower center', bbox_to_anchor=(.5, .055), ncol=3, frameon=False, fontsize=10)
        fig.text(.5, .032, 'Cluster colours identify groups only. Excluded and uncertain land is not clustered; no gaps are filled.',
                 ha='center', color='#506879', fontsize=10)
        fig.text(.5, .014, '20 m analysis pixels retain native source limits; they do not establish exact clearance. Candidates require site-level verification.',
                 ha='center', color='#506879', fontsize=9)
        fig.subplots_adjust(left=.065, right=.98, top=.885, bottom=.13, hspace=.23, wspace=.17)
        fig.savefig(run / 'Screened Clustering Comparison.png', dpi=150, facecolor=fig.get_facecolor())
        plt.close(fig)


CSS = '''
:root{font-family:Arial,Helvetica,sans-serif;color:#243e51;background:#eef3f6}*{box-sizing:border-box}body{margin:0!important;font-family:Arial,Helvetica,sans-serif!important}header{position:relative;z-index:1000;background:#fff;height:86px;padding:15px 22px;border-bottom:4px solid #123c5c}h1{font-size:23px;margin:0 0 7px;color:#123c5c}header p{font-size:13px;color:#5b7180;margin:0}aside{position:absolute;top:86px;bottom:0;left:0;width:350px;padding:18px;background:white;overflow:auto;border-right:1px solid #cad5de;z-index:600}#map_rez_screened{position:absolute!important;top:86px!important;left:350px!important;width:calc(100% - 350px)!important;height:calc(100% - 86px)!important;background:#e3eaee}h2{font-size:17px;color:#123c5c;margin:21px 0 10px}h3{font-size:14px;color:#123c5c;margin:14px 0 8px}p,li{font-size:13px;line-height:1.5}p{margin:8px 0 12px}a{color:#006d91}label{display:block;font-size:13px;font-weight:bold;margin:12px 0 5px}select{width:100%;padding:9px;border:1px solid #adbfcc;border-radius:5px;background:white;color:#243e51;font-size:14px}button{cursor:pointer;padding:8px 10px;border:1px solid #b9cbd6;border-radius:5px;background:#eff5f8;color:#234b65;font-size:12px}button:focus-visible,select:focus-visible,summary:focus-visible{outline:3px solid #dfa939;outline-offset:2px}button:disabled,select:disabled{cursor:default;opacity:.5}.muted{font-size:12px;color:#617787}.notice{background:#edf4f8;border-left:4px solid #397da5;padding:10px;font-size:13px;line-height:1.5}.warning{background:#fbf4e7;border-left-color:#c09136}.empty{border:1px solid #e2c78e;background:#fff9eb;padding:12px;border-radius:6px}.empty strong{display:block;margin-bottom:5px}table{border-collapse:collapse;width:100%;font-size:12px;margin:9px 0 13px;table-layout:fixed}th,td{padding:6px 3px;text-align:left;vertical-align:top;border-bottom:1px solid #e3e9ee;overflow-wrap:break-word}td:first-child{width:59%}td:last-child{font-variant-numeric:tabular-nums}details{margin-top:15px;padding-top:12px;border-top:1px solid #dce5eb}summary{cursor:pointer;color:#163f5c;font-size:14px;font-weight:bold}ol,ul{padding-left:19px}li{margin:8px 0}.metrics{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin:12px 0}.metric{padding:10px;background:#f3f7f9;border-radius:5px;font-size:11px;color:#5c7383}.metric strong{display:block;color:#123c5c;font-size:19px;margin-bottom:3px}.links a{display:block;margin:9px 0;font-size:13px}.legend{position:absolute;z-index:700;bottom:25px;left:calc(350px + (100% - 350px)/2);transform:translateX(-50%);max-width:calc(100% - 400px);width:max-content;background:#ffffffef;border:1px solid #bcccd7;border-radius:7px;box-shadow:0 2px 9px #1232;padding:0;margin:0}.legend>summary{padding:9px 13px;font-size:12px;white-space:nowrap}.legend-items{display:flex;flex-wrap:wrap;gap:7px 15px;padding:0 13px 10px;font-size:12px;max-width:660px}.legend-item{display:flex;align-items:center;gap:6px}.swatch{display:inline-block;width:13px;height:13px;border-radius:3px;flex-shrink:0}.leaflet-tooltip{font:12px/1.45 Arial,Helvetica,sans-serif;max-width:340px;white-space:normal}.leaflet-control-layers{font-size:12px!important}.leaflet-bottom.leaflet-left{margin-bottom:2px}#google-brand{display:none;position:fixed;left:365px;bottom:9px;z-index:650;pointer-events:none}#google-brand img{height:20px;width:auto}.step-line{font-size:12px;color:#557080;margin:12px 0;padding:10px 0;border-bottom:1px solid #dce5eb}.image-link img{width:100%;border:1px solid #d6e0e7}.action-row{display:flex;gap:8px;margin-top:11px}.stage-caption{min-height:53px}.checklabel{font-weight:normal;display:flex;gap:7px;align-items:center}.selected-note{padding:8px;background:#eff4f7;border-radius:4px;font-size:12px}
@media(max-width:800px){header{height:99px;padding:12px}h1{font-size:19px}header p{font-size:11px}aside{top:99px;bottom:52%;width:100%;border-right:0;border-bottom:1px solid #c4d2db}#map_rez_screened{top:48%!important;left:0!important;width:100%!important;height:52%!important}.legend{left:50%;max-width:calc(100% - 90px);bottom:25px}.legend-items{max-width:380px;font-size:11px}#google-brand{left:12px!important}.leaflet-tooltip{max-width:260px}}
'''


SCRIPT = r'''
const P=__PAYLOAD__;
const viewer=map_rez_screened;
const technology=document.getElementById('technology'), stage=document.getElementById('stage'), groups=document.getElementById('groups');
const geographicFilter=document.getElementById('geographic-filter');
const restrictionControl=document.getElementById('restrictions');
const esc=v=>String(v??'Not reported').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const number=(v,d=3)=>Number(v).toLocaleString(undefined,{maximumFractionDigits:d});
const colour=id=>P.colors[(Number(id)-1)%P.colors.length];
const active=()=>P.technologies[technology.value];
const model=()=>stage.value==='screening'?'two_stage':stage.value;
let statusLayer,parentLayer,fragmentLayer,zoneLayer,highlightLayer;
let selectedNode=null;
const initial=P.technologies.solar.screening.bounds;
const fullBounds=L.latLngBounds(initial);
viewer.fitBounds(fullBounds,{padding:[16,16]});
L.control.zoom({position:'bottomright'}).addTo(viewer);
viewer.createPane('screening');viewer.getPane('screening').style.zIndex=390;
viewer.createPane('fragments');viewer.getPane('fragments').style.zIndex=410;
viewer.createPane('highlights');viewer.getPane('highlights').style.zIndex=450;
function clear(layer){if(layer)viewer.removeLayer(layer);return null;}
function show(title,body){document.getElementById('selection-title').textContent=title;document.getElementById('selection').innerHTML=body;}
function value(key,v){if(v===null||v===undefined||v==='')return 'Not reported';if(typeof v==='number'){if(key.endsWith('_fraction'))return number(v*100,2)+'%';return number(v,key==='longitude'||key==='latitude'?5:3);}return esc(v);}
function tableOf(obj,keys){const defs=Object.fromEntries(active().table.columns.map(c=>[c.key,c])), fitted=new Set(Object.values(active().table.feature_groups).flat());return '<table>'+keys.filter(k=>k in obj).map(k=>'<tr><td>'+esc(defs[k]?.label||k.replaceAll('_',' '))+(defs[k]?.unit?'<br><span class="muted">'+esc(defs[k].unit)+'</span>':'')+(fitted.has(k)?'<br><span class="muted">Used for feature grouping</span>':'')+'</td><td>'+value(k,obj[k])+'</td></tr>').join('')+'</table>';}
function makeHighlight(feature){highlightLayer=clear(highlightLayer);if(feature)highlightLayer=L.geoJSON(feature,{pane:'highlights',interactive:false,style:{color:'#112f43',weight:3,fillOpacity:0}}).addTo(viewer);}
function showParent(p){selectedNode=null;groups.value='';makeHighlight(null);show(p.cell_id+' · original 1 km cell','<p>This original cell stays in the audit table. Only its potentially buildable fragments enter clustering.</p><table><tr><td>Excluded</td><td>'+number(p.excluded_fraction*100,2)+'%</td></tr><tr><td>Uncertain</td><td>'+number(p.uncertain_fraction*100,2)+'%</td></tr><tr><td>Potentially buildable</td><td>'+number(p.potential_fraction*100,2)+'%</td></tr><tr><td>Candidate area</td><td>'+number(p.potential_area_km2,4)+' km²</td></tr><tr><td>Retained fragments</td><td>'+number(p.node_count,0)+'</td></tr></table><p class="muted">Shares describe sampled regional screening categories. Uncertain land is not treated as cleared.</p>');}
function showNode(index){const d=active(),r=d.table.rows[index];if(!r)return;selectedNode=index;const geo=d.clustering.models.geographic?.labels[index], feature=d.clustering.models.two_stage?.labels[index];geographicFilter.value=String(geo);populateGroups();groups.value=String(stage.value==='geographic'?geo:feature);makeHighlight(d.cells.features[index]);let body='<p class="selected-note">Geographic group <strong>'+esc(geo)+'</strong> → feature group <strong>'+esc(feature)+'</strong></p><p><strong>'+number(r.area_km2,4)+' km²</strong> retained from '+esc(r.parent_cell_id)+'. Attributes below describe this fragment.</p>';
const keys=['municipality','wind_host_record','wind_unwilling_fraction','wind_mean_mps','solar_ghi_kwh_m2_day','slope_mean_deg','lc_agriculture_fraction','lc_forest_fraction','lc_shrub_grass_bare_fraction','water_fraction','wetlands_fraction','protected_fraction','built_up_fraction','building_footprint_fraction','road_density_km_per_km2','road_length_km','soil_cli1_dominant_polygon','historic_agri_prime_fraction','nearest_hydro_lines_km','nearest_hydro_sites_km'];if(['water_fraction','wetlands_fraction','protected_fraction','built_up_fraction','building_footprint_fraction'].some(k=>(r[k]||0)>0)||(r.road_length_km||0)>0)body+='<div class="notice warning">'+esc(d.scenario?.overlap_warning||'Public inventories overlap this sampled fragment; review the original source geometry and screening rules.')+'</div>';body+=tableOf(r,keys)+'<p class="muted">A candidate fragment passed the saved regional screen. It is not an approved site, a parcel boundary or a generation estimate.</p><details><summary>All retained attributes</summary>'+tableOf(r,d.table.columns.map(c=>c.key))+'</details>';show(r.cell_id,body);}
function groupSummaries(){return active().clustering.cluster_summaries?.[model()]||[];}
function populateGroups(){let summaries=groupSummaries();if(stage.value==='two_stage')summaries=geographicFilter.value?summaries.filter(s=>Number(s.geographic_group_id)===Number(geographicFilter.value)):[];groups.innerHTML='<option value="">Choose a group to inspect</option>'+summaries.map(s=>'<option value="'+s.cluster_id+'">Group '+s.cluster_id+' · '+number(s.area_km2??s.eligible_area_km2,3)+' km²</option>').join('');groups.disabled=!summaries.length;}
function showGroup(id,zoom=true){const d=active(),s=groupSummaries().find(s=>Number(s.cluster_id)===Number(id));if(!s)return;selectedNode=null;const f=d.zones.features.find(f=>f.properties.model_id===model()&&Number(f.properties.cluster_id)===Number(id));makeHighlight(f);if(f&&zoom)viewer.fitBounds(L.geoJSON(f).getBounds(),{padding:[35,35],maxZoom:14});const area=s.area_km2??s.eligible_area_km2;let body='<p><i class="swatch" style="background:'+colour(id)+'"></i> <strong>'+number(area,4)+' km²</strong> of retained candidate land.</p><p>'+number(s.node_count??s.cell_count??s.fragment_count??0,0)+' fragments. Group IDs and colours are arbitrary.</p>';
if(s.geographic_group_id!==undefined)body+='<p>Within geographic group '+esc(s.geographic_group_id)+'.</p>';if(s.n_components!==undefined)body+='<p>'+number(s.n_components,0)+' connected patch'+(s.n_components===1?'':'es')+'.</p>';body+='<p class="muted">Area-weighted means describe retained land. They do not establish project permission or available grid capacity.</p>';body+=tableOf(s.means||s.area_weighted_means||{},['wind_mean_mps','solar_ghi_kwh_m2_day','slope_mean_deg','lc_agriculture_fraction','lc_forest_fraction','lc_shrub_grass_bare_fraction','water_fraction','wetlands_fraction','protected_fraction','built_up_fraction','building_footprint_fraction','road_density_km_per_km2','historic_agri_prime_fraction','nearest_hydro_lines_km','nearest_hydro_sites_km']);show((model()==='geographic'?'Geographic':'Feature')+' group '+id,body);}
function redraw(){const d=active();statusLayer=clear(statusLayer);parentLayer=clear(parentLayer);fragmentLayer=clear(fragmentLayer);zoneLayer=clear(zoneLayer);highlightLayer=clear(highlightLayer);selectedNode=null;
const isScreen=stage.value==='screening',labels=d.clustering.models[model()]?.labels||[];restrictionControl.disabled=isScreen;
if(isScreen||restrictionControl.checked)statusLayer=L.imageOverlay(d.screening.images[isScreen?'all':'restrictions'],d.screening.bounds,{pane:'screening',opacity:isScreen?.78:.48,interactive:false}).addTo(viewer);
parentLayer=L.geoJSON(d.parents,{style:{color:'#000',weight:0,opacity:0,fillOpacity:0},onEachFeature:(f,l)=>{l.on('click',e=>{L.DomEvent.stopPropagation(e);showParent(f.properties);});}}).addTo(viewer);
fragmentLayer=L.geoJSON(d.cells,{pane:'fragments',style:f=>{const i=d.index[f.properties.cell_id];return {color:isScreen?'#276950':'#304d62',weight:isScreen?.3:.45,opacity:.65,fillColor:isScreen?'#42946f':colour(labels[i]),fillOpacity:isScreen?.12:.58};},onEachFeature:(f,l)=>{const i=d.index[f.properties.cell_id],r=d.table.rows[i];l.bindTooltip(esc(r.cell_id)+'<br>'+number(r.area_km2,4)+' km² candidate fragment'+(isScreen?'':'<br>Group '+esc(labels[i])),{sticky:true,direction:'top'});l.on('click',e=>{L.DomEvent.stopPropagation(e);showNode(i);});}}).addTo(viewer);
if(!isScreen)zoneLayer=L.geoJSON({type:'FeatureCollection',features:d.zones.features.filter(f=>f.properties.model_id===stage.value)},{pane:'highlights',interactive:false,style:{color:'#213b50',weight:1.3,opacity:.9,fill:false}}).addTo(viewer);
const areas=d.table.metadata.screening_area_km2;const candidate=areas.potential;const summaries=groupSummaries();const geographicSummaries=d.clustering.cluster_summaries?.geographic||[];geographicFilter.innerHTML='<option value="">Choose a geographic group first</option>'+geographicSummaries.map(s=>'<option value="'+s.cluster_id+'">Geographic group '+s.cluster_id+' · '+number(s.area_km2,2)+' km²</option>').join('');geographicFilter.disabled=!geographicSummaries.length;document.getElementById('geographic-filter-control').hidden=stage.value!=='two_stage';populateGroups();document.getElementById('group-control').hidden=isScreen;
document.getElementById('model-stats').innerHTML='<div class="metrics"><div class="metric"><strong>'+number(candidate,3)+'</strong>candidate km²</div><div class="metric"><strong>'+number(d.table.rows.length,0)+'</strong>retained fragments</div></div>'+(isScreen?'<p class="muted">Excluded: '+number(areas.excluded,2)+' km² · Uncertain: '+number(areas.uncertain,2)+' km².</p>':'<p><strong>'+summaries.length.toLocaleString()+' '+(stage.value==='geographic'?'geographic':'feature')+' groups</strong><br><span class="muted">Only candidate land is included. Group counts follow the tested settings and disconnected patches.</span></p>');
const caption=isScreen?'Review excluded, uncertain and potentially buildable land before any grouping.':stage.value==='geographic'?'Stage 1 uses coordinate-only K-means for broad local groups. One group can contain separated patches; gaps remain blank.':'Stage 2 groups similar features within each geographic group and connected patch. Every final feature group stays connected.';document.getElementById('stage-caption').textContent=caption;
document.getElementById('legend-items').innerHTML='<span class="legend-item"><i class="swatch" style="background:#c54d4c"></i>Excluded · outside clustering</span><span class="legend-item"><i class="swatch" style="background:#e1a937"></i>Uncertain · outside clustering</span>'+(isScreen?'<span class="legend-item"><i class="swatch" style="background:#42946f"></i>Potentially buildable</span>':'<span class="legend-item"><i class="swatch" style="background:linear-gradient(90deg,#3275b5,#bd6638,#7752a8)"></i>Groups · colours identify membership</span>');
const diagnostic=d.clustering.diagnostics;document.getElementById('diagnostics').innerHTML='<p><strong>In this test:</strong> '+number(diagnostic.connected_component_count,0)+' separate candidate patches before grouping; largest patch '+number(diagnostic.largest_patch_km2,4)+' km². Final feature groups are research subdivisions, not project counts.</p>'+(diagnostic.comparison?'<p class="muted">Compared with feature clustering without the geographic first stage, partition agreement is '+number(diagnostic.comparison.adjusted_rand_vs_two_stage,3)+' (1 means identical membership). This measures sensitivity, not accuracy.</p>':'');
document.getElementById('technology-files').innerHTML=d.links.map(l=>'<a href="'+esc(l.href)+'">'+esc(l.title)+'</a>').join('');
if(!d.table.rows.length){show('No candidate land in this test window','<div class="empty"><strong>'+technology.options[technology.selectedIndex].text+' has no potentially buildable fragments in the saved regional screen.</strong><p>Excluded and uncertain land remains visible. No geographic or feature clusters are created.</p></div><p>This is the result for this study window and these saved screening rules. It does not establish that all of Ontario lacks suitable '+technology.value+' locations.</p><p class="muted">Click any original 1 km cell to inspect its screening shares. Missing or uncertain evidence is not converted to eligibility.</p>');}else show('Click candidate land to inspect it','<p>Hover over a retained fragment for its ID and area. Click it for its recalculated attributes and both group assignments.</p><p class="muted">Click excluded or uncertain land for the original 1 km cell’s screening shares.</p>');
}
for(const d of Object.values(P.technologies)){d.index=Object.fromEntries(d.table.rows.map((r,i)=>[r.cell_id,i]));}
technology.onchange=redraw;stage.onchange=redraw;restrictionControl.onchange=redraw;geographicFilter.onchange=populateGroups;groups.onchange=()=>{if(groups.value)showGroup(Number(groups.value));};document.getElementById('reset').onclick=()=>viewer.fitBounds(fullBounds,{padding:[16,16]});
viewer.on('baselayerchange',e=>{document.getElementById('google-brand').style.display=e.name==='Google Satellite'?'block':'none';});
redraw();
'''


def build(run):
    run = Path(run).resolve()
    technologies = {}
    for technology in ['wind', 'solar']:
        folder = run / technology
        table = load(folder / 'location_table.json')
        cells = load(folder / 'cells.geojson')
        clustering = load(folder / 'clustering.json')
        zones = load(folder / 'clusters.geojson')
        rows = table['rows']
        by_id = {f['properties']['cell_id']: f for f in cells['features']}
        if len(by_id) != len(rows):
            raise ValueError('Fragment table and geometry counts disagree')
        # Stable row order is essential for attribute/model lookup.
        cells['features'] = [by_id[r['cell_id']] for r in rows]
        for model_id in ['geographic', 'two_stage']:
            labels = clustering.get('models', {}).get(model_id, {}).get('labels', [])
            if len(labels) != len(rows):
                raise ValueError(f'{technology}/{model_id}: incomplete row assignments')
        links = screening_links(run, table['metadata'])
        for filename, title in [('Location Clusters.csv', 'Candidate fragments and group IDs (CSV)'),
                                ('Cluster Summary.csv', 'Group areas and area-weighted summaries (CSV)'),
                                ('Candidate Locations.csv', 'Recalculated candidate attributes (CSV)'),
                                ('Parent Screening Audit.csv', 'Screening shares for all original cells (CSV)'),
                                ('Column Dictionary.csv', 'Attribute definitions and public sources'),
                                ('parent_summary.json', 'All original cells and screening shares'),
                                ('clustering.json', 'Recorded clustering settings and results')]:
            if (folder / filename).exists():
                links.append({'href': technology + '/' + filename.replace(' ', '%20'), 'title': title})
        technologies[technology] = {'table': table, 'cells': cells, 'clustering': clustering,
                                    'zones': zones, 'parents': parent_geojson(table['metadata'], load(folder/'parent_summary.json')['rows']),
                                    'screening': screening_images(folder/'status.tif'), 'links': links, 'scenario':scenario_notes(table['metadata'])}
    make_figure(run, technologies)
    study_meta = technologies['solar']['table']['metadata']
    study_name = study_meta.get('study_name','Wellington–Dufferin')
    bounds = study_meta['bounds_projected']
    centre_lon, centre_lat = Transformer.from_crs(study_meta['crs'],4326,always_xy=True).transform(
        (bounds[0]+bounds[2])/2,(bounds[1]+bounds[3])/2)
    m = folium.Map(location=[centre_lat,centre_lon], zoom_start=9, tiles=None, prefer_canvas=True, zoom_control=False)
    m._id = 'rez_screened'
    m.default_js = []
    m.default_css = []
    figure = m.get_root()
    figure._id = 'rez_screened_figure'
    leaflet_css = re.sub(r'''url\((["']?)(images/[^)"']+)\1\)''',
                         lambda match: 'url(' + data_url('assets/vendor/' + match.group(2)) + ')',
                         (ROOT/'assets/vendor/leaflet.css').read_text())
    figure.header.add_child(Element('<style>'+leaflet_css+'</style>'))
    figure.header.add_child(Element('<script>'+(ROOT/'assets/vendor/leaflet.js').read_text().split('//# sourceMappingURL=')[0]+'</script>'))
    for index, base in enumerate(load(ROOT/'data/basemaps.json')):
        url = base['template']
        if base.get('provider') == 'carto':
            url += '?key=' + carto_browser_key()
        tile = folium.TileLayer(tiles=url, name=base['title'], attr=base['credit'],
                                max_native_zoom=base.get('maxNativeZoom', 19), max_zoom=19,
                                show=bool(base.get('default')), overlay=False)
        tile._id = 'screened_base_' + str(index)
        tile.add_to(m)
    control = folium.LayerControl(position='topright', collapsed=True)
    control._id = 'screened_basemaps'
    control.add_to(m)
    figure.header.add_child(Element('<meta name="viewport" content="width=device-width,initial-scale=1"><title>REZ screened clustering — '+escape(study_name)+'</title><style>'+CSS+'</style>'))
    links = ''
    for filename, title in [('Screened Clustering Comparison.png', 'Open the three-stage comparison figure'),
                            ('independent_verification.json', 'Verification results'), ('source_manifest.json', 'Public-source record'),
                            ('run.json', 'Saved run record')]:
        if filename == 'run.json' or (run/filename).exists():
            links += '<a href="'+filename.replace(' ', '%20')+'">'+title+'</a>'
    html = '''<header><h1>REZ screened clustering · __STUDY_NAME__</h1><p>Filter first → geographic groups → feature groups · Wind and solar separately · Public-data test case</p></header>
<aside><div class="notice"><strong>Candidate land is filtered before grouping.</strong> Excluded and uncertain land stays outside the clustering calculation. Results support further investigation, not project approval.</div>__SCENARIO_NOTICE__
<label for="technology">Technology</label><select id="technology"><option value="solar" selected>Ground-mounted solar</option><option value="wind">Onshore wind</option></select>
<label for="stage">Method stage</label><select id="stage"><option value="screening">1 · Screening categories</option><option value="geographic">2 · Geographic groups</option><option value="two_stage" selected>3 · Feature groups</option></select>
<p id="stage-caption" class="muted stage-caption"></p><div id="model-stats"></div>
<div id="group-control"><div id="geographic-filter-control"><label for="geographic-filter">Filter the group list by geography</label><select id="geographic-filter"></select><p class="muted">This filters the list below; the map keeps the full study window.</p></div><label for="groups">Inspect a group</label><select id="groups"></select></div>
<label class="checklabel"><input id="restrictions" type="checkbox" checked> Show excluded and uncertain backdrop</label>
<div class="action-row"><button id="reset">Show whole study window</button></div>
<h2 id="selection-title">Inspect a location</h2><div id="selection"></div>
<details open><summary>How this test works</summary><p>__POPULATION__</p><p>A partly eligible cell becomes one or more connected candidate fragments. Measurements are recalculated on those retained footprints. Outlines never fill excluded gaps.</p><p>Coordinate-only K-means forms broad geographic groups. These may contain separated patches. The second stage splits by connected patch and groups similar features within it; every final feature group is connected. Cluster numbers are identifiers, not rankings.</p>__ORIGINAL_LINK__</details>
<details><summary>How to explain the method</summary><ol><li><strong>Filter:</strong> take potentially buildable pixels from the saved wind or solar regional screen. Keep excluded and uncertain categories visible for audit.</li><li><strong>Measure:</strong> build connected fragments within the original 1 km cells and calculate attributes over their retained land.</li><li><strong>Group geographically:</strong> use projected coordinates in area-weighted K-means to form __GEOG__ broad local groups when enough fragments exist. They may contain disconnected patches.</li><li><strong>Group by features:</strong> within each geographic group and connected patch, use area-weighted Ward clustering. Patches with at least __MIN_FRAG__ fragments are split into __SUBGROUPS__ groups; smaller patches remain one. All final groups stay connected.</li><li><strong>Review:</strong> inspect fragment areas, group summaries, exclusions and sensitivity. These groups do not estimate energy production, connection headroom or economic value.</li></ol><div id="diagnostics"></div><p class="muted">The geographic group count and feature split are test settings, not optimized REZ counts. Many separate candidate patches can produce many final groups.</p></details>
<details><summary>What the screening means</summary><p><strong>Excluded:</strong> the saved regional study rules identify a conflict. <strong>Uncertain:</strong> unresolved evidence remains. <strong>Potentially buildable:</strong> no mapped regional conflict in this screen, with site-level checks still outstanding.</p><p>Wind and solar use separate masks. The dated unwilling-wind municipality list is a wind study exclusion and does not establish a municipality’s solar position.</p>__RESOLUTION__<p>__BOUNDARY_NOTE__</p></details>
<details><summary>Source and model limits</summary><p>Only retained public datasets are used. Source dates and inventories vary. No mapped building does not prove vacancy, and a mapped line or station does not prove grid capacity.</p><p>Numeric measurements are standardized using retained area weights before feature clustering. Soil classes remain categories. Feature choices, family balancing and group-size settings are research assumptions; excluded land cannot be made eligible by an attractive average.</p><p>Disconnected patches remain separate in the final feature stage. Colour palettes may repeat when there are many groups; the group ID in the inspector is authoritative.</p></details>
<h2>Review files</h2><div id="technology-files" class="links"></div><div class="links">__LINKS__</div><a class="image-link" href="Screened%20Clustering%20Comparison.png"><img src="Screened%20Clustering%20Comparison.png" alt="Wind and solar screening, geographic grouping and feature grouping"></a><p class="muted">Analysis and geometry are embedded in this HTML. Live basemap tiles need internet access; the White basemap works without it.</p>
</aside><details id="legend" class="legend" open><summary>Legend · collapse to make more room</summary><div id="legend-items" class="legend-items"></div></details>'''.replace('__LINKS__', links)
    if study_meta.get('study_config'):
        population = (f"This separate study contains {study_meta['parent_cell_count']:,} kilometre-square parent cells. "
                      'Excluded and uncertain land is removed before measurements and clustering; no locations from the earlier study are reused.')
        original_link = ''
    else:
        population = (f"The original prototype grouped all {study_meta['parent_cell_count']:,} kilometre-square cells, including excluded locations. "
                      'This version first removes excluded and uncertain land from the candidate population.')
        original_link = '<a href="../2026-11-25-wellington-dufferin-01/REZ%20Clustering%20Prototype.html">Open the original unfiltered prototype</a>'
    html = html.replace('__STUDY_NAME__',escape(study_name)).replace('__POPULATION__',escape(population)).replace('__ORIGINAL_LINK__',original_link)
    resolution_html = ''.join('<p><strong>' + name.title() + ':</strong> ' + escape(resolution_description(data['table']['metadata'])) + '</p>'
                              for name, data in technologies.items())
    notes=technologies['solar']['scenario']
    notice='<div id="scenario-note" class="notice warning"><strong>Rules in this comparison.</strong> '+escape(notes['notice'])+'</div>' if notes['active'] else ''
    html=html.replace('__SCENARIO_NOTICE__',notice).replace('__BOUNDARY_NOTE__',escape(notes['boundary_note']))
    html = html.replace('__RESOLUTION__', resolution_html)
    settings = technologies['solar']['clustering']['metadata']['settings']
    html = html.replace('__GEOG__', str(settings['geographic_groups_requested'])).replace('__MIN_FRAG__', str(settings['minimum_fragments_for_feature_split'])).replace('__SUBGROUPS__', str(settings['feature_subgroups_per_connected_patch']))
    google_logo = base64.b64encode((ROOT/'assets/vendor/google-maps-logo.png').read_bytes()).decode('ascii')
    html += '<div id="google-brand"><img alt="Google Maps" src="data:image/png;base64,' + google_logo + '"></div>'
    figure.html.add_child(Element(html))
    payload = json.dumps({'technologies': technologies, 'colors': COLORS}, ensure_ascii=False, separators=(',', ':'), allow_nan=False).replace('<', '\\u003c')
    script = SCRIPT.replace('__PAYLOAD__', payload)
    page = figure.render().replace('</html>', '<script>' + script + '</script>\n</html>')
    destination = run / 'REZ Screened Clustering.html'
    destination.write_text(page)
    print(destination, flush=True)
    return destination


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', required=True, type=Path)
    build(parser.parse_args().run)
