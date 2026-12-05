"""Prepare saved inputs and run the offline research pilot without modifying the map."""
from pathlib import Path
import subprocess
import sys


def main():
    here = Path(__file__).resolve().parent
    root = here.parents[1]
    for script in ["prepare.py", "run_pilot.py"]:
        subprocess.run([sys.executable, "-B", str(here / script)], cwd=root, check=True)


if __name__ == "__main__":
    main()
