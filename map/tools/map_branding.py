"""Render the project's local IESO-style map header."""
import base64
from html import escape
import json
from pathlib import Path

BRANDING = Path(__file__).resolve().parents[1] / "assets" / "branding"


def load_branding():
    config = json.loads((BRANDING / "map_header.json").read_text(encoding="utf-8"))
    for field in ("map_title", "classification", "usage_note"):
        if not isinstance(config.get(field), str) or not config[field].strip():
            raise ValueError(f"Missing map header field: {field}")
    return config


def branding_tokens():
    config = load_branding()
    logo = "data:image/png;base64," + base64.b64encode((BRANDING / "ieso.png").read_bytes()).decode("ascii")
    header = (BRANDING / "header.html").read_text(encoding="utf-8").format(
        logo=logo, **{key: escape(value) for key, value in config.items()})
    css = (BRANDING / "header.css").read_text(encoding="utf-8")
    for name in ("regular", "bold"):
        data = base64.b64encode((BRANDING / "fonts" / f"{name}.woff2").read_bytes()).decode("ascii")
        css = css.replace(f"__FONT_{name.upper()}__", "data:font/woff2;base64," + data)
    return {
        "@@PAGE_TITLE@@": escape(f"{config['map_title']} — {config['classification']}"),
        "@@MAP_HEADER@@": header,
        "@@MAP_HEADER_CSS@@": css,
    }
