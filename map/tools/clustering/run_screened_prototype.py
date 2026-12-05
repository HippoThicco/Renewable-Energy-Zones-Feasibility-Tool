"""Rebuild and verify the screened two-stage test in a new independent run folder."""
from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import shutil
import subprocess
import sys
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'tools/screening'))
from common import check_map_unchanged, sha256

BASELINE = ROOT/'outputs/clustering/2026-11-25-wellington-dufferin-01'
CODE = ['tools/clustering/build_screened_table.py', 'tools/clustering/cluster_screened.py',
        'tools/clustering/build_screened_report.py', 'tools/clustering/verify_screened_prototype.py',
        'tools/clustering/run_screened_prototype.py', 'tools/clustering/build_location_table.py',
        'tools/clustering/build_offshore_context.py',
        'tools/clustering/cluster_locations.py', 'tools/screening/common.py',
        'requirements-clustering.txt', 'tests/test_screened_table.py',
        'tests/test_screened_clustering.py', 'tests/test_screened_viewer.cjs',
        'tests/test_screened_run_source.py', 'tests/test_screened_study_config.py']


def verify_baseline():
    record = json.loads((BASELINE/'validation_summary.json').read_text())
    hashes = record['files']
    for name, expected in hashes.items():
        value = expected['sha256'] if isinstance(expected, dict) else expected
        path = BASELINE/name
        if not path.exists() or sha256(path) != value:
            raise ValueError('Original prototype changed: '+str(path))
    return {'unchanged': True, 'verified_saved_files': len(hashes),
            'baseline_run': str(BASELINE.relative_to(ROOT))}


def explanation_for(technologies):
    summaries = []
    for tech, data in technologies.items():
        fragments = data['candidate_fragments']
        area = data['screening_area_km2']['potential']
        if fragments:
            summaries.append(f"{tech.title()}: {fragments:,} retained fragments covering {area:.4f} km². Inspect both geographic and feature groups.")
        else:
            summaries.append(f"{tech.title()}: no status-3 land remains in this study window. No clusters are fitted; excluded or uncertain land is not promoted.")
    return '''OPEN THE REVISED TEST CASE

Open REZ Screened Clustering.html in your normal browser.
1. Select a technology and Screening: red is excluded, amber uncertain, green potentially buildable under this run's rules.
2. Select Geographic groups: broad groups use coordinates only. Separate patches may share a geographic group; blank gaps remain blank.
3. Select Feature groups: connected candidate patches are grouped by retained attributes inside each geographic group.
4. Click a retained fragment for its eligible area, parent cell and measured attributes. Filter by geographic group for a closer look.
5. Switch technology to compare its separately screened results.

THIS RUN
''' + '\n'.join(summaries) + '''

TABLES
Each technology folder contains Candidate Locations.csv and Parent Screening Audit.csv.
Where candidates remain, Location Clusters.csv contains parent IDs, fragment IDs and both group IDs; Cluster Summary.csv contains area-weighted summaries.
The parent summaries retain all original parent-cell screening shares.
The original November 25 prototype is preserved in its separate folder.

READ THE RESULTS
20 m analysis samples do not establish exact 20 m clearance or increase native data precision.
Each location table records the actual screening source grid, source run, and retained source limitations.
Small fragments and remaining source-boundary overlaps require review. Groups are not approved sites or construction layouts.
No suitability scores, economic rankings or circuit hosting-capacity estimates are introduced.
Clustering settings are illustrative, and the pilot's fragmentation limits regional conclusions.
'''


def build_steps(output, screening_run=None, study_config=None):
    table_options = ['--output', str(output)]
    if screening_run is not None:
        table_options += ['--screening-run', str(screening_run)]
    if study_config is not None:
        if screening_run is None:
            raise ValueError('A regional study requires an explicit screening run')
        table_options += ['--study-config', str(study_config)]
    # The historical offshore companion joins the WD baseline. Never attach those
    # 3,960 rows to a different regional study; the shared future catalogue stays saved.
    offshore = [('build_offshore_context.py', ['--output', str(output/'future_context')])] if study_config is None else []
    return [('build_screened_table.py', table_options), *offshore,
            ('cluster_screened.py', ['--run', str(output)]),
            ('verify_screened_prototype.py', ['--run', str(output)]),
            ('build_screened_report.py', ['--run', str(output)])]


