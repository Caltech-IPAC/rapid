"""A field's sky cell, and the rule that the pipeline makes no table.

The tables divided by sky (``database/schema.sql``) file a row under its
field's cell. Contracts: the cell is the level-8 HEALPix cell holding the
field's centre; a detector's worth of neighbouring fields is in a few cells; no
code of the package sends a statement that makes a table.
"""

from __future__ import annotations

import re
from pathlib import Path

import healpy as hp
import pytest

from rapidpipe.products.spatial import sky_cell, sky_cells
from rapidpipe.science.spatial import field_center, field_neighbours

PACKAGE = Path(__file__).resolve().parents[2] / "rapidpipe"


@pytest.mark.parametrize("field", [1, 800000, 3145729, 6291458])
def test_a_field_s_cell_holds_its_centre(field):
    assert sky_cell(field) == hp.ang2pix(256, *field_center(field), nest=True, lonlat=True)


def test_a_field_and_its_neighbours_are_in_a_few_cells_each_named_once():
    near = [866087, *field_neighbours(866087)]
    cells = sky_cells(near + near)
    assert cells == sorted({sky_cell(f) for f in near}) and 1 <= len(cells) <= 4


def test_no_code_of_the_package_makes_a_table():
    making = re.compile(r"\b(?:CREATE\s+(?:\w+\s+)?TABLE|ALTER\s+TABLE|SELECT\s+create_\w+)\b", re.I)
    assert making.search("CREATE TEMP TABLE x") and making.search("SELECT create_field_child(1)")
    assert [str(p) for p in PACKAGE.rglob("*.py") if making.search(p.read_text())] == []
