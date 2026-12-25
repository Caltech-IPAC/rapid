"""The arrivals duty (``rapidpipe.vpo.arrivals``) on a directory store and in-memory records."""

from __future__ import annotations

import datetime
from pathlib import Path

import pandas as pd
import pytest

from rapidpipe import vpo
from rapidpipe.vpo import arrivals
from rapidpipe.vpo.store import Store
from tests.support.vpo import Fetched, Versions, lists

NOW = datetime.datetime(2026, 12, 21, 12, 0, 0)
RULES = """
tie_seconds = 10
[[rules]]
name = "not-sky-imaging"
date = "2026-12-20"
mark = "hold"
exposure_type_not = ["WFI_IMAGE"]
[[rules]]
name = "november-cut"
date = "2026-12-19"
mark = "hold"
exposure_start_at_or_before = "2026-11-28T18:55:00"
[[rules]]
name = "first-version"
date = "2026-12-19"
mark = "hold"
later_version = true
[[rules]]
name = "kept"
date = "2026-12-20"
mark = "hold"
not_kept = true
[[rules]]
name = "process"
date = "2026-12-20"
mark = "process"
"""


class Memory:
    """The record's stand-in: a frame, read whole, written by insert and update, counting writes;
    what it reads of the catalogue's record and the fetch duty's is what ``store`` was given."""

    def __init__(self, store):
        self.frame = arrivals._empty_record()
        self.writes = 0
        self.store = store

    def listed(self):
        return Versions(self.store).read()

    def kept(self):
        return getattr(self.store, "saved", Fetched()).kept()

    def read(self):
        return self.frame.copy()

    def write(self, add, change):
        self.writes += 1
        frame = self.frame.set_index(["file_set", "delivered"])
        if len(change):
            frame.update(change.set_index(["file_set", "delivered"]))
        frame = frame.reset_index()
        self.frame = pd.concat([frame, add], ignore_index=True) if len(frame) else add.copy().reset_index(drop=True)

    def row(self, file_set, delivered=None):
        rows = self.frame[self.frame["file_set"] == file_set]
        if delivered is not None:
            rows = rows[pd.to_datetime(rows["delivered"]) == pd.Timestamp(delivered)]
        return rows


def _row(name, filedate, first_seen=None, start="2026-12-14T10:00:00", kind="WFI_IMAGE", level="1, 2, 4"):
    return {"fileSetName": name, "filedate": pd.Timestamp(filedate), "productLevel": level, "program": 1043,
            "optical_element": "F158", "detector": "WFI08", "exposure_type": kind,
            "exposure_start_time": pd.Timestamp(start),
            "first_seen": pd.Timestamp(first_seen) if first_seen else pd.NaT, "l2": "2" in level}


def _put(store, table, rows):
    """The catalogue's record holds ``rows``."""
    assert table == "exposures"
    lists(store, rows)


def _kept(store, rows):
    """The fetch duty's record: each given catalogue row kept, and no other."""
    store.saved = Fetched()
    store.saved.write([{"fileSetName": r["fileSetName"], "filedate": r["filedate"], "productLevel": r["productLevel"],
                        "state": "kept", "key": f"l2/{r['fileSetName']}/{r['filedate']:%Y%m%dT%H%M%S}.fits.gz"}
                       for r in rows])


@pytest.fixture
def world(tmp_path):
    rules = tmp_path / "rules.toml"
    rules.write_text(RULES)
    store = Store(str(tmp_path / "soc"))
    store.put("poll/20261220T040337Z.json", b"{}")
    record = Memory(store)

    def run(dry=False, rules_text=None):
        if rules_text is not None:
            rules.write_text(rules_text)
        return arrivals.run(store, record, arrivals.load_rules(rules), dry, NOW)

    return store, record, run


def test_an_empty_catalogue_is_a_pass_that_does_nothing(world):
    store, record, run = world
    did = run()
    assert (did["added"], did["backlog"], record.writes) == (0, 0, 0)


def test_a_pass_on_an_empty_record_fills_it_from_whatever_the_catalogue_holds(world):
    store, record, run = world
    rows = [_row("a", "2026-12-14T11:00:00"), _row("b", "2026-12-14T11:01:00"), _row("c", "2026-12-14T11:02:00", level="1")]
    _put(store, "exposures", rows)
    assert run(dry=True)["backlog"] == 2                      # c has no L2: not an arrival
    assert record.writes == 0                                  # a dry pass writes nothing
    assert run()["added"] == 2
    assert sorted(record.frame["file_set"]) == ["a", "b"]


def test_a_version_seen_again_changes_no_row(world):
    store, record, run = world
    rows = [_row("a", "2026-12-14T11:00:00")]
    _put(store, "exposures", rows)
    run()
    before = record.frame.copy()
    assert run() == {**run(dry=True), "backlog": 0} and record.writes == 1   # nothing changed: nothing written
    store.put("poll/20261221T100000Z.json", b"{}")                            # a later poll lists it again, and b
    _put(store, "exposures", rows + [_row("b", "2026-12-14T12:00:00", first_seen="2026-12-21T10:00:00")])
    assert run()["added"] == 1
    pd.testing.assert_frame_equal(record.row("a").reset_index(drop=True), before)


