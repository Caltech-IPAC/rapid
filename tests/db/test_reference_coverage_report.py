"""scripts/reference_coverage.py's scopes, read against the schema.

Contract: a run's scope is its reference jobs in every state, with the
run's ``before_mjd`` as the bound; a dataset's scope is its official
references only, with its live run's bound; a program narrows both the
references (those that coadded one of its L2 rows) and the L2 rows; and
the command writes the report and prints its records under ``--json``.
"""

from __future__ import annotations

import importlib.util
import json
from datetime import datetime
from pathlib import Path

import pytest

from rapidpipe.foundation import change, create_job, create_run, publish
from rapidpipe.products.coverage import make_refimage_wcs
from rapidpipe.products.spatial import overlapping_fields, tessellation_field
from tests.db.foundation_helpers import register_datasets, write_attempt

_SPEC = importlib.util.spec_from_file_location(
    "reference_coverage", Path(__file__).resolve().parents[2] / "scripts" / "reference_coverage.py")
rc = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(rc)

SURVEY, DATASET, FID, SCA = "S", "D", 8, 8
CENTRE = (150.0293, 2.01472)                 # tile 3034797's centre
FIELD = 3034797
PIX = 0.11 / 3600.0
BOUND = 5.0
SETTINGS = {"reference": {"selection": {"selection_type": "coverage", "min_frames": 2, "max_frames": 50,
                                        "min_coverage_depth": 1, "min_coverage_fraction": 0.5,
                                        "max_coverage_depth": 4, "max_coverage_fraction": 1.0,
                                        "coverage_estimate_tolerance": 0.05, "before_mjd": BOUND},
                          "mosaic": {"naxis1": 9100, "naxis2": 9100, "cdelt1": -PIX, "cdelt2": PIX,
                                     "rotation": 0.0, "ra_center": "", "dec_center": ""},
                          "awaicgen": {"awaicgen_output_mosaic_cov_map_file": "cov.fits"}}}


def publish_l2(conn, tmp_path, run: int, expid: int, mjdobs: float, program: int) -> int:
    """Publish and bind one exposure of ``program`` and its L2 row, a 0.3 degree frame on the field's centre; its job."""
    ra, dec = CENTRE
    n = int(0.3 / PIX)
    w = make_refimage_wcs(ra, dec, n, n, -PIX, PIX, 0.0)
    sky = w.pixel_to_world([-0.5, n - 0.5, n - 0.5, -0.5], [-0.5, -0.5, n - 0.5, n - 0.5])
    corners = {f"{a}{i + 1}": float(v[i]) for a, v in (("ra", sky.ra.deg), ("dec", sky.dec.deg)) for i in range(4)}
    key = {"dataset": DATASET, "expid": expid, "sca": SCA, "fid": FID}
    row = {"rid": expid, **key, "field": tessellation_field(ra, dec), "hp6": 0, "hp9": 0,
           "dateobs": datetime(2027, 10, 7), "mjdobs": mjdobs, "exptime": 60.0,
           "filename": f"file:///l2/{expid}.fits", "checksum": "0" * 32, "crval1": ra, "crval2": dec,
           "crpix1": n / 2 + 0.5, "crpix2": n / 2 + 0.5, "cd11": -PIX, "cd12": 0.0, "cd21": 0.0, "cd22": PIX,
           "ra": ra, "dec": dec, "ra0": ra, "dec0": dec, **corners,
           "overlapfields": overlapping_fields(ra, dec, n / 2 + 0.5, n / 2 + 0.5, -PIX, 0.0, 0.0, PIX, n, n)}
    exposure = {"dataset": DATASET, "expid": expid, "dateobs": datetime(2027, 10, 7), "exptime": 60.0,
                "program_id": program}
    job = create_job(conn, run, "import", {}, expects=[
        {"product": "l2files", "key": key, "binding": None},
        {"product": "exposures", "key": {"dataset": DATASET, "expid": expid}, "binding": None}])
    publish(conn, job, 1, write_attempt(tmp_path / f"l2-{expid}", {"l2files": [row], "exposures": [exposure]}))
    return job


