"""The arrivals duty's record against ``schema.sql``'s ``arrivals`` table: what a pass writes is read
back as written, so a second pass with nothing changed writes nothing, and a mark set again is
an update of that row alone."""

from __future__ import annotations

import datetime

import pandas as pd

from rapidpipe.vpo import arrivals, catalogue
from rapidpipe.vpo.store import Store

NOW = datetime.datetime(2026, 12, 21, 12, 0, 0)


def _catalogue(conn, rows):
    """The catalogue's record, as its duty writes it (uncommitted: the test's transaction is rolled back)."""
    catalogue.Versions(conn).add(pd.DataFrame([
        {"fileSetName": name, "filedate": pd.Timestamp(filedate), "productLevel": "1, 2, 4", "program": 1043,
         "optical_element": "F158", "detector": "WFI08", "exposure_type": "WFI_IMAGE",
         "exposure_start_time": pd.Timestamp("2026-12-14T10:00:00"),
         "first_seen": pd.Timestamp(seen) if seen else pd.NaT} for name, filedate, seen in rows]))


def _kept(conn, name, filedate):
    with conn.cursor() as cur:
        cur.execute("INSERT INTO fetches (file_set, filedate, product_level, state, attempts, key)"
                    " VALUES (%s, %s, '1, 2, 4', 'kept', 1, %s)", (name, filedate, f"l2/{name}/x.fits.gz"))


class Counting(arrivals.Record):
    writes = 0

    def write(self, add, change):
        self.writes += 1
        super().write(add, change)


def test_a_pass_reads_back_what_it_wrote_and_sets_a_mark_again_by_update(conn, tmp_path):
    store = Store(str(tmp_path / "soc"))
    store.put("poll/20261220T040337Z.json", b"{}")
    _catalogue(conn, [("a", "2026-12-14T11:00:00.123456", None), ("b", "2026-12-14T11:05:00", "2026-12-20T05:00:00")])
    record, rules = Counting(conn), arrivals.load_rules(name="dev")
    assert arrivals.run(store, record, rules, False, NOW)["added"] == 2
    assert arrivals.run(store, record, rules, True, NOW)["backlog"] == 0   # read back as written
    assert arrivals.run(store, record, rules, False, NOW)["added"] == 0 and record.writes == 1
    with conn.cursor() as cur:
        cur.execute("SELECT file_set, mark, rule, baseline, first_seen FROM arrivals ORDER BY file_set")
        rows = cur.fetchall()
    assert [r[:4] for r in rows] == [("a", "hold", "kept", True), ("b", "hold", "kept", False)]
    assert rows[1][4] == datetime.datetime(2026, 12, 20, 5, 0, tzinfo=datetime.timezone.utc)

    _kept(conn, "a", "2026-12-14T11:00:00.123456")
    did = arrivals.run(store, record, rules, False, datetime.datetime(2026, 12, 21, 13, 0, 0))
    assert (did["kept_since"], did["added"]) == (1, 0)
    with conn.cursor() as cur:
        cur.execute("SELECT file_set, mark, rule, kept_url, marked_at FROM arrivals ORDER BY file_set")
        a, b = cur.fetchall()
    assert a[1:4] == ("process", "process", f"{tmp_path.resolve()}/l2/a/x.fits.gz")
    assert a[4] == datetime.datetime(2026, 12, 21, 13, 0, tzinfo=datetime.timezone.utc)
    assert b[4] == datetime.datetime(2026, 12, 21, 12, 0, tzinfo=datetime.timezone.utc)
    assert arrivals.run(store, record, rules, False, NOW)["backlog"] == 0 and record.writes == 2
