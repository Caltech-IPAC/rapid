"""rapidpipe.science.difference.xsources: dev's xsources, its extra columns and its loader's cuts.

The fixture ``tests/fixtures/difference/xsources_sextractor.txt`` is a real
SExtractor ``ASCII_HEAD`` catalog, made with ``cdf/rapidSexParamsDiffImage.inp``
and dev's apertures from :func:`image` (four Gaussian sources and the noise
SExtractor found, its WCS straddling RA 0). Its five rows, one-based:
1 noise (S/N 1.4), 2 at (101.3, 101.3), 3 at (61.1, 91.3) beside the pixel
:func:`image` may blank, 4 at (31.3, 41.6), 5 at (81.8, 21.3).
"""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pytest

from rapidpipe.science.difference import xsources
from rapidpipe.stages.packet import XSOURCE_COLUMNS

REPO = Path(__file__).resolve().parents[2]
CATALOG = REPO / "tests" / "fixtures" / "difference" / "xsources_sextractor.txt"
SIGMA = 1.1
TRUTH = ((30.3, 40.6, 500.0), (80.8, 20.2, 150.0), (60.0, 90.4, 60.0), (100.5, 100.5, 30.0))
KEY = {"dataset": "D", "expid": 7, "sca": 8, "fid": 1}


def image() -> np.ndarray:
    """The synthetic difference image the fixture catalog was measured on (zero-based truth)."""
    rng = np.random.default_rng(7)
    yy, xx = np.mgrid[:120, :120]
    data = rng.normal(0.0, 1.0, (120, 120))
    for x, y, f in TRUTH:
        data += f * np.exp(-((xx - x) ** 2 + (yy - y) ** 2) / (2 * SIGMA ** 2)) / (2 * np.pi * SIGMA ** 2)
    return data


def psf() -> np.ndarray:
    yy, xx = np.mgrid[:15, :15]
    stamp = np.exp(-((xx - 7) ** 2 + (yy - 7) ** 2) / (2 * SIGMA ** 2))
    return stamp / stamp.sum()


def settings(**prefilter) -> dict:
    return {"sumrat": {"stamp_size": 5, "filter_size": 3, "lower_median": False},
            "extra_catalog_cols": {"nneg_nbad_stamp_size": 5, "pixel_cols_bkg_box": 32,
                                   "pixel_cols_bkg_filter_size": 3, "photutils_cols_snap_radius": 1,
                                   "photutils_cols_xy_bounds": "", "photutils_cols_fit_shape": [5, 5],
                                   "photutils_cols_num_processes": 1,
                                   "photutils_cols_prefilter_only": True},
            "psfcat_diffimage": {"fwhm": 2.0, "fit_shape": [17, 17], "aperture_radius": 8.0},
            "xsources_database_prefilter": {"sumrat_prefilter_threshold": 0.4, "rb_prefilter_threshold": 0.0,
                                   "snr_prefilter_threshold": 5.0, **prefilter}}


def thresholds(table: dict) -> dict:
    return {k: xsources.threshold(table, f"{k}_prefilter_threshold") for k in ("sumrat", "rb", "snr")}


def schema_columns(table: str) -> list[str]:
    body = re.search(rf"CREATE TABLE {table} \((.*?)\n\)[^;]*;", (REPO / "database/schema.sql").read_text(),
                     re.S).group(1)
    return [m for m in re.findall(r"^\s+(\w+) ", body, re.M) if m not in ("UNIQUE", "job", "cell")]


def test_the_catalog_reads_with_the_vector_columns_named_as_devs_loader_reads_them():
    catalog = xsources.read_catalog(CATALOG)
    assert len(catalog) == 5
    for name, _ in xsources.SEXTRACTOR_COLUMNS:
        assert name in catalog.colnames
    snr = xsources.aperture_snr(catalog)
    assert snr[0] == pytest.approx(3.551375 / 2.564488)


@pytest.mark.parametrize("x, kept", [(0.4999, False), (2.49, False), (2.5, True), (98.4, True),
                                     (98.5, False), (np.nan, False)])
def test_the_position_cut_is_devs(x, kept):
    """On a 100-pixel image: inside [0.5, 100.5] and the nearest pixel from 3 to 98 (2 px margin);
    0.4999 is inside the 1e-4 tolerance but its nearest pixel is 0."""
    assert xsources.positions_within_image([x], [50.0], 100, 100)[0] == kept


