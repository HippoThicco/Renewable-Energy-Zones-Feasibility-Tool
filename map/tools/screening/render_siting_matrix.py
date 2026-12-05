"""Render the current siting specification as a readable static HTML document."""
from __future__ import annotations

import html
import os
from pathlib import Path
import re
import sys
from urllib.parse import quote, unquote, urlsplit

import mistune

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, check_map_unchanged, read_json, sha256, write_json


def render():
    source = ROOT / "docs/screening/Screening Matrix.md"
    rules_path = ROOT / "data/screening/config/siting_matrix.json"
    rules = read_json(rules_path)
    rows = ["| Public layer | Wind | Ground-mounted solar | Basis and evidence needed |",
            "| --- | --- | --- | --- |"]
    for item in rules["layers"]:
        basis = ", ".join(item["basis"])
        cells = [f'`{item["id"]}` — {item["title"]}', item["wind"], item["solar"], item["rule"] + " Basis: " + basis + "."]
        rows.append("| " + " | ".join(x.replace("|", " / ").replace("\n", " ") for x in cells) + " |")
    start = "<!-- BEGIN LAYER TABLE -->"
    end = "<!-- END LAYER TABLE -->"
    block = start + "\n" + "\n".join(rows) + "\n" + end
    text = source.read_text(encoding="utf-8")
    if "<!-- LAYER_TABLE -->" in text:
        text = text.replace("<!-- LAYER_TABLE -->", block)
    else:
        text, count = re.subn(re.escape(start) + r"[\s\S]*?" + re.escape(end), lambda _: block, text)
        if count != 1:
            raise ValueError("Expected exactly one generated matrix table")
    source.write_text(text, encoding="utf-8")
    output = ROOT / "outputs/screening/2026-11-25-siting-matrix"
    output.mkdir(parents=True, exist_ok=True)
    markdown = mistune.create_markdown(escape=True, plugins=["table"])
    rendered = markdown(text.replace(start, "").replace(end, ""))
    def local_link(match):
        value = html.unescape(match.group(1))
        parsed = urlsplit(value)
        if parsed.scheme or value.startswith("#"):
            return match.group(0)
        target = (source.parent / unquote(parsed.path)).resolve()
        relative = os.path.relpath(target, output)
        return 'href="' + html.escape(quote(relative, safe="/.") + ("#" + parsed.fragment if parsed.fragment else ""), quote=True) + '"'
    rendered = re.sub(r'href="([^"]+)"', local_link, rendered)
    rendered = rendered.replace("<table>", '<div class="table-wrap"><table>').replace("</table>", "</table></div>")
    page = '''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Ontario wind and solar siting matrix — no scoring</title><style>
body{margin:0;background:#f0f4f7;color:#263e50;font:16px/1.6 system-ui,-apple-system,Segoe UI,sans-serif}main{max-width:1180px;margin:24px auto;padding:28px 36px 48px;background:white;border-top:7px solid #123c5c;border-radius:8px}h1{font-size:30px;line-height:1.2;color:#123c5c}h2{font-size:23px;color:#123c5c;margin-top:34px}a{color:#006b90}p,li{max-width:1100px}li{margin:7px 0}table{width:100%;border-collapse:collapse;font-size:14px;min-width:800px}th{background:#123c5c;color:#fff;text-align:left}td,th{padding:11px 13px;vertical-align:top;border-bottom:1px solid #dbe4ea}tbody tr:nth-child(even){background:#f4f8fa}.table-wrap{overflow-x:auto;margin:18px 0}code{font-size:12px;overflow-wrap:anywhere}.banner{background:#e7f4ee;border-left:4px solid #27836a;padding:13px 18px;font-size:15px}.meta{color:#577082;font-size:13px}@media(max-width:700px){main{margin:0;padding:18px 16px}h1{font-size:26px}table{min-width:760px}}@media print{body{background:white}main{margin:0;padding:10px;border:0;max-width:none}.table-wrap{overflow:visible}table{min-width:0;font-size:9px}td,th{padding:5px}h2{break-after:avoid}tr{break-inside:avoid}}
</style></head><body><main><p class="meta">Public-data methodology · Updated 25 November 2026</p><div class="banner"><strong>Current scope: unranked land siting.</strong> Road-access distance, grid proximity, generation potential and costs do not score or reject land. Actual mapped road crossings remain physical screening conflicts. General siting and procurement restrictions are recorded separately.</div>''' + rendered + '''<p class="meta">Static methodology document: no scripts, API keys or external assets. Current execution, coverage and results are recorded in the linked provincial run.</p></main></body></html>'''
    destination = output / "Ontario Siting Matrix.html"
    destination.write_text(page, encoding="utf-8")
    current_run = ROOT / "data/screening/config/current_siting_run.json"
    write_json(output / "matrix_revision.json", {"version": rules["version"],
        "status": "applied_with_unresolved_evidence" if current_run.exists() else "specification_not_executed",
        "execution_manifest": str(current_run.relative_to(ROOT)) if current_run.exists() else None,
        "matrix_sha256": sha256(source), "rules_sha256": sha256(rules_path), "html_sha256": sha256(destination),
        "layer_count": len(rules["layers"]), "map": check_map_unchanged(),
        "historical_matrix_sha256": sha256(source.parent / "Scored Pilot Matrix 2026-11-25.md")})
    print("Rendered:", destination)


if __name__ == "__main__":
    render()
