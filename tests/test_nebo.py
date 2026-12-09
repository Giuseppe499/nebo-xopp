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

import gzip
import struct
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest

import nebo
import nebo2xopp

SAMPLE = Path(__file__).resolve().parent / "fixtures" / "test_kobo.nebo"


def s(text: str) -> bytes:
    raw = text.encode()
    return struct.pack("<I", len(raw)) + raw


def bink_header() -> bytes:
    """Header with the four channels X, Y, F, T found in every Kobo file."""
    out = b"BINK" + struct.pack("<BIBI", 0, 5, 0, 1) + struct.pack("<I", 4)
    for name, kind, units in (("X", 4, ["mm"]), ("Y", 4, ["mm"]), ("F", 4, []), ("T", 2, ["ms"])):
        out += s(name) + bytes([32, kind, 1, 0]) + struct.pack("<I", len(units)) + b"".join(s(u) for u in units)
    layout = [(0, 0, 8, 4), (4, 0, 8, 4), (0, 8, 4, 4), (0, 12, 4, 2)]
    out += struct.pack("<II", 4 + 16 * len(layout), len(layout))
    for offset, block, stride, kind in layout:
        out += struct.pack("<III", offset, block, stride) + bytes([32, kind, 1, 0])
    return out + struct.pack("<IIIB", 1000, 1000, 3, 0)


START, END = (3, 0, 0), (5, 0xFF, 0)


def cursor(c: tuple[int, int, int], stroke: int) -> bytes:
    return struct.pack("<BBHI", *c, stroke)


def bink_tail(tags=(), transforms=()) -> bytes:
    """Transforms, then tags. A range is ((kind, fraction, point), stroke, (kind, fraction, point), stroke)."""
    out = b""
    for ranges, matrix in transforms:
        out += struct.pack("<I", len(ranges)) + b"".join(cursor(a, i) + cursor(b, j) for a, i, b, j in ranges)
        out += struct.pack("<6d", *matrix)
    out += struct.pack("<II", 0, len(tags)) + (b"\x00" if tags else b"")
    for tag_id, (name, ranges, payload) in enumerate(tags):
        out += s(name) + struct.pack("<I", len(ranges))
        out += b"".join(cursor(a, i) + cursor(b, j) for a, i, b, j in ranges)
        out += s(payload) + struct.pack("<III", 0x0C, tag_id, 0)
    return out


def compressed(x0: float, y0: float, dx: list[int], dy: list[int], force: list[int] | None = None) -> bytes:
    n = len(dx)
    out = struct.pack("<IQffHII", 0x80000000, 123, x0, y0, 4000, 3145, n)
    return out + struct.pack(f"<{n}h", *dx) + struct.pack(f"<{n}h", *dy) + bytes(force or [0] * n)


def test_synthetic_compressed_stroke():
    stroke = compressed(10.0, 20.0, [0, 500, -250], [0, 0, 1000], [0, 7, 9])
    tags = [(".STYLE", [(START, 0, END, 0)], '"color: #112233;"')]
    ink = nebo.read_bink(bink_header() + struct.pack("<I", 1) + stroke + bink_tail(tags))
    (st,) = ink.strokes
    assert st.compressed and st.timestamp == 123
    # Deltas are cumulative, in units of DELTA_SCALE / 1000 mm.
    assert st.x == pytest.approx([10.0, 11.0, 10.5])
    assert st.y == pytest.approx([20.0, 20.0, 22.0])
    assert st.force == [0, 7, 9]
    assert ink.stroke_styles() == {0: {"color": "#112233"}}


def test_synthetic_uncompressed_stroke():
    x, y, f, t = [1.0, 2.0], [3.0, 4.0], [0.25, 0.5], [0, 19]
    body = struct.pack("<4f", x[0], y[0], x[1], y[1]) + struct.pack("<2f", *f) + struct.pack("<2i", *t)
    stroke = struct.pack("<IQII", 0, 7, 3145, 2) + body
    ink = nebo.read_bink(bink_header() + struct.pack("<I", 1) + stroke + bink_tail())
    (st,) = ink.strokes
    assert not st.compressed
    assert (st.x, st.y, st.force, st.time_ms) == (x, y, f, t)


