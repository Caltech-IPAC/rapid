"""Tests for rapidpipe.science.load.catalogs: HEALPix, tessellation ids, the source set and its prefilters."""

from __future__ import annotations


import healpy as hp
import numpy as np
import pytest

from database.modules.utils.roman_tessellation_db import RomanTessellationClosedForm
from astropy.table import Table

from rapidpipe.science.load import catalogs


def test_healpix_is_nested_lonlat_at_levels_6_and_9():
    hp6, hp9 = catalogs.healpix_arrays(Table({"ra": [269.45], "dec": [-28.77]}))
    assert hp6[0] == hp.ang2pix(64, 269.45, -28.77, nest=True, lonlat=True)
    assert hp9[0] == hp.ang2pix(512, 269.45, -28.77, nest=True, lonlat=True)


def test_tessellation_ids_match_the_per_row_lookup():
    ra = np.array([0.0, 90.0, 269.45, 359.99])
    dec = np.array([0.0, 45.0, -28.77, -89.9])
    closed = RomanTessellationClosedForm()
    assert list(catalogs.tessellation_ids(ra, dec)) == [closed.get_rtid(r, d) for r, d in zip(ra, dec)]


def test_source_set_keeps_the_brightest_inside_the_bounds_and_zero_keeps_all():
    import pyarrow as pa

    from rapidpipe.science.load.catalogs import source_set

    names = [name for name, _ in catalogs.CATALOG_COLUMNS]
    rows = {name: [1.0, 1.0, 1.0, 1.0] for name in names}
    rows.update(id=[1, 2, 3, 4], ra=[10.0] * 4, dec=[-5.0] * 4,
                x_fit=[5.0, 6.0, 7.0, 99.9],        # the fourth is off a 10-pixel image
                flux_fit=[10.0, 50.0, 30.0, 500.0], flux_err=[1.0, 1.0, 1.0, 1.0])
    key = {"dataset": "D", "expid": 1, "sca": 2, "fid": 3}
    table, candidates = source_set(pa.table(rows), key, 7, 60000.0, 10, 10, max_sources=2)
    assert candidates == 3
    assert table.column("sid").to_pylist() == [2, 3]
    assert set(table.column("pid").to_pylist()) == {7}
    everything, _ = source_set(pa.table(rows), key, 7, 60000.0, 10, 10, max_sources=-1)
    assert sorted(everything.column("sid").to_pylist()) == [1, 2, 3]   # -1: no cap
    none, kept = source_set(pa.table(rows), key, 7, 60000.0, 10, 10, max_sources=0)
    assert none.num_rows == 0 and kept == 3                            # 0 keeps none
    for bad in (-2, 1.5, True):
        with pytest.raises(ValueError, match="max_sources"):
            source_set(pa.table(rows), key, 7, 60000.0, 10, 10, max_sources=bad)


def test_source_set_carries_the_pixel_columns_null_where_the_catalog_has_none():
    import pyarrow as pa

    from rapidpipe.science.load.catalogs import source_set

    names = [name for name, _ in catalogs.CATALOG_COLUMNS]
    rows = {name: [1.0, 1.0] for name in names}
    rows.update(id=[1, 2], ra=[10.0] * 2, dec=[-5.0] * 2, x_fit=[5.0, 6.0],
                flux_fit=[50.0, 10.0], flux_err=[1.0, 1.0])
    key = {"dataset": "D", "expid": 1, "sca": 2, "fid": 3}
    measured = pa.table({**rows, "sumrat": [0.8, np.nan], "nneg": [3.0, np.nan], "nbad": [0.0, np.nan]})
    table, _ = source_set(measured, key, 7, 60000.0, 10, 10, max_sources=-1)
    assert [table.column(c).to_pylist() for c in ("sid", "sumrat", "nneg", "nbad")] == [
        [1, 2], [0.8, None], [3, None], [0, None]]
    older, _ = source_set(pa.table(rows), key, 7, 60000.0, 10, 10, max_sources=-1)
    assert [older.column(c).null_count for c in ("sumrat", "nneg", "nbad")] == [2, 2, 2]


def test_source_set_loads_the_score_as_rb_and_the_label_as_rblabel_null_where_unscored():
    import pyarrow as pa

    from rapidpipe.science.load.catalogs import source_set

    rows = {name: [1.0, 1.0] for name, _ in catalogs.CATALOG_COLUMNS}
    rows.update(id=[1, 2], ra=[10.0] * 2, dec=[-5.0] * 2, x_fit=[5.0, 6.0],
                flux_fit=[50.0, 10.0], flux_err=[1.0, 1.0])
    key = {"dataset": "D", "expid": 1, "sca": 2, "fid": 3}
    scored = pa.table({**rows, "rb_score": [0.75, np.nan],
                       "rb_label": pa.array([1, -1], pa.int16())})
    table, _ = source_set(scored, key, 7, 60000.0, 10, 10, max_sources=-1)
    assert [table.column(c).to_pylist() for c in ("sid", "rb", "rblabel")] == [
        [1, 2], [0.75, None], [1, -1]]
    zogy, _ = source_set(pa.table(rows), key, 7, 60000.0, 10, 10, max_sources=-1)
    assert [zogy.column(c).null_count for c in ("rb", "rblabel")] == [2, 2]


