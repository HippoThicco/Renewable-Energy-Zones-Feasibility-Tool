"""Build an unfiltered, reproducible regional attribute table from saved public data.

No network requests, suitability scores, new approval rules or changes to the main map.
"""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import sys

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterio.warp import reproject, transform_bounds, Resampling
from rasterio.windows import from_bounds, Window
from rasterio.transform import from_origin
from pyproj import Transformer
import shapely
from shapely.geometry import box, mapping

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools/screening'))
from common import check_map_unchanged
CRS = 'EPSG:26917'
DEFAULT = ROOT / 'outputs/clustering/2026-11-25-wellington-dufferin-01'
IDENTIFIER_METADATA = {
    'row': ('zero-based index', 'Grid row counted southward from the recorded northern edge; used for adjacency.'),
    'col': ('zero-based index', 'Grid column counted eastward from the recorded western edge; used for adjacency.'),
    'easting_m': ('metres, EPSG:26917', 'Projected cell-centre easting; location identifier, not a fitted clustering attribute.'),
    'northing_m': ('metres, EPSG:26917', 'Projected cell-centre northing; location identifier, not a fitted clustering attribute.'),
    'area_km2': ('nominal km², projected', 'Area of the complete 1 km square in the recorded projected CRS; not usable or developable area.'),
    'longitude': ('decimal degrees, WGS84', 'Cell-centre longitude transformed from the projected grid; not positional uncertainty.'),
    'latitude': ('decimal degrees, WGS84', 'Cell-centre latitude transformed from the projected grid; not positional uncertainty.'),
}

def complete_dictionary(columns):
    for column in columns:
        if column['key'] in IDENTIFIER_METADATA:
            column['unit'], column['description'] = IDENTIFIER_METADATA[column['key']]
            column['source'] = 'Derived from the recorded EPSG:26917 study grid'
        if column['key'] == 'soil_components_dominant_polygon':
            column['description'] += ' Literal nan or None denotes an unreported source component; a 0% component is not present.'
    return columns

def read(path):
    return json.loads((ROOT / path).read_text())

