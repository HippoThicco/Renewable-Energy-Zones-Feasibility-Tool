/** Export the saved regional prototype as a readable Excel data snapshot.
 * Run with the bundled artifact-tool runtime. Input adaptation is kept below;
 * this file does not recalculate the spatial data or clustering model.
 */
import fs from "node:fs/promises";
import path from "node:path";
import os from "node:os";
import { createHash } from "node:crypto";
import { Workbook, SpreadsheetFile } from "@oai/artifact-tool";

const runDir = path.resolve(process.argv[2] || "outputs/clustering/2026-11-25-wellington-dufferin-01");
const previewDir = process.argv[3] ? path.resolve(process.argv[3])
  : await fs.mkdtemp(path.join(os.tmpdir(), "rez-clustering-workbook-"));
const navy = "#173D58", ink = "#263D4B", pale = "#EDF3F6";
const colName = index => {
  let name = "", n = index + 1;
  while (n > 0) { n--; name = String.fromCharCode(65 + n % 26) + name; n = Math.floor(n / 26); }
  return name;
};
const read = async name => JSON.parse(await fs.readFile(path.join(runDir, name), "utf8"));
const scalar = value => value === undefined || value === null ? null
  : typeof value === "object" ? JSON.stringify(value) : value;
const safeText = value => typeof value === "string" && value.startsWith("=") ? "'" + value : value;

function base(sheet, rows, cols) {
  sheet.showGridLines = false;
  sheet.getRangeByIndexes(0, 0, rows, cols).format = {
    font: {name: "Arial", size: 10, color: ink},
    rowHeight: 19, verticalAlignment: "center",
  };
}

function header(sheet, address) {
  sheet.getRange(address).format = {
    fill: navy, font: {name: "Arial", size: 10, color: "#FFFFFF", bold: true},
    horizontalAlignment: "center", verticalAlignment: "center", wrapText: true,
    borders: {insideVertical: {style: "thin", color: "#FFFFFF"}},
  };
}

function numberFormat(column) {
  const key = column.key;
  if (/(latitude|longitude|_lat$|_lon$)/i.test(key)) return "0.00000";
  if (/(fraction|share|coverage)/i.test(key)) return "0.0%";
  if (/(^n_|count|_count|cluster|component|grid_row|grid_col|source_records|^row$|^col$|values_present)/i.test(key)) return "0";
  if (/(area|km2)/i.test(key)) return "#,##0.000";
  if (/(speed|wind|ghi|solar|slope|distance)/i.test(key)) return "0.00";
  if (/(easting|northing|_x_m$|_y_m$)/i.test(key)) return "#,##0";
  return "0.000";
}

function flatTable(workbook, name, columns, rows, tableName, options = {}) {
  const sheet = workbook.worksheets.add(name);
  const n = rows.length + 1;
  base(sheet, n, columns.length);
  const values = [columns.map(c => c.label || c.key), ...rows.map(row => columns.map(c => safeText(scalar(row[c.key]))))];
  sheet.getRangeByIndexes(0, 0, n, columns.length).values = values;
  sheet.freezePanes.freezeRows(1);
  sheet.freezePanes.freezeColumns(1);
  const last = colName(columns.length - 1);
  const table = sheet.tables.add(`A1:${last}${n}`, true, tableName);
  table.showFilterButton = true;
  header(sheet, `A1:${last}1`);
  sheet.getRange(`A1:${last}1`).format.rowHeight = options.headerHeight || 46;
  columns.forEach((c, i) => {
    const letter = colName(i);
    const range = sheet.getRange(`${letter}1:${letter}${n}`);
    const width = c.width || (i === 0 ? 22 : /name|municip|status|type|source|reason|label/i.test(c.key) ? 30 : 19);
    range.format.columnWidth = width;
    if (rows.some(r => typeof r[c.key] === "number")) {
      sheet.getRange(`${letter}2:${letter}${n}`).setNumberFormat(c.format || numberFormat(c));
      sheet.getRange(`${letter}2:${letter}${n}`).format.horizontalAlignment = "right";
    }
  });
  return sheet;
}

// Read the authoritative spatial outputs directly. Every input attribute is
// preserved; only the two selected model assignments are appended to each row.
const tableBytes = await fs.readFile(path.join(runDir, "location_table.json"));
const tableInput = JSON.parse(tableBytes);
const clustering = await read("clustering.json");
const tableHash = createHash("sha256").update(tableBytes).digest("hex");
if (clustering.metadata.table_sha256 !== tableHash)
  throw new Error("Clustering output belongs to a different location-table snapshot.");
const ward = clustering.models[clustering.primary.ward];
const kmeans = clustering.models[clustering.primary.kmeans];
if (ward.labels.length !== tableInput.rows.length || kmeans.labels.length !== tableInput.rows.length)
  throw new Error("Cluster labels do not match the complete location table.");
