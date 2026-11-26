// Public identify fields. Keep the display focused on the publisher's feature attributes.
const publicInspectionFields = {
  protected: [["NAME_E", "Protected area"], ["NAME_IND", "Indigenous name"], ["TYPE_E", "Designation"], ["MGMT_E", "Managing authority"], ["STATUS", "Status"]],
  wetlands: [["EVALUATED_WETLAND_NAME", "Wetland name"], ["WETLAND_TYPE", "Wetland type"], ["WETLAND_SIGNIFICANCE", "Significance"], ["EVALUATED_WETLAND_IND", "Evaluated"]],
  water: [["OFFICIAL_NAME_LABEL", "Waterbody"], ["WATERBODY_TYPE", "Waterbody type"], ["PERMANENCY", "Permanency"]],
  streams: [["OFFICIAL_NAME_LABEL", "Watercourse"], ["WATERCOURSE_TYPE", "Watercourse type"], ["PERMANENCY", "Permanency"], ["FLOW_CLASSIFICATION", "Flow classification"]],
  ansi: [["ANSI_NAME", "Area name"], ["CLASS_SUBTYPE", "Area type"], ["ANSI_SIGNIFICANCE", "Significance"]],
  natural_heritage: [["AREA_NAME", "Area name"], ["AREA_TYPE", "Area type"], ["ENABLING_PLAN", "Enabling plan"], ["SOURCE_TYPE", "Planning classification"]],
  specialty_crops: [["CROP_LAND_DESIGNATION", "Crop land designation"]],
  soil_cli: [["SOIL_NAME1", "Primary soil"], ["CLI1", "Agricultural capability"], ["DRAINAGE1", "Drainage code"]],
  roads: [["ROAD_ELEMENT_TYPE", "Road element"], ["DIRECTION_OF_TRAFFIC_FLOW", "Traffic flow"], ["TOLL_ROAD_IND", "Toll road"]],
  built_up: [["COMMUNITY_CLASS", "Community class"], ["COMMUNITY_SERIES", "Community type"]],
  buildings: [["BUILDING_TYPE", "Building type"], ["LOCATION_ACCURACY", "Mapped location accuracy"]],
  airports: [["NAME", "Airport"], ["AIRPORT_IDENT", "Airport identifier"], ["AIRPORT_TYPE", "Airport type"], ["STATUS", "Published status"]],
  municipal: [["MUNICIPAL_NAME", "Municipality"], ["MUNICIPAL_TYPE", "Municipal type"], ["UPPER_TIER_MUNICIPALITY", "Upper tier"]],
  crown: [["NAME_ENG", "Policy area"], ["POLICY_IDENT", "Policy identifier"], ["DESIGNATION_ENG", "Designation"], ["CATEGORY_ENG", "Category"]],
  reserve: [["OFFICIAL_NAME", "Reserve"], ["OTHER_NAME", "Other name"], ["INDIAN_RESERVE_LAND_TYPE", "Published land type"]]
};

// Agriculture and Agri-Food Canada's 2025 Annual Crop Inventory classification table.
// https://open.canada.ca/data/en/dataset/ba2645d5-4458-414d-b196-6303ac06c1c9/resource/ef947cd9-d744-4f19-8030-16610af1270f
const annualCropClasses = {
  10: "Cloud",
  20: "Water",
  30: "Exposed land/barren",
  34: "Urban/developed",
  35: "Greenhouses",
  50: "Shrubland",
  60: "Forest fire/burnt area",
  80: "Wetland",
  85: "Peatland",
  110: "Grassland",
  120: "Agriculture (undifferentiated)",
  121: "Cropland",
  122: "Pasture/forages",
  130: "Too wet to be seeded",
  131: "Fallow",
  132: "Cereals",
  133: "Barley",
  134: "Other grains",
  135: "Millet",
  136: "Oats",
  137: "Rye",
  138: "Spelt",
  139: "Triticale",
  140: "Wheat",
  141: "Switchgrass",
  142: "Sorghum",
  143: "Quinoa",
  145: "Winter wheat",
  146: "Spring wheat",
  147: "Corn for grain",
  148: "Tobacco",
  149: "Ginseng",
  150: "Oilseeds",
  151: "Borage",
  152: "Camelina",
  153: "Canola/rapeseed",
  154: "Flaxseed",
  155: "Mustard",
  156: "Safflower",
  157: "Sunflower",
  158: "Soybeans",
  159: "Other oilseeds",
  160: "Pulses",
  161: "Other pulses",
  162: "Peas",
  163: "Chickpeas",
  167: "Beans",
  168: "Fababeans",
  174: "Lentils",
  175: "Vegetables",
  176: "Tomatoes",
  177: "Potatoes",
  178: "Sugarbeets",
  179: "Other vegetables",
  180: "Fruits",
  181: "Berries",
  182: "Blueberry",
  183: "Cranberry",
  185: "Other berries",
  188: "Orchards",
  189: "Other fruits",
  190: "Vineyards",
  191: "Hops",
  192: "Sod",
  193: "Herbs",
  194: "Nursery",
  195: "Buckwheat",
  196: "Canaryseed",
  197: "Hemp",
  198: "Vetch",
  199: "Other crops",
  200: "Forest (undifferentiated)",
  210: "Coniferous",
  220: "Broadleaf",
  230: "Mixedwood",
};

