"""scripts/difference_coverage.py's scopes, read against the schema.

Contract: a run's scope is the difference images of its jobs and its
failed difference jobs, each failed job placed by the ``l2files`` row it
names as input; a dataset's scope is its official difference images and
the failed jobs of its runs; a program narrows both by the frames'
exposures; and the command draws the figure and prints its counts.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from rapidpipe.foundation import change, create_job, create_run, publish
from tests.db.foundation_helpers import register_datasets, write_attempt
from tests.db.test_reference_coverage_report import DATASET, FID, SCA, SETTINGS, SURVEY, publish_l2

_SPEC = importlib.util.spec_from_file_location(
    "difference_coverage", Path(__file__).resolve().parents[2] / "scripts" / "difference_coverage.py")
dc = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(dc)


def key(expid: int) -> dict:
    return {"dataset": DATASET, "expid": expid, "sca": SCA, "fid": FID}


def seed(conn, tmp_path) -> tuple[int, dict[str, int]]:
    """A live run of three L2 frames (programs 7, 9, 7): frame 1 differenced, and failed jobs of 1, 2 and 3.

    The failed job of frame 3 names no input, so it cannot be placed. Returns the run and the jobs by name.
    """
    register_datasets(conn, DATASET)
    run = create_run(conn, "tester", "difference map", "abc123", SETTINGS, SURVEY, DATASET)
    change(conn, [{"open": {"survey": SURVEY, "dataset": DATASET, "run": run}}], "tester", "live")
    l2 = {expid: publish_l2(conn, tmp_path, run, expid, 6.0 + expid, program)
          for expid, program in ((1, 7), (2, 9), (3, 7))}

    def difference(expid: int, with_input: bool = True, expects: bool = False) -> int:
        inputs = [{"product": "l2files", "key": key(expid), "source_job": l2[expid]}] if with_input else []
        return create_job(conn, run, "difference", {"expid": expid, "sca": SCA, "fid": FID}, inputs=inputs,
                          expects=[{"product": "diffimages", "key": key(expid), "binding": None}] if expects else [])

    jobs = {"made": difference(1, expects=True), "recovered": difference(1), "failed": difference(2),
            "unplaced": difference(3, with_input=False)}
    with conn, conn.cursor() as cur:
        cur.execute("SELECT field, ra0, dec0, ra1, dec1, ra2, dec2, ra3, dec3, ra4, dec4 FROM l2files WHERE rid = 1")
        frame = dict(zip([d[0] for d in cur.description], cur.fetchone()))
        cur.execute("UPDATE jobs SET state = 'failed', refusal = 'no reference' WHERE id = ANY(%s)",
                    ([jobs["recovered"], jobs["failed"], jobs["unplaced"]],))
    image = {"pid": 1, **key(1), "rid": 1, "rfid": 1, **frame, "jd": 2461000.5, "infobitssci": 0, "infobitsref": 0,
             "filename": "file:///diff/1.fits", "checksum": "0" * 32, "status": 1}
    publish(conn, jobs["made"], 1, write_attempt(tmp_path / "diff", {"diffimages": [image]}))
    return run, jobs


def test_a_runs_scope_is_its_difference_images_and_its_failed_jobs_placed_by_their_input(connect, tmp_path):
    conn = connect()
    run, jobs = seed(conn, tmp_path)
    with conn, conn.cursor() as cur:
        made, failed = dc.read_differences(cur, run, DATASET, None)
    assert [(r["expid"], len(r["corners"][0])) for r in made] == [(1, 4)]
    assert [(r["job"], r["expid"], r["corners"] is not None) for r in failed] == [
        (jobs["recovered"], 1, True), (jobs["failed"], 2, True), (jobs["unplaced"], 3, False)]
    outlined, recovered, unplaced = dc.split_failed(made, failed)
    assert ([r["job"] for r in outlined], recovered, unplaced) == ([jobs["failed"]], 1, 1)


def test_a_datasets_scope_is_its_official_images_and_a_program_narrows_the_frames(connect, tmp_path):
    conn = connect()
    _, jobs = seed(conn, tmp_path)
    with conn, conn.cursor() as cur:
        made, failed = dc.read_differences(cur, None, DATASET, None)
        assert ([r["expid"] for r in made], len(failed)) == ([1], 3)
        made, failed = dc.read_differences(cur, None, DATASET, 9)
        assert (made, [r["job"] for r in failed]) == ([], [jobs["failed"]])
        made, failed = dc.read_differences(cur, None, DATASET, 7)
        assert ([r["expid"] for r in made], [r["job"] for r in failed]) == (
            [1], [jobs["recovered"], jobs["unplaced"]])


def test_the_command_draws_the_figure_and_prints_its_counts(connect, tmp_path, capsys):
    conn = connect()
    run, _ = seed(conn, tmp_path)
    out = tmp_path / "report"
    assert dc.main(["--run", str(run), "--out", str(out), "--filter", "F146", "--json"]) == 0
    figure = out / f"differences-run-{run}-W146.png"
    assert json.loads(capsys.readouterr().out) == [
        {"filter": "W146", "made": 1, "failed": 1, "recovered": 1, "unplaced": 1, "references": 0,
         "figure": str(figure)}]
    assert figure.stat().st_size > 5000
    assert dc.main(["--run", str(run), "--out", str(out), "--filter", "F062", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == []
    assert dc.main(["--run", str(run + 1000), "--out", str(out)]) == 65
