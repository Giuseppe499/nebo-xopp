# The .nebo notebook format (Kobo / MyScript iink)

This document describes the `.nebo` files written by Kobo e-readers (sample: Kobo Libra Colour, firmware 4.42.23296, iink 2.0.6).
The format belongs to the MyScript iink SDK and is undocumented.
Everything below comes from reverse engineering one sample, `tests/fixtures/test_kobo.nebo`, with its PDF export.
Each statement is marked as **verified** (checked against the sample or the PDF) or **hypothesis** (consistent with the sample but not tested).

All integers are little-endian.
`str` means a `u32` byte length followed by UTF-8 bytes, without terminator.

## Container

A `.nebo` file is a ZIP archive (**verified**):

```
meta.json            notebook metadata
rel.json             page versions and shared objects
index.bdom           page order (binary XML)
pages/<id>/meta.json page metadata
pages/<id>/page.bdom page structure (binary XML)
pages/<id>/ink.bink  strokes and their attributes
pages/<id>/style.css default styles (only on pages with content)
```

Page ids are 8 lowercase letters.
The page order is the order of the `<page id="...">` elements in `index.bdom`, not the order of the ZIP entries (**verified**).

## JSON files

`meta.json` holds `iink-user-metadata.kobo.geometry` (screen size in pixels, 1264 x 1680) and `dpi` (300 x 300).
The page size in mm is geometry / dpi * 25.4, here 107.019 mm x 142.240 mm (**verified**: it matches the layout in `page.bdom` and the PDF export).
`pages/<id>/meta.json` holds creation and modification dates and `kobo.backgroundType` (`"None"` in the sample).
`rel.json` lists page versions and reference counts of shared objects such as `rectangle/1`, which is referenced by `page.bdom` but not stored in the archive.

## BDOM: binary XML

`index.bdom` and `page.bdom` use the same encoding (**verified**: the decoder consumes both files to the last byte).

```
"BDOM" u8 0 u8 2
name table:  str*  terminated by u32 0xFF
document:    u8 0x04, element, u8 0xFF
element:     u8 0x03
             u32 name index
             namespace declarations: (u32 k, str uri)*  terminated by u32 0xFF
             attributes: (u8 0x00, u32 name index, u8 type, value)*  terminated by u8 0xFF
             children: (element | u8 0x01 str text)*  terminated by u8 0xFF
```

Attribute value types seen in the sample:

| type | value |
|------|-------|
| 0x01 | str |
| 0x02 | str (purpose of the distinction unknown) |
| 0x04 | int64 |
| 0x05 | float64 |
| 0x07 | int32 |
| 0x0A | float32 |

The `k` of a namespace declaration is 0 in all samples, so its meaning is unknown.
Other value types probably exist (for example booleans) but do not occur in the sample.

### Content of page.bdom

The relevant parts of the decoded tree are:

```xml
<page version="5">
  <content> ... recognizer configuration; <input tag="3"/>, <nonTextStrokes tag="5"/> ... </content>
  <layout x="-107.019" y="-142.240" width="321.056" height="426.720">
    <layers>
      <layer id="backgroundLayer">...</layer>
      <layer id="SNT_LAYER">
        <group x-id="RootBox"> <group x-id="1" x-type="ActiveBlock">
          <object url="rectangle/1" mimeType="application/vnd.myscript.section-borders" .../>
          <strokes tag="63"/>
        </group> </group>
      </layer>
    </layers>
    <transforms> <transform id="..." a="0.4064" .../> </transforms>
  </layout>
</page>
```

The layout spans three page widths and three page heights, centered on the page (**verified**).
The `tag` attributes refer to tag ids in `ink.bink`; `<strokes tag="63">` is the tag `LAYOUT_STROKES`, which lists the strokes shown in the layout (**verified**).

## ink.bink

### Header

```
"BINK" u8 0 u32 5 u8 0 u32 1
u32 channel count
channel:  str name, u8 bits, u8 type, u8 1, u8 0, u32 unit count, str unit*
u32 layout size (= 4 + 16 * count), u32 count
layout:   u32 offset, u32 block, u32 stride, u8 bits, u8 type, u8 1, u8 0
u32 resolution x (1000), u32 resolution y (1000)
u32 3, u8 0
u32 stroke count
```

The channels are `X` (float32, mm), `Y` (float32, mm), `F` (float32, no unit) and `T` (int32, ms).
Type 4 is float32 and type 2 is int32.
The layout describes uncompressed stroke records: value `i` of a channel starts at byte `block * n + i * stride + offset` of the record data, where `n` is the number of points (**verified** on the one uncompressed record).
With the values in the sample this gives `X Y X Y ...` interleaved, then all `F`, then all `T`.
The constant 3 might be the number of channels kept in compressed records (X, Y, F) (**hypothesis**).

### Stroke records

