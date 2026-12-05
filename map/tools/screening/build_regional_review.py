"""Create a region-aware review companion from verified frozen screening results."""
from __future__ import annotations

import argparse
import csv
from html import escape
import json
from pathlib import Path
import sys
from urllib.parse import quote

sys.path.insert(0,str(Path(__file__).resolve().parent))
from common import ROOT, owned, read_json, relative, sha256, utc_now, write_json


def csv_file(path,rows,fields):
    with path.open('w',newline='',encoding='utf-8-sig') as handle:
        writer=csv.DictWriter(handle,fieldnames=fields);writer.writeheader();writer.writerows(rows)


def scenario_wording(study,record,pixel_area,area):
    """Describe recorded choices without inferring an unrecorded road width."""
    overrides=study.get('screening_overrides') or {}
    if not isinstance(overrides,dict):raise ValueError('screening_overrides must be an object')
    airport_m=overrides.get('airport_buffer_m',10000)
    buildings=overrides.get('exclude_building_footprints',False)
    roads=overrides.get('exclude_all_physical_roads',False)
    minimum=overrides.get('minimum_fragment_area_m2',0)
    if airport_m not in (0,10000):raise ValueError('Report supports the recorded zero or 10 km airport safeguard')
    if not isinstance(buildings,bool) or not isinstance(roads,bool):raise ValueError('Footprint options must be boolean')
    if minimum!=0:raise ValueError('Report requires an explicitly unfiltered minimum fragment size')
    if roads and overrides.get('road_representation')!='20m_centreline_touched_cells':
        raise ValueError('Road exclusion representation must be explicitly documented')
    airport_pixels=record['counts']['wind']['exclusion_reasons'].get('airport_buffer_10km',0)
    if airport_m==0:
        if airport_pixels:raise ValueError('Removed airport safeguard still appears in screening output')
        airport_message=('<p><strong>Airport treatment:</strong> the blanket 10 km airport/heliport exclusion is removed. '
            'Mapped airport and heliport grounds remain excluded for both technologies. '
            'Airport-specific height and aviation review remains a nonblocking review flag; this change does not establish aviation clearance.</p>')
    else:
        airport_message=(f'<p><strong>Wind result:</strong> the adopted 10 km airport/heliport safeguard covers {airport_pixels*pixel_area:.2f} km² of this {area:.0f} km² square. '
            'It is the same study rule used in Wellington–Dufferin, not a new airport-height assessment or proof of a legal prohibition.</p>')
    building_text=('Mapped building footprints, including individual houses, are excluded for both technologies with no added setback. '
                   'Land outside them can remain eligible when the other rules allow it.' if buildings else
                   'Isolated mapped buildings remain nonblocking later-review context.')
    road_text=('All physical road classes are excluded using the 20 m cells crossed by their public mapped centrelines. '
               'This is a conservative grid proxy, not a measured pavement width or right-of-way boundary. '
               'Ferry and virtual connections are not treated as occupied road ground.' if roads else
               'Ordinary roads remain nonblocking; major-highway centrelines retain unresolved-width indicators.')
    airport_change=('The blanket 10 km airport safeguard is removed; airport grounds remain excluded.' if airport_m==0 else
                    'The 10 km wind airport safeguard remains in force; airport grounds remain excluded for both technologies.')
    changes=('<section class="card"><h2>Changes in this comparison</h2><ul>'
             f'<li>{airport_change}</li>'
             f'<li>{building_text}</li><li>{road_text}</li>'
             '<li>No minimum-area filter is added. Small retained fragments remain in the table and map.</li>'
             '<li>All other reviewed exclusions remain in force, including water, wetlands, forest, dense settlement and protected features.</li>'
             '</ul><p>At a 20 m processing resolution, a cell touched by a building edge can also contain adjacent land. '
             'No geometric building buffer is added, but the grid does not establish exact immediate clearance around a house. '
             'Road widths and source completeness still need closer review.</p></section>') if overrides else ''
    method=('Exclusions override later-review flags. Dense built-up areas, mapped water and the other accepted restrictions are removed. '
            +building_text+' '+road_text+
            ' Missing soil classifications remain nonblocking. No 550 m building buffer, slope cutoff or yield score is introduced.')
    green=('Land passes the mapped study rules. Excluded road cells are centreline-crossing proxies, not measured road boundaries. '
           'Unmapped buildings or wider infrastructure may extend outside mapped indicators. Missing soil and unclear agricultural policy remain later-review flags, not clearance.' if roads or buildings else
           'Land passes the mapped study rules. Infrastructure footprints and corridor widths remain incomplete; unmapped or wider facilities may extend beyond the unresolved point/line cells. '
           'Missing soil and unclear agricultural policy remain review flags under the agreed rules, not automatic exclusion or clearance.')
    return {'airport_message':airport_message,'changes':changes,'method':method,'green':green,
            'overrides':overrides,'has_comparison_changes':bool(overrides)}


