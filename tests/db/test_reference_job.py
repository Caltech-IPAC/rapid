"""``job local --stage reference`` publishes a reference from the two L2 rows its job names.

Contract: under a live run, a reference job whose inputs are two published
``l2files`` rows coadds them (fake tools), and its ``refimages`` row binds
to the job's expected key; the official views show the row, its two
``refimimages`` members (the named L2 rows), its mosaic catalog and its
``refimmeta`` row (`dev`'s columns, ``npucatsources`` null), all under the
one ``rfid`` the database drew. Under ``selection_type =
"coverage"`` a coadd that covers the minimum publishes and binds, its
stored manifest recording the measured fraction, and one whose coverage
map is short of it fails: exit 65, the row ``failed`` with the fraction as
its reason, no ``refimages`` or ``refimmeta`` row and no binding.
"""

from __future__ import annotations

import json
from datetime import datetime

from rapidpipe.cli import main as cli
from rapidpipe.foundation import change, create_job, create_run, publish
from tests.support import fakereftools
from tests.support.fakereftools import FRAMES, RTID, write_frames
from rapidpipe.stages import reference
from rapidpipe.science.spatial import field_center, healpix_indexes
from tests.db.foundation_helpers import register_datasets, write_attempt
from tests.unit.test_reference_stage import settings

SURVEY, DATASET, FID, SCA = "S", "D", 8, 1


def l2_row(expid: int, rid: int, path, mjdobs: float) -> dict:
    ra, dec = fakereftools.TILE_CENTRE
    corners = {f"{a}{i}": (ra if a == "ra" else dec) for i in range(5) for a in ("ra", "dec")}
    return {"rid": rid, "dataset": DATASET, "expid": expid, "sca": SCA, "fid": FID,
            "field": RTID, "hp6": 0, "hp9": 0, "dateobs": datetime(2027, 10, 7),
            "mjdobs": mjdobs, "exptime": 140.0, "filename": path.as_uri(), "checksum": "0" * 32,
            "crval1": ra, "crval2": dec, "crpix1": 48.5, "crpix2": 48.5, "cd11": -3e-5,
            "cd12": 0.0, "cd21": 0.0, "cd22": 3e-5, "ra": ra, "dec": dec, **corners}


def query(conn, sql, params=()):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall()
    conn.commit()
    return rows


def test_job_local_publishes_a_bound_reference_from_two_named_l2_rows(connect, tmp_path,
                                                                     monkeypatch, capsys):
    conn = connect()
    register_datasets(conn, DATASET)
    run = create_run(conn, "tester", "reference", "abc123", settings(infobits={"t08": 1}), SURVEY, DATASET)
    change(conn, [{"open": {"survey": SURVEY, "dataset": DATASET, "run": run}}], "tester", "live")
    paths = write_frames(tmp_path / "l2")[:2]
    l2_job = create_job(conn, run, "import", {})
    publish(conn, l2_job, 1, write_attempt(tmp_path / "import", {"l2files": [
        l2_row(100 + n, 7000 + n, path, FRAMES[n][4]) for n, path in enumerate(paths)]}))

    monkeypatch.setattr(reference, "toolkit", fakereftools.fake_toolkit)
    monkeypatch.setenv("RAPIDPIPE_WORK", str(tmp_path / "work"))
    monkeypatch.setenv("RAPIDPIPE_OUTPUTS_ROOT", (tmp_path / "outputs").as_uri())
    inputs = [{"product": "l2files", "source_job": l2_job,
               "key": {"dataset": DATASET, "expid": 100 + n, "sca": SCA, "fid": FID}}
              for n in range(2)]
    key = {"dataset": DATASET, "field": RTID, "fid": FID}
    code = cli.main(["job", "local", "--run", str(run), "--stage", "reference",
                     "--scope", json.dumps({"field": RTID, "fid": FID, "sca": SCA}),
                     "--inputs", json.dumps(inputs),
                     "--expects", json.dumps([{"product": "refimages", "key": key,
                                               "binding": None}])])
    result = json.loads(capsys.readouterr().out)
    assert code == 0 and result["published"] and result["group"] is not None

    ((job, rfid, nframes),) = query(conn, "SELECT job, rfid, nframes FROM refimages_official")
    assert (job, nframes) == (result["job"], 2)
    assert query(conn, "SELECT rid FROM refimimages_official WHERE rfid = %s ORDER BY rid",
                 (rfid,)) == [(7000,), (7001,)]
    assert query(conn, "SELECT cattype FROM refimcatalogs_official WHERE rfid = %s",
                 (rfid,)) == [(1,)]
    ((meta_job, field, fid, frames, hp6, hp9, low, high, cov, nsx, npu),) = query(
        conn, "SELECT job, field, fid, nframes, hp6, hp9, mjdobsmin, mjdobsmax, cov5percent,"
              " nsxcatsources, npucatsources FROM refimmeta_official WHERE rfid = %s", (rfid,))
    assert (meta_job, field, fid, frames) == (result["job"], RTID, FID, 2)
    assert (hp6, hp9) == healpix_indexes(*field_center(RTID))
    assert (low, high) == (min(FRAMES[0][4], FRAMES[1][4]), max(FRAMES[0][4], FRAMES[1][4]))
    assert query(conn, "SELECT cov5percent FROM refimages WHERE rfid = %s", (rfid,)) == [(cov,)]
    assert nsx > 0 and npu is None


