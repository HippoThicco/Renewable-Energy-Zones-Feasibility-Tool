"""Access the map's fixed, credentialed basemap providers from its local viewer."""

import json
import os
from pathlib import Path
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

if __package__:
    from .google_satellite import GoogleSatellite, GoogleSatelliteError
else:
    from google_satellite import GoogleSatellite, GoogleSatelliteError


CARTO_STYLES = {
    "voyager": "rastertiles/voyager",
    "dark_mode": "dark_all",
    "grey_light": "light_all",
    "grey_no_labels": "light_nolabels",
}


def read_carto_key():
    if key := os.environ.get("REZ_CARTO_KEY"):
        return key.strip()
    filename = os.environ.get("REZ_CARTO_KEY_FILE") or Path(__file__).resolve().parents[1] / "assets" / "carto_basemaps.json"
    try:
        key = json.loads(Path(filename).read_text(encoding="utf-8-sig")).get("api_key")
    except (OSError, ValueError, AttributeError):
        return ""
    return key.strip() if isinstance(key, str) else ""


class BasemapAccess:
    def __init__(self):
        self.carto = read_carto_key()
        google_key = os.environ.get("REZ_GOOGLE_MAPS_TILE_KEY", "").strip()
        self.google = GoogleSatellite(google_key) if google_key else None

    def state(self):
        return {"carto": bool(self.carto), "google": bool(self.google)}

    def tile(self, provider, style, z, x, y, retina, referer):
        if not 0 <= z <= 20 or not (0 <= x < 2**z and 0 <= y < 2**z):
            raise ValueError("Invalid tile coordinates.")
        if provider == "google" and style == "satellite" and self.google and not retina:
            return self.google.tile(z, x, y)
        if provider != "carto" or style not in CARTO_STYLES or not self.carto:
            raise ValueError("This basemap is unavailable.")
        url = f"https://basemaps.cartocdn.com/{CARTO_STYLES[style]}/{z}/{x}/{y}{retina}.png?key={quote(self.carto, safe='')}"
        request = Request(url, headers={"Referer": referer, "User-Agent": "Ontario-REZ-Map/1.0"})
        with urlopen(request, timeout=8) as response:
            if not response.headers.get_content_type().startswith("image/"):
                raise ValueError("CARTO returned an invalid tile.")
            return response.read(2_000_000), response.headers.get_content_type(), "private, max-age=3600"

    @staticmethod
    def same_origin(referer, host):
        try:
            source = urlsplit(referer)
        except ValueError:
            return False
        return source.scheme == "http" and source.netloc.lower() == host.lower()
