"""The run account read from the schema: each case of a small run lands in its category.

Contract (:func:`rapidpipe.foundation.account.account`): a run with a published
chain (L2 file, difference, packet set sent), a failed difference, a
difference still running, a set the quality gate holds and a set unsent past
its send window reports each in its own category; the failure and the unsent
set are under ``attention`` and the running job under ``outstanding``, so the
exit status is 1; its quality medians stand beside the dataset's earlier
run's, and an input version the earlier run never recorded is ``new``. Under
a run that is not live, its jobs published unbound are counted ``unbound`` and
need no attention. A published packet set whose manifest lists a catalog under
``packet.catalogs_failed`` is counted under that catalog in ``matches_not_run``
and needs attention; a failed job's list is not read. The comparison reads the dataset's five most recent earlier
runs with a published job and names them; a sixth-oldest is not read. Run by
database-tests.yml against database/schema.sql.
"""

from __future__ import annotations

import datetime

from psycopg2.extras import Json

from rapidpipe.exitcodes import ExitCode
from rapidpipe.foundation import account, publish_kafka
from rapidpipe.foundation.publish import NOT_LIVE
from tests.db.foundation_helpers import register_datasets

D, SCA, FID, FIELD = "D", 1, 1, 7
FATAL = 1 << 13                     # usable fraction, in the shipped [gate] fatal mask


def _run(cur, live: bool = False) -> int:
    cur.execute("INSERT INTO runs (who, why, revision, settings, survey, dataset)"
                " VALUES ('t', 't', 'r', '{}', 'S', %s) RETURNING id", (D,))
    run = cur.fetchone()[0]
    if live:
        cur.execute("INSERT INTO official (run, survey, dataset, opened_group, opened_by, opened_why)"
                    " VALUES (%s, 'S', %s, 1, 't', 't')", (run, D))
    return run


def _job(cur, run: int, stage: str, scope: dict, state: str = "published", refusal: str | None = None,
         manifest: dict | None = None) -> int:
    cur.execute("INSERT INTO jobs (run, stage, scope, state, published_attempt, refusal, manifest, ended)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, now() - make_interval(secs => %s)) RETURNING id",
                (run, stage, Json(scope), state, 1 if state == "published" else None, refusal,
                 Json(manifest or {}), 2 * publish_kafka.SETTLE_S))
    return cur.fetchone()[0]


def _bind(cur, job: int, product: str, key: dict) -> None:
    cur.execute("INSERT INTO official (product, key, job, opened_group, opened_by, opened_why)"
                " VALUES (%s, %s, %s, 1, 't', 't')", (product, Json(key), job))


def _key(expid: int) -> dict:
    return {"dataset": D, "expid": expid, "sca": SCA, "fid": FID}


def _intake(cur, run: int, expid: int, romancal: str) -> None:
    """A published intake job of exposure ``expid`` with its official L2 row."""
    job = _job(cur, run, "intake", {"dataset": D, "file": f"stem{expid}", "expid": expid},
               manifest={"provenance": {"romancal": romancal}})
    row = {**_key(expid), "field": FIELD, "hp6": 0, "hp9": 0, "dateobs": datetime.datetime(2026, 10, 1),
           "mjdobs": 61000.0 + expid, "exptime": 60.0, "filename": f"l2-{expid}.fits", "checksum": "0" * 32,
           "crval1": 10.0, "crval2": -5.0, "crpix1": 1.0, "crpix2": 1.0, "cd11": 1e-5, "cd12": 0.0,
           "cd21": 0.0, "cd22": 1e-5, "ra": 10.0, "dec": -5.0, "overlapfields": [FIELD],
           **{f"{c}{n}": v for n in range(5) for c, v in (("ra", 10.0), ("dec", -5.0))}}
    cur.execute(f"INSERT INTO l2files (job, {', '.join(row)}) VALUES (%s, {', '.join(['%s'] * len(row))})",
                (job, *row.values()))
    _bind(cur, job, "l2files", _key(expid))