const input = {
  metadata: {...tableInput.metadata,
    title: "REZ location table and clustering prototype",
    region: "Wellington–Dufferin area",
    gridSpacing: `${tableInput.metadata.cell_size_m / 1000} km`,
    primaryMethod: `Adjacent-cell Ward, ${ward.k} clusters`,
    runId: path.basename(runDir),
    notes: [
      "Joint landscape grouping uses both wind and solar attributes. Cluster IDs are labels, not ranks.",
      `The ${tableInput.metadata.nominal_area_km2.toLocaleString("en-CA")} km² rectangle includes neighbouring municipalities. All cells remain in the dataset.`,
      "Solar source pixels are 0.1 degree; the 1 km table adds no solar detail.",
      "No direct wind-list match does not mean willing. No mapped development does not mean vacant.",
      "Blank measurements are unavailable. Zero is recorded. Existing screening flags remain separate.",
    ]},
  columns: [...tableInput.columns,
    {key: "ward_cluster", label: "Ward cluster", type: "numeric", unit: "label", role: "cluster_result",
      description: "Selected adjacency-constrained Ward result. IDs distinguish clusters, not ranks, suitability or permission.", source: `Derived from the saved public location attributes; ${ward.k}-cluster prototype`},
    {key: "kmeans_cluster", label: "K-means cluster", type: "numeric", unit: "label", role: "cluster_result",
      description: "Selected unconstrained K-means baseline. One label can occur in disconnected areas. IDs are not ranks.", source: `Derived from the saved public location attributes; ${kmeans.k}-cluster baseline`}],
  rows: tableInput.rows.map((row, i) => ({...row, ward_cluster: ward.labels[i], kmeans_cluster: kmeans.labels[i]})),
  clusters: clustering.cluster_summaries[clustering.primary.ward].map(c => ({cluster_id: c.cluster_id, cell_count: c.cell_count, area_km2: c.area_km2, ...c.means})),
  clusterColumns: [
    {key: "cluster_id", label: "Ward cluster", format: "0"},
    {key: "cell_count", label: "Cells", format: "#,##0"},
    {key: "area_km2", label: "Area (km²)", format: "#,##0"},
    {key: "wind_mean_mps", label: "Mean wind at 100 m (m/s)", format: "0.00"},
    {key: "solar_ghi_kwh_m2_day", label: "Solar GHI (kWh/m²/day)", format: "0.00"},
    {key: "lc_forest_fraction", label: "Forest cover", format: "0.0%"},
    {key: "lc_agriculture_fraction", label: "Agricultural cover", format: "0.0%"},
    {key: "built_up_fraction", label: "Mapped built-up area", format: "0.0%"},
    {key: "water_fraction", label: "Mapped water area", format: "0.0%"},
    {key: "wind_unwilling_fraction", label: "Direct-listed wind area", format: "0.0%"},
  ],
};
if (!Array.isArray(input.rows) || !input.rows.length || !Array.isArray(input.columns))
  throw new Error("Expected populated rows and an explicit columns dictionary.");
const metadata = input.metadata || {};
const rows = input.rows;
const firstKeys = ["cell_id", "ward_cluster", "kmeans_cluster", "municipality", "wind_host_record", "longitude", "latitude"];
const columns = [...firstKeys.map(key => input.columns.find(c => c.key === key)), ...input.columns.filter(c => !firstKeys.includes(c.key))]
  .map(c => ({...c, label: c.unit && c.unit !== "label" ? `${c.label} (${c.unit === "fraction 0–1" ? "%" : c.unit})` : c.label}));
