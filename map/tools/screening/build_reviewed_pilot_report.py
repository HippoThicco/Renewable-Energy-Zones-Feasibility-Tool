"""Build an auditable, separate review page for the reviewed location pilot.

This reads frozen screening outputs and writes companion report files only.
Old screening data, the current map and both active-run pointers stay untouched.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
from html import escape
import json
from pathlib import Path
import sys
from urllib.parse import quote

import numpy as np
from pyproj import Transformer
import rasterio

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, DATA, owned, read_json, relative, sha256, utc_now, write_json
from run_reviewed_pilot import native_samples, BOUNDS, CRS, RESOLUTION, SHAPE

DEFAULT = ROOT / 'outputs/screening/2026-11-27-wellington-dufferin-reviewed-02'
OLD_DEFAULT = ROOT / 'outputs/screening/2026-11-25-ontario-siting-02'
LABELS = {1: 'Excluded', 2: 'Uncertain', 3: 'Potentially feasible'}
CROWN_IDS = ('C4382','C4385','PW4202','P4445','G4320','P4447','P4431','P4468','G4300','G4401','P4470')

# Source representative points were independently chosen inside retained source
# polygons. Expectations concern named reasons, not a claim of overall clearance.
SPOTS = (
    ('All numeric soil components excluded', -80.5013306,43.7450933,'soil OBJECTID5131297; 60%Class1 + 40%Class3',
     [('wind','soil_classes_1_3',True),('solar','soil_classes_1_3',True)]),
    ('Mixed numeric soil exception',-80.6481052,44.2501389,'soil OBJECTID5134481; 70%Class5 + 30%Class3',
     [('wind','soil_mixed',True),('wind','soil_classes_1_3',False),('solar','soil_mixed',True)]),
    ('Class7 soil components',-80.0567558,44.1145793,'soil OBJECTID5195313; 60%Class7 + 40%Class7',
     [('wind','soil_classes_1_3',False),('solar','soil_classes_1_3',False)]),
    ('Organic soil remains context',-80.3570326,44.2580768,'soil OBJECTID5088577; organic O100%',
     [('wind','soil_organic',True),('solar','soil_organic',True)]),
    ('Unclassified soil does not erase development',-80.1134023,43.9098114,'soil OBJECTID5213681; code0 within Orangeville built-up area',
     [('wind','soil_missing',True),('solar','soil_missing',True),('wind','dense_built_up',True),('solar','dense_built_up',True)]),
    ('Water code stays excluded',-80.3365597,43.7669662,'soil OBJECTID5052481; water W100%',
     [('wind','water',True),('solar','water',True)]),
    ('Dense developed footprint',-80.1079460,43.9105332,'built-up OBJECTID6883; Built-up Area Impervious',
     [('wind','dense_built_up',True),('solar','dense_built_up',True)]),
    ('Prime agricultural designation',-80.4401798,44.0002971,'agricultural source_fid776; Identification=Prime Agricultural Area',
     [('wind','agriculture_review',True),('wind','prime_agricultural_area',False),('solar','prime_agricultural_area',True)]),
    ('Candidate agricultural designation',-80.0256489,43.9255264,'agricultural source_fid2740; Identification=Candidate Area',
     [('wind','candidate_agricultural_area',False),('solar','candidate_agricultural_area',True)]),
    ('Directly unwilling municipality',-80.2337360,43.9810801,'Amaranth MUNID22008; directly listed September2025',
     [('wind','unwilling_municipality',True),('solar','unwilling_municipality',False)]),
    ('Municipality not directly listed',-80.2765984,44.1465997,'Melancthon MUNID22019; absence is not evidence of municipal support',
     [('wind','unwilling_municipality',False)]),
    ('Building outside mapped dense development',-80.4797514,44.0199509,'building OBJECTID33778; use unspecified in source; over3km from mapped built-up area',
     [('wind','buildings',True),('solar','buildings',True),('wind','dense_built_up',False)]),
)


def verify_frozen(run_dir, run, name):
    path = run_dir / name
    expected = run.get('files', {}).get(name)
    if not expected or sha256(path) != expected:
        raise ValueError('Frozen run fingerprint mismatch: ' + str(path))
    return path


def write_csv(path, rows, fields):
    with path.open('w', newline='', encoding='utf-8-sig') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader(); writer.writerows(rows)


def crown_audit(output):
    manifest_path = DATA / 'manifests/additional_crown.json'
    manifest = read_json(manifest_path)
    records_path = owned(manifest['policy_screening']['path'])
    if sha256(records_path) != manifest['policy_screening']['sha256']:
        raise ValueError('Crown policy derivation fingerprint mismatch')
    source_paths = [manifest_path, records_path]
    for item in manifest['tables'].values():
        p = owned(item['path'])
        if sha256(p) != item['sha256']:
            raise ValueError('Crown source table fingerprint mismatch')
        source_paths.append(p)
    records = {r['policy_ident']: r for r in read_json(records_path)['records'] if r.get('policy_type') == 'Primary'}
    observations = []
    for ident in CROWN_IDS:
        record = records.get(ident)
        entry = {'policy_ident':ident, 'verified_wind_prohibition':False, 'verified_solar_prohibition':False}
        if record is None:
            entry.update(disposition='missing_primary_policy_record',
                         conclusion='No primary policy record in the retained complete table; nonblocking later policy review under the agreed study rule.')
        else:
            entry.update({k:record.get(k) for k in ('disposition','policy_id','report_url','modifying_policy_ids')})
            for key in ('date_policy_last_updated','crown_atlas_refresh_date'):
                value = record.get(key)
                entry[key] = datetime.fromtimestamp(value/1000, timezone.utc).isoformat() if value else None
            entry['commercial_power_rows'] = [{key:row.get(key) for key in
                ('OGF_ID','PERMITTED_USE_TYPE_ENG','PERMITTED_USE_TYPE_FR','PERMITTED_FLG_ENG','PERMITTED_USE_GUIDELINES_ENG')}
                for row in record.get('commercial_power_rows', [])]
            if record['disposition'] == 'reported_yes_subject_to_approval':
                entry['conclusion'] = 'Commercial generation reported Yes with no specific guideline in the retained row; later permissions and site review remain required.'
            elif record['disposition'] == 'no_explicit_power_row':
                entry['conclusion'] = 'No explicit power row; the park report defers permitted uses to management plans. Protected-area exclusions apply independently.'
            else:
                raise ValueError('Pilot Crown evidence changed and needs another interpretation: ' + ident)
        report = DATA / f'raw/2026-11-25/additional_crown/reports/{ident}.html'
        if report.exists():
            receipt = read_json(report.with_suffix('.html.download.json'))
            if sha256(report) != receipt['sha256']:
                raise ValueError('Cached Crown report fingerprint mismatch')
            entry['cached_report'] = {'path':relative(report),'sha256':sha256(report),'retrieved_utc':receipt['retrieved_utc']}
            source_paths.extend([report,report.with_suffix('.html.download.json')])
        if ident == 'C4382':
            entry['cached_report_limitation'] = 'Retrieved HTML is an empty report template; blank dates and management content are not a prohibition or permission.'
        observations.append(entry)
    result = {'created_utc':utc_now(), 'public_sources_only':True,
        'retrieved_utc':manifest['completed_utc'], 'source_url':manifest['source_url'],
        'conclusion':'No verified technology-specific wind or solar prohibition established for these pilot policy identifiers from the retained evidence. This is not a finding that development is approved.',
        'scope':'Crown policy polygons are planning context, not ownership parcels. Park, wetland, forest and all other adopted exclusions remain independent.',
        'observations':observations,
        'inputs':{relative(p):{'sha256':sha256(p)} for p in source_paths}}
    write_json(output / 'Crown Policy Audit.json', result)
    return result


def comparison(output, run, old_dir, old_run):
    rows = []; totals = {}; source_files = {}
    area = run['grid']['resolution_m'] ** 2 / 1_000_000
    for tech in ('wind','solar'):
        path = verify_frozen(output, run, f'{tech}_status.tif')
        old_path = verify_frozen(old_dir, old_run, f'{tech}_status.tif')
        with rasterio.open(path) as ds:
            new = ds.read(1)
        old = native_samples(old_path)
        if not np.isin(old,[1,2,3]).all() or not np.isin(new,[1,2,3]).all():
            raise ValueError('Unexpected status or missing coverage in the common pilot domain')
        old = old.astype('uint8')
        source_files[relative(old_path)] = sha256(old_path)
        totals[tech] = {'before':{}, 'after':{}}
        for code in (1,2,3):
            for name, values in (('before',old),('after',new)):
                count = int(np.count_nonzero(values==code))
                totals[tech][name][str(code)] = {'label':LABELS[code],'cells':count,'sampled_grid_area_km2':count*area}
            count_key = {1:'excluded',2:'unresolved',3:'potential'}[code]
            if totals[tech]['after'][str(code)]['cells'] != run['counts'][tech][count_key]:
                raise ValueError('Status raster does not match frozen run counts')
        for before in (1,2,3):
            for after in (1,2,3):
                count = int(np.count_nonzero((old==before)&(new==after)))
                rows.append({'technology':tech,'before_code':before,'before_status':LABELS[before],
                             'after_code':after,'after_status':LABELS[after],
                             'pilot_20m_centres':count,'sampled_grid_area_km2':round(count*area,6)})
    result = {'created_utc':utc_now(),'before_run':relative(old_dir/'run.json'),
        'before_run_sha256':sha256(old_dir/'run.json'),'after_run':relative(output/'run.json'),
        'after_run_sha256':sha256(output/'run.json'), 'old_native_resolution_m':old_run['grid']['resolution_m'],
        'comparison_resolution_m':run['grid']['resolution_m'],
        'method':'Transform each reviewed 20 m cell centre into the original raster CRS, take the containing native 250 m status cell, and compare with the reviewed 20 m status. No interpolated or averaged status values.',
        'interpretation':'Counts represent 20 m sample centres over the same rectangular pilot. The old raster is not made finer by this lookup. Changes combine revised rules, different source handling and finer screening resolution; this is not a rules-only causal comparison.',
        'area_note':'All reported areas are projected grid area, including conservative touched-cell boundary overhang; they are not surveyed buildable hectares.',
        'totals':totals,'transitions':rows,'source_files':source_files}
    write_json(output/'Before After Comparison.json',result)
    write_csv(output/'Before After Comparison.csv',rows,list(rows[0]))
    return result


def point_audit(output, run, catalog):
    results=[]; flat=[]
    coordinates=[(p[1],p[2]) for p in SPOTS]
    xy=list(zip(*Transformer.from_crs(4326,run['grid']['crs'],always_xy=True).transform(*zip(*coordinates))))
    values={}
    for tech in ('wind','solar'):
        values[tech]={}
        for suffix in ('status','exclusions','reviews'):
            path=verify_frozen(output,run,f'{tech}_{suffix}.tif')
            with rasterio.open(path) as ds:
                for x,y in xy:
                    row,col=ds.index(x,y)
                    if not (0<=row<ds.height and 0<=col<ds.width):raise ValueError('Spot outside pilot domain')
                values[tech][suffix]=[int(value[0]) for value in ds.sample(xy)]
    for index,(title,lon,lat,source,expectations) in enumerate(SPOTS):
        entry={'location_id':f'CHECK-{index+1:02d}','example':title,'longitude':lon,'latitude':lat,
               'source_reference':source,'technologies':{},'checks':[]}
        for tech in ('wind','solar'):
            exclusions=[key for key,item in catalog.items() if item['channel']=='exclusion'
                        and values[tech]['exclusions'][index] & (1<<item['bit'])]
            reviews=[key for key,item in catalog.items() if item['channel']=='review'
                     and values[tech]['reviews'][index] & (1<<item['bit'])]
            entry['technologies'][tech]={'status':LABELS[values[tech]['status'][index]],
                                         'exclusions':exclusions,'review_flags':reviews}
        for tech,reason,expected in expectations:
            actual=reason in (entry['technologies'][tech]['exclusions']+entry['technologies'][tech]['review_flags'])
            entry['checks'].append({'technology':tech,'reason':reason,'expected_present':expected,
                                    'actual_present':actual,'passed':actual==expected})
        entry['passed']=all(c['passed'] for c in entry['checks'])
        results.append(entry)
        for tech in ('wind','solar'):
            outcome=entry['technologies'][tech]
            checked=[c for c in entry['checks'] if c['technology']==tech]
            flat.append({'location_id':entry['location_id'],'example':title,'longitude':lon,'latitude':lat,
                         'source_reference':source,'technology':tech,'status':outcome['status'],
                         'exclusion_reasons':'; '.join(outcome['exclusions']),
                         'review_flags':'; '.join(outcome['review_flags']),
                         'expected_reason_checks':'; '.join(c['reason']+(' present' if c['expected_present'] else ' absent') for c in checked),
                         'checks_passed':all(c['passed'] for c in checked)})
    report={'created_utc':utc_now(),'scope':'Named source reason checks at representative coordinates; overall status can remain excluded because other independent rules overlap.',
            'sampling_note':'Status and exact integer reason bits are read from the native reviewed 20 m cell containing each coordinate. Narrow buildings or boundaries can be displaced by source or grid precision.',
            'all_passed':all(r['passed'] for r in results),'locations':results}
    write_json(output/'Representative Location Audit.json',report)
    write_csv(output/'Representative Location Audit.csv',flat,list(flat[0]))
    return report


def table(headers, rows):
    return '<div class="table-wrap"><table><thead><tr>'+''.join('<th>'+escape(str(h))+'</th>' for h in headers)+'</tr></thead><tbody>'+''.join(
        '<tr>'+''.join('<td>'+str(cell)+'</td>' for cell in row)+'</tr>' for row in rows)+'</tbody></table></div>'


def link(path, label):
    return '<a href="'+quote(str(path),safe='/.:')+'">'+escape(label)+'</a>'


def build_html(output, run, compared, audit, crown, cluster_dir):
    import os
    cluster_link=os.path.relpath(cluster_dir/'REZ Screened Clustering.html',output)
    rows=[]
    for tech in ('wind','solar'):
        for code in (1,2,3):
            before=compared['totals'][tech]['before'][str(code)]['sampled_grid_area_km2']
            after=compared['totals'][tech]['after'][str(code)]['sampled_grid_area_km2']
            rows.append([tech.title(),'<span class="tag s'+str(code)+'">'+LABELS[code]+'</span>',f'{before:,.2f}',f'{after:,.2f}',f'{after-before:+,.2f}'])
    spot_rows=[]
    for item in audit['locations']:
        checks='; '.join(c['technology'].title()+': '+c['reason'].replace('_',' ')+(' present' if c['expected_present'] else ' absent') for c in item['checks'])
        spot_rows.append([escape(item['location_id']+' · '+item['example']),f'{item["latitude"]:.6f}, {item["longitude"]:.6f}',
                          escape(item['technologies']['wind']['status']),escape(item['technologies']['solar']['status']),escape(checks),
                          '<b class="pass">Pass</b>' if item['passed'] else '<b class="fail">Review needed</b>'])
    crown_rows=[[escape(r['policy_ident']),escape(r['disposition'].replace('_',' ')),escape(r.get('date_policy_last_updated') or 'No report date'),escape(r['conclusion'])] for r in crown['observations']]
    gaps=''.join('<li>'+escape(str(g))+'</li>' for g in run.get('geometry_limitations',[]))
    status_summary='All representative checks passed.' if audit['all_passed'] else 'Some representative checks need review; inspect the audit table before using the result.'
    source_links=' · '.join(link(name,label) for name,label in [('Reviewed Matrix.json','Agreed rules'),('Source Inputs.json','Public source record'),('Evidence Inventory.json','Layer evidence'),('Reason Catalog.json','Reason definitions'),('Crown Policy Audit.json','Crown policy audit')])
    html = '''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Wellington–Dufferin · Reviewed screening</title><style>
:root{color-scheme:light;--ink:#153149;--muted:#526573;--line:#dce5e9}*{box-sizing:border-box}body{margin:0;background:#f3f6f7;color:var(--ink);font:16px/1.55 system-ui,-apple-system,Segoe UI,sans-serif}main{max-width:1180px;margin:0 auto;padding:34px 24px 60px}header{padding:24px 0 28px;border-bottom:1px solid var(--line)}h1{font-size:34px;line-height:1.15;margin:10px 0 16px;letter-spacing:-.8px}h2{font-size:23px;margin:0 0 16px}h3{font-size:17px;margin:0 0 7px}p{margin:9px 0 15px}a{color:#0865a0;text-underline-offset:3px}.eyebrow{font-size:13px;letter-spacing:1.1px;text-transform:uppercase;color:var(--muted)}.lead{font-size:19px;max-width:900px}.muted,small{color:var(--muted)}section{margin-top:24px;padding:26px;background:white;border:1px solid var(--line);border-radius:12px}.actions{display:flex;flex-wrap:wrap;gap:12px;margin-top:20px}.actions a{padding:10px 15px;border:1px solid #abc3d1;border-radius:7px;text-decoration:none;font-weight:600}.actions a:first-child{background:#125e81;color:white;border-color:#125e81}.notice{background:#fff6dd;padding:13px 16px;border-left:4px solid #ba8423;border-radius:4px}.steps{display:grid;grid-template-columns:repeat(auto-fit,minmax(250px,1fr));gap:20px}.stepnum{display:inline-block;background:#e7f0f4;border-radius:50%;width:28px;height:28px;text-align:center;line-height:28px;margin-right:6px}.table-wrap{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:14px}th{text-align:left;background:#edf3f5}td,th{padding:11px 12px;border-bottom:1px solid var(--line);vertical-align:top}th{white-space:nowrap}.tag{display:inline-block;border-radius:4px;padding:3px 7px;white-space:nowrap}.s1{background:#f9dedc;color:#8f2724}.s2{background:#fff0c8;color:#785b0e}.s3{background:#dcf2e4;color:#24633d}.pass{color:#24633d}.fail{color:#a32424}li{margin:8px 0}summary{cursor:pointer;font-weight:650}details{margin-top:15px}footer{padding:24px 2px;color:var(--muted);font-size:13px}@media print{body{background:white}main{max-width:none;padding:0}section{break-inside:avoid;border:0;padding:18px 0}a{color:inherit}.table-wrap{overflow:visible}details{display:block}}
</style></head><body><main><header><div class="eyebrow">Ontario REZ · Separate test case · 27 November2026</div><h1>Where land passes the agreed screening rules</h1><p class="lead">Wind and solar screened separately across the Wellington–Dufferin test window. This step identifies places to investigate. It does not score sites or establish project approval.</p><p class="muted">The window is the original60×66km rectangle, including neighbouring municipalities. It is not the exact Wellington and Dufferin county boundary.</p><div class="actions">'''+link(cluster_link,'Open interactive clustering map')+link('Representative Location Audit.csv','Download location checks')+link('Before After Comparison.csv','Download before / after table')+'''</div></header>
<section><h2>How to explain the method</h2><div class="steps"><div><h3><span class="stepnum">1</span>Freeze the screening rules</h3><p>Record each layer as an exclusion or a later-review flag, separately for wind and solar. A known exclusion always wins when layers overlap.</p></div><div><h3><span class="stepnum">2</span>Check the public evidence</h3><p>Use saved public datasets with source dates and fingerprints. Verify what each geometry represents. A station point or line is not an equipment footprint or corridor width.</p></div><div><h3><span class="stepnum">3</span>Apply the rules to locations</h3><p>Use a20m analysis grid. Excluded cells are red; localized unresolved infrastructure is amber; cells passing mapped study rules are green. Keep reasons and review flags for every location.</p></div><div><h3><span class="stepnum">4</span>Test and compare</h3><p>Check named examples against source attributes and compare the same window with the previous250m screen. Review changed reasons as well as changed area.</p></div><div><h3><span class="stepnum">5</span>Cluster retained land</h3><p>Filter excluded and uncertain land first. Group eligible locations by coordinates, then form connected feature groups within those geographic groups. Retained land area weights the averages.</p></div></div><p><b>Feature grouping is not a suitability score.</b> The second stage uses connected Ward merges: neighbouring groups merge when their combined features add the least within-group variation among permitted merges. The feature groups compare resource context, terrain, land cover, soil categories and distance to mapped grid infrastructure after the eligibility filter. Feature families are put on comparable scales. These describe similarity; they do not decide legal feasibility, ranking, hosting capacity or upgrade cost. Group counts are prototype settings, not an optimum number of REZs.</p><p>Location rows describe retained land fragments, including very small islands. A fragment or cluster is not a project site, and no minimum project size has been chosen. Boundaries follow retained patches and keep excluded gaps and holes; grouping does not fill the land between separate patches.</p></section>
<section><h2>What changed in the rules</h2><ul><li>Directly unwilling municipalities exclude wind only. Dense built-up development remains excluded for both technologies.</li><li>Isolated buildings and ordinary roads are later-review flags. There is no550m building barrier, road-access requirement or automatic slope cutoff.</li><li>Water, wetlands, protected areas, ANSI, natural heritage, forests, reserves and mapped specialty crop designations are excluded under the agreed study rules.</li><li>Numeric soil Classes1–3 exclude both technologies. The specifically agreed mixed1–3/4–7 soil polygons remain context when their components cannot be located separately. Organic, missing and unclassified ratings remain flagged; no class is invented.</li><li>Prime and candidate agricultural designations exclude solar; wind retains an agricultural review flag. Other exclusions still apply.</li><li>Airport footprints exclude both; the adopted10km outward study buffer also excludes wind for all three200m,250m and300m tip-height scenarios. Outside the buffer is not aviation clearance.</li><li>Verified infrastructure footprints exclude occupied land. Where only a point or line is known, its local grid indicator is uncertain; wider unmeasured occupation remains an evidence gap.</li></ul><p>'''+source_links+'''</p></section>
<section><h2>Before and after, over the same window</h2><p>Area in km² of sampled grid coverage. These are screening areas, not surveyed buildable land or project capacities.</p>'''+table(['Technology','Status','Previous screen','Reviewed screen','Change'],rows)+'''<p class="muted">The previous250m native cell is looked up at each new20m cell centre, without interpolation. Its original detail does not improve. Differences combine revised rules, source handling and resolution, so the table does not isolate the effect of rules alone. The old amber category also included broader conditional and missing-data gates; the new amber category identifies localized unresolved infrastructure.</p><p><b>Why amber shrank:</b> the reviewed study allows many formerly blocking review flags and uses freshly assembled native geometry. The reduction reflects those screening choices and evidence processing; it does not establish full clearance or complete infrastructure data. The separate infrastructure gap list remains essential when reviewing green land.</p></section>
<section><h2>Representative location checks</h2><p>'''+escape(status_summary)+''' Each example tests a named reason. A mixed-soil exception or a building review flag can pass its own check while another layer still excludes the location.</p>'''+table(['Example','Latitude, longitude','Wind result','Solar result','Named checks','Result'],spot_rows)+'''<p>'''+link('Representative Location Audit.json','Full reason-by-reason check record')+'''</p></section>
<section><h2>What the colours can and cannot tell us</h2><p><span class="tag s1">Excluded</span> A reviewed study exclusion intersects the cell. <span class="tag s2">Uncertain</span> Critical infrastructure geometry is unresolved locally. <span class="tag s3">Potentially feasible</span> No exclusion is identified by the mapped study rules; site review remains outstanding.</p><div class="notice">Green does not mean vacant, available to buy, municipally supported, legally approved, technically connectable or safe for construction. Missing infrastructure width can affect land beyond the amber line or point indicator.</div><p><b>Four occupied-footprint exclusions remain incompletely mapped:</b> major highways, transmission corridors, turbine equipment and generation equipment. Their public point or line records do not supply verified widths or equipment outlines. Generation project representative points are review context only; they do not identify occupied equipment land. The three mapped station-area polygons are historical1989/1990 evidence, not current individual equipment outlines.</p><ul><li>The20m grid is a processing choice. Touched polygon cells can extend beyond source boundaries, and grid area can overstate the exact affected footprint. AAFC land cover remains30m evidence.</li><li>Dates and accuracy come from the sources. The local built-up inventory includes2007–2009 records; the saved airport inventory is2012. New processing does not update those surveys.</li><li>Public soil and agricultural data are different evidence: a soil capability class is not a planning designation. Agricultural categories use the source fieldIdentification.</li><li>Water remains excluded for this onshore/ground-mounted pilot. Offshore context stays separate and disabled.</li></ul><details><summary>Infrastructure gaps retained in this run</summary><ul>'''+gaps+'''</ul></details></section>
<section><h2>Crown policy review</h2><p>No verified wind- or solar-specific prohibition was established from the retained records for the11pilot policy identifiers reviewed. Missing or unclear policy stays a later-review flag under the agreed rule. Park, wetland, forest and other exclusions remain independent.</p><p class="muted">Public policy tables were retrieved25November2026. The relevant park records date to2011; the general-use and wildlife records date to2020. A commercial-generation “Yes” is not project approval.</p><details><summary>Inspect the11policy records</summary>'''+table(['Policy','Retained evidence','Policy updated','Treatment'],crown_rows)+'''</details><p>'''+link('Crown Policy Audit.json','Evidence, dates and source fingerprints')+'''</p></section>
<section><h2>Files for review</h2><p>'''+link(cluster_link,'Interactive wind and solar clustering map')+' · '+link('Before After Comparison.json','Comparison method and transition counts')+' · '+link('Screening Evidence.gpkg','Mapped screening evidence')+' · '+link('run.json','Frozen screening run record')+'''</p><p>Use the map to inspect individual green patches, their reasons and their cluster membership. Retained flags identify what to verify next. Resource values help describe feature similarity, but they do not exclude or rank land. Generation yield, delivered electricity cost and transmission upgrades remain later analysis stages.</p></section><footer>'''+escape(run['run_id'])+' · Generated '+escape(utc_now())+''' · Public data only · No scores or rankings · Existing map and earlier results retained.</footer></main></body></html>'''
    for original, replacement in (
        ('20m', '20 m'), ('250m', '250 m'), ('30m', '30 m'), ('550m', '550 m'),
        ('10km', '10 km'), ('200m', '200 m'), ('300m', '300 m'), ('60×66km', '60 × 66 km'),
        ('November2026', 'November 2026'), ('25November', '25 November'),
        ('11pilot', '11 pilot'), ('the11', 'the 11'), ('to2011', 'to 2011'), ('to2020', 'to 2020'),
        ('includes2007', 'includes 2007'), ('is2012', 'is 2012'), ('historical1989', 'historical 1989'),
        ('fieldIdentification', 'field Identification'), ('Classes1', 'Classes 1'), ('mixed1', 'mixed 1'),
        ('three200', 'three 200')):
        html = html.replace(original, replacement)
    return html


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run',type=Path,default=DEFAULT)
    parser.add_argument('--old-run',type=Path,default=OLD_DEFAULT)
    parser.add_argument('--cluster-output',type=Path)
    args=parser.parse_args()
    output=args.run.resolve();old_dir=args.old_run.resolve()
    run=read_json(output/'run.json');old=read_json(old_dir/'run.json')
    original_hash=sha256(output/'run.json')
    if (run['grid']['crs']!=CRS or tuple(run['grid']['bounds'])!=BOUNDS
            or run['grid']['resolution_m']!=RESOLUTION
            or (run['grid']['height'],run['grid']['width'])!=SHAPE):
        raise ValueError('Report native sampling helper requires this exact reviewed pilot grid')
    catalog=read_json(verify_frozen(output,run,'Reason Catalog.json'))
    compared=comparison(output,run,old_dir,old)
    audit=point_audit(output,run,catalog)
    crown=crown_audit(output)
    cluster=(args.cluster_output or ROOT/'outputs/clustering'/output.name).resolve()
    (output/'Screening Review.html').write_text(build_html(output,run,compared,audit,crown,cluster),encoding='utf-8')
    names=['Screening Review.html','Before After Comparison.csv','Before After Comparison.json',
           'Representative Location Audit.csv','Representative Location Audit.json','Crown Policy Audit.json']
    receipt={'created_utc':utc_now(),'screening_run_sha256':original_hash,'before_run_sha256':sha256(old_dir/'run.json'),
             'report_files':{name:sha256(output/name) for name in names},
             'representative_checks_passed':audit['all_passed'],
             'code':{relative(Path(__file__)):sha256(Path(__file__))},
             'cluster_output':relative(cluster),'screening_run_modified':False}
    receipt['screening_run_sha256_after'] = sha256(output/'run.json')
    if receipt['screening_run_sha256_after']!=original_hash:raise ValueError('Report changed the frozen screening record')
    write_json(output/'Report Receipt.json',receipt)
    print(json.dumps({'report':str(output/'Screening Review.html'),'representative_checks_passed':audit['all_passed']}))
    if not audit['all_passed']:raise SystemExit('One or more representative checks need review; details retained in audit files.')


if __name__=='__main__':
    main()
