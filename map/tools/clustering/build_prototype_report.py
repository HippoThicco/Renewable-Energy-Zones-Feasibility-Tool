"""Build a local Folium research viewer and presentation figure from verified outputs."""
from __future__ import annotations
import argparse
import base64
from html import escape
import json
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

import folium
from branca.element import Element
import numpy as np

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from build_map import carto_browser_key, data_url

COLORS=['#3476b8','#c76a36','#6b58a6','#4c9483','#b54e83','#8c8941','#845c47','#48a1b7','#9b719f','#bf9843','#607a9a','#ba6c6c','#6c9770','#777777']

def load(p):return json.loads(p.read_text())

def make_figure(run,table,clusters):
    with TemporaryDirectory(prefix='rez-cluster-fonts-') as tmp:
        os.environ['MPLCONFIGDIR']=tmp
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        from matplotlib.colors import ListedColormap,BoundaryNorm
        from matplotlib.patches import Patch
        meta=table['metadata'];h,w=meta['height'],meta['width']
        fig,axs=plt.subplots(1,2,figsize=(15,9),facecolor='#f4f7fa')
        for ax,model,title in zip(axs,['kmeans_k10','ward_k10'],['Similarity only · K-means','Similarity + neighbouring edges · Ward']):
            a=np.array(clusters['models'][model]['labels']).reshape(h,w)
            ax.imshow(a,cmap=ListedColormap(COLORS[:10]),norm=BoundaryNorm(np.arange(.5,11.5),10),
                      extent=[meta['bounds_projected'][0]/1000,meta['bounds_projected'][2]/1000,meta['bounds_projected'][1]/1000,meta['bounds_projected'][3]/1000],interpolation='nearest')
            ax.set_title(title,fontsize=15,pad=14,fontweight='bold',color='#163c58')
            ax.set_xlabel('Easting (km, UTM zone 17N)');ax.set_ylabel('Northing (km)')
            ax.grid(False)
            for spine in ax.spines.values():spine.set_color('#b9c8d4')
        fig.suptitle('From location attributes to connected research zones',fontsize=21,fontweight='bold',color='#123c5c',y=.965)
        fig.text(.5,.915,'Wellington–Dufferin study window and neighbours · 3,960 cells · 1 km grid · 7 feature families',ha='center',fontsize=11,color='#486174')
        fig.legend(handles=[Patch(color=COLORS[i],label=str(i+1)) for i in range(10)],loc='lower center',bbox_to_anchor=(.5,.085),ncol=10,title='Group IDs are arbitrary within each method; matching colours do not imply matching zones.',frameon=False)
        km=clusters['models']['kmeans_k10']['metrics'];ward=clusters['models']['ward_k10']['metrics']
        fig.text(.5,.046,f"Same retained locations and attributes. K-means: {km['spatial_components_total']} geographic pieces. Spatial Ward: {ward['spatial_components_total']} connected zones.",ha='center',fontsize=11,color='#163c58')
        fig.text(.5,.019,'Research grouping only: colours do not indicate permission, generation potential or buildable land. Water and exclusions remain inside the dataset.',ha='center',fontsize=10,color='#526777')
        fig.subplots_adjust(left=.06,right=.98,top=.86,bottom=.23,wspace=.18)
        fig.savefig(run/'Clustering Comparison.png',dpi=160,facecolor=fig.get_facecolor())
        plt.close(fig)

