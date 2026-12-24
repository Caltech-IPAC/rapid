"""The products duty's record against ``schema.sql``: a label made current is found, an admitted
arrival is read back with its admission, a state is written only when it changes, and the load
case's rules part the eligible arrivals."""

from __future__ import annotations

import datetime

from rapidpipe.foundation.bookkeeping import create_run
from rapidpipe.vpo import products

NOW = datetime.datetime(2026, 12, 21, 3, 0, tzinfo=datetime.timezone.utc)
DELIVERED = datetime.datetime(2026, 12, 14, 11, 0)


def test_the_record_round_trip(connect):
    conn = connect()
    with conn.cursor() as cur:
        for name, mark, rule in (("a", "process", "r"), ("b", "hold", "r"), ("c", "process", "load-case-1043")):
            cur.execute("INSERT INTO arrivals (file_set, delivered, catalogue_rows, filter, first_seen, baseline, mark,"
                        " rule, rule_date, marked_at) VALUES (%s, %s, 1, 'F158', %s, false, %s, %s, '2026-12-20', %s)",
                        (name, DELIVERED, NOW - datetime.timedelta(hours=5), mark, rule, NOW))
    conn.commit()
    try:
        run = create_run(conn, "tester", "products record", "abc123", {"packet": {}}, "s", "flight")
        record = products.Record(conn)
        assert record.current() is None
        version = record.make_current({"label": "v1", "run": run, "why": "test", "job_definition": "d:1",
                                       "image_digest": "sha256:0", "calibration": {"crds_context": "x"}, "store": "flight-kept"})
        assert (version["label"], version["run"], version["dataset"]) == ("v1", run, "flight")
        assert sorted(r["file_set"] for r in record.eligible("v1")) == ["a", "c"]
        assert [r["file_set"] for r in record.eligible("v1", ("load-case", True))] == ["c"]
        assert [r["file_set"] for r in record.eligible("v1", ("load-case", False))] == ["a"]
        record.admit("v1", record.eligible("v1", ("load-case", False)), NOW)
        assert record.update("v1", {"a": ("working", "intake job 1 launched", None)}, NOW) == 1
        assert record.update("v1", {"a": ("working", "intake job 1 launched", None)}, NOW) == 0
        done = NOW + datetime.timedelta(hours=1)
        record.update("v1", {"a": ("finished", None, done)}, done)
        (row,) = record.eligible("v1", ("load-case", False))
        assert (row["state"], row["finished_at"], row["admitted_at"]) == ("finished", done, NOW)
        assert products.figures([row], done)["hours"]["sight_to_products"]["p50"] == 6.0
        with conn.cursor() as cur:
            cur.execute("UPDATE arrivals SET kept_url = 's3://kept/l2/a/1.fits.gz' WHERE file_set = 'a'")
        conn.commit()
        assert record.unrecorded(["s3://kept/l2/a/1.fits.gz", "s3://kept/l2/a/2.fits.gz"]) == ["s3://kept/l2/a/2.fits.gz"]
        assert record.unrecorded([]) == []
    finally:
        conn.rollback()
        with conn.cursor() as cur:
            cur.execute("DELETE FROM admissions")
            cur.execute("DELETE FROM processing_versions")
            cur.execute("DELETE FROM arrivals WHERE file_set IN ('a', 'b', 'c')")
        conn.commit()
