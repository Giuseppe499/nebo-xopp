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

"""Reader for MyScript iink notebooks (.nebo), as written by Kobo e-readers.

The format is undocumented. Everything here comes from reverse engineering;
docs/nebo-format.md lists which parts are verified and which are guesses.
Fields whose meaning is unknown are kept verbatim so they can be inspected.
"""

from __future__ import annotations

import json
import re
import struct
import zipfile
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

# Compressed stroke records store coordinate deltas in units of
# 2 / resolution mm. The factor 2 is not in the file: it was fitted against
# the PDF export of the same notebook (validation/compare_with_pdf.py).
DELTA_SCALE = 2.0

COMPRESSED_FLAG = 0x80000000
DELETED_FLAG = 0xFFFFFFFF


class Reader:
    """Little-endian cursor over a byte string."""

    def __init__(self, data: bytes, pos: int = 0) -> None:
        self.data = data
        self.pos = pos

    def unpack(self, fmt: str) -> tuple[Any, ...]:
        values = struct.unpack_from("<" + fmt, self.data, self.pos)
        self.pos += struct.calcsize("<" + fmt)
        return values

    def u8(self) -> int:
        return self.unpack("B")[0]

    def u32(self) -> int:
        return self.unpack("I")[0]

    def string(self) -> str:
        n = self.u32()
        raw = self.data[self.pos : self.pos + n]
        if len(raw) != n:
            raise ValueError(f"string of length {n} runs past the end at {self.pos:#x}")
        self.pos += n
        return raw.decode("utf-8")

    def bytes(self, n: int) -> bytes:
        raw = self.data[self.pos : self.pos + n]
        self.pos += n
        return raw


@dataclass
class Channel:
    name: str
    bits: int
    kind: int  # 4: float32, 2: int32
    unknown: tuple[int, int]
    units: list[str]


@dataclass
class ChannelLayout:
    """Placement of one channel inside an uncompressed stroke record of n points.

    Point i of the channel starts at byte block * n + i * stride + offset.
    """

    offset: int
    block: int
    stride: int
    type_bytes: tuple[int, int, int, int]


@dataclass
class Stroke:
    """One pen stroke. Coordinates in mm from the top-left page corner."""

    timestamp: int  # microseconds, origin unknown
    compressed: bool
    x: list[float]
    y: list[float]
    force: list[float]  # compressed records: raw u8 values
    time_ms: list[int] | None  # only stored in uncompressed records
    unknown_u16: int | None  # only in compressed records
    unknown_u32: int


@dataclass
class Cursor:
    """A position along stroke `stroke`.

    Kinds seen: 3 (start of the stroke), 5 (end of the stroke), 7 (start
    inside the stroke), 1 (end inside the stroke). For 1 and 7 the position
    is point + fraction / 256 (hypothesis: the divisor could be 255).
    """

    kind: int
    fraction: int
    point: int
    stroke: int

    def position(self, n_points: int) -> float:
        """Position as a fractional point index in [0, n_points - 1]."""
        if self.kind == 3:
            return 0.0
        if self.kind == 5:
            return float(n_points - 1)
        return min(self.point + self.fraction / 256, n_points - 1)


@dataclass
class Tag:
    """A named annotation over stroke ranges (style, layout, recognizer input...)."""

    name: str
    ranges: list[tuple[Cursor, Cursor]]
    payload: str
    kind: int
    id: int
    extra: int

    def stroke_indices(self) -> list[int]:
        return [i for a, b in self.ranges for i in range(a.stroke, b.stroke + 1)]


@dataclass
class PointFormat:
    """Channels of one kind of record. Kobo files have one or two formats."""

    channels: list[Channel]
    layout: list[ChannelLayout]
    params: tuple[int, int, int]  # (1000, 1000, 3) for X Y F T ink; meaning only partly known


@dataclass
class Transform:
    """Affine map (a, b, c, d, e, f) applied to stroke ranges, e.g. after moving a selection.

    Hypothesis: x' = a x + b y + c, y' = d x + e y + f (only translations seen so far).
    """

    ranges: list[tuple[Cursor, Cursor]]
    matrix: tuple[float, ...]


