"""``rapidpipe vpo scope`` against ``schema.sql``'s ``scope_entries``: argv in, exit code, the line
and the table's rows out. The verbs commit, so the test removes what it wrote."""

from __future__ import annotations

import datetime
import json

import pandas as pd
from psycopg2 import errors
import pytest

from rapidpipe.cli.main import main
from rapidpipe.exitcodes import ExitCode
from rapidpipe.vpo import arrivals, catalogue, scope
from rapidpipe.vpo.store import Store

FIELD = ("--mark", "process", "--program", "1043", "--exposure-type", "WFI_IMAGE",
         "--exposure-start-after", "2026-11-28T18:55:00", "--why", "the field")


def _mark(conn, store, own):
    arrivals.run(store, arrivals.Record(conn), arrivals.load_rules(own=own), False, datetime.datetime(2026, 12, 21, 12))
    conn.commit()


@pytest.fixture()
def delivered(connect, tmp_path):
    """Two delivered sky images of one program in the three records, one of them kept; ``(conn, store)``."""
    conn, store = connect(), Store(str(tmp_path / "soc"))
    store.put("poll/20261220T040337Z.json", b"{}")
    catalogue.Versions(conn).add(pd.DataFrame([
        {"fileSetName": name, "filedate": pd.Timestamp("2026-12-14T11:00:00"), "productLevel": "1, 2, 4", "program": 1043,
         "optical_element": "F158", "detector": "WFI08", "exposure_type": "WFI_IMAGE",
         "exposure_start_time": pd.Timestamp("2026-12-14T10:00:00"), "first_seen": pd.Timestamp("2026-12-20T05:00:00")}
        for name in ("scope-a", "scope-b")]))
    with conn.cursor() as cur:
        cur.execute("INSERT INTO fetches (file_set, filedate, product_level, state, attempts, key, bytes)"
                    " VALUES ('scope-a', '2026-12-14T11:00:00', '1, 2, 4', 'kept', 1, 'l2/scope-a/x.asdf', 1000)")
    _mark(conn, store, [])
    try:
        yield conn, store
    finally:
        conn.rollback()
        with conn.cursor() as cur:
            cur.execute("DELETE FROM scope_entries")
            cur.execute("DELETE FROM arrivals WHERE file_set IN ('scope-a', 'scope-b')")
        conn.commit()


def _run(capsys, *argv):
    code = main(["vpo", "scope", *argv])
    out, err = capsys.readouterr()
    return code, out, err


def _entries(conn, ended=False):
    found = scope.Record(conn).entries(ended)
    conn.commit()
    return found


def test_a_dry_add_changes_nothing_and_says_what_the_add_then_does(capsys, delivered):
    conn, _ = delivered
    code, out, _ = _run(capsys, "add", "field", *FIELD, "--dry")
    dry = json.loads(out)
    assert code == ExitCode.SUCCESS and dry["dry"] and _entries(conn, ended=True) == []
    assert dry["governs"] == {"already_delivered": 2, "by_present_mark": {"hold kept": 1, "process process": 1}}
    assert dry["fetch"] == {"versions": 2, "to_fetch": 1, "bytes": "unknown", "estimate_bytes": 1000} and dry["no_end"]
    code, out, _ = _run(capsys, "add", "field", *FIELD)
    assert code == ExitCode.SUCCESS and {**json.loads(out), "dry": True, "added": False} == dry
    (entry,) = _entries(conn)
    assert (entry["name"], entry["mark"], entry["added_why"]) == ("field", "process", "the field")
    assert entry["conditions"] == {"program": [1043], "exposure_type": ["WFI_IMAGE"], "exposure_start_after": "2026-11-28T18:55:00"}
    code, out, err = _run(capsys, "add", "field", *FIELD)
    assert (code, out) == (ExitCode.INPUT_REJECTED, "") and "is in force" in err and len(_entries(conn, ended=True)) == 1
    with pytest.raises(errors.UniqueViolation), conn, conn.cursor() as cur:   # the table itself holds one of a name
        cur.execute("INSERT INTO scope_entries (name, mark, conditions, position, rule_date, added_by, added_why)"
                    " VALUES ('field', 'hold', '{}', 9, '2026-12-30', 'a', 'b')")