def build(run):
    table=load(run/'location_table.json');clusters=load(run/'clustering.json')
    cells=load(run/'cells.geojson');zones=load(run/'clusters.geojson')
    make_figure(run,table,clusters)
    meta=table['metadata']
    centre=[np.mean([r['latitude'] for r in table['rows']]),np.mean([r['longitude'] for r in table['rows']])]
    m=folium.Map(location=centre,zoom_start=9,tiles=None,prefer_canvas=True,zoom_control=False)
    m._id='rez_cluster';m.default_js=[];m.default_css=[]
    figure=m.get_root();figure._id='rez_cluster_figure'
    leaflet_css=re.sub(r'''url\((["']?)(images/[^)"']+)\1\)''',
                       lambda m:'url('+data_url('assets/vendor/'+m.group(2))+')',
                       (ROOT/'assets/vendor/leaflet.css').read_text())
    figure.header.add_child(Element('<style>'+leaflet_css+'</style>'))
    figure.header.add_child(Element('<script>'+(ROOT/'assets/vendor/leaflet.js').read_text().split('//# sourceMappingURL=')[0]+'</script>'))
    bases=load(ROOT/'data/basemaps.json')
    for i,b in enumerate(bases):
        url=b['template']
        if b.get('provider')=='carto':url+='?key='+carto_browser_key()
        tile=folium.TileLayer(tiles=url,name=b['title'],attr=b['credit'],max_native_zoom=b.get('maxNativeZoom',19),
                             max_zoom=19,show=bool(b.get('default')),overlay=False)
        tile._id='prototype_base_'+str(i);tile.add_to(m)
    lc=folium.LayerControl(position='topright',collapsed=True);lc._id='prototype_basemaps';lc.add_to(m)
    figure.header.add_child(Element('''<meta name="viewport" content="width=device-width,initial-scale=1"><title>REZ clustering prototype — Wellington–Dufferin</title>
<style>
:root{font-family:Arial,Helvetica,sans-serif;color:#243e51;background:#f3f6f8}*{box-sizing:border-box}body{margin:0!important;font-family:Arial,Helvetica,sans-serif!important}header{height:84px;background:#fff;border-bottom:4px solid #123c5c;padding:14px 22px;position:relative;z-index:1000}h1{font-size:23px;margin:0 0 7px;color:#123c5c}header p{margin:0;font-size:13px;color:#577084}a{color:#006d91}#map_rez_cluster{position:absolute!important;top:84px!important;left:365px!important;right:0!important;bottom:0!important;width:calc(100% - 365px)!important;height:calc(100% - 84px)!important;background:#dce5e9}aside{position:absolute;top:84px;bottom:0;left:0;width:365px;background:#fff;padding:18px;overflow:auto;border-right:1px solid #cbd7df;z-index:500}h2{font-size:17px;color:#123c5c;margin:24px 0 10px}h3{font-size:14px;margin:17px 0 8px}p,li{font-size:13px;line-height:1.5}p{margin:8px 0 12px}select{width:100%;padding:9px;margin:5px 0 12px;border:1px solid #aebfcd;border-radius:5px;background:white;color:#243e51;font-size:14px}label{font-weight:bold;font-size:13px}button{cursor:pointer;border:1px solid #c1d0da;background:#f1f6f8;color:#234b65;border-radius:5px;padding:7px 9px}button.active{border:2px solid #123c5c}#legend{display:grid;grid-template-columns:repeat(5,1fr);gap:5px;margin:9px 0}#legend button{display:flex;align-items:center;gap:5px;padding:6px}i.swatch{display:inline-block;width:13px;height:13px;border-radius:3px;flex-shrink:0}.notice{padding:11px;background:#edf4f8;border-left:4px solid #3b7ea5;font-size:13px;line-height:1.5}.warning{background:#fbf5e7;border-left-color:#b18831}table{border-collapse:collapse;width:100%;font-size:12px;margin:8px 0 15px}td,th{padding:6px 4px;text-align:left;border-bottom:1px solid #e1e8ed;vertical-align:top;overflow-wrap:anywhere}td:first-child{width:62%}td:last-child{font-variant-numeric:tabular-nums}details{border-top:1px solid #dce5eb;padding:12px 0}summary{font-weight:bold;font-size:14px;cursor:pointer;color:#163c58}ul,ol{padding-left:20px}li{margin:8px 0}.muted{color:#62788a;font-size:12px}.links a{display:block;margin:10px 0;font-size:13px}.image-link{display:block;text-align:center;margin:12px 0}.image-link img{width:100%;height:auto;border:1px solid #d6e0e7}.footer{font-size:11px;color:#677d8e;padding-top:20px}.leaflet-control-layers{font-family:Arial,sans-serif!important;font-size:12px!important}.map-badge{position:absolute;right:14px;bottom:30px;max-width:320px;padding:9px 12px;background:#fffffff0;border:1px solid #c3d1db;z-index:600;border-radius:6px;font-size:12px;box-shadow:0 2px 9px #1234}.leaflet-tooltip{font-family:Arial,sans-serif;font-size:12px}@media(max-width:800px){header{height:101px;padding:12px}h1{font-size:19px}aside{top:101px;bottom:50%;width:100%;border:0}#map_rez_cluster{top:50%!important;left:0!important;width:100%!important;height:50%!important}.map-badge{display:none}}
</style>'''))
    html='''<header><h1>REZ clustering prototype</h1><p>Wellington–Dufferin study window and neighbours · 3,960 locations · 1 km grid · Public-data research · 25 November 2026</p></header>
<aside><div class="notice"><strong>These colours identify groups, not suitability.</strong> Water, developed land and unwilling wind municipalities remain in the table. Every site still needs its own screening.</div>
<h2>Explore the grouping</h2><label for="method">Grouping method</label><select id="method"><option value="ward" selected>Similar attributes + neighbouring edges</option><option value="kmeans">Similar attributes only — K-means</option></select>
<label for="count">Number of groups to test</label><select id="count"><option value="6">6 groups</option><option value="10" selected>10 groups — presentation example</option><option value="14">14 groups</option></select><p class="muted">10 is an illustrative setting, not an optimized or approved number of REZs. Group IDs are arbitrary within each method.</p><div id="model-stats"></div><div id="legend"></div><button id="reset">Show whole study window</button>
<h2 id="selection-title">Click a cell to inspect its attributes</h2><div id="selection"><p>Each square is one row in the location table. Select a numbered group above for its summary, or click the map for the original measurements.</p></div>
<details open><summary>1 · Build the location table</summary><p>We cover a 60 × 66 km rectangle with 1 km squares and retain all 3,960 cells. Each row has a stable ID, its centre coordinates, measurements, public-source context and separate existing wind/solar screening fractions.</p><p>Within each square, we sample the native wind, slope, land-cover and screening grids at 2,500 evenly spaced points, 20 m apart. Their averages and category shares estimate the cell's characteristics. This avoids misleading averages from differently aligned source grids.</p><p>Mapped polygon overlaps are combined before area is measured, so overlapping building inventories are not double-counted. Solar is sampled from its native annual pixel at the cell centre.</p><p class="warning notice">The 20 m sampling step and 1 km rows do not increase source precision. Solar is approximately 10 km resolution. Soil capability, observed crops and historical agricultural designations are different attributes.</p></details>
<details><summary>2 · Make measurements comparable</summary><p>We retain the original values in the table and create a separate analysis matrix. Numeric values are centred and scaled; soil classes are separate categories, not numbers to average. Constant columns are omitted and missingness is recorded.</p><p>The seven families are resources, terrain, land cover, development, municipal records, agriculture and grid geography. Each family receives equal overall influence in this prototype. This is an experimental similarity assumption, not a suitability score.</p><p>Coordinates establish cell adjacency; they are not silently added as another weighted attribute. Existing red/amber/green screening fractions are withheld from the clustering inputs.</p></details>
<details><summary>3 · Compare two grouping methods</summary><p>K-means groups locations with similar measurements, even when they are far apart. Spatial Ward starts from individual cells and joins similar neighbouring groups. The four shared edges of a square define its neighbours.</p><p>We test 6, 10 and 14 groups using the same prepared attributes. No water, built-up or unwilling-municipality rows are discarded. Zone polygons follow the union of the member squares; no outline is drawn across gaps to make a zone appear connected.</p></details>
<details><summary>4 · Check whether the results make sense</summary><div id="findings"></div><p>Connected boundaries can be less uniform in their attributes. A high similarity metric does not validate development feasibility. Review representative cells, unusually large/small zones and sensitivity before choosing a method.</p><a class="image-link" href="Clustering%20Comparison.png" target="_blank"><img src="Clustering%20Comparison.png" alt="Comparison of similarity-only and connected grouping"></a><p class="muted">The two maps use arbitrary group IDs; matching colours across methods do not indicate equivalent groups.</p></details>
<details><summary>5 · What comes next</summary><p>Review this prototype with Elyas, agree which attributes and influence assumptions are appropriate, and compare additional resolutions or spatial methods. Existing local exclusions and review conditions remain explicit when assessing land within each zone.</p><p>Renewable output, engineering layout, connection feasibility and costs are later analyses. The present output makes no MW/MWh, cost, approval or parcel-availability claim. Minimum zone area has not been adopted.</p></details>
<details><summary>How to present the method</summary><p>“We first built a public-data table with one row per kilometre-square location. We recorded the resource, land, development, municipal and infrastructure characteristics without deleting difficult locations.”</p><p>“We then tested whether similar locations form useful regions. K-means grouped similar attributes, while a spatial version also required neighbouring cells to stay connected. We compared several group counts and tested how sensitive the boundaries were to the inputs.”</p><p>“These are research zones, not approved sites. Our next step is to validate the grouping and assess the restrictions, energy potential and eventual costs within each zone.”</p></details>
<details><summary>Sources and limitations</summary><p>All geographic inputs were already retained public datasets. Source dates vary: GWA4 wind climatology, NRCan 1998–2022 solar, AAFC 2025 land cover, public Ontario features, StatCan ODB v3, 2018 GGH agriculture and the September 2025 WCO compilation.</p><p>No direct WCO listing does not mean a willing municipality. No mapped building does not establish vacant land. A mapped line or station does not prove connection capacity. Unknown or special soil classes remain categorical.</p><p>The table's dictionary links each source. Detailed preparation, input fingerprints, missingness, model settings and validation are retained beside this page.</p><p><a href="https://scikit-learn.org/stable/modules/clustering.html#adding-connectivity-constraints" target="_blank" rel="noopener">Spatial connectivity in scikit-learn</a> · <a href="https://scikit-learn.org/stable/modules/generated/sklearn.preprocessing.StandardScaler.html" target="_blank" rel="noopener">Scaling measurements</a> · <a href="https://scikit-learn.org/stable/modules/generated/sklearn.metrics.adjusted_rand_score.html" target="_blank" rel="noopener">Comparing group assignments</a></p></details>
<h2>Review files</h2><div class="links"><a href="Location%20Table.xlsx">Open the location workbook</a><a href="location_clusters.csv" download>Location table and group IDs (CSV)</a><a href="Column%20Dictionary.csv" download>Column definitions and sources (CSV)</a><a href="Clustering%20Comparison.png" target="_blank">Presentation comparison image</a><a href="independent_verification.json" target="_blank">Independent validation record</a><a href="source_manifest.json" target="_blank">Saved public-source fingerprints</a></div><p class="footer">Local reproducible prototype. Analysis runs offline after setup. Live basemap tiles require an internet connection. The existing Ontario screening map remains a separate view.</p></aside><div class="map-badge">Click a 1 km cell for its table row. Group colours indicate similarity, not buildability.</div>'''
    if not (run/'Location Table.xlsx').exists():
        html=html.replace('<a href="Location%20Table.xlsx">Open the location workbook</a>',
                          '<p class="muted">CSV tables are ready. An Excel presentation snapshot can be exported separately.</p>')
    google_logo=base64.b64encode((ROOT/'assets/vendor/google-maps-logo.png').read_bytes()).decode()
    html+='<div id="google-brand" style="display:none;position:fixed;left:380px;bottom:10px;z-index:650;pointer-events:none"><img alt="Google Maps" style="height:20px;width:auto" src="data:image/png;base64,'+google_logo+'"></div>'
    html+='<style>@media(max-width:800px){ #google-brand{left:12px!important} }</style>'
    figure.html.add_child(Element(html))
    data={'table':table,'clustering':clusters,'cells':cells,'zones':zones,'colors':COLORS}
    payload=json.dumps(data,separators=(',',':'),ensure_ascii=False,allow_nan=False).replace('<','\\u003c')
    script=r'''
const P=__PAYLOAD__;
const viewer=map_rez_cluster, rows=P.table.rows, defs=Object.fromEntries(P.table.columns.map(c=>[c.key,c]));
const cellIndex=new Map(rows.map((r,i)=>[r.cell_id,i]));
const method=document.getElementById('method'), count=document.getElementById('count');
const escapeText=v=>String(v??'Not reported').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function value(key,v){if(v===null||v===undefined||v==='')return 'Not reported';if(typeof v==='number'){if(key.endsWith('_fraction'))return (v*100).toFixed(1)+'%';if(key==='row'||key==='col'||key==='building_source_records')return v.toLocaleString();return v.toLocaleString(undefined,{maximumFractionDigits:key==='longitude'||key==='latitude'?5:2});}return escapeText(v).replace(/nan:0%/g,'unreported:0%');}
function tableOf(obj,keys){return '<table>'+keys.filter(k=>k in obj).map(k=>'<tr><td>'+escapeText(defs[k]?.label||k)+(defs[k]?.unit?'<br><span class="muted">'+escapeText(defs[k].unit)+'</span>':'')+'</td><td>'+value(k,obj[k])+'</td></tr>').join('')+'</table>';}
function modelId(){return method.value+'_k'+count.value;}
function color(id){return P.colors[(id-1)%P.colors.length];}
let zoneLayer,selectedCell=null,selectedCluster=null;
const grid=L.geoJSON(P.cells,{style:{color:'#ffffff',weight:0,fillColor:'#ffffff',fillOpacity:0,opacity:0},onEachFeature:(f,l)=>{l.on('click',e=>{L.DomEvent.stopPropagation(e);showCell(cellIndex.get(f.properties.cell_id));});l.on('mouseover',()=>l.setStyle({weight:1,opacity:.8}));l.on('mouseout',()=>l.setStyle({weight:0,opacity:0}));}}).addTo(viewer);
const fullBounds=grid.getBounds();viewer.fitBounds(fullBounds,{padding:[20,20]});L.control.zoom({position:'bottomright'}).addTo(viewer);
viewer.on('baselayerchange',e=>{document.getElementById('google-brand').style.display=e.name==='Google Satellite'?'block':'none';});
const show=(title,body)=>{document.getElementById('selection-title').textContent=title;document.getElementById('selection').innerHTML=body;};
function showCell(i){selectedCell=i;selectedCluster=null;const r=rows[i],m=P.clustering.models[modelId()],g=m.labels[i];
const key=['municipality','wind_host_record','wind_unwilling_fraction','wind_mean_mps','solar_ghi_kwh_m2_day','solar_native_pixel','slope_mean_deg','lc_agriculture_fraction','lc_forest_fraction','water_fraction','built_up_fraction','building_footprint_fraction','road_length_km','development_observation','soil_cli1_dominant_polygon','historic_agri_prime_fraction','nearest_hydro_lines_km','nearest_hydro_sites_km'];
show(r.cell_id+' · Group '+g,'<p class="muted">'+r.latitude.toFixed(5)+', '+r.longitude.toFixed(5)+' · 1 km² grid cell</p>'+tableOf(r,key)+'<h3>Separate existing regional screen</h3><p class="muted">Fractions within this cell. These are not used to assign clusters and do not clear the whole cell.</p>'+tableOf(r,['wind_excluded_fraction','wind_uncertain_fraction','wind_potential_fraction','solar_excluded_fraction','solar_uncertain_fraction','solar_potential_fraction'])+'<details><summary>All 55 original attributes</summary>'+tableOf(r,P.table.columns.map(c=>c.key))+'</details>');}
function showCluster(id,zoom=true){selectedCell=null;selectedCluster=id;const s=P.clustering.cluster_summaries[modelId()].find(s=>s.cluster_id===id);if(!s)return;
let body='<p><strong>'+s.cell_count.toLocaleString()+' cells · '+s.area_km2.toLocaleString()+' km²</strong><br>'+s.n_components+' geographic component'+(s.n_components===1?'':'s')+'</p><p class="muted">Means describe the group. They do not cancel constraints inside it.</p>'+tableOf(s.means,['wind_mean_mps','solar_ghi_kwh_m2_day','slope_mean_deg','lc_agriculture_fraction','lc_forest_fraction','water_fraction','built_up_fraction','building_footprint_fraction','wind_unwilling_fraction','nearest_hydro_lines_km','wind_excluded_fraction','wind_uncertain_fraction','wind_potential_fraction','solar_excluded_fraction','solar_uncertain_fraction','solar_potential_fraction']);
const e=P.clustering.representative_examples[modelId()].find(e=>e.cluster_id===id);if(e)body+='<p>Representative row: <button id="example">'+escapeText(e.cell_id)+'</button></p><p class="muted">Closest to the group’s attribute centre; not the best development site.</p>';
show('Group '+id+' summary',body);if(e)document.getElementById('example').onclick=()=>showCell(e.row_index);
if(zoom)zoneLayer.eachLayer(l=>{if(l.feature.properties.cluster_id===id)viewer.fitBounds(l.getBounds(),{padding:[30,30]});});}
function redraw(){if(zoneLayer)viewer.removeLayer(zoneLayer);const id=modelId(),features=P.zones.features.filter(f=>f.properties.model_id===id);zoneLayer=L.geoJSON({type:'FeatureCollection',features},{interactive:false,style:f=>({color:'#25465b',weight:1.1,opacity:.9,fillColor:color(f.properties.cluster_id),fillOpacity:.48})}).addTo(viewer);grid.bringToFront();
const summaries=P.clustering.cluster_summaries[id],pieces=summaries.reduce((a,s)=>a+s.n_components,0),areas=summaries.map(s=>s.area_km2);
document.getElementById('model-stats').innerHTML='<p><strong>'+summaries.length+' groups · '+pieces+' geographic pieces</strong><br><span class="muted">Group area: '+Math.min(...areas).toLocaleString()+'–'+Math.max(...areas).toLocaleString()+' km²</span></p>';
const legend=document.getElementById('legend');legend.innerHTML='';for(const s of summaries){const b=document.createElement('button');b.innerHTML='<i class="swatch" style="background:'+color(s.cluster_id)+'"></i>'+s.cluster_id;b.title='Inspect group '+s.cluster_id;b.onclick=()=>showCluster(s.cluster_id);legend.appendChild(b);}
if(selectedCell!==null)showCell(selectedCell);else if(selectedCluster!==null&&selectedCluster<=Number(count.value))showCluster(selectedCluster,false);else show('Click a cell to inspect its attributes','<p>Choose a group above for its summary, or click a map cell for the original measurements.</p>');}
const wm=P.clustering.models.ward_k10.metrics,km=P.clustering.models.kmeans_k10.metrics;
const stability=P.clustering.kmeans_seed_stability.comparisons.map(c=>c.adjusted_rand_vs_seed17.toFixed(3)).join(' and ');
document.getElementById('findings').innerHTML=`<p>At 10 groups, similarity-only K-means produces <strong>${km.spatial_components_total} geographic pieces</strong>; spatial Ward produces <strong>${wm.spatial_components_total} connected zones</strong>, from ${wm.area_km2_min} to ${wm.area_km2_max} km².</p><p>Silhouette similarity is ${km.silhouette.toFixed(3)} for K-means and ${wm.silhouette.toFixed(3)} for spatial Ward. Connected geography can involve a trade-off in attribute uniformity.</p><p>Changing K-means’ random initialization gives agreement of ${stability}. Removing the resource family gives agreement of ${P.clustering.sensitivity.adjusted_rand_vs_primary.toFixed(3)} with the original Ward grouping. Agreement of 1 would mean identical grouping; these values are sensitivity measures, not accuracy or suitability scores.</p>`;
method.onchange=redraw;count.onchange=redraw;document.getElementById('reset').onclick=()=>viewer.fitBounds(fullBounds,{padding:[20,20]});redraw();
'''.replace('__PAYLOAD__',payload)
    # Folium emits its map initialization during render. Append custom controls
    # afterwards so they never execute before the map or its base layers exist.
    page=figure.render().replace('</html>','<script>'+script+'</script>\n</html>')
    dest=run/'REZ Clustering Prototype.html';dest.write_text(page)
    print(dest)

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--run',type=Path,required=True)
    build(p.parse_args().run.resolve())