def test_the_prefilter_cuts_only_finite_values_at_or_below_their_thresholds():
    sumrat = np.array([0.4, 0.41, np.nan, 0.9, 0.9])
    rb = np.array([0.5, 0.5, 0.5, 0.0, np.nan])
    snr = np.array([10.0, 10.0, 10.0, 10.0, np.inf])
    keep = xsources.prefilter(5, sumrat, rb, snr, sumrat_threshold=0.4, rb_threshold=0.0,
                              snr_threshold=5.0)
    assert keep.tolist() == [False, True, True, False, True]
    assert xsources.prefilter(5, sumrat, rb, snr).all()          # no thresholds, no cuts


def test_extra_columns_fit_only_the_sources_the_prefilter_and_the_image_keep():
    catalog = xsources.read_catalog(CATALOG)
    extra, fitted = xsources.extra_columns(catalog, image(), np.ones((120, 120)), psf(), settings())
    assert fitted == 4                                          # the noise row fails S/N 5
    assert np.isnan(extra["flux_fit"][0]) and np.isfinite(extra["sumrat"][0])
    xw = np.asarray(catalog["XWIN_IMAGE"]) - 1.0
    yw = np.asarray(catalog["YWIN_IMAGE"]) - 1.0
    for x, y, f in TRUTH:
        i = int(np.argmin(np.hypot(xw - x, yw - y)))             # the catalog's nearest source
        assert extra["flux_fit"][i] == pytest.approx(f, rel=0.15)
        assert extra["x_fit"][i] == pytest.approx(x, abs=0.3) and extra["y_fit"][i] == pytest.approx(y, abs=0.3)
        assert extra["sumrat"][i] > 0.4 and extra["snr_fit"][i] > 5
    assert set(xsources.PHOTUTILS_COLUMNS) | {"sumrat", "nneg", "nbad"} <= set(extra)


def test_the_rows_keep_the_fits_zero_based_centroid_and_null_where_not_fitted():
    """decision-xsources-xfit: xfit and yfit are the extra columns' x_fit and y_fit; the noise row,
    kept here with no thresholds but never fitted (S/N under 5), reads null."""
    catalog = xsources.read_catalog(CATALOG)
    extra, _ = xsources.extra_columns(catalog, image(), np.ones((120, 120)), psf(), settings())
    rows, _ = xsources.xsource_rows(catalog, extra, isdiffpos=True, key=KEY, pid=1, mjdobs=1.0,
                                    naxis1=120, naxis2=120,
                                    thresholds={"sumrat": None, "rb": None, "snr": None})
    table = {r["num"]: r for r in xsources.xsources_table([rows]).to_pylist()}
    assert table[1]["xfit"] is None and table[1]["yfit"] is None
    for num in (2, 3, 4, 5):
        i = num - 1
        assert (table[num]["xfit"], table[num]["yfit"]) == pytest.approx((extra["x_fit"][i], extra["y_fit"][i]))
    assert table[4]["xfit"] == pytest.approx(30.3, abs=0.3)                   # zero-based truth
    assert table[4]["x"] == pytest.approx(31.3, abs=0.3)                      # XWIN_IMAGE, one-based
    assert "awinworld" not in table[4] and "bwinworld" not in table[4]


def test_without_prefilter_only_every_source_on_the_image_is_fitted():
    body = settings()
    body["extra_catalog_cols"]["photutils_cols_prefilter_only"] = False
    _, fitted = xsources.extra_columns(xsources.read_catalog(CATALOG), image(), np.ones((120, 120)),
                                       psf(), body)
    assert fitted == 5


def test_a_bad_pixel_in_the_core_sets_dao_flags_and_an_off_image_position_is_nan():
    data = image()
    data[90, 61] = np.nan                                       # beside the third source's peak
    out = xsources.photutils_columns(data, np.ones_like(data), psf(), [60.08, -5.0, np.nan],
                                     [90.29, 3.0, 3.0], fwhm=2.0, fit_shape=(5, 5), aperture_radius=8.0)
    assert out["dao_flags"][0] == 3 and out["n_pixels_fit"][0] == 24
    assert np.isnan([out[c][1] for c in xsources.PHOTUTILS_COLUMNS]).all()
    assert np.isnan([out[c][2] for c in xsources.PHOTUTILS_COLUMNS]).all()


