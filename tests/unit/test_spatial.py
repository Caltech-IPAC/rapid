"""Tests for rapidpipe.science.spatial: no database, no I/O.

Each derivation is checked against the legacy formula computed inline
with healpy/math directly, not by importing the legacy script (which
pulls in boto3, database connection modules and S3 access this test
suite must not depend on).
"""

from __future__ import annotations

import math

import healpy as hp
import numpy as np
import pytest

from database.modules.utils.roman_tessellation_db import RomanTessellationClosedForm
from rapidpipe.science import spatial

_POSITIONS = [
    (269.45, -28.77),
    (10.0, 45.0),
    (350.0, -60.0),
]


@pytest.mark.parametrize("ra,dec", _POSITIONS)
def test_healpix_indexes_match_legacy_formula(ra, dec):
    expected_hp6 = int(hp.ang2pix(64, ra, dec, nest=True, lonlat=True))
    expected_hp9 = int(hp.ang2pix(512, ra, dec, nest=True, lonlat=True))
    hp6, hp9 = spatial.healpix_indexes(ra, dec)
    assert hp6 == expected_hp6
    assert hp9 == expected_hp9


@pytest.mark.parametrize("ra,dec", _POSITIONS)
def test_unit_vector_matches_legacy_formula(ra, dec):
    alpha = math.radians(ra)
    delta = math.radians(dec)
    expected = (
        math.cos(delta) * math.cos(alpha),
        math.cos(delta) * math.sin(alpha),
        math.sin(delta),
    )
    actual = spatial.unit_vector(ra, dec)
    for e, a in zip(expected, actual):
        assert a == pytest.approx(e, abs=1e-12)


@pytest.mark.parametrize("ra,dec", _POSITIONS)
def test_unit_vector_is_unit_length(ra, dec):
    x, y, z = spatial.unit_vector(ra, dec)
    assert x * x + y * y + z * z == pytest.approx(1.0, abs=1e-9)


def test_tessellation_field_matches_closed_form():
    ra, dec = _POSITIONS[0]
    expected = RomanTessellationClosedForm().get_rtid(ra, dec)
    assert spatial.tessellation_field(ra, dec) == expected


# ======================================================================
# radec_index / index_to_radec: legacy AstroObjects id packing
# (modules/utils/rapid_pipeline_subs.py:2799-2808).
# ======================================================================

#: 1/3300 arcsecond, i.e. one packing unit on either axis -- the coarsest
#: precision radec_index/index_to_radec can preserve through a round trip.
_RADEC_INDEX_UNIT_DEG = 1.0 / (3300 * 3600)


def test_radec_index_known_value():
    # Computed by hand from the packed-integer formula itself (not via
    # spatial.radec_index): ra_units = round(10.0 * 11_880_000) =
    # 118_800_000; dec_units = round((45.0 + 90.0) * 11_880_000) =
    # 1_603_800_000; index = 118_800_000 * 2_138_400_001 + 1_603_800_000.
    assert spatial.radec_index(10.0, 45.0) == 254041921722600000


@pytest.mark.parametrize("ra,dec", [
    (269.45, -28.77),
    (10.0, 45.0),
    (350.0, -60.0),
    (0.0, 0.0),
    (0.0001, 0.0),
    (359.999, 0.0),
    (0.0, 90.0),
    (0.0, -90.0),
    (180.0, 89.999),
    (180.0, -89.999),
])
def test_radec_index_round_trips_through_index_to_radec(ra, dec):
    idx = spatial.radec_index(ra, dec)
    ra_back, dec_back = spatial.index_to_radec(idx)
    assert float(ra_back) == pytest.approx(ra, abs=_RADEC_INDEX_UNIT_DEG)
    assert float(dec_back) == pytest.approx(dec, abs=_RADEC_INDEX_UNIT_DEG)


def test_radec_index_accepts_array_input():
    ra = np.array([269.45, 10.0, 350.0])
    dec = np.array([-28.77, 45.0, -60.0])
    idx = spatial.radec_index(ra, dec)
    assert idx.dtype == np.int64
    for i, (r, d) in enumerate(zip(ra, dec)):
        assert idx[i] == spatial.radec_index(float(r), float(d))

    ra_back, dec_back = spatial.index_to_radec(idx)
    for i, (r, d) in enumerate(zip(ra, dec)):
        assert float(ra_back[i]) == pytest.approx(r, abs=_RADEC_INDEX_UNIT_DEG)
        assert float(dec_back[i]) == pytest.approx(d, abs=_RADEC_INDEX_UNIT_DEG)


# ======================================================================
# field_neighbours / field_center: thin wrappers over
# RomanTessellationClosedForm, crossmatch stage 2's tile geometry.
# ======================================================================

_SAMPLE_RTID = RomanTessellationClosedForm().get_rtid(*_POSITIONS[0])


def test_field_neighbours_excludes_self():
    neighbours = spatial.field_neighbours(_SAMPLE_RTID)
    assert all(isinstance(n, int) for n in neighbours)
    assert _SAMPLE_RTID not in neighbours


def test_field_neighbours_matches_closed_form():
    expected = [int(n) for n in
                RomanTessellationClosedForm().get_all_neighboring_rtids(_SAMPLE_RTID)]
    assert spatial.field_neighbours(_SAMPLE_RTID) == expected


def test_field_neighbours_is_symmetric():
    neighbours = spatial.field_neighbours(_SAMPLE_RTID)
    for neighbour in neighbours:
        assert _SAMPLE_RTID in spatial.field_neighbours(neighbour)


def test_field_center_in_range_and_matches_closed_form():
    ra, dec = spatial.field_center(_SAMPLE_RTID)
    assert 0.0 <= ra < 360.0
    assert -90.0 <= dec <= 90.0

    expected = RomanTessellationClosedForm()
    expected.get_center_sky_position(_SAMPLE_RTID)
    assert ra == pytest.approx(expected.ra0)
    assert dec == pytest.approx(expected.dec0)


def test_field_center_round_trips_through_tessellation_field():
    ra, dec = spatial.field_center(_SAMPLE_RTID)
    assert spatial.tessellation_field(ra, dec) == _SAMPLE_RTID


_LEGACY_OVERLAPPING_FIELDS = [4658171, 4658172, 4658173, 4662267, 4662268, 4662269]


def test_overlapping_fields_port_matches_frozen_legacy_values():
    crval1, crval2 = 269.45, -28.77
    crpix1, crpix2 = 2044.0, 2044.0
    cd11, cd12 = -3.0556e-5, 0.0
    cd21, cd22 = 0.0, 3.0556e-5
    naxis1, naxis2 = 4088, 4088

    actual = spatial.overlapping_fields(
        crval1, crval2, crpix1, crpix2, cd11, cd12, cd21, cd22, naxis1, naxis2)
    assert actual == _LEGACY_OVERLAPPING_FIELDS