def test_an_ended_entry_is_read_as_it_was_and_the_stored_entries_mark_as_rules(capsys, delivered):
    conn, store = delivered
    assert _run(capsys, "add", "field", *FIELD)[0] == ExitCode.SUCCESS
    assert _run(capsys, "add", "cut", "--mark", "hold", "--exposure-start-at-or-before", "2026-11-28T18:55:00",
                "--why", "the pause", "--before", "field")[0] == ExitCode.SUCCESS
    was = _entries(conn)
    assert [e["name"] for e in was] == ["cut", "field"]
    _mark(conn, store, scope.rules(was))                       # as a duty that read the record would mark
    code, out, _ = _run(capsys, "end", "field", "--why", "its visits are over", "--dry")
    assert code == ExitCode.SUCCESS and json.loads(out)["governs_now"] == {"process": 1} and _entries(conn) == was
    assert _run(capsys, "end", "field", "--why", "its visits are over")[0] == ExitCode.SUCCESS
    code, out, _ = _run(capsys, "show")
    assert code == ExitCode.SUCCESS and [(e["name"], e["governs_now"]) for e in json.loads(out)["entries"]] == [("cut", {})]
    ended = {e["name"]: e for e in _entries(conn, ended=True)}["field"]
    kept = [c for c in scope.COLUMNS if not c.startswith("ended")]
    assert {c: ended[c] for c in kept} == {c: was[1][c] for c in kept}
    assert ended["ended_why"] == "its visits are over" and ended["ended_by"] and ended["ended_at"] > ended["added_at"]
    code, out, _ = _run(capsys, "show", "--all")
    assert [e["name"] for e in json.loads(out)["entries"]] == ["cut", "field"]
    code, out, err = _run(capsys, "end", "field", "--why", "again")
    assert (code, out) == (ExitCode.INPUT_REJECTED, "") and "no entry field is in force" in err


def _duty(capsys, *argv) -> dict:
    """One pass of a duty by its command: its line."""
    assert main(["vpo", "run", *argv]) == ExitCode.SUCCESS
    return json.loads(capsys.readouterr().out)


def test_a_seed_writes_the_settings_file_into_the_record_and_the_duties_then_work_from_it(capsys, delivered, monkeypatch):
    conn, store = delivered
    monkeypatch.setenv("RAPIDPIPE_VPO_SETTINGS", "rapid")      # production's file: both images are its science set's
    monkeypatch.setenv("RAPIDPIPE_VPO_ROOT", store.root)
    code, out, err = _run(capsys, "add", "field", *FIELD, "--dry")
    assert (code, out) == (ExitCode.INPUT_REJECTED, "") and "scope seed" in err      # a first entry would replace the file whole
    assert _duty(capsys, "arrivals", "--dry")["did"]["scope"] == "file"

    code, out, _ = _run(capsys, "seed", "--why", "the file as it stands", "--dry")
    dry = json.loads(out)
    assert code == ExitCode.SUCCESS and dry["dry"] and "refused" not in dry and _entries(conn, ended=True) == []
    assert dry["fetch"] == {"file": 2, "record": 2, "would_take": [], "would_leave": []}
    assert dry["marks"]["other"] == [] and dry["marks"]["take_their_entrys_name"]["science"]["count"] == 1
    assert _run(capsys, "seed", "--why", "the file as it stands")[0] == ExitCode.SUCCESS
    assert [e["name"] for e in _entries(conn)] == ["november-cut", "live-set", "cosmos", "science"]
    assert {e["added_why"] for e in _entries(conn)} == {"the file as it stands"}

    did = _duty(capsys, "fetch", "--dry")["did"]
    assert did["scope"] == "record" and did["selected"] == 2
    did = _duty(capsys, "arrivals")["did"]
    assert did["scope"] == "record" and did["marked_again"] == {"science": 1} and did["added"] == 0
    with conn.cursor() as cur:
        cur.execute("SELECT file_set, mark, rule FROM arrivals WHERE file_set IN ('scope-a', 'scope-b') ORDER BY file_set")
        assert cur.fetchall() == [("scope-a", "process", "science"), ("scope-b", "hold", "kept")]
    conn.commit()
    code, out, _ = _run(capsys, "show")
    assert json.loads(out)["scope"] == "record"
    code, out, err = _run(capsys, "seed", "--why", "again")
    assert (code, out) == (ExitCode.INPUT_REJECTED, "") and "once" in err and len(_entries(conn, ended=True)) == 4
