"""``rapidpipe vpo fill`` against ``schema.sql``: the two Parquet tables the duties kept in their
store before their records moved to the database go into ``catalogue_l2`` and ``fetches`` row for
row, and the arrivals record made from them reads the same after as before."""

from __future__ import annotations

import datetime
import io

import pandas as pd

from rapidpipe.foundation.bookkeeping import create_run
from rapidpipe.vpo import arrivals, fetch, fill, products
from rapidpipe.vpo.store import Store
from tests.unit.test_vpo_arrivals import RULES

NOW = datetime.datetime(2026, 12, 23, 12, 0, 0)
LEVEL = "1, 2, 4"
FIRST, AGAIN = pd.Timestamp("2026-12-15T05:51:57.558"), pd.Timestamp("2026-12-21T02:00:01")


def _listed(name, filedate, seen=None, start="2026-12-14T10:00:00", level=LEVEL):
    """A row of ``tables/exposures.parquet`` as the catalogue wrote it, with columns no duty reads."""
    return {"fileSetName": name, "filedate": pd.Timestamp(filedate), "productLevel": level, "program": 1043, "pass": 6,
            "optical_element": "F158", "detector": "WFI08", "exposure_type": "WFI_IMAGE",
            "exposure_start_time": pd.Timestamp(start), "calibration_software_version": "1.2.0",
            "crds_context": "roman_0050.pmap", "ra": 295.1, "s_region": "POLYGON",
            "first_seen": pd.Timestamp(seen) if seen else pd.NaT, "current": True, "l2": "2" in level}


def _fetched(name, filedate, state="kept", **more):
    """A row of ``tables/fetch.parquet`` as the fetch duty wrote it."""
    key = f"l2/{name}/{pd.Timestamp(filedate):%Y%m%dT%H%M%S}.asdf" if state == "kept" else None
    return {**{c: None for c in fetch.RECORD}, "fileSetName": name, "filedate": pd.Timestamp(filedate), "productLevel": LEVEL,
            "selections": "science", "state": state, "attempts": 1, "first_tried": "2026-12-21T04:00:00Z",
            "last_tried": "2026-12-21T04:00:00Z", "key": key, "bytes": 5 if key else None, "confirmed": True if key else None,
            "source_md5": "AB" if key else None, "source_file_date": "2026-12-15T05:51:56.091" if key else None,
            "download_s": 4.2 if key else None, **more}


def _put(store, table, rows, columns=None):
    frame, buffer = pd.DataFrame(rows, columns=columns), io.BytesIO()
    if table == "fetch":                                       # the types the duty's own writer gave its columns
        for column in ("attempts", "bytes", "source_bytes"):
            frame[column] = pd.to_numeric(frame[column]).astype("Int64")
        frame["confirmed"] = frame["confirmed"].astype("boolean")
    frame.to_parquet(buffer, index=False)
    store.put(f"tables/{table}.parquet", buffer.getvalue())


def _arrivals(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT file_set, delivered, first_seen, baseline, kept_url, mark, rule, rule_date, approved_for, marked_at"
                    " FROM arrivals ORDER BY file_set, delivered")
        return cur.fetchall()


