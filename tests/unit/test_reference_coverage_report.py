"""scripts/reference_coverage.py's geometry, records and figures, on synthetic L2 rows.

The scope's centre and the overview's raster are one piece across R.A.
0/360 and at a pole, and a frame the tangent plane cannot hold is counted,
not drawn; the raster counts a footprint as the selection's own mask does;
a reference's possible depth sums the candidates of its filter before the
bound, less the manifest's skipped frames, under either selection type;
the table names every reference and the fields without one; the figures
are written.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits

from rapidpipe.products import coverage
from rapidpipe.products.spatial import overlapping_fields, tessellation_field

_SPEC = importlib.util.spec_from_file_location(
    "reference_coverage", Path(__file__).resolve().parents[2] / "scripts" / "reference_coverage.py")
rc = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(rc)

PIX = 0.11 / 3600.0
NAXIS = 2000


def frame(rid: int, ra: float, dec: float, mjdobs: float, size: float = 0.04, fid: int = 8) -> dict:
    """One L2 row of a ``size``-degree square frame centred on ``(ra, dec)``, as ``read_l2`` returns it."""
    n = int(size / PIX)
    w = coverage.make_refimage_wcs(ra, dec, n, n, -PIX, PIX, 0.0)
    sky = w.pixel_to_world([-0.5, n - 0.5, n - 0.5, -0.5], [-0.5, -0.5, n - 0.5, n - 0.5])
    return {"rid": rid, "fid": fid, "field": tessellation_field(ra, dec), "mjdobs": mjdobs, "ra0": ra, "dec0": dec,
            "corners": (list(sky.ra.deg), list(sky.dec.deg)),
            "overlapfields": overlapping_fields(ra, dec, n / 2 + 0.5, n / 2 + 0.5, -PIX, 0.0, 0.0, PIX, n, n)}


def reference(ra: float, dec: float, selection_type: str = "coverage", **over) -> dict:
    """A reference job's row centred on ``(ra, dec)``, as ``read_scope`` returns it."""
    settings = {"selection": {"selection_type": selection_type, "min_coverage_depth": 1},
                "mosaic": {"naxis1": NAXIS, "naxis2": NAXIS, "cdelt1": -PIX, "cdelt2": PIX, "rotation": 0.0,
                           "ra_center": ra, "dec_center": dec},
                "awaicgen": {"awaicgen_output_mosaic_cov_map_file": "cov.fits"}}
    return {"job": 7, "run": 3, "state": "published", "refusal": None, "field": tessellation_field(ra, dec),
            "fid": 8, "manifest": None, "settings": settings, "filename": None, "status": 1, "infobits": 0,
            "nframes": 2, "cov5percent": 12.0, "medncov": 1.0, "mjdobsmin": 1.0, "mjdobsmax": 2.0, "bound": True,
            **over}


def test_the_scope_centre_does_not_split_at_ra_zero_or_at_a_pole():
    ra, dec = rc.scope_centre([359.9, 0.1], [10.0, 10.0])
    assert min(ra, 360.0 - ra) < 1e-6 and dec == pytest.approx(10.0, abs=1e-3)
    assert rc.scope_centre([0.0, 120.0, 240.0], [89.0, 89.0, 89.0])[1] == pytest.approx(90.0, abs=1e-6)


@pytest.mark.parametrize("positions", [[(359.99, 0.0), (0.01, 0.0), (0.0, 0.01)],
                                       [(0.0, 89.99), (120.0, 89.99), (240.0, 89.99)]])
def test_the_overview_is_one_piece_across_ra_zero_and_at_a_pole(positions):
    frames = [frame(i, ra, dec, 1.0) for i, (ra, dec) in enumerate(positions)]
    corners = [f["corners"] for f in frames]
    w, nx, ny = rc.overview_frame(np.concatenate([c[0] for c in corners]), np.concatenate([c[1] for c in corners]))
    depth, dropped = rc.depth_raster(w, nx, ny, corners)
    assert dropped == 0 and depth.max() == 3
    # Three 0.04 degree frames within 0.03 degrees of one another: the image is well under a degree wide.
    assert max(nx, ny) * abs(w.wcs.cdelt[1]) < 0.2
    covered = np.flatnonzero((depth > 0).any(axis=0))
    assert np.array_equal(covered, np.arange(covered[0], covered[-1] + 1))


def test_the_raster_counts_a_footprint_as_the_selections_mask_does_and_drops_one_past_the_plane():
    near, far = frame(1, 10.0, 5.0, 1.0), frame(2, 190.0, -5.0, 1.0)
    w = coverage.make_refimage_wcs(10.01, 5.01, 400, 300, -4 * PIX, 4 * PIX, 0.0)
    depth, dropped = rc.depth_raster(w, 400, 300, [near["corners"], far["corners"]])
    selections = np.zeros((300, 400), dtype=np.int32)
    x, y = coverage.project_corners(w, [near["corners"]])
    coverage.add_footprint(selections, np.arange(400), np.arange(300), x[0], y[0])
    assert dropped == 1
    assert np.array_equal(depth, selections)


def test_possible_depth_sums_the_filters_candidates_before_the_bound_less_the_skipped():
    ref = reference(150.0, 2.0)
    l2 = [frame(1, 150.0, 2.0, 1.0), frame(2, 150.005, 2.0, 2.0), frame(3, 150.0, 2.005, 9.0),
          frame(4, 150.0, 2.0, 1.0, fid=3), frame(5, 150.5, 2.0, 1.0)]
    depth, n = rc.possible_depth(ref, l2, None)
    assert (n, int(depth.max())) == (3, 3)
    depth, n = rc.possible_depth(ref, l2, 5.0)
    assert (n, int(depth.max())) == (2, 2)
    skipping = {**ref, "manifest": {"coverage": {"skipped": [2]}}}
    assert rc.possible_depth(skipping, l2, 5.0)[1] == 1


