"""Apply the reviewed, unranked location rules to a separate 20 m pilot grid.

Polygon intersections are conservative raster occupancy, not legal/property lines.
Unmeasured infrastructure is identified, never converted to an invented footprint.
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pyogrio
from pyproj import Transformer
import rasterio
from rasterio.features import rasterize
from rasterio.transform import from_origin
from rasterio.windows import Window
from rasterio.warp import transform_bounds
import shapely
from shapely.geometry import box

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, DATA, check_map_unchanged, owned, read_json, relative, sha256, utc_now, write_json
from regional_vector_masks import source_record, agriculture_source
from reviewed_rules import classify_reviewed, EXCLUSION_KEYS

CRS = 'EPSG:26917'
BOUNDS = (520000, 4839000, 580000, 4905000)
RESOLUTION = 20
SHAPE = (3300, 3000)
TRANSFORM = from_origin(BOUNDS[0], BOUNDS[3], RESOLUTION, RESOLUTION)
DEFAULT = ROOT / 'outputs/screening/2026-11-27-wellington-dufferin-reviewed-02'
INFRA = DATA / 'raw/2026-11-27/reviewed_infrastructure'


def screening_overrides(study):
    """Explicit comparison switches; legacy studies retain their reviewed choices."""
    defaults = {'airport_buffer_m':10000, 'exclude_building_footprints':False,
                'exclude_all_physical_roads':False,
                'road_representation':'20m_centreline_touched_cells',
                'minimum_fragment_area_m2':0}
    supplied = study.get('screening_overrides',{})
    if not isinstance(supplied,dict) or set(supplied)-set(defaults):
        raise ValueError('Unknown screening comparison setting')
    result = defaults | supplied
    if type(result['airport_buffer_m']) is not int or result['airport_buffer_m'] not in (0,10000):
        raise ValueError('Airport safeguard must be the reviewed 10000 m or explicitly removed (0 m)')
    for key in ('exclude_building_footprints','exclude_all_physical_roads'):
        if type(result[key]) is not bool:
            raise ValueError('Screening switches must be booleans: '+key)
    if result['road_representation'] != '20m_centreline_touched_cells':
        raise ValueError('No measured road width is available; do not infer one')
    if result['minimum_fragment_area_m2'] != 0:
        raise ValueError('No minimum fragment-area exclusion was requested')
    return result


def soil_predicates(frame):
    """Published component shares, without averaging or inventing sub-polygons."""
    required = {f'{prefix}{i}' for prefix in ('CLI', 'PERCENT') for i in (1, 2, 3)}
    if not required.issubset(frame.columns):
        raise ValueError('Missing soil component fields: ' + str(required - set(frame.columns)))
    low = np.zeros(len(frame), bool); high = low.copy(); organic = low.copy()
    missing = low.copy(); water = low.copy(); reported = low.copy()
    for i in (1, 2, 3):
        pct = np.asarray(frame[f'PERCENT{i}'], dtype=float)
        positive = np.isfinite(pct) & (pct > 0)
        value = frame[f'CLI{i}'].astype(str).str.strip().str.upper().str.replace(r'\.0$', '', regex=True)
        low |= positive & value.isin(['1', '2', '3']).to_numpy()
        high |= positive & value.isin(['4', '5', '6', '7']).to_numpy()
        organic |= positive & value.eq('O').to_numpy()
        water |= positive & value.eq('W').to_numpy()
        missing |= positive & ~value.isin(['1', '2', '3', '4', '5', '6', '7', 'O', 'W']).to_numpy()
        # Unknown proportions do not prove an absent component.
        missing |= ~np.isfinite(pct)
        reported |= positive
    mixed = low & high
    return {'excluded': low & ~mixed, 'mixed': mixed, 'organic': organic,
            'missing': missing | ~reported, 'water': water}


def native_samples(path, *, bounds=BOUNDS, crs=CRS, resolution=RESOLUTION, shape=SHAPE):
    """Exact nearest-native lookup at pilot cell centres; no warp approximation."""
    out = np.full(shape, np.nan, dtype='float32')
    with rasterio.open(path) as ds:
        transformer = Transformer.from_crs(crs, ds.crs, always_xy=True)
        for start in range(0, shape[0], 100):
            end = min(start + 100, shape[0])
            rr, cc = np.meshgrid(np.arange(start, end), np.arange(shape[1]), indexing='ij')
            x = bounds[0] + (cc + .5) * resolution
            y = bounds[3] - (rr + .5) * resolution
            sx, sy = transformer.transform(x, y)
            sc, sr = (~ds.transform) * (sx, sy)
            ri, ci = np.floor(sr).astype(int), np.floor(sc).astype(int)
            valid = (ri >= 0) & (ci >= 0) & (ri < ds.height) & (ci < ds.width)
            if not valid.all():
                raise ValueError('Required cached raster does not cover the pilot: ' + str(path))
            r0, r1, c0, c1 = ri.min(), ri.max()+1, ci.min(), ci.max()+1
            chunk = ds.read(1, window=Window(int(c0), int(r0), int(c1-c0), int(r1-r0)), masked=True)
            out[start:end] = chunk[ri-r0, ci-c0].astype('float32').filled(np.nan)
    return out


class ReviewedPilot:
    def __init__(self, output, infrastructure=None, study_config=None):
        self.study_path = owned(study_config) if study_config else None
        self.study = read_json(self.study_path) if self.study_path else {}
        if self.study_path:
            required = {'study_id','name','bounds','crs','sample_m','preparation_manifest','vector_manifest','raster_manifest','infrastructure'}
            if not isinstance(self.study,dict) or not required.issubset(self.study):
                raise ValueError('Explicit study configuration is incomplete; Wellington–Dufferin defaults are not substituted')
        self.overrides = screening_overrides(self.study)
        bounds = np.asarray(self.study.get('bounds', BOUNDS),dtype=float)
        if bounds.shape != (4,) or not np.isfinite(bounds).all():
            raise ValueError('Study bounds must contain four finite coordinates')
        self.bounds = tuple(float(v) for v in bounds)
        self.crs = self.study.get('crs', CRS)
        self.resolution = self.study.get('sample_m', RESOLUTION)
        if self.crs != CRS or self.resolution != 20:
            raise ValueError('This reviewed prototype requires EPSG:26917 and a 20 m analysis grid')
        width = (self.bounds[2]-self.bounds[0])/self.resolution
        height = (self.bounds[3]-self.bounds[1])/self.resolution
        if min(width,height) <= 0 or not np.allclose([width,height],np.round([width,height]),rtol=0,atol=1e-8):
            raise ValueError('Study bounds must fit an integral 20 m grid')
        self.shape = (int(round(height)),int(round(width)))
        self.transform = from_origin(self.bounds[0],self.bounds[3],self.resolution,self.resolution)
        self.output = output
        if output.exists():
            raise FileExistsError('Use a new run directory; completed and interrupted outputs are preserved: ' + str(output))
        output.mkdir(parents=True)
        self.before = check_map_unchanged()
        self.inputs = {}; self.evidence = {}; self.masks = {}; self.flags = {}; self.layer_sequence = {}
        self.infrastructure = owned(infrastructure or self.study.get('infrastructure',INFRA))
        self.prepared = read_json(owned(self.study.get('preparation_manifest',DATA / 'prepared/wellington_dufferin/preparation.json')))['layers']
        self.sources = read_json(owned(self.study.get('vector_manifest',DATA / 'manifests/vectors.json')))['layers']
        self.additional = read_json(DATA / 'manifests/additional_sources.json')['layers']
        self.rasters = read_json(owned(self.study.get('raster_manifest',DATA / 'manifests/rasters.json')))['layers']
        self.domain = box(*self.bounds)
        self.gpkg = output / 'Screening Evidence.gpkg'
        self.gaps = []
        if self.study_path:
            self.admit(self.study_path)
            for key in ('preparation_manifest','vector_manifest','raster_manifest'):
                self.admit(self.study[key])

    def admit(self, path, expected=None, metadata=None):
        path = owned(path)
        name = relative(path)
        if name not in self.inputs:
            actual = sha256(path)
            if expected and actual != expected:
                raise ValueError('Input fingerprint mismatch: ' + name)
            self.inputs[name] = {'sha256': actual, 'bytes': path.stat().st_size,
                                 'metadata': metadata or {}}
        return path

    def frame(self, key, full=False):
        record = (self.sources if full else self.prepared)[key]
        if record.get('status') != 'ok':
            raise ValueError('Source unavailable: ' + key)
        raw = self.sources[key]
        self.admit(raw['geojson'], raw['sha256'], raw)
        path = self.admit(record.get('path') or record['geojson'], record['sha256'], record)
        f = pyogrio.read_dataframe(path)
        if f.crs is None:
            raise ValueError('Missing source CRS: ' + key)
        # Keep outside airports before applying the agreed 10 km buffer.
        f = f.to_crs(self.crs)
        airport_query = box(self.bounds[0]-10000,self.bounds[1]-10000,self.bounds[2]+10000,self.bounds[3]+10000)
        f = f[f.intersects(airport_query if key == 'airports' else self.domain)].copy()
        return self.repair(f, key)

    def native(self, key):
        source = source_record(key, self.additional[key])
        record = self.additional[key]
        if record.get('native_files_manifest'):
            p = self.admit(record['native_files_manifest'], record['native_files_manifest_sha256'], source['evidence'])
            for item in read_json(p)['files']:
                self.inputs[item['path']] = {'sha256': item['sha256'], 'metadata': {'native_source': key}}
        else:
            self.admit(record['data_path'], record['sha256'], source['evidence'])
        bounds = transform_bounds(self.crs, source['crs'], *self.bounds, densify_pts=21)
        f = pyogrio.read_dataframe(source['path'], layer=source['layer'], bbox=bounds).to_crs(self.crs)
        f = f[f.intersects(self.domain)].copy()
        return self.repair(f, key)

    def repair(self, frame, key):
        bad = ~frame.geometry.is_valid
        repaired = int(bad.sum())
        if repaired:
            frame.loc[bad, 'geometry'] = shapely.make_valid(frame.loc[bad].geometry.array)
        if frame.geometry.isna().any() or frame.geometry.is_empty.any():
            raise ValueError('Unusable selected source geometry: ' + key)
        self.evidence.setdefault(key, {}).update(selected_features=len(frame), repaired_after_projection=repaired)
        return frame.reset_index(drop=True)

    def burn(self, key, frame, channel='exclusion', polygon=True, save=True):
        if polygon and len(frame) and not frame.geom_type.isin(['Polygon', 'MultiPolygon']).all():
            raise ValueError('Non-polygon supplied as occupied footprint: ' + key)
        geoms = frame.geometry.array
        out = rasterize(((g, 1) for g in geoms), out_shape=self.shape, transform=self.transform,
                        all_touched=True, dtype='uint8').astype(bool) if len(frame) else np.zeros(self.shape, bool)
        target = self.masks if channel == 'exclusion' else self.flags
        target[key] = target.get(key, np.zeros(self.shape, bool)) | out
        self.layer_sequence[key] = self.layer_sequence.get(key, 0) + 1
        layer = f'{key}__{self.layer_sequence[key]}'
        self.evidence.setdefault(key, {}).update(channel=channel,
            touched_pixels=int(np.count_nonzero(target[key])), rasterization='all_touched; 20 m grid; no geometric buffer')
        self.evidence[key].setdefault('components', []).append({'layer':layer, 'features':len(frame),
            'touched_pixels':int(np.count_nonzero(out)), 'saved':bool(save and len(frame))})
        if save and len(frame):
            clipped = frame.copy(); clipped.geometry = clipped.geometry.intersection(self.domain)
            clipped = clipped[~clipped.geometry.is_empty]
            pyogrio.write_dataframe(clipped, self.gpkg, layer=layer, driver='GPKG', geometry_type='Unknown')
        print(f'Evidence {key}: {len(frame):,} features, {np.count_nonzero(out)*.0004:,.3f} km² grid area', flush=True)
        return out

    def build(self):
        review_path = self.admit(DATA / 'config/rule_review_2026-11-27.json')
        review = read_json(review_path)
        write_json(self.output / 'Reviewed Matrix.json', review)
        if self.study:
            write_json(self.output / 'Study Config.json', self.study)
        if self.study.get('screening_overrides'):
            write_json(self.output / 'Scenario Decisions.json',{
                'source':'User instructions on 2026-11-27; changes scoped to this separate Huntsville comparison',
                'base_review_record':relative(review_path),
                'supersedes':['10 km blanket wind airport safeguard','isolated building footprints as review-only','ordinary physical roads as nonblocking'],
                'decisions':self.overrides,
                'other_exclusions':'Retained unchanged; no suitability scoring or minimum-area removal',
                'interpretation':'No airport buffer, house setback or guessed road-width buffer. Existing 20 m conservative raster boundary effects remain. Aviation review is nonblocking, not clearance.'})
        # Full source footprints, never the earlier 250 m exclusion masks.
        for key, target in [('water','water'), ('wetlands','wetlands'), ('protected','protected'),
                            ('provincial_parks','protected'), ('conservation_reserves','protected')]:
            self.burn(target, self.native(key))
        for key, target in [('built_up','dense_built_up'), ('ansi','ansi'), ('natural_heritage','natural_heritage'),
                            ('specialty_crops','specialty_crops'), ('reserve','reserve')]:
            self.burn(target, self.frame(key))

        municipal = self.frame('municipal')
        wco_path = self.admit('data/public_sources/wco-september-2025.json')
        wco = read_json(wco_path)
        listed = {str(e['official_boundary_match']['id']) for e in wco['entries']
                  if e.get('official_boundary_match') and e['official_boundary_match']['tier'] != 'Upper Tier Municipality'}
        ids = municipal.MUNID.astype(str).str.replace(r'\.0$', '', regex=True)
        self.burn('unwilling_municipality', municipal[ids.isin(listed)])
        self.evidence['unwilling_municipality']['source_url'] = wco['source']['url']
        self.evidence['unwilling_municipality']['names'] = municipal.loc[ids.isin(listed), 'MUNICIPAL_NAME'].tolist()

        agri = self.frame('agricultural_land_base')
        if 'Identification' not in agri:
            raise ValueError('Missing actual agricultural designation field Identification')
        for value, target in [('Prime Agricultural Area','prime_agricultural_area'),
                              ('Candidate Area','candidate_agricultural_area'),
                              ('Specialty Crop Area','specialty_crops')]:
            self.burn(target, agri[agri.Identification == value])
        self.evidence['agricultural_field_mapping'] = {'review_term':'LAND_TYPE', 'actual_field':'Identification',
            'note':'Verified schema alias; exact published category values, no assumed designation from crop cover.'}
        self.flags['agriculture_review'] = self.masks['prime_agricultural_area'] | self.masks['candidate_agricultural_area']

        soil = self.frame('soil_cli')
        predicates = soil_predicates(soil)
        self.burn('soil_classes_1_3', soil[predicates['excluded']])
        for predicate, target in [('mixed','soil_mixed'), ('organic','soil_organic'), ('missing','soil_missing')]:
            self.burn(target, soil[predicates[predicate]], 'review')
        coverage = rasterize(((g,1) for g in soil.geometry.array), out_shape=self.shape,
                             transform=self.transform, all_touched=True, dtype='uint8').astype(bool) if len(soil) else np.zeros(self.shape,bool)
        self.flags['soil_missing'] |= ~coverage
        # Do not turn a mixed polygon's unlocated water share into a whole-polygon
        # water footprint if this prototype is later run with different inputs.
        if predicates['water'].any():
            water_rows = soil[predicates['water']]
            pure_water = np.zeros(len(water_rows), dtype=float)
            for i in (1,2,3):
                pure_water += np.where(water_rows[f'CLI{i}'].astype(str).str.strip().str.upper() == 'W',
                                       np.asarray(water_rows[f'PERCENT{i}'], dtype=float), 0)
            if not np.allclose(pure_water, 100):
                raise ValueError('Mixed soil-water components require a separately reviewed geometry treatment; no invented water footprint.')
        self.burn('water', soil[predicates['water']])

        airports = self.frame('airports', full=True)
        self.burn('airport_footprint', airports)
        buffer_m = self.overrides['airport_buffer_m']
        buffers = airports.copy() if buffer_m else airports.iloc[:0].copy()
        if buffer_m:
            buffers.geometry = airports.geometry.buffer(buffer_m, resolution=32)
        self.burn('airport_buffer_10km', buffers)
        self.evidence['airport_buffer_10km'].update(buffer_m=buffer_m, tip_height_scenarios_m=[200,250,300],
            note=('Reviewed study safeguard, not aviation clearance.' if buffer_m else
                  'Blanket airport safeguard removed by user for this comparison. Airport footprints still excluded; nonblocking aviation review retained.'),
            source_vintage='2012 inventory')
        self.flags['aviation_review'] = np.ones(self.shape, bool)

        crop = self.rasters['crop_cover']
        crop_path = self.admit(crop['raster'], crop['sha256'], crop)
        lookup = self.admit(crop['class_lookup']['file'], crop['class_lookup']['sha256'], crop['class_lookup'])
        codes = {int(row['Code']) for row in csv.DictReader(lookup.open(encoding='cp1252'))}
        cover = native_samples(crop_path,bounds=self.bounds,crs=self.crs,resolution=self.resolution,shape=self.shape)
        # Developed cover alone cannot distinguish one farm building from a city.
        # Dense development uses the explicit public built-up footprint layer above.
        for target, values in [('forest_woodland',[200,210,220,230]), ('wetlands',[80,85]), ('water',[20])]:
            self.masks[target] = self.masks.get(target, np.zeros(self.shape,bool)) | np.isin(cover, values)
        self.flags['landcover_missing'] = ~np.isin(cover, list(codes - {0,10}))
        self.flags['open_cover'] = np.isin(cover, [30,50,60,110])
        self.flags['slope_review'] = np.ones(self.shape, bool)
        self.evidence['landcover'] = {'native_resolution_m':30, 'sample':'nearest native pixel at each 20 m grid centre',
            'developed_codes':[34,35], 'developed_treatment':('Context only unless within mapped built-up areas; separate mapped building footprints are excluded.' if self.overrides['exclude_building_footprints'] else 'Context only unless within mapped built-up areas; isolated buildings are review flags.'),
            'unknown_pixels':int(self.flags['landcover_missing'].sum())}
        self.write_raster('landcover_native_samples.tif', np.nan_to_num(cover, nan=0).astype('uint16'), nodata=None)
        del cover

        roads = self.frame('roads')
        buildings = self.frame('buildings')
        self.burn('ordinary_roads', roads, 'review', polygon=False)
        self.burn('buildings', buildings, 'review')
        if self.overrides['exclude_all_physical_roads']:
            if 'ROAD_ELEMENT_TYPE' not in roads:
                raise ValueError('Physical-road exclusion requires ROAD_ELEMENT_TYPE; no inference from generic lines')
            physical = roads[roads.ROAD_ELEMENT_TYPE.eq('ROAD ELEMENT')]
            self.burn('mapped_road_cell',physical,polygon=False)
            self.evidence['mapped_road_cell'].update(source_geometry='centreline',
                width_inferred=False,buffer_m=0,
                note='All physical road classes. Ferry and virtual connector lines are not physical road footprints. The 20 m crossed-cell proxy can remove adjacent ground; it is not pavement/ROW geometry.')
        if self.overrides['exclude_building_footprints']:
            self.burn('building_footprint',buildings)
            self.evidence['building_footprint'].update(buffer_m=0,
                note='All mapped building polygons, including small footprints; use/residential status is not inferred. No surrounding property or setback buffer. Touched 20 m cells conservatively overhang some source footprints.')
        self.burn('streams', self.frame('streams'), 'review', polygon=False)

        crown = self.frame('crown')
        self.burn('crown_policy_unresolved', crown, 'review')
        self.evidence['crown_policy_unresolved']['note'] = 'Unclear/missing Crown policy is nonblocking. Policy polygons are not ownership parcels. Pilot policy review attached separately; park/reserve exclusions apply independently.'
        if self.study.get('crown_policy_audit'):
            audit_path = self.admit(self.study['crown_policy_audit'])
            audit = read_json(audit_path)
            write_json(self.output/'Crown Policy Audit.json',audit)
            for tech in ('wind','solar'):
                excluded_ids = {str(r['policy_ident']) for r in audit['records'] if r.get('verified_'+tech+'_prohibition') is True}
                self.burn('crown_prohibition_'+tech,crown[crown.POLICY_IDENT.astype(str).isin(excluded_ids)])

        # An out-of-scope historical agricultural map is not evidence that no
        # designations exist. Unclear policy remains nonblocking under the review.
        for key,record in self.sources.items():
            if record.get('scope_status') == 'outside_source_scope':
                self.gaps.append(f"{key}: outside the retained source's mapping scope; no absence/clearance claim. {record.get('scope_note','')}")
                if key == 'agricultural_land_base':
                    self.flags['agriculture_review'] = np.ones(self.shape,bool)

        self.infrastructure_masks()
        self.finish()

    def infrastructure_masks(self):
        manifest = self.admit(self.infrastructure / 'infrastructure_manifest.json')
        info = read_json(manifest)
        if info.get('public_sources_only') is not True:
            raise ValueError('Public infrastructure evidence manifest required')
        # Native public polygons are historical station-site footprints, not parcels
        # or invented point buffers. Their source age remains a material limitation.
        station = info['canvec_stations']; rec = station['derived']
        self.admit(station['archive']['path'], station['archive']['sha256'], station)
        path = self.admit(rec['path'], rec['sha256'], station)
        f = self.repair(pyogrio.read_dataframe(path).to_crs(self.crs), 'station_equipment_footprint')
        self.burn('station_equipment_footprint', f)
        self.evidence['station_equipment_footprint']['note'] = f"Mapped historical transformer-station site footprints (source dates: {station['pilot_feature_dates']}), not individual equipment outlines or proof of current occupation."
        self.gaps.extend(station['limitations'])
        road = info['major_highways']; rec = road['derived']
        path = self.admit(rec['path'], rec['sha256'], road)
        f = self.repair(pyogrio.read_dataframe(path).to_crs(self.crs), 'major_highway_unmeasured')
        a = self.burn('infrastructure_geometry_unverified', f, 'review', polygon=False, save=False)
        self.masks['unresolved_geometry'] = a.copy()
        if len(f):
            pyogrio.write_dataframe(f, self.gpkg, layer='major_highway_unmeasured', driver='GPKG', geometry_type='Unknown')
        self.gaps.extend(road['limitations'])
        self.gaps.extend(f"{g['rule']}: {g['missing']}. Available: {g['available']}." for g in info['gaps'])
        # Known public point/line records localize unresolved occupancy; the 20 m
        # cell is an indicator, not a claimed equipment footprint or corridor width.
        for key in ('clean_generation','wind_turbines','hydro_sites','hydro_lines'):
            f = self.frame(key)
            if key == 'hydro_lines':
                for col in ('CLASS_SUBTYPE','HYDRO_LINE_TYPE','FEATURE_TYPE','TYPE'):
                    if col in f:
                        f = f[~f[col].astype(str).str.contains('Submerged', case=False)]
            a = self.burn('infrastructure_geometry_unverified', f, 'review', polygon=False, save=False)
            if key != 'clean_generation':
                self.masks['unresolved_geometry'] |= a
            if len(f):
                pyogrio.write_dataframe(f, self.gpkg, layer=key+'_unmeasured', driver='GPKG', geometry_type='Unknown')
        self.gaps.append('Equipment point cells and major-highway/transmission line crossings are unresolved indicators at 20 m, not measured equipment/ROW widths. Unmapped or wider footprints may extend beyond them; green means passes mapped study rules, not fully verified infrastructure clearance. Generation project representative points remain nonblocking context because they do not reliably locate equipment.')
        if self.overrides['exclude_all_physical_roads']:
            self.gaps.append('Roads are excluded using all 20 m cells crossed by their mapped physical centrelines. This approximation does not establish pavement widths; it can include adjacent land and miss portions of wider roads.')
        if self.overrides['exclude_building_footprints']:
            self.gaps.append('Mapped building polygons are excluded without added setbacks. Conservative 20 m touched cells can extend outside small footprints; unrecorded/current buildings remain a coverage limitation.')

    def write_raster(self, name, array, nodata=0):
        with rasterio.open(self.output / name, 'w', driver='GTiff', width=self.shape[1], height=self.shape[0], count=1,
                           crs=self.crs, transform=self.transform, dtype=array.dtype, nodata=nodata,
                           compress='deflate', tiled=True, blockxsize=256, blockysize=256) as ds:
            ds.write(array,1)

    def finish(self):
        # Absence of an exclusion key means no positive mapped footprint was admitted,
        # never a claim that the relevant infrastructure does not exist.
        counts = {}; catalog = None
        for tech in ('wind','solar'):
            result = classify_reviewed(tech, np.ones(self.shape, bool), self.masks, self.flags)
            for key, suffix in [('status','status'), ('exclusion_bits','exclusions'), ('review_bits','reviews')]:
                self.write_raster(f'{tech}_{suffix}.tif', result[key])
            counts[tech] = result['counts']; catalog = result['catalog']
            print(tech, result['counts']['excluded'], result['counts']['unresolved'], result['counts']['potential'], flush=True)
            del result
        write_json(self.output / 'Evidence Inventory.json', self.evidence)
        write_json(self.output / 'Source Inputs.json', self.inputs)
        write_json(self.output / 'Reason Catalog.json', catalog)
        after = check_map_unchanged()
        files = {p.name: sha256(p) for p in sorted(self.output.iterdir()) if p.is_file()}
        run = {'schema_version':1, 'run_id':self.output.name, 'created_utc':utc_now(),
            'public_sources_only':True, 'mode':'reviewed_location_screen_no_scores',
            'study_name':self.study.get('name','Wellington–Dufferin'),
            'study_config':relative(self.study_path) if self.study_path else None,
            'screening_overrides':self.overrides,
            'grid':{'crs':self.crs,'bounds':list(self.bounds),'resolution_m':self.resolution,'width':self.shape[1],'height':self.shape[0],
                    'transform':list(self.transform)[:6], 'domain':self.study.get('region_description',self.study.get('grid_note','same 60 × 66 km rectangle as original Wellington–Dufferin pilot, not administrative county boundaries'))},
            'counts':counts,'files':files,'map_protection':after,
            'review_record':relative(DATA/'config/rule_review_2026-11-27.json'),
            'source_resolution_notes':['20 m analysis grid; polygons conservatively mark every touched cell. Grid area includes boundary overhang and is not exact developable area.',
                'AAFC land cover remains 30 m categorical evidence sampled at 20 m centres. Source ages, gaps and survey accuracy remain unchanged.',
                ('No 550 m building buffer or minimum-area filter. Physical road crossings and building footprints are excluded only when explicitly enabled for this comparison. No slope cutoff, yield threshold, distance score or suitability ranking.')],
            'geometry_limitations':self.gaps,
            'review_flags':'Nonblocking flags stay with the result; known exclusions override flags. Only localized critical unmeasured infrastructure uses uncertain status.',
            'labels':{'1':'Excluded by reviewed study rules','2':'Unresolved infrastructure geometry','3':'Potentially feasible under mapped study rules'},
            'unimplemented_positive_footprints':[key for key in ('major_highway_footprint','generation_equipment_footprint','turbine_equipment_footprint','transmission_corridor') if key not in self.masks],
            'code':{relative(Path(__file__)):sha256(Path(__file__)),relative(Path(__file__).with_name('reviewed_rules.py')):sha256(Path(__file__).with_name('reviewed_rules.py'))}}
        write_json(self.output/'run.json',run)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output',type=Path,default=DEFAULT)
    p.add_argument('--infrastructure',type=Path)
    p.add_argument('--study-config',type=Path)
    args = p.parse_args()
    ReviewedPilot(args.output.resolve(),args.infrastructure.resolve() if args.infrastructure else None,args.study_config).build()


if __name__ == '__main__':
    main()