def seed(conn, tmp_path) -> tuple[int, int, int]:
    """A live run with three L2 rows (two before the bound), one bound reference and one failed; their ids."""
    register_datasets(conn, DATASET)
    run = create_run(conn, "tester", "coverage report", "abc123", SETTINGS, SURVEY, DATASET)
    change(conn, [{"open": {"survey": SURVEY, "dataset": DATASET, "run": run}}], "tester", "live")
    for expid, mjdobs, program in ((1, 1.0, 7), (2, 2.0, 9), (3, 6.0, 7)):
        publish_l2(conn, tmp_path, run, expid, mjdobs, program)
    key = {"dataset": DATASET, "field": FIELD, "fid": FID}
    made = create_job(conn, run, "reference", {"field": FIELD, "fid": FID},
                      expects=[{"product": "refimages", "key": key, "binding": None}])
    reference = {"rfid": 1, **key, "filename": "file:///ref/mosaic.fits", "checksum": "0" * 32, "status": 1,
                 "infobits": 0, "nframes": 1, "cov5percent": 20.0}
    publish(conn, made, 1, write_attempt(tmp_path / "ref", {"refimages": [reference],
                                                            "refimimages": [{"rfid": 1, "rid": 1}]}))
    failed = create_job(conn, run, "reference", {"field": FIELD + 1, "fid": FID})
    with conn, conn.cursor() as cur:
        cur.execute("UPDATE jobs SET state = 'failed', refusal = 'measured coverage 0.2 < 0.5' WHERE id = %s",
                    (failed,))
    return run, made, failed


def test_a_runs_scope_is_its_reference_jobs_in_every_state_with_its_bound(connect, tmp_path):
    conn = connect()
    run, made, failed = seed(conn, tmp_path)
    with conn, conn.cursor() as cur:
        references, dataset, bound = rc.read_scope(cur, run, None, None)
        l2 = rc.read_l2(cur, dataset, None)
    assert (dataset, bound) == (DATASET, BOUND)
    assert [(r["job"], r["field"], r["fid"], rc.outcome(r), r["nframes"]) for r in references] == [
        (made, FIELD, FID, "bound", 1), (failed, FIELD + 1, FID, "failed", None)]
    assert references[1]["refusal"] == "measured coverage 0.2 < 0.5"
    assert sorted(r["rid"] for r in l2) == [1, 2, 3] and all(len(r["corners"][0]) == 4 for r in l2)
    # Two of the three rows are before the run's bound, and both cover the whole mosaic.
    depth, n = rc.possible_depth(references[0], l2, rc.reference_bound(references[0], None))
    assert n == 2 and depth.min() == depth.max() == 2


def test_a_datasets_scope_is_its_official_references_and_a_program_narrows_it(connect, tmp_path):
    conn = connect()
    _, made, _ = seed(conn, tmp_path)
    with conn, conn.cursor() as cur:
        references, dataset, bound = rc.read_scope(cur, None, DATASET, None)
        assert ([r["job"] for r in references], dataset, bound) == ([made], DATASET, BOUND)
        assert [r["job"] for r in rc.read_scope(cur, None, DATASET, 7)[0]] == [made]
        assert rc.read_scope(cur, None, DATASET, 9)[0] == []
        assert sorted(r["rid"] for r in rc.read_l2(cur, DATASET, 7)) == [1, 3]
        assert sorted(r["rid"] for r in rc.read_l2(cur, DATASET, 9)) == [2]


def test_the_command_writes_the_report_and_prints_its_records(connect, tmp_path, capsys):
    conn = connect()
    run, made, failed = seed(conn, tmp_path)
    out = tmp_path / "report"
    assert rc.main(["--run", str(run), "--out", str(out), "--no-maps", "--json"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert [(r["job"], r["outcome"], r["n_possible"], r["possible_fraction"]) for r in printed["references"]] == [
        (made, "bound", 2, 1.0), (failed, "failed", 2, printed["references"][1]["possible_fraction"])]
    assert printed["missing"] == [] and printed["figures"] == [str(out / f"overview-run-{run}-W146.png")]
    assert (out / f"overview-run-{run}-W146.png").stat().st_size > 5000
    assert f"| {FIELD} | W146 | {made} | {run} | bound |" in (out / "references.md").read_text()
    assert rc.main(["--run", str(run + 1000), "--out", str(out), "--no-maps"]) == 65
    assert rc.main(["--dataset", DATASET, "--program", "7", "--out", str(out), "--no-maps"]) == 0
    assert (out / f"overview-dataset-{DATASET}-program-7-W146.png").exists()


def test_a_filter_is_named_in_the_rapid_or_the_roman_spelling(connect, tmp_path, capsys):
    conn = connect()
    run, made, failed = seed(conn, tmp_path)

    def jobs(*names: str) -> list[int]:
        argv = ["--run", str(run), "--out", str(tmp_path / "report"), "--no-maps", "--json"]
        assert rc.main(argv + [a for name in names for a in ("--filter", name)]) == 0
        return [r["job"] for r in json.loads(capsys.readouterr().out)["references"]]

    assert jobs("F146") == jobs("W146") == jobs("f146") == [made, failed]
    assert jobs("F062") == jobs("R062") == []
    with pytest.raises(SystemExit) as exit_:
        rc.main(["--run", str(run), "--out", str(tmp_path / "report"), "--no-maps", "--filter", "F999"])
    assert exit_.value.code == 64
