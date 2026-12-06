"""Pure-Python OOXML (.docx) generator styled for the ENG 4000 Waterfall template."""
from __future__ import annotations

from pathlib import Path
import re
import zipfile
import xml.etree.ElementTree as ET
from PIL import Image

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
WP_NS = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
PIC_NS = "http://schemas.openxmlformats.org/drawingml/2006/picture"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"

EMU_PER_INCH = 914400
TWIPS_PER_INCH = 1440

# Priority-ordered top-level inline tokens so placeholders, URLs, and code spans
# protect underscores/asterisks before bold, italic, and _{sub}/^{sup} parsing.
_TOP_TOKEN_RE = re.compile(
    r"(\[TO BE FILLED BY TEAM:[^\]]+\]"
    r"|https?://\S+?(?=[.,;:)\]]*(?:\s|$))"
    r"|`[^`\n]+`)"
)
_STYLE_TOKEN_RE = re.compile(
    r"(\*\*[^*\n]+?\*\*"
    r"|(?<![\w*])\*(?!\s)[^*\n]+?(?<!\s)\*(?![\w*]))"
)
_SCRIPT_RE = re.compile(r"([_^])\{([^{}\n]+)\}")


def _q(ns: str, tag: str) -> str:
    return f"{{{ns}}}{tag}"


def _sub(
    parent: ET.Element,
    ns: str,
    tag: str,
    attrib: dict[str, str] | None = None,
    text: str | None = None,
) -> ET.Element:
    el = ET.SubElement(parent, _q(ns, tag), attrib or {})
    if text is not None:
        el.text = text
    return el


def _run_props(
    r_el: ET.Element,
    *,
    size_pt: float = 12.0,
    bold: bool = False,
    italic: bool = False,
    underline: bool = False,
    color: str | None = None,
    highlight: str | None = None,
    vert_align: str | None = None,
    font: str = "Times New Roman",
) -> None:
    rp = _sub(r_el, W_NS, "rPr")
    _sub(rp, W_NS, "rFonts", {
        _q(W_NS, "ascii"): font,
        _q(W_NS, "hAnsi"): font,
        _q(W_NS, "cs"): font,
        _q(W_NS, "eastAsia"): font,
    })
    if bold:
        _sub(rp, W_NS, "b")
    if italic:
        _sub(rp, W_NS, "i")
    if underline:
        _sub(rp, W_NS, "u", {_q(W_NS, "val"): "single"})
    if color:
        _sub(rp, W_NS, "color", {_q(W_NS, "val"): color})
    if highlight:
        _sub(rp, W_NS, "highlight", {_q(W_NS, "val"): highlight})
    if vert_align in ("subscript", "superscript"):
        _sub(rp, W_NS, "vertAlign", {_q(W_NS, "val"): vert_align})
    half_pts = str(int(round(size_pt * 2)))
    _sub(rp, W_NS, "sz", {_q(W_NS, "val"): half_pts})
    _sub(rp, W_NS, "szCs", {_q(W_NS, "val"): half_pts})


def _emit_run(
    p_el: ET.Element,
    text: str,
    *,
    size_pt: float = 12.0,
    bold: bool = False,
    italic: bool = False,
    underline: bool = False,
    color: str | None = None,
    highlight: str | None = None,
    vert_align: str | None = None,
    font: str = "Times New Roman",
) -> None:
    if not text:
        return
    r = _sub(p_el, W_NS, "r")
    _run_props(
        r,
        size_pt=size_pt,
        bold=bold,
        italic=italic,
        underline=underline,
        color=color,
        highlight=highlight,
        vert_align=vert_align,
        font=font,
    )
    t = _sub(r, W_NS, "t", text=text)
    t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")


def _emit_script_runs(
    p_el: ET.Element,
    text: str,
    *,
    size_pt: float,
    bold: bool,
    italic: bool,
    color: str | None,
    font: str,
) -> None:
    """Emit runs while converting explicit `_{sub}` and `^{sup}` to OOXML vertAlign."""
    pos = 0
    for m in _SCRIPT_RE.finditer(text):
        if m.start() > pos:
            _emit_run(
                p_el,
                text[pos:m.start()],
                size_pt=size_pt,
                bold=bold,
                italic=italic,
                color=color,
                font=font,
            )
        marker, content = m.group(1), m.group(2)
        valign = "subscript" if marker == "_" else "superscript"
        _emit_run(
            p_el,
            content,
            size_pt=size_pt,
            bold=bold,
            italic=italic,
            color=color,
            vert_align=valign,
            font=font,
        )
        pos = m.end()
    if pos < len(text):
        _emit_run(
            p_el,
            text[pos:],
            size_pt=size_pt,
            bold=bold,
            italic=italic,
            color=color,
            font=font,
        )


