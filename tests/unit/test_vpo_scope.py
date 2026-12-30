"""The scope record (``rapidpipe.vpo.scope``) on an in-memory record: an entry's conditions read as
today's fetch and today's mark read the same conditions, an ended entry stays as it was, and a dry
run changes nothing."""

from __future__ import annotations

import copy
import datetime
import itertools

import pandas as pd
import pytest

from rapidpipe.vpo import arrivals, catalogue, fetch, scope

#: Exposure starts either side of, and on, the bounds the conditions below name.
STARTS = ["2026-11-28T18:54:59.999999", "2026-11-28T18:55:00", "2026-11-28T18:55:00.000001",
          "2026-12-22T23:59:59.999999", "2026-12-23T00:00:00", "2026-12-23T00:00:00.000001"]
#: One delivered image for every combination: (program, filter, detector, exposure type, exposure start).
IMAGES = list(itertools.product([1043, 1400], ["F158", "F087"], [8, 11], ["WFI_IMAGE", "WFI_SPECTRAL"], STARTS))


def name(i: int) -> str:
    return f"r{i:04d}"


def listed() -> pd.DataFrame:
    """The images as the catalogue's record lists them: what the fetch duty selects from."""
    return catalogue.as_frame([[name(i), pd.Timestamp("2026-12-24T00:00:00"), "1, 2, 4", pd.Timestamp("2026-12-24T01:00:00"),
                                program, None, band, f"WFI{detector:02d}", kind, pd.Timestamp(start), "0.20.1", "roman_0049.pmap"]
                               for i, (program, band, detector, kind, start) in enumerate(IMAGES)])


def delivered(kept=lambda i: True, rule="kept", mark="hold") -> pd.DataFrame:
    """The same images as the arrivals record holds them: what the arrivals duty marks."""
    return pd.DataFrame([{"file_set": name(i), "delivered": pd.Timestamp("2026-12-24T00:00:00"), "program": program,
                          "filter": band, "detector": detector, "exposure_type": kind,
                          "exposure_start": pd.Timestamp(start), "first_seen": pd.Timestamp("2026-12-24T01:00:00", tz="UTC"),
                          "kept_url": f"s3://kept/l2/{name(i)}/x.asdf" if kept(i) else None, "mark": mark, "rule": rule}
                         for i, (program, band, detector, kind, start) in enumerate(IMAGES)])


def entry(conditions: dict, mark: str = "process", name: str = "mine", position: float = 1.0) -> dict:
    return {"name": name, "mark": mark, "conditions": scope.check(conditions), "position": position,
            "rule_date": datetime.date(2026, 12, 30)}


#: Each case: an entry's conditions, and the same conditions as a settings file writes them today, for
#: the fetch (a selection) and for the mark (a rule's conditions).
CASES = {
    "a program in a filter between two times": (
        {"program": [1043], "filter": ["F158"], "exposure_start_after": "2026-11-28T18:55:00", "exposure_start_before": "2026-12-23T00:00:00"},
        {"program": [1043], "optical_element": ["F158"], "exposure_start_after": "2026-11-28T18:55:00", "exposure_start_before": "2026-12-23T00:00:00"},
        None),                         # today's rules have no exclusive upper bound: the fetch's reading is the contract
    "sky images of two programs with no end": (
        {"program": [1043, 1400], "exposure_type": ["WFI_IMAGE"], "exposure_start_after": "2026-11-28T18:55:00"},
        {"program": [1043, 1400], "exposure_type": ["WFI_IMAGE"], "exposure_start_after": "2026-11-28T18:55:00"},
        {"program": [1043, 1400], "exposure_type": ["WFI_IMAGE"], "exposure_start_after": "2026-11-28T18:55:00"}),
    "everything up to a time": (
        {"exposure_start_at_or_before": "2026-11-28T18:55:00"},
        None,                          # today's selections have no inclusive upper bound: the mark's reading is the contract
        {"exposure_start_at_or_before": "2026-11-28T18:55:00"}),
    "one detector": (
        {"detector": [8]}, {"detector": ["WFI08"]}, {"detector": [8]}),
    "no conditions": ({}, {}, {}),
}