def test_rb_input_carries_the_classifiers_columns_and_devs_flux_err():
    extra = {name: np.array([2.0, np.nan]) for name in xsources.PHOTUTILS_COLUMNS}
    extra["flux_fit"] = np.array([100.0, np.nan])
    extra["snr_fit"] = np.array([20.0, np.nan])
    table = xsources.rb_input(extra)
    from rapidpipe.science.difference.realbogus import CATALOG_COLUMNS
    assert set(CATALOG_COLUMNS.values()) <= set(table.column_names)
    assert table.column("flux_err").to_pylist()[0] == pytest.approx(5.0)
    assert table.column("id").to_pylist() == [0, 1]


def test_the_rows_keep_devs_cuts_and_map_onto_the_xsources_columns():
    catalog = xsources.read_catalog(CATALOG)
    extra, _ = xsources.extra_columns(catalog, image(), np.ones((120, 120)), psf(), settings())
    extra["rb_score"] = np.array([np.nan, 0.0, 0.7, 0.9, 0.6])   # row 2 scored exactly 0
    extra["rb_label"] = np.array([-1.0, 0.0, 1.0, 1.0, 1.0])
    negative = {k: v[3:4] for k, v in extra.items()}
    positive_rows, read = xsources.xsource_rows(
        catalog, extra, isdiffpos=True, key=KEY, pid=11, mjdobs=61348.5, naxis1=120, naxis2=120,
        thresholds=thresholds(settings()["xsources_database_prefilter"]))
    negative_rows, _ = xsources.xsource_rows(
        catalog[3:4], negative, isdiffpos=False, key=KEY, pid=11, mjdobs=61348.5, naxis1=120,
        naxis2=120, thresholds=thresholds(settings()["xsources_database_prefilter"]))
    assert read == 5
    assert sorted(positive_rows["num"].tolist()) == [3, 4, 5]    # 1 fails S/N, 2 fails rb <= 0
    table = xsources.xsources_table([positive_rows, negative_rows])
    assert set(schema_columns("xsources")) == set(xsources.DATABASE_COLUMNS) < set(table.column_names)
    assert [m for m in re.findall(r"s\.(\w+)", XSOURCE_COLUMNS) if m not in (*xsources.DATABASE_COLUMNS, "job")] == []
    assert table.column("xsid").to_pylist() == [1, 2, 3, 4]
    assert table.column("isdiffpos").to_pylist() == [True, True, True, False]
    assert set(table.column("pid").to_pylist()) == {11}
    assert set(table.column("mjdobs").to_pylist()) == {61348.5}
    rows = {r["num"]: r for r in table.slice(0, 3).to_pylist()}
    assert rows[4]["rb"] == pytest.approx(0.9) and rows[4]["rblabel"] == 1
    assert rows[4]["flags"] == 0 and rows[4]["fluxap1"] == pytest.approx(287.1921)


def test_the_rows_carry_sextractors_position_errors_and_one_not_finite_is_null():
    catalog = xsources.read_catalog(CATALOG)[3:5]
    assert all(float(catalog[source][0]) > 0 for source, _ in xsources.POSITION_ERROR_COLUMNS[:5])
    catalog["ERRAWIN_WORLD"][1] = np.nan
    rows, _ = xsources.xsource_rows(catalog, {}, isdiffpos=True, key=KEY, pid=1, mjdobs=1.0,
                                    naxis1=120, naxis2=120, thresholds=thresholds({}))
    first, second = xsources.xsources_table([rows]).to_pylist()
    for source, name in xsources.POSITION_ERROR_COLUMNS:
        assert first[name] == pytest.approx(float(catalog[source][0]))
    assert second["errawinworld"] is None
    assert second["errbwinworld"] == pytest.approx(float(catalog["ERRBWIN_WORLD"][1]))
    catalog.remove_column("ERRXYWIN_IMAGE")          # a catalog made without one of the columns
    rows, _ = xsources.xsource_rows(catalog, {}, isdiffpos=True, key=KEY, pid=1, mjdobs=1.0,
                                    naxis1=120, naxis2=120, thresholds=thresholds({}))
    first, second = xsources.xsources_table([rows]).to_pylist()
    assert first["errxywin"] is None and second["errxywin"] is None
    assert first["errx2win"] == pytest.approx(float(catalog["ERRX2WIN_IMAGE"][0]))


