"""A set's detections loaded: each in its field's piece, official with its set, every value kept.

``sources`` and ``xsources`` are divided by sky (``database/schema.sql``);
``rapidpipe.foundation.publish`` gives each row its field's cell and loads the
table by one ``COPY``. Run by database-tests.yml against database/schema.sql.
"""

from __future__ import annotations

import math

import pytest

from rapidpipe.foundation import publish
from rapidpipe.products.spatial import sky_cell, sky_cells
from tests.db.foundation_helpers import (
    DATASET, NOV4, new_job, new_run, source_rows, write_attempt, xsource_rows,
)


def _publish(conn, tmp_path, rows: list[dict], live_run: int | None = None) -> int:
    run = live_run if live_run is not None else new_run(conn)
    key = {"dataset": DATASET, "expid": rows[0]["expid"], "sca": rows[0]["sca"], "fid": 1}
    expects = [{"product": "sources", "key": key, "binding": None}] if live_run else ()
    job = new_job(conn, run, expects=expects)
    publish(conn, job, 1, write_attempt(tmp_path / f"job-{job}", {"sources": rows}))
    return job


def _one(conn, query, params=()):
    with conn.cursor() as cur:
        cur.execute(query, params)
        rows = cur.fetchall()
    conn.commit()
    return rows


def test_a_published_set_s_rows_carry_their_fields_cells_and_the_job_names_them(connect, tmp_path):
    conn = connect()
    rows = [{**r, "field": f} for r, f in zip(source_rows(NOV4 + 0.7, 8), (800000, 800000, 900000))]
    job = _publish(conn, tmp_path, rows, live_run=new_run(conn, live=True))

    assert _one(conn, "SELECT count(*) FROM sources_official WHERE job = %s", (job,)) == [(3,)]
    assert _one(conn, "SELECT sid, cell FROM sources ORDER BY sid") == [
        (1, sky_cell(800000)), (2, sky_cell(800000)), (3, sky_cell(900000))]
    assert _one(conn, "SELECT cells FROM jobs WHERE id = %s", (job,)) == [(sky_cells([800000, 900000]),)]


def test_copy_keeps_nulls_booleans_nan_and_every_digit(connect, tmp_path):
    conn = connect()
    rows = source_rows(NOV4 + 0.123456789012345, 5, n=2)
    rows[0].update(isdiffpos=False, rb=float("nan"), rblabel=-1, ra=123.45678901234567)
    rows[1].update(sumrat=None, nneg=None, nbad=None)
    job = _publish(conn, tmp_path, rows)

    got = _one(conn, "SELECT sid, isdiffpos, rb, rblabel, ra, mjdobs, sumrat, nneg, nbad, job"
                     " FROM sources ORDER BY sid")
    assert got[0][:4] == (1, False, got[0][2], -1) and math.isnan(got[0][2])
    assert got[0][4] == 123.45678901234567 and got[0][5] == NOV4 + 0.123456789012345
    assert got[1][1:4] == (True, None, None) and got[1][6:9] == (None, None, None)
    assert {r[9] for r in got} == {job}


def test_an_xsources_scores_load_beside_it_by_scorer_and_version(connect, tmp_path):
    conn = connect()
    job = new_job(conn, new_run(conn))
    rows = [{**r, "field": f} for r, f in zip(xsource_rows(NOV4 + 0.7, 8), (800000, 900000))]
    scores = [{"xsid": r["xsid"], "field": r["field"], "scorer": "stand-in", "version": v, "score": 0.25 * r["xsid"]}
              for v in ("v1", "v2") for r in rows]
    publish(conn, job, 1, write_attempt(tmp_path / "attempt", {
        "sources": source_rows(NOV4 + 0.7, 8), "xsources": rows, "xsource_scores": scores}))

    assert _one(conn, "SELECT s.xsid, s.version, s.score FROM xsource_scores s JOIN xsources x"
                      " USING (job, xsid, cell) WHERE s.job = %s AND s.scorer = 'stand-in' ORDER BY 1, 2", (job,)) == [
        (1, "v1", 0.25), (1, "v2", 0.25), (2, "v1", 0.5), (2, "v2", 0.5)]


