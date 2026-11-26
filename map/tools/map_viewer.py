"""Portable, project-local viewer for generated map files (standard library only)."""

import argparse
from functools import partial
import hashlib
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, unquote, urlsplit
from urllib.request import ProxyHandler, build_opener
import webbrowser

if __package__:
    from .basemap_access import BasemapAccess, GoogleSatelliteError
else:
    from basemap_access import BasemapAccess, GoogleSatelliteError

ROOT = Path(__file__).resolve().parents[1]
HOST = "127.0.0.1"
HEALTH_PATH = "/_map_viewer_health"


def server_identity(outputs, providers):
    digest = hashlib.sha256(str(Path(outputs).resolve()).encode("utf-8")).hexdigest()
    return {"service": "standalone-map-viewer-v2", "outputs": digest, "providers": providers}


class MapHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, directory, providers, **kwargs):
        self.providers = providers
        self.output_root = Path(directory).resolve()
        super().__init__(*args, directory=str(self.output_root), **kwargs)

    def log_message(self, format, *args):
        pass

    def end_headers(self):
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def send_head(self):
        hosts = self.headers.get_all("Host", [])
        if len(hosts) != 1 or not re.fullmatch(r"(?:127\.0\.0\.1|localhost)(?::[0-9]{1,5})?", hosts[0], re.I):
            self.send_error(403, "Use the local map viewer address")
            return None
        request = urlsplit(self.path)
        raw_path = request.path
        if raw_path == HEALTH_PATH:
            return self.json_response(server_identity(self.output_root, self.providers.state()))
        if raw_path.startswith("/_map_basemap/"):
            referer = self.headers.get("Referer", "")
            if not self.providers.same_origin(referer, hosts[0]):
                self.send_error(403, "Use this map's local viewer.")
                return None
            return self.basemap_response(request, f"http://{hosts[0]}/")
        path = unquote(raw_path)
        if "\x00" in path or "\\" in path or ".." in path.split("/"):
            self.send_error(403, "Only generated map outputs are available")
            return None
        resolved = (self.output_root / path.lstrip("/")).resolve()
        try:
            resolved.relative_to(self.output_root)
        except ValueError:
            self.send_error(403, "Only generated map outputs are available")
            return None
        if resolved.is_dir():
            self.send_error(404, "Choose a map HTML file")
            return None
        return super().send_head()

    def response(self, content, content_type, cache_control="no-store"):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", cache_control)
        self.end_headers()
        return BytesIO(content)

    def json_response(self, body):
        return self.response(json.dumps(body).encode("utf-8"), "application/json")

    def basemap_response(self, request, referer):
        if request.path == "/_map_basemap/status":
            return self.json_response(self.providers.state())
        if request.path == "/_map_basemap/google/copyright" and self.providers.google:
            try:
                params = parse_qs(request.query, max_num_fields=5)
                values = [float(params[key][0]) for key in ("north", "south", "east", "west")]
                zoom = int(params["zoom"][0])
                north, south, east, west = values
                if not (0 <= zoom <= 20 and -90 <= south < north <= 90 and -180 <= west < east <= 180):
                    raise ValueError("Invalid viewport.")
                return self.json_response({"copyright": self.providers.google.copyright(zoom, *values)})
            except (KeyError, OSError, ValueError, GoogleSatelliteError):
                self.send_error(502, "Google Maps attribution is unavailable.")
                return None
        match = re.fullmatch(r"/_map_basemap/(carto|google)/([a-z_]+)/([0-9]{1,2})/([0-9]{1,7})/([0-9]{1,7})(@2x)?\.png", request.path)
        if not match:
            self.send_error(404, "Basemap tile endpoint not found.")
            return None
        provider, style, z, x, y, retina = match.groups()
        try:
            return self.response(*self.providers.tile(provider, style, int(z), int(x), int(y), retina or "", referer))
        except (OSError, ValueError, GoogleSatelliteError):
            self.send_error(502, "Basemap tile is unavailable.")
            return None

    def list_directory(self, path):
        self.send_error(404, "Directory listing is disabled")
        return None


def make_server(outputs, port):
    outputs = Path(outputs).resolve()
    if not outputs.is_dir():
        raise ValueError("The map output folder does not exist.")
    server = ThreadingHTTPServer((HOST, port), partial(MapHandler, directory=str(outputs), providers=BasemapAccess()))
    server.daemon_threads = True
    return server


def server_status(port, outputs, providers):
    opener = build_opener(ProxyHandler({}))
    try:
        with opener.open(f"http://{HOST}:{port}{HEALTH_PATH}", timeout=0.5) as response:
            return "own" if json.load(response) == server_identity(outputs, providers) else "other"
    except HTTPError:
        return "other"
    except URLError as exc:
        return "free" if isinstance(exc.reason, ConnectionRefusedError) else "other"
    except (ValueError, OSError):
        return "other"


def ensure_server(outputs, preferred_port):
    # A copied project can coexist with the original; never stop another service.
    providers = BasemapAccess().state()
    for port in range(preferred_port, min(preferred_port + 20, 65536)):
        state = server_status(port, outputs, providers)
        if state == "own":
            return f"http://{HOST}:{port}"
        if state == "other":
            continue
        options = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
                   "stderr": subprocess.DEVNULL, "cwd": str(ROOT)}
        if os.name == "nt":
            options["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            options["start_new_session"] = True
        process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--serve", "--port", str(port)], **options)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if server_status(port, outputs, providers) == "own":
                return f"http://{HOST}:{port}"
            if process.poll() is not None:
                break
            time.sleep(0.1)
        if process.poll() is None:
            process.terminate()
    raise RuntimeError("The local map viewer could not find an available port.")


def project_config():
    config = json.loads((ROOT / "map_project.json").read_text(encoding="utf-8"))
    output = (ROOT / config["output_html"]).resolve()
    output.relative_to((ROOT / "outputs").resolve())
    port = config["preferred_port"]
    if not isinstance(port, int) or not 1024 <= port <= 65515:
        raise ValueError("Invalid preferred viewing port.")
    return config, output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--print-path", action="store_true")
    mode.add_argument("--print-url", action="store_true")
    mode.add_argument("--serve", action="store_true")
    parser.add_argument("--port", type=int)
    args = parser.parse_args()
    config, output = project_config()
    outputs = ROOT / "outputs"
    port = args.port if args.port is not None else config["preferred_port"]
    if args.serve:
        with make_server(outputs, port) as server:
            print(f"{config['title']}: http://{HOST}:{server.server_port}", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
        return
    if not output.is_file():
        parser.exit(1, "Run Build REZ Screening Map or python build_map.py first.\n")
    if args.print_path:
        print(output)
        return
    try:
        url = ensure_server(outputs, port) + "/" + quote(output.relative_to(outputs).as_posix())
    except (OSError, RuntimeError):
        url = output.as_uri()
    if not args.print_url:
        webbrowser.open(url)
    print(url)


if __name__ == "__main__":
    main()