@pytest.mark.parametrize("case", CASES)
def test_an_entrys_conditions_select_what_the_same_conditions_select_in_todays_fetch_and_mark(case):
    conditions, as_selection, as_rule = CASES[case]
    mine = entry(conditions)
    E = listed()
    taken = set(fetch.select(E, scope.selections([mine]))["fileSetName"])
    if as_selection is not None:
        assert taken == set(fetch.select(E, {"today": {"on": True, **as_selection}})["fileSetName"])
    D = delivered().assign(later_version=False)
    marked = arrivals.mark(D, scope.rules([mine]))
    if as_rule is not None:
        today = arrivals.mark(D, [{"name": "mine", "date": mine["rule_date"], "mark": "process", **as_rule,
                                   "later_version": False, "not_kept": False}])
        assert marked[["mark", "rule", "rule_date"]].equals(today[["mark", "rule", "rule_date"]])
    # and the two readings of the one entry agree with each other: what it fetches is what it marks, once kept
    assert taken == set(marked.loc[marked["rule"] == "mine", "file_set"])
    assert 0 < len(taken) and (len(taken) < len(IMAGES) or not conditions)


def test_a_process_entry_marks_only_a_first_version_with_a_kept_copy_and_a_hold_entry_fetches_nothing():
    D = delivered(kept=lambda i: i != 0).assign(later_version=[i == 1 for i in range(len(IMAGES))])
    marked = arrivals.mark(D, arrivals.load_rules(own=scope.rules([entry({"exposure_type": ["WFI_IMAGE"]})]))[1])
    assert marked.loc[[0, 1], "rule"].tolist() == ["kept", "first-version"]     # the shipped rules that hold those
    assert set(marked.loc[2:, "rule"]) == {"mine", "not-sky-imaging"}
    assert scope.selections([entry({"program": [1043]}, mark="hold")]) == {}


def test_conditions_that_are_not_an_entrys_are_refused():
    for bad, said in (({"pass": [61]}, "unknown conditions"), ({"program": []}, "at least one"), ({"program": 1043}, "list"),
                      ({"exposure_start_before": "2026-12-23T00:00:00", "exposure_start_at_or_before": "2026-12-23T00:00:00"}, "both")):
        with pytest.raises(ValueError, match=said):
            scope.check(bad)
    assert scope.check({"exposure_start_after": "2026-11-28T10:55:00-08:00"}) == {"exposure_start_after": "2026-11-28T18:55:00"}


class Memory:
    """The record's stand-in: the entries in a list, as the table holds them, counting writes; the
    arrivals, the catalogue's versions and the fetch duty's record are what the test gives."""

    def __init__(self, kept=lambda i: True):
        self.rows, self.writes, self.clock = [], 0, datetime.datetime(2026, 12, 30, 12, tzinfo=datetime.timezone.utc)
        self.kept = kept

    def _now(self):
        self.clock += datetime.timedelta(minutes=1)
        return self.clock

    def entries(self, ended=False):
        return copy.deepcopy(sorted((r for r in self.rows if ended or r["ended_at"] is None),
                                    key=lambda r: (r["position"], r["added_at"])))

    def add(self, entry):
        self.writes += 1
        self.rows.append({**copy.deepcopy(entry), "added_at": self._now(), "ended_at": None, "ended_by": None, "ended_why": None})

    def end(self, name, who, why):
        self.writes += 1
        (row,) = [r for r in self.rows if r["name"] == name and r["ended_at"] is None]
        row.update(ended_at=self._now(), ended_by=who, ended_why=why)

    def arrivals(self):
        return delivered(self.kept)

    def governed(self):
        return {"field": {"process": 3}}

    def listed(self):
        return listed()

    def fetched(self):
        return {fetch._key(name(i), "2026-12-24T00:00:00", "1, 2, 4"): {"state": "kept", "key": f"l2/{name(i)}/x.asdf", "bytes": 100}
                for i in range(len(IMAGES)) if self.kept(i)}


WFI = {"program": [1043], "exposure_type": ["WFI_IMAGE"]}


