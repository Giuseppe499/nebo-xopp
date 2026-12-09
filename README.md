# nebo-xopp

Reader for Kobo/MyScript `.nebo` notebooks and a prototype converter to Xournal++ `.xopp`.
The format is described in `docs/nebo-format.md`.

> [!WARNING]
> Most of the code and documentation was written by an LLM, with limited human review.
> The format was reverse engineered from notebooks of a single Kobo Libra Colour (firmware 4.42 and 4.45), and `docs/nebo-format.md` marks which statements are verified.
> The code is provided as-is, without warranty; forks, reviews and fixes are welcome.
> This project is not affiliated with Kobo or MyScript.

## Cloning

Requires [git](https://git-scm.com/) and [uv](https://docs.astral.sh/uv/).

```
git clone https://github.com/Giuseppe499/nebo-xopp.git
cd nebo-xopp
```

## Running

The reader uses only the Python standard library.

```
uv sync
uv run python nebo2xopp.py tests/fixtures/test_kobo.nebo test_kobo.xopp
uv run pytest
uv run ruff check . && uv run ruff format --check .
```

The validation script compares the decoded strokes with the PDF exported by the Kobo and writes `validation/results.csv`.
The PDF is not in the repository; Kobo notebooks and their exports go in `data/`, which git ignores.

```
uv run --with numpy --with scipy --with pillow --with pymupdf \
    python validation/compare_with_pdf.py data/test_kobo.nebo data/test_kobo.pdf
```

## Structure

- `nebo.py`: decoder for the archive, the BDOM binary XML and `ink.bink`.
- `nebo2xopp.py`: prototype converter (colors, constant widths and the grid background).
- `tests/`: tests on synthetic records and on `tests/fixtures/test_kobo.nebo`, the sample attached to xournalpp issue #5730.
- `validation/`: comparison with the Kobo PDF export.

## License

Licensed under the GNU Affero General Public License, version 3 or (at your option) any later version; see `LICENSE`.