def test_the_rows_carry_sextractors_second_moments_and_one_not_finite_is_null():
    catalog = xsources.read_catalog(CATALOG)[3:5]
    assert float(catalog["XYWIN_IMAGE"][1]) < 0          # the cross term keeps its sign
    catalog["X2WIN_IMAGE"][1] = np.nan
    rows, _ = xsources.xsource_rows(catalog, {}, isdiffpos=True, key=KEY, pid=1, mjdobs=1.0,
                                    naxis1=120, naxis2=120, thresholds=thresholds({}))
    first, second = xsources.xsources_table([rows]).to_pylist()
    for source, name in xsources.MOMENT_COLUMNS:
        assert first[name] == pytest.approx(float(catalog[source][0]))
    assert second["x2win"] is None
    assert second["xywin"] == pytest.approx(float(catalog["XYWIN_IMAGE"][1]))
    catalog.remove_column("Y2WIN_IMAGE")             # a catalog made without one of the columns
    rows, _ = xsources.xsource_rows(catalog, {}, isdiffpos=True, key=KEY, pid=1, mjdobs=1.0,
                                    naxis1=120, naxis2=120, thresholds=thresholds({}))
    first, second = xsources.xsources_table([rows]).to_pylist()
    assert first["y2win"] is None and second["y2win"] is None


def test_a_missing_extra_value_is_null_and_rblabel_minus_one_stays():
    catalog = xsources.read_catalog(CATALOG)[3:4]
    extra = {"sumrat": np.array([np.nan]), "rb_score": np.array([np.nan]),
             "rb_label": np.array([-1.0])}
    rows, _ = xsources.xsource_rows(catalog, extra, isdiffpos=True, key=KEY, pid=1, mjdobs=1.0,
                                    naxis1=120, naxis2=120,
                                    thresholds=thresholds(settings()["xsources_database_prefilter"]))
    (row,) = xsources.xsources_table([rows]).to_pylist()
    assert row["sumrat"] is None and row["rb"] is None and row["fluxfit"] is None
    assert row["rblabel"] == -1


def test_sources_either_side_of_ra_zero_share_their_field_and_healpix():
    catalog = xsources.read_catalog(CATALOG)
    ra = np.asarray(catalog["ALPHAWIN_J2000"])
    assert (ra > 359.9).any() and (ra < 0.1).any()
    rows, _ = xsources.xsource_rows(catalog, {}, isdiffpos=True, key=KEY, pid=1, mjdobs=1.0,
                                    naxis1=120, naxis2=120,
                                    thresholds={"sumrat": None, "rb": None, "snr": None})
    assert len(set(rows["field"].tolist())) == 1
    assert len(set(rows["hp9"].tolist())) == 1


@pytest.mark.parametrize("damage", ["nan_patch", "zero_uncertainty", "all_nan", "nothing_passes"])
def test_a_value_that_cannot_be_computed_is_null_and_nothing_fails(damage):
    """dev's -999 cases: the source's values are null, the other sources' are computed."""
    data, error, body = image(), np.ones((120, 120)), settings()
    if damage == "nan_patch":
        data[85:97, 55:67] = np.nan                                  # over the third source
    elif damage == "zero_uncertainty":
        error[85:97, 55:67] = 0.0                                    # photutils cannot weight it
    elif damage == "all_nan":
        data[:] = np.nan
    else:
        body = settings(snr_prefilter_threshold=1e9)
    catalog = xsources.read_catalog(CATALOG)
    extra, _ = xsources.extra_columns(catalog, data, error, psf(), body)
    rows, _ = xsources.xsource_rows(catalog, extra, isdiffpos=True, key=KEY, pid=1, mjdobs=1.0,
                                    naxis1=120, naxis2=120,
                                    thresholds=thresholds(settings()["xsources_database_prefilter"]))
    table = {r["num"]: r for r in xsources.xsources_table([rows]).to_pylist()}
    third = table[3]                                                 # the source at (61.1, 91.3)
    if damage in ("nan_patch", "all_nan"):
        assert third["sumrat"] is None and third["fluxfit"] is None and third["sharpness"] is None
    elif damage == "zero_uncertainty":
        assert third["fluxfit"] is None and third["sumrat"] is not None
    else:
        assert all(r["fluxfit"] is None for r in table.values())
    if damage != "all_nan":
        assert table[4]["sumrat"] is not None                        # the bright source, untouched
    if damage in ("nan_patch", "zero_uncertainty"):
        assert table[4]["fluxfit"] == pytest.approx(500.0, rel=0.15)