def _add_formatted_runs(
    p_el: ET.Element,
    text: str,
    *,
    size_pt: float = 12.0,
    bold: bool = False,
    italic: bool = False,
    color: str | None = None,
    font: str = "Times New Roman",
) -> None:
    """Parse placeholders, URLs, code spans, **bold**, *italic*, and _{sub}/^{sup}."""
    for part in _TOP_TOKEN_RE.split(text):
        if not part:
            continue
        if part.startswith("[TO BE FILLED BY TEAM:") and part.endswith("]"):
            _emit_run(
                p_el,
                part,
                size_pt=size_pt,
                bold=True,
                color="991b1b",
                highlight="yellow",
                font=font,
            )
            continue
        if part.startswith("http://") or part.startswith("https://"):
            _emit_run(
                p_el,
                part,
                size_pt=size_pt,
                bold=bold,
                italic=italic,
                color=color,
                font=font,
            )
            continue
        if len(part) >= 2 and part.startswith("`") and part.endswith("`"):
            _emit_run(
                p_el,
                part[1:-1],
                size_pt=max(7.5, size_pt - 1.0),
                bold=bold,
                italic=False,
                color="1e3a5f",
                font="Consolas",
            )
            continue

        for sp in _STYLE_TOKEN_RE.split(part):
            if not sp:
                continue
            if len(sp) > 4 and sp.startswith("**") and sp.endswith("**"):
                _emit_script_runs(
                    p_el,
                    sp[2:-2],
                    size_pt=size_pt,
                    bold=True,
                    italic=italic,
                    color=color,
                    font=font,
                )
            elif len(sp) > 2 and sp.startswith("*") and sp.endswith("*"):
                _emit_script_runs(
                    p_el,
                    sp[1:-1],
                    size_pt=size_pt,
                    bold=bold,
                    italic=True,
                    color=color,
                    font=font,
                )
            else:
                _emit_script_runs(
                    p_el,
                    sp,
                    size_pt=size_pt,
                    bold=bold,
                    italic=italic,
                    color=color,
                    font=font,
                )


def _set_cell_borders(
    borders_el: ET.Element,
    specs: dict[str, tuple[str, str, str]],
) -> None:
    for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
        if side not in specs:
            continue
        val, sz, color = specs[side]
        attrs = {_q(W_NS, "val"): val}
        if val != "none":
            attrs[_q(W_NS, "sz")] = sz
            attrs[_q(W_NS, "color")] = color
        _sub(borders_el, W_NS, side, attrs)


