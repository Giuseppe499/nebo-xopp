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

"""Check decoded strokes against the raster PDF that the Kobo exports.

Usage:
    uv run --with numpy --with scipy --with pillow --with pymupdf \
        python validation/compare_with_pdf.py data/test_kobo.nebo data/test_kobo.pdf

The Kobo PDF embeds each page as a 300 dpi JPEG. The script
1. fits the map mm -> image pixels (scale s, offsets) together with a
   global factor k on the stroke deltas, using thin strokes only, by
   minimizing the distance from each point to the nearest ink pixel;
2. estimates the rendered width of every stroke as the color coverage
   around the stroke divided by its length.
Results are written to validation/results.csv.
"""

import csv
import sys
from pathlib import Path

import numpy as np
import pymupdf
from scipy.ndimage import distance_transform_edt
from scipy.optimize import minimize

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from nebo import DELTA_SCALE, read_nebo  # noqa: E402 - needs the path above

INK_THRESHOLD = 60  # sum of (255 - RGB) above which a pixel counts as ink
MAX_DIST_PX = 30.0  # cap on point-to-ink distance, so outliers do not dominate the fit
COLOR_RESIDUAL = 40.0  # pixels farther than this from the stroke color line are ignored


def page_image(pdf_path: str, page_number: int) -> np.ndarray:
    doc = pymupdf.open(pdf_path)
    xref = doc[page_number].get_images(full=True)[0][0]
    pix = pymupdf.Pixmap(doc, xref)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n)[..., :3].astype(float)


def rescaled(stroke, k: float) -> tuple[np.ndarray, np.ndarray]:
    """Stroke points with deltas multiplied by k / DELTA_SCALE."""
    x, y = np.asarray(stroke.x), np.asarray(stroke.y)
    r = k / DELTA_SCALE
    return x[0] + r * (x - x[0]), y[0] + r * (y - y[0])


def fit(strokes, dist: np.ndarray, s0: float) -> tuple[np.ndarray, float]:
    h, w = dist.shape

    def cost(q: np.ndarray) -> float:
        s, ox, oy, k = q
        d = []
        for st in strokes:
            x, y = rescaled(st, k)
            u = np.clip(np.round(x * s + ox).astype(int), 0, w - 1)
            v = np.clip(np.round(y * s + oy).astype(int), 0, h - 1)
            d.append(np.minimum(dist[v, u], MAX_DIST_PX))
        return float(np.concatenate(d).mean())

    results = []
    for k0 in (1.0, 2.0):
        x0 = np.array([s0, 0.0, 0.0, k0])
        simplex = np.vstack([x0, x0 + [0.5, 0, 0, 0], x0 + [0, 10, 0, 0], x0 + [0, 0, 10, 0], x0 + [0, 0, 0, 0.2]])
        opts = {"xatol": 1e-4, "fatol": 1e-5, "maxiter": 8000, "initial_simplex": simplex}
        results.append(minimize(cost, x0, method="Nelder-Mead", options=opts))
    best = min(results, key=lambda r: r.fun)
    return best.x, best.fun


def width_mm(
    img: np.ndarray, u: np.ndarray, v: np.ndarray, rgb: np.ndarray, alpha: float, s: float, pen_width: float
) -> float:
    target = alpha * rgb + (1 - alpha) * 255
    radius = max(4 * pen_width * s, 25)
    x0, x1 = int(max(u.min() - radius, 0)), int(min(u.max() + radius, img.shape[1]))
    y0, y1 = int(max(v.min() - radius, 0)), int(min(v.max() + radius, img.shape[0]))
    win = img[y0:y1, x0:x1]
    off_line = np.ones(win.shape[:2], bool)
    off_line[np.round(v - y0).astype(int), np.round(u - x0).astype(int)] = False
    near = distance_transform_edt(off_line) < radius
    dvec = 255 - target
    cov = np.clip(((255 - win) @ dvec) / (dvec @ dvec), 0, 1)
    cov[np.linalg.norm((255 - win) - cov[..., None] * dvec, axis=2) > COLOR_RESIDUAL] = 0
    length = np.hypot(np.diff(u), np.diff(v)).sum()
    return float((cov * near).sum() / max(length, 1.0) / s)


def main() -> None:
    nebo_path, pdf_path = sys.argv[1], sys.argv[2]
    nb = read_nebo(nebo_path)
    page = nb.pages[0]
    img = page_image(pdf_path, 0)
    ink = (255 * 3 - img.sum(axis=2)) > INK_THRESHOLD
    dist = distance_transform_edt(~ink)
    styles = page.ink.stroke_styles()

    # Thick strokes cover their points for almost any k, so only fountain pens
    # with force values and quills (rendered below 0.5 mm) constrain the fit.
    thin = [
        st
        for i, st in enumerate(page.ink.strokes)
        if (styles[i]["-myscript-pen-brush"] == "FountainPen" and any(st.force))
        or styles[i]["-myscript-pen-brush"] == "CalligraphicQuill"
    ]
    page_w_mm = nb.page_size_mm()[0]
    (s, ox, oy, k), mean_dist = fit(thin, dist, s0=img.shape[1] / page_w_mm)
    print(
        f"fit on {len(thin)} thin strokes: k = {k:.4f}, scale = {s:.4f} px/mm, offset = ({ox:.2f}, {oy:.2f}) px, "
        f"mean distance to ink = {mean_dist:.3f} px"
    )
    print(f"image width / page width = {img.shape[1] / page_w_mm:.4f} px/mm")

    rows = []
    for i, st in enumerate(page.ink.strokes):
        css = styles[i]
        color = css["color"].lstrip("#")
        rgb = np.array([int(color[j : j + 2], 16) for j in (0, 2, 4)], float)
        alpha = int(color[6:8], 16) / 255 if len(color) == 8 else 1.0
        x, y = rescaled(st, k)
        u, v = x * s + ox, y * s + oy
        uu = np.clip(np.round(u).astype(int), 0, img.shape[1] - 1)
        vv = np.clip(np.round(v).astype(int), 0, img.shape[0] - 1)
        pen_width = float(css["-myscript-pen-width"])
        w = width_mm(img, u, v, rgb, alpha, s, pen_width) if len(st.x) > 2 else float("nan")
        rows.append(
            {
                "stroke": i,
                "points": len(st.x),
                "brush": css["-myscript-pen-brush"],
                "pen_width": pen_width,
                "color": css["color"],
                "has_force": any(st.force),
                "median_dist_px": float(np.median(dist[vv, uu])),
                "width_mm": round(w, 3),
                "width_ratio": round(w / pen_width, 3),
            }
        )
    out = Path(__file__).resolve().parent / "results.csv"
    with open(out, "w", newline="") as f:
        f.write(f"# k: {k:.4f}\n# scale_px_per_mm: {s:.4f}\n# mean_dist_px: {mean_dist:.4f}\n")
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    for row in rows:
        print(row)


if __name__ == "__main__":
    main()
