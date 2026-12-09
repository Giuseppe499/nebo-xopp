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

"""Check visibility rules (erasing, moved selections) against Kobo PDF exports.

Usage:
    uv run --with numpy --with scipy --with pymupdf \
        python validation/check_pages.py data/<name>.nebo data/<name>.pdf ...

For every page the script maps strokes onto the page image with the scale
image width / page width (fitted to within 0.02% by compare_with_pdf.py)
and reports the share of points within TOL_PX of an inked pixel, for:
visible pieces, erased parts of partially erased strokes, deleted strokes,
and moved strokes at their original position.
"""

import sys
from pathlib import Path

import numpy as np
import pymupdf
from scipy.ndimage import distance_transform_edt

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from nebo import read_nebo  # noqa: E402 - needs the path above

INK_THRESHOLD = 60  # sum of (255 - RGB) above which a pixel counts as ink
TOL_PX = 3.0  # a point counts as inked if an ink pixel is this close


def page_images(pdf_path: str):
    doc = pymupdf.open(pdf_path)
    for page in doc:
        pix = pymupdf.Pixmap(doc, page.get_images(full=True)[0][0])
        yield np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n)[..., :3].astype(int)


def on_ink(dist: np.ndarray, x: np.ndarray, y: np.ndarray, scale: float) -> np.ndarray:
    u = np.round(x * scale).astype(int)
    v = np.round(y * scale).astype(int)
    inside = (u >= 0) & (u < dist.shape[1]) & (v >= 0) & (v < dist.shape[0])
    hit = np.zeros(len(x), bool)
    hit[inside] = dist[v[inside], u[inside]] <= TOL_PX
    return hit


def share(hits: list[np.ndarray]) -> str:
    if not hits:
        return "-"
    h = np.concatenate(hits)
    return f"{h.mean():.3f} of {len(h)}"


def main() -> None:
    args = sys.argv[1:]
    for nebo_path, pdf_path in zip(args[0::2], args[1::2], strict=True):
        nb = read_nebo(nebo_path)
        print(Path(nebo_path).name)
        for number, (page, img) in enumerate(zip(nb.pages, page_images(pdf_path), strict=True)):
            dist = distance_transform_edt(~((255 * 3 - img.sum(axis=2)) > INK_THRESHOLD))
            scale = img.shape[1] / nb.page_size_mm()[0]
            ink = page.ink
            visible, erased, deleted, moved_before = [], [], [], []
            covered: dict[int, list[np.ndarray]] = {}
            for i, piece in ink.visible_strokes():
                visible.append(on_ink(dist, np.array(piece.x), np.array(piece.y), scale))
                covered.setdefault(i, []).append(np.array([piece.x[0], piece.x[-1]]))
            moved = {i for t in ink.transforms for a, b in t.ranges for i in range(a.stroke, b.stroke + 1)}
            for i in moved:
                st = ink.strokes[i]
                if st is not None:
                    moved_before.append(on_ink(dist, np.array(st.x), np.array(st.y), scale))
            for i, st in enumerate(ink.strokes):
                if st is None or i in moved:
                    continue
                x, y = np.array(st.x), np.array(st.y)
                if i not in covered:
                    deleted.append(on_ink(dist, x, y, scale))
            # Erased parts: points of partially visible strokes farther than TOL_PX from every visible piece.
            pieces = {}
            for i, piece in ink.visible_strokes():
                pieces.setdefault(i, []).append(np.column_stack([piece.x, piece.y]))
            for i, segs in pieces.items():
                st = ink.strokes[i]
                if i in moved or sum(len(s) for s in segs) >= len(st.x) + 2 * (len(segs) - 1) and len(segs) == 1:
                    continue
                pts = np.column_stack([st.x, st.y])
                vis = np.vstack(segs)
                d = np.min(np.hypot(*(pts[:, None, :] - vis[None, :, :]).transpose(2, 0, 1)), axis=1) * scale
                far = d > 4 * TOL_PX
                if far.any():
                    erased.append(on_ink(dist, pts[far, 0], pts[far, 1], scale))
            print(
                f"  page {number + 1}: visible on ink {share(visible)}; erased parts on ink {share(erased)}; "
                f"deleted strokes on ink {share(deleted)}; moved strokes at old position on ink {share(moved_before)}"
            )


if __name__ == "__main__":
    main()