def test_job_local_under_coverage_publishes_a_covered_reference_and_fails_a_short_one_with_exit_65(
        connect, tmp_path, monkeypatch, capsys):
    conn = connect()
    paths = write_frames(tmp_path / "l2")[:2]
    monkeypatch.setattr(reference, "toolkit", fakereftools.fake_toolkit)
    monkeypatch.setenv("RAPIDPIPE_WORK", str(tmp_path / "work"))
    monkeypatch.setenv("RAPIDPIPE_OUTPUTS_ROOT", (tmp_path / "outputs").as_uri())
    key = {"dataset": DATASET, "field": RTID, "fid": FID}
    outcomes = {}
    register_datasets(conn, DATASET)
    for minimum, tolerance in ((0.3, 0.05), (0.95, 0.7)):
        run = create_run(conn, "tester", "coverage", "abc123",
                         settings(selection={"selection_type": "coverage", "min_coverage_fraction": minimum,
                                             "coverage_estimate_tolerance": tolerance},
                                  infobits={"t08": 1}), f"S{minimum}", DATASET)
        change(conn, [{"open": {"survey": f"S{minimum}", "dataset": DATASET, "run": run}}], "tester", "live")
        l2_job = create_job(conn, run, "import", {})
        ra, dec = fakereftools.TILE_CENTRE
        half = fakereftools.NAXIS * fakereftools.PIXEL_SCALE_DEG / 2
        rows = [l2_row(100 + n, 7000 + 10 * run + n, path, FRAMES[n][4]) for n, path in enumerate(paths)]
        for row in rows:                    # the frames' own corners, in order around them
            row.update(ra1=ra + half, dec1=dec - half, ra2=ra - half, dec2=dec - half,
                       ra3=ra - half, dec3=dec + half, ra4=ra + half, dec4=dec + half)
        publish(conn, l2_job, 1, write_attempt(tmp_path / f"import-{run}", {"l2files": rows}))
        inputs = [{"product": "l2files", "source_job": l2_job,
                   "key": {"dataset": DATASET, "expid": 100 + n, "sca": SCA, "fid": FID}} for n in range(2)]
        code = cli.main(["job", "local", "--run", str(run), "--stage", "reference",
                         "--scope", json.dumps({"field": RTID, "fid": FID, "sca": SCA}),
                         "--inputs", json.dumps(inputs),
                         "--expects", json.dumps([{"product": "refimages", "key": key, "binding": None}])])
        capsys.readouterr()
        ((job,),) = query(conn, "SELECT id FROM jobs WHERE run = %s AND stage = 'reference'", (run,))
        outcomes[minimum] = (code, job)

    code, job = outcomes[0.3]
    assert code == 0
    ((state, measured),) = query(conn, "SELECT state, manifest -> 'reference' -> 'coverage' ->> 'measured'"
                                       " FROM jobs WHERE id = %s", (job,))
    assert state == "published" and 0.3 <= float(measured) < 1.0
    assert query(conn, "SELECT count(*) FROM official WHERE job = %s AND closed_at IS NULL", (job,)) == [(1,)]

    code, job = outcomes[0.95]
    ((state, exit_code, refusal),) = query(conn, "SELECT state, exit_code, refusal FROM jobs WHERE id = %s", (job,))
    assert (code, state, exit_code) == (65, "failed", 65) and "measured coverage " in refusal
    assert query(conn, "SELECT count(*) FROM refimages WHERE job = %s", (job,)) == [(0,)]
    assert query(conn, "SELECT count(*) FROM refimmeta WHERE job = %s", (job,)) == [(0,)]
    assert query(conn, "SELECT count(*) FROM official WHERE job = %s", (job,)) == [(0,)]
