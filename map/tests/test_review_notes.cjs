// Application-logic tests with lightweight element doubles, not a browser or map rendering test.
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..'), folder=path.join(root,'outputs/screening/2026-11-25-ten-location-review');
const page=fs.readFileSync(path.join(folder,'Ten Location Review.html'),'utf8');
const data=JSON.parse(page.match(/<script id="review-data" type="application\/json">([\s\S]*?)<\/script>/)[1]);
const script=fs.readFileSync(path.join(root,'assets/screening/review-pack.js'),'utf8');
const storageKey='rez-review-'+data.pack_id+'-'+data.source_run.sha256;
function boot(saved={},confirmResult=true){
  const nodes=new Map(),store={...saved};let writes=0,lastBlob;
  function node(tag='div') { const n={tag,style:{},value:'',textContent:'',children:[],listeners:{},files:[],append(...xs){this.children.push(...xs);for(const x of xs)if(x.id)nodes.set(x.id,x);},replaceChildren(...xs){this.children=xs;},setAttribute(k,v){this[k]=v;},addEventListener(k,fn){this.listeners[k]=fn;},scrollIntoView(){},focus(){},select(){},remove(){},click(){this.clicked=true;}};return n; }
  function get(id){if(!nodes.has(id))nodes.set(id,node());return nodes.get(id);}
  get('review-data').textContent=JSON.stringify(data);
  const sandbox={document:{getElementById:get,createElement:node,querySelector:get,body:node()},window:{},localStorage:{getItem:k=>store[k]||null,setItem:(k,v)=>{store[k]=v;writes++;}},location:{hash:''},history:{replaceState(){}},navigator:{},URL,URLSearchParams,Blob,Date,JSON,Math,Object,setTimeout(){},confirm:()=>confirmResult};
  sandbox.URL={createObjectURL:blob=>{lastBlob=blob;return'blob:test';},revokeObjectURL(){}};
  vm.runInNewContext(script,sandbox,{timeout:3000});
  return{get,store,get writes(){return writes;},get blob(){return lastBlob;},event:async(id,type,event={})=>get(id).listeners[type](event)};
}
(async()=>{
  const app=boot();assert.equal(app.get('location-title').textContent,'WIND-001');assert.equal(app.get('progress').textContent,'0 / 10');
  const long='A'.repeat(25001);app.get('finding').value=long;await app.event('finding','input');app.get('decision').value='hold';await app.event('decision','change');
  assert.equal(JSON.parse(app.store[storageKey]).locations['WIND-001'].finding.length,25001);
  const restored=boot(app.store);assert.equal(restored.get('finding').value,long);assert.equal(restored.get('decision').value,'hold');assert.equal(restored.get('progress').textContent,'1 / 10');
  await restored.event('next','click');assert.equal(restored.get('location-title').textContent,'WIND-020');assert.equal(restored.get('finding').value,'');
  await restored.event('previous','click');assert.equal(restored.get('finding').value,long);
  await restored.event('download','click');const exported=JSON.parse(await restored.blob.text());assert.equal(exported.locations['WIND-001'].finding,long);assert.equal(exported.source_run_sha256,data.source_run.sha256);
  const corrupt=boot({[storageKey]:'{broken'});corrupt.get('finding').value='new review';await corrupt.event('finding','input');assert.equal(corrupt.store[storageKey],'{broken');assert.equal(corrupt.writes,0);
  const mismatch=boot({[storageKey]:JSON.stringify({...exported,source_run_sha256:'wrong-run'})});mismatch.get('finding').value='new';await mismatch.event('finding','input');assert.equal(mismatch.writes,0);
  const importing=boot();const file={size:100,text:async()=>JSON.stringify(exported)};await importing.event('import-file','change',{target:{files:[file],value:'selected'}});assert.equal(importing.get('finding').value,long);
  const before=importing.store[storageKey];const wrong={size:100,text:async()=>JSON.stringify({...exported,pack_id:'other-pack'})};await importing.event('import-file','change',{target:{files:[wrong],value:'selected'}});assert.equal(importing.store[storageKey],before);assert.match(importing.get('save-status').textContent,/different review pack/);
  const cancelled=boot(app.store,false);await cancelled.event('import-file','change',{target:{files:[{size:100,text:async()=>JSON.stringify({...exported,locations:{}})}],value:'selected'}});assert.equal(cancelled.get('finding').value,long);
  console.log('PASS: notes round-trip, long-text preservation, navigation, export/import, corrupt/mismatched storage protection, incompatible import rejection and cancelled replacement. Map rendering not tested.');
})().catch(error=>{console.error(error.message);process.exitCode=1;});