def test_possible_depth_under_nframes_takes_the_rows_whose_overlapfields_list_the_field():
    ref = reference(150.0, 2.0, selection_type="nframes")
    inside, outside = frame(1, 150.0, 2.0, 1.0), frame(2, 150.001, 2.0, 1.0)
    outside["overlapfields"] = [ref["field"] + 1]
    assert rc.possible_depth(ref, [inside, outside], None)[1] == 1


def test_a_reference_takes_the_override_then_its_own_runs_bound():
    ref = reference(150.0, 2.0)
    assert rc.reference_bound(ref, None) is None and rc.reference_bound(ref, 4.0) == 4.0
    ref["settings"]["selection"]["before_mjd"] = 7.5
    assert rc.reference_bound(ref, None) == 7.5 and rc.reference_bound(ref, 4.0) == 4.0


@pytest.mark.parametrize("row, name", [
    ({"bound": True, "state": "published", "refusal": None}, "bound"),
    ({"bound": False, "state": "published", "refusal": "fatal InfoBits"}, "refused"),
    ({"bound": False, "state": "published", "refusal": None}, "unbound"),
    ({"bound": False, "state": "failed", "refusal": "measured coverage 0.2 < 0.5"}, "failed"),
    ({"bound": False, "state": "running", "refusal": None}, "running")])
def test_a_reference_jobs_outcome(row, name):
    assert rc.outcome(row) == name


def test_the_fields_without_a_reference_are_those_with_a_row_at_or_after_the_bound():
    a, b, early = frame(1, 150.0, 2.0, 6.0), frame(2, 40.0, -30.0, 6.0), frame(3, 40.0, -30.0, 1.0)
    have = [{"field": a["field"], "fid": 8}]
    assert rc.missing_references([a, b, early], have, 5.0) == [
        {"field": b["field"], "fid": 8, "n_to_difference": 1, "n_before_bound": 1}]
    assert rc.missing_references([a, early], have, 5.0) == []


def test_the_report_holds_a_row_per_reference_real_beside_possible_and_writes_each_figure(tmp_path):
    real = np.zeros((NAXIS, NAXIS), dtype=np.float32)
    real[: NAXIS // 2] = 2.0
    fits.writeto(tmp_path / "cov.fits", real)
    made = reference(150.0, 2.0, filename=(tmp_path / "mosaic.fits").as_uri())
    failed = reference(150.05, 2.0, job=8, state="failed", bound=False, refusal="measured | coverage")
    l2 = [frame(1, 150.0, 2.0, 1.0, size=0.08), frame(2, 150.0, 2.0, 2.0, size=0.03)]
    records, missing, figures = rc.build([made, failed], l2, {8: "W146"}, None, None, tmp_path, True, "run-3")
    assert [(r["outcome"], r["n_possible"], r["real_fraction"]) for r in records] == [
        ("bound", 2, 0.5), ("failed", 1, None)]
    assert records[0]["possible_fraction"] == 1.0 and 0.0 < records[1]["possible_fraction"] < 0.5
    assert [p.name for p in figures] == [f"ref-run-3-{made['field']}-W146-j7.png",
                                         f"ref-run-3-{failed['field']}-W146-j8.png", "overview-run-3-W146.png"]
    assert all(p.stat().st_size > 5000 for p in figures)
    text = rc.table(records, missing, "References of run 3")
    assert text.startswith("# References of run 3\n") and "| bound |" in text and "measured / coverage" in text
    assert f"| {l2[0]['field']} | W146 | 2 | 2 |" not in text and text.rstrip().endswith("None.")


def test_no_maps_reads_no_file_and_draws_only_the_overview(tmp_path):
    made = reference(150.0, 2.0, filename="file:///nowhere/mosaic.fits",
                     manifest={"coverage": {"measured": 0.75, "skipped": []}})
    records, _, figures = rc.build([made], [frame(1, 150.0, 2.0, 1.0)], {8: "W146"}, None, None, tmp_path, False,
                                   "run-3")
    assert records[0]["real_fraction"] == 0.75 and [p.name for p in figures] == ["overview-run-3-W146.png"]


def test_max_maps_reads_and_draws_only_the_first_references(tmp_path):
    fits.writeto(tmp_path / "cov.fits", np.ones((NAXIS, NAXIS), dtype=np.float32))
    url = (tmp_path / "mosaic.fits").as_uri()
    first, second = reference(150.0, 2.0, filename=url), reference(150.05, 2.0, filename=url, job=8)
    records, _, figures = rc.build([first, second], [frame(1, 150.0, 2.0, 1.0)], {8: "W146"}, None, None, tmp_path,
                                   True, "run-3", max_maps=1)
    assert [r["real_fraction"] for r in records] == [1.0, None]
    assert [p.name for p in figures] == [f"ref-run-3-{first['field']}-W146-j7.png", "overview-run-3-W146.png"]


@pytest.mark.parametrize("argv", [["--out", "x"], ["--out", "x", "--run", "1", "--max-maps", "-1"],
                                  ["--out", "x", "--run", "1", "--max-maps", "2", "--no-maps"],
                                  ["--out", "x", "--run", "1", "--dataset", "D"],
                                  ["--out", "x", "--run", "1", "--program", "5"]])
def test_a_scope_that_is_not_one_run_or_one_dataset_is_a_usage_error(argv):
    with pytest.raises(SystemExit) as exit_:
        rc.main(argv)
    assert exit_.value.code == 64
