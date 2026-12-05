"""Record applicable retained public Crown policy evidence for Huntsville.

This audits cached records, not current legal clearance. The reviewed screening
rule treats missing or unclear policy as nonblocking, with later review.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path
import sys

import geopandas as gpd
import shapely
from shapely.geometry import box
from rasterio.warp import transform_bounds

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, read_json, write_json, owned, relative, sha256, utc_now, check_map_unchanged


def artifact(path):
    return {'path':relative(path),'sha256':sha256(path),'bytes':path.stat().st_size}


def date(value):
    return datetime.fromtimestamp(value/1000,timezone.utc).date().isoformat() if value else None


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--study-config',type=Path,default=Path('data/screening/config/huntsville_100km2.json'))
    args=parser.parse_args()
    config_path=owned(args.study_config); config=read_json(config_path)
    output=owned(config['crown_policy_audit'])
    if output.exists():
        raise FileExistsError('Completed Crown audit is retained; choose a new audit destination')
    before=check_map_unchanged()
    manifest_path=ROOT/'data/screening/manifests/additional_crown.json'
    manifest=read_json(manifest_path)
    policy_path=owned(manifest['policy_screening']['path'])
    if sha256(policy_path)!=manifest['policy_screening']['sha256']:
        raise ValueError('Crown policy records changed')
    policies=read_json(policy_path)['records']
    region=box(*config['bounds']); crs=config['crs']
    bbox=transform_bounds(crs,'EPSG:4326',*config['bounds'],densify_pts=41)
    inputs=[artifact(manifest_path),artifact(policy_path),artifact(config_path)]
    geometry={}
    repairs={}
    for key in ['clupa_primary','clupa_overlay']:
        record=manifest['layers'][key]; path=owned(record['geojson'])
        if sha256(path)!=record['sha256']:raise ValueError('Crown geometry changed: '+key)
        inputs.append(artifact(path))
        frame=gpd.read_file(path,bbox=bbox).to_crs(crs)
        bad=~frame.geometry.is_valid; repairs[key]=int(bad.sum())
        if bad.any():frame.loc[bad,'geometry']=shapely.make_valid(frame.loc[bad].geometry.array)
        frame=frame[frame.intersects(region)].copy()
        frame.geometry=frame.geometry.intersection(region)
        frame=frame[frame.geometry.area>0]
        geometry[key]=frame
    primary=geometry['clupa_primary']; overlay=geometry['clupa_overlay']
    local_ids=set(primary.POLICY_IDENT.astype(str))
    matches=[]
    for p in policies:
        if p['policy_ident'] not in local_ids or p['policy_type']!='Primary':continue
        local=shapely.union_all(primary.loc[primary.POLICY_IDENT==p['policy_ident']].geometry.array)
        matches.append((p,local.area,'primary'))
        # A modifying policy applies spatially only where all named overlays
        # intersect that primary area's local geometry, not throughout the region.
        for modifier in policies:
            if modifier.get('primary_policy_id')!=p['policy_id']:continue
            suffix=modifier.get('overlay_ident_from_policy_suffix')
            if not suffix:continue
            footprint=local
            for token in suffix.split('-'):
                subset=overlay.loc[overlay.POLICY_IDENT==token]
                footprint=footprint.intersection(shapely.union_all(subset.geometry.array))
            if footprint.area>0:matches.append((modifier,footprint.area,'modifying'))
    records=[]
    for p,area,role in matches:
        rows=p['commercial_power_rows']
        disposition=p['disposition']
        if p['policy_ident'] in {'G359','G362'}:
            finding='Retained commercial power generation row says Yes without additional row guidelines. This is not project approval; land disposition, general direction and applicable overlays remain review matters.'
        elif p['policy_ident'] in {'P377','P83'}:
            finding='No explicit commercial-power row. The retained park policy defers to management direction; mapped park/protected exclusion applies independently of the permissive missing-policy rule.'
        elif p['policy_ident']=='G362/DR1':
            finding='Winter Deer Range modifier requires consistency with deer habitat needs but contains no explicit wind- or solar-specific blanket prohibition in retained records. Later habitat/policy review remains required.'
        else:
            finding='Retained policy applicability is unresolved; no technology-specific prohibition is asserted automatically.'
        records.append({'policy_ident':p['policy_ident'],'policy_id':p['policy_id'],'role':role,
            'intersection_area_km2':area/1e6,'cached_disposition':disposition,
            'report_url':p['report_url'],'date_policy_last_updated':date(p.get('date_policy_last_updated')),
            'crown_atlas_refresh_date':date(p.get('crown_atlas_refresh_date')),
            'commercial_power_rows':rows,'land_use_intent':p.get('land_use_intent'),
            'permitted_uses_preface':p.get('permitted_uses_preface'),'permitted_uses_addendum':p.get('permitted_uses_addendum'),
            'verified_wind_prohibition':False,'verified_solar_prohibition':False,
            'study_treatment':'Nonblocking Crown-policy review flag; all independent exclusions still apply',
            'finding':finding})
    missing=sorted(local_ids-{r['policy_ident'] for r in records})
    for ident in missing:
        records.append({'policy_ident':ident,'role':'primary','verified_wind_prohibition':False,
            'verified_solar_prohibition':False,'study_treatment':'Nonblocking missing-policy review flag',
            'finding':'Mapped policy identifier has no retained primary policy record.'})
    result={'schema_version':1,'created_utc':utc_now(),'study':config['name'],'bounds':config['bounds'],
        'crs':crs,'public_sources_only':True,'source_url':manifest['source_url'],'license':manifest['license'],
        'retained_source_retrieval':manifest.get('completed_utc'),'current_policy_clearance_verified':False,
        'records':records,'mapped_primary_ids':sorted(local_ids),'mapped_overlay_ids':sorted(set(overlay.POLICY_IDENT.astype(str))),
        'source_geometry_repairs':repairs,'inputs':inputs,'verified_prohibitions':{'wind':[],'solar':[]},
        'limitations':['Policy polygons are planning context, not cadastral ownership evidence.',
            'This audits retained public records; source update dates remain visible and no current project permission is inferred.',
            'A generic commercial-generation Yes is not site approval; missing or unclear policy is nonblocking only under the user-reviewed study assumptions.',
            'Park, wetland, forest, water and other independent exclusions override this policy flag.'],
        'code':artifact(Path(__file__)),'main_map_before':before,'main_map_after':check_map_unchanged()}
    write_json(output,result)
    print({'audit':relative(output),'records':[r['policy_ident'] for r in records],
           'overlays':result['mapped_overlay_ids'],'verified_wind_prohibitions':0,'verified_solar_prohibitions':0})


if __name__=='__main__':main()