def build(run,cluster):
    import os
    run=owned(run);cluster=owned(cluster)
    record=read_json(run/'run.json');original_hash=sha256(run/'run.json')
    verification=read_json(run/'Verification.json')
    if not verification['passed'] or verification['run_manifest_sha256'] != original_hash:
        raise ValueError('A matching successful independent screening verification is required')
    for name,digest in record['files'].items():
        if sha256(run/name)!=digest:raise ValueError('Changed screening artifact: '+name)
    study=read_json(run/'Study Config.json');catalog=read_json(run/'Reason Catalog.json')
    inventory=read_json(run/'Evidence Inventory.json')
    sources=read_json(owned(study['vector_manifest']))['layers']
    area=(study['bounds'][2]-study['bounds'][0])*(study['bounds'][3]-study['bounds'][1])/1e6
    pixel_area=record['grid']['resolution_m']**2/1e6
    wording=scenario_wording(study,record,pixel_area,area)
    previous_dir=owned(verification['old_screening_run'])
    previous_record=read_json(previous_dir/'run.json')
    previous_name=previous_record.get('study_name','Earlier Ontario provincial screen')
    comparison_expected=study.get('comparison_screening_run',study.get('comparison_baseline'))
    if comparison_expected and owned(comparison_expected)!=previous_dir:
        raise ValueError('Independent comparison does not use the requested prior screening run')
    totals=[];comparisons=[]
    for tech in ('wind','solar'):
        counts=record['counts'][tech]
        for state in ('excluded','unresolved','potential'):
            totals.append({'technology':tech,'status':state,'pixels':counts[state],
                           'area_km2':counts[state]*pixel_area,'percentage':counts[state]*pixel_area/area*100})
        transition=verification['old_new_comparison'][tech]['transition_km2']
        for before in range(3):
            for after in range(3):
                comparisons.append({'technology':tech,'old_status':['excluded','uncertain','potential'][before],
                                    'new_status':['excluded','unresolved','potential'][after],
                                    'area_km2':transition[before][after]})
    csv_file(run/'Screening Area Summary.csv',totals,list(totals[0]))
    csv_file(run/'Before After Comparison.csv',comparisons,list(comparisons[0]))
    write_json(run/'Before After Comparison.json',{'old_run':verification['old_screening_run'],
        'new_run':record['run_id'],'comparison':'Same new-grid cell centres sampled in each original status raster; not a change in ground conditions.',
        'old_run_manifest_sha256':sha256(previous_dir/'run.json'),'screening_overrides':wording['overrides'],
        'rows':comparisons})
    spot_rows=[]
    for row in verification['spot_checks']:
        spot_rows.append({key:row[key] for key in ('location','longitude','latitude','technology','status','passed')} |
                         {'reasons':'; '.join(row['reasons']),
                          'selection':row.get('selection','Known source point')})
    if spot_rows:csv_file(run/'Representative Location Audit.csv',spot_rows,list(spot_rows[0]))
    write_json(run/'Representative Location Audit.json',verification['spot_checks'])

    def link(path,label):
        return f'<a href="{escape(quote(os.path.relpath(path,run)),quote=True)}">{escape(label)}</a>'
    def table(headers,rows):
        return '<div class="table-scroll"><table><thead><tr>'+''.join(f'<th>{escape(h)}</th>' for h in headers)+'</tr></thead><tbody>'+''.join('<tr>'+''.join(f'<td>{v}</td>' for v in row)+'</tr>' for row in rows)+'</tbody></table></div>'
    summary_rows=[]
    comparison_rows=[]
    for tech in ('wind','solar'):
        values=record['counts'][tech]
        summary_rows.append([tech.title()]+[f'{values[k]*pixel_area:,.4f} km²' for k in ('excluded','unresolved','potential')])
        transitions=verification['old_new_comparison'][tech]['transition_km2']
        before=sum(transitions[2]);after=values['potential']*pixel_area
        comparison_rows.append([tech.title(),f'{before:,.4f} km²',f'{after:,.4f} km²',f'{after-before:+,.4f} km²'])
    reasons=[]
    for tech in ('wind','solar'):
        for key,count in sorted(record['counts'][tech]['exclusion_reasons'].items(),key=lambda kv:-kv[1]):
            if count:reasons.append([tech.title(),escape(catalog[key]['label']),f'{count*pixel_area:,.4f} km²'])
    source_rows=[]
    for key,item in sources.items():
        url=item.get('source_url',''); label=escape(key.replace('_',' ').title())
        if url.startswith(('https://','http://')):label=f'<a href="{escape(url,quote=True)}">{label}</a>'
        scope=item.get('scope_note') or item.get('scope') or '; '.join(item.get('limitations',[]))
        source_rows.append([label,escape(str(scope))])
    sample_rows=[[escape(r['location'].replace('_',' ')),r['technology'].title(),
                 f"{r['latitude']:.6f}, {r['longitude']:.6f}",
                 {1:'Excluded',2:'Unresolved',3:'Potential'}[r['status']],escape(r['reasons'])] for r in spot_rows]
    centre=study['centre']; name=study['name']
    airport_message=wording['airport_message']
    prior_viewer=ROOT/'outputs/clustering'/previous_record['run_id']/'REZ Screened Clustering.html'
    prior_link=link(prior_viewer,'Open previous comparison map') if prior_viewer.exists() else link(previous_dir/'run.json','Previous screening record')
    content=f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(name)} — Screening review</title><style>
