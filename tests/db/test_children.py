"""sources' child tables: one per UT observation date and SCA, inheriting it, made and loaded by COPY at publish.

``database/schema.sql``'s ``create_catalog_child`` makes a child that
inherits ``sources``; ``rapidpipe.foundation.publish`` calls it before it
loads a set and then loads each child by ``COPY``. Run by foundation.yml
against database/schema.sql.
"""

from __future__ import annotations

import math
from concurrent.futures import ThreadPoolExecutor

import pytest
from psycopg2 import errors

from rapidpipe.foundation import publish
from tests.db.foundation_helpers import (
    DATASET, new_job, new_run, register_datasets, wait_until_blocked, write_attempt,
)

#: MJD 61348 is 2026-11-04; MJD days begin at 0h UT.
NOV4 = 61348.0


def source_rows(mjdobs: float, sca: int, n: int = 3, expid: int = 1) -> list[dict]:
    """``n`` sources of one set, every column of ``sources`` but ``job``."""
    return [{"sid": sid, "dataset": DATASET, "expid": expid, "sca": sca, "fid": 1, "pid": 1,
             "id": sid, "isdiffpos": True, "field": 1, "hp6": 1, "hp9": 1, "mjdobs": mjdobs,
             "ra": 10.0 + sid, "dec": -5.0, "xfit": 1.0, "yfit": 1.0, "xerr": 0.1, "yerr": 0.1,
             "fluxfit": 100.0, "fluxerr": 1.0, "flags": 0, "qfit": 0.0, "cfit": 0.0,
             "redchi": 1.0, "npixfit": 25, "sharpness": 0.5, "roundness1": 0.0,
             "roundness2": 0.0, "peak": 10.0, "sumrat": 0.5, "nneg": 0, "nbad": 0,
             "rb": None, "rblabel": None} for sid in range(1, n + 1)]


def _publish(conn, tmp_path, rows: list[dict], live_run: int | None = None) -> int:
    run = live_run if live_run is not None else new_run(conn)
    key = {"dataset": DATASET, "expid": rows[0]["expid"], "sca": rows[0]["sca"], "fid": 1}
    expects = [{"product": "sources", "key": key, "binding": None}] if live_run else ()
    job = new_job(conn, run, expects=expects)
    publish(conn, job, 1, write_attempt(tmp_path / f"job-{job}", {"sources": rows}))
    return job


def _children(conn) -> list[str]:
    with conn.cursor() as cur:
        cur.execute("SELECT inhrelid::regclass::text FROM pg_inherits"
                    " WHERE inhparent = 'sources'::regclass ORDER BY 1")
        children = [r[0] for r in cur.fetchall()]
    conn.commit()
    return children


def _one(conn, query, params=()):
    with conn.cursor() as cur:
        cur.execute(query, params)
        rows = cur.fetchall()
    conn.commit()
    return rows


def test_a_published_set_lands_in_its_date_and_sca_child_and_the_parent_holds_none(connect, tmp_path):
    conn = connect()
    job = _publish(conn, tmp_path, source_rows(NOV4 + 0.7, 8), live_run=new_run(conn, live=True))

    assert _one(conn, "SELECT tableoid::regclass::text, count(*) FROM sources GROUP BY 1") == [
        ("sources_20261104_8", 3)]
    assert _one(conn, "SELECT count(*) FROM ONLY sources") == [(0,)]
    assert _one(conn, "SELECT count(*) FROM sources_official WHERE job = %s", (job,)) == [(3,)]
    assert _one(conn, "SELECT relpersistence FROM pg_class WHERE relname = 'sources_20261104_8'") == [
        ("p",)]                                                  # logged


def test_copy_keeps_nulls_booleans_nan_and_every_digit(connect, tmp_path):
    conn = connect()
    rows = source_rows(NOV4 + 0.123456789012345, 5, n=2)
    rows[0].update(isdiffpos=False, rb=float("nan"), rblabel=-1, ra=123.45678901234567)
    rows[1].update(sumrat=None, nneg=None, nbad=None)
    job = _publish(conn, tmp_path, rows)

    got = _one(conn, "SELECT sid, isdiffpos, rb, rblabel, ra, mjdobs, sumrat, nneg, nbad, job"
                     " FROM sources_20261104_5 ORDER BY sid")
    assert got[0][:4] == (1, False, got[0][2], -1) and math.isnan(got[0][2])
    assert got[0][4] == 123.45678901234567 and got[0][5] == NOV4 + 0.123456789012345
    assert got[1][1:4] == (True, None, None) and got[1][6:9] == (None, None, None)
    assert {r[9] for r in got} == {job}