@dataclass
class Ink:
    """Content of an ink.bink file."""

    version: tuple[int, ...]
    formats: list[PointFormat]
    strokes: list[Stroke | None]  # None: erased stroke, kept so that tag ranges keep their indices
    transforms: list[Transform]
    tags: list[Tag]
    trailer: bytes

    def visible_strokes(self) -> list[tuple[int, Stroke]]:
        """Pieces of strokes shown on the page, as (stroke index, piece).

        `LAYOUT_STROKES` lists the visible parts; partial erasing leaves gaps
        between its ranges. Transforms (moved selections) are applied after
        clipping, in file order.
        """
        layout = self.tags_named("LAYOUT_STROKES")
        if layout:
            ranges = [rng for tag in layout for rng in tag.ranges]
        else:
            ranges = [(Cursor(3, 0, 0, i), Cursor(5, 0xFF, 0, i)) for i in range(len(self.strokes))]
        moves: dict[int, list[tuple[float, ...]]] = {}
        for tr in self.transforms:
            for a, b in tr.ranges:
                for i in range(a.stroke, b.stroke + 1):
                    moves.setdefault(i, []).append(tr.matrix)
        pieces = []
        for a, b in ranges:
            for i in range(a.stroke, b.stroke + 1):
                stroke = self.strokes[i]
                if stroke is None:
                    continue
                n = len(stroke.x)
                start = a.position(n) if i == a.stroke else 0.0
                end = b.position(n) if i == b.stroke else float(n - 1)
                piece = _clip(stroke, start, end)
                for m in moves.get(i, []):
                    piece = _transform(piece, m)
                pieces.append((i, piece))
        return pieces

    def tags_named(self, name: str) -> list[Tag]:
        return [t for t in self.tags if t.name == name]

    def stroke_styles(self) -> dict[int, dict[str, str]]:
        """Map stroke index to its `.STYLE` declarations, merged in tag order.

        A stroke can be covered by several tags: the pen style and, for
        recognized text, line height and font size.
        """
        styles: dict[int, dict[str, str]] = {}
        for tag in self.tags_named(".STYLE"):
            css = parse_inline_css(tag.payload)
            for i in tag.stroke_indices():
                styles.setdefault(i, {}).update(css)
        return styles


def _interpolate(values: list[float], t: float) -> float:
    k = min(int(t), len(values) - 2) if len(values) > 1 else 0
    if len(values) == 1:
        return values[0]
    return values[k] + (t - k) * (values[k + 1] - values[k])


def _clip(stroke: Stroke, start: float, end: float) -> Stroke:
    """Part of the stroke between fractional point indices start and end."""
    inner = range(int(start) + 1, int(end) + (0 if end == int(end) else 1))
    idx = [start, *inner, end] if end > start else [start]
    x = [_interpolate(stroke.x, t) for t in idx]
    y = [_interpolate(stroke.y, t) for t in idx]
    force = [_interpolate(stroke.force, t) for t in idx] if stroke.force else []
    return replace(stroke, x=x, y=y, force=force, time_ms=None)


def _transform(stroke: Stroke, m: tuple[float, ...]) -> Stroke:
    a, b, c, d, e, f = m
    x = [a * u + b * v + c for u, v in zip(stroke.x, stroke.y, strict=True)]
    y = [d * u + e * v + f for u, v in zip(stroke.x, stroke.y, strict=True)]
    return replace(stroke, x=x, y=y)


def parse_inline_css(text: str) -> dict[str, str]:
    """Parse a quoted inline style such as '"color: #000000; -myscript-pen-width: 1;"'."""
    out = {}
    for decl in text.strip().strip('"').split(";"):
        if ":" in decl:
            key, value = decl.split(":", 1)
            out[key.strip()] = value.strip()
    return out


def _read_cursor(r: Reader) -> Cursor:
    kind, fraction, point, stroke = r.unpack("BBHI")
    return Cursor(kind, fraction, point, stroke)


def _read_uncompressed_points(
    r: Reader, n: int, channels: list[Channel], layout: list[ChannelLayout]
) -> dict[str, list]:
    size = max(
        lay.block * n + (n - 1) * lay.stride + lay.offset + ch.bits // 8
        for ch, lay in zip(channels, layout, strict=True)
    )
    blob = r.bytes(size)
    values = {}
    for ch, lay in zip(channels, layout, strict=True):
        fmt = {4: "<f", 2: "<i"}[ch.kind]
        values[ch.name] = [
            struct.unpack_from(fmt, blob, lay.block * n + i * lay.stride + lay.offset)[0] for i in range(n)
        ]
    return values