def test_deleted_stroke_keeps_index():
    strokes = struct.pack("<I", 0xFFFFFFFF) + compressed(1.0, 2.0, [0, 500], [0, 0])
    tags = [("LAYOUT_STROKES", [(START, 1, END, 1)], "")]
    ink = nebo.read_bink(bink_header() + struct.pack("<I", 2) + strokes + bink_tail(tags))
    assert ink.strokes[0] is None
    assert [i for i, _ in ink.visible_strokes()] == [1]


def test_partial_layout_range_clips_stroke():
    # Points at x = 0, 1, 2, 3, 4 mm; the visible parts are [0, 1.5] and [2.75, 4].
    stroke = compressed(0.0, 0.0, [0, 500, 500, 500, 500], [0] * 5)
    ranges = [(START, 0, (1, 128, 1), 0), ((7, 192, 2), 0, END, 0)]
    ink = nebo.read_bink(bink_header() + struct.pack("<I", 1) + stroke + bink_tail([("LAYOUT_STROKES", ranges, "")]))
    pieces = [p.x for _, p in ink.visible_strokes()]
    assert pieces == [pytest.approx([0.0, 1.0, 1.5]), pytest.approx([2.75, 3.0, 4.0])]


def test_transform_moves_whole_stroke():
    stroke = compressed(1.0, 2.0, [0, 500], [0, 0])
    transforms = [([(START, 0, END, 0)], (1.0, 0.0, -0.5, 0.0, 1.0, 10.0))]
    ink = nebo.read_bink(bink_header() + struct.pack("<I", 1) + stroke + bink_tail(transforms=transforms))
    assert len(ink.transforms) == 1
    ((_, piece),) = ink.visible_strokes()
    assert piece.x == pytest.approx([0.5, 1.5]) and piece.y == pytest.approx([12.0, 12.0])


def test_styles_merge_in_tag_order():
    stroke = compressed(1.0, 2.0, [0, 500], [0, 0])
    tags = [
        (".STYLE", [(START, 0, END, 0)], '"color: #ff0000; -myscript-pen-width: 2;"'),
        (".STYLE", [(START, 0, END, 0)], '"font-size: 4.96"'),
    ]
    ink = nebo.read_bink(bink_header() + struct.pack("<I", 1) + stroke + bink_tail(tags))
    assert ink.stroke_styles() == {0: {"color": "#ff0000", "-myscript-pen-width": "2", "font-size": "4.96"}}


def test_synthetic_bdom():
    names = ["", "root", "id", "w", "child"]
    data = b"BDOM\x00\x02" + b"".join(s(n) for n in names) + struct.pack("<I", 0xFF)
    data += b"\x04\x03" + struct.pack("<I", 1) + struct.pack("<I", 0) + s("urn:x") + struct.pack("<I", 0xFF)
    data += b"\x00" + struct.pack("<I", 2) + b"\x01" + s("a1")
    data += b"\x00" + struct.pack("<I", 3) + b"\x0a" + struct.pack("<f", 1.5) + b"\xff"
    data += b"\x03" + struct.pack("<I", 4) + struct.pack("<I", 0xFF) + b"\xff" + b"\x01" + s("hi") + b"\xff"
    data += b"\xff" + b"\xff"
    root = nebo.read_bdom(data)
    assert root.name == "root" and root.attrs == {"id": "a1", "w": 1.5}
    assert root.namespaces == [(0, "urn:x")]
    child = root.find("child")
    assert child is not None and child.children == ["hi"]


def write_text_document(path: Path) -> None:
    """Minimal notebook with one "Text Document" page (Kobo advanced notebook)."""
    names = ["", "document", "pages", "page", "id"]
    index = b"BDOM\x00\x02" + b"".join(s(n) for n in names) + struct.pack("<I", 0xFF)
    index += b"\x04\x03" + struct.pack("<II", 1, 0xFF) + b"\xff"
    index += b"\x03" + struct.pack("<II", 2, 0xFF) + b"\xff"
    index += (
        b"\x03" + struct.pack("<II", 3, 0xFF) + b"\x00" + struct.pack("<I", 4) + b"\x01" + s("abcdefgh") + b"\xff\xff"
    )
    index += b"\xff\xff\xff"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("meta.json", "{}")
        z.writestr("rel.json", "{}")
        z.writestr("index.bdom", index)
        z.writestr("pages/abcdefgh/meta.json", '{"Type": "Text Document"}')


