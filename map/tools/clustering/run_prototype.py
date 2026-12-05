"""Rebuild the public-data location table, clustering and viewer in a new folder."""
from __future__ import annotations
import argparse
from datetime import datetime
from pathlib import Path
import subprocess
import sys
from zoneinfo import ZoneInfo

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'tools/screening'))
from common import check_map_unchanged

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output',type=Path,help='New output folder; completed results are never overwritten')
    args=p.parse_args()
    output=args.output or ROOT/'outputs/clustering'/datetime.now(ZoneInfo('America/Toronto')).strftime('%Y-%m-%d-wellington-dufferin-%H%M%S')
    output=output.resolve()
    if output.exists():raise ValueError('Choose a new output folder; existing results are preserved')
    check_map_unchanged()
    steps=[('build_location_table.py',['--output',str(output)]),('cluster_locations.py',['--run',str(output)]),
           ('verify_prototype.py',['--run',str(output)]),('build_prototype_report.py',['--run',str(output)])]
    for script,options in steps:
        print('Running',script,flush=True)
        subprocess.run([sys.executable,'-B',str(ROOT/'tools/clustering'/script),*options],cwd=ROOT,check=True)
    check_map_unchanged()
    print('Completed:',output/'REZ Clustering Prototype.html')
    print('CSV tables are ready. The optional Excel presentation snapshot uses build_workbook.mjs.')

if __name__=='__main__':main()