def test_a_sets_xsources_load_and_are_official_with_its_sources(connect, tmp_path):
    conn = connect()
    run = new_run(conn, live=True)
    key = {"dataset": DATASET, "expid": 1, "sca": 8, "fid": 1}
    job = new_job(conn, run, expects=[{"product": "sources", "key": key, "binding": None}])
    publish(conn, job, 1, write_attempt(tmp_path / "attempt", {
        "sources": source_rows(NOV4 + 0.7, 8), "xsources": xsource_rows(NOV4 + 0.7, 8)}))

    assert _one(conn, "SELECT xsid, isdiffpos, rb, rblabel FROM xsources_official"
                      " WHERE job = %s ORDER BY xsid", (job,)) == [(1, True, None, -1), (2, False, None, -1)]
    with conn.cursor() as cur:
        cur.execute("UPDATE official SET closed_group = 9, closed_by = 't', closed_at = now(),"
                    " closed_why = 't' WHERE product = 'sources' AND job = %s", (job,))
    conn.commit()
    assert _one(conn, "SELECT count(*) FROM xsources_official WHERE job = %s", (job,)) == [(0,)]


POSITION_ERRORS = ("errx2win", "erry2win", "errawinworld", "errbwinworld",
                   "errthetawinworld")


def test_a_sets_position_errors_load_and_a_set_written_without_them_reads_null(connect, tmp_path):
    """The six SExtractor position-error columns are nullable: a set written before them (a job on
    an older image) still loads, beside one that has them."""
    conn = connect()
    run = new_run(conn, live=True)
    values = dict(zip(POSITION_ERRORS, (4.0e-4, 9.0e-4, 4.0e-7, 3.0e-7, 30.0)))
    with_errors = [{**row, **values} for row in xsource_rows(NOV4 + 0.7, 8, n=1)]
    with_errors[0]["errawinworld"] = None            # one SExtractor could not compute
    jobs = []
    for expid, rows in ((1, with_errors), (2, xsource_rows(NOV4 + 0.7, 8, n=1))):
        key = {"dataset": DATASET, "expid": expid, "sca": 8, "fid": 1}
        rows = [{**row, "expid": expid} for row in rows]
        job = new_job(conn, run, expects=[{"product": "sources", "key": key, "binding": None}])
        publish(conn, job, 1, write_attempt(tmp_path / f"attempt{expid}", {
            "sources": source_rows(NOV4 + 0.7, 8, expid=expid), "xsources": rows}))
        jobs.append(job)

    columns = ", ".join(POSITION_ERRORS)
    stored, older = (_one(conn, f"SELECT {columns} FROM xsources WHERE job = %s", (job,))
                     for job in jobs)
    assert stored == [pytest.approx((4.0e-4, 9.0e-4, None, 3.0e-7, 30.0))]
    assert older == [(None,) * 5]


def test_a_sets_second_moments_load_and_a_set_written_without_them_reads_null(connect, tmp_path):
    """The three SExtractor second-moment columns are nullable, as the position errors are."""
    conn = connect()
    run = new_run(conn, live=True)
    with_moments = [{**row, "x2win": 0.61, "y2win": 0.58, "xywin": -0.047}
                    for row in xsource_rows(NOV4 + 0.7, 8, n=1)]
    jobs = []
    for expid, rows in ((1, with_moments), (2, xsource_rows(NOV4 + 0.7, 8, n=1))):
        key = {"dataset": DATASET, "expid": expid, "sca": 8, "fid": 1}
        rows = [{**row, "expid": expid} for row in rows]
        job = new_job(conn, run, expects=[{"product": "sources", "key": key, "binding": None}])
        publish(conn, job, 1, write_attempt(tmp_path / f"attempt{expid}", {
            "sources": source_rows(NOV4 + 0.7, 8, expid=expid), "xsources": rows}))
        jobs.append(job)

    stored, older = (_one(conn, "SELECT x2win, y2win, xywin FROM xsources WHERE job = %s", (job,))
                     for job in jobs)
    assert stored == [pytest.approx((0.61, 0.58, -0.047))]
    assert older == [(None,) * 3]


def test_a_set_with_its_sources_skipped_still_binds_and_its_xsources_are_official(connect, tmp_path):
    """[difference] skip_loading_sources_records: the set declares sources with no rows (empty_ok)."""
    conn = connect()
    run = new_run(conn, live=True)
    key = {"dataset": DATASET, "expid": 1, "sca": 8, "fid": 1}
    job = new_job(conn, run, expects=[{"product": "sources", "key": key, "binding": None}])
    prefix = write_attempt(tmp_path / "attempt", {"sources": [], "xsources": xsource_rows(NOV4 + 0.7, 8)})
    manifest = tmp_path / "attempt" / "manifest.json"
    manifest.write_text(manifest.read_text()[:-1] + ', "empty_ok": ["sources", "xsources"]}')
    result = publish(conn, job, 1, prefix)

    assert result["refusal"] is None and result["group"] is not None
    assert _one(conn, "SELECT count(*) FROM sources WHERE job = %s", (job,)) == [(0,)]
    assert _one(conn, "SELECT count(*) FROM xsources_official WHERE job = %s", (job,)) == [(2,)]