def test_text_document_pages_are_rejected(tmp_path):
    path = tmp_path / "text.nebo"
    write_text_document(path)
    with pytest.raises(NotImplementedError, match="Text Document"):
        nebo.read_nebo(path)


def test_converter_writes_nothing_for_unsupported_notebook(tmp_path, monkeypatch):
    src, dst = tmp_path / "text.nebo", tmp_path / "text.xopp"
    write_text_document(src)
    monkeypatch.setattr("sys.argv", ["nebo2xopp.py", str(src), str(dst)])
    with pytest.raises(SystemExit, match="not supported"):
        nebo2xopp.main()
    assert not dst.exists()


@pytest.fixture(scope="module")
def sample() -> nebo.Notebook:
    return nebo.read_nebo(SAMPLE)


def test_sample_pages(sample):
    assert [p.id for p in sample.pages] == ["hxomawte", "uoennkpj"]
    assert sample.page_size_mm() == pytest.approx((1264 / 300 * 25.4, 1680 / 300 * 25.4))
    assert [len(p.ink.strokes) for p in sample.pages] == [16, 0]


def test_sample_strokes(sample):
    ink = sample.pages[0].ink
    assert [c.name for c in ink.formats[0].channels] == ["X", "Y", "F", "T"]
    assert [len(st.x) for st in ink.strokes] == [73, 68, 2, 107, 124, 95, 124, 118, 121, 162, 194, 147, 107, 85, 81, 61]
    assert [st.compressed for st in ink.strokes].count(False) == 1
    assert ink.strokes[2].time_ms == [0, 19]
    timestamps = [st.timestamp for st in ink.strokes]
    assert timestamps == sorted(timestamps)
    width, height = sample.page_size_mm()
    for st in ink.strokes:
        assert all(0 <= x <= width for x in st.x) and all(0 <= y <= height for y in st.y)


def test_sample_styles(sample):
    styles = sample.pages[0].ink.stroke_styles()
    assert sorted(styles) == list(range(16))
    assert [styles[i]["color"] for i in (0, 1, 12, 15)] == ["#000000", "#c60c30", "#fbbc0566", "#ff00ff66"]
    assert styles[10]["-myscript-pen-brush"] == "CalligraphicQuill"


def test_sample_layout_references_tag(sample):
    page = sample.pages[0]
    tag_id = page.dom.find("strokes").attrs["tag"]
    (tag,) = [t for t in page.ink.tags if t.id == tag_id]
    assert tag.name == "LAYOUT_STROKES"
    assert tag.stroke_indices() == list(range(16))


def test_sample_layout_is_three_pages_wide(sample):
    layout = sample.pages[0].dom.find("layout").attrs
    width, height = sample.page_size_mm()
    assert (layout["x"], layout["width"]) == pytest.approx((-width, 3 * width), rel=1e-6)
    assert (layout["y"], layout["height"]) == pytest.approx((-height, 3 * height), rel=1e-6)


@pytest.mark.parametrize(
    ("template", "expected"),
    [("Grid2", 'style="graph" config="r1=9.6"'), ("None", 'style="plain"'), (None, 'style="plain"')],
)
def test_background_template(sample, template, expected):
    page = sample.pages[0]
    meta = {"iink-user-metadata": {"kobo": {"backgroundType": template}}} if template else {}
    # 40 device px at 300 dpi = 9.6 pt.
    assert expected in nebo2xopp.background_xml(nebo.Page(page.id, meta, page.dom, page.ink), 300)


def test_convert_to_xopp(sample, tmp_path):
    out = tmp_path / "out.xopp"
    out.write_bytes(gzip.compress(nebo2xopp.notebook_to_xopp(sample).encode()))
    root = ET.fromstring(gzip.decompress(out.read_bytes()))
    pages = root.findall("page")
    assert len(pages) == 2
    assert float(pages[0].get("width")) == pytest.approx(1264 / 300 * 72)
    strokes = pages[0].findall("layer/stroke")
    assert len(strokes) == 16
    assert [st.get("tool") for st in strokes].count("highlighter") == 4
    assert len(strokes[0].text.split()) == 2 * 73