def digest(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(8 * 1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()

def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n')

def study_configuration(path):
    """Read an explicit regional study without changing any active-run pointer."""
    path = (ROOT / path).resolve()
    if not path.is_relative_to(ROOT.resolve()):
        raise ValueError('Study configuration must belong to this independent project')
    config = read(path)
    if config.get('crs') != CRS or config.get('cell_size_m') != 1000 or config.get('sample_m') != 20:
        raise ValueError('Clustering requires EPSG:26917, 1 km parents and 20 m analysis samples')
    bounds = np.asarray(config['bounds'], dtype=float)
    if bounds.shape != (4,) or not np.isfinite(bounds).all() or np.any(bounds[2:] <= bounds[:2]):
        raise ValueError('Invalid projected study bounds')
    sizes = (bounds[2:] - bounds[:2]) / 1000
    if not np.allclose(sizes, np.round(sizes), atol=1e-8, rtol=0):
        raise ValueError('Study dimensions must contain whole 1 km parent cells')
    for key in ['study_id', 'name', 'node_prefix', 'vector_manifest', 'preparation_manifest', 'raster_manifest']:
        if not config.get(key):
            raise ValueError('Study configuration lacks ' + key)
    if not str(config['node_prefix']).isalnum():
        raise ValueError('Study node prefix must be alphanumeric')
    return path, config


class TableBuilder:
    def __init__(self, output, replace_draft=False, study_config=None):
        self.output = output
        self.replace_draft = replace_draft
        self.protection = check_map_unchanged()
        self.records = {}
        self.columns = []
        self.study_config_path, self.study_config = (study_configuration(study_config)
                                                     if study_config is not None else (None, None))
        self.manifest_paths = {
            'raster_manifest': 'data/screening/manifests/rasters.json',
            'preparation_manifest': 'data/screening/prepared/wellington_dufferin/preparation.json',
            'vector_manifest': 'data/screening/manifests/vectors.json'}
        self.study_name = 'Wellington–Dufferin'
        self.node_prefix = 'WD'
        self.region = 'Projected rectangular study window near Wellington–Dufferin, including neighbouring municipalities'
        if self.study_config is not None:
            self.manifest_paths = {key: self.study_config[key] for key in self.manifest_paths}
            self.study_name = self.study_config['name']
            self.node_prefix = self.study_config['node_prefix']
            self.region = self.study_config.get('region_description', self.study_name + ' projected study square')
            self.bounds = list(map(float, self.study_config['bounds']))
            self.bbox = list(transform_bounds(CRS, 'EPSG:4326', *self.bounds, densify_pts=21))
            self.admit(self.study_config_path, source={'role':'Explicit regional study definition'})
        else:
            self.bbox = [-80.75, 43.7, -80.0, 44.3]
            bounds = transform_bounds('EPSG:4326', CRS, *self.bbox, densify_pts=21)
            self.bounds = [math.ceil(bounds[0]/1000)*1000, math.ceil(bounds[1]/1000)*1000,
                           math.floor(bounds[2]/1000)*1000, math.floor(bounds[3]/1000)*1000]
        self.raster_sources = read(self.manifest_paths['raster_manifest'])['layers']
        self.prepared = read(self.manifest_paths['preparation_manifest'])['layers']
        self.vector_sources = read(self.manifest_paths['vector_manifest'])['layers']
        xmin,ymin,xmax,ymax = self.bounds
        self.width, self.height = round((xmax-xmin)/1000), round((ymax-ymin)/1000)
        self.transform = from_origin(xmin,ymax,1000,1000)
        rr,cc = np.indices((self.height,self.width))
        self.rows,self.cols = rr.ravel(),cc.ravel()
        self.x,self.y = xmin+(self.cols+.5)*1000,ymax-(self.rows+.5)*1000
        self.cells = shapely.box(self.x-500,self.y-500,self.x+500,self.y+500)
        self.centres = shapely.points(self.x,self.y)
        self.frame = pd.DataFrame()
        self.vectors = {}

    def admit(self,path,expected=None,source=None):
        path = ROOT / path
        name = str(path.relative_to(ROOT))
        if name not in self.records:
            actual = digest(path)
            if expected and actual != expected:
                raise ValueError('Source fingerprint changed: '+name)
            self.records[name] = {'sha256':actual,'bytes':path.stat().st_size,'source':source or {}}
        return path

    def add(self,key,values,label,unit='',description='',source='',role='context',kind='numeric'):
        self.frame[key] = values
        self.columns.append({'key':key,'label':label,'unit':unit,'description':description,
                             'source':source,'role':role,'type':kind})

    def samples(self,path,band=1):
        """Sample native rasters at a regular 20 m lattice inside each 1 km cell.

        A rotated-CRS GDAL average is not an exact footprint-area integral.
        Explicit metric subcells make the estimator and convergence check clear.
        """
        out = np.full((self.height*50,self.width*50),np.nan,dtype='float32')
        with rasterio.open(path) as ds:
            reproject(rasterio.band(ds,band),out,src_transform=ds.transform,src_crs=ds.crs,
                      src_nodata=ds.nodata,dst_transform=from_origin(self.bounds[0],self.bounds[3],20,20),
                      dst_crs=CRS,dst_nodata=np.nan,resampling=Resampling.nearest)
        return out.reshape(self.height,50,self.width,50)

    def warp(self,path,band=1,method=Resampling.average):
        samples=self.samples(path,band)
        if not np.isfinite(samples).all():raise ValueError('Missing native samples in required raster: '+str(path))
        return (samples.max(axis=(1,3)) if method==Resampling.max else samples.mean(axis=(1,3),dtype='float64')).ravel()

    def resources(self):
        for key,out,label,unit in [('wind','wind_mean_mps','Mean wind speed at 100 m','m/s'),
                                   ('slope','slope_mean_deg','Mean terrain slope','degrees')]:
            r=self.raster_sources[key];p=self.admit(r['raster'],r['sha256'],r)
            v=self.warp(p)
            if not np.isfinite(v).all():raise ValueError('Incomplete required resource: '+key)
            self.add(out,v,label,unit,'Approximate cell mean from 2,500 equally weighted 20 m subcell centres using nearest native values; not plant yield or buildability.',r['source_reference'],'clustering')
            if key=='slope':
                self.add('slope_max_deg',self.warp(p,method=Resampling.max),'Maximum sampled terrain slope','degrees','Maximum among 2,500 nearest-native 20 m subcell samples, not an exact native-pixel maximum.',r['source_reference'])
        r=self.raster_sources['solar'];p=self.admit(r['raster'],r['sha256'],r)
        with rasterio.open(p) as ds:
            lon,lat=Transformer.from_crs(CRS,ds.crs,always_xy=True).transform(self.x,self.y)
            vals=np.array([v[0] for v in ds.sample(zip(lon,lat),indexes=1)])
            sr,sc=rasterio.transform.rowcol(ds.transform,lon,lat)
        if not np.isfinite(vals).all():raise ValueError('Incomplete annual solar values')
        self.add('solar_ghi_kwh_m2_day',vals,'Annual average daily solar GHI','kWh/m²/day','Native annual-band pixel at cell centre. Source resolution is 0.1 degree (roughly 10 km), not 1 km.',r['source_reference'],'clustering')
        self.add('solar_native_pixel',[f'{a}:{b}' for a,b in zip(sr,sc)],'Solar source pixel ID','','Repeated IDs share the same coarse source pixel.',r['source_reference'],kind='text')
        self.add('resource_values_present',np.ones(len(vals),dtype=int),'Resource values present','0/1','Numerical wind, solar and slope values available; not real-world completeness.','',kind='numeric')

    def landcover(self):
        r=self.raster_sources['crop_cover'];p=self.admit(r['raster'],r['sha256'],r)
        lookup=self.admit(r['class_lookup']['file'],r['class_lookup']['sha256'],r['class_lookup'])
        codes={int(x['Code']) for x in csv.DictReader(lookup.open(encoding='cp1252'))}
        arr=self.samples(p)
        unknown=~np.isin(arr,list(codes-{10}))
        groups={'water':arr==20,'developed':np.isin(arr,[34,35]),'forest':np.isin(arr,[200,210,220,230]),
                'wetland':np.isin(arr,[80,85]),'agriculture':(arr>=120)&(arr<=199),
                'shrub_grass_bare':np.isin(arr,[30,50,60,110]),'unknown':unknown}
        assert np.all(sum(v.astype('uint8') for v in groups.values())==1),'Unmapped land-cover class'
        for name,mask in groups.items():
            fraction=mask.mean(axis=(1,3)).ravel()
            self.add('lc_'+name+'_fraction',fraction,'Land cover: '+name.replace('_',' '),'fraction 0–1',
                     'Approximate area share from 2,500 equally weighted nearest-native 20 m subcell samples. Agriculture is observed cover, not designation.',r['source_reference'],'clustering' if name!='unknown' else 'quality')

    def vector(self,key,full=False):
        cache=(key,full)
        if cache in self.vectors:return self.vectors[cache]
        r=(self.vector_sources if full else self.prepared)[key]
        p=self.admit(r.get('geojson') or r['path'],r['sha256'],r)
        f=gpd.read_file(p).to_crs(CRS)
        if not full:f=f[f.intersects(box(*self.bounds).buffer(1000))].copy()
        bad=~f.geometry.is_valid
        if bad.any():f.loc[bad,'geometry']=shapely.make_valid(f.loc[bad].geometry.array)
        f=f[~f.geometry.is_empty & f.geometry.notna()].reset_index(drop=True)
        self.vectors[cache]=f
        return f

    def overlap(self,geometries,measure='area'):
        values=np.zeros(len(self.cells));counts=np.zeros(len(self.cells),dtype=int)
        if len(geometries)==0:return values,counts
        tree=shapely.STRtree(geometries)
        for i,c in enumerate(self.cells):
            ids=tree.query(c,predicate='intersects')
            if not len(ids):continue
            pieces=shapely.intersection(np.asarray(geometries,dtype=object)[ids],c)
            union=shapely.union_all(pieces)
            values[i]=union.area/1e6 if measure=='area' else union.length/1000
            counts[i]=np.count_nonzero(shapely.area(pieces)>0) if measure=='area' else len(ids)
        if measure=='area' and np.any(values>1+1e-6):raise ValueError('Overlapping area counted twice')
        return np.clip(values,0,1) if measure=='area' else values,counts

    def geography(self):
        for key,out in [('water','water'),('wetlands','wetlands'),('built_up','built_up'),
                        ('protected','protected'),('ansi','ansi'),('natural_heritage','natural_heritage'),
                        ('reserve','reserve'),('crown','crown'),('airports','airport'),('specialty_crops','specialty_crop')]:
            f=self.vector(key);values,_=self.overlap(f.geometry.array)
            self.add(out+'_fraction',values,'Mapped '+out.replace('_',' ')+' area','fraction 0–1',
                     'Union of public feature intersections with cell; no buffer. Absence is not clearance.',self.prepared[key].get('source_url',''),
                     'clustering' if key=='built_up' else 'context')
            print('Overlay:',key,flush=True)
        water=self.vector('water');tree=shapely.STRtree(water.geometry.array)
        types=[];names=[]
        for cell in self.cells:
            ids=tree.query(cell,predicate='intersects')
            part=water.iloc[ids]
            types.append('; '.join(sorted(set(part['WATERBODY_TYPE'].dropna().astype(str)))) or 'No mapped water feature')
            names.append('; '.join(sorted(set(part['OFFICIAL_NAME_LABEL'].dropna().astype(str)))) or '')
        self.add('waterbody_types',types,'Waterbody types','','Retained public types; no offshore feasibility assumed.',self.prepared['water'].get('source_url',''),kind='text')
        self.add('waterbody_names',names,'Published waterbody names','','Blank means no published name in intersecting records.',self.prepared['water'].get('source_url',''),kind='text')
        roads=self.vector('roads',full=False)
        if 'ROAD_ELEMENT_TYPE' in roads:roads=roads[roads['ROAD_ELEMENT_TYPE']=='ROAD ELEMENT']
        lengths,_=self.overlap(roads.geometry.array,'length')
        self.add('road_length_km',lengths,'Mapped road length','km per cell','Union of road centrelines; not paved area, ROW width or construction cost.',self.prepared['roads'].get('source_url',''),'clustering')
        for key,label in [('hydro_lines','power line'),('hydro_sites','electrical station')]:
            f=self.vector(key,full=True);tree=shapely.STRtree(f.geometry.array)
            _,dist=tree.query_nearest(self.centres,return_distance=True,all_matches=False)
            self.add('nearest_'+key+'_km',dist/1000,'Distance to mapped '+label,'km','Uncapped planar cell-centre distance to full retained Ontario inventory. No voltage, capacity or connectability inference.',self.vector_sources[key]['source_url'],'clustering')
        f=self.vector('agricultural_land_base')
        for name in ['prime','candidate','specialty']:
            mask=f['Identification'].str.lower().str.contains(name,na=False)
            vals,_=self.overlap(f.loc[mask].geometry.array)
            self.add('historic_agri_'+name+'_fraction',vals,'2018 agriculture: '+name,'fraction 0–1','Historical GGH agricultural land-base mapping; current designation unverified.',self.prepared['agricultural_land_base'].get('source_url',''),'clustering' if name=='prime' else 'context')

    def buildings(self):
        r=read('data/screening/manifests/additional_buildings.json')
        geom=list(self.vector('buildings').geometry)
        bb=transform_bounds(CRS,'EPSG:3347',*self.bounds,densify_pts=21)
        for part in r['parts']:
            for rec in part['gpkg_files']:
                p=self.admit(rec['path'],rec['sha256'],{'publisher':r['publisher'],'source_url':r['source_url'],'release_date':r['release_date'],'limitations':r['limitations']})
                f=gpd.read_file(p,bbox=bb).to_crs(CRS)
                f=f[f.intersects(box(*self.bounds))]
                geom.extend(shapely.make_valid(f.geometry.array))
        vals,counts=self.overlap(geom)
        self.add('building_footprint_fraction',vals,'Combined mapped building area','fraction 0–1','Union of StatCan ODB v3 and Ontario Building to Scale. Overlaps counted once; inventory incomplete.',r['source_url'],'clustering')
        self.add('building_source_records',counts,'Intersecting building source records','records','Not unique buildings: overlapping inventories and cross-cell features remain separate records.',r['source_url'])
        present=(vals>0)|(self.frame['built_up_fraction'].to_numpy()>0)|(self.frame['lc_developed_fraction'].to_numpy()>0)|(self.frame['road_length_km'].to_numpy()>0)
        self.add('development_observation',np.where(present,'Mapped development/infrastructure present','No mapped development detected'),'Development observation','','No mapped development does not mean vacant, available or approved.','',kind='text')

    def jurisdiction_and_soil(self):
        f=self.vector('municipal');w=read('data/public_sources/wco-september-2025.json')
        self.admit('data/public_sources/wco-september-2025.json',source=w['source'])
        listed={str(e['official_boundary_match']['id']) for e in w['entries'] if e.get('official_boundary_match') and e['official_boundary_match']['tier']!='Upper Tier Municipality'}
        ids=f['MUNID'].astype(str).str.replace(r'\.0$','',regex=True)
        vals,_=self.overlap(f.loc[ids.isin(listed)].geometry.array)
        self.add('wind_unwilling_fraction',vals,'Direct-listed wind municipality area','fraction 0–1','September 2025 WCO compilation; adopted wind study exclusion. No direct listing does not establish willingness; not a solar position.',w['source']['url'],'clustering')
        muni=[];munids=[];status=[]
        tree=shapely.STRtree(f.geometry.array)
        for point in self.centres:
            ix=tree.query(point,predicate='intersects')
            if len(ix):
                ix=sorted(ix,key=lambda j: str(f.iloc[j]['MUNID']))[0]
                mid=str(f.iloc[ix]['MUNID']).removesuffix('.0')
                muni.append(str(f.iloc[ix]['MUNICIPAL_NAME']));munids.append(mid)
                status.append('Direct-listed unwilling (wind)' if mid in listed else 'No direct listing; support unverified')
            else:muni.append('Unmatched');munids.append('');status.append('Municipal join unknown')
        self.add('municipality',muni,'Municipality at cell centre','','Cells can cross boundaries; wind listing fraction retains overlap.',self.prepared['municipal'].get('source_url',''),kind='text')
        self.add('municipal_id',munids,'Municipal ID','','Source MUNID, kept as text.',self.prepared['municipal'].get('source_url',''),kind='text')
        self.add('wind_host_record',status,'Wind host record at centre','','Historical list position, not current project support.',w['source']['url'],kind='text')
        soil=self.vector('soil_cli');tree=shapely.STRtree(soil.geometry.array)
        cli=[];components=[]
        for cell in self.cells:
            ix=tree.query(cell,predicate='intersects')
            if not len(ix):cli.append('UNKNOWN');components.append('');continue
            areas=shapely.area(shapely.intersection(soil.geometry.array[ix],cell))
            j=ix[int(np.argmax(areas))];row=soil.iloc[j]
            value=str(row['CLI1']).strip().removesuffix('.0')
            cli.append(value if value in {'1','2','3','4','5','6','7','O','W'} else 'UNKNOWN')
            components.append('; '.join(f"{row.get('CLI'+str(k),'?')}:{row.get('PERCENT'+str(k),'?')}%" for k in (1,2,3)))
        self.add('soil_cli1_dominant_polygon',cli,'Soil CLI1 of dominant polygon','','Categorical primary component of largest overlapping soil polygon. Not average soil class or current prime designation.',self.prepared['soil_cli'].get('source_url',''),'clustering','categorical')
        self.add('soil_components_dominant_polygon',components,'Published soil components','','Original CLI1/2/3 and component percentages from dominant soil polygon.',self.prepared['soil_cli'].get('source_url',''),kind='text')
        coverage,_=self.overlap(soil.geometry.array)
        self.add('soil_mapping_fraction',coverage,'Soil mapping coverage','fraction 0–1','Partial/unmapped area remains explicit.',self.prepared['soil_cli'].get('source_url',''),'quality')

    def screening_context(self):
        pointer=read('data/screening/config/current_siting_run.json');run=read(pointer['run'])
        self.admit(pointer['run'],source={'role':'Separate existing regional siting results, not clustering input'})
        folder=(ROOT/pointer['run']).parent
        for tech in ['wind','solar']:
            names=[n for n in run['files'] if tech in n and 'status' in n and n.endswith('.tif')]
            if len(names)!=1:raise ValueError('Cannot identify existing status raster')
            p=self.admit(str((folder/names[0]).relative_to(ROOT)),run['files'][names[0]])
            arr=self.samples(p)
            if not np.isin(arr,[1,2,3]).all():raise ValueError('Incomplete regional screen in study window')
            for code,name in [(1,'excluded'),(2,'uncertain'),(3,'potential')]:
                self.add(tech+'_'+name+'_fraction',(arr==code).mean(axis=(1,3)).ravel(),tech.title()+' screen: '+name,'fraction 0–1',
                         'Approximate share of existing 250 m regional status, sampled at 2,500 nearest-native 20 m subcell centres. Never a cluster eligibility label; excluded from clustering inputs.','Existing public-data run '+run['run_id'],'screening_context')

    def build(self):
        if (self.output/'location_table.json').exists() and (not self.replace_draft or (self.output/'validation_summary.json').exists()):
            raise ValueError('Location table exists; choose a new output directory (or --replace-draft before completion only)')
        self.output.mkdir(parents=True,exist_ok=True)
        self.add('cell_id',[f'{self.node_prefix}-R{r:03d}-C{c:03d}' for r,c in zip(self.rows,self.cols)],'Cell ID','','Stable identifier within recorded grid.','',kind='text')
        for k,v in [('row',self.rows),('col',self.cols),('easting_m',self.x),('northing_m',self.y),('area_km2',np.ones(len(self.x)))]:
            self.add(k,v,k.replace('_',' ').title(),'km²' if k=='area_km2' else '',role='identifier')
        lon,lat=Transformer.from_crs(CRS,'EPSG:4326',always_xy=True).transform(self.x,self.y)
        self.add('longitude',lon,'Centre longitude','degrees',role='identifier')
        self.add('latitude',lat,'Centre latitude','degrees',role='identifier')
        self.resources();print('Resource attributes complete',flush=True)
        self.landcover();print('Land-cover fractions complete',flush=True)
        self.geography();self.buildings();print('Development and geography complete',flush=True)
        self.jurisdiction_and_soil();self.screening_context()
        families={'resources':['wind_mean_mps','solar_ghi_kwh_m2_day'],
                  'terrain':['slope_mean_deg'],
                  'land_cover':['lc_'+x+'_fraction' for x in ['water','developed','forest','wetland','agriculture','shrub_grass_bare']],
                  'development':['built_up_fraction','building_footprint_fraction','road_length_km'],
                  'municipal':['wind_unwilling_fraction'],
                  'agriculture':['historic_agri_prime_fraction','soil_cli1_dominant_polygon'],
                  'grid_geography':['nearest_hydro_lines_km','nearest_hydro_sites_km']}
        meta={'title':self.study_name+' area: location table and clustering prototype','date':'2026-11-25',
              'region':self.region, 'study_name':self.study_name, 'node_prefix':self.node_prefix,
              'requested_bbox_wgs84':self.bbox,'bounds_projected':self.bounds,'crs':CRS,'cell_size_m':1000,
              'width':self.width,'height':self.height,'cell_count':len(self.frame),'nominal_area_km2':len(self.frame),
              'grid_definition':'Projected bounding rectangle snapped inward to whole 1 km coordinates; no jurisdiction, water, occupation or suitability filtering.',
              'raster_aggregation':'20 m nearest-native subcell lattice: 50 × 50 equally weighted samples per 1 km cell. Solar remains annual native pixel at centre. Vector fractions use exact geometry union/intersection.',
              'scoring_enabled':False,'ranking_enabled':False,'public_sources_only':True,'existing_siting_run':read('data/screening/config/current_siting_run.json')['run_id'],
              'notes':['Cluster membership means attribute similarity, not development permission or renewable energy yield.',
                       'Water, developed land and directly listed wind municipalities remain in the dataset.',
                       '1 km table cells do not increase source precision. Solar remains native 0.1 degree; source dates vary.',
                       'No mapped development detected does not establish vacancy, availability or current occupancy.',
                       'Equal feature-family influence and cluster counts are prototype assumptions to test, not preference scores.',
                       'Separate wind/solar screening fractions retain exclusions and unresolved checks without labelling an entire cluster buildable.']}
        for c in self.columns:
            c['missing_count']=int(self.frame[c['key']].isna().sum())
            c['clustering_family']=next((k for k,v in families.items() if c['key'] in v),'')
        complete_dictionary(self.columns)
        # Convert numpy values and NaNs to portable JSON numbers/nulls.
        rows=json.loads(self.frame.to_json(orient='records',double_precision=12))
        write(self.output/'location_table.json',{'metadata':meta,'feature_groups':families,'columns':self.columns,'rows':rows})
        self.frame.to_csv(self.output/'Location Table.csv',index=False,float_format='%.9g')
        pd.DataFrame(self.columns).to_csv(self.output/'Column Dictionary.csv',index=False)
        cells=gpd.GeoDataFrame({'cell_id':self.frame.cell_id},geometry=self.cells,crs=CRS).to_crs('EPSG:4326')
        write(self.output/'cells.geojson',json.loads(cells.to_json(drop_id=True)))
        write(self.output/'source_manifest.json',{'inputs':self.records,'builder_sha256':digest(Path(__file__)),
              'map_protection_before':self.protection,'map_protection_after':check_map_unchanged()})
        write(self.output/'grid.json',meta)
        print(f'Wrote {len(rows)} cells × {len(self.columns)} attributes to {self.output}',flush=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=DEFAULT)
    parser.add_argument('--replace-draft',action='store_true',help='Rebuild only an unfinished task-generated table')
    args=parser.parse_args()
    TableBuilder(args.output.resolve(),args.replace_draft).build()