def test_a_child_is_reused_and_each_new_date_or_sca_gets_its_own(connect, tmp_path):
    conn = connect()
    _publish(conn, tmp_path, source_rows(NOV4 + 0.2, 8))
    _publish(conn, tmp_path, source_rows(NOV4 + 0.9, 8))
    _publish(conn, tmp_path, source_rows(NOV4 + 0.5, 17))
    _publish(conn, tmp_path, source_rows(NOV4 + 1.1, 8))

    assert _children(conn) == ["sources_20261104_17", "sources_20261104_8", "sources_20261105_8"]
    assert _one(conn, "SELECT tableoid::regclass::text, count(*) FROM sources GROUP BY 1 ORDER BY 1") == [
        ("sources_20261104_17", 3), ("sources_20261104_8", 6), ("sources_20261105_8", 3)]


@pytest.mark.parametrize("mjdobs, child", [(NOV4 + 0.99999, "sources_20261104_3"),
                                           (NOV4 + 1.0, "sources_20261105_3")])
def test_the_child_is_named_for_the_ut_date_of_mjdobs(conn, mjdobs, child):
    with conn.cursor() as cur:
        cur.execute("SELECT create_catalog_child('sources', %s, 3)", (mjdobs,))
        assert cur.fetchone()[0] == child


def _job(cur) -> int:
    register_datasets(cur, "D")
    cur.execute("INSERT INTO runs (who, why, revision, settings, survey, dataset)"
                " VALUES ('t', 't', 'r', '{}', 'S', 'D') RETURNING id")
    cur.execute("INSERT INTO jobs (run, stage, scope) VALUES (%s, 'difference', '{}')"
                " RETURNING id", (cur.fetchone()[0],))
    return cur.fetchone()[0]


def _insert(cur, table: str, job: int, row: dict) -> None:
    cur.execute(f"INSERT INTO {table} (job, {', '.join(row)})"
                f" VALUES (%s, {', '.join(['%s'] * len(row))})", (job, *row.values()))


def test_the_parent_refuses_a_row_and_a_child_refuses_another_date_or_sca(conn):
    with conn.cursor() as cur:
        job = _job(cur)
        cur.execute("SELECT create_catalog_child('sources', %s, 4)", (NOV4 + 0.5,))
        cur.execute("SAVEPOINT s")
        with pytest.raises(errors.CheckViolation, match="sources_holds_no_rows"):
            _insert(cur, "sources", job, source_rows(NOV4 + 0.5, 4, n=1)[0])
        cur.execute("ROLLBACK TO SAVEPOINT s")
        for mjdobs, sca in ((NOV4 + 0.5, 5), (NOV4 + 1.5, 4)):
            with pytest.raises(errors.CheckViolation, match="sources_20261104_4_date_sca"):
                _insert(cur, "sources_20261104_4", job, source_rows(mjdobs, sca, n=1)[0])
            cur.execute("ROLLBACK TO SAVEPOINT s")
        _insert(cur, "sources_20261104_4", job, source_rows(NOV4 + 0.5, 4, n=1)[0])
        with pytest.raises(errors.UniqueViolation):         # (job, sid) within the child
            _insert(cur, "sources_20261104_4", job, source_rows(NOV4 + 0.6, 4, n=1)[0])


def test_a_query_on_a_date_or_sca_skips_the_other_children(conn):
    with conn.cursor() as cur:
        for mjdobs, sca in ((NOV4 + 0.5, 4), (NOV4 + 0.5, 6), (NOV4 + 1.5, 4)):
            cur.execute("SELECT create_catalog_child('sources', %s, %s)", (mjdobs, sca))
        cur.execute("EXPLAIN SELECT * FROM sources WHERE sca = 6 AND mjdobs >= %s AND mjdobs < %s",
                    (NOV4, NOV4 + 1))
        plan = "\n".join(r[0] for r in cur.fetchall())
    assert "sources_20261104_6" in plan
    assert "sources_20261104_4" not in plan and "sources_20261105_4" not in plan


def test_the_function_makes_children_of_the_catalog_tables_only(conn):
    with conn.cursor() as cur:
        with pytest.raises(errors.RaiseException, match="not a catalog table with children"):
            cur.execute("SELECT create_catalog_child('jobs', %s, 1)", (NOV4,))


def test_two_callers_making_one_child_both_get_it(connect):
    """The second waits on the first's advisory lock, then finds the child made."""
    first, second, observer = connect(), connect(), connect()
    with first.cursor() as cur:
        cur.execute("SELECT create_catalog_child('sources', %s, 12)", (NOV4 + 0.3,))
        made = cur.fetchone()[0]
    with second.cursor() as cur:
        cur.execute("SELECT pg_backend_pid()")
        pid = cur.fetchone()[0]
    second.commit()

    def call():
        with second.cursor() as cur:
            cur.execute("SELECT create_catalog_child('sources', %s, 12)", (NOV4 + 0.6,))
            name = cur.fetchone()[0]
        second.commit()
        return name

    with ThreadPoolExecutor(1) as pool:
        waiting = pool.submit(call)
        wait_until_blocked(observer, pid)
        first.commit()
        assert waiting.result(timeout=10) == made == "sources_20261104_12"
    assert _children(observer) == ["sources_20261104_12"]