def test_devs_extra_columns_read_back_from_its_catalog_with_its_fill_value_null(tmp_path):
    lines = ["#   1 NUMBER                 x", "#   2 FLAGS                  x",
             "#   3 SUMRAT                 x", "#   4 FLAGS_FIT              x",
             "#   5 RB_SCORE               x", "1 2 0.5 4 -999.0", "2 0 -999.0 -999.0 0.75"]
    path = tmp_path / "cat.txt"
    path.write_text("\n".join(lines) + "\n")
    extra = xsources.catalog_extra_columns(xsources.read_catalog(path))
    assert set(extra) == ({name for name, _, _ in xsources.EXTRA_COLUMNS}
                          | {name for name, _ in xsources.FIT_POSITION_COLUMNS})
    np.testing.assert_array_equal(extra["sumrat"], [0.5, np.nan])
    np.testing.assert_array_equal(extra["flags"], [4.0, np.nan])   # FLAGS_FIT, not SExtractor's FLAGS
    np.testing.assert_array_equal(extra["rb_score"], [np.nan, 0.75])
    assert np.isnan(extra["cfit"]).all() and len(extra["cfit"]) == 2



@pytest.mark.parametrize("label, xfit", [("", 9.5), (" (zero-based)", 10.5)])
def test_devs_one_based_fit_position_is_made_zero_based_unless_its_header_says_zero_based(tmp_path, label, xfit):
    """decision-xsources-xfit: dev writes X_FIT and Y_FIT one-based; a catalog whose header line says
    (zero-based), as the difference job's does, is read as it stands."""
    lines = ["#   1 NUMBER                 Running object number",
             f"#   2 X_FIT                  PhotUtils PSFPhotometry fitted x position{label} [pixel]",
             f"#   3 Y_FIT                  PhotUtils PSFPhotometry fitted y position{label} [pixel]",
             "1 10.5 20.5", "2 -999.0 -999.0"]
    path = tmp_path / "cat.txt"
    path.write_text("\n".join(lines) + "\n")
    extra = xsources.catalog_extra_columns(xsources.read_catalog(path))
    np.testing.assert_array_equal(extra["x_fit"], [xfit, np.nan])
    np.testing.assert_array_equal(extra["y_fit"], [xfit + 10.0, np.nan])


def _extra_with_rb(catalog) -> dict:
    extra, _ = xsources.extra_columns(catalog, image(), np.ones((120, 120)), psf(), settings())
    n = len(catalog)
    return {**extra, "rb_score": np.linspace(0.1, 0.9, n), "rb_label": np.array([-1.0] + [1.0] * (n - 1))}


def test_the_catalog_gains_devs_extra_columns_on_every_row_in_its_order_and_format(tmp_path):
    path = tmp_path / "sfftdiffimage_masked.txt"
    path.write_text(CATALOG.read_text())
    catalog = xsources.read_catalog(path)
    extra = _extra_with_rb(catalog)
    names = xsources.append_catalog_columns(path, extra)
    assert names == [name for _, name, _, _ in xsources.CATALOG_COLUMNS]
    lines = path.read_text().splitlines()
    rows = [line.split() for line in lines if not line.startswith("#")]
    ncols = len(CATALOG.read_text().splitlines()[-1].split())
    header = [line for line in lines if line.startswith("#")][-len(names):]
    assert [h[1:].split()[:2] for h in header] == [[str(ncols + 1 + i), n] for i, n in enumerate(names)]
    assert len(rows) == len(catalog) == 5 and all(len(r) == ncols + len(names) for r in rows)
    old = [line.split() for line in CATALOG.read_text().splitlines() if not line.startswith("#")]
    assert [r[:ncols] for r in rows] == old                       # SExtractor's columns untouched
    col = {name: ncols + i for i, name in enumerate(names)}
    assert rows[0][col["FLUX_FIT"]] == "-999.000000"              # the noise row: not fitted
    assert rows[0][col["N_PIXELS_FIT"]] == "-999" and rows[0][col["RB_LABEL"]] == "-1"
    assert rows[1][col["SUMRAT"]] == f"{extra['sumrat'][1]:.6f}" and "." not in rows[1][col["NNEG"]]
    # The extra positions zero-based, as xsources' xfit, where dev's are one-based.
    assert float(rows[1][col["X_FIT"]]) == pytest.approx(extra["x_fit"][1], abs=1e-6)
    assert float(rows[1][col["X_FIT"]]) == pytest.approx(float(catalog["XWIN_IMAGE"][1]) - 1.0, abs=0.3)
    assert float(rows[1][col["Y_DAO_PEAK"]]) == extra["y_dao_peak"][1]
    # Every pixel position's header line names its convention; nothing else in the header changes.
    described = {h[1:].split()[1]: h for h in lines if h.startswith("#")}
    for name, base in xsources.CATALOG_POSITION_BASES.items():
        assert f"({base}-based) [pixel]" in " ".join(described[name].split()), name
    old_header = [line for line in CATALOG.read_text().splitlines() if line.startswith("#")]
    new_header = [line for line in lines if line.startswith("#")][:len(old_header)]
    changed = [new for old, new in zip(old_header, new_header) if old != new]
    assert len(changed) == 6 and all(len(new) == len(old) for old, new in zip(old_header, new_header))
    # It reads back as dev's catalogs do.
    back = xsources.catalog_extra_columns(xsources.read_catalog(path))
    np.testing.assert_allclose(back["sumrat"], extra["sumrat"], atol=1e-6)
    np.testing.assert_allclose(back["rb_score"], extra["rb_score"], atol=1e-6)
    assert np.isnan(back["flux_fit"][0])
    # Its (zero-based) X_FIT and Y_FIT read back as they stand, not as dev's one-based ones.
    np.testing.assert_allclose(back["x_fit"], extra["x_fit"], atol=1e-6)
    np.testing.assert_allclose(back["y_fit"], extra["y_fit"], atol=1e-6)


