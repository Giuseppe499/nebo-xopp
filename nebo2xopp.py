# nebo-xopp: reader for Kobo .nebo notebooks and converter to Xournal++ .xopp.
# Copyright (C) 2026  Giuseppe Scarlato
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

"""Prototype converter from Kobo .nebo notebooks to Xournal++ .xopp files.

Usage: python nebo2xopp.py input.nebo output.xopp

Only the visible parts of strokes are drawn, with moved selections applied.
The Kobo grid template becomes a Xournal++ graph background.
Strokes keep their color and get a constant width; pressure and
calligraphic nibs are not handled (see docs/nebo-format.md).
"""

from __future__ import annotations

import gzip
import sys
from xml.sax.saxutils import quoteattr

from nebo import Notebook, Page, Stroke, read_nebo

PT_PER_MM = 72 / 25.4

# Pen style of strokes without a `.STYLE` pen declaration: the `.smartpen`
# rule of the style.css shipped with every page that has content.
DEFAULT_STYLE = {"-myscript-pen-brush": "FeltPen", "-myscript-pen-width": "0.625", "color": "#000000"}

# Rendered width / -myscript-pen-width, measured on the Kobo PDF export by
# validation/compare_with_pdf.py. Fountain pens depend on whether the
# stroke has force values (highlighters have none).
WIDTH_FACTOR = {
    "FeltPen": 0.8,
    "FountainPen": 0.15,
    "FountainPen/no-force": 0.55,
    "CalligraphicBrush": 0.5,
    "CalligraphicQuill": 0.12,
}

# Pitch of the Kobo "Grid2" template in device pixels. The file stores only
# the template name, and no Kobo export draws it, so the pitch was measured
# on photos of the screen (see docs/nebo-format.md).
GRID2_PITCH_PX = 40


def background_xml(page: Page, dpi: float) -> str:
    """Xournal++ background for the Kobo page template; unknown templates become plain."""
    template = page.meta.get("iink-user-metadata", {}).get("kobo", {}).get("backgroundType")
    if template == "Grid2":
        # Xournal++ reads the graph spacing in pt from the "r1" key.
        pitch_pt = GRID2_PITCH_PX / dpi * 72
        return f'<background type="solid" color="#ffffffff" style="graph" config="r1={pitch_pt:g}"/>'
    return '<background type="solid" color="#ffffffff" style="plain"/>'


def stroke_xml(stroke: Stroke, style: dict[str, str]) -> str:
    color = style.get("color", "#000000").lstrip("#")
    if len(color) == 6:
        color += "ff"
    brush = style.get("-myscript-pen-brush", "FeltPen")
    if brush == "FountainPen" and not any(stroke.force):
        brush = "FountainPen/no-force"
    width_mm = float(style.get("-myscript-pen-width", "1")) * WIDTH_FACTOR.get(brush, 1.0)
    tool = "highlighter" if color[6:] != "ff" else "pen"
    x, y = stroke.x, stroke.y
    if len(x) == 1:
        x, y = x * 2, y * 2
    coords = " ".join(f"{u * PT_PER_MM:.3f} {v * PT_PER_MM:.3f}" for u, v in zip(x, y, strict=True))
    return (
        f"<stroke tool={quoteattr(tool)} color={quoteattr('#' + color)} "
        f'width="{width_mm * PT_PER_MM:.3f}">{coords}</stroke>'
    )


def notebook_to_xopp(nb: Notebook) -> str:
    width_mm, height_mm = nb.page_size_mm()
    dpi = nb.meta["iink-user-metadata"]["kobo"]["dpi"]["x"]
    out = ['<?xml version="1.0" standalone="no"?>', '<xournal creator="nebo2xopp" fileversion="4">']
    for page in nb.pages:
        out.append(f'<page width="{width_mm * PT_PER_MM:.3f}" height="{height_mm * PT_PER_MM:.3f}">')
        out.append(background_xml(page, dpi))
        out.append("<layer>")
        styles = page.ink.stroke_styles()
        for i, piece in page.ink.visible_strokes():
            out.append(stroke_xml(piece, {**DEFAULT_STYLE, **styles.get(i, {})}))
        out.append("</layer>")
        out.append("</page>")
    out.append("</xournal>")
    return "\n".join(out) + "\n"


def main() -> None:
    src, dst = sys.argv[1], sys.argv[2]
    try:
        xml = notebook_to_xopp(read_nebo(src))
    except NotImplementedError as e:
        sys.exit(f"{src}: not supported: {e}")
    with gzip.open(dst, "wt", encoding="utf-8") as f:
        f.write(xml)


if __name__ == "__main__":
    main()
