"""The catalogue duty's record against ``schema.sql``: the SOC's reprocessing of an exposure older
than the window is seen by a full pass, kept beside the version it replaces, and told from it by
what the SOC made it with."""

from __future__ import annotations

import datetime
import json
from concurrent.futures import ThreadPoolExecutor

import pandas as pd

from rapidpipe.vpo import arrivals, catalogue, fetch
from rapidpipe.vpo.store import Store

NAME = "r1_0001_wfi01_f158"
FIRST = {"fileSetName": NAME, "detector": "WFI01", "productLevel": "1, 2", "filedate": "2026-11-30T10:00:00.0000000",
         "program": 1043, "execution_plan": 1, "pass": 1, "segment": 1, "optical_element": "F158", "exposure_type": "WFI_IMAGE",
         "exposure_start_time": "2026-11-30T00:51:12.8960000", "exposure_end_time": "2026-11-30T00:53:03.5820000",
         "visit_start_time": "2026-11-30T00:24:12.6380000", "calibration_software_version": "1.1.0",
         "crds_context": "roman_0040.pmap"}
AGAIN = {**FIRST, "filedate": "2026-12-20T03:00:00.0000000", "calibration_software_version": "1.2.0",
         "crds_context": "roman_0050.pmap"}
RULES = """
[[rules]]
name = "new-software"
date = "2026-12-24"
mark = "process"
calibration_software_version = ["1.2.0"]
[[rules]]
name = "rest"
date = "2026-12-24"
mark = "hold"
"""


def test_a_reprocessing_older_than_the_window_is_recorded_by_a_full_pass_beside_the_first_version(connect, tmp_path, monkeypatch):
    conn, store = connect(), Store(str(tmp_path / "soc"))
    served = [FIRST]                                     # the archive lists the newest version of a file set alone

    def search(url, data=None, **_):
        if not url.startswith(catalogue.SEARCH):
            raise AssertionError(f"the catalogue asked for {url}")
        asked = {k: v for c in json.loads(data)["conditions"] for k, v in c.items()}
        since = asked.get("exposure_start_time", ">=").removeprefix(">=")
        rows = [r for r in served if r["detector"] == asked.get("detector", r["detector"]) and r["exposure_start_time"] >= since]
        return 200, json.dumps({"results": rows, "totalResults": len(rows)}).encode()

    def at(hour, full=False):
        monkeypatch.setattr(catalogue, "_now", lambda: datetime.datetime(2026, 12, 20, hour, tzinfo=datetime.timezone.utc))
        did = catalogue.run(store, catalogue.Versions(conn), False, full)
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("SELECT xmin::text, filedate, first_seen, calibration_software_version, crds_context"
                        " FROM catalogue_l2 ORDER BY filedate")
            return did["new_l2"], cur.fetchall()

    monkeypatch.setattr(catalogue, "fetch", search)
    monkeypatch.setattr(catalogue, "FULL_AT", "00:00")   # no pass below but the first is the day's
    new, baseline = at(1)
    assert new == 1 and [r[2:] for r in baseline] == [(None, "1.1.0", "roman_0040.pmap")]

    served[:] = [AGAIN]
    assert at(4) == (0, baseline)                        # the window's pass does not see it
    new, both = at(5, full=True)
    assert new == 1 and both[0] == baseline[0]           # the first version's row is untouched
    assert both[1][1:] == (datetime.datetime(2026, 12, 20, 3), datetime.datetime(2026, 12, 20, 5), "1.2.0", "roman_0050.pmap")
    assert at(6, full=True) == (0, both)                 # nothing new, nothing written

    listed = catalogue.Versions(conn).read()
    taken = fetch.select(listed, {"new": {"on": True, "crds_context": ["roman_0050.pmap"]}})
    assert list(taken["filedate"]) == [pd.Timestamp(AGAIN["filedate"])]
    (tmp_path / "rules.toml").write_text(RULES)
    record, rules = arrivals.Record(conn), arrivals.load_rules(tmp_path / "rules.toml")
    try:
        now = datetime.datetime(2026, 12, 20, 7)
        assert arrivals.run(store, record, rules, False, now)["added"] == 2
        with conn.cursor() as cur:
            cur.execute("SELECT delivered, mark, rule FROM arrivals ORDER BY delivered")
            assert [r[1:] for r in cur.fetchall()] == [("hold", "rest"), ("process", "new-software")]
        assert arrivals.run(store, record, rules, True, now)["backlog"] == 0      # read again, each keeps its mark
    finally:
        conn.rollback()


def test_two_connections_recording_one_version_at_the_same_moment_leave_one_row(connect):
    rows, one, other = pd.DataFrame([FIRST]), connect(), connect()
    assert catalogue.Versions(one).add(rows) == 1              # not yet committed
    with ThreadPoolExecutor(1) as pool:
        second = pool.submit(catalogue.Versions(other).add, rows)
        one.commit()
        assert second.result(timeout=30) == 0
    other.commit()
    assert len(catalogue.Versions(one).read()) == 1
