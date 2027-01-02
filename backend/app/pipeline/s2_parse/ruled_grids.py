"""
PyMuPDF's ruled grids of one PDF, found in a helper process, because its table finder can crash.

The finder's layout step ends the whole process on some pages (an access violation in native code: DEE Development's
RHP, two pages of 508), which Python cannot catch: it took the web server down with it. So the finder runs in a
helper that only opens the PDF and answers page by page:

- a page that ends the helper is asked again, in a new one, without the layout step, which finds the same rules;
- a page that ends that one too has no grids: it is logged, and its values stay Not available;
- every other page gets exactly what the finder returns in this process (numbers travel as JSON, which is exact).

The helper imports only PyMuPDF, is started for the first page asked for and ends with the `with` block. The PDF goes
through its standard input, never through a file.

Inputs:   PDF bytes, page indexes
Outputs:  Grid per ruled table: box, counts, row boxes, cell boxes (display coordinates)
Tests:    tests/test_ruled_grids.py: the same grids as in this process; a page that ends the helper, once and twice
Design:   docs/design.md §4.2
Status:   done (see docs/file-ownership.md)
"""

import json
import logging
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType

log = logging.getLogger(__name__)
Box = tuple[float, float, float, float]


@dataclass(frozen=True)
class GridRow:
    bbox: Box


@dataclass(frozen=True)
class Grid:
    bbox: Box
    row_count: int
    col_count: int
    cells: list[Box]
    rows: list[GridRow]


def find_grids(page, layout: bool = True) -> list[Grid]:
    """The finder's answer for one open page, in this process."""
    found = page.find_tables(strategy="lines", **({} if layout else {"use_layout": False})).tables
    return [Grid(tuple(t.bbox), t.row_count, t.col_count, [tuple(c) for c in t.cells if c],
                 [GridRow(tuple(r.bbox)) for r in t.rows]) for t in found]


class RuledGrids:
    """`with RuledGrids(pdf) as grids: grids.on_page(3)`."""

    command = (sys.executable, "-I", "-W", "ignore", str(Path(__file__).resolve()))

    def __init__(self, data: bytes) -> None:
        self._data = data
        self._helper: subprocess.Popen | None = None

    def __enter__(self) -> "RuledGrids":
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, tb: TracebackType | None) -> None:
        self._stop()

    def on_page(self, index: int) -> list[Grid]:
        for layout in (True, False):
            answer = self._ask(index, layout)
            if answer is not None:
                return [Grid(tuple(t["bbox"]), t["row_count"], t["col_count"], [tuple(c) for c in t["cells"]],
                             [GridRow(tuple(r)) for r in t["rows"]]) for t in answer]
            log.warning("the table finder crashed on page index %d %s", index,
                        "and is asked again without its layout step" if layout else "again: no tables are read there")
        return []

    def _ask(self, index: int, layout: bool) -> list[dict] | None:
        """The helper's answer, or None if it ended without one. An error the finder raises is raised here too."""
        if self._helper is None:
            self._helper = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=subprocess.DEVNULL)
            self._send(len(self._data).to_bytes(8, "big") + self._data)
        self._send(json.dumps([index, layout]).encode() + b"\n")
        line = self._helper.stdout.readline()
        if not line:
            self._stop()
            return None
        answer = json.loads(line)
        if "error" in answer:
            raise RuntimeError(f"table finder, page index {index}: {answer['error']}")
        return answer["tables"]

    def _send(self, message: bytes) -> None:
        try:
            self._helper.stdin.write(message)
            self._helper.stdin.flush()
        except OSError:
            pass                                          # it has ended: reading its answer says so

    def _stop(self) -> None:
        helper, self._helper = self._helper, None
        if helper is not None:
            helper.kill()
            helper.stdout.close()
            try:
                helper.stdin.close()
            except OSError:
                pass
            helper.wait()


def main() -> None:
    import os

    import pymupdf

    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)                                         # whatever the library prints is not an answer
    source = sys.stdin.buffer
    doc = pymupdf.open(stream=source.read(int.from_bytes(source.read(8), "big")), filetype="pdf")
    for line in source:
        index, layout = json.loads(line)
        try:
            answer = {"tables": [{"bbox": g.bbox, "row_count": g.row_count, "col_count": g.col_count, "cells": g.cells,
                                  "rows": [r.bbox for r in g.rows]} for g in find_grids(doc.load_page(index), layout)]}
        except Exception as e:  # noqa: BLE001 (told to the caller, which raises it)
            answer = {"error": f"{type(e).__name__}: {e}"}
        out.write(json.dumps(answer).encode() + b"\n")
        out.flush()


if __name__ == "__main__":
    main()