def _difference(cur, run: int, expid: int, infobitssci: int, usable: float) -> int:
    """A published, bound difference of exposure ``expid`` with its ``diffimages`` row."""
    scope = {"expid": expid, "sca": SCA, "fid": FID}
    job = _job(cur, run, "difference", scope, manifest={"metrics": {"usable_fraction": usable}})
    corners = {f"{a}{n}": 0.0 for n in range(5) for a in ("ra", "dec")}
    cur.execute("INSERT INTO diffimages (job, dataset, expid, sca, fid, field, " + ", ".join(corners)
                + ", infobitssci, infobitsref, filename) VALUES (%s, %s, %s, %s, %s, %s, "
                + ", ".join(["%s"] * len(corners)) + ", %s, 0, 'f')",
                (job, D, expid, SCA, FID, FIELD, *corners.values(), infobitssci))
    _bind(cur, job, "diffimages", _key(expid))
    _bind(cur, job, "sources", _key(expid))
    return job


def _packet(cur, run: int, expid: int, difference: int) -> int:
    """A published, bound, unstamped packet set of ``expid`` that ended long past its send window."""
    job = _job(cur, run, "packet", {"expid": expid, "sca": SCA, "fid": FID})
    cur.execute("INSERT INTO job_inputs (job, kind, product, key, source_job)"
                " VALUES (%s, 'input', 'sources', %s, %s)", (job, Json(_key(expid)), difference))
    _bind(cur, job, "packets", _key(expid))
    return job


def test_each_case_of_a_small_run_lands_in_its_category(connect):
    conn = connect()
    with conn.cursor() as cur:
        register_datasets(cur, D)
        earlier = _run(cur)
        _job(cur, earlier, "intake", {"dataset": D, "file": "old", "expid": 99},
             manifest={"provenance": {"romancal": "0.19.0"}})
        _job(cur, earlier, "difference", {"expid": 99, "sca": SCA, "fid": FID},
             manifest={"metrics": {"usable_fraction": 0.5}})
        run = _run(cur, live=True)
        for expid in range(1, 6):
            _intake(cur, run, expid, "0.19.0" if expid == 1 else "0.20.0")
        reference = _job(cur, run, "reference", {"field": FIELD, "fid": FID, "sca": SCA})
        _bind(cur, reference, "refimages", {"dataset": D, "field": FIELD, "fid": FID})
        chain = _packet(cur, run, 1, _difference(cur, run, 1, 0, 0.9))           # a published chain, sent
        cur.execute("UPDATE jobs SET kafka_published_at = ended + interval '1 minute' WHERE id = %s", (chain,))
        failed = _job(cur, run, "difference", {"expid": 2, "sca": SCA, "fid": FID}, "failed",
                      "Batch FAILED: Essential container in task exited")
        _job(cur, run, "difference", {"expid": 3, "sca": SCA, "fid": FID}, "running")
        held = _packet(cur, run, 4, _difference(cur, run, 4, FATAL, 0.9))
        unsent = _packet(cur, run, 5, _difference(cur, run, 5, 0, 0.9))
    conn.commit()

    got = account.account(conn, run)

    assert got["live"] is True and got["compared_with"] == [earlier]
    inputs = got["completeness"]["inputs"]
    assert (inputs["difference_published"], inputs["difference_failed"], inputs["difference_outstanding"],
            inputs["unaccounted"]) == (3, 1, 1, 0)
    assert got["completeness"]["differences"]["packet_set_published"] == 3
    delivery = got["delivery"]
    assert (delivery["official"], delivery["sent"], delivery["held"], delivery["unsent_past_window"],
            delivery["in_window"]) == (3, 1, 1, 1, 0)
    assert delivery["examples"] == {"held": [held], "unsent_past_window": [unsent]}
    assert got["jobs"]["stages"]["difference"] == {"launched": 0, "running": 1, "published": 3, "failed": 1,
                                                   "refused": 0, "unbound": 0}
    assert got["jobs"]["failures"] == [{"stage": "difference", "refusal": "Batch FAILED", "jobs": 1,
                                        "example": failed}]
    usable = got["quality"]["difference"]["usable_fraction"]
    assert (usable["run"], usable["jobs"], usable["earlier"], usable["earlier_jobs"]) == (0.9, 3, 0.5, 1)
    assert got["inputs_seen"]["romancal"] == [{"value": "0.19.0", "files": 1, "new": False},
                                              {"value": "0.20.0", "files": 4, "new": True}]
    assert len(got["attention"]) == 2 and got["outstanding"] == ["1 jobs are launched or running"]
    assert account.exit_status(got) == ExitCode.FAILURE


