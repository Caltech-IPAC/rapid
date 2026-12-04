"""scripts/difference_coverage.py's counts and figure, on synthetic frames.

A failed job is outlined only when its frame has no difference image and
has corners; one whose frame another job differenced is counted as
recovered, one with no corners as unplaced; each filter with a difference
image or a failed job gets one figure, named by the scope, across R.A.
0/360 too.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from rapidpipe.products import coverage

_SPEC = importlib.util.spec_from_file_location(
    "difference_coverage", Path(__file__).resolve().parents[2] / "scripts" / "difference_coverage.py")
dc = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(dc)

PIX = 0.11 / 3600.0


def row(expid: int, ra: float | None, dec: float = 0.0, fid: int = 8, **more) -> dict:
    """One difference image or failed job, a 0.04 degree frame on ``(ra, dec)``; no corners when ``ra`` is None."""
    corners = None
    if ra is not None:
        n = int(0.04 / PIX)
        w = coverage.make_refimage_wcs(ra, dec, n, n, -PIX, PIX, 0.0)
        sky = w.pixel_to_world([-0.5, n - 0.5, n - 0.5, -0.5], [-0.5, -0.5, n - 0.5, n - 0.5])
        corners = (list(sky.ra.deg), list(sky.dec.deg))
    return {"expid": expid, "sca": 8, "fid": fid, "corners": corners, **more}


def reference(ra: float, dec: float, bound: bool) -> dict:
    """A reference job's row centred on ``(ra, dec)``, as ``reference_coverage.read_scope`` returns it."""
    settings = {"mosaic": {"naxis1": 2000, "naxis2": 2000, "cdelt1": -PIX, "cdelt2": PIX, "rotation": 0.0,
                           "ra_center": ra, "dec_center": dec}}
    return {"field": 123, "fid": 8, "settings": settings, "bound": bound, "state": "published", "refusal": None}


def test_a_failed_job_is_outlined_only_when_its_frame_has_no_image_and_has_corners():
    made = [row(1, 10.0)]
    failed = [row(1, 10.0, job=5), row(2, 10.05, job=6), row(3, None, job=7)]
    outlined, recovered, unplaced = dc.split_failed(made, failed)
    assert ([r["job"] for r in outlined], recovered, unplaced) == ([6], 1, 1)


def test_each_filter_gets_a_figure_named_by_the_scope_across_ra_zero(tmp_path):
    made = [row(1, 359.99), row(2, 0.01), row(9, 0.0, fid=3)]
    failed = [row(3, 0.03, job=6), row(1, 359.99, job=7), row(4, None, job=8)]
    references = [reference(0.0, 0.0, True), reference(0.06, 0.0, False)]
    records = dc.build(made, failed, references, {8: "W146", 3: "J129"}, "run 3", "run-3", tmp_path)
    assert [{k: r[k] for k in ("filter", "made", "failed", "recovered", "unplaced", "references")}
            for r in records] == [
        {"filter": "J129", "made": 1, "failed": 0, "recovered": 0, "unplaced": 0, "references": 0},
        {"filter": "W146", "made": 2, "failed": 1, "recovered": 1, "unplaced": 1, "references": 2}]
    assert [Path(r["figure"]).name for r in records] == ["differences-run-3-J129.png", "differences-run-3-W146.png"]
    assert all(Path(r["figure"]).stat().st_size > 5000 for r in records)


def test_a_filter_with_nothing_to_place_has_a_record_and_no_figure(tmp_path):
    (record,) = dc.build([], [row(4, None, job=8)], [], {8: "W146"}, "run 3", "run-3", tmp_path)
    assert (record["unplaced"], record["figure"]) == (1, None) and list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("argv", [["--out", "x"], ["--out", "x", "--run", "1", "--dataset", "D"],
                                  ["--out", "x", "--run", "1", "--program", "5"]])
def test_a_scope_that_is_not_one_run_or_one_dataset_is_a_usage_error(argv):
    with pytest.raises(SystemExit) as exit_:
        dc.main(argv)
    assert exit_.value.code == 64