def _read_format(r: Reader) -> PointFormat:
    channels = []
    for _ in range(r.u32()):
        name = r.string()
        bits, kind, a, b = r.unpack("BBBB")
        units = [r.string() for _ in range(r.u32())]
        channels.append(Channel(name, bits, kind, (a, b), units))
    layout_size = r.u32()
    layout = [ChannelLayout(*r.unpack("III"), r.unpack("BBBB")) for _ in range(r.u32())]
    if layout_size != 4 + 16 * len(layout):
        raise ValueError(f"unexpected channel layout size {layout_size}")
    params = r.unpack("III")
    if r.u8() != 0:
        raise ValueError(f"unexpected byte after point format at {r.pos - 1:#x}")
    return PointFormat(channels, layout, params)


def read_bink(data: bytes) -> Ink:
    """Decode an ink.bink file."""
    if data[:4] != b"BINK":
        raise ValueError("not a BINK file")
    r = Reader(data, 4)
    version = r.unpack("BIB")
    formats = [_read_format(r) for _ in range(r.u32())]
    ink_format = formats[0]
    names = [c.name for c in ink_format.channels]
    if names[:2] != ["X", "Y"]:
        raise ValueError(f"unexpected channels {names}")
    resolution = ink_format.params[:2]

    strokes: list[Stroke | None] = []
    for _ in range(r.u32()):
        start = r.pos
        flags = r.u32()
        if flags == DELETED_FLAG:
            strokes.append(None)
            continue
        if flags not in (0, COMPRESSED_FLAG):
            raise NotImplementedError(f"stroke record with flags {flags:#x} at {start:#x}")
        timestamp = r.unpack("Q")[0]
        if flags & COMPRESSED_FLAG:
            x0, y0, unknown_u16 = r.unpack("ffH")
            unknown_u32, n = r.unpack("II")
            dx = r.unpack(f"{n}h")
            dy = r.unpack(f"{n}h")
            force = list(r.bytes(n))
            strokes.append(
                Stroke(
                    timestamp=timestamp,
                    compressed=True,
                    x=_integrate(x0, dx, resolution[0]),
                    y=_integrate(y0, dy, resolution[1]),
                    force=[float(v) for v in force],
                    time_ms=None,
                    unknown_u16=unknown_u16,
                    unknown_u32=unknown_u32,
                )
            )
        else:
            unknown_u32, n = r.unpack("II")
            v = _read_uncompressed_points(r, n, ink_format.channels, ink_format.layout)
            strokes.append(
                Stroke(
                    timestamp=timestamp,
                    compressed=False,
                    x=v["X"],
                    y=v["Y"],
                    force=v.get("F", []),
                    time_ms=v.get("T"),
                    unknown_u16=None,
                    unknown_u32=unknown_u32,
                )
            )

    transforms = []
    while n_ranges := r.u32():
        ranges = [(_read_cursor(r), _read_cursor(r)) for _ in range(n_ranges)]
        transforms.append(Transform(ranges, r.unpack("6d")))

    n_tags = r.u32()
    if n_tags and r.u8() != 0:
        raise ValueError(f"unexpected byte before tags at {r.pos - 1:#x}")
    tags = []
    for _ in range(n_tags):
        name = r.string()
        ranges = [(_read_cursor(r), _read_cursor(r)) for _ in range(r.u32())]
        payload = r.string()
        kind, tag_id, extra = r.unpack("III")
        tags.append(Tag(name, ranges, payload, kind, tag_id, extra))
    return Ink(
        version=version,
        formats=formats,
        strokes=strokes,
        transforms=transforms,
        tags=tags,
        trailer=data[r.pos :],
    )


def _integrate(start: float, deltas: tuple[int, ...], resolution: int) -> list[float]:
    """Cumulative sum of quantized deltas, in mm."""
    acc = 0
    out = []
    for d in deltas:
        acc += d
        out.append(start + DELTA_SCALE * acc / resolution)
    return out


