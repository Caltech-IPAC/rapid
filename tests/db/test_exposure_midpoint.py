"""``l2files.mjdmid`` and ``forced.mjdmid``: an exposure's mid-time, through the publisher.

Contracts (rapid_docs decision-exposure-midpoint): a published row keeps
the mid-time it was written with, to every digit; a file without the
column, as a stage before the column wrote it, loads as null, in
``l2files`` and in a ``forced`` field child; and the official view of a
fresh schema shows the column.
"""

from __future__ import annotations

import pytest

from rapidpipe.foundation import create_job, publish
from tests.db.foundation_helpers import new_job, new_run, write_attempt
from tests.db.test_field_children import _forced
from tests.db.test_pixel_area_map import l2_row

MJDMID = 61337.45 + 147.055 / 86400.0


@pytest.mark.parametrize("extra, stored", [({"mjdmid": MJDMID}, MJDMID), ({}, None)],
                         ids=["stored", "no column"])
def test_a_published_l2files_row_keeps_its_mid_time_or_null(connect, tmp_path, extra, stored):
    conn = connect()
    job = create_job(conn, new_run(conn), "intake", {})
    publish(conn, job, 1, write_attempt(tmp_path / "intake", {"l2files": [l2_row(1, **extra)]}))
    with conn.cursor() as cur:
        cur.execute("SELECT mjdmid FROM l2files WHERE job = %s", (job,))
        assert cur.fetchall() == [(stored,)]
    conn.commit()


def test_a_forced_row_keeps_its_mid_time_and_a_set_written_without_the_column_reads_null(connect, tmp_path):
    conn = connect()
    run = new_run(conn)
    jobs = []
    for forced_id, extra in ((11, {"mjdmid": MJDMID}), (12, {})):
        job = new_job(conn, run)
        publish(conn, job, 1, write_attempt(tmp_path / f"job-{job}", {
            "forced": [{**_forced(1, 7, forced_id), **extra}]}))
        jobs.append(job)
    with conn.cursor() as cur:
        cur.execute("SELECT job, mjdmid FROM forced_7 WHERE job = ANY(%s) ORDER BY job", (jobs,))
        assert cur.fetchall() == [(jobs[0], MJDMID), (jobs[1], None)]
        cur.execute("SELECT count(*) FROM ONLY forced")
        assert cur.fetchall() == [(0,)]
    conn.commit()


@pytest.mark.parametrize("view", ["l2files_official", "forced_official"])
def test_the_official_view_shows_the_column(connect, view):
    conn = connect()
    with conn.cursor() as cur:
        cur.execute(f"SELECT mjdmid FROM {view} LIMIT 0")
        assert [column.name for column in cur.description] == ["mjdmid"]
    conn.commit()