def test_ending_an_entry_leaves_it_readable_as_it_was():
    record = Memory()
    scope.add_entry(record, "field", "process", WFI, "the field", "ann", dry=False)
    (before,) = record.entries()
    assert scope.in_force(record) == [{**before, "governs_now": {"process": 3}}]
    said = scope.end_entry(record, "field", "its visits are over", "bob", dry=False)
    assert said["ended"] and said["governs_now"] == {"process": 3} and scope.in_force(record) == []
    (after,) = record.entries(ended=True)
    assert {k: v for k, v in after.items() if not k.startswith("ended")} == {k: v for k, v in before.items() if not k.startswith("ended")}
    assert (after["ended_by"], after["ended_why"]) == ("bob", "its visits are over") and after["ended_at"] > after["added_at"]
    with pytest.raises(ValueError, match="no entry field is in force"):
        scope.end_entry(record, "field", "again", "bob", dry=False)
    scope.add_entry(record, "field", "hold", {"program": [1400]}, "another of the name", "ann", dry=False)
    assert after in record.entries(ended=True) and [e["mark"] for e in record.entries()] == ["hold"]   # never edited


def test_a_dry_run_changes_nothing_and_says_what_the_add_says():
    record = Memory(kept=lambda i: i % 2 == 0)
    scope.add_entry(record, "cut", "hold", {"exposure_start_at_or_before": "2026-11-28T18:55:00"}, "the pause", "ann", dry=False)
    held, writes = record.entries(ended=True), record.writes
    dry = scope.add_entry(record, "field", "process", WFI, "the field", "ann", dry=True)
    ended = scope.end_entry(record, "cut", "no longer", "ann", dry=True)
    assert record.writes == writes and record.entries(ended=True) == held
    assert dry["dry"] and not dry["added"] and ended["dry"] and not ended["ended"]
    done = scope.add_entry(record, "field", "process", WFI, "the field", "ann", dry=False)
    assert {**done, "dry": True, "added": False} == dry and record.writes == writes + 1


def test_an_add_says_what_it_would_govern_and_fetch_and_whether_it_has_no_end():
    record = Memory(kept=lambda i: i % 2 == 0)
    scope.add_entry(record, "cut", "hold", {"exposure_start_at_or_before": "2026-11-28T18:55:00"}, "the pause", "ann", dry=False)
    said = scope.add_entry(record, "field", "process", WFI, "the field", "ann", dry=True)
    mine = [i for i, (program, _, _, kind, _) in enumerate(IMAGES) if program == 1043 and kind == "WFI_IMAGE"]
    after_cut = [i for i in mine if IMAGES[i][4] > "2026-11-28T18:55:00"]
    assert said["governs"] == {"already_delivered": len(after_cut), "by_present_mark": {"hold kept": len(after_cut)}}
    not_kept = sum(i % 2 for i in mine)
    assert said["fetch"] == {"versions": len(mine), "to_fetch": not_kept, "bytes": "unknown", "estimate_bytes": 100 * not_kept}
    assert said["no_end"] and said["order"] == ["cut", "field"] and "next pass" in said["takes_effect"]
    bounded = scope.add_entry(record, "early", "hold", {**WFI, "exposure_start_before": "2026-12-01T00:00:00"}, "t", "ann",
                              dry=True, before="cut")
    assert not bounded["no_end"] and bounded["order"] == ["early", "cut"] and bounded["fetch"].startswith("nothing")
    assert bounded["governs"]["already_delivered"] == sum(IMAGES[i][4] < "2026-12-01" for i in mine)


def test_a_new_entry_is_last_unless_it_names_the_entry_it_goes_before():
    record = Memory()
    for new, before in (("a", None), ("b", None), ("c", "a"), ("d", "b")):
        scope.add_entry(record, new, "hold", {"program": [7]}, "t", "ann", dry=False, before=before)
    assert [e["name"] for e in record.entries()] == ["c", "a", "d", "b"]
    for bad, how, said in (("a", {}, "is in force"), ("kept", {}, "shipped rule"), ("no name", {}, "not a name"),
                           ("e", {"before": "z"}, "no entry z")):
        with pytest.raises(ValueError, match=said):
            scope.add_entry(record, bad, "hold", {"program": [7]}, "t", "ann", dry=False, **how)