def xsource_rows(mjdobs: float, sca: int, n: int = 2) -> list[dict]:
    """``n`` xsources of one set, every column of ``xsources`` but ``job``."""
    floats = ("ra", "dec", "x", "y", "fluxap", "fluxap1", "fluxap2", "fluxap3", "fluxap4", "fluxap5",
              "fluxerrap", "fluxerrap1", "fluxerrap2", "fluxerrap3", "fluxerrap4", "fluxerrap5",
              "awinworld", "bwinworld", "awinimage", "bwinimage", "fwhmimage", "classstar")
    return [{"xsid": i, "dataset": DATASET, "expid": 1, "sca": sca, "fid": 1, "pid": 1, "num": i,
             "isdiffpos": i == 1, **{name: 1.5 for name in floats}, "flags": 0, "field": 1,
             "hp6": 1, "hp9": 1, "mjdobs": mjdobs, "rb": None, "nneg": 0, "nbad": 0,
             "sumrat": 0.8, "sharpness": 0.5, "roundness1": 0.0, "roundness2": 0.0,
             "fluxfit": 10.0, "snrfit": 9.0, "redchi": 1.0, "npixfit": 25, "flagsfit": 0,
             "cfit": 0.0, "rblabel": -1} for i in range(1, n + 1)]


def test_a_sets_xsources_load_into_their_own_child_and_are_official_with_its_sources(connect, tmp_path):
    conn = connect()
    run = new_run(conn, live=True)
    key = {"dataset": DATASET, "expid": 1, "sca": 8, "fid": 1}
    job = new_job(conn, run, expects=[{"product": "sources", "key": key, "binding": None}])
    publish(conn, job, 1, write_attempt(tmp_path / "attempt", {
        "sources": source_rows(NOV4 + 0.7, 8), "xsources": xsource_rows(NOV4 + 0.7, 8)}))

    assert _one(conn, "SELECT tableoid::regclass::text, count(*) FROM xsources GROUP BY 1") == [
        ("xsources_20261104_8", 2)]
    assert _one(conn, "SELECT count(*) FROM ONLY xsources") == [(0,)]
    assert _one(conn, "SELECT xsid, isdiffpos, rb, rblabel FROM xsources_official"
                      " WHERE job = %s ORDER BY xsid", (job,)) == [(1, True, None, -1), (2, False, None, -1)]
    with conn.cursor() as cur:
        cur.execute("UPDATE official SET closed_group = 9, closed_by = 't', closed_at = now(),"
                    " closed_why = 't' WHERE product = 'sources' AND job = %s", (job,))
    conn.commit()
    assert _one(conn, "SELECT count(*) FROM xsources_official WHERE job = %s", (job,)) == [(0,)]


POSITION_ERRORS = ("errx2win", "erry2win", "errxywin", "errawinworld", "errbwinworld",
                   "errthetawinworld")


def test_a_sets_position_errors_load_and_a_set_written_without_them_reads_null(connect, tmp_path):
    """The six SExtractor position-error columns are nullable: a set written before them (a job on
    an older image) still loads, beside one that has them."""
    conn = connect()
    run = new_run(conn, live=True)
    values = dict(zip(POSITION_ERRORS, (4.0e-4, 9.0e-4, -1.0e-4, 4.0e-7, 3.0e-7, 30.0)))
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
    stored, older = (_one(conn, f"SELECT {columns} FROM xsources_20261104_8 WHERE job = %s", (job,))
                     for job in jobs)
    assert stored == [pytest.approx((4.0e-4, 9.0e-4, -1.0e-4, None, 3.0e-7, 30.0))]
    assert older == [(None,) * 6]
    assert _one(conn, "SELECT count(*) FROM ONLY xsources") == [(0,)]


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

    stored, older = (_one(conn, "SELECT x2win, y2win, xywin FROM xsources_20261104_8 WHERE job = %s", (job,))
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


@pytest.mark.parametrize("parent", ["sources", "xsources"])
@pytest.mark.parametrize("mjdobs", [NOV4, NOV4 + 0.99999, NOV4 + 1.0, 60676.5, 51544.0])
def test_the_python_child_name_is_the_functions(conn, parent, mjdobs):
    """rapidpipe.foundation.children.child_name names the child create_catalog_child makes."""
    from rapidpipe.foundation.children import child_name

    with conn.cursor() as cur:
        cur.execute("SELECT create_catalog_child(%s, %s, 18)", (parent, mjdobs))
        assert cur.fetchone()[0] == child_name(parent, mjdobs, 18)