@dataclass
class Element:
    """Element of a BDOM tree (binary XML)."""

    name: str
    attrs: dict[str, Any] = field(default_factory=dict)
    children: list[Element | str] = field(default_factory=list)
    namespaces: list[tuple[int, str]] = field(default_factory=list)

    def iter(self, name: str | None = None):
        if name is None or self.name == name:
            yield self
        for child in self.children:
            if isinstance(child, Element):
                yield from child.iter(name)

    def find(self, name: str) -> Element | None:
        return next(self.iter(name), None)


_BDOM_VALUE = {
    0x03: "",  # no payload
    0x04: "q",  # int64
    0x05: "d",  # float64
    0x06: "B",  # uint8
    0x07: "i",  # int32
    0x08: "I",  # uint32
    0x0A: "f",  # float32
}


def read_bdom(data: bytes) -> Element:
    """Decode a .bdom file into its root element."""
    if data[:4] != b"BDOM":
        raise ValueError("not a BDOM file")
    r = Reader(data, 6)
    names = []
    while struct.unpack_from("<I", data, r.pos)[0] != 0xFF:
        names.append(r.string())
    r.pos += 4

    def value(type_code: int) -> Any:
        if type_code in (0x01, 0x02):
            return r.string()
        if type_code == 0x03:
            return None
        if type_code in _BDOM_VALUE:
            return r.unpack(_BDOM_VALUE[type_code])[0]
        raise ValueError(f"unknown BDOM value type {type_code:#x} at {r.pos - 1:#x}")

    def element() -> Element:
        el = Element(names[r.u32()])
        while (k := r.u32()) != 0xFF:
            el.namespaces.append((k, r.string()))
        while (marker := r.u8()) != 0xFF:
            if marker != 0x00:
                raise ValueError(f"unknown attribute marker {marker:#x} at {r.pos - 1:#x}")
            attr = names[r.u32()]
            el.attrs[attr] = value(r.u8())
        while (marker := r.u8()) != 0xFF:
            if marker == 0x03:
                el.children.append(element())
            elif marker == 0x01:
                el.children.append(r.string())
            else:
                raise ValueError(f"unknown node marker {marker:#x} at {r.pos - 1:#x}")
        return el

    if r.u8() != 0x04 or r.u8() != 0x03:
        raise ValueError("BDOM tree does not start with a document and an element node")
    root = element()
    if data[r.pos :] != b"\xff":
        raise ValueError(f"unexpected bytes after BDOM tree at {r.pos:#x}")
    return root


@dataclass
class Page:
    id: str
    meta: dict[str, Any]
    dom: Element
    ink: Ink


@dataclass
class Notebook:
    meta: dict[str, Any]
    rel: dict[str, Any]
    index: Element
    pages: list[Page]

    def page_size_mm(self) -> tuple[float, float]:
        """Screen size of the device that wrote the notebook."""
        kobo = self.meta["iink-user-metadata"]["kobo"]
        width, height = kobo["geometry"]["width"], kobo["geometry"]["height"]
        dpi = kobo["dpi"]
        return width / dpi["x"] * 25.4, height / dpi["y"] * 25.4


_PAGE_ID = re.compile(r"[a-z]+")


def read_nebo(path: str | Path) -> Notebook:
    """Read a .nebo archive; pages are returned in document order."""
    with zipfile.ZipFile(path) as z:
        meta = json.loads(z.read("meta.json"))
        rel = json.loads(z.read("rel.json"))
        index = read_bdom(z.read("index.bdom"))
        pages = []
        for el in index.iter("page"):
            page_id = el.attrs["id"]
            if not _PAGE_ID.fullmatch(page_id):
                raise ValueError(f"unexpected page id {page_id!r}")
            base = f"pages/{page_id}/"
            page_meta = json.loads(z.read(base + "meta.json"))
            if page_meta.get("Type") != "Raw Content":
                # "Text Document" pages (Kobo advanced notebooks) hold converted, reflowable text.
                raise NotImplementedError(f"page {page_id} has type {page_meta.get('Type')!r}")
            pages.append(
                Page(
                    id=page_id,
                    meta=page_meta,
                    dom=read_bdom(z.read(base + "page.bdom")),
                    ink=read_bink(z.read(base + "ink.bink")),
                )
            )
    return Notebook(meta=meta, rel=rel, index=index, pages=pages)
