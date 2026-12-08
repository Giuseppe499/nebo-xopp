# The .nebo notebook format (Kobo / MyScript iink)

This document describes the `.nebo` files written by Kobo e-readers.
The format belongs to the MyScript iink SDK and is undocumented.
Everything below comes from reverse engineering.
Each statement is marked as **verified** (checked against samples or PDF exports) or **hypothesis** (consistent with the samples but not tested).

Samples: 26 notebooks from a Kobo Libra Colour (device id `monza`, 300 dpi, firmware 4.42.23296 and 4.45.23646, iink 2.0.6), with 93 pages in total.
Five of them come with the PDF export of the Kobo: `test_kobo`, notebook A, notebook B, notebook C and notebook D.
Only `tests/fixtures/test_kobo.nebo` is in the repository, because the others are private notes.
The reader decodes the 25 notebooks made of `"Raw Content"` pages and rejects notebook E, the only one made of `"Text Document"` pages.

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
pages/<id>/style.css default styles (only on some pages)
```

Page ids are 8 lowercase letters.
The page order is the order of the `<page id="...">` elements in `index.bdom`, not the order of the ZIP entries (**verified**).

## JSON files

`meta.json` holds `iink-user-metadata.kobo.geometry` (screen size in pixels, 1264 x 1680) and `dpi` (300 x 300).
The page size in mm is geometry / dpi * 25.4, here 107.019 mm x 142.240 mm (**verified**: it matches the layout in `page.bdom` and the PDF export).
`pages/<id>/meta.json` holds creation and modification dates, the page `Type` and `kobo.backgroundType`.

`Type` is `"Raw Content"` for free-hand pages (Kobo basic notebooks) and `"Text Document"` for pages whose handwriting is converted to reflowable text (Kobo advanced notebooks).
The only `"Text Document"` sample, notebook E, can be exported only as DOCX, TXT and HTML, and the exports contain only the converted text.
Its `page.bdom` has `TextBox` groups and recognizer results (`word`, `char`, ...) instead of a free-hand layout, and its `ink.bink` uses a second point format (see below).
The rest of this document is about `"Raw Content"` pages.

The samples contain the backgrounds `"None"` (66 pages) and `"Grid2"` (27 pages).
No export format of the Kobo draws the background: an empty `Grid2` page of notebook B is pure white in the PDF (**verified**), and the user reports the same for the PNG and JPEG exports.
The `page.bdom` of a `Grid2` page has the same guides as a page without background (`horizontalLineSet` with `dy = 4.064` mm, used by the text recognizer).
Hence the file stores only the name of the template, and its geometry must be measured on the device (**hypothesis**).

`Grid2` was measured on photos of the screen of a Libra Colour.
In the most frontal photo the screen aspect ratio is 1.3289, against 1680/1264 = 1.3291, so the perspective error is small.
The grid has square cells of 40 device pixels (3.387 mm at 300 dpi), with no bolder lines: the photo shows 42 horizontal and 31 vertical lines.
The horizontal lines lie at about 40k + 2.5 px from the top edge; the offset of the vertical lines could not be measured reliably.
In Xournal++ the same grid is `<background type="solid" color="#ffffffff" style="graph" config="r1=9.6"/>`, since `r1` is the graph spacing in pt and 40 px at 300 dpi is 9.6 pt (**verified** by rendering with `xournalpp --create-pdf`, which draws lines every 40 px at 300 dpi).
`rel.json` lists page versions and reference counts of shared objects such as `rectangle/1`, which is referenced by `page.bdom` but not stored in the archive.

## BDOM: binary XML

`index.bdom` and `page.bdom` use the same encoding (**verified**: the decoder consumes all files of all samples to the last byte).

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

Attribute value types seen in the samples:

| type | value |
|------|-------|
| 0x01 | str |
| 0x02 | str (purpose of the distinction unknown) |
| 0x03 | no payload |
| 0x04 | int64 |
| 0x05 | float64 |
| 0x06 | uint8 |
| 0x07 | int32 |
| 0x08 | uint32 |
| 0x0A | float32 |

The `k` of a namespace declaration is 0 in all samples, so its meaning is unknown.
The signedness of types 0x06, 0x07 and 0x08 is a guess from the values seen.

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
The `tag` attributes refer to tag ids in `ink.bink`; `<strokes tag="63">` is the tag `LAYOUT_STROKES` (**verified**).

## ink.bink

### Header and point formats

```
"BINK" u8 0 u32 5 u8 0
u32 format count (1 or 2)
format:   u32 channel count
          channel*:  str name, u8 bits, u8 type, u8 1, u8 0, u32 unit count, str unit*
          u32 layout size (= 4 + 16 * count), u32 count
          layout*:   u32 offset, u32 block, u32 stride, u8 bits, u8 type, u8 1, u8 0
          u32 p1, u32 p2, u32 p3
          u8 0