const soilCapabilityLabels = {0: "Unclassified", O: "Organic soil", W: "Water"};

function publicInspectionText(value) {
  if (typeof value !== "string" && typeof value !== "number") return "";
  const text = String(value).trim().replace(/\s+/g, " ");
  if (/^(?:<?null>?|none|n\/a|na|-+)$/i.test(text)) return "";
  return text.slice(0, 200);
}

function publicInspectionReport(entry, items, note = "") {
  return {id: entry.id, title: entry.title, items, note};
}

async function publicInspectionJson(url, params, signal) {
  const response = await fetch(url + "?" + new URLSearchParams(params), {signal, credentials: "omit"});
  if (!response.ok) throw new Error("Publisher lookup unavailable.");
  const data = await response.json();
  if (!data || typeof data !== "object" || data.error) throw new Error("Invalid publisher response.");
  return data;
}

function arcgisInspectionReport(entry, features, near) {
  const matches = features.filter(feature => entry.sublayers.includes(feature.layerId));
  if (!matches.length) return publicInspectionReport(entry, [], near ? "No mapped feature near this location." : "No mapped feature at this location.");
  const mappedFields = publicInspectionFields[entry.id] || [];
  for (const feature of matches) {
    const items = [];
    for (const [field, label] of mappedFields) {
      let value = publicInspectionText(feature.attributes?.[field]);
      if (!value) continue;
      if (entry.id === "soil_cli" && field === "CLI1") {
        value = soilCapabilityLabels[value] || (/^[1-7]$/.test(value) ? "Class " + value : value);
      }
      items.push({label, value});
    }
    if (items.length) {
      return publicInspectionReport(entry, items, matches.length > 1 ? "One of several mapped features at or near this location." : "");
    }
  }
  return publicInspectionReport(entry, [], "A mapped feature was found. The publisher returned no display attributes.");
}

async function inspectArcgisLayers(entries, context, signal, near) {
  const params = {
    f: "json",
    geometry: [context.point.x, context.point.y].join(","),
    geometryType: "esriGeometryPoint",
    sr: 3857,
    layers: "all:" + entries.flatMap(entry => entry.sublayers).join(","),
    mapExtent: context.extent,
    imageDisplay: [context.width, context.height, 96].join(","),
    tolerance: near ? 4 : 0,
    returnGeometry: false,
    returnFieldName: true,
    returnUnformattedValues: false
  };
  const layerDefs = Object.assign({}, ...entries.map(entry => entry.where || {}));
  if (Object.keys(layerDefs).length) params.layerDefs = JSON.stringify(layerDefs);
  const data = await publicInspectionJson(entries[0].service + "/identify", params, signal);
  if (!Array.isArray(data.results)) throw new Error("Invalid identify response.");
  return entries.map(entry => arcgisInspectionReport(entry, data.results, near));
}