class DocxDocument:
    """Fluent OOXML Word builder enforcing ENG 4000 formatting defaults."""

    def __init__(self, header_text: str = "ENG 4000 Group 17 — Ontario Renewable Energy Zones Feasibility Tool") -> None:
        self.header_text = header_text
        self._body_elems: list[ET.Element] = []
        self._media: list[tuple[str, str, bytes]] = []
        self._next_docpr_id = 1
        self._next_img_idx = 1

    def _p(
        self,
        *,
        align: str | None = None,
        before_pt: float = 0.0,
        after_pt: float = 6.0,
        line_mult: float = 1.0,
        keep_next: bool = False,
        left_indent_in: float = 0.0,
        hanging_in: float = 0.0,
        border_bottom: str | None = None,
        border_bottom_sz: str = "10",
        shade_fill: str | None = None,
        page_break_before: bool = False,
    ) -> ET.Element:
        p = ET.Element(_q(W_NS, "p"))
        ppr = _sub(p, W_NS, "pPr")
        if keep_next:
            _sub(ppr, W_NS, "keepNext")
        if page_break_before:
            _sub(ppr, W_NS, "pageBreakBefore")
        if border_bottom:
            pbdr = _sub(ppr, W_NS, "pBdr")
            _sub(pbdr, W_NS, "bottom", {
                _q(W_NS, "val"): "single",
                _q(W_NS, "sz"): border_bottom_sz,
                _q(W_NS, "space"): "4",
                _q(W_NS, "color"): border_bottom,
            })
        if shade_fill:
            _sub(ppr, W_NS, "shd", {_q(W_NS, "val"): "clear", _q(W_NS, "fill"): shade_fill})
        _sub(ppr, W_NS, "spacing", {
            _q(W_NS, "before"): str(int(round(before_pt * 20))),
            _q(W_NS, "after"): str(int(round(after_pt * 20))),
            _q(W_NS, "line"): str(int(round(line_mult * 240))),
            _q(W_NS, "lineRule"): "auto",
        })
        if left_indent_in or hanging_in:
            attrs = {_q(W_NS, "left"): str(int(round(left_indent_in * TWIPS_PER_INCH)))}
            if hanging_in:
                attrs[_q(W_NS, "hanging")] = str(int(round(hanging_in * TWIPS_PER_INCH)))
            _sub(ppr, W_NS, "ind", attrs)
        if align:
            _sub(ppr, W_NS, "jc", {_q(W_NS, "val"): align})
        self._body_elems.append(p)
        return p

    def _spacer(self, after_pt: float = 4.0) -> None:
        p = self._p(before_pt=0.0, after_pt=after_pt, line_mult=0.5)
        ppr = p.find(_q(W_NS, "pPr"))
        rp = _sub(ppr, W_NS, "rPr")
        _sub(rp, W_NS, "sz", {_q(W_NS, "val"): "8"})
        _sub(rp, W_NS, "szCs", {_q(W_NS, "val"): "8"})

    def add_heading(self, text: str, level: int = 1, *, page_break: bool = False) -> None:
        sizes = {1: 14.0, 2: 12.5, 3: 12.0}
        colors = {1: "0f294f", 2: "163a70", 3: "1e293b"}
        before = {1: 14.0, 2: 10.0, 3: 7.0}
        after = {1: 6.0, 2: 4.0, 3: 3.0}
        p = self._p(
            before_pt=before.get(level, 6.0),
            after_pt=after.get(level, 4.0),
            keep_next=True,
            border_bottom="163a70" if level == 1 else None,
            border_bottom_sz="10",
            page_break_before=page_break,
        )
        ppr = p.find(_q(W_NS, "pPr"))
        _sub(ppr, W_NS, "outlineLvl", {_q(W_NS, "val"): str(level - 1)})
        _add_formatted_runs(
            p, text,
            size_pt=sizes.get(level, 12.0),
            bold=True,
            italic=False,
            color=colors.get(level, "0f294f"),
        )

    def add_divider(self, color: str = "163a70", after_pt: float = 12.0) -> None:
        p = self._p(before_pt=2.0, after_pt=after_pt, line_mult=0.5, border_bottom=color, border_bottom_sz="12")
        ppr = p.find(_q(W_NS, "pPr"))
        rp = _sub(ppr, W_NS, "rPr")
        _sub(rp, W_NS, "sz", {_q(W_NS, "val"): "8"})
        _sub(rp, W_NS, "szCs", {_q(W_NS, "val"): "8"})

    def add_paragraph(
        self,
        text: str,
        *,
        align: str | None = None,
        bold: bool = False,
        italic: bool = False,
        size_pt: float = 12.0,
        color: str | None = None,
        before_pt: float = 0.0,
        after_pt: float = 6.0,
        keep_next: bool = False,
        shade_fill: str | None = None,
        left_indent_in: float = 0.0,
        hanging_in: float = 0.0,
    ) -> None:
        p = self._p(
            align=align,
            before_pt=before_pt,
            after_pt=after_pt,
            keep_next=keep_next,
            shade_fill=shade_fill,
            left_indent_in=left_indent_in,
            hanging_in=hanging_in,
        )
        _add_formatted_runs(p, text, size_pt=size_pt, bold=bold, italic=italic, color=color)

    def add_bullet(self, text: str, *, level: int = 0, after_pt: float = 4.0) -> None:
        indent = 0.35 + level * 0.25
        p = self._p(left_indent_in=indent, hanging_in=0.18, after_pt=after_pt)
        bullet = "•  " if level == 0 else "◦  "
        _emit_run(p, bullet, size_pt=12.0, bold=True, color="163a70")
        _add_formatted_runs(p, text, size_pt=12.0, color="1e293b")

    def add_numbered_step(self, step_num: int | str, text: str, *, after_pt: float = 4.5) -> None:
        p = self._p(left_indent_in=0.38, hanging_in=0.22, after_pt=after_pt)
        _emit_run(p, f"{step_num}. ", size_pt=12.0, bold=True, color="163a70")
        _add_formatted_runs(p, text, size_pt=12.0, color="1e293b")

    def add_equation(self, eq_text: str, eq_num: str) -> None:
        col_twips = [8424, 936]  # 5.85 in equation + 0.65 in number = 6.50 in
        tbl = ET.Element(_q(W_NS, "tbl"))
        tbl_pr = _sub(tbl, W_NS, "tblPr")
        _sub(tbl_pr, W_NS, "tblW", {_q(W_NS, "w"): str(sum(col_twips)), _q(W_NS, "type"): "dxa"})
        _sub(tbl_pr, W_NS, "tblLayout", {_q(W_NS, "type"): "fixed"})
        borders = _sub(tbl_pr, W_NS, "tblBorders")
        _set_cell_borders(borders, {
            "top": ("single", "4", "cbd5e1"),
            "bottom": ("single", "4", "cbd5e1"),
            "left": ("none", "0", "auto"),
            "right": ("none", "0", "auto"),
            "insideH": ("none", "0", "auto"),
            "insideV": ("none", "0", "auto"),
        })
        cell_mar = _sub(tbl_pr, W_NS, "tblCellMar")
        for mname, val in (("top", "80"), ("bottom", "80"), ("left", "100"), ("right", "100")):
            _sub(cell_mar, W_NS, mname, {_q(W_NS, "w"): val, _q(W_NS, "type"): "dxa"})
        grid = _sub(tbl, W_NS, "tblGrid")
        for w in col_twips:
            _sub(grid, W_NS, "gridCol", {_q(W_NS, "w"): str(w)})

        tr = _sub(tbl, W_NS, "tr")
        tr_pr = _sub(tr, W_NS, "trPr")
        _sub(tr_pr, W_NS, "cantSplit")

        for idx, (cw, jc, txt, sz, is_b, col) in enumerate((
            (col_twips[0], "center", eq_text, 11.5, False, "0f294f"),
            (col_twips[1], "right", f"({eq_num})", 10.5, True, "475569"),
        )):
            tc = _sub(tr, W_NS, "tc")
            tc_pr = _sub(tc, W_NS, "tcPr")
            _sub(tc_pr, W_NS, "tcW", {_q(W_NS, "w"): str(cw), _q(W_NS, "type"): "dxa"})
            _sub(tc_pr, W_NS, "shd", {_q(W_NS, "val"): "clear", _q(W_NS, "fill"): "f8fafc"})
            _sub(tc_pr, W_NS, "vAlign", {_q(W_NS, "val"): "center"})
            p = _sub(tc, W_NS, "p")
            ppr = _sub(p, W_NS, "pPr")
            _sub(ppr, W_NS, "spacing", {_q(W_NS, "before"): "0", _q(W_NS, "after"): "0", _q(W_NS, "line"): "240", _q(W_NS, "lineRule"): "auto"})
            _sub(ppr, W_NS, "jc", {_q(W_NS, "val"): jc})
            _add_formatted_runs(p, txt, size_pt=sz, bold=is_b, color=col)

        self._body_elems.append(tbl)
        self._spacer(after_pt=4.0)

    def add_callout(self, title: str, text: str, *, fill: str = "f1f5f9", accent: str = "163a70") -> None:
        tbl = ET.Element(_q(W_NS, "tbl"))
        tbl_pr = _sub(tbl, W_NS, "tblPr")
        _sub(tbl_pr, W_NS, "tblW", {_q(W_NS, "w"): "9360", _q(W_NS, "type"): "dxa"})
        _sub(tbl_pr, W_NS, "tblLayout", {_q(W_NS, "type"): "fixed"})
        borders = _sub(tbl_pr, W_NS, "tblBorders")
        _set_cell_borders(borders, {
            "top": ("single", "4", "e2e8f0"),
            "bottom": ("single", "4", "e2e8f0"),
            "right": ("single", "4", "e2e8f0"),
            "left": ("single", "24", accent),
        })
        cell_mar = _sub(tbl_pr, W_NS, "tblCellMar")
        for mname, val in (("top", "100"), ("bottom", "100"), ("left", "160"), ("right", "140")):
            _sub(cell_mar, W_NS, mname, {_q(W_NS, "w"): val, _q(W_NS, "type"): "dxa"})
        grid = _sub(tbl, W_NS, "tblGrid")
        _sub(grid, W_NS, "gridCol", {_q(W_NS, "w"): "9360"})

        tr = _sub(tbl, W_NS, "tr")
        tr_pr = _sub(tr, W_NS, "trPr")
        _sub(tr_pr, W_NS, "cantSplit")
        tc = _sub(tr, W_NS, "tc")
        tc_pr = _sub(tc, W_NS, "tcPr")
        _sub(tc_pr, W_NS, "tcW", {_q(W_NS, "w"): "9360", _q(W_NS, "type"): "dxa"})
        _sub(tc_pr, W_NS, "shd", {_q(W_NS, "val"): "clear", _q(W_NS, "fill"): fill})
        _sub(tc_pr, W_NS, "vAlign", {_q(W_NS, "val"): "center"})

        p = _sub(tc, W_NS, "p")
        ppr = _sub(p, W_NS, "pPr")
        _sub(ppr, W_NS, "spacing", {_q(W_NS, "before"): "0", _q(W_NS, "after"): "0", _q(W_NS, "line"): "240", _q(W_NS, "lineRule"): "auto"})
        _add_formatted_runs(p, f"**{title}:** {text}", size_pt=11.0, color="1e293b")

        self._body_elems.append(tbl)
        self._spacer(after_pt=4.0)

    def add_kpi_strip(self, items: list[tuple[str, str, str]]) -> None:
        """Render a clean 4-card KPI summary strip."""
        n = len(items)
        base_w = 9360 // n
        col_twips = [base_w] * (n - 1) + [9360 - base_w * (n - 1)]

        tbl = ET.Element(_q(W_NS, "tbl"))
        tbl_pr = _sub(tbl, W_NS, "tblPr")
        _sub(tbl_pr, W_NS, "tblW", {_q(W_NS, "w"): "9360", _q(W_NS, "type"): "dxa"})
        _sub(tbl_pr, W_NS, "tblLayout", {_q(W_NS, "type"): "fixed"})
        borders = _sub(tbl_pr, W_NS, "tblBorders")
        _set_cell_borders(borders, {
            "top": ("single", "18", "163a70"),
            "bottom": ("single", "6", "cbd5e1"),
            "left": ("single", "4", "cbd5e1"),
            "right": ("single", "4", "cbd5e1"),
            "insideV": ("single", "6", "cbd5e1"),
        })
        cell_mar = _sub(tbl_pr, W_NS, "tblCellMar")
        for mname, val in (("top", "100"), ("bottom", "100"), ("left", "100"), ("right", "100")):
            _sub(cell_mar, W_NS, mname, {_q(W_NS, "w"): val, _q(W_NS, "type"): "dxa"})
        grid = _sub(tbl, W_NS, "tblGrid")
        for cw in col_twips:
            _sub(grid, W_NS, "gridCol", {_q(W_NS, "w"): str(cw)})

        tr = _sub(tbl, W_NS, "tr")
        tr_pr = _sub(tr, W_NS, "trPr")
        _sub(tr_pr, W_NS, "cantSplit")
        for idx, (metric, label, subtext) in enumerate(items):
            tc = _sub(tr, W_NS, "tc")
            tc_pr = _sub(tc, W_NS, "tcPr")
            _sub(tc_pr, W_NS, "tcW", {_q(W_NS, "w"): str(col_twips[idx]), _q(W_NS, "type"): "dxa"})
            _sub(tc_pr, W_NS, "shd", {_q(W_NS, "val"): "clear", _q(W_NS, "fill"): "f4f7fb"})
            _sub(tc_pr, W_NS, "vAlign", {_q(W_NS, "val"): "center"})

            for line, sz, bld, ital, col, aft in (
                (metric, 13.0, True, False, "0f294f", "24"),
                (label, 9.5, True, False, "163a70", "20"),
                (subtext, 8.5, False, True, "475569", "0"),
            ):
                p = _sub(tc, W_NS, "p")
                ppr = _sub(p, W_NS, "pPr")
                _sub(ppr, W_NS, "jc", {_q(W_NS, "val"): "center"})
                _sub(ppr, W_NS, "spacing", {_q(W_NS, "before"): "0", _q(W_NS, "after"): aft, _q(W_NS, "line"): "240", _q(W_NS, "lineRule"): "auto"})
                _add_formatted_runs(p, line, size_pt=sz, bold=bld, italic=ital, color=col)

        self._body_elems.append(tbl)
        self._spacer(after_pt=6.0)

    def add_page_break(self) -> None:
        p = ET.Element(_q(W_NS, "p"))
        r = _sub(p, W_NS, "r")
        _sub(r, W_NS, "br", {_q(W_NS, "type"): "page"})
        self._body_elems.append(p)

    def add_section_break_to_main(self) -> None:
        """Close front-matter section (lowerRoman) and start main body at page 1 (decimal)."""
        p = ET.Element(_q(W_NS, "p"))
        ppr = _sub(p, W_NS, "pPr")
        sect = _sub(ppr, W_NS, "sectPr")
        _sub(sect, W_NS, "footerReference", {_q(W_NS, "type"): "default", _q(R_NS, "id"): "rIdFooterFront"})
        _sub(sect, W_NS, "type", {_q(W_NS, "val"): "nextPage"})
        _sub(sect, W_NS, "pgSz", {_q(W_NS, "w"): "12240", _q(W_NS, "h"): "15840"})
        _sub(sect, W_NS, "pgMar", {
            _q(W_NS, "top"): "1440", _q(W_NS, "right"): "1440",
            _q(W_NS, "bottom"): "1440", _q(W_NS, "left"): "1440",
            _q(W_NS, "header"): "720", _q(W_NS, "footer"): "720",
        })
        _sub(sect, W_NS, "titlePg")
        _sub(sect, W_NS, "pgNumType", {_q(W_NS, "fmt"): "lowerRoman", _q(W_NS, "start"): "1"})
        self._body_elems.append(p)

    def add_figure(self, image_path: Path, caption: str, *, max_width_in: float = 6.2) -> None:
        img_bytes = Path(image_path).read_bytes()
        with Image.open(image_path) as im:
            w_px, h_px = im.size
        aspect = h_px / max(1, w_px)
        w_in = max_width_in
        h_in = w_in * aspect
        if h_in > 7.2:
            h_in = 7.2
            w_in = h_in / max(0.01, aspect)
        cx = int(round(w_in * EMU_PER_INCH))
        cy = int(round(h_in * EMU_PER_INCH))

        rid = f"rIdImg{self._next_img_idx}"
        media_name = f"media/image{self._next_img_idx}.png"
        docpr_id = self._next_docpr_id
        self._next_img_idx += 1
        self._next_docpr_id += 1
        self._media.append((rid, media_name, img_bytes))

        p = self._p(align="center", before_pt=6.0, after_pt=3.0, keep_next=True)
        r = _sub(p, W_NS, "r")
        drawing = _sub(r, W_NS, "drawing")
        inline = _sub(drawing, WP_NS, "inline", {"distT": "0", "distB": "0", "distL": "0", "distR": "0"})
        _sub(inline, WP_NS, "extent", {"cx": str(cx), "cy": str(cy)})
        _sub(inline, WP_NS, "effectExtent", {"l": "0", "t": "0", "r": "0", "b": "0"})
        _sub(inline, WP_NS, "docPr", {"id": str(docpr_id), "name": f"Picture {docpr_id}"})
        c_nv_gf = _sub(inline, WP_NS, "cNvGraphicFramePr")
        _sub(c_nv_gf, A_NS, "graphicFrameLocks", {"noChangeAspect": "1"})
        graphic = _sub(inline, A_NS, "graphic")
        gdata = _sub(graphic, A_NS, "graphicData", {"uri": PIC_NS})
        pic = _sub(gdata, PIC_NS, "pic")
        nvpic = _sub(pic, PIC_NS, "nvPicPr")
        _sub(nvpic, PIC_NS, "cNvPr", {"id": str(docpr_id), "name": f"image{docpr_id}.png"})
        _sub(nvpic, PIC_NS, "cNvPicPr")
        blip_fill = _sub(pic, PIC_NS, "blipFill")
        _sub(blip_fill, A_NS, "blip", {_q(R_NS, "embed"): rid})
        stretch = _sub(blip_fill, A_NS, "stretch")
        _sub(stretch, A_NS, "fillRect")
        sp_pr = _sub(pic, PIC_NS, "spPr")
        xfrm = _sub(sp_pr, A_NS, "xfrm")
        _sub(xfrm, A_NS, "off", {"x": "0", "y": "0"})
        _sub(xfrm, A_NS, "ext", {"cx": str(cx), "cy": str(cy)})
        prst = _sub(sp_pr, A_NS, "prstGeom", {"prst": "rect"})
        _sub(prst, A_NS, "avLst")

        self.add_paragraph(caption, align="center", italic=True, size_pt=10.5, color="334155", after_pt=6.0)

    def add_table(
        self,
        headers: list[str] | None,
        rows: list[list[str]],
        *,
        col_widths_in: list[float] | None = None,
        caption: str | None = None,
        style: str = "navy",
        font_pt: float = 9.5,
        right_align_cols: set[int] | None = None,
        center_align_cols: set[int] | None = None,
        header_row_count: int = 1,
        compact: bool = False,
        bold_last_row: bool = False,
    ) -> None:
        if caption:
            self.add_paragraph(caption, bold=True, size_pt=11.0, color="0f294f", before_pt=6.0, after_pt=3.0, keep_next=True)

        n_cols = len(headers) if headers else len(rows[0])
        if col_widths_in is None:
            col_widths_in = [6.5 / n_cols] * n_cols
        col_twips = [int(round(w * TWIPS_PER_INCH)) for w in col_widths_in]
        right_cols = right_align_cols or set()
        center_cols = center_align_cols or set()

        palette = {
            "navy": {"hdr_bg": "163a70", "hdr_fg": "ffffff", "alt_bg": "f4f7fb"},
            "green": {"hdr_bg": "92d050", "hdr_fg": "000000", "alt_bg": "ffffff"},
            "plain": {"hdr_bg": "e2e8f0", "hdr_fg": "0f172a", "alt_bg": "ffffff"},
        }[style]

        tbl = ET.Element(_q(W_NS, "tbl"))
        tbl_pr = _sub(tbl, W_NS, "tblPr")
        _sub(tbl_pr, W_NS, "tblW", {_q(W_NS, "w"): str(sum(col_twips)), _q(W_NS, "type"): "dxa"})
        _sub(tbl_pr, W_NS, "tblLayout", {_q(W_NS, "type"): "fixed"})
        borders = _sub(tbl_pr, W_NS, "tblBorders")
        if style == "navy":
            _set_cell_borders(borders, {
                "top": ("single", "8", "163a70"),
                "bottom": ("single", "8", "163a70"),
                "left": ("none", "0", "auto"),
                "right": ("none", "0", "auto"),
                "insideH": ("single", "4", "cbd5e1"),
                "insideV": ("single", "4", "e2e8f0"),
            })
        else:
            _set_cell_borders(borders, {
                side: ("single", "6", "000000")
                for side in ("top", "left", "bottom", "right", "insideH", "insideV")
            })

        cell_mar = _sub(tbl_pr, W_NS, "tblCellMar")
        mar_v = "75" if compact else "90"
        mar_h = "100" if compact else "110"
        for mname, val in (("top", mar_v), ("bottom", mar_v), ("left", mar_h), ("right", mar_h)):
            _sub(cell_mar, W_NS, mname, {_q(W_NS, "w"): val, _q(W_NS, "type"): "dxa"})

        grid = _sub(tbl, W_NS, "tblGrid")
        for w in col_twips:
            _sub(grid, W_NS, "gridCol", {_q(W_NS, "w"): str(w)})

        all_rows = ([headers] if headers else []) + rows
        hdr_rows = header_row_count if headers else 0
        last_idx = len(all_rows) - 1

        for r_idx, row in enumerate(all_rows):
            is_hdr = r_idx < hdr_rows
            is_bold_row = bold_last_row and (r_idx == last_idx) and not is_hdr
            tr = _sub(tbl, W_NS, "tr")
            tr_pr = _sub(tr, W_NS, "trPr")
            _sub(tr_pr, W_NS, "cantSplit")
            if is_hdr:
                _sub(tr_pr, W_NS, "tblHeader")

            if is_hdr:
                bg = palette["hdr_bg"]
                fg = palette["hdr_fg"]
            elif is_bold_row:
                bg = "e8eef7"
                fg = "0f294f"
            else:
                bg = palette["alt_bg"] if (r_idx - hdr_rows) % 2 == 1 else "ffffff"
                fg = "1e293b"

            cells_to_render = (
                row
                if (len(row) == 1 and n_cols > 1 and not is_hdr)
                else [str(row[i]) if i < len(row) else "" for i in range(n_cols)]
            )
            span_full = len(cells_to_render) == 1 and n_cols > 1
            for c_idx, val in enumerate(cells_to_render):
                val = str(val)
                tc = _sub(tr, W_NS, "tc")
                tc_pr = _sub(tc, W_NS, "tcPr")
                cell_w = sum(col_twips) if span_full else col_twips[c_idx]
                _sub(tc_pr, W_NS, "tcW", {_q(W_NS, "w"): str(cell_w), _q(W_NS, "type"): "dxa"})
                if span_full:
                    _sub(tc_pr, W_NS, "gridSpan", {_q(W_NS, "val"): str(n_cols)})
                _sub(tc_pr, W_NS, "shd", {_q(W_NS, "val"): "clear", _q(W_NS, "fill"): bg})
                _sub(tc_pr, W_NS, "vAlign", {_q(W_NS, "val"): "center"})

                lines = val.split("\n")
                for l_idx, line in enumerate(lines):
                    p = _sub(tc, W_NS, "p")
                    ppr = _sub(p, W_NS, "pPr")
                    aft_twips = "0" if l_idx == len(lines) - 1 else ("18" if compact else "24")
                    _sub(ppr, W_NS, "spacing", {
                        _q(W_NS, "before"): "0",
                        _q(W_NS, "after"): aft_twips,
                        _q(W_NS, "line"): "260",
                        _q(W_NS, "lineRule"): "auto",
                    })
                    if not span_full:
                        if c_idx in center_cols:
                            _sub(ppr, W_NS, "jc", {_q(W_NS, "val"): "center"})
                        elif c_idx in right_cols and not is_hdr:
                            _sub(ppr, W_NS, "jc", {_q(W_NS, "val"): "right"})
                    _add_formatted_runs(p, line, size_pt=font_pt, bold=(is_hdr or is_bold_row), color=fg)

        self._body_elems.append(tbl)
        self._spacer(after_pt=4.0)

    def _build_header_footer_xml(self, *, is_footer: bool, text_prefix: str = "") -> bytes:
        root_tag = "ftr" if is_footer else "hdr"
        root = ET.Element(_q(W_NS, root_tag))
        p = _sub(root, W_NS, "p")
        ppr = _sub(p, W_NS, "pPr")
        _sub(ppr, W_NS, "jc", {_q(W_NS, "val"): "center" if is_footer else "right"})
        pbdr = _sub(ppr, W_NS, "pBdr")
        _sub(pbdr, W_NS, "top" if is_footer else "bottom", {
            _q(W_NS, "val"): "single",
            _q(W_NS, "sz"): "4",
            _q(W_NS, "space"): "4",
            _q(W_NS, "color"): "cbd5e1",
        })
        _sub(ppr, W_NS, "spacing", {_q(W_NS, "before"): "0", _q(W_NS, "after"): "0", _q(W_NS, "line"): "240"})
        if is_footer:
            r = _sub(p, W_NS, "r")
            _run_props(r, size_pt=10.0, color="475569")
            _sub(r, W_NS, "fldChar", {_q(W_NS, "fldCharType"): "begin"})
            r2 = _sub(p, W_NS, "r")
            _run_props(r2, size_pt=10.0, color="475569")
            instr = _sub(r2, W_NS, "instrText", text=" PAGE ")
            instr.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
            r3 = _sub(p, W_NS, "r")
            _run_props(r3, size_pt=10.0, color="475569")
            _sub(r3, W_NS, "fldChar", {_q(W_NS, "fldCharType"): "separate"})
            r4 = _sub(p, W_NS, "r")
            _run_props(r4, size_pt=10.0, color="475569")
            _sub(r4, W_NS, "t", text="1")
            r5 = _sub(p, W_NS, "r")
            _run_props(r5, size_pt=10.0, color="475569")
            _sub(r5, W_NS, "fldChar", {_q(W_NS, "fldCharType"): "end"})
        else:
            r = _sub(p, W_NS, "r")
            _run_props(r, size_pt=9.5, italic=True, color="64748b")
            _sub(r, W_NS, "t", text=text_prefix)
        return ET.tostring(root, encoding="utf-8", xml_declaration=True)

    def _build_styles_xml(self) -> bytes:
        styles = ET.Element(_q(W_NS, "styles"))
        doc_def = _sub(styles, W_NS, "docDefaults")
        rdef = _sub(_sub(doc_def, W_NS, "rPrDefault"), W_NS, "rPr")
        _sub(rdef, W_NS, "rFonts", {
            _q(W_NS, "ascii"): "Times New Roman",
            _q(W_NS, "hAnsi"): "Times New Roman",
            _q(W_NS, "cs"): "Times New Roman",
            _q(W_NS, "eastAsia"): "Times New Roman",
        })
        _sub(rdef, W_NS, "sz", {_q(W_NS, "val"): "24"})
        _sub(rdef, W_NS, "szCs", {_q(W_NS, "val"): "24"})
        pdef = _sub(_sub(doc_def, W_NS, "pPrDefault"), W_NS, "pPr")
        _sub(pdef, W_NS, "spacing", {_q(W_NS, "after"): "120", _q(W_NS, "line"): "240", _q(W_NS, "lineRule"): "auto"})

        normal = _sub(styles, W_NS, "style", {_q(W_NS, "type"): "paragraph", _q(W_NS, "default"): "1", _q(W_NS, "styleId"): "Normal"})
        _sub(normal, W_NS, "name", {_q(W_NS, "val"): "Normal"})
        _sub(normal, W_NS, "qFormat")
        return ET.tostring(styles, encoding="utf-8", xml_declaration=True)

    def _build_settings_xml(self) -> bytes:
        settings = ET.Element(_q(W_NS, "settings"))
        _sub(settings, W_NS, "defaultTabStop", {_q(W_NS, "val"): "720"})
        return ET.tostring(settings, encoding="utf-8", xml_declaration=True)

    def _build_document_xml(self) -> bytes:
        doc = ET.Element(_q(W_NS, "document"))
        body = _sub(doc, W_NS, "body")
        for elem in self._body_elems:
            body.append(elem)

        sect = _sub(body, W_NS, "sectPr")
        _sub(sect, W_NS, "headerReference", {_q(W_NS, "type"): "default", _q(R_NS, "id"): "rIdHeaderMain"})
        _sub(sect, W_NS, "footerReference", {_q(W_NS, "type"): "default", _q(R_NS, "id"): "rIdFooterMain"})
        _sub(sect, W_NS, "pgSz", {_q(W_NS, "w"): "12240", _q(W_NS, "h"): "15840"})
        _sub(sect, W_NS, "pgMar", {
            _q(W_NS, "top"): "1440", _q(W_NS, "right"): "1440",
            _q(W_NS, "bottom"): "1440", _q(W_NS, "left"): "1440",
            _q(W_NS, "header"): "720", _q(W_NS, "footer"): "720",
        })
        _sub(sect, W_NS, "pgNumType", {_q(W_NS, "fmt"): "decimal", _q(W_NS, "start"): "1"})
        return ET.tostring(doc, encoding="utf-8", xml_declaration=True)

    def save(self, out_path: Path) -> Path:
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)

        for prefix, uri in (
            ("w", W_NS), ("r", R_NS), ("wp", WP_NS),
            ("a", A_NS), ("pic", PIC_NS),
        ):
            ET.register_namespace(prefix, uri)

        ct = ET.Element(_q(CT_NS, "Types"))
        _sub(ct, CT_NS, "Default", {"Extension": "rels", "ContentType": "application/vnd.openxmlformats-package.relationships+xml"})
        _sub(ct, CT_NS, "Default", {"Extension": "xml", "ContentType": "application/xml"})
        _sub(ct, CT_NS, "Default", {"Extension": "png", "ContentType": "image/png"})
        overrides = [
            ("/word/document.xml", "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"),
            ("/word/styles.xml", "application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"),
            ("/word/settings.xml", "application/vnd.openxmlformats-officedocument.wordprocessingml.settings+xml"),
            ("/word/header_main.xml", "application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"),
            ("/word/footer_front.xml", "application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml"),
            ("/word/footer_main.xml", "application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml"),
        ]
        for part, ctype in overrides:
            _sub(ct, CT_NS, "Override", {"PartName": part, "ContentType": ctype})

        pkg_rels = ET.Element(_q(REL_NS, "Relationships"))
        _sub(pkg_rels, REL_NS, "Relationship", {
            "Id": "rId1",
            "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument",
            "Target": "word/document.xml",
        })

        doc_rels = ET.Element(_q(REL_NS, "Relationships"))
        static_rels = [
            ("rIdStyles", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles", "styles.xml"),
            ("rIdSettings", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/settings", "settings.xml"),
            ("rIdHeaderMain", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/header", "header_main.xml"),
            ("rIdFooterFront", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer", "footer_front.xml"),
            ("rIdFooterMain", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer", "footer_main.xml"),
        ]
        for rid, rtype, target in static_rels:
            _sub(doc_rels, REL_NS, "Relationship", {"Id": rid, "Type": rtype, "Target": target})
        for rid, media_name, _ in self._media:
            _sub(doc_rels, REL_NS, "Relationship", {
                "Id": rid,
                "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image",
                "Target": media_name,
            })

        with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("[Content_Types].xml", ET.tostring(ct, encoding="utf-8", xml_declaration=True))
            zf.writestr("_rels/.rels", ET.tostring(pkg_rels, encoding="utf-8", xml_declaration=True))
            zf.writestr("word/_rels/document.xml.rels", ET.tostring(doc_rels, encoding="utf-8", xml_declaration=True))
            zf.writestr("word/styles.xml", self._build_styles_xml())
            zf.writestr("word/settings.xml", self._build_settings_xml())
            zf.writestr("word/header_main.xml", self._build_header_footer_xml(is_footer=False, text_prefix=self.header_text))
            zf.writestr("word/footer_front.xml", self._build_header_footer_xml(is_footer=True))
            zf.writestr("word/footer_main.xml", self._build_header_footer_xml(is_footer=True))
            zf.writestr("word/document.xml", self._build_document_xml())
            for _, media_name, img_bytes in self._media:
                zf.writestr(f"word/{media_name}", img_bytes)

        return out_path
