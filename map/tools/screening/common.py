"""Shared paths and reproducibility helpers for the public screening pilot."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data" / "screening"


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def relative(path):
    return str(Path(path).resolve().relative_to(ROOT.resolve()))


def owned(path):
    resolved = (ROOT / path).resolve()
    if not resolved.is_relative_to(ROOT.resolve()):
        raise ValueError(f"Input is outside this independent project: {path}")
    return resolved


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".part")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(path)


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def check_map_unchanged():
    # The first pilot's original baseline remains immutable. An explicitly
    # rebuilt map has a separate current protection baseline, so independent
    # analytical tools can still protect the current viewer on later runs.
    current_path = DATA / "manifests" / "active_map_baseline.json"
    if current_path.exists():
        current = read_json(current_path)
        baseline = current["files"]
        baseline_name = relative(current_path)
    else:
        baseline_path = DATA / "manifests" / "existing_map_baseline.json"
        baseline = read_json(baseline_path)
        baseline_name = relative(baseline_path)
    differences = [name for name, digest in baseline.items()
                   if not owned(name).exists() or sha256(owned(name)) != digest]
    if differences:
        raise ValueError(f"Existing map files changed: {differences}")
    return {"unchanged": True, "file_count": len(baseline),
            "baseline": baseline_name,
            "html_sha256": baseline["outputs/Ontario REZ Screening Map.html"]}