Each record starts with `u32 flags` and `u64 timestamp`.
Bit 31 of the flags selects the encoding (**verified**: with this rule the 16 records of the sample are consumed exactly).

**Compressed** (`flags = 0x80000000`, 15 of 16 strokes in the sample):

```
f32 x0, f32 y0           first point, mm
u16 unknown              3894 to 4931 in the sample
u32 unknown              3145 in every record
u32 n                    number of points
i16 dx[n], i16 dy[n]     dx[0] = dy[0] = 0
u8  f[n]                 force
```

Point `i` is `x0 + 2 * (dx[0] + ... + dx[i]) / resolution_x` mm, and the same for `y`.
The factor 2 is not stored in the file.
It was fitted against the PDF export (`validation/compare_with_pdf.py`): the fit gives 2.0021, and after the fit the median distance from the points to the inked pixels is 0 px for all 16 strokes (**verified**).
The deltas are rounded multiples of 42.33 units, that is of 84.67 µm = 1/300 inch, the screen pixel pitch.

The force bytes are 0 for felt pens and highlighters.
For fountain pens and calligraphic nibs they start at 61 and then stay between 77 and 81.
How these bytes map to a pressure value is unknown.
Compressed records store no per-point time; the unknown `u16` could be the sampling interval in µs (about 4 ms, that is 250 Hz) (**hypothesis**).

**Uncompressed** (`flags = 0`, one 2-point record in the sample, a pen tap):

```
u32 unknown (3145), u32 n
point data laid out as described by the header layout (16 bytes per point)
```

In the sample its `T` values are 0 and 19 ms.
When the writer chooses this encoding is unknown; maybe for very short strokes (**hypothesis**).

### Timestamps

The `u64` timestamps increase with the stroke order.
They span 104.19 s in the sample, while the page metadata reports 129.9 s between creation and last modification.
They are therefore consistent with microseconds and not with milliseconds or nanoseconds (**hypothesis**); the origin is unknown.

### Tags

After the strokes:

```
u32 0, u32 tag count, u8 0
tag:  str name
      u32 range count, range*      range = cursor from, cursor to
      str payload
      u32 kind, u32 id, u32 extra
cursor: u8 kind (3 = from, 5 = to), u8 (0 or 0xFF), u16 point index, u32 stroke index
trailer (not decoded): 44 bytes in the sample, 27 bytes on the empty page
```

A range covers stroke `from.stroke` to stroke `to.stroke`; the point index of `to` is the last point of the stroke in all samples (**verified**).
Partial ranges probably appear after erasing (**hypothesis**).
The trailer starts with a `u32` that might be the next free tag id (66, while the largest id is 63) (**hypothesis**).

Tags found in the sample:

| name | payload | meaning |
|------|---------|---------|
| `.STYLE` | inline CSS | pen style of the covered strokes (**verified**: colors match the PDF) |
| `LAYOUT_STROKES` | empty | strokes shown in the page layout |
| `INPUT`, `NON_TEXT_STROKES` | empty | input of the handwriting recognizer |
| `DIAGRAM` | JSON (`"DWShape": "freedraw"`, ...) | diagram recognizer data |
| `active-pen-input` | empty | all strokes |

A `.STYLE` payload looks like

```
"-myscript-pen-brush: FountainPen; -myscript-pen-width: 10; color: #fbbc0566;"
```

The brushes seen are `FeltPen`, `FountainPen`, `CalligraphicQuill` and `CalligraphicBrush`.
Highlighters are fountain pens of width 10 with a color alpha of 0x66 (**verified**: the PDF colors equal the CSS color blended with white at alpha 0x66/0xFF).

## Coordinates

Stroke coordinates are in mm from the top-left corner of the page, with `y` pointing down (**verified**: the fit maps the page width to the image width within 0.02%, with offsets below 1.4 px at 23.17 px/mm).

## Rendered widths

The ratio between the width measured in the PDF and `-myscript-pen-width` depends on the brush.
The measured values are written to `validation/results.csv`.
In the sample the ratio is close to 0.8 for felt pens, 0.15 for fountain pens with force values, 0.12 for the quill, 0.5 for the calligraphic brush and between 0.53 and 0.61 for highlighters.
These are averages over the stroke, so they hide the variation along calligraphic strokes.
The unit of `-myscript-pen-width` and the exact width model are unknown.

## Open questions and samples that would answer them

1. Eraser: a page with three strokes, the middle one erased whole and another one erased in the middle. This shows whether erasing deletes records, splits strokes or edits tag ranges.
2. Pressure: fountain pen strokes drawn with clearly increasing pressure, to map the force bytes and the width.
3. Backgrounds: pages with lined, grid and dotted templates (`backgroundType`).
4. Long notebooks and long strokes, to see when uncompressed records are used.
5. Text conversion, shapes and recognized diagrams, if they are meant to survive the conversion.
6. The same notebook from the Nebo app or from another Kobo model (different `dpi` and `geometry`).