def test_without_a_score_the_rb_columns_are_not_written_and_a_column_twice_is_refused(tmp_path):
    path = tmp_path / "cat.txt"
    path.write_text(CATALOG.read_text())
    extra, _ = xsources.extra_columns(xsources.read_catalog(path), image(), np.ones((120, 120)), psf(),
                                      settings())
    names = xsources.append_catalog_columns(path, extra)
    assert names[-1] == "NBAD" and "RB_SCORE" not in names
    with pytest.raises(ValueError, match="already in the catalog"):
        xsources.append_catalog_columns(path, extra)
    with pytest.raises(ValueError, match="values for 5 rows"):
        short = tmp_path / "short.txt"
        short.write_text(CATALOG.read_text())
        xsources.append_catalog_columns(short, {k: v[:3] for k, v in extra.items()})


def test_an_empty_catalog_gains_the_header_lines_and_no_rows(tmp_path):
    path = tmp_path / "empty.txt"
    path.write_text("\n".join(l for l in CATALOG.read_text().splitlines() if l.startswith("#")) + "\n")
    catalog = xsources.read_catalog(path)
    extra, _ = xsources.extra_columns(catalog, image(), np.ones((120, 120)), psf(), settings())
    xsources.append_catalog_columns(path, extra)
    assert len(xsources.read_catalog(path)) == 0
    assert "SUMRAT" in xsources.read_catalog(path).colnames


def test_the_parquet_copy_is_the_catalog_with_its_extra_columns_null_where_not_computed():
    import pyarrow as pa

    catalog = xsources.read_catalog(CATALOG)
    extra = _extra_with_rb(catalog)
    table = xsources.catalog_parquet(catalog, extra)
    names = [name for _, name, _, _ in xsources.CATALOG_COLUMNS]
    assert table.column_names == catalog.colnames + names and table.num_rows == 5
    assert table.column("NUMBER").to_pylist() == list(catalog["NUMBER"])
    assert table.column("FLUX_FIT")[0].as_py() is None and table.column("N_PIXELS_FIT")[0].as_py() is None
    assert table.schema.field("NNEG").type == pa.int32() and table.schema.field("SUMRAT").type == pa.float64()
    assert table.column("RB_LABEL").to_pylist()[:2] == [-1, 1]
    assert table.column("X_FIT")[1].as_py() == pytest.approx(extra["x_fit"][1])            # zero-based
    assert table.column("X_DAO_PEAK")[1].as_py() == extra["x_dao_peak"][1]                   # zero-based
    bases = {f.name: f.metadata[b"base"].decode() for f in table.schema if f.metadata}
    assert bases == xsources.CATALOG_POSITION_BASES

def test_the_xsources_prefilter_is_its_table_or_an_older_bodys_shared_one():
    table = {"sumrat_prefilter_threshold": 0.4}
    assert xsources.prefilter_table({"xsources_database_prefilter": table,
                                     "database_prefilter": {}}) is table
    assert xsources.prefilter_table({"database_prefilter": table}) is table   # before the split
