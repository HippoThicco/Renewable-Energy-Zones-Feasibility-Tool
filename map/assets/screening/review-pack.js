"use strict";
(() => {
  const data = JSON.parse(document.getElementById("review-data").textContent);
  const $ = id => document.getElementById(id);
  const key = "rez-review-" + data.pack_id + "-" + data.source_run.sha256;
  const labels = {unreviewed:"Not reviewed",keep:"Keep for review",hold:"Information needed",remove:"Remove from shortlist"};
  const fieldMap = {finding:"finding",evidence:"evidence",next_check:"next-check",rule_change:"rule-change"};
  const flagLabels = {ansi:"Natural/scientific interest area: confirm its category and applicable requirements.",natural_heritage:"Natural heritage system: examine the applicable features and plan policies.",crown:"Crown policy area: check the policy and land authority; availability is unknown.",reserve:"Reserve boundary: land authority and engagement require further review.",soil_cli:"Agricultural soil capability: sensitivity flag, not an official land-use designation.",prime_agriculture_review:"Historical prime-agriculture mapping: verify the current designation.",candidate_agriculture_review:"Historical candidate-agriculture mapping: designation is unresolved.",existing_turbines_nearby:"Existing turbines nearby: investigate layout, wakes and cumulative effects.",existing_generation_nearby:"Existing generation nearby: investigate land use and infrastructure conflicts."};
  let state = {schema_version:1,pack_id:data.pack_id,source_run_sha256:data.source_run.sha256,reviewer:"",review_date:new Date().toLocaleDateString("en-CA"),locations:{}};
  let storageWorks = true, protectUnreadableStorage = false, current = 0, map, candidateLayer, centreMarker, trialLayer, baseLayer, logoControl;
  const safeText = value => typeof value === "string" ? value : "";
  function normalize(value) {
    if (!value || value.schema_version !== 1 || value.pack_id !== data.pack_id || value.source_run_sha256 !== data.source_run.sha256) throw new Error("These notes belong to a different review pack or pilot run.");
    const output = {...state,reviewer:safeText(value.reviewer),review_date:safeText(value.review_date),locations:{}};
    for (const location of data.locations) {
      const source = value.locations?.[location.candidate_id];
      if (!source) continue;
      const row = {decision:Object.hasOwn(labels,source.decision) ? source.decision : "unreviewed"};
      for (const field of Object.keys(fieldMap)) row[field] = safeText(source[field]);
      row.updated_at = safeText(source.updated_at);
      output.locations[location.candidate_id] = row;
    }
    return output;
  }
  try { const previous=localStorage.getItem(key); if(previous) state=normalize(JSON.parse(previous)); } catch { storageWorks=false; protectUnreadableStorage=true; }
  function savedMessage() {
    $("save-status").textContent = protectUnreadableStorage ? "Existing browser notes could not be read and are left untouched. Download your new notes before closing." : storageWorks ? "Notes save in this browser. Download a copy to keep or share." : "Browser storage unavailable. Download your notes before closing.";
  }
  function persist() {
    state.reviewer=$("reviewer").value; state.review_date=$("review-date").value;
    if(!protectUnreadableStorage)try { localStorage.setItem(key,JSON.stringify(state)); storageWorks=true; } catch { storageWorks=false; }
    savedMessage();
  }
  function storeForm() {
    const id=data.locations[current].candidate_id;
    const row={decision:$("decision").value,updated_at:new Date().toISOString()};
    for(const [field,element] of Object.entries(fieldMap)) row[field]=$(element).value;
    state.locations[id]=row; persist(); updateNavigation();
    $("location-save-status").textContent=storageWorks ? "Saved in this browser." : "Kept in this open page. Download to save.";
  }
  function element(tag,text,className) { const node=document.createElement(tag); if(text!==undefined)node.textContent=text; if(className)node.className=className; return node; }
  function updateNavigation() {
    $("locations").replaceChildren();
    data.locations.forEach((location,index)=>{
      const button=element("button");button.type="button";button.setAttribute("aria-current",String(index===current));
      button.append(element("strong",`${index+1}. ${location.candidate_id}`),element("span",`${location.mean_score.toFixed(1)} / 100 · ${labels[state.locations[location.candidate_id]?.decision || "unreviewed"]}`));
      button.addEventListener("click",()=>selectLocation(index,true));$("locations").append(button);
    });
    const completed=data.locations.filter(x=>state.locations[x.candidate_id]?.decision && state.locations[x.candidate_id].decision!=="unreviewed").length;
    $("progress").textContent=`${completed} / ${data.locations.length}`;
    $("previous").disabled=current===0;$("next").disabled=current===data.locations.length-1;$("next-bottom").disabled=current===data.locations.length-1;
    $("next-bottom").textContent=current===data.locations.length-1 ? "Last location — download your notes" : "Next location →";
  }
  function link(label,url) {const a=element("a",label+" ↗");a.href=url;a.target="_blank";a.rel="noopener";return a;}
  function renderSources(location) {
    const container=$("sources");container.replaceChildren();
    for(const source of data.planning_sources){const li=element("li");li.append(link(source.title,source.url));container.append(li);}
    for(const id of location.source_references){const source=data.sources[id];if(!source)continue;const li=element("li");li.append(link(source.title,source.source_reference || source.source_url),element("span",` — ${source.license}. Saved 25 November 2026.`));container.append(li);}
  }
  function initMap() {
    if(!window.L){$("map").textContent="Interactive map could not load. Use the saved source figure and satellite link below.";return;}
    map=L.map("map",{scrollWheelZoom:false}).setView([44,-80.3],10);
    L.control.scale({imperial:false,position:"bottomleft"}).addTo(map);
    const credit=L.control({position:"bottomleft"});credit.onAdd=()=>{const d=L.DomUtil.create("div","google-logo");const image=document.createElement("img");image.src="assets/google-maps-logo.png";image.alt="Google Maps";d.append(image);return d;};logoControl=credit;
    changeBasemap();
  }
  function changeBasemap() {
    if(!map)return;
    if(baseLayer)map.removeLayer(baseLayer);if(logoControl._map)map.removeControl(logoControl);
    const id=$("basemap").value;
    $("tile-status").textContent=id==="blank" ? "Blank background selected. Candidate geometry and the saved source figure work offline." : "Loading background… The saved source figure below remains available offline.";
    if(id==="blank")return;
    const config=data.basemaps.find(x=>x.id===id);let failed=false;
    baseLayer=L.tileLayer(config.template,{attribution:config.credit,maxNativeZoom:config.maxNativeZoom,maxZoom:20,keepBuffer:2}).addTo(map);
    baseLayer.on("loading",()=>{failed=false;});baseLayer.on("tileerror",()=>{failed=true;});baseLayer.on("load",()=>{$("tile-status").textContent=failed ? "Some background tiles could not load. Try another background or use the saved source map." : "Live imagery is visual context. Its date may vary; saved screening inputs are dated separately.";});
    if(id==="google_satellite")logoControl.addTo(map);
  }
  function updateMap(location) {
    if(!map)return;
    for(const layer of [candidateLayer,centreMarker,trialLayer])if(layer)map.removeLayer(layer);
    candidateLayer=L.geoJSON({type:"Feature",geometry:location.geometry,properties:{}},{style:{color:"#30df83",weight:3,fillColor:"#31c879",fillOpacity:.13}});
    if($("boundary").checked)candidateLayer.addTo(map);
    centreMarker=L.marker([location.representative_latitude,location.representative_longitude],{icon:L.divIcon({className:"review-point",iconSize:[15,15],iconAnchor:[7,7]})}).addTo(map).bindTooltip("Review reference coordinate — not an equipment location");
    trialLayer=L.geoJSON({type:"FeatureCollection",features:location.wind_trial_points||[]},{pointToLayer:(_feature,latlng)=>L.circleMarker(latlng,{radius:3,color:"#113f6a",weight:1,fillColor:"#fff",fillOpacity:1})});
    if($("trial-points").checked && location.technology==="wind")trialLayer.addTo(map);
    map.fitBounds(candidateLayer.getBounds(),{padding:[35,35],maxZoom:16});
  }
  function selectLocation(index,scroll) {
    current=index;const location=data.locations[current],wind=location.technology==="wind";
    $("trial-points-label").hidden=!wind;
    $("location-kicker").textContent=`Location ${current+1} of 10 · ${wind?"Wind search area":"Solar patch"} · Provisional`;
    $("location-title").textContent=location.candidate_id;
    $("municipality").textContent=location.municipal_names.map(x=>x.toLowerCase().replace(/\b\w/g,c=>c.toUpperCase())).join(" · ");
    $("selection-reason").textContent="Why this example: "+location.selection_reason;
    $("metrics").replaceChildren();
    for(const [value,label] of [[location.mean_score.toFixed(1)+" / 100","Mean screening score"],[location.qualifying_area_ha.toLocaleString(undefined,{maximumFractionDigits:1})+" ha",wind?"Qualifying land, may be fragmented":"Connected qualifying area"],[location.resource_mean.toFixed(2),wind?"Mean wind speed · m/s at 100 m":"Mean solar resource · kWh/m²/day"],[location.slope_mean_deg.toFixed(1)+"°","Mean of screening slope values"]]){
      const box=element("div",undefined,"metric");box.append(element("strong",value),element("span",label));$("metrics").append(box);
    }
    $("coordinates").value=location.representative_latitude.toFixed(6)+", "+location.representative_longitude.toFixed(6);
    $("google-link").href="https://www.google.com/maps/@?"+new URLSearchParams({api:"1",map_action:"map",basemap:"satellite",center:$("coordinates").value,zoom:wind?"13":"15"});
    $("context-figure").src=location.figure;$("context-figure").alt=location.candidate_id+" screening result and saved public vector context";$("figure-link").href=location.figure;
    $("scores").replaceChildren();const scoreLabels={resource:wind?"Wind resource":"Solar resource",grid:"Grid proximity",terrain:"Terrain",roads:"Road access",landcover:"Land cover"};
    for(const [name,weight] of Object.entries(data.weights[location.technology])){
      const value=location.component_scores[name],row=element("div",undefined,"score-row"),track=element("div",undefined,"score-track"),fill=element("div",undefined,"score-fill");fill.style.width=Math.max(0,Math.min(100,value))+"%";track.append(fill);
      row.append(element("span",scoreLabels[name]+` (${Math.round(weight*100)}%)`),track,element("span",value.toFixed(1)+" / 100","score-number"));$("scores").append(row);
    }
    $("proximity").textContent=`Minimum recorded distance from qualifying cell centres: mapped line ${location.proximity_display.line.display}; station ${location.proximity_display.station.display}. These are not distances from the review marker. Mapped proximity does not demonstrate a usable connection.`;
    $("flags").replaceChildren();for(const flag of location.review_flags)$("flags").append(element("li",flagLabels[flag]||flag.replaceAll("_"," ")));
    if(!location.review_flags.length)$("flags").append(element("li","No additional mapped flags. The universal information gaps still apply."));
    const checks=["Compare the green boundary with visible buildings, roads, water, wooded areas and existing infrastructure. Note anything missing or misplaced.",wind?"Inspect the separated pieces of qualifying land and possible access between them. Building footprints do not tell us which buildings are sensitive receptors.":"Check whether the qualifying land forms a practical continuous area, and whether buildings, shading, drainage or access could fragment it.","Open the current county/municipal planning sources. Record the applicable schedule, designation and document date; leave uncertain interpretations unresolved.","Record any habitat, flood, access, rights or electrical questions. A nearby line or station does not demonstrate capacity.","Decide whether to keep, hold or remove this example from the review shortlist, and identify the evidence needed next."];
    $("checklist").replaceChildren();for(const check of checks)$("checklist").append(element("li",check));
    renderSources(location);const notes=state.locations[location.candidate_id]||{};$("decision").value=notes.decision||"unreviewed";for(const [field,id] of Object.entries(fieldMap))$(id).value=notes[field]||"";
    $("location-save-status").textContent=notes.updated_at ? "Existing notes loaded." : "No review recorded for this location yet.";
    updateNavigation();updateMap(location);history.replaceState(null,"","#"+location.candidate_id);if(scroll)$("main").scrollIntoView({behavior:"smooth",block:"start"});
  }
  $("reviewer").value=state.reviewer;$("review-date").value=state.review_date;
  const trialLabel=element("label");trialLabel.id="trial-points-label";const trialInput=element("input");trialInput.type="checkbox";trialInput.id="trial-points";trialLabel.append(trialInput,element("span","Wind trial points (illustrative)"));document.querySelector(".map-tools").append(trialLabel);
  trialInput.addEventListener("change",()=>{if(map&&trialLayer){if(trialInput.checked)trialLayer.addTo(map);else map.removeLayer(trialLayer);}});
  $("reviewer").addEventListener("input",persist);$("review-date").addEventListener("change",persist);
  $("decision").addEventListener("change",storeForm);for(const id of Object.values(fieldMap))$(id).addEventListener("input",storeForm);
  $("previous").addEventListener("click",()=>selectLocation(Math.max(0,current-1),true));for(const id of ["next","next-bottom"])$(id).addEventListener("click",()=>selectLocation(Math.min(data.locations.length-1,current+1),true));
  $("basemap").addEventListener("change",changeBasemap);$("fit").addEventListener("click",()=>{if(map&&candidateLayer)map.fitBounds(candidateLayer.getBounds(),{padding:[35,35],maxZoom:16});});
  $("boundary").addEventListener("change",()=>{if(map&&candidateLayer){if($("boundary").checked)candidateLayer.addTo(map);else map.removeLayer(candidateLayer);}});
  $("copy").addEventListener("click",async()=>{const input=$("coordinates");try{await navigator.clipboard.writeText(input.value);$("copy").textContent="Copied";}catch{input.focus();input.select();$("copy").textContent="Selected — copy text";}setTimeout(()=>$("copy").textContent="Copy coordinates",2200);});
  $("download").addEventListener("click",()=>{persist();const exported={...state,exported_at:new Date().toISOString(),interpretation:"Reviewer notes only; decisions do not alter screening results or establish site viability."};const blob=new Blob([JSON.stringify(exported,null,2)+"\n"],{type:"application/json"});const url=URL.createObjectURL(blob),a=document.createElement("a");a.href=url;a.download="REZ-ten-location-review-notes-"+(state.review_date||"undated")+".json";document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);$("save-status").textContent="Download requested. Keep the notes file; use Load saved notes to resume.";});
  $("load").addEventListener("click",()=>$("import-file").click());
  $("import-file").addEventListener("change",async event=>{const file=event.target.files[0];if(!file)return;try{if(file.size>20000000)throw new Error("The selected notes file exceeds the 20 MB import limit; your current notes are unchanged.");const loaded=normalize(JSON.parse(await file.text()));if(Object.values(state.locations).some(x=>x.decision!=="unreviewed"||Object.keys(fieldMap).some(f=>x[f]))&&!confirm("Replace this browser’s current review notes with the selected saved file?"))return;state=loaded;$("reviewer").value=state.reviewer;$("review-date").value=state.review_date;persist();selectLocation(current,false);$("save-status").textContent="Saved notes loaded.";}catch(error){$("save-status").textContent="Could not load notes: "+error.message;}finally{event.target.value="";}});
  savedMessage();initMap();const initial=data.locations.findIndex(x=>"#"+x.candidate_id===location.hash);selectLocation(initial>=0?initial:0,false);
})();
