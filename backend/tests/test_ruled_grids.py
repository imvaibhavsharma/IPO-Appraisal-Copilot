"""The table finder in its helper process: the same answer as in this one, and a page that crashes it."""

import logging
import sys

import pymupdf
import pytest
from app.pipeline.s2_parse import ruled_grids
from app.pipeline.s2_parse.ruled_grids import RuledGrids, find_grids
from app.pipeline.s2_parse.tables import extract_tables

from tests.test_tables import statement_pdf

# A helper that ends, as a crash does, when it is asked for page 1 (with the layout step, or in any way), and otherwise
# is the real one.
CRASHING = """
import os, runpy, sys, pymupdf
real = pymupdf.Page.find_tables
def find_tables(page, **kw):
    if page.number == 1 and ({always} or kw.get("use_layout", True)):
        os._exit(139)
    return real(page, **kw)
pymupdf.Page.find_tables = find_tables
runpy.run_path({path!r}, run_name="__main__")
"""


def crashing(monkeypatch, always: bool) -> None:
    code = CRASHING.format(always=always, path=ruled_grids.__file__)
    monkeypatch.setattr(RuledGrids, "command", (sys.executable, "-W", "ignore", "-c", code))


def test_the_helper_gives_the_finders_own_answer():
    data = statement_pdf(continued=True)
    with pymupdf.open(stream=data, filetype="pdf") as doc, RuledGrids(data) as grids:
        for i in range(doc.page_count):
            here = find_grids(doc[i])
            assert here and grids.on_page(i) == here


def test_a_page_that_crashes_the_finder_is_read_without_its_layout_step(monkeypatch, caplog):
    data = statement_pdf(continued=True)
    whole = [t.to_dict() for t in extract_tables(data, range(2))]
    crashing(monkeypatch, always=False)
    with caplog.at_level(logging.WARNING):
        assert [t.to_dict() for t in extract_tables(data, range(2))] == whole
    assert [r.getMessage() for r in caplog.records] == [
        "the table finder crashed on page index 1 and is asked again without its layout step"]


def test_a_page_that_crashes_it_twice_has_no_tables_and_the_others_keep_theirs(monkeypatch, caplog):
    data = statement_pdf(continued=True)
    first = [t.to_dict() for t in extract_tables(data, [0])]
    crashing(monkeypatch, always=True)
    with caplog.at_level(logging.WARNING):
        assert [t.to_dict() for t in extract_tables(data, [0, 1])] == first
        with RuledGrids(data) as grids:
            assert grids.on_page(1) == [] and grids.on_page(0)          # a new helper answers the next page
    assert "no tables are read there" in caplog.text


def test_an_error_the_finder_raises_is_raised_here(monkeypatch):
    data = statement_pdf(continued=True)
    with RuledGrids(data) as grids, pytest.raises(RuntimeError, match="page index 99"):
        grids.on_page(99)
