"""Independently audit a reviewed pilot against retained public source geometry.

Does not import the production classifier or evidence builder. Reconstructs each
rule mask from source attributes, checks every output pixel, and samples the old
screen in its native grid for a like-for-like transition table. Only the separate
Verification.json receipt is written; source files and the run manifest stay intact.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import sys

import numpy as np
import pyogrio
from pyproj import Transformer
import rasterio
from rasterio.features import rasterize
from rasterio.transform import Affine
from rasterio.warp import transform_bounds
from rasterio.windows import Window
import shapely
from shapely.geometry import box

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, DATA, check_map_unchanged, owned, read_json, relative, sha256, utc_now, write_json

BOTH = ('wind', 'solar')
EXCLUSIONS = {key: BOTH for key in ('dense_built_up', 'water', 'wetlands', 'protected', 'ansi',
    'natural_heritage', 'specialty_crops', 'soil_classes_1_3', 'forest_woodland', 'airport_footprint',
    'reserve', 'major_highway_footprint', 'generation_equipment_footprint', 'turbine_equipment_footprint',
    'station_equipment_footprint', 'transmission_corridor')}
EXCLUSIONS.update(unwilling_municipality=('wind',), airport_buffer_10km=('wind',),
    prime_agricultural_area=('solar',), candidate_agricultural_area=('solar',),
    crown_prohibition_wind=('wind',), crown_prohibition_solar=('solar',))
FOOTPRINT_EXCLUSIONS = {'building_footprint': BOTH, 'mapped_road_cell': BOTH}
REVIEWS = ('buildings', 'streams', 'soil_missing', 'soil_organic', 'soil_mixed', 'landcover_missing',
    'crown_policy_unresolved', 'ordinary_roads', 'aviation_review', 'slope_review', 'open_cover',
    'agriculture_review', 'infrastructure_geometry_unverified', 'unresolved_geometry')
DEFAULT_OLD = ROOT/'outputs/screening/2026-11-25-ontario-siting-02'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def soil_membership(frame):
    """Interpret each positive component; mixed low/high has no soil veto."""
    output = {key: np.zeros(len(frame), bool) for key in ('low', 'high', 'organic', 'missing', 'water')}
    if len(frame) == 0:
        output.update(mixed=np.zeros(0,bool),excluded=np.zeros(0,bool))
        return output
    reported = np.zeros(len(frame), bool)
    for i in range(1, 4):
        for index, (rating, proportion) in enumerate(zip(frame['CLI'+str(i)], frame['PERCENT'+str(i)])):
            try:
                percent = float(proportion)
            except (ValueError, TypeError):
                percent = float('nan')
            if not np.isfinite(percent):
                output['missing'][index] = True
                continue
            if percent <= 0:
                continue
            reported[index] = True
            value = str(rating).strip().upper().removesuffix('.0')
            category = ('low' if value in {'1','2','3'} else 'high' if value in {'4','5','6','7'}
                        else 'organic' if value == 'O' else 'water' if value == 'W' else 'missing')
            output[category][index] = True
    output['mixed'] = output['low'] & output['high']
    output['excluded'] = output['low'] & ~output['high']
    output['missing'] |= ~reported
    return output


def verify_catalog(catalog):
    """Accept immutable earlier catalogs and the appended footprint reasons."""
    legacy = set(EXCLUSIONS) | set(REVIEWS)
    require(set(catalog) in (legacy, legacy | set(FOOTPRINT_EXCLUSIONS)),
            'Unexpected or missing reviewed reason keys')
    exclusions = dict(EXCLUSIONS)
    exclusions.update({key:value for key,value in FOOTPRINT_EXCLUSIONS.items() if key in catalog})
    for channel, keys in [('exclusion', exclusions), ('review', REVIEWS)]:
        bits = []
        for key in keys:
            item = catalog[key]
            bit = item['bit']
            require(isinstance(bit, int) and 0 <= bit < 64, 'Invalid reason bit: '+key)
            require(item['channel'] == channel and int(item['bitmask']) == 1 << bit, 'Reason-channel mismatch: '+key)
            require(set(item['technologies']) == set(exclusions[key] if channel == 'exclusion' else BOTH), 'Wrong technology predicate: '+key)
            require(item['state'] == ('excluded' if channel == 'exclusion' else 'unresolved' if key == 'unresolved_geometry' else 'review'), 'Wrong reason state: '+key)
            bits.append(bit)
        require(len(bits) == len(set(bits)), 'Repeated reason bit within '+channel)


def scenario_settings(study, catalog):
    """Decode only the explicitly supported, recorded comparison choices."""
    supplied = study.get('screening_overrides', {})
    require(isinstance(supplied,dict), 'Screening overrides must be a mapping')
    allowed = {'airport_buffer_m','exclude_building_footprints','exclude_all_physical_roads',
               'road_representation','minimum_fragment_area_m2'}
    require(set(supplied).issubset(allowed), 'Unknown screening override')
    settings = {'airport_buffer_m':10000,'exclude_building_footprints':False,
                'exclude_all_physical_roads':False,'road_representation':'20m_centreline_touched_cells',
                'minimum_fragment_area_m2':0} | supplied
    require(type(settings['airport_buffer_m']) in (int,float) and settings['airport_buffer_m'] in (0,10000),
            'Unsupported airport-buffer comparison')
    for name, reason in [('exclude_building_footprints','building_footprint'),
                         ('exclude_all_physical_roads','mapped_road_cell')]:
        require(type(settings[name]) is bool,'Footprint settings must be boolean')
        if settings[name]:
            require(reason in catalog,'Footprint exclusion missing from reason catalog: '+reason)
    require(settings['road_representation'] == '20m_centreline_touched_cells',
            'Unknown road representation; do not infer an occupied width')
    require(type(settings['minimum_fragment_area_m2']) in (int,float) and settings['minimum_fragment_area_m2'] == 0,
            'This comparison has no minimum-area filter')
    return settings


def physical_road_rows(frame):
    """Only actual mapped road elements; no ferries or virtual connectivity."""
    require('ROAD_ELEMENT_TYPE' in frame.columns, 'Road-element type is required for physical-road exclusions')
    return frame.loc[frame.ROAD_ELEMENT_TYPE == 'ROAD ELEMENT'].copy()


def states_from_bits(exclusions, reviews, unresolved_bit):
    return np.where(exclusions != 0, 1, np.where((reviews & np.uint64(1 << unresolved_bit)) != 0, 2, 3)).astype('uint8')


def exact_native_grid(path, grid):
    """Explicit transformed centre lookup, never a display/reprojection warp."""
    shape, transform, crs = grid
    result = np.full(shape, np.nan, dtype='float32')
    with rasterio.open(path) as source:
        conversion = Transformer.from_crs(crs, source.crs, always_xy=True)
        for top in range(0, shape[0], 64):
            bottom = min(top+64, shape[0])
            rr, cc = np.indices((bottom-top, shape[1]))
            x, y = transform * (cc+.5, rr+top+.5)
            sx, sy = conversion.transform(x, y)
            col, row = (~source.transform) * (sx, sy)
            row, col = np.floor(row).astype('int64'), np.floor(col).astype('int64')
            require(((row >= 0) & (col >= 0) & (row < source.height) & (col < source.width)).all(), 'Source extent misses pilot: '+str(path))
            r0, r1, c0, c1 = row.min(), row.max()+1, col.min(), col.max()+1
            native = source.read(1, window=Window(int(c0), int(r0), int(c1-c0), int(r1-r0)), masked=True)
            result[top:bottom] = native[row-r0, col-c0].astype('float32').filled(np.nan)
    return result


class IndependentReview:
    def __init__(self, run, old):
        self.run, self.old = owned(run), owned(old)
        self.record = read_json(self.run/'run.json')
        self.record_hash = sha256(self.run/'run.json')
        self.catalog = read_json(self.run/'Reason Catalog.json')
        verify_catalog(self.catalog)
        require(self.record['public_sources_only'] is True, 'Public-source provenance missing')
        require(self.record['mode'] == 'reviewed_location_screen_no_scores', 'Wrong analysis mode')
        self.map_before = check_map_unchanged()
        self.pointers = {relative(p): sha256(p) for p in [DATA/'config/current_siting_run.json', ROOT/'data/clustering/current_screened_run.json'] if p.exists()}
        self.shape = (self.record['grid']['height'], self.record['grid']['width'])
        self.transform = Affine(*self.record['grid']['transform'])
        self.crs = self.record['grid']['crs']
        self.study = read_json(self.run/'Study Config.json') if self.record.get('study_config') else {}
        self.scenario = scenario_settings(self.study,self.catalog)
        if self.study:
            require(self.study == read_json(owned(self.record['study_config'])), 'Frozen study config changed')
            bounds = self.study['bounds']; sample = self.study['sample_m']
            expected_shape = (int(round((bounds[3]-bounds[1])/sample)),int(round((bounds[2]-bounds[0])/sample)))
            require(self.shape == expected_shape and self.crs == self.study['crs'] and
                    self.transform == Affine(sample,0,bounds[0],0,-sample,bounds[3]),'Result does not match requested study grid')
            require(sample == 20,'Unsupported verification sampling interval')
        else:
            bounds = (520000,4839000,580000,4905000)
            require(self.shape == (3300,3000) and self.crs == 'EPSG:26917' and
                    self.transform == Affine(20,0,520000,0,-20,4905000), 'Pilot grid changed')
        self.grid = self.shape, self.transform, self.crs
        self.domain = box(*bounds)
        self.sources = read_json(owned(self.study.get('vector_manifest',DATA/'manifests/vectors.json')))['layers']
        self.additional = read_json(DATA/'manifests/additional_sources.json')['layers']
        self.rasters = read_json(owned(self.study.get('raster_manifest',DATA/'manifests/rasters.json')))['layers']
        self.arrays = {}
        self.checked = {}; self.source_checks = {}; self.expected = {}; self.rule_samples = []
        self.footprint_inputs = {}; self.footprint_source_checks = {}

    def integrity(self):
        for name, digest in self.record['files'].items():
            require(sha256(self.run/name) == digest, 'Run artifact changed: '+name)
        inputs = read_json(self.run/'Source Inputs.json')
        for path, item in inputs.items():
            require(sha256(owned(path)) == item['sha256'], 'Source fingerprint changed: '+path)
        self.input_files = len(inputs)
        require(read_json(self.run/'Reviewed Matrix.json') == read_json(owned(self.record['review_record'])), 'Frozen matrix differs from approved record')
        for technology in BOTH:
            self.arrays[technology] = {}
            for channel in ('status','exclusions','reviews'):
                with rasterio.open(self.run/f'{technology}_{channel}.tif') as ds:
                    require((ds.height,ds.width) == self.shape and ds.transform == self.transform and str(ds.crs) == self.crs, 'Inconsistent result grid')
                    expected_dtype = 'uint8' if channel == 'status' else 'uint64'
                    require(ds.dtypes == (expected_dtype,), 'Wrong raster dtype: '+channel)
                    self.arrays[technology][channel] = ds.read(1)
            require(np.isin(self.arrays[technology]['status'], [1,2,3]).all(), 'Unknown or missing pilot status')
        print('Verified artifact, input, matrix and grid integrity', flush=True)

    def source(self, key, native=False, halo=0):
        record = (self.additional if native else self.sources)[key]
        path = owned(record.get('data_path') or record['geojson'])
        layer = record.get('layer')
        info = pyogrio.read_info(path, layer=layer)
        extent = box(self.domain.bounds[0]-halo,self.domain.bounds[1]-halo,self.domain.bounds[2]+halo,self.domain.bounds[3]+halo) if halo else self.domain
        bounds = transform_bounds(self.crs, info['crs'], *extent.bounds, densify_pts=101)
        frame = pyogrio.read_dataframe(path, layer=layer, bbox=bounds).to_crs(self.crs)
        frame = frame[frame.intersects(extent)].copy()
        frame.geometry = shapely.make_valid(frame.geometry.array)
        frame = frame[frame.geometry.notna() & ~frame.geometry.is_empty].reset_index(drop=True)
        self.source_checks[key] = {'original_source': relative(path), 'feature_count_selected': len(frame), 'halo_m': halo}
        return frame

    def occupied(self, geometries):
        return rasterize(((geometry,1) for geometry in geometries), out_shape=self.shape,
                         transform=self.transform, all_touched=True, dtype='uint8').astype(bool) if len(geometries) else np.zeros(self.shape,bool)

    def add(self, key, geometries):
        mask = self.occupied(geometries)
        self.expected[key] = self.expected.get(key, np.zeros(self.shape,bool)) | mask

    def check(self, key, mask=None):
        if mask is None:
            mask = self.expected.pop(key, np.zeros(self.shape,bool))
        rule = self.catalog[key]
        results = {}
        for tech in BOTH:
            expected = mask if tech in rule['technologies'] else np.zeros(self.shape,bool)
            array = self.arrays[tech]['exclusions' if rule['channel'] == 'exclusion' else 'reviews']
            observed = (array & np.uint64(int(rule['bitmask']))) != 0
            mismatch = int(np.count_nonzero(expected != observed))
            results[tech] = {'source_expected_pixels': int(expected.sum()), 'recorded_pixels': int(observed.sum()), 'mismatches': mismatch}
            require(mismatch == 0, f'{key}/{tech}: {mismatch:,} source-predicate mismatches')
            if rule['channel'] == 'exclusion':
                require((self.arrays[tech]['status'][expected] == 1).all(), f'{key}/{tech}: an exclusion was overridden')
        self.checked[key] = results
        if self.study and np.any(mask):
            indices = np.argwhere(mask)
            row,col = indices[len(indices)//2]
            self.rule_samples.append((key,int(row),int(col)))
        print('Verified source rule:', key, flush=True)

    def source_rules(self):
        # Load original cached publisher geometry, not the output's clipped evidence.
        for source, target in [('water','water'), ('wetlands','wetlands'), ('protected','protected'),
                               ('provincial_parks','protected'), ('conservation_reserves','protected')]:
            self.add(target, self.source(source, native=True).geometry.array)
        self.check('protected')
        for source, target in [('built_up','dense_built_up'), ('ansi','ansi'), ('natural_heritage','natural_heritage'), ('reserve','reserve')]:
            self.check(target, self.occupied(self.source(source).geometry.array))
        self.add('specialty_crops', self.source('specialty_crops').geometry.array)
        municipality = self.source('municipal')
        listing = read_json(ROOT/'data/public_sources/wco-september-2025.json')
        ids = {str(row['official_boundary_match']['id']) for row in listing['entries']
               if row.get('official_boundary_match') and row['official_boundary_match']['tier'] != 'Upper Tier Municipality'}
        selected = municipality.MUNID.astype(str).str.removesuffix('.0').isin(ids)
        self.check('unwilling_municipality', self.occupied(municipality[selected].geometry.array))
        agriculture = self.source('agricultural_land_base')
        agri_review = np.zeros(self.shape,bool)
        for value, key in [('Prime Agricultural Area','prime_agricultural_area'), ('Candidate Area','candidate_agricultural_area')]:
            mask = self.occupied(agriculture[agriculture.Identification == value].geometry.array)
            agri_review |= mask
            self.check(key, mask)
        if self.sources['agricultural_land_base'].get('scope_status') == 'outside_source_scope':
            agri_review[:] = True
        self.check('agriculture_review', agri_review)
        self.add('specialty_crops', agriculture[agriculture.Identification == 'Specialty Crop Area'].geometry.array)
        self.check('specialty_crops')
        soil = self.source('soil_cli')
        membership = soil_membership(soil)
        for category, key in [('excluded','soil_classes_1_3'), ('mixed','soil_mixed'), ('organic','soil_organic')]:
            self.check(key, self.occupied(soil[membership[category]].geometry.array))
        self.check('soil_missing', self.occupied(soil[membership['missing']].geometry.array) | ~self.occupied(soil.geometry.array))
        self.add('water', soil[membership['water']].geometry.array)
        airports = self.source('airports', halo=10001)
        self.check('airport_footprint', self.occupied(airports.geometry.array))
        airport_buffer = self.scenario['airport_buffer_m']
        self.check('airport_buffer_10km',self.occupied(airports.geometry.buffer(10000,quad_segs=32).array)
                   if airport_buffer else np.zeros(self.shape,bool))
        self.airports = {'source_airports': len(airports), 'outside_pilot_airports_considered': int((~airports.intersects(self.domain)).sum()),
                         'buffer_m': airport_buffer,
                         'interpretation': ('Study safeguard, not height clearance; all 200/250/300 m tip scenarios use this adopted screen.'
                                            if airport_buffer else 'Blanket distance exclusion disabled; original airport footprints remain excluded and aviation review remains nonblocking.')}
        crop = exact_native_grid(owned(self.rasters['crop_cover']['raster']), self.grid)
        with rasterio.open(self.run/'landcover_native_samples.tif') as ds:
            require(np.array_equal(ds.read(1), np.nan_to_num(crop,nan=0).astype('uint16')), 'Saved land-cover samples differ from native source')
        for key, codes in [('water',[20]), ('wetlands',[80,85]), ('forest_woodland',[200,210,220,230])]:
            self.check(key, self.expected.pop(key,np.zeros(self.shape,bool)) | np.isin(crop,codes))
        with owned(self.rasters['crop_cover']['class_lookup']['file']).open(encoding='cp1252') as stream:
            valid = {int(row['Code']) for row in csv.DictReader(stream)} - {0,10}
        self.check('landcover_missing', ~np.isin(crop,list(valid)))
        self.check('open_cover', np.isin(crop,[30,50,60,110]))
        del crop
        for source, key in [('roads','ordinary_roads'), ('buildings','buildings'), ('streams','streams'), ('crown','crown_policy_unresolved')]:
            self.check(key, self.occupied(self.source(source).geometry.array))
        self.footprint_rules()
        self.check('aviation_review', np.ones(self.shape,bool))
        self.check('slope_review', np.ones(self.shape,bool))
        if self.study.get('crown_policy_audit'):
            audit = read_json(owned(self.study['crown_policy_audit']))
            crown = self.source('crown')
            for tech in BOTH:
                excluded = {str(r['policy_ident']) for r in audit['records'] if r.get('verified_'+tech+'_prohibition') is True}
                self.check('crown_prohibition_'+tech,self.occupied(crown[crown.POLICY_IDENT.astype(str).isin(excluded)].geometry.array))

    def footprint_rules(self):
        if 'building_footprint' in self.catalog:
            mask = np.zeros(self.shape,bool)
            if self.scenario['exclude_building_footprints']:
                buildings = self.source('buildings')
                require(buildings.geom_type.isin(['Polygon','MultiPolygon']).all(),
                        'A building exclusion needs mapped polygons, not representative points')
                mask = self.occupied(buildings.geometry.array)
                components = self.sources['buildings'].get('source_components')
                if components:
                    # Rebuild the combined footprint from original LIO/ODB sources,
                    # not only the producer's merged GeoJSON and saved mask.
                    native_mask = np.zeros(self.shape,bool); counts = {}
                    for component in components:
                        original = self.original_component(component)
                        require(original.geom_type.isin(['Polygon','MultiPolygon']).all(),
                                'Native building component is not a footprint polygon')
                        native_mask |= self.occupied(original.geometry.array)
                        counts[component.get('id',component['input']['path'])] = len(original)
                    require(np.array_equal(mask,native_mask),'Combined building geometry differs from original public footprints')
                    self.footprint_source_checks['buildings'] = {'native_component_features':counts,
                        'mask_matches_original_components':True,'buffer_m':0,'touched_grid_area_km2':float(native_mask.sum()*.0004)}
            self.check('building_footprint',mask)
        if 'mapped_road_cell' in self.catalog:
            mask = np.zeros(self.shape,bool)
            if self.scenario['exclude_all_physical_roads']:
                roads = physical_road_rows(self.source('roads'))
                require(roads.geom_type.isin(['LineString','MultiLineString']).all(),
                        'Recorded road comparison is centreline-based, not an inferred polygon')
                mask = self.occupied(roads.geometry.array)
                road_record = self.sources['roads']
                if road_record.get('source_data_path'):
                    original = self.original_component({'input':{'path':road_record['source_data_path']},
                                                        'layer':road_record['source_layer']})
                    original = physical_road_rows(original)
                    native_mask = self.occupied(original.geometry.array)
                    require(np.array_equal(mask,native_mask),'Road exclusion differs from original physical ORN elements')
                    self.footprint_source_checks['roads'] = {'native_physical_features':len(original),
                        'mask_matches_native_physical_roads':True,'buffer_m':0,'width_inferred':False,
                        'touched_grid_area_km2':float(native_mask.sum()*.0004)}
            self.check('mapped_road_cell',mask)

    def original_component(self, component):
        """Verify a retained source and select its actual polygons/lines independently."""
        item = component['input']; path = owned(item['path'])
        if item.get('sha256'):
            actual = sha256(path)
            require(actual == item['sha256'],'Native footprint component changed: '+str(path))
            self.footprint_inputs[relative(path)] = actual
        if component.get('archive'):
            archive = component['archive']; archive_path = owned(archive['path'])
            require(sha256(archive_path) == archive['sha256'],'Native footprint archive changed')
            self.footprint_inputs[relative(archive_path)] = archive['sha256']
        layer = component.get('layer')
        info = pyogrio.read_info(path,layer=layer)
        bbox = transform_bounds(self.crs,info['crs'],*self.domain.bounds,densify_pts=101)
        frame = pyogrio.read_dataframe(path,layer=layer,bbox=bbox).to_crs(self.crs)
        frame.geometry = shapely.make_valid(frame.geometry.array)
        frame = frame[frame.geometry.notna() & ~frame.geometry.is_empty]
        return frame[frame.intersects(self.domain)].copy()

    def infrastructure(self):
        inputs = read_json(self.run/'Source Inputs.json')
        manifests = [owned(path) for path in inputs if Path(path).name == 'infrastructure_manifest.json' or
                     (Path(path).name == 'manifest.json' and 'reviewed_infrastructure' in path)]
        require(len(manifests) == 1, 'Ambiguous infrastructure source manifest')
        manifest = read_json(manifests[0])
        require(manifest.get('public_sources_only') is True, 'Infrastructure lacks public provenance')
        self.infrastructure_inputs = {}
        def fingerprint(item):
            path = owned(item['path'])
            require(sha256(path) == item['sha256'], 'Infrastructure native source changed: '+str(path))
            self.infrastructure_inputs[relative(path)] = item['sha256']
            return path
        station = manifest['canvec_stations']
        fingerprint(station['archive'])
        native_manifest = fingerprint(station['native_files'])
        native_members = read_json(native_manifest)
        for item in native_members if isinstance(native_members,list) else native_members['files']:
            fingerprint(item)
        station_path = owned(station['native_data_path'])
        info = pyogrio.read_info(station_path,layer=station['layer'])
        bbox = transform_bounds(self.crs,info['crs'],*self.domain.bounds,densify_pts=101)
        frame = pyogrio.read_dataframe(station_path,layer=station['layer'],bbox=bbox).to_crs(self.crs)
        frame = frame[frame.intersects(self.domain)].copy()
        frame.geometry = shapely.intersection(shapely.make_valid(frame.geometry.array),self.domain)
        require(frame.geom_type.isin(['Polygon','MultiPolygon']).all(), 'Station source is not polygonal')
        self.add('station_equipment_footprint',frame.geometry.array)
        road = manifest['major_highways']
        fingerprint(road['source_manifest'])
        road_source = self.additional['roads']
        native_manifest = fingerprint({'path':road_source['native_files_manifest'],'sha256':road_source['native_files_manifest_sha256']})
        for item in read_json(native_manifest)['files']:
            fingerprint(item)
        frame = pyogrio.read_dataframe(fingerprint(road['derived'])).to_crs(self.crs)
        require(frame.ROAD_CLASS.isin(['Freeway','Expressway / Highway']).all(), 'Non-major road promoted to critical infrastructure')
        require(frame.ROAD_ELEMENT_TYPE.eq('ROAD ELEMENT').all(), 'Nonphysical road promoted to critical infrastructure')
        events = pyogrio.read_dataframe(owned(road['source_data_path']),layer=road['event_table'],
                                       where="ROAD_CLASS IN ('Freeway','Expressway / Highway')")
        events = events.set_index('EVENT_ID')
        for _,segment in frame.iterrows():
            event = events.loc[segment.EVENT_ID]
            for field in ('ORN_ROAD_NET_ELEMENT_ID','FROM_MEASURE','TO_MEASURE','ROAD_CLASS'):
                require(event[field] == segment[field], 'Major-road segment differs from native class event: '+field)
        unresolved = self.occupied(frame.geometry.array)
        indicators = unresolved.copy()
        for source in ('clean_generation','wind_turbines','hydro_sites','hydro_lines'):
            frame = self.source(source)
            if source == 'hydro_lines':
                for field in ('CLASS_SUBTYPE','HYDRO_LINE_TYPE','FEATURE_TYPE','TYPE'):
                    if field in frame:
                        frame = frame[~frame[field].astype(str).str.contains('Submerged',case=False)]
            occupied = self.occupied(frame.geometry.array)
            indicators |= occupied
            if source != 'clean_generation':
                unresolved |= occupied
        self.check('infrastructure_geometry_unverified', indicators)
        self.check('unresolved_geometry', unresolved)
        for key,item in self.catalog.items():
            if item['channel'] != 'exclusion':
                continue
            if key not in self.checked:
                self.check(key)
        require(set(self.checked) == set(self.catalog), 'Some reason rules were not independently checked')

    def classification_and_comparison(self):
        old_record = read_json(self.old/'run.json')
        comparisons = {}
        for technology in BOTH:
            arrays = self.arrays[technology]
            expected = states_from_bits(arrays['exclusions'], arrays['reviews'], self.catalog['unresolved_geometry']['bit'])
            require(np.array_equal(expected, arrays['status']), technology+': status disagrees with exclusion precedence')
            for channel, label in [('exclusion','exclusions'), ('review','reviews')]:
                registered = sum(int(item['bitmask']) for item in self.catalog.values() if item['channel'] == channel)
                require(not np.any(arrays[label] & np.uint64((2**64-1)^registered)), 'Unregistered output bits')
            for code, label in [(1,'excluded'),(2,'unresolved'),(3,'potential')]:
                require(int(np.count_nonzero(arrays['status'] == code)) == self.record['counts'][technology][label], 'Run counts disagree with output')
            filename = technology+'_status.tif'
            require(sha256(self.old/filename) == old_record['files'][filename], 'Old screen changed')
            old = exact_native_grid(self.old/filename, self.grid)
            require(np.isin(old,[1,2,3]).all(), 'Old screen lacks complete pilot coverage')
            old = old.astype('uint8')
            counts = np.bincount((old.astype('int32')*4+arrays['status']).ravel(), minlength=16).reshape(4,4)[1:,1:]
            comparisons[technology] = {'old_status_order':['excluded','uncertain','potential'],
                'new_status_order':['excluded','unresolved','potential'], 'transition_pixel_counts':counts.tolist(),
                'transition_km2':(counts*.0004).tolist(), 'native_lookup':'Exact original source pixel containing each transformed 20 m centre; no warp or image sampling'}
        return comparisons

    def spot_checks(self):
        if self.study:
            return self.regional_spot_checks()
        checks = [
            ('soil_1_and_3',-80.5013306,43.7450933,{'soil_classes_1_3':True}),
            ('mixed_soil_5_and_3',-80.6481052,44.2501389,{'soil_classes_1_3':False,'soil_mixed':True}),
            ('soil_7',-80.0567558,44.1145793,{'soil_classes_1_3':False}),
            ('organic_soil',-80.3570326,44.2580768,{'soil_organic':True,'soil_classes_1_3':False}),
            ('unclassified_soil_in_Orangeville',-80.1134023,43.9098114,{'soil_missing':True,'dense_built_up':True}),
            ('soil_water',-80.3365597,43.7669662,{'water':True}),
            ('dense_Orangeville',-80.107946,43.9105332,{'dense_built_up':True}),
            ('prime_agriculture',-80.4401798,44.0002971,{'prime_agricultural_area':True,'agriculture_review':True}),
            ('candidate_agriculture',-80.0256489,43.9255264,{'candidate_agricultural_area':True,'agriculture_review':True}),
            ('unwilling_Amaranth',-80.233736,43.9810801,{'unwilling_municipality':True}),
            ('not_direct_listed_Melancthon',-80.2765984,44.1465997,{'unwilling_municipality':False}),
            ('isolated_building',-80.4797514,44.0199509,{'buildings':True,'dense_built_up':False}),
        ]
        project = Transformer.from_crs('EPSG:4326',self.crs,always_xy=True)
        rows = []
        for name, lon, lat, expected in checks:
            x,y = project.transform(lon,lat)
            col,row = (~self.transform)*(x,y); col,row = int(np.floor(col)),int(np.floor(row))
            for tech in BOTH:
                reasons = []
                for key,item in self.catalog.items():
                    value = int(self.arrays[tech]['exclusions' if item['channel']=='exclusion' else 'reviews'][row,col])
                    present = bool(value & int(item['bitmask']))
                    if present: reasons.append(key)
                    if key in expected:
                        require(present == (expected[key] and tech in item['technologies']), f'Spot check {name}/{tech}/{key} failed')
                rows.append({'location':name,'longitude':lon,'latitude':lat,'technology':tech,'row':row,'col':col,
                             'status':int(self.arrays[tech]['status'][row,col]),'reasons':reasons,'expected_predicates':expected,'passed':True})
        return rows

    def regional_spot_checks(self):
        """Sample independently reconstructed reason masks, plus surviving cells."""
        to_lonlat = Transformer.from_crs(self.crs,'EPSG:4326',always_xy=True)
        samples = list(self.rule_samples)
        for tech in BOTH:
            indices = np.argwhere(self.arrays[tech]['status'] == 3)
            if len(indices):
                row,col = indices[len(indices)//2]
                samples.append(('potential_'+tech,int(row),int(col)))
        rows = []
        for key,row,col in samples:
            lon,lat = to_lonlat.transform(*(self.transform*(col+.5,row+.5)))
            for tech in BOTH:
                reasons = [name for name,item in self.catalog.items()
                           if int(self.arrays[tech]['exclusions' if item['channel']=='exclusion' else 'reviews'][row,col]) & int(item['bitmask'])]
                if key.startswith('potential_'):
                    if key == 'potential_'+tech:
                        require(self.arrays[tech]['status'][row,col] == 3,'Surviving representative point changed')
                    expected = {key:True}
                else:
                    expected = {key:tech in self.catalog[key]['technologies']}
                    require((key in reasons) == expected[key],'Regional source spot check failed: '+key+'/'+tech)
                rows.append({'location':key,'longitude':lon,'latitude':lat,'technology':tech,'row':row,'col':col,
                             'status':int(self.arrays[tech]['status'][row,col]),'reasons':reasons,
                             'expected_predicates':expected,'selection':'Representative pixel from independently reconstructed source mask; not a field inspection','passed':True})
        return rows

    def finish(self):
        self.integrity()
        self.source_rules()
        self.infrastructure()
        comparisons = self.classification_and_comparison()
        samples = self.spot_checks()
        require(self.map_before == check_map_unchanged(), 'Main map protection changed')
        require(all(sha256(owned(path)) == digest for path,digest in self.pointers.items()), 'Current navigation pointer changed')
        require(sha256(self.run/'run.json') == self.record_hash, 'Run manifest changed during verification')
        receipt = {'passed':True,'created_utc':utc_now(),'run_id':self.record['run_id'],
            'run_manifest_sha256':self.record_hash,'verifier_sha256':sha256(Path(__file__)),
            'method':'Independent original-source predicates, complete pixel comparison, reason precedence, known-location checks and exact native old-screen comparison',
            'source_files_hash_verified':self.input_files,'source_inventory':self.source_checks,
            'additional_infrastructure_native_hashes_verified':self.infrastructure_inputs,
            'additional_footprint_native_hashes_verified':self.footprint_inputs,
            'footprint_source_checks':self.footprint_source_checks,
            'reason_checks':self.checked,'airports':self.airports,'spot_checks':samples,'old_new_comparison':comparisons,
            'screening_overrides':self.scenario,
            'old_screening_run':relative(self.old),'map_protection':self.map_before,'navigation_pointers_unchanged':self.pointers,
            'limitations':['Verifies faithful implementation of adopted study assumptions, not permitting, survey completeness or legal clearance.',
                'Polygon all-touched cells conservatively include up to one analysis-cell boundary overhang; physical source accuracy does not improve.',
                'Infrastructure geometry remains incomplete where the run labels it unresolved; off-feature unmapped infrastructure cannot be verified absent.',
                'Native road/station extraction provenance is preserved in the infrastructure source manifest; this verifier rechecks supplied footprints and indicators, not a new survey.']}
        write_json(self.run/'Verification.json',receipt)
        print('Verified reviewed pilot:',self.run,flush=True)
        return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run',type=Path,required=True)
    parser.add_argument('--old-run',type=Path,default=DEFAULT_OLD)
    args = parser.parse_args()
    IndependentReview(args.run,args.old_run).finish()


if __name__ == '__main__':
    main()
