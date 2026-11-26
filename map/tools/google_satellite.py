"""Server-side consumer of Google Maps Platform's official satellite tile API."""

from http.client import HTTPException
import json
from threading import Lock
from time import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


_GOOGLE_MAPS = "https://tile.googleapis.com"
_RESPONSE_LIMIT = 4 * 1024 * 1024
_SESSION_REFRESH_MARGIN = 60


class GoogleSatelliteError(RuntimeError):
    """A provider or configuration error safe to report to the local viewer."""


class GoogleSatellite:
    """Share one expiring session across the local viewer's tile requests."""

    def __init__(self, key: str):
        if not isinstance(key, str) or not key.strip():
            raise GoogleSatelliteError("Google Satellite requires a Google Maps Tile API key.")
        self._key = key.strip()
        self._lock = Lock()
        self._session = ""
        self._expiry = 0

    def _request(self, path, params=None, payload=None):
        url = _GOOGLE_MAPS + path + "?" + urlencode({"key": self._key, **(params or {})})
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if data is not None else {}
        try:
            with urlopen(Request(url, data=data, headers=headers), timeout=12) as response:
                body = response.read(_RESPONSE_LIMIT + 1)
                content_type = response.headers.get_content_type()
                cache_control = response.headers.get("Cache-Control", "").strip()
        except HTTPError as exc:
            exc.close()
            raise GoogleSatelliteError(f"Google Maps returned HTTP {exc.code}.") from None
        except (OSError, HTTPException, ValueError):
            raise GoogleSatelliteError("Google Maps could not return the requested content.") from None
        if not body or len(body) > _RESPONSE_LIMIT:
            raise GoogleSatelliteError("Google Maps returned an invalid response size.")
        if not cache_control or "\r" in cache_control or "\n" in cache_control:
            cache_control = "no-store"
        return body, content_type, cache_control

    def _json(self, path, params=None, payload=None):
        body, content_type, _ = self._request(path, params, payload)
        try:
            result = json.loads(body) if content_type == "application/json" else None
        except (UnicodeError, ValueError):
            result = None
        if not isinstance(result, dict):
            raise GoogleSatelliteError("Google Maps returned invalid metadata.")
        return result

    def _token(self):
        with self._lock:
            if self._expiry > time() + _SESSION_REFRESH_MARGIN:
                return self._session
            response = self._json("/v1/createSession", payload={
                "mapType": "satellite",
                "language": "en-US",
                "region": "CA",
            })
            session = response.get("session")
            try:
                expiry = int(response["expiry"])
            except (KeyError, TypeError, ValueError, OverflowError):
                expiry = 0
            if not isinstance(session, str) or not session or expiry <= time():
                raise GoogleSatelliteError("Google Maps returned an invalid satellite session.")
            self._session, self._expiry = session, expiry
            return session

    def tile(self, z: int, x: int, y: int) -> tuple[bytes, str, str]:
        if (
            any(type(value) is not int for value in (z, x, y))
            or not 0 <= z <= 22
            or not 0 <= x < (1 << z)
            or not 0 <= y < (1 << z)
        ):
            raise GoogleSatelliteError("Invalid Google Satellite tile coordinates.")
        body, content_type, cache_control = self._request(
            f"/v1/2dtiles/{z}/{x}/{y}", {"session": self._token()},
        )
        if content_type not in {"image/jpeg", "image/png"}:
            raise GoogleSatelliteError("Google Maps returned an invalid satellite tile.")
        return body, content_type, cache_control

    def copyright(self, zoom: int, north: float, south: float, east: float, west: float) -> str:
        if (
            type(zoom) is not int or not 0 <= zoom <= 22
            or not -90 <= south < north <= 90
            or not (-180 <= east <= 180 and -180 <= west <= 180)
        ):
            raise GoogleSatelliteError("Invalid Google Satellite viewport.")
        result = self._json("/tile/v1/viewport", {
            "session": self._token(),
            "zoom": zoom,
            "north": north,
            "south": south,
            "east": east,
            "west": west,
        })
        attribution = result.get("copyright")
        if not isinstance(attribution, str) or not attribution.strip():
            raise GoogleSatelliteError("Google Maps did not return satellite attribution.")
        return attribution