def test_a_run_that_is_not_live_publishing_unbound_needs_no_attention(connect):
    conn = connect()
    with conn.cursor() as cur:
        register_datasets(cur, D)
        run = _run(cur)
        intake = _job(cur, run, "intake", {"dataset": D, "file": "stem1", "expid": 1},
                      refusal=NOT_LIVE.format(run=run))
        cur.execute("UPDATE jobs SET ended = now() WHERE id = %s", (intake,))
    conn.commit()
    got = account.account(conn, run)
    assert got["live"] is False
    assert (got["jobs"]["stages"]["intake"]["unbound"], got["jobs"]["failures"]) == (1, [])
    assert got["attention"] == [] and account.exit_status(got) == ExitCode.SUCCESS


def test_a_published_packet_set_whose_catalog_match_did_not_run_needs_attention(connect):
    conn = connect()
    with conn.cursor() as cur:
        register_datasets(cur, D)
        run = _run(cur)
        scope = {"expid": 1, "sca": SCA, "fid": FID}
        both = _job(cur, run, "packet", scope, manifest={"packet": {"catalogs_failed": ["lvs", "ned"]}})
        _job(cur, run, "packet", scope, manifest={"packet": {"catalogs_failed": ["ned"]}})
        _job(cur, run, "packet", scope, manifest={"packet": {"catalogs_failed": []}})
        _job(cur, run, "packet", scope)                                   # a manifest without the list
        _job(cur, run, "packet", scope, "failed", manifest={"packet": {"catalogs_failed": ["gaia"]}})
    conn.commit()
    got = account.account(conn, run)
    assert got["matches_not_run"] == [{"catalog": "lvs", "sets": 1, "example": both},
                                      {"catalog": "ned", "sets": 2, "example": both}]
    assert [line.split(" match")[0] for line in got["attention"][1:]] == [    # after the failed job's line
        "1 packet sets issued without their lvs", "2 packet sets issued without their ned"]
    assert account.exit_status(got) == ExitCode.FAILURE


def test_the_comparison_reads_the_five_most_recent_earlier_runs_with_a_published_job(connect):
    conn = connect()
    with conn.cursor() as cur:
        register_datasets(cur, D)
        oldest = _run(cur)                               # the sixth most recent with a published job
        _job(cur, oldest, "intake", {"dataset": D, "file": "a", "expid": 90},
             manifest={"provenance": {"romancal": "0.1.0"}})
        _job(cur, oldest, "difference", {"expid": 90, "sca": SCA, "fid": FID},
             manifest={"metrics": {"usable_fraction": 100.0}})
        compared = []
        for n in range(6):
            earlier = _run(cur)
            if n == 2:                                   # no published job: not counted among the five
                _job(cur, earlier, "difference", {"expid": 91, "sca": SCA, "fid": FID}, "failed", "x: y")
                continue
            _job(cur, earlier, "difference", {"expid": 92 + n, "sca": SCA, "fid": FID},
                 manifest={"metrics": {"usable_fraction": 0.5}})
            compared.append(earlier)
        run = _run(cur, live=True)
        _job(cur, run, "intake", {"dataset": D, "file": "b", "expid": 1},
             manifest={"provenance": {"romancal": "0.1.0"}})
        _job(cur, run, "difference", {"expid": 1, "sca": SCA, "fid": FID},
             manifest={"metrics": {"usable_fraction": 0.9}})
    conn.commit()
    got = account.account(conn, run)
    assert got["compared_with"] == sorted(compared, reverse=True) and oldest not in got["compared_with"]
    usable = got["quality"]["difference"]["usable_fraction"]
    assert (usable["earlier"], usable["earlier_jobs"]) == (0.5, 5)
    assert got["inputs_seen"]["romancal"] == [{"value": "0.1.0", "files": 1, "new": True}]