def finalize(output, make_current=False):
    if (output/'run.json').exists():
        raise ValueError('Completed run exists; choose a new output folder')
    verification = json.loads((output/'independent_verification.json').read_text())
    if not verification.get('passed'):
        raise ValueError('Cannot finalize a run without independent verification')
    baseline = verify_baseline()
    main = check_map_unchanged()
    technologies = {}
    for tech in ['wind', 'solar']:
        table = json.loads((output/tech/'location_table.json').read_text())
        clusters = json.loads((output/tech/'clustering.json').read_text())
        technologies[tech] = {'screening_area_km2': table['metadata']['screening_area_km2'],
                              'study_name':table['metadata'].get('study_name','Wellington–Dufferin'),
                              'study_config':table['metadata'].get('study_config'),
                              'candidate_fragments': len(table['rows']),
                              'screening_run_manifest': table['metadata'].get('screening_run_manifest'),
                              'screening_resolution_m': table['metadata'].get('screening_resolution_m'),
                              'diagnostics': clusters['diagnostics'],
                              'settings': clusters['metadata']['settings']}
    for name in CODE:
        target = output/'code_snapshot'/name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT/name, target)
    (output/'START HERE.txt').write_text(explanation_for(technologies))
    files = {str(p.relative_to(output)): sha256(p) for p in sorted(output.rglob('*')) if p.is_file()}
    result = {'run_id': output.name, 'created_toronto': datetime.now(ZoneInfo('America/Toronto')).isoformat(),
              'status': 'verified', 'method': 'screen first, coordinate groups, connected feature subgroups',
              'public_sources_only': True, 'scoring_enabled': False, 'ranking_enabled': False,
              'technologies': technologies, 'main_map': main, 'original_prototype': baseline,
              'browser_render_verified': False, 'native_windows_execution_verified': False,
              'validation': 'independent_verification.json', 'files': files}
    (output/'run.json').write_text(json.dumps(result, indent=2, allow_nan=False)+'\n')
    if make_current:
        pointer = ROOT/'data/clustering/current_screened_run.json'
        pointer.parent.mkdir(parents=True, exist_ok=True)
        pointer.write_text(json.dumps({'run_id': output.name, 'run': str(output.relative_to(ROOT)),
                                      'viewer': str((output/'REZ Screened Clustering.html').relative_to(ROOT))}, indent=2)+'\n')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--screening-run', type=Path, help='Saved screening run.json or folder; defaults to the current screen without changing its pointer')
    parser.add_argument('--study-config',type=Path,help='Regional grid and public manifests; preserves existing regional studies')
    parser.add_argument('--finalize-existing', action='store_true', help='Finalize an independently verified unfinished draft')
    parser.add_argument('--set-current', action='store_true', help='Update the screened prototype navigation pointer')
    args = parser.parse_args()
    output = args.output.resolve()
    if not args.finalize_existing:
        if output.exists():
            raise ValueError('Choose a new output folder; existing results are preserved')
        before = verify_baseline()
        check_map_unchanged()
        for script, options in build_steps(output, args.screening_run, args.study_config):
            subprocess.run([sys.executable, '-B', str(ROOT/'tools/clustering'/script), *options],
                           cwd=ROOT, check=True)
        if before != verify_baseline():
            raise ValueError('Original prototype protection changed')
    result = finalize(output, args.set_current)
    print('Verified screened prototype:', output/'REZ Screened Clustering.html')
    print(json.dumps({t: d['candidate_fragments'] for t, d in result['technologies'].items()}))


if __name__ == '__main__':
    main()