u32 stroke count
```

Type 4 is float32 and type 2 is int32.
The first format always has the channels `X` (float32, mm), `Y` (float32, mm), `F` (float32, no unit) and `T` (int32, ms), with `(p1, p2, p3) = (1000, 1000, 3)`.
The second format, present on 9 pages of 5 notebooks, has only `X` and `Y`, with `(p1, p2, p3) = (1000, 0, 0xFFFFFFFF)`.
`p1` and `p2` are the resolutions used by compressed records of the first format (**verified** for the first format).

The layout describes uncompressed records: value `i` of a channel starts at byte `block * n + i * stride + offset` of the record data, where `n` is the number of points (**verified**).
For the first format this gives `X Y X Y ...` interleaved, then all `F`, then all `T`.

### Stroke records

Each record starts with `u32 flags`.
Across all samples there are 11240 compressed, 3582 uncompressed and 5224 erased records.

**Erased** (`flags = 0xFFFFFFFF`): no further data (**verified**).
The record keeps its index, so tag ranges after it stay valid.

**Compressed** (`flags = 0x80000000`):

```
u64 timestamp
f32 x0, f32 y0           first point, mm
u16 unknown              2063 to 17500 in the samples
u32 unknown              3145 in every record
u32 n                    number of points (6 to 946 in the samples)
i16 dx[n], i16 dy[n]     dx[0] = dy[0] = 0
u8  f[n]                 force
```

Point `i` is `x0 + 2 * (dx[0] + ... + dx[i]) / p1` mm, and the same for `y` with `p2`.
The factor 2 is not stored in the file.
It was fitted against the PDF export of `test_kobo` (`validation/compare_with_pdf.py`): the fit gives 2.0021, and after the fit the median distance from the points to the inked pixels is 0 px for all 16 strokes (**verified**).
The deltas are rounded multiples of 42.33 units, that is of 84.67 µm = 1/300 inch, the screen pixel pitch.

The force byte is the pen pressure scaled to [0, 1]: `F = f / 255` (**verified**).
In notebook F the fountain pen and calligraphic strokes are uncompressed records with float `F` between 0.24 and 1.0, and their first values 0.24 and 0.30 equal the bytes 61 and 77 of the compressed records of `test_kobo` divided by 255.
`F` is 0 for felt pens and highlighters.

**Uncompressed** (`flags = 0`):

```
u64 timestamp
u32 unknown (3145), u32 n
point data laid out as described by the first format (16 bytes per point)
```

75% of the uncompressed records have 2 points (pen taps), but some have up to 717 points.
Of the 816 uncompressed records with at least 6 points, 806 have time steps that vary by more than 20 ms within the stroke, and 4 have all times equal to 0.
Hence the writer probably compresses only regularly sampled strokes, and the `u16` of compressed records could be the sampling interval in µs (**hypothesis**).

**Second format** (`flags = 1`, only in the `"Text Document"` sample notebook E): not decoded.
The first such record holds float32 values followed by a stroke range; it is probably related to the converted text (**hypothesis**).

### Timestamps

The `u64` timestamps increase with the stroke order.
In `test_kobo` they span 104.19 s, while the page metadata reports 129.9 s between creation and last modification.
They are therefore consistent with microseconds and not with milliseconds or nanoseconds (**hypothesis**); the origin is unknown.

### Transforms

After the strokes comes a list of affine transforms, terminated by a `u32 0`:

```
(u32 range count > 0, range*, f64 a, b, c, d, e, f)*  u32 0
```

A transform moves the strokes of its ranges, as `x' = a x + b y + c`, `y' = d x + e y + f`.
It appears when a selection is moved: 20 of the 21 transforms in the samples are pure translations, and the remaining one has `a = e = 1.0000001`.
In notebook A and notebook D, every point of the moved strokes lies on ink in the PDF after the transform is applied (**verified**, `validation/check_pages.py`).
At the original position the share of points on ink drops to 0.000 in notebook A page 2 and to 0.126 in notebook D page 2.
All transform ranges cover whole strokes.
The order of application when several transforms cover the same stroke is unknown; the reader applies them in file order.

### Tags

```
u32 tag count, u8 0 (only if the count is not 0)
tag:     str name
         u32 range count, range*
         str payload
         u32 kind, u32 id, u32 extra