def test_the_fill_carries_every_row_and_the_arrivals_record_reads_the_same_after_as_before(connect, tmp_path):
    conn, store = connect(), Store(str(tmp_path / "soc"))
    store.put("poll/20261220T040337Z.json", b"{}")
    listed = [_listed("a", FIRST),                                                # a first delivery, of the baseline
              _listed("a", AGAIN, seen="2026-12-21T03:00:00"),                    # its redelivery
              _listed("old", "2026-11-20T00:00:00", start="2026-11-19T10:00:00"),  # held by the November cut
              _listed("unkept", "2026-12-16T00:00:00", seen="2026-12-20T05:00:00"),
              _listed("no-l2", "2026-12-16T00:00:00", level="1")]
    fetched = [_fetched("a", FIRST), _fetched("a", AGAIN), _fetched("old", "2026-11-20T00:00:00"),
               _fetched("unkept", "2026-12-16T00:00:00", "failed", reason="HTTPError: 404", attempts=3)]
    _put(store, "exposures", listed)
    _put(store, "fetch", fetched, fetch.RECORD)
    (tmp_path / "rules.toml").write_text(RULES)
    record, rules = arrivals.Record(conn), arrivals.load_rules(tmp_path / "rules.toml")
    try:
        assert fill.fill(store, conn) == {"catalogue_l2": {"read": 4, "written": 4}, "fetches": {"read": 4, "written": 4}}
        # the same rows out as in: each L2 version with its first sight, each fetch row with its state and copy
        got = record.listed().sort_values(fetch.VERSION).reset_index(drop=True)
        want = pd.DataFrame(listed[:4]).sort_values(fetch.VERSION).reset_index(drop=True)
        for column in ("fileSetName", "filedate", "productLevel", "first_seen", "program", "pass", "optical_element",
                       "detector", "exposure_type", "exposure_start_time", "calibration_software_version", "crds_context"):
            assert list(got[column].astype(object).where(got[column].notna(), None)) \
                == list(want[column].astype(object).where(want[column].notna(), None)), column
        saved = fetch.Record(conn).read()
        assert len(saved) == 4
        for row in fetched:
            mine = saved[fetch._key(row["fileSetName"], row["filedate"], row["productLevel"])]
            assert {c: mine[c] for c in ("state", "reason", "attempts", "key", "bytes", "confirmed", "source_md5",
                                         "source_file_date", "selections")} == {c: row[c] for c in (
                                             "state", "reason", "attempts", "key", "bytes", "confirmed", "source_md5",
                                             "source_file_date", "selections")}
            assert mine["first_tried"] == datetime.datetime(2026, 12, 21, 4, 0, tzinfo=datetime.timezone.utc)

        # the arrivals record as the environment has it: marked by the rules, a redelivery approved by a person
        assert arrivals.run(store, record, rules, False, NOW)["added"] == 4
        conn.commit()
        run = create_run(conn, "tester", "the fill", "abc123", {"packet": {}}, "s", "flight")
        labels = products.Record(conn)
        labels.make_current({"label": "v1", "run": run, "why": "test", "job_definition": "d:1", "image_digest": "sha256:0",
                             "calibration": {}, "store": "flight-kept"})
        labels.approve("v1", [{"file_set": "a", "delivered": AGAIN.to_pydatetime()}])
        before = _arrivals(conn)
        assert [(r[0], r[5], r[6]) for r in before] == [
            ("a", "process", "process"), ("a", "hold", "first-version"), ("old", "hold", "november-cut"), ("unkept", "hold", "kept")]
        chosen = {r["file_set"]: r["delivered"] for r in labels.eligible("v1")}
        assert chosen == {"a": AGAIN.to_pydatetime()}                      # the label's choice: the approved redelivery

        # the changeover: the record stands, the two tables are new and empty, and are filled once
        with conn.cursor() as cur:
            cur.execute("TRUNCATE catalogue_l2, fetches")
        fill.fill(store, conn)
        did = arrivals.run(store, record, rules, False, NOW + datetime.timedelta(hours=1))
        conn.commit()
        assert (did["added"], did["marked_again"], did["kept_since"], did["joined"], did["rows"]) == (0, {}, 0, 0, 4)
        assert _arrivals(conn) == before          # each mark with its rule, each approval, each first sight and kept copy
        assert {r["file_set"]: r["delivered"] for r in labels.eligible("v1")} == chosen
        assert fill.fill(store, conn)["catalogue_l2"] == {"read": 4, "written": 4} and len(record.listed()) == 4   # run again
    finally:
        conn.rollback()
        with conn.cursor() as cur:
            cur.execute("DELETE FROM admissions")
            cur.execute("DELETE FROM processing_versions")
            cur.execute("DELETE FROM arrivals")
        conn.commit()