def test_rows_of_one_delivery_within_the_tie_are_one_row(world):
    store, record, run = world
    _put(store, "exposures", [_row("a", "2026-12-14T11:00:00.10"), _row("a", "2026-12-14T11:00:00.00")])
    run()
    assert len(record.row("a")) == 1
    assert int(record.row("a")["catalogue_rows"].iloc[0]) == 2


def test_a_second_version_is_a_second_row_and_is_not_marked_for_processing(world):
    store, record, run = world
    first = _row("a", "2026-12-14T11:00:00")
    _put(store, "exposures", [first])
    _kept(store, [first])
    run()
    second = _row("a", "2026-12-16T09:00:00", first_seen="2026-12-21T10:00:00")
    _put(store, "exposures", [first, second])
    _kept(store, [first, second])
    assert run()["added"] == 1
    assert len(record.row("a")) == 2
    assert record.row("a", first["filedate"])["mark"].iloc[0] == "process"
    later = record.row("a", second["filedate"]).iloc[0]
    assert (later["mark"], later["rule"]) == ("hold", "first-version")


def test_the_first_version_is_the_earliest_seen_whatever_order_rows_are_met(world):
    store, record, run = world
    early = _row("a", "2026-12-16T09:00:00", first_seen="2026-12-20T05:00:00")   # newer file, seen first
    late = _row("a", "2026-12-14T11:00:00", first_seen="2026-12-20T06:00:00")
    _put(store, "exposures", [late, early])
    _kept(store, [late, early])
    run()
    assert record.row("a", early["filedate"])["mark"].iloc[0] == "process"
    assert record.row("a", late["filedate"])["rule"].iloc[0] == "first-version"


def test_every_mark_names_its_rule_and_the_rules_date(world):
    store, record, run = world
    rows = [_row("dark", "2026-12-14T11:00:00", kind="WFI_IM_DARK"), _row("old", "2026-11-20T11:00:00", start="2026-11-20T10:00:00"),
            _row("unkept", "2026-12-14T11:00:00"), _row("kept", "2026-12-14T11:00:00")]
    _put(store, "exposures", rows)
    _kept(store, rows[3:])
    run()
    marks = record.frame.set_index("file_set")[["mark", "rule", "rule_date"]]
    assert marks.loc["dark"].tolist() == ["hold", "not-sky-imaging", datetime.date(2026, 12, 20)]
    assert marks.loc["old"].tolist() == ["hold", "november-cut", datetime.date(2026, 12, 19)]
    assert marks.loc["unkept"].tolist() == ["hold", "kept", datetime.date(2026, 12, 20)]
    assert marks.loc["kept"].tolist() == ["process", "process", datetime.date(2026, 12, 20)]
    assert record.frame["rule"].notna().all()


def test_a_changed_rule_changes_only_the_marks_it_governs_and_records_when(world):
    store, record, run = world
    rows = [_row("dark", "2026-12-14T11:00:00", kind="WFI_IM_DARK"), _row("old", "2026-11-20T11:00:00", start="2026-11-20T10:00:00")]
    _put(store, "exposures", rows)
    run()
    record.frame["marked_at"] = pd.Timestamp("2026-12-21T00:00:00")
    did = run(rules_text=RULES.replace('date = "2026-12-19"\nmark = "hold"\nexposure_start_at_or_before',
                                       'date = "2026-12-21"\nmark = "hold"\nexposure_start_at_or_before'))
    assert did["marked_again"] == {"november-cut": 1}
    old, dark = record.row("old").iloc[0], record.row("dark").iloc[0]
    assert (old["rule_date"], pd.Timestamp(old["marked_at"])) == (datetime.date(2026, 12, 21), pd.Timestamp(NOW))
    assert pd.Timestamp(dark["marked_at"]) == pd.Timestamp("2026-12-21T00:00:00")


def test_a_kept_copy_appearing_sets_the_mark_again(world):
    store, record, run = world
    row = _row("a", "2026-12-14T11:00:00")
    _put(store, "exposures", [row])
    run()
    assert record.row("a")["rule"].iloc[0] == "kept"
    _kept(store, [row])
    assert run(dry=True)["backlog"] == 1
    did = run()
    assert (did["kept_since"], record.row("a")["mark"].iloc[0]) == (1, "process")
    assert record.row("a")["kept_url"].iloc[0].endswith("/l2/a/20261214T110000.fits.gz")


def test_a_paused_duty_does_no_work(tmp_path, monkeypatch):
    store = Store(str(tmp_path))
    monkeypatch.setattr("rapidpipe.db.connection.connect", lambda **_: pytest.fail("a paused pass reached the database"))
    vpo.pause(store, "arrivals", "test", "a check")
    assert vpo.run_pass(store, vpo.DUTIES["arrivals"])["state"] == "paused"


def test_the_shipped_rules_load_and_the_last_holds_for_every_row():
    tie, rules = arrivals.load_rules()
    assert tie > 0 and set(rules[-1]) == {"name", "date", "mark"}


def test_a_rule_with_an_unknown_condition_is_refused(tmp_path):
    path = tmp_path / "rules.toml"
    path.write_text('[[rules]]\nname = "x"\ndate = "2026-12-20"\nmark = "hold"\nprogramme = [1]\n'
                    '[[rules]]\nname = "y"\ndate = "2026-12-20"\nmark = "process"\n')
    with pytest.raises(ValueError, match="programme"):
        arrivals.load_rules(Path(path))


def test_the_duty_is_in_the_plan_group():
    assert vpo.DUTIES["arrivals"].group == "plan"
