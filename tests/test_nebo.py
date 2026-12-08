import gzip
import struct
import xml.etree.ElementTree as ET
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


def bink_tags(tags: list[tuple[str, int, int, str]]) -> bytes:
    out = struct.pack("<IIB", 0, len(tags), 0)
    for tag_id, (name, first, last, payload) in enumerate(tags):
        out += s(name) + struct.pack("<I", 1)
        out += struct.pack("<BBHI", 3, 0, 0, first) + struct.pack("<BBHI", 5, 0xFF, 0, last)
        out += s(payload) + struct.pack("<III", 0x0C, tag_id, 0)
    return out


def test_synthetic_compressed_stroke():
    dx, dy, force = [0, 500, -250], [0, 0, 1000], [0, 7, 9]
    stroke = struct.pack("<IQffHII", 0x80000000, 123, 10.0, 20.0, 4000, 3145, 3)
    stroke += struct.pack("<3h", *dx) + struct.pack("<3h", *dy) + bytes(force)
    data = bink_header() + struct.pack("<I", 1) + stroke + bink_tags([(".STYLE", 0, 0, '"color: #112233;"')])
    ink = nebo.read_bink(data)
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
    ink = nebo.read_bink(bink_header() + struct.pack("<I", 1) + stroke + bink_tags([]))
    (st,) = ink.strokes
    assert not st.compressed
    assert (st.x, st.y, st.force, st.time_ms) == (x, y, f, t)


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


@pytest.fixture(scope="module")
def sample() -> nebo.Notebook:
    return nebo.read_nebo(SAMPLE)


def test_sample_pages(sample):
    assert [p.id for p in sample.pages] == ["hxomawte", "uoennkpj"]
    assert sample.page_size_mm() == pytest.approx((1264 / 300 * 25.4, 1680 / 300 * 25.4))
    assert [len(p.ink.strokes) for p in sample.pages] == [16, 0]


def test_sample_strokes(sample):
    ink = sample.pages[0].ink
    assert [c.name for c in ink.channels] == ["X", "Y", "F", "T"]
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