async function inspectCropCover(entry, context, signal) {
  // Read the original 2025 inventory code. The drawn overlay groups several classes.
  const params = {
    f: "json",
    geometry: JSON.stringify({x: context.point.x, y: context.point.y, spatialReference: {wkid: 3857}}),
    geometryType: "esriGeometryPoint",
    returnGeometry: false,
    returnCatalogItems: false,
    returnPixelValues: false
  };
  const data = await publicInspectionJson(entry.service + "/identify", params, signal);
  if (!Object.hasOwn(data, "value")) throw new Error("Invalid crop inventory response.");
  const code = publicInspectionText(data.value);
  if (!/^\d+$/.test(code)) return [publicInspectionReport(entry, [], "No 2025 crop inventory pixel at this location.")];
  const name = annualCropClasses[Number(code)];
  const items = [{label: name ? "2025 inventory class" : "2025 inventory class code", value: name || code}];
  return [publicInspectionReport(entry, items, "Source pixel from the 30 m crop inventory.")];
}

async function inspectTerrainSlope(entry, context, signal) {
  const {x, y} = context.point;
  // A three-pixel request centres GetFeatureInfo on the click, regardless of zoom.
  const radius = 45;
  const params = {
    SERVICE: "WMS", VERSION: "1.3.0", REQUEST: "GetFeatureInfo",
    LAYERS: entry.layerName, QUERY_LAYERS: entry.layerName, STYLES: entry.styleName || "",
    CRS: "EPSG:3857", BBOX: [x - radius, y - radius, x + radius, y + radius].join(","),
    WIDTH: 3, HEIGHT: 3, I: 1, J: 1, FORMAT: "image/png", INFO_FORMAT: "application/json"
  };
  const data = await publicInspectionJson(entry.service, params, signal);
  if (!Array.isArray(data.features)) throw new Error("Invalid slope response.");
  const value = data.features[0]?.properties?.["band-0-pixel-value"];
  if (typeof value !== "number" || value < 0 || value > 90) {
    return [publicInspectionReport(entry, [], "No terrain slope pixel at this location.")];
  }
  return [publicInspectionReport(entry, [{label: "Slope from horizontal", value: value.toFixed(1) + "°"}], "Map sample from the 30 m terrain model.")];
}

async function inspectPublicLayers(entries, latlng, map, signal) {
  if (!entries.length || signal?.aborted) return [];
  const projection = L.CRS.EPSG3857;
  const bounds = map.getBounds();
  const southwest = projection.project(bounds.getSouthWest());
  const northeast = projection.project(bounds.getNorthEast());
  const size = map.getSize();
  const context = {
    point: projection.project(latlng),
    extent: [southwest.x, southwest.y, northeast.x, northeast.y].join(","),
    width: size.x,
    height: size.y
  };
  const jobs = [];
  const arcgis = new Map();
  for (const entry of entries) {
    if (entry.type === "arcgis") {
      const near = entry.id === "streams" || entry.id === "roads";
      const key = entry.service + "|" + near;
      if (!arcgis.has(key)) arcgis.set(key, {entries: [], near});
      arcgis.get(key).entries.push(entry);
    } else if (entry.id === "crop_cover") {
      jobs.push({entries: [entry], inspect: requestSignal => inspectCropCover(entry, context, requestSignal)});
    } else if (entry.id === "slope") {
      jobs.push({entries: [entry], inspect: requestSignal => inspectTerrainSlope(entry, context, requestSignal)});
    }
  }
  for (const group of arcgis.values()) {
    jobs.push({entries: group.entries, inspect: requestSignal => inspectArcgisLayers(group.entries, context, requestSignal, group.near)});
  }

  const abort = new AbortController();
  const cancel = () => abort.abort();
  signal?.addEventListener("abort", cancel, {once: true});
  const timer = setTimeout(cancel, 6500);
  const reports = new Map();
  let nextJob = 0;
  async function worker() {
    while (nextJob < jobs.length) {
      const job = jobs[nextJob++];
      try {
        if (abort.signal.aborted) throw new Error("Lookup cancelled or timed out.");
        const result = await job.inspect(abort.signal);
        for (const row of result) reports.set(row.id, row);
      } catch {
        for (const entry of job.entries) {
          reports.set(entry.id, publicInspectionReport(entry, [], "Publisher lookup unavailable."));
        }
      }
    }
  }
  try {
    await Promise.all(Array.from({length: Math.min(4, jobs.length)}, worker));
    if (signal?.aborted) return [];
    return entries.map(entry => reports.get(entry.id)).filter(Boolean);
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", cancel);
  }
}
