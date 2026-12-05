#!/usr/bin/env python3
"""Build the self-contained ENG 4000 | Renewable Energy Zone Optimizer HTML dashboard."""
from __future__ import annotations

import argparse
import base64
import csv
import json
import os
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools/screening"))

from common import check_map_unchanged, utc_now, write_json  # noqa: E402


def _carto_browser_key() -> str | None:
    key = os.environ.get("REZ_CARTO_KEY")
    if key is None:
        cfg = Path(os.environ.get("REZ_CARTO_KEY_FILE") or ROOT / "assets/carto_basemaps.json")
        if not cfg.is_file():
            return None
        key = json.loads(cfg.read_text(encoding="utf-8-sig")).get("api_key")
    if not isinstance(key, str) or not key or any(ch.isspace() for ch in key):
        return None
    return quote(key, safe="")
from tools.optimizer.engine import (  # noqa: E402
    build_zone_catalog,
    compute_all_zones_summary,
    load_cost_assumptions,
    optimize_solar_zone,
    optimize_wind_zone,
)

HERE = Path(__file__).resolve().parent
DEFAULT_HTML = ROOT / "outputs/optimizer/REZ Zone Optimizer.html"
DEFAULT_SUMMARY_CSV = ROOT / "outputs/optimizer/All Zones Screening LCOE Summary.csv"
DEFAULT_MANIFEST = ROOT / "outputs/optimizer/manifest.json"
DEFAULT_ZONE_ID = "sw_wind_no550m_rez_1"


def _b64(rel_path: str) -> str:
    return base64.b64encode((ROOT / rel_path).read_bytes()).decode("ascii")


def _basemaps_config() -> dict:
    raw = json.loads((ROOT / "data/basemaps.json").read_text(encoding="utf-8"))
    by_id = {b["id"]: b for b in raw}
    key = _carto_browser_key()
    if key:
        grey_tpl = f"{by_id['grey_light']['template']}?key={key}"
        grey_credit = by_id["grey_light"]["credit"]
    else:
        grey_tpl = by_id["openstreetmap"]["template"]
        grey_credit = by_id["openstreetmap"]["credit"]

    return {
        "grey": {
            "template": grey_tpl,
            "credit": grey_credit,
            "maxNativeZoom": 19,
        },
        "satellite": {
            "template": by_id["esri_satellite"]["template"],
            "credit": by_id["esri_satellite"]["credit"],
            "maxNativeZoom": by_id["esri_satellite"].get("maxNativeZoom", 19),
        },
        "osm": {
            "template": by_id["openstreetmap"]["template"],
            "credit": by_id["openstreetmap"]["credit"],
            "maxNativeZoom": by_id["openstreetmap"].get("maxNativeZoom", 19),
        },
    }


def _write_summary_csv(rows: list[dict], output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    cols = [
        "zone_id", "zone_name", "region", "technology", "scenario", "area_km2",
        "installed_mw", "net_gwh", "net_cf_pct", "loss_pct", "grid_distance_km",
        "voltage_kv", "lcoe_cad_mwh", "mwh_per_1k",
    ]
    with output_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=cols)
        writer.writeheader()
        writer.writerows(rows)


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as tmp:
        tmp_path = Path(tmp.name)
        try:
            tmp.write(text.encode("utf-8"))
            tmp.close()
            tmp_path.chmod(0o644)
            tmp_path.replace(path)
        finally:
            tmp_path.unlink(missing_ok=True)


def build_optimizer(output_html: Path = DEFAULT_HTML) -> dict:
    """Build HTML dashboard, all-zones CSV summary, and audit manifest."""
    costs = load_cost_assumptions()
    catalog = build_zone_catalog(ROOT)
    by_id = {z["id"]: z for z in catalog["zones"]}
    default_zone_id = DEFAULT_ZONE_ID if DEFAULT_ZONE_ID in by_id else catalog["zones"][0]["id"]

    payload = {
        "defaultZoneId": default_zone_id,
        "costs": costs,
        "zones": catalog["zones"],
        "grid": catalog["grid"],
    }

    leaflet_css = re.sub(
        r"""url\((["']?)(images/[^)"']+)\1\)""",
        lambda m: "url(data:image/png;base64," + _b64("assets/vendor/" + m.group(2)) + ")",
        (ROOT / "assets/vendor/leaflet.css").read_text(encoding="utf-8"),
    )

    font_regular = _b64("assets/branding/fonts/regular.woff2")
    font_bold = _b64("assets/branding/fonts/bold.woff2")
    optimizer_css = (
        (HERE / "optimizer.css")
        .read_text(encoding="utf-8")
        .replace("@@FONT_REGULAR@@", font_regular)
        .replace("@@FONT_BOLD@@", font_bold)
    )

    tokens = {
        "LEAFLET_CSS": leaflet_css,
        "LEAFLET_JS": (ROOT / "assets/vendor/leaflet.js").read_text(encoding="utf-8").split("//# sourceMappingURL=", 1)[0],
        "IESO_LOGO": "data:image/png;base64," + _b64("assets/branding/ieso.png"),
        "OPTIMIZER_CSS": optimizer_css,
        "OPTIMIZER_DATA": json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c"),
        "BASEMAPS": json.dumps(_basemaps_config(), ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c"),
        "OPTIMIZER_CORE_JS": (HERE / "optimizer_core.js").read_text(encoding="utf-8"),
        "OPTIMIZER_UI_JS": (HERE / "optimizer_ui.js").read_text(encoding="utf-8"),
    }

    template = (HERE / "template.html").read_text(encoding="utf-8")
    html = re.sub(r"@@([A-Z0-9_]+)@@", lambda m: tokens[m.group(1)], template)
    _atomic_write_text(output_html, html)

    summary_rows = compute_all_zones_summary(catalog, costs)
    summary_csv_path = output_html.parent / "All Zones Screening LCOE Summary.csv"
    _write_summary_csv(summary_rows, summary_csv_path)

    default_wind = optimize_wind_zone(by_id[default_zone_id], None, costs)
    solar_sample_id = "sw_solar_rez_1" if "sw_solar_rez_1" in by_id else next(z["id"] for z in catalog["zones"] if z["technology"] == "solar")
    default_solar = optimize_solar_zone(by_id[solar_sample_id], None, costs)

    baseline_status = check_map_unchanged()
    manifest = {
        "generated_utc": utc_now(),
        "html_path": str(output_html.relative_to(ROOT)) if output_html.is_relative_to(ROOT) else str(output_html),
        "html_mb": round(output_html.stat().st_size / 1e6, 2),
        "summary_csv": str(summary_csv_path.relative_to(ROOT)) if summary_csv_path.is_relative_to(ROOT) else str(summary_csv_path),
        "zones_total": len(catalog["zones"]),
        "wind_zones": sum(1 for z in catalog["zones"] if z["technology"] == "wind"),
        "solar_zones": sum(1 for z in catalog["zones"] if z["technology"] == "solar"),
        "default_wind_zone": default_zone_id,
        "default_wind_selected": {k: v for k, v in default_wind["selected"].items() if k not in ("turbines", "selected_cell_indices")},
        "sample_solar_zone": solar_sample_id,
        "sample_solar_selected": {k: v for k, v in default_solar["selected"].items() if k != "selected_cell_indices"},
        "map_protection": baseline_status,
    }
    manifest_path = output_html.parent / "manifest.json"
    write_json(manifest_path, manifest)
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_HTML)
    args = parser.parse_args()
    info = build_optimizer(args.output.resolve())
    print(json.dumps(info, indent=2))
