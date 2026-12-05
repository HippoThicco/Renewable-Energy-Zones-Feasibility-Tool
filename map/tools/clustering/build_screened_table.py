"""Build technology-specific candidate fragments before any clustering.

Reads the saved public-data screen. Only status 3 enters the candidate tables;
status 1 and 2 remain in the parent audit and display rasters. No source refresh,
new siting rule, suitability score, or main-map mutation is performed.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import sys

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterio.features import shapes
from rasterio.transform import from_origin
from rasterio.warp import transform_bounds
from rasterio.windows import Window
from pyproj import Transformer
import shapely
from shapely.geometry import shape, box

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / ".clustering_dependencies"))
from scipy.ndimage import label

from build_location_table import TableBuilder, CRS, digest, read, write
from common import check_map_unchanged

SAMPLE_M = 20
PER_PARENT = 50
STATUS_NAMES = {1: "excluded", 2: "uncertain", 3: "potential"}
DEFAULT_BASELINE = ROOT / "outputs/clustering/2026-11-25-wellington-dufferin-01"


def fragment_labels(status: np.ndarray, height: int, width: int, node_prefix='WD'):
    """Keep every four-connected status-3 fragment within each 1 km parent.

    Stable IDs follow parent row, parent column, then the first raster pixel of
    each fragment. Diagonal contact alone does not join fragments.
    """
    if status.shape != (height * PER_PARENT, width * PER_PARENT):
        raise ValueError("Status shape does not match the recorded parent grid")
    if not np.isin(status, [1, 2, 3]).all():
        raise ValueError("Incomplete or unrecognised screening status")
    result = np.zeros(status.shape, dtype="int32")
    rows, parents = [], []
    for rr in range(height):
        for cc in range(width):
            ys, xs = slice(rr * 50, (rr + 1) * 50), slice(cc * 50, (cc + 1) * 50)
            tile = status[ys, xs]
            local, count = label(tile == 3)
            parent = f"{node_prefix}-R{rr:03d}-C{cc:03d}"
            summary = {"cell_id": parent, "row": rr, "col": cc, "node_count": int(count)}
            for code, name in STATUS_NAMES.items():
                pixels = int(np.count_nonzero(tile == code))
                summary[name + "_fraction"] = pixels / 2500
                summary[name + "_area_km2"] = pixels * SAMPLE_M**2 / 1e6
            parents.append(summary)
            if not count:
                continue
            offset = len(rows)
            result[ys, xs] = np.where(local > 0, local + offset, 0)
            sizes = np.bincount(local.ravel(), minlength=count + 1)
            for index in range(1, count + 1):
                node_id = f"{parent}-F{index:03d}"
                area = int(sizes[index]) * SAMPLE_M**2 / 1e6
                rows.append({"cell_id": node_id, "node_id": node_id,
                             "parent_cell_id": parent, "row": rr, "col": cc,
                             "fragment_index": index, "pixel_count": int(sizes[index]),
                             "area_km2": area, "fragment_area_km2": area,
                             "parent_potential_fraction": summary["potential_fraction"]})
    return result, rows, parents


def masked_means(values: np.ndarray, labels: np.ndarray, count: int):
    """Area-weighted mean over retained equal-area sample pixels only."""
    valid = labels > 0
    if not np.isfinite(values[valid]).all():
        raise ValueError("A retained candidate has missing native raster evidence")
    totals = np.bincount(labels[valid], weights=values[valid], minlength=count + 1)[1:]
    sizes = np.bincount(labels[valid], minlength=count + 1)[1:]
    return totals / sizes


def fragment_review_flags(labels, bits, count, catalog):
    """Union flags across each retained footprint without floating-point loss."""
    if bits.dtype != np.dtype('uint64') or bits.shape != labels.shape:
        raise ValueError('Review bits must be uint64 on the candidate grid')
    rules = {key: item for key, item in catalog.items() if item['channel'] == 'review'}
    registered = sum(int(item['bitmask']) for item in rules.values())
    if np.any(bits & np.uint64((2**64-1) ^ registered)):
        raise ValueError('Unregistered review flag bits')
    unions = np.zeros(count+1, dtype='uint64')
    np.bitwise_or.at(unions, labels.ravel(), bits.ravel())
    rows = []
    for value in unions[1:]:
        selected = [key for key,item in rules.items() if int(value) & int(item['bitmask'])]
        rows.append({'bits':str(int(value)), 'keys':'; '.join(selected),
                     'labels':'; '.join(rules[key]['label'] for key in selected)})
    return rows


def screening_source(screening_run=None):
    """Select an immutable run directly, or retain the legacy pointer default."""
    manifests = []
    if screening_run is None:
        pointer_path = Path("data/screening/config/current_siting_run.json")
        screening_run = read(pointer_path)["run"]
        manifests.append(pointer_path)
    path = (ROOT / screening_run).resolve()
    if path.is_dir():
        path = path / "run.json"
    try:
        relative = path.relative_to(ROOT)
    except ValueError as exc:
        raise ValueError("Screening run must be saved inside this project") from exc
    record = read(relative)
    if not record.get("run_id") or not isinstance(record.get("files"), dict):
        raise ValueError("Screening run needs a run_id and hashed files")
    if record.get("public_sources_only") is not True:
        raise ValueError("Screening run must declare public sources only")
    return relative, record, manifests


class ScreenedBuilder:
    def __init__(self, output: Path, baseline: Path, screening_run=None, study_config=None):
        self.output = output.resolve()
        self.base = TableBuilder(self.output, study_config=study_config)
        self.baseline = baseline.resolve() if study_config is None else None
        self.baseline_relative = str(self.baseline.relative_to(ROOT)) if self.baseline is not None else None
        if self.baseline is not None:
            self.old = json.loads((self.baseline / "location_table.json").read_text())
            self.meta = self.old["metadata"]
            if self.meta["bounds_projected"] != self.base.bounds or self.meta["crs"] != CRS:
                raise ValueError("Baseline grid differs from the selected study grid")
            if self.meta["cell_count"] != self.base.width * self.base.height:
                raise ValueError("Baseline cell count differs from recorded grid")
        else:
            if screening_run is None:
                raise ValueError('An explicit study needs an explicit screening run')
            self.old = None
            self.meta = {'region':self.base.region, 'bounds_projected':self.base.bounds, 'crs':CRS,
                         'cell_count':self.base.width*self.base.height}
        self.protection = check_map_unchanged()
        self.transform = from_origin(self.base.bounds[0], self.base.bounds[3], SAMPLE_M, SAMPLE_M)
        self.screen_path, self.screen, pointer_manifests = screening_source(screening_run)
        self.status_metadata = {}
        for path in [*pointer_manifests, self.screen_path, *self.base.manifest_paths.values()]:
            self.base.admit(path, source={"role": "Retained public source or preparation manifest"})
        if self.baseline is not None:
            for name in ["location_table.json", "source_manifest.json", "grid.json"]:
                self.base.admit(str((self.baseline / name).relative_to(ROOT)),
                                source={"role": "Original prototype grid and comparison baseline"})
        self.raster_cache = {}
        self.building_geometries = None

    def sample(self, path):
        """Read the native pixel containing each exact transformed sample centre.

        GDAL's approximate reprojection transformer can shift categorical edges.
        Explicit coordinate transformation and inverse-affine lookup avoid that
        ambiguity. Windowed native reads also avoid loading full Ontario rasters.
        """
        out = np.full((self.base.height * 50, self.base.width * 50), np.nan, dtype="float64")
        with rasterio.open(path) as ds:
            convert = Transformer.from_crs(CRS, ds.crs, always_xy=True)
            inverse = ~ds.transform
            xrow = self.base.bounds[0] + (np.arange(out.shape[1]) + .5) * SAMPLE_M
            for start in range(0, out.shape[0], 100):
                stop = min(start + 100, out.shape[0])
                yrow = self.base.bounds[3] - (np.arange(start, stop) + .5) * SAMPLE_M
                x = np.tile(xrow, stop - start)
                y = np.repeat(yrow, out.shape[1])
                sx, sy = convert.transform(x, y)
                cc = np.floor(inverse.a * sx + inverse.b * sy + inverse.c).astype("int64")
                rr = np.floor(inverse.d * sx + inverse.e * sy + inverse.f).astype("int64")
                valid = (rr >= 0) & (cc >= 0) & (rr < ds.height) & (cc < ds.width)
                if not valid.any():
                    continue
                rmin, rmax = int(rr[valid].min()), int(rr[valid].max())
                cmin, cmax = int(cc[valid].min()), int(cc[valid].max())
                native = ds.read(1, window=Window(cmin, rmin, cmax - cmin + 1, rmax - rmin + 1), masked=True)
                vals = native[rr[valid] - rmin, cc[valid] - cmin].astype("float64").filled(np.nan)
                block = out[start:stop].ravel()
                block[valid] = vals
        return out

    def raster(self, key):
        if key not in self.raster_cache:
            rec = self.base.raster_sources[key]
            path = self.base.admit(rec["raster"], rec["sha256"], rec)
            self.raster_cache[key] = self.sample(path)
        return self.raster_cache[key]

    def status(self, tech):
        names = [n for n in self.screen["files"] if tech in n and "status" in n and n.endswith(".tif")]
        if len(names) != 1:
            raise ValueError("Ambiguous saved screening status")
        path = self.screen_path.parent / names[0]
        admitted = self.base.admit(str(path), self.screen["files"][names[0]],
                                  {"role": "Technology-specific saved public-data regional screen",
                                   "run_id": self.screen["run_id"]})
        with rasterio.open(admitted) as source:
            if getattr(self.base, 'study_config', None) is not None:
                if (str(source.crs) != CRS or source.transform != self.transform or
                        (source.height,source.width) != (self.base.height*50,self.base.width*50)):
                    raise ValueError('Explicit study and screening raster grids do not match')
            resolution_m = None
            if source.crs and source.crs.is_projected:
                _, unit_factor = source.crs.linear_units_factor
                resolution_m = [abs(float(v)) * unit_factor for v in source.res]
            self.status_metadata[tech] = {
                "screening_source_grid": {"crs": str(source.crs), "resolution": list(source.res),
                                          "width": source.width, "height": source.height,
                                          "transform": list(source.transform)[:6]},
                "screening_resolution_m": resolution_m,
            }
        values = self.sample(admitted)
        if not np.isin(values, [1, 2, 3]).all():
            raise ValueError("Existing screen is incomplete in the pilot")
        return values.astype("uint8"), str(path)

    def write_raster(self, path, array, nodata=0):
        with rasterio.open(path, "w", driver="GTiff", height=array.shape[0], width=array.shape[1],
                           count=1, dtype=array.dtype, crs=CRS, transform=self.transform,
                           nodata=nodata, compress="deflate", tiled=True) as ds:
            ds.write(array, 1)

    def build_technology(self, tech):
        folder = self.output / tech
        if (folder / "location_table.json").exists():
            raise ValueError("Refusing to overwrite an existing candidate table")
        folder.mkdir(parents=True, exist_ok=True)
        status, source_path = self.status(tech)
        labels, rows, parents = fragment_labels(status, self.base.height, self.base.width, self.base.node_prefix)
        self.write_raster(folder / "status.tif", status)
        self.write_raster(folder / "node_labels.tif", labels)
        counts = {name: int(np.count_nonzero(status == code)) for code, name in STATUS_NAMES.items()}
        metadata = {"title": "Screened " + self.base.study_name + " candidate fragments", "date": "2026-11-27",
                    "technology": tech, "baseline_run": self.baseline_relative,
                    "study_name":self.base.study_name, "node_prefix":self.base.node_prefix,
                    "study_config":str(self.base.study_config_path.relative_to(ROOT)) if self.base.study_config_path else None,
                    "study_config_sha256":digest(self.base.study_config_path) if self.base.study_config_path else None,
                    "raster_manifest":self.base.manifest_paths['raster_manifest'],
                    "region": self.meta["region"], "bounds_projected": self.base.bounds,
                    "crs": CRS, "width": self.base.width, "height": self.base.height,
                    "cell_size_m": 1000, "sample_size_m": 20, "parent_cell_count": len(parents),
                    "node_count": len(rows), "cell_count": len(rows),
                    "status_counts": counts, "screening_counts": counts,
                    "screening_area_km2": {k: v * .0004 for k, v in counts.items()},
                    "candidate_area_km2": counts["potential"] * .0004,
                    "existing_siting_run": self.screen["run_id"], "status_source": source_path,
                    "screening_run_manifest": str(self.screen_path),
                    **self.status_metadata[tech],
                    "screening_source_limits": {key: self.screen[key] for key in
                                               ["source_resolution_notes", "geometry_limitations", "limitations", "review_flags"]
                                               if key in self.screen},
                    "status_definition": {"1": "Excluded", "2": "Uncertain", "3": "Potentially buildable regional screen"},
                    "eligibility": "Only saved status 3; excluded and uncertain samples never enter clustering",
                    "geometry": "Exact union of retained 20 m analysis pixels within each 1 km parent; four-edge connectivity; holes retained",
                    "aggregation": "All candidate attributes recalculated on retained fragments. Exact projected 20 m centres are transformed to each native CRS and read using inverse-affine pixel lookup. Vector areas use exact intersection divided by retained area.",
                    "coordinates": "Projected representative point inside each retained fragment; coordinates are not inferred project sites",
                    "resolution_limit": "20 m analysis pixels and fragment edges do not increase native source precision or establish exact clearance; screening source grid and source limitations are recorded separately",
                    "public_sources_only": True, "scoring_enabled": False, "ranking_enabled": False,
                    "empty_reason": "No status-3 land remains in this technology's saved pilot screen" if not rows else None,
                    "notes": ["Potentially buildable is regional screening evidence, not project approval or vacancy.",
                              "Fragments have unequal area; report eligible area, not node count, as land quantity.",
                              "All uncertain samples remain separate and visible; filtering does not reclassify uncertainty.",
                              "Partial parent cells retain only status-3 fragments; parent-centre filtering is not used.",
                              ("The parent grid and source table are retained unchanged in the original prototype." if self.baseline is not None
                               else "This study's explicit parent grid is saved separately; no previous region's table is reused.")]}
        geometries = [None] * len(rows)
        if rows:
            for geometry, value in shapes(labels, mask=labels > 0, transform=self.transform, connectivity=4):
                index = int(value) - 1
                if geometries[index] is not None:
                    raise ValueError("A fragment unexpectedly has multiple disconnected geometries")
                geometries[index] = shape(geometry)
            if any(g is None or not g.is_valid for g in geometries):
                raise ValueError("Invalid retained geometry")
            expected = np.asarray([r["area_km2"] * 1e6 for r in rows])
            if not np.allclose(shapely.area(geometries), expected, rtol=0, atol=1e-6):
                raise ValueError("Raster area and retained geometry differ")
        self.rows, self.geometries, self.labels = rows, np.asarray(geometries, dtype=object), labels
        self.columns = []
        self.frame = pd.DataFrame(rows)
        for key, unit, desc, kind in [
            ("cell_id", "", "Stable fragment identifier; not an entire 1 km cell", "text"),
            ("node_id", "", "Same stable fragment identifier used by the node raster", "text"),
            ("parent_cell_id", "", "Original 1 km baseline cell ID", "text"),
            ("row", "zero-based index", "Original parent row; multiple fragments may share it", "numeric"),
            ("col", "zero-based index", "Original parent column; multiple fragments may share it", "numeric"),
            ("fragment_index", "", "Four-connected fragment number within parent", "numeric"),
            ("pixel_count", "20 m samples", "Retained status-3 sample count", "numeric"),
            ("area_km2", "km²", "Retained fragment area, not gross parent area", "numeric"),
            ("fragment_area_km2", "km²", "Retained fragment area; alias of area_km2", "numeric"),
            ("parent_potential_fraction", "fraction 0–1", "Status-3 share of original 1 km parent", "numeric")]:
            self.definition(key, key.replace("_", " ").title(), unit, desc, "Recorded analysis grid", "identifier", kind)
            if not rows:
                self.frame[key] = pd.Series(dtype="object")
        # Empty technologies retain a complete schema without pretending to have observations.
        self.coordinates()
        self.resources_and_cover()
        self.vector_attributes()
        metadata['review_flag_provenance'] = self.screening_review_flags(tech)
        families = {"resources": ["wind_mean_mps"] if tech == "wind" else ["solar_ghi_kwh_m2_day"],
                    "terrain": ["slope_mean_deg"],
                    "land_cover": ["lc_" + k + "_fraction" for k in ["forest", "agriculture", "shrub_grass_bare"]],
                    "agriculture": ["soil_cli1_dominant_polygon"],
                    "grid_geography": ["nearest_hydro_lines_km", "nearest_hydro_sites_km"]}
        metadata["feature_policy"] = (
            "Hard constraints operate through the eligibility filter. Development, municipal-list, water, wetland, "
            "developed-cover and historical prime-area attributes remain audit/context fields, not fitted features. "
            "This prevents tiny differences at coarse screening boundaries from being amplified by variance scaling. "
            "Five candidate feature families remain: technology-specific resource, terrain, forest/agriculture/shrub cover, "
            "categorical soil class and mapped grid distances.")
        for col in self.columns:
            col["clustering_family"] = next((name for name, keys in families.items() if col["key"] in keys), "")
            col["role"] = "clustering" if col["clustering_family"] else col["role"]
            col["missing_count"] = int(self.frame[col["key"]].isna().sum())
        metadata["fine_source_overlap_m2"] = {
            key: float(np.sum(self.frame[key].to_numpy(dtype=float) * self.frame.area_km2.to_numpy(dtype=float) * 1e6))
            for key in ["built_up_fraction", "water_fraction", "wetlands_fraction", "protected_fraction",
                        "building_footprint_fraction", "lc_developed_fraction"]}
        metadata["fine_source_road_length_m"] = float(self.frame.road_length_km.sum() * 1000)
        metadata["fine_source_overlap_note"] = (
            "These finer-source overlaps are explicitly retained for review. The saved regional status remains the classification authority; "
            "its analysis pixels do not create exact clearance boundaries. Buildings and minor roads can remain permitted review context under the chosen rules. No new buffer or exclusion rule is silently introduced.")
        portable = json.loads(self.frame.to_json(orient="records", double_precision=15))
        write(folder / "location_table.json", {"metadata": metadata, "feature_groups": families,
                                               "columns": self.columns, "rows": portable})
        self.frame.to_csv(folder / "Candidate Locations.csv", index=False, float_format="%.12g")
        pd.DataFrame(self.columns).to_csv(folder / "Column Dictionary.csv", index=False)
        properties = ["cell_id", "node_id", "parent_cell_id", "area_km2", "fragment_area_km2"]
        gf = gpd.GeoDataFrame(self.frame[properties], geometry=self.geometries, crs=CRS).to_crs("EPSG:4326")
        write(folder / "cells.geojson", json.loads(gf.to_json(drop_id=True)))
        write(folder / "parent_summary.json", {"metadata": metadata, "rows": parents})
        pd.DataFrame(parents).to_csv(folder / "Parent Screening Audit.csv", index=False)
        print(f"{tech}: {len(rows)} fragments; {metadata['candidate_area_km2']:.4f} km² retained; excluded/uncertain preserved", flush=True)
        return metadata

    def definition(self, key, label_, unit="", description="", source="", role="context", kind="numeric"):
        self.columns.append({"key": key, "label": label_, "unit": unit, "description": description,
                             "source": source, "role": role, "type": kind})

    def add(self, key, values, label_, unit="", description="", source="", role="context", kind="numeric"):
        self.frame[key] = values
        self.definition(key, label_, unit, description, source, role, kind)

    def screening_review_flags(self, technology):
        filename = technology + '_reviews.tif'
        if filename not in self.screen['files']:
            return None
        catalog_name = 'Reason Catalog.json'
        if catalog_name not in self.screen['files']:
            raise ValueError('Screening review raster needs its hashed reason catalog')
        path = self.base.admit(str(self.screen_path.parent/filename), self.screen['files'][filename],
                              {'role':'Nonblocking review flags from selected screening run'})
        catalog_path = self.base.admit(str(self.screen_path.parent/catalog_name), self.screen['files'][catalog_name],
                                      {'role':'Matching screening reason catalog'})
        catalog = json.loads(catalog_path.read_text())
        with rasterio.open(path) as source:
            if (source.transform != self.transform or str(source.crs) != CRS or
                    (source.height,source.width) != self.labels.shape):
                raise ValueError('Review flags must align exactly with the retained 20 m candidate grid')
            bits = source.read(1)
        rows = fragment_review_flags(self.labels, bits, len(self.rows), catalog)
        for key, title, field in [('screen_review_bits','Screening review bits','bits'),
                                  ('screen_review_flag_keys','Screening review flag keys','keys'),
                                  ('screen_review_flags','Screening review flags','labels')]:
            self.add(key, [row[field] for row in rows], title, '',
                     'Union of matching public-data review flags across retained candidate pixels only; context, never a fitted feature or suitability score.',
                     str(self.screen_path.parent/catalog_name), kind='text')
        return {'raster':str(self.screen_path.parent/filename), 'catalog':str(self.screen_path.parent/catalog_name),
                'aggregation':'Bitwise union over each retained fragment; excluded and uncertain pixels omitted',
                'clustering_effect':'None; review context only'}

    def coordinates(self):
        points = shapely.point_on_surface(self.geometries)
        self.points = points
        x, y = shapely.get_x(points), shapely.get_y(points)
        lon, lat = Transformer.from_crs(CRS, "EPSG:4326", always_xy=True).transform(x, y)
        for key, values, unit in [("easting_m", x, "metres, EPSG:26917"), ("northing_m", y, "metres, EPSG:26917"),
                                  ("longitude", lon, "decimal degrees"), ("latitude", lat, "decimal degrees")]:
            self.add(key, values, "Fragment representative " + key, unit,
                     "Point on retained fragment surface; not the original full-cell centre or a proposed facility", "Recorded fragment geometry", "identifier")

    def resources_and_cover(self):
        n = len(self.rows)
        for source, key, title, unit in [("wind", "wind_mean_mps", "Mean wind speed at 100 m", "m/s"),
                                         ("solar", "solar_ghi_kwh_m2_day", "Annual average daily solar GHI", "kWh/m²/day"),
                                         ("slope", "slope_mean_deg", "Mean terrain slope", "degrees")]:
            values = masked_means(self.raster(source), self.labels, n) if n else []
            self.add(key, values, title, unit, "Mean of nearest-native values at retained 20 m sample centres only; no excluded or uncertain samples. Solar retains native 0.1-degree information.", self.base.raster_sources[source]["source_reference"])
        rec = self.base.raster_sources["crop_cover"]
        lookup = self.base.admit(rec["class_lookup"]["file"], rec["class_lookup"]["sha256"], rec["class_lookup"])
        codes = {int(x["Code"]) for x in csv.DictReader(lookup.open(encoding="cp1252"))}
        arr = self.raster("crop_cover") if n else np.empty((0, 0))
        groups = {"water": arr == 20, "developed": np.isin(arr, [34, 35]), "forest": np.isin(arr, [200, 210, 220, 230]),
                  "wetland": np.isin(arr, [80, 85]), "agriculture": (arr >= 120) & (arr <= 199),
                  "shrub_grass_bare": np.isin(arr, [30, 50, 60, 110]), "unknown": ~np.isin(arr, list(codes - {10}))}
        if n and not np.all(sum(x.astype("uint8") for x in groups.values())[self.labels > 0] == 1):
            raise ValueError("Unmapped crop class in retained candidate land")
        for name, mask in groups.items():
            values = masked_means(mask.astype(float), self.labels, n) if n else []
            self.add("lc_" + name + "_fraction", values, "Land cover: " + name.replace("_", " "), "fraction 0–1",
                     "Retained-fragment area share from nearest-native 20 m samples; observed cover, not planning designation", rec["source_reference"])

    def overlap(self, geometries, length=False):
        values, counts = np.zeros(len(self.rows)), np.zeros(len(self.rows), dtype=int)
        if not len(self.rows) or not len(geometries):
            return values, counts
        geoms = np.asarray(geometries, dtype=object)
        tree = shapely.STRtree(geoms)
        areas = self.frame.area_km2.to_numpy() * 1e6
        for i, fragment in enumerate(self.geometries):
            ids = tree.query(fragment, predicate="intersects")
            if not len(ids):
                continue
            pieces = shapely.intersection(geoms[ids], fragment)
            combined = shapely.union_all(pieces)
            values[i] = combined.length / 1000 if length else combined.area / areas[i]
            counts[i] = np.count_nonzero(shapely.length(pieces) > 0) if length else np.count_nonzero(shapely.area(pieces) > 0)
        if not length and np.any(values > 1 + 1e-7):
            raise ValueError("Source overlaps counted more than once")
        return values if length else np.clip(values, 0, 1), counts

    def buildings(self):
        if self.building_geometries is None:
            rec = read("data/screening/manifests/additional_buildings.json")
            self.base.admit("data/screening/manifests/additional_buildings.json", source={"role": "Retained building inventory manifest"})
            geoms = list(self.base.vector("buildings").geometry)
            bb = transform_bounds(CRS, "EPSG:3347", *self.base.bounds, densify_pts=21)
            for part in rec["parts"]:
                for item in part["gpkg_files"]:
                    path = self.base.admit(item["path"], item["sha256"],
                                           {"publisher": rec["publisher"], "source_url": rec["source_url"],
                                            "release_date": rec["release_date"], "limitations": rec["limitations"]})
                    frame = gpd.read_file(path, bbox=bb).to_crs(CRS)
                    frame = frame[frame.intersects(box(*self.base.bounds))]
                    geoms.extend(shapely.make_valid(frame.geometry.array))
            self.building_geometries = geoms
        return self.building_geometries

    def vector_attributes(self):
        n = len(self.rows)
        for source, key in [("built_up", "built_up"), ("water", "water"), ("wetlands", "wetlands"), ("protected", "protected")]:
            values = self.overlap(self.base.vector(source).geometry.array)[0] if n else []
            self.add(key + "_fraction", values, "Mapped " + key.replace("_", " ") + " area", "fraction 0–1",
                     "Exact union/intersection with retained fragment divided by retained fragment area; source and sampled screening boundaries can differ", self.base.prepared[source].get("source_url", ""))
        values, counts = self.overlap(self.buildings()) if n else ([], [])
        self.add("building_footprint_fraction", values, "Combined mapped building area", "fraction 0–1", "Combined retained StatCan ODB v3 and Ontario building polygons; overlaps unioned; denominator retained fragment area", "Saved public building inventories")
        self.add("building_source_records", counts, "Intersecting building source records", "records", "Not necessarily distinct buildings; overlapping source inventories retained")
        if n:
            roads = self.base.vector("roads")
            if "ROAD_ELEMENT_TYPE" in roads:
                roads = roads[roads["ROAD_ELEMENT_TYPE"] == "ROAD ELEMENT"]
            road_length = self.overlap(roads.geometry.array, length=True)[0]
        else:
            road_length = np.array([])
        self.add("road_length_km", road_length, "Mapped road length", "km", "Unioned road centreline length inside retained fragment; not road width or construction cost", self.base.prepared["roads"].get("source_url", ""))
        self.add("road_density_km_per_km2", road_length / self.frame.area_km2.to_numpy(dtype=float), "Mapped road density", "km/km²", "Retained road length divided by retained area; used for comparing unequal-area fragments", self.base.prepared["roads"].get("source_url", ""))
        for source, title in [("hydro_lines", "power line"), ("hydro_sites", "electrical station")]:
            if n:
                tree = shapely.STRtree(self.base.vector(source, full=True).geometry.array)
                _, distance = tree.query_nearest(self.points, return_distance=True, all_matches=False)
                values = distance / 1000
            else:
                values = []
            self.add("nearest_" + source + "_km", values, "Distance to mapped " + title, "km", "Planar distance from retained-fragment representative point to full saved Ontario inventory; no capacity or connectability inference", self.base.vector_sources[source]["source_url"])
        if n:
            agri = self.base.vector("agricultural_land_base")
            selected = agri[agri["Identification"].str.lower().str.contains("prime", na=False)]
            values = self.overlap(selected.geometry.array)[0]
        else:
            values = []
        self.add("historic_agri_prime_fraction", values, "2018 agriculture: prime", "fraction 0–1", "Historical GGH agricultural land-base overlap divided by retained fragment area; not current designation", self.base.prepared["agricultural_land_base"].get("source_url", ""))
        self.jurisdiction_and_soil()

    def jurisdiction_and_soil(self):
        n = len(self.rows)
        listing = read("data/public_sources/wco-september-2025.json")
        self.base.admit("data/public_sources/wco-september-2025.json", source=listing["source"])
        listed = {str(x["official_boundary_match"]["id"]) for x in listing["entries"] if x.get("official_boundary_match") and x["official_boundary_match"]["tier"] != "Upper Tier Municipality"}
        names, ids, records = [], [], []
        if n:
            f = self.base.vector("municipal")
            fids = f["MUNID"].astype(str).str.replace(r"\.0$", "", regex=True)
            unwilling = self.overlap(f.loc[fids.isin(listed)].geometry.array)[0]
            tree = shapely.STRtree(f.geometry.array)
            for point in self.points:
                ix = tree.query(point, predicate="intersects")
                if len(ix):
                    j = sorted(ix, key=lambda k: str(f.iloc[k]["MUNID"]))[0]
                    mid = str(f.iloc[j]["MUNID"]).removesuffix(".0")
                    names.append(str(f.iloc[j]["MUNICIPAL_NAME"])); ids.append(mid)
                    records.append("Direct-listed unwilling (wind)" if mid in listed else "No direct listing; support unverified")
                else:
                    names.append("Unmatched"); ids.append(""); records.append("Municipal join unknown")
        else:
            unwilling = []
        self.add("wind_unwilling_fraction", unwilling, "Direct-listed wind municipality area", "fraction 0–1", "Exact retained-fragment overlap with September 2025 wind list; solar treatment is not inferred", listing["source"]["url"])
        for key, vals, title in [("municipality", names, "Municipality at fragment representative"), ("municipal_id", ids, "Municipal ID"), ("wind_host_record", records, "Wind host record at fragment representative")]:
            self.add(key, vals, title, "", "Representative point inside fragment; fragments may still cross municipal boundaries", listing["source"]["url"], kind="text")
        classes, components = [], []
        if n:
            soil = self.base.vector("soil_cli")
            tree = shapely.STRtree(soil.geometry.array)
            for fragment in self.geometries:
                ix = tree.query(fragment, predicate="intersects")
                if not len(ix):
                    classes.append("UNKNOWN"); components.append(""); continue
                areas = shapely.area(shapely.intersection(soil.geometry.array[ix], fragment))
                if np.max(areas) <= 0:
                    classes.append("UNKNOWN"); components.append(""); continue
                row = soil.iloc[ix[int(np.argmax(areas))]]
                value = str(row["CLI1"]).strip().removesuffix(".0")
                classes.append(value if value in {"1", "2", "3", "4", "5", "6", "7", "O", "W"} else "UNKNOWN")
                components.append("; ".join(f"{row.get('CLI'+str(k),'?')}:{row.get('PERCENT'+str(k),'?')}%" for k in [1, 2, 3]))
            coverage = self.overlap(soil.geometry.array)[0]
        else:
            coverage = []
        self.add("soil_cli1_dominant_polygon", classes, "Soil CLI1 of dominant retained polygon", "", "Categorical primary component of largest soil polygon overlap with retained fragment; unknown remains explicit", self.base.prepared["soil_cli"].get("source_url", ""), kind="categorical")
        self.add("soil_components_dominant_polygon", components, "Published soil components", "", "Original components from dominant retained polygon; unreported components are not zero observations", self.base.prepared["soil_cli"].get("source_url", ""), kind="text")
        self.add("soil_mapping_fraction", coverage, "Soil mapping coverage", "fraction 0–1", "Unioned soil coverage divided by retained fragment area", self.base.prepared["soil_cli"].get("source_url", ""), "quality")

    def build(self):
        if (self.output / "source_manifest.json").exists():
            raise ValueError("Refusing to overwrite an existing screened run")
        self.output.mkdir(parents=True, exist_ok=True)
        technologies = {tech: self.build_technology(tech) for tech in ["wind", "solar"]}
        after = check_map_unchanged()
        study_path = str(self.base.study_config_path.relative_to(ROOT)) if self.base.study_config_path else None
        write(self.output / "screened_inputs.json", {"technologies": technologies, "baseline_run": self.baseline_relative,
                                                     "study_config":study_path})
        if study_path:
            write(self.output / 'grid.json', {'study_name':self.base.study_name,'study_config':study_path,
                'node_prefix':self.base.node_prefix,'bounds_projected':self.base.bounds,'crs':CRS,
                'width':self.base.width,'height':self.base.height,'cell_size_m':1000,'sample_size_m':20,
                'parent_cell_count':self.base.width*self.base.height,'nominal_area_km2':self.base.width*self.base.height})
        write(self.output / "source_manifest.json", {"inputs": self.base.records,
                                                     "baseline_run": self.baseline_relative,
                                                     "study_config":study_path,
                                                     "raster_manifest":self.base.manifest_paths['raster_manifest'],
                                                     "existing_siting_run": self.screen["run_id"],
                                                     "screening_run_manifest": str(self.screen_path),
                                                     "builder_sha256": digest(Path(__file__)),
                                                     "map_protection_before": self.protection, "map_protection_after": after})
        return technologies


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE)
    p.add_argument("--screening-run", type=Path, help="Saved screening run.json or run folder; does not change the current pointer")
    p.add_argument("--study-config",type=Path,help="Explicit regional grid and public-input manifests; no previous-region table is reused")
    args = p.parse_args()
    ScreenedBuilder(args.output, args.baseline, screening_run=args.screening_run,study_config=args.study_config).build()
