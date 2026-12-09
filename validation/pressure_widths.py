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

"""Measure local stroke width against force and pen speed on a Kobo PDF export.

Usage:
    uv run --with numpy --with scipy --with pymupdf \
        python validation/pressure_widths.py data/<name>.nebo data/<name>.pdf

Only the first page is measured. The width at each point is the color
coverage integrated along the normal to the stroke. Coverage is the
projection of (255 - pixel) on (255 - stroke color blended with white),
so it works for colored and translucent strokes. Points closer than
EDGE_POINTS to either end are skipped, because the stroke caps widen them.
"""

import sys
from pathlib import Path

import numpy as np
import pymupdf
from scipy.ndimage import map_coordinates

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from nebo import read_nebo  # noqa: E402 - needs the path above

OFFSET_PX = (-1.36, 0.85)  # image offset of the page, fitted by compare_with_pdf.py
COLOR_RESIDUAL = 40.0  # pixels farther than this from the stroke color line are ignored
EDGE_POINTS = 10


def coverage(img: np.ndarray, color: str) -> np.ndarray:
    c = color.lstrip("#")
    rgb = np.array([int(c[j : j + 2], 16) for j in (0, 2, 4)], float)
    alpha = int(c[6:8], 16) / 255 if len(c) == 8 else 1.0
    d = 255 - (alpha * rgb + (1 - alpha) * 255)
    cov = np.clip(((255 - img) @ d) / (d @ d), 0, 1)
    cov[np.linalg.norm((255 - img) - cov[..., None] * d, axis=2) > COLOR_RESIDUAL] = 0
    return cov


def local_widths(cov: np.ndarray, x: np.ndarray, y: np.ndarray, half_px: float) -> np.ndarray:
    tx, ty = np.gradient(x), np.gradient(y)
    n = np.hypot(tx, ty) + 1e-9
    t = np.linspace(-half_px, half_px, int(2 * half_px) + 1)
    step = t[1] - t[0]
    return np.array(
        [
            map_coordinates(cov, [y[k] + t * tx[k] / n[k], x[k] - t * ty[k] / n[k]], order=1).sum() * step
            for k in range(len(x))
        ]
    )


def main() -> None:
    nb = read_nebo(sys.argv[1])
    doc = pymupdf.open(sys.argv[2])
    pix = pymupdf.Pixmap(doc, doc[0].get_images(full=True)[0][0])
    img = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n)[..., :3].astype(float)
    scale = pix.width / nb.page_size_mm()[0]
    ink = nb.pages[0].ink
    styles = ink.stroke_styles()
    print(f"firmware {nb.meta['iink-user-metadata']['kobo'].get('createdApplicationVersion')}")
    for i, st in enumerate(ink.strokes):
        if st is None or len(st.x) <= 2 * EDGE_POINTS + 5:
            continue
        css = styles[i]
        pen_width = float(css["-myscript-pen-width"])
        x = np.array(st.x) * scale + OFFSET_PX[0]
        y = np.array(st.y) * scale + OFFSET_PX[1]
        w = local_widths(coverage(img, css["color"]), x, y, max(1.0, 0.6 * pen_width) * scale) / scale
        force = np.array(st.force) / (255 if st.compressed else 1)
        speed = np.hypot(np.gradient(np.array(st.x)), np.gradient(np.array(st.y)))
        k = slice(EDGE_POINTS, -EDGE_POINTS)
        w, force, speed = w[k], force[k], speed[k]
        print(
            f"stroke {i}: {css['-myscript-pen-brush']} width {pen_width} {css['color']}, "
            f"median speed {np.median(speed):.3f} mm/sample, median width {np.median(w) / pen_width:.3f} pen-width"
        )
        if np.ptp(force) > 0.05:
            bins = np.arange(0.2, 1.05, 0.1)
            idx = np.digitize(force, bins)
            for b in range(1, len(bins)):
                m = idx == b
                if m.sum() >= 5:
                    ratio = np.median(w[m] / (force[m] * pen_width))
                    label = f"F {bins[b - 1]:.1f}-{bins[b]:.1f}"
                    print(f"    {label}: {m.sum():3d} points, width / (F pen-width) = {ratio:.3f}")
        elif np.median(force) > 0:
            print(f"    F = {np.median(force):.3f}: width / (F pen-width) = {np.median(w / (force * pen_width)):.3f}")


if __name__ == "__main__":
    main()