range:   cursor from, cursor to
cursor:  u8 kind, u8 fraction, u16 point, u32 stroke
trailer: not decoded; it always ends with fe 00 00 08 followed by 11 zero bytes
```

A range covers the strokes from `from.stroke` to `to.stroke`.
The cursor kind tells where the range starts or ends on its stroke:

| kind | meaning |
|------|---------|
| 3 | start of the stroke |
| 5 | end of the stroke (fraction 0xFF, point = last point) |
| 7 | start inside the stroke |
| 1 | end inside the stroke |

For kinds 1 and 7 the position is `point + fraction / 256` (**hypothesis**: the divisor could be 255; the reader interpolates linearly between points).

Tags found in the samples, with their `kind` field:

| name | kind | payload | meaning |
|------|------|---------|---------|
| `.STYLE` | 12 | inline CSS | style of the covered strokes |
| `LAYOUT_STROKES` | 11 | empty | visible parts of the strokes |
| `active-pen-input` | 12 | empty | all strokes |
| `INPUT` | 100, 101, 103, 105 | empty | input of a recognizer |
| `TEXT_STROKES`, `NON_TEXT_STROKES`, `TEXT_LINE`, `TEXT_BLOCK`, `FROZEN_STROKES` | 103 | | text recognizer |
| `CHAR`, `WORD`, `TEXT` | 100 | | recognized text |
| `DIAGRAM`, `DIAGRAM_ERASURE_SURVIVORS`, `DIAGRAM_RECO_PENDING`, `DIAGRAM_SESSION_PENDING`, `SET_AS_SHAPE` | 0 | JSON or empty | diagram recognizer |
| `SHAPE`, `PRIMITIVE` | 101 | | recognized shapes |

`LAYOUT_STROKES` decides what is drawn.
Partial erasing leaves gaps between its ranges inside a stroke, while erasing a whole stroke turns its record into an erased record.
In the five PDF exports, every point of the visible parts computed this way lies within 3 px of ink, on all 27 pages with strokes (**verified**, `validation/check_pages.py`).
An overlay of a partially erased stroke of notebook B page 7 shows that the excluded part is absent from the PDF (**verified** by eye).

### Styles

A stroke can be covered by several `.STYLE` tags, whose declarations add up in file order.
With this rule every one of the 14822 strokes in the decoded samples has a pen declaration, while keeping only the last tag leaves one on 434 strokes (**verified**).
A pen style looks like

```
"-myscript-pen-brush: FountainPen; -myscript-pen-width: 10; color: #fbbc0566;"
```

and the text recognizer adds declarations such as `line-height: 1.500000` and `font-size: 4.960938`.
The brushes seen are `FeltPen`, `FountainPen`, `CalligraphicQuill` and `CalligraphicBrush`.
Highlighters are fountain pens of width 10 with a color alpha of 0x66 (**verified**: the PDF colors equal the CSS color blended with white at alpha 0x66/0xFF).
A stroke without a pen declaration would presumably use the `.smartpen` rule of `style.css` (`color: #000000ff; -myscript-pen-width: 0.625`), but no such stroke occurs in the samples (**hypothesis**).

## Coordinates

Stroke coordinates are in mm from the top-left corner of the page, with `y` pointing down (**verified**: the fit maps the page width to the image width within 0.02%, with offsets below 1.4 px at 23.17 px/mm).

## Rendered widths

Widths were measured on the PDF exports of `test_kobo` (firmware 4.42) and notebook F (firmware 4.45, a pressure test) with `validation/pressure_widths.py`.
The local width is the color coverage integrated along the normal to the stroke, and it is reported as a multiple of `-myscript-pen-width`.
Points within 10 samples of either end are skipped.

1. Felt pen: 0.83 times the pen width, independent of `F` (which is 0) and equal in both files (**verified**).
2. Fountain pen: proportional to `F`.
   In notebook F, width / (`F` pen width) is between 0.725 and 0.735 in every `F` interval from 0.3 to 1.0 (**verified**).
   In `test_kobo`, where `F` is about 0.30, the same ratio is between 0.48 and 0.52.
3. Highlighter (fountain pen of width 10, `F` = 0): 0.80 times the pen width in notebook F and 0.47 in `test_kobo`.
4. Calligraphic quill and brush: the width also depends on the stroke direction, so a ratio to `F` is not meaningful.

The factor of fountain pens and highlighters differs between the two files by 1.45 and 1.69 respectively, while felt pens agree.
Hence the difference is not a scale error of the export.
The two files differ in firmware (4.42 against 4.45) and in pen speed: the fountain pen strokes of `test_kobo` move about 0.9 mm per sample, those of notebook F about 0.05 mm per sample.
Within a single stroke the width does not change with speed, but each stroke spans only a narrow range of speeds, so neither cause can be excluded (**open**).
The unit of `-myscript-pen-width` and the exact width model are unknown.

## Open questions

1. `"Text Document"` pages: records of the second point format and the converted text in `page.bdom`.
2. Background `Grid2`: line color and the exact offset of the lines; other templates.
3. Width of fountain pens and highlighters: the factor that differs between firmware 4.42 and 4.45 samples (speed or firmware).
4. The meaning of the `u16` and of the constant 3145 in stroke records, and of the tag trailer.
5. The order of overlapping transforms.
6. Notebooks from the Nebo app or from other Kobo models (different `dpi` and `geometry`).
