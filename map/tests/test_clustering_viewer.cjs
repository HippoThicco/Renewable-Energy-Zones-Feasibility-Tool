// Execute the actual generated viewer controls with lightweight DOM/Leaflet doubles.
// This checks data/interaction logic, not native browser layout or live tile services.
const fs=require('node:fs'), path=require('node:path'), vm=require('node:vm'), assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..');
const run=process.argv[2]||path.join(root,'outputs/clustering/2026-11-25-wellington-dufferin-01');
const html=fs.readFileSync(path.join(run,'REZ Clustering Prototype.html'),'utf8');
const model=JSON.parse(fs.readFileSync(path.join(run,'clustering.json'),'utf8'));
const table=JSON.parse(fs.readFileSync(path.join(run,'location_table.json'),'utf8'));
const scripts=[...html.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/g)].map(m=>m[1]);
scripts.forEach(s=>new vm.Script(s));
assert(html.indexOf('var map_rez_cluster =')<html.indexOf('const P='),'Map must exist before custom controls');
assert(!/@@[A-Z_]+@@/.test(html));
const source=scripts.find(s=>s.includes('const P='));assert(source);
const elements={};
function element(id){return elements[id]??=(function(){let text='';return {id,value:id==='method'?'ward':id==='count'?'10':'',children:[],textContent:'',style:{},
  set innerHTML(v){text=v;this.children=[];},get innerHTML(){return text;},appendChild(x){this.children.push(x);}};})();}
const document={getElementById:element,createElement:()=>({innerHTML:'',title:'',onclick:null})};
const layers=[];let fits=0;
const viewer={fitBounds(){fits++;},removeLayer(){},events:{},on(name,fn){this.events[name]=fn;}};
const L={DomEvent:{stopPropagation(){}},control:{zoom(){return{addTo(){}}}},geoJSON(fc,options){
  const children=fc.features.map(feature=>({feature,handlers:{},on(name,fn){this.handlers[name]=fn;},setStyle(){},getBounds(){return{};}}));
  children.forEach(l=>options.onEachFeature?.(l.feature,l));
  const layer={children,addTo(){layers.push(this);return this;},getBounds(){return{};},bringToFront(){},eachLayer(fn){children.forEach(fn);}};
  return layer;
}};
vm.runInNewContext(source,{document,L,map_rez_cluster:viewer,console});
assert.equal(layers[0].children.length,3960);assert.equal(layers[1].children.length,10);
for(const method of ['ward','kmeans'])for(const k of [6,10,14]){
  element('method').value=method;element('count').value=String(k);element('method').onchange();
  const m=model.models[`${method}_k${k}`];
  assert.equal(layers.at(-1).children.length,k);assert.equal(element('legend').children.length,k);
  assert(element('model-stats').innerHTML.includes(`${m.metrics.spatial_components_total} geographic pieces`));
  const index=1234;layers[0].children[index].handlers.click({});
  assert.equal(element('selection-title').textContent,`${table.rows[index].cell_id} · Group ${m.labels[index]}`);
  assert(element('selection').innerHTML.includes('Separate existing regional screen'));
  assert(element('selection').innerHTML.includes('All 55 original attributes'));
  element('legend').children[0].onclick();assert.equal(element('selection-title').textContent,'Group 1 summary');
  element('example').onclick();assert(element('selection-title').textContent.includes('WD-R'));
}
assert(element('findings').innerHTML.includes('175 geographic pieces'));
assert(element('findings').innerHTML.includes(model.sensitivity.adjusted_rand_vs_primary.toFixed(3)));
const before=fits;element('reset').onclick();assert.equal(fits,before+1);
assert(html.includes('2,500 evenly spaced points'));assert(html.includes('20 m apart'));
assert(html.includes('No direct WCO listing does not mean a willing municipality'));
assert(html.includes('Group IDs are arbitrary within each method'));
viewer.events.baselayerchange({name:'Google Satellite'});assert.equal(element('google-brand').style.display,'block');
viewer.events.baselayerchange({name:'Voyager'});assert.equal(element('google-brand').style.display,'none');
console.log('PASS: generated scripts/order, all six model controls, exact cell assignments, zone summaries, representative rows, screening separation, dynamic metrics and reset. Live rendering not tested.');
