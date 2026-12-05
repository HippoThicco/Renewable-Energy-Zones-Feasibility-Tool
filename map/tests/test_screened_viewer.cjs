// Run actual generated controls against DOM/Leaflet doubles.
// This validates interaction/data contracts, not live-browser rendering or tiles.
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..');
const run=process.argv[2]||path.join(root,'outputs/clustering/2026-11-27-wellington-dufferin-screened-01');
const html=fs.readFileSync(path.join(run,'REZ Screened Clustering.html'),'utf8');
const scripts=[...html.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/g)].map(m=>m[1]);
scripts.forEach(s=>new vm.Script(s));
assert(html.indexOf('var map_rez_screened =')<html.indexOf('const P='));
assert(!/__PAYLOAD__|__GEOG__|__SUBGROUPS__|__MIN_FRAG__|__STUDY_NAME__|__POPULATION__|__ORIGINAL_LINK__|__SCENARIO_NOTICE__|__BOUNDARY_NOTE__/.test(html));
const source=scripts.find(s=>s.includes('const P='));assert(source);
const elements={};
function element(id){return elements[id]??=(()=>{let text='';return{id,value:id==='technology'?'solar':id==='stage'?'two_stage':'',checked:true,disabled:false,hidden:false,textContent:'',style:{},
  get selectedIndex(){return this.value==='wind'?1:0;},options:[{text:'Ground-mounted solar'},{text:'Onshore wind'}],
  set innerHTML(v){text=v;if(['groups','geographic-filter'].includes(id))this.value='';},get innerHTML(){return text;}};})();}
const layers=[];let fits=0;
const viewer={panes:{},events:{},fitBounds(){fits++;},removeLayer(layer){layer.removed=true;},createPane(name){this.panes[name]={style:{}};},getPane(name){return this.panes[name];},on(name,fn){this.events[name]=fn;}};
const L={DomEvent:{stopPropagation(){}},latLngBounds(v){return v;},control:{zoom(){return{addTo(){}}}},imageOverlay(url,bounds,options){return{kind:'image',url,bounds,options,addTo(){layers.push(this);return this;}};},geoJSON(fc,options={}){
  const children=(fc.type==='FeatureCollection'?fc.features:[fc]).map(feature=>({feature,handlers:{},on(name,fn){this.handlers[name]=fn;},bindTooltip(text){this.tooltip=text;},setStyle(){},getBounds(){return{};}}));
  children.forEach(l=>options.onEachFeature?.(l.feature,l));
  return{kind:'geo',children,options,addTo(){layers.push(this);return this;},getBounds(){return{};}};
}};
const context={document:{getElementById:element},L,map_rez_screened:viewer,console};
vm.runInNewContext(source+';globalThis.testPayload=P;',context);
for(const technology of ['solar','wind']){
  const folder=path.join(run,technology),table=JSON.parse(fs.readFileSync(path.join(folder,'location_table.json'))),model=JSON.parse(fs.readFileSync(path.join(folder,'clustering.json')));
  const scenario=context.testPayload.technologies[technology].scenario;
  if(scenario?.active){
    assert(html.includes('id="scenario-note"'),'Changed rules are prominent');
    assert(html.includes('The blanket 10 km airport buffer is removed'));
    assert(html.includes('mapped buildings and all physical road classes'));
    assert(html.includes('a cell touched by a building')||html.includes('every touched cell is excluded'));
    assert(!html.includes('Buildings and minor roads may be permitted review context'));
  }
  for(const stage of ['screening','geographic','two_stage']){
    element('technology').value=technology;element('stage').value=stage;element('stage').onchange();
    const active=layers.filter(l=>!l.removed),fragments=active.find(l=>l.options?.pane==='fragments');
    assert.equal(fragments.children.length,table.rows.length,'Only candidate fragments get interactive node geometry');
    assert.equal(element('group-control').hidden,stage==='screening');
    assert.equal(element('restrictions').disabled,stage==='screening');
    assert(element('legend-items').innerHTML.includes('Uncertain · outside clustering'));
    if(!table.rows.length){assert(element('selection-title').textContent.includes('No candidate land'));assert.equal(element('groups').disabled,true);}
    else{
      if(stage==='two_stage'){
        assert.equal(element('groups').disabled,true,'Feature list waits for geographic filter');
        const geoId=model.models.geographic.labels[0];element('geographic-filter').value=String(geoId);element('geographic-filter').onchange();
        const ids=[...element('groups').innerHTML.matchAll(/<option value="(\d+)"/g)].map(m=>Number(m[1]));
        const expected=model.cluster_summaries.two_stage.filter(s=>s.geographic_group_id===geoId).map(s=>s.cluster_id);
        assert.deepEqual(ids,expected,'Feature list contains only selected geographic group');
      }
      fragments.children[0].handlers.click({});
      assert.equal(element('selection-title').textContent,table.rows[0].cell_id);
      assert(element('selection').innerHTML.includes('Geographic group'));
      assert(element('selection').innerHTML.includes('feature group'));
      if(scenario?.active){
        const row=context.testPayload.technologies[technology].table.rows[0],before=row.building_footprint_fraction;
        row.building_footprint_fraction=.01;
        fragments.children[0].handlers.click({});
        assert(element('selection').innerHTML.includes('mapped building footprints and physical roads are exclusions'));
        assert(element('selection').innerHTML.includes('not a measured pavement width'));
        row.building_footprint_fraction=before;
      }
      if(stage!=='screening'){
        const id=model.models[stage].labels[0];element('groups').value=String(id);element('groups').onchange();
        assert(element('selection-title').textContent.endsWith('group '+id));
        assert(element('selection').innerHTML.includes('Area-weighted means'));
      }
    }
    const parents=active.find(l=>l.kind==='geo'&&!l.options?.pane&&l.children.length===table.metadata.parent_cell_count);
    parents.children[0].handlers.click({});
    assert(element('selection').innerHTML.includes('Uncertain'));
    assert(element('selection-title').textContent.includes('original 1 km cell'));
  }
}
viewer.events.baselayerchange({name:'Google Satellite'});assert.equal(element('google-brand').style.display,'block');
viewer.events.baselayerchange({name:'Grey Light'});assert.equal(element('google-brand').style.display,'none');
const before=fits;element('reset').onclick();assert.equal(fits,before+1);
assert(html.includes('id="legend" class="legend" open'));
assert(html.includes('250 m screening source') || html.includes('20 m analysis pixels'));
assert(html.includes('coordinate-only K-means')||html.includes('Coordinate-only K-means'));
assert(html.includes('White basemap works without it'));
console.log('PASS: six technology/stage combinations, empty-result handling, candidate-only geometry, filtered group lists, actual node/group assignments, parent screening audit, Google attribution and reset. Live rendering not tested.');
