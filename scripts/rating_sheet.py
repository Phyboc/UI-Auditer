#!/usr/bin/env python3
"""Build, collect and merge a blind rating sheet for `scripts/calibrate.py`.

`scripts/calibrate.py` fits the scoring weights to human ratings, but a rating
only calibrates something when the rater did not see the tool's own score. This
script makes that easy:

1. Build a sheet from the pages you want rated. The rows are shuffled and the
   rating column is empty, so nothing from the audit leaks into the sheet.

    .. code-block:: bash

        python scripts/rating_sheet.py --pages pages.json --out sheet-an.csv

2. Give one copy of the sheet to each rater. They open it in any spreadsheet
   program, look at every page as that persona, and write a 0-100 score in the
   `rating` column.

3. Merge the filled sheets. Each page's rating becomes the mean across raters,
   and the script reports how far apart they were.

    .. code-block:: bash

        python scripts/rating_sheet.py --sheet sheet-an.csv --sheet sheet-bo.csv \\
            --out ratings.json

The result is the file `scripts/calibrate.py --ratings` takes.

The pages file is a JSON list, one row per page and persona:

    [
      {"url": "https://example.com", "persona": "elderly"},
      {"url": "https://example.com/pricing", "persona": "corporate"}
    ]

Use 20-30 pages and 100+ rows across the personas you care about. Nothing here
invents ratings, and nothing here scores a page.

Usage:

    python scripts/rating_sheet.py --pages pages.json --out sheet.csv
    python scripts/rating_sheet.py --sheet a.csv --sheet b.csv --out ratings.json
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ui_auditer.calibration import (  # noqa: E402
    SHEET_COLUMNS,
    build_sheet,
    merge_sheets,
)
from ui_auditer.scorer import load_all_personas  # noqa: E402


def read_pages(path: Path) -> list[dict]:
    """Read the pages file: a JSON list of {url, persona} objects."""
    try:
        pages = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SystemExit(f"No pages file at {path}") from None
    except json.JSONDecodeError as exc:
        raise SystemExit(f"{path} is not valid JSON: {exc}") from None

    if isinstance(pages, dict):
        pages = pages.get("pages", [])
    if not isinstance(pages, list) or not pages:
        raise SystemExit(f"{path} must hold a non-empty list of pages.")
    return pages


def read_sheet(path: Path) -> list[dict]:
    """Read a filled sheet, checking the header names before the values."""
    try:
        with path.open(newline="", encoding="utf-8-sig") as handle:
            reader = csv.DictReader(handle)
            fields = [name.strip() for name in (reader.fieldnames or [])]
            missing = [column for column in SHEET_COLUMNS if column not in fields]
            if missing:
                raise SystemExit(
                    f"{path} is missing the column(s): {', '.join(missing)}. "
                    f"Wait for {', '.join(SHEET_COLUMNS)}."
                )
            return [
                {column: row.get(column, "") for column in SHEET_COLUMNS} for row in reader
            ]
    except FileNotFoundError:
        raise SystemExit(f"No sheet at {path}") from None


def write_sheet(path: Path, rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=SHEET_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


def build(args) -> int:
    pages = read_pages(Path(args.pages))
    try:
        rows = build_sheet(pages, load_all_personas(), seed=args.seed)
    except ValueError as exc:
        raise SystemExit(str(exc)) from None

    write_sheet(Path(args.out), rows)
    personas = sorted({row["persona"] for row in rows})
    print(f"Wrote {args.out}: {len(rows)} rows, personas {', '.join(personas)}")
    print("Rows are shuffled and the rating column is empty.")
    print("Give one copy to each rater, and do not show them an audit report.")
    return 0


def collect(args) -> int:
    sheets = [read_sheet(Path(path)) for path in args.sheet]
    try:
        ratings, report = merge_sheets(sheets)
    except ValueError as exc:
        raise SystemExit(str(exc)) from None

    Path(args.out).write_text(json.dumps(ratings, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {args.out}: {report['rows']} rows from {report['raters']} rater(s)")
    print(
        f"Rater disagreement: mean {report['mean_spread']:.1f} points, "
        f"largest {report['max_spread']:.1f}."
    )
    if report["mean_spread"] > 20:
        print("warning: raters differ by more than 20 points on average; "
              "check that they used the same persona description.")
    if report["rows"] < 100:
        print(f"note: {report['rows']} rows is below the 100+ a fit needs.")
    print("Next: python scripts/calibrate.py --ratings " + args.out)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--pages", metavar="PATH",
                        help="JSON list of {url, persona} rows to rate.")
    parser.add_argument("--sheet", action="append", default=[], metavar="PATH",
                        help="A filled sheet. Repeat it once per rater.")
    parser.add_argument("--out", required=True, metavar="PATH",
                        help="Sheet to write (--pages) or ratings file to write (--sheet).")
    parser.add_argument("--seed", type=int, default=0,
                        help="Shuffle seed for --pages. The same seed gives the same order.")
    args = parser.parse_args()

    if bool(args.pages) == bool(args.sheet):
        parser.error("give either --pages (build a sheet) or --sheet (merge filled ones)")
    return build(args) if args.pages else collect(args)


if __name__ == "__main__":
    sys.exit(main())