body{{margin:0;background:#eef3f7;color:#152c3e;font:16px/1.55 system-ui,sans-serif}}main{{max-width:1120px;margin:auto;padding:32px 24px 70px}}h1{{font-size:30px;line-height:1.2}}h2{{margin-top:30px;font-size:22px}}a{{color:#005b91}}.card{{background:white;border:1px solid #d6e1e8;border-radius:12px;padding:22px;margin:18px 0}}.note{{background:#fff6df;border-left:4px solid #c58b00;padding:16px}}.tag{{color:#426476;font-weight:600;font-size:14px}}table{{border-collapse:collapse;width:100%;font-size:14px}}th,td{{padding:10px 12px;text-align:left;vertical-align:top;border-bottom:1px solid #dce5ea}}th{{background:#e7eff4}}.table-scroll{{overflow:auto}}details{{margin:20px 0}}summary{{font-weight:650;cursor:pointer}}td:last-child{{max-width:600px;overflow-wrap:anywhere}}li{{margin:9px 0}}.links{{display:flex;gap:18px;flex-wrap:wrap}}
</style></head><body><main><div class="tag">PUBLIC DATA · SEPARATE TEST · NO SCORES</div>
<h1>{escape(name)} screening and clustering</h1>
<p>A 10 km × 10 km study square centred near Huntsville Town Hall, 37 Main Street East. The recorded address reference is {centre['latitude']:.6f}, {centre['longitude']:.6f}; it is an approximate downtown anchor, not a municipal boundary.</p>
<div class="links">{link(cluster/'REZ Screened Clustering.html','Open test map')}{link(run/'Reviewed Matrix.json','Reviewed rules')}{link(run/'Verification.json','Verification record')}{link(run/'Source Inputs.json','Public source fingerprints')}</div>
<section class="card"><h2>Screening results</h2>{table(['Technology','Excluded','Unresolved','Potentially feasible'],summary_rows)}
{airport_message}<p>Area is measured on the 20 m processing grid. A 20 m cell does not imply 20 m source accuracy, ownership, site approval or sufficient project size.</p></section>
{wording['changes']}
<section class="card"><h2>Before and after</h2><p>Previous run: {escape(previous_name)} ({escape(previous_record['run_id'])}). {prior_link}.</p>{table(['Technology','Previous potential area','Current potential area','Net change under study rules'],comparison_rows)}<p>This compares the recorded screening choices and source coverage at the same grid-cell centres. It does not measure a change in the land or prove new project approvals. Added public building coverage can affect the result as well as the changed rules.</p></section>
<section class="note"><strong>What green means:</strong> {wording['green']}</section>
<section class="card"><h2>Huntsville-specific evidence</h2><p>The older Ontario built-up inventory has no local polygons. This test supplements it with historical CanVec settlement polygons and the <strong>2021 Huntsville population-centre boundary</strong>, used explicitly as a density-defined settlement proxy. The census boundary includes water and is not an individual-building footprint or municipal boundary. Exclusion overlaps are counted once.</p><p>The public soil query returned no mapped soil records here, and Huntsville lies outside the historical Greater Golden Horseshoe agricultural-land-base inventory. Those gaps remain visible as later-review flags, as agreed; they do not establish poor soils or absence of agricultural designations. Historic electrical inventories are also sparse here, so distance means distance to a mapped record, not verified distance to the current network.</p></section>
<section class="card"><h2>The method, step by step</h2><ol>
<li><strong>Define the area.</strong> Keep the recorded centre fixed and extend 5 km in each projected direction: exactly 100 km². Build 100 parent squares of 1 km² and 250,000 cells of 20 m × 20 m.</li>
<li><strong>Bring in public evidence.</strong> Use verified local coverage, including additional public data where earlier regional downloads do not cover Huntsville. A failed query is never treated as empty land. Preserve original dates, licences and source gaps.</li>
<li><strong>Apply wind and solar rules separately.</strong> {wording['method']}</li>
<li><strong>Check every result cell.</strong> Independently reconstruct the source masks, reason bits and precedence; reconcile all areas and inspect representative source locations. Compare the explicitly recorded prior screen at the same cell centres for audit context.</li>
<li><strong>Filter first, then cluster.</strong> Only retained cells form location fragments. Coordinate groups come first; connected feature groups then use area-weighted Ward merging within each geographic group and connected patch. Means use retained land only; holes and excluded gaps stay empty.</li>
</ol><p>Clustering attributes describe similarity—resource context, terrain, cover, categorical soil and mapped grid geography. They do not rank sites or establish generation yield, road cost, circuit capacity or approval. The requested geographic group count is illustrative, and no minimum project size is applied.</p></section>
<section class="card"><h2>How to review the map</h2><ol><li>Select Wind or Solar, then Screening.</li><li>Switch to Geographic groups, then Feature groups. If no candidates remain, no clusters are fitted.</li><li>Click retained fragments to inspect their area and attributes. Use the saved location tables for the full review flags and group IDs.</li></ol>
<div class="links">{link(cluster/'wind'/'Candidate Locations.csv','Wind locations')}{link(cluster/'solar'/'Candidate Locations.csv','Solar locations')}{link(run/'Screening Area Summary.csv','Area summary')}{link(run/'Before After Comparison.csv','Old/new comparison')}</div></section>
<details><summary>Exclusion reasons and affected area</summary><p>Reasons overlap. Do not sum these rows as distinct excluded area.</p>{table(['Technology','Reason','Grid area touched'],reasons)}</details>
<details><summary>Representative source checks</summary><p>These points come from independently reconstructed source masks. They are reproducibility checks, not field inspections.</p>{table(['Check','Technology','Latitude, longitude','Result','Recorded reasons'],sample_rows)}</details>
<details><summary>Public layers and coverage notes</summary>{table(['Public layer','Scope and limitations'],source_rows)}</details>
<details><summary>Remaining data limitations</summary><ul>{''.join('<li>'+escape(str(x))+'</li>' for x in record['geometry_limitations'])}</ul></details>
<p>The Ontario map, its active pointers and the Wellington–Dufferin test remain separate. The existing offshore research catalogue is unchanged; this is an onshore wind and ground-mounted solar test.</p>
</main></body></html>'''
    (run/'Screening Review.html').write_text(content,encoding='utf-8')
    files=['Screening Review.html','Screening Area Summary.csv','Before After Comparison.csv','Before After Comparison.json','Representative Location Audit.json']
    if spot_rows:files.append('Representative Location Audit.csv')
    if sha256(run/'run.json')!=original_hash:raise ValueError('Frozen run changed')
    write_json(run/'Report Receipt.json',{'created_utc':utc_now(),'run_manifest_sha256':original_hash,
        'verification_sha256':sha256(run/'Verification.json'),'generator_sha256':sha256(Path(__file__)),
        'files':{name:sha256(run/name) for name in files},'scoring_enabled':False})
    print(run/'Screening Review.html')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--run',type=Path,required=True)
    parser.add_argument('--cluster-output',type=Path,required=True);args=parser.parse_args()
    build(args.run,args.cluster_output)