const summaryRows = input.clusters || [];
const summaryColumns = input.clusterColumns || [];
const workbook = Workbook.create();
const overview = workbook.worksheets.add("Overview");
base(overview, 70, 10);
overview.tabColor = navy;
overview.getRange("A1:J70").format.columnWidth = 19;
overview.getRange("A1:A70").format.columnWidth = 23;
overview.getRange("A2").values = [[metadata.title || "Wellington–Dufferin clustering prototype"]];
overview.getRange("A2").format.font = {name: "Arial", size: 15, bold: true, color: navy};
overview.getRange("A3:J3").format.borders = {bottom: {style: "thin", color: navy}};
overview.getRange("A4").values = [["Saved analysis snapshot. Editing this workbook does not rerun the spatial model."]];
overview.getRange("A4").format.font = {name: "Arial", size: 10, italic: true, color: ink};
const facts = [
  ["Region", metadata.region || "Wellington–Dufferin pilot"],
  ["Nominal grid spacing", metadata.gridSpacing || "1 km"],
  ["Locations", rows.length],
  ["Primary method", metadata.primaryMethod || "See clustering report"],
  ["Saved run", metadata.runId || path.basename(runDir)],
];
overview.getRange("A6:B10").values = facts;
overview.getRange("A6:A10").format.font = {name: "Arial", size: 10, bold: true};
overview.getRange("B6:B10").format.columnWidth = 20;
overview.getRange("D6").values = [["Interpretation"]];
overview.getRange("D6").format.font = {name: "Arial", size: 10, bold: true};
const notes = metadata.notes || [
  "Clusters group similar locations. They are not approval or suitability scores.",
  "Blank measurements are unavailable; numeric zero is a recorded value.",
  "Water, developed land and municipal flags remain in the location table.",
];
notes.slice(0, 5).forEach((note, i) => { overview.getRange(`D${7 + i}`).values = [[note]]; });
overview.getRange("A13").values = [["Cluster summary"]];
overview.getRange("A13").format.font = {name: "Arial", size: 13, bold: true, color: navy};
if (summaryRows.length && summaryColumns.length) {
  const data = [summaryColumns.map(c => c.label || c.key), ...summaryRows.map(r => summaryColumns.map(c => scalar(r[c.key])))];
  const last = colName(summaryColumns.length - 1);
  overview.getRangeByIndexes(14, 0, data.length, summaryColumns.length).values = data;
  header(overview, `A15:${last}15`);
  overview.getRange(`A15:${last}15`).format.rowHeight = 44;
  summaryColumns.forEach((c, i) => {
    overview.getRange(`${colName(i)}16:${colName(i)}${15 + summaryRows.length}`).setNumberFormat(c.format || numberFormat(c));
  });
  const table = overview.tables.add(`A15:${last}${15 + summaryRows.length}`, true, "ClusterSummary");
  table.showFilterButton = true;
}
const locations = flatTable(workbook, "Locations", columns, rows, "LocationsData");
const dictionaryColumns = [
  {key: "key", label: "Column", width: 38},
  {key: "unit", label: "Unit", width: 28},
  {key: "role", label: "Analysis role", width: 28},
  {key: "description", label: "Definition and limitations", width: 82},
  {key: "source", label: "Public source", width: 82},
];
const dictionaryRows = columns.map(c => ({...c, unit: c.unit || "", role: c.clustering_family ? `${c.role}: ${c.clustering_family}` : c.role || "Descriptor", source: c.source || "Derived from the recorded study grid or source attributes"}));
const dictionary = flatTable(workbook, "Dictionary", dictionaryColumns, dictionaryRows, "DataDictionary", {headerHeight: 30});
dictionary.getRange(`A2:E${dictionaryRows.length + 1}`).format.wrapText = true;
dictionary.getRange(`A2:E${dictionaryRows.length + 1}`).format.verticalAlignment = "top";
dictionaryRows.forEach((c, i) => {
  const lines = Math.max(1, Math.ceil(c.key.length / 38), Math.ceil(c.unit.length / 28),
    Math.ceil(c.role.length / 28), Math.ceil(c.description.length / 95), Math.ceil(c.source.length / 90));
  dictionary.getRange(`A${i + 2}:E${i + 2}`).format.rowHeight = 16 * lines + 6;
});

workbook.recalculate();
const inspect = await workbook.inspect({kind: "table", range: "Overview!A6:J25", include: "values,formulas", tableMaxRows: 20, tableMaxCols: 10, maxChars: 5000});
const errors = await workbook.inspect({kind: "match", searchTerm: "#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A|#NUM!|#NULL!|#SPILL!|#CALC!", options: {useRegex: true, maxResults: 100}, summary: "Final formula error scan"});
await fs.mkdir(previewDir, {recursive: true});
for (const [sheetName, range, filename] of [
  ["Overview", `A1:J${Math.min(16 + summaryRows.length, 40)}`, "overview.png"],
  ["Locations", `A1:${colName(Math.min(columns.length - 1, 7))}15`, "locations.png"],
  ["Dictionary", "A1:E10", "dictionary.png"],
]) {
  const preview = await workbook.render({sheetName, range, scale: 1.5, format: "png"});
  await fs.writeFile(path.join(previewDir, filename), new Uint8Array(await preview.arrayBuffer()));
}
await fs.writeFile(path.join(previewDir, "inspection.json"), JSON.stringify({inspect: inspect.ndjson, errors: errors.ndjson, rows: rows.length, columns: columns.length}, null, 2));
const output = await SpreadsheetFile.exportXlsx(workbook);
await output.save(path.join(runDir, "Location Table.xlsx"));
console.log(JSON.stringify({output: path.join(runDir, "Location Table.xlsx"), previews: previewDir, rows: rows.length, columns: columns.length, table_sha256: tableHash}));