def _prefilter_rows(x_fit, sumrat, flux_fit):
    import pyarrow as pa

    n = len(x_fit)
    rows = {name: [5.0] * n for name, _ in catalogs.CATALOG_COLUMNS}
    rows.update(id=list(range(1, n + 1)), ra=[10.0] * n, dec=[-5.0] * n, x_fit=x_fit,
                flux_fit=flux_fit, flux_err=[1.0] * n, sumrat=sumrat)
    return pa.table(rows)


KEY = {"dataset": "D", "expid": 1, "sca": 2, "fid": 3}


def test_the_prefilter_keeps_sumrat_above_the_threshold_and_drops_at_or_below_or_null():
    rows = _prefilter_rows([5.0] * 4, [0.41, 0.4, None, 0.1], [40.0, 30.0, 20.0, 10.0])
    table, candidates = catalogs.source_set(rows, KEY, 7, 60000.0, 10, 10, max_sources=-1,
                                            sumrat_prefilter_threshold=0.4)
    assert table.column("sid").to_pylist() == [1] and candidates == 1


def test_the_prefilter_drops_a_source_within_2_px_of_the_edge():
    # zero-based, 10 pixels: nearest pixels 1, 2, 7 and 8; 2 and 7 are the last kept
    rows = _prefilter_rows([1.4, 1.6, 7.4, 7.6], [0.9] * 4, [40.0, 30.0, 20.0, 10.0])
    table, _ = catalogs.source_set(rows, KEY, 7, 60000.0, 10, 10, max_sources=-1,
                                   sumrat_prefilter_threshold=0.4)
    assert table.column("sid").to_pylist() == [2, 3]


def test_the_prefilter_runs_before_the_cap():
    rows = _prefilter_rows([5.0] * 3, [0.1, 0.9, 0.9], [40.0, 30.0, 20.0])
    table, _ = catalogs.source_set(rows, KEY, 7, 60000.0, 10, 10, max_sources=1,
                                   sumrat_prefilter_threshold=0.4)
    assert table.column("sid").to_pylist() == [2]


def test_the_sources_prefilter_is_its_own_table_or_an_older_bodys_sumrat_alone():
    shared = {"sumrat_prefilter_threshold": 0.7, "rb_prefilter_threshold": 0.2,
              "snr_prefilter_threshold": 9.0}
    assert catalogs.sources_prefilter(
        {"sources_database_prefilter": {"sumrat_prefilter_threshold": 0.3,
                                        "rb_prefilter_threshold": 0.0, "snr_prefilter_threshold": ""},
         "xsources_database_prefilter": shared}) == {
        "sumrat_prefilter_threshold": 0.3, "rb_prefilter_threshold": 0.0, "snr_prefilter_threshold": None}
    assert catalogs.sources_prefilter({"database_prefilter": shared}) == {   # one table for both catalogs
        "sumrat_prefilter_threshold": 0.7, "rb_prefilter_threshold": None, "snr_prefilter_threshold": None}
    with pytest.raises(ValueError, match="sources_database_prefilter. rb_prefilter_threshold"):
        catalogs.sources_prefilter({"sources_database_prefilter": {"rb_prefilter_threshold": "0.0"}})


def test_the_rb_and_snr_cuts_drop_at_or_below_and_pass_an_unscored_source():
    import pyarrow as pa

    rows = _prefilter_rows([5.0] * 4, [0.9] * 4, [40.0, 30.0, 20.0, 5.0])   # S/N = flux_fit
    rows = rows.append_column("rb_score", pa.array([0.5, 0.0, None, 0.9], pa.float64()))
    table, candidates = catalogs.source_set(rows, KEY, 7, 60000.0, 10, 10, max_sources=-1,
                                            rb_prefilter_threshold=0.0)
    assert table.column("sid").to_pylist() == [1, 3, 4] and candidates == 3   # rb 0.0 cut, null passes
    table, _ = catalogs.source_set(rows, KEY, 7, 60000.0, 10, 10, max_sources=-1,
                                   snr_prefilter_threshold=5.0)
    assert table.column("sid").to_pylist() == [1, 2, 3]                       # S/N 5.0 cut
    table, _ = catalogs.source_set(rows.drop_columns(["rb_score"]), KEY, 7, 60000.0, 10, 10,
                                   max_sources=-1, rb_prefilter_threshold=0.0)
    assert table.num_rows == 4                                                # never scored: none cut
