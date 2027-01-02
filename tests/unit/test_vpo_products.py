"""The products duty (rapidpipe.vpo.products) on a faked record and planner: one stated contract each."""

from __future__ import annotations

import dataclasses
import datetime

import pytest

from rapidpipe import vpo
from rapidpipe.foundation.generations import FRAME_NOT_COVERED, NO_EARLIER_PASS, NOT_SEARCHED, SEARCH, WAITS, Difference, Search
from rapidpipe.vpo import arrivals, products
from rapidpipe.vpo.store import Store

NOW = datetime.datetime(2026, 12, 21, 3, 0, tzinfo=datetime.timezone.utc)
SEEN = datetime.datetime(2026, 12, 20, 4, 0, tzinfo=datetime.timezone.utc)
SETTINGS = {"label": "v1", "admit_per_pass": 10, "max_outstanding": 500,
            "candidate": (CANDIDATE := {"admit_per_pass": 30, "max_outstanding": 50})}


def arrival(name: str, mark: str = "process", delivered: int = 0, approved: tuple = (), seen: int = 0) -> dict:
    return {"file_set": name, "delivered": datetime.datetime(2026, 12, 1) + datetime.timedelta(days=delivered),
            "first_seen": SEEN + datetime.timedelta(hours=seen), "mark": mark, "approved_for": list(approved),
            "filter": "F158", "rule": "process"}


class FakeRecord:
    """The record's tables: arrivals, one current label (made on demand) and admissions."""

    def __init__(self, rows: list[dict], version: dict | None = None):
        self.rows, self.version, self.admitted, self.made = rows, version, {}, 0   # admitted by (label, file set, delivery)
        self.next = None                                                          # the candidate

    def current(self):
        return self.version

    def candidate(self):
        return self.next

    def labels(self):
        return {v["label"] for v in (self.version, self.next) if v}

    def several_kept(self, file_sets):
        return set()

    def make_candidate(self, version, who):
        self.next = version
        return version

    def make_current(self, version):
        self.made += 1
        self.version = version
        return version

    def eligible(self, label):
        out = []
        for r in self.rows:
            m = self.admitted.get((label, r["file_set"], r["delivered"]))
            if r["mark"] == "process" or label in r["approved_for"] or m:
                out.append({**r, **(m or {})})
        return out

    def admit(self, label, rows, now):
        for r in rows:
            self.admitted[label, r["file_set"], r["delivered"]] = {"admitted_at": now, "state": "admitted"}

    def update(self, label, found, now):
        for (k, f, d), m in self.admitted.items():
            if k == label and f in found:
                m["state"], m["reason"], m["finished_at"] = found[f]

    def under(self, label):
        return {f for k, f, _ in self.admitted if k == label}


class FakePlanner:
    """The pipeline: each stem's intake is submitted once; ``outstanding`` jobs are in Batch."""

    def __init__(self, outstanding: int = 0, waits: list | None = None, candidate_outstanding: int = 0):
        self.jobs, self.pending, self.waits, self.made, self.rooms = set(), outstanding, waits or [], 0, []
        self.bounds = {}                  # by run: (room, whether it replaces the run's per-pass limit)
        self.asked = {}                   # by run, in the order of the pass: the stems given
        self.candidate_pending = candidate_outstanding
        self.taken_in = set()             # stems whose intake has ended

    def make(self, settings, dry=False):
        self.made += not dry
        return {"label": settings["label"], "run": 7}

    def copy_version(self, version, label, why, who, dry, image=None, sets=(), differs=()):
        return {**version, "label": label, "run": None if dry else 17, "why": why}

    def recover(self, version, dry):
        return {}

    def awaiting_intake(self, version, stems):
        return [s for s in stems if s not in self.taken_in]

    def setup(self, version, filters, dry):
        return self.waits

    def outstanding(self, version):
        return {7: self.pending, 17: self.candidate_pending}.get(version["run"], 0)

    def submit(self, version, stems, room, max_intake, dry, own_bound=False, sources=None, owed=None, refused=None,
               intakes_only=False):
        self.rooms.append(room)
        self.bounds[version["run"]] = (room, own_bound)
        self.asked[version["run"]] = list(stems)
        new = [s for s in stems if (version["run"], s) not in self.jobs][:min(room, max_intake)]
        if not dry:
            self.jobs |= {(version["run"], s) for s in new}
        return {"submitted": {"intake": len(new)}, "held": []}

    def states(self, version, stems, held):
        return {s: ("working", "intake", None, None) for s in stems}

    def job_rows(self, version, ids):
        return []

    def references(self, version, held):
        return {"official": 0, "held": 0, "failed": 0}

    def sends(self, version):
        return {"topic": "none", "unsent": 0, "cut_off": 0, "cannot_send": 0}


def test_a_second_pass_with_nothing_changed_admits_and_submits_nothing():
    record, planner = FakeRecord([arrival("a"), arrival("b")]), FakePlanner()
    products.run(record, planner, SETTINGS, dry=False, now=NOW)
    again = products.run(record, planner, SETTINGS, dry=False, now=NOW)
    assert again["admitted"] == 0 and sum(again["submitted"].values()) == 0


def test_a_held_arrival_is_never_admitted():
    record = FakeRecord([arrival("a"), arrival("held", mark="hold")])
    products.run(record, FakePlanner(), SETTINGS, dry=False, now=NOW)
    assert ("held", arrival("held")["delivered"]) not in record.admitted


def test_of_a_file_sets_deliveries_one_is_admitted_the_approved_one_where_there_is_one_and_never_a_second():
    first, later = arrival("a"), arrival("a", delivered=3, seen=5)
    unapproved = products.choose([first, later], set(), "v1", 10)
    approved = products.choose([first, {**later, "approved_for": ["v1"]}], set(), "v1", 10)
    assert [r["delivered"] for r in unapproved] == [first["delivered"]]
    assert [r["delivered"] for r in approved] == [later["delivered"]]
    for had in (first, later):
        assert products.choose([first, {**later, "approved_for": ["v1"]}], {("a", had["delivered"])}, "v1", 10) == []


def test_a_pass_admits_at_most_its_bound():
    record = FakeRecord([arrival(f"s{i}") for i in range(25)])
    did = products.run(record, FakePlanner(), SETTINGS, dry=False, now=NOW)
    assert did["admitted"] == SETTINGS["admit_per_pass"] == len(record.admitted)


def test_a_pass_submits_at_most_the_remainder_under_the_ceiling_on_outstanding_jobs():
    planner = FakePlanner(outstanding=495)
    products.run(FakeRecord([arrival(f"s{i}") for i in range(10)]), planner, SETTINGS, dry=False, now=NOW)
    assert planner.rooms == [SETTINGS["max_outstanding"] - 495]


def test_a_paused_duty_does_no_work(tmp_path):
    store, calls = Store(str(tmp_path)), []
    duty = dataclasses.replace(vpo.DUTIES["products"], work=lambda s, dry: calls.append(1) or {})
    vpo.pause(store, duty.name, "test", "a pause")
    line = vpo.run_pass(store, duty)
    assert line["state"] == "paused" and calls == []


INTAKE = {"id": 1, "stage": "intake", "state": "published", "scope": {"file": "a"}, "refusal": None, "ended": None}
L2 = {"a": ((5, 1, 2), 9)}


def reference(refusal: str, **more) -> dict:
    return {"id": 2, "stage": "reference", "state": "failed", "scope": {"field": 9, "fid": 2, "sca": 1},
            "refusal": refusal, "ended": None, **more}


def test_a_frame_whose_reference_can_still_come_is_waiting_and_a_coverage_refusal_is_named_with_its_frames():
    assert products.states(["a"], [INTAKE], L2, refs={}, held={})["a"][0] == "waiting"
    refused = reference("CommandExit: measured coverage 0.3812 < 0.4", frames={(1, 1), (2, 1), (3, 1)})
    state, reason, *_ = products.states(["a"], [INTAKE, refused], L2, refs={}, held={})["a"]
    assert state == "waiting" and "reference job 2 " in reason and "3 frames" in reason and "0.3812" in reason


def test_frames_of_a_reference_failed_for_any_other_cause_are_failed_with_its_refusal_and_counted_apart():
    failed = reference("ToolFailed: awaicgen exited with code 4")
    state, reason, *_ = products.states(["a"], [INTAKE, failed], L2, refs={}, held={})["a"]
    assert state == "failed" and "awaicgen exited with code 4" in reason
    own, why, *_ = products.states(["b"], [{**INTAKE, "scope": {"file": "b"}, "state": "failed", "refusal": "E: x"}],
                                  {}, refs={}, held={})["b"]
    rows = [{**arrival(n), "admitted_at": NOW, "state": s, "reason": r} for n, s, r in (("a", state, reason), ("b", own, why))]
    did = products.figures(rows, NOW)
    assert did["states"]["failed"] == 2 and did["failed_on"] == {"own job": 1, "reference": 1}


DOUBLING = {"reference": {"generations": {"rule": "doubling"}}}


@pytest.mark.parametrize("search, state", [(Search(NOT_SEARCHED, reason=NO_EARLIER_PASS), "not searched"),
                                           (Search(WAITS, 2), "waiting"), (Search(SEARCH, 1, job=2), "working")])
def test_under_the_rule_an_image_without_a_search_job_is_what_the_planner_says_whatever_reference_is_official(search, state):
    key = next(iter(L2.values()))[0]
    built = {**reference(""), "state": "published", "refusal": None}
    history = {"id": 3, "stage": "difference", "state": "launched", "refusal": None, "ended": None,
               "scope": {**dict(zip(("expid", "sca", "fid"), key)), "purpose": "history", "generation": 1}}
    said = products.states(["a"], [INTAKE, built, history], L2, refs={(9, 2): 2}, held={}, searches={key: search})["a"]
    assert said[0] == state and (search.reason is None or said[1] == search.reason)


def test_a_search_refused_for_its_coverage_is_not_searched_and_a_history_so_refused_is_no_failure():
    key = next(iter(L2.values()))[0]
    refusal = "CommandExit: measured coverage 0.400000 < 0.5 of the frame, by the resampled reference"

    def refused(purpose):
        return {"id": 3, "stage": "difference", "state": "failed", "refusal": refusal, "ended": NOW,
                "scope": {**dict(zip(("expid", "sca", "fid"), key)), "purpose": purpose, "generation": 1}}
    said = products.states(["a"], [INTAKE, refused("search")], L2, refs={(9, 2): 2}, held={},
                           searches={key: Search(NOT_SEARCHED, 1, reason=FRAME_NOT_COVERED)})["a"]
    assert said == ("not searched", FRAME_NOT_COVERED, None, None)
    past = products.history([INTAKE, refused("history")], L2, {(9, 2): 2}, {3: Difference(key, "history", 1, 2)})
    assert past == {"in_work": 0, "failed": 0, "waits": {}}


def test_an_image_not_searched_is_in_no_backlog_and_a_label_without_one_is_not_told_of_the_state():
    rows = [{**arrival("a"), "admitted_at": NOW, "state": "not searched", "reason": NO_EARLIER_PASS}]
    did = products.figures(rows, NOW)
    assert did["states"]["not searched"] == 1 and did["backlog"] == 0 and did["oldest_hours"] is None
    assert "not searched" not in products.figures([], NOW)["states"]


def test_the_planners_counts_are_given_only_of_a_lane_it_was_given_whole():
    class Planner(FakePlanner):
        def submit(self, *given, **how):
            return {**super().submit(*given, **how), "images": {"searched": 1}, "history_owed": 4}

        def history(self, version):
            return {"in_work": 3, "failed": 0, "waits": {}}
    record, planner = FakeRecord([arrival(n, "hold", approved=("v2",)) for n in "ab"], {"label": "v1", "run": 7}), Planner()
    planner.taken_in = {"b"}
    record.next = {"label": "v2", "run": 17, "settings": DOUBLING}
    did = products.run(record, planner, SETTINGS, dry=False, now=NOW)
    assert "images" not in did and "history" not in did                     # the current label is at "once"
    assert "images" not in did["candidate"] and did["candidate"]["history"] == {"in_work": 3, "failed": 0}   # given the stem awaiting its intake alone
    planner.taken_in = {"a", "b"}
    did = products.run(record, planner, SETTINGS, dry=False, now=NOW)["candidate"]
    assert did["images"] == {"searched": 1} and did["history"] == {"owed": 4, "in_work": 3, "failed": 0}


def test_an_image_after_the_replays_clock_waits_for_it_whatever_it_is_searched_against_and_on_no_reference():
    key = next(iter(L2.values()))[0]
    for search in (Search(NOT_SEARCHED, reason=NO_EARLIER_PASS), Search(WAITS, 2), Search(SEARCH, 1, job=2)):
        said = products.states(["a"], [INTAKE], L2, refs={}, held={}, searches={key: search}, later=frozenset("a"))["a"]
        assert said == ("waiting", products.AFTER_CLOCK, None, None)
    rows = [{**arrival(n), "admitted_at": NOW, "state": "waiting", "reason": r} for n, r in (("a", products.AFTER_CLOCK), ("b", "field 9"))]
    did = products.figures(rows, NOW)
    assert did["waiting_on"] == {"kept asdf": 0, "several copies": 0, "clock": 1, "reference": 1} and did["backlog"] == 2
    assert "clock" not in products.figures(rows[1:], NOW)["waiting_on"]


def test_a_lanes_line_says_where_its_replay_stands_by_the_planners_pass_or_where_none_was_made_by_its_jobs():
    class Planner(FakePlanner):
        def submit(self, *given, **how):
            return {**super().submit(*given, **how), "replay": {"clock": 61002.0, "present": False, "rows_after": 2}}

        def replay(self, version):
            return {"clock": 61001.0, "present": False}

        def states(self, version, stems, held, replay=None):
            later = {s for s in stems if replay and s >= "b"}
            return {s: ("waiting", products.AFTER_CLOCK, None, None) if s in later else ("working", "x", None, None) for s in stems}

        def history(self, version):
            return {"in_work": 0, "failed": 0, "waits": {}}

    def line(step: float, **planner):
        settings = {"reference": {"generations": {"rule": "doubling", "replay_step_days": step}}}
        record = FakeRecord([arrival(n) for n in "abc"], {"label": "v1", "run": 7, "settings": settings})
        products.run(record, Planner(), SETTINGS, dry=False, now=NOW)               # the three are admitted
        return products.run(record, Planner(**planner), SETTINGS, dry=False, now=NOW)
    assert line(1.0)["replay"] == {"clock": 61002.0, "present": False, "after": 2}
    assert line(1.0, waits=["catalogs gaia"])["replay"] == {"clock": 61001.0, "present": False, "after": 2}
    assert "replay" not in line(0.0)


@pytest.mark.parametrize("whole", [True, False])
def test_at_a_clock_for_each_area_a_lane_is_read_by_its_whole_passs_clocks_else_by_its_jobs_and_says_neither(whole):
    passes = {"clock": 61002.0, "present": False, "rows_after": 2}
    jobs, read = {"clock": 61001.0, "present": False, "clocks": {5: 61001.0}}, []

    class Planner(FakePlanner):
        def submit(self, *given, **how):
            return {**super().submit(*given, **how), "replay": passes, **({"clocks": {5: 61002.0}} if whole else {})}

        def replay(self, version):
            return jobs

        def states(self, version, stems, held, replay=None):
            read.append(replay)
            return super().states(version, stems, held)

        def history(self, version):
            return {"in_work": 0, "failed": 0, "waits": {}}
    settings = {"reference": {"generations": {"rule": "doubling", "replay_step_days": 1.0, "replay_areas": True}}}
    record = FakeRecord([arrival(n) for n in "abc"], {"label": "v1", "run": 7, "settings": settings})
    did = products.run(record, Planner(), SETTINGS, dry=False, now=NOW)
    assert read[0] == ({**passes, "clocks": {5: 61002.0}} if whole else jobs)
    assert did["replay"] == {"clock": 61002.0 if whole else 61001.0, "present": False, "after": 0} and "clocks" not in did


def test_an_empty_record_is_given_its_current_version_by_the_pass_which_goes_on():
    record, planner = FakeRecord([arrival("a")]), FakePlanner()
    did = products.run(record, planner, SETTINGS, dry=False, now=NOW)
    products.run(record, planner, SETTINGS, dry=False, now=NOW)
    assert record.made == planner.made == 1 and did["label"] == "v1" and did["admitted"] == 1


def test_nothing_is_admitted_while_the_dataset_awaits_its_imports():
    record = FakeRecord([arrival("a")])
    did = products.run(record, FakePlanner(waits=["catalogs gaia"]), SETTINGS, dry=False, now=NOW)
    assert did["admitted"] == 0 and record.admitted == {}


def test_a_dry_pass_changes_nothing():
    for version in (None, {"label": "v1", "run": 7}):
        record, planner = FakeRecord([arrival("a")], version), FakePlanner()
        products.run(record, planner, SETTINGS, dry=True, now=NOW)
        assert record.made == 0 and record.admitted == {} and planner.jobs == set()


def test_the_shipped_settings_load():
    settings = products.load_settings()
    assert "label" not in settings
    assert settings["admit_per_pass"] >= 1 and settings["max_outstanding"] >= 1
    # an environment that sets the current label's bounds leaves the candidate's as shipped
    assert products.load_settings("rapid")["candidate"] == settings["candidate"]


def test_a_live_set_arrival_is_marked_process_by_its_named_rule_and_a_dry_pass_would_admit_it():
    import pandas as pd

    tie, rules = arrivals.load_rules(name="dev")
    live = pd.DataFrame([{"file_set": "r0140001061001001001_0001_wfi08", "program": 1400, "filter": "F146",
                          "detector": "WFI08", "exposure_type": "WFI_IMAGE",
                          "exposure_start": pd.Timestamp("2026-12-25T18:00:00"), "later_version": False,
                          "kept_url": "s3://kept/l2/r0140001061001001001_0001_wfi08.fits.gz"}])
    marked = arrivals.mark(live, rules).iloc[0]
    assert (marked["mark"], marked["rule"]) == ("process", "live-set")
    record = FakeRecord([{**arrival(marked["file_set"]), "filter": "F146"}], {"label": "v1", "run": 7})
    did = products.run(record, FakePlanner(), SETTINGS, dry=True, now=NOW)
    assert did["admitted"] == 1 and record.admitted == {}




CURRENT = {"label": "v1", "run": 7, "job_definition": "dev-pipeline:8", "image_digest": "sha256:aa", "calibration": {}}


def beside(*rows: dict, **planner) -> tuple[FakeRecord, FakePlanner]:
    """A record of ``rows`` with a current label, v1, and a candidate, v2, and a planner."""
    record = FakeRecord(list(rows), dict(CURRENT))
    record.next = {"label": "v2", "run": 17}
    return record, FakePlanner(**planner)


def test_a_candidate_is_given_the_approved_alone_after_the_current_labels_work():
    record, planner = beside(arrival("both", approved=("v2",)), arrival("live"))
    did = products.run(record, planner, SETTINGS, dry=False, now=NOW)
    assert record.under("v1") == {"both", "live"} and record.under("v2") == {"both"}
    assert list(planner.asked) == [7, 17]                                    # the order of the pass
    assert {"backlog", "oldest_hours", "hours", "states"} <= set(did["candidate"])


def test_a_candidates_work_is_bounded_by_its_own_table_and_its_own_jobs_and_the_current_labels_by_the_labels():
    rows = [arrival(f"s{i}", approved=("v2",)) for i in range(40)]
    record, planner = beside(*rows, outstanding=490, candidate_outstanding=45)
    did = products.run(record, planner, SETTINGS, dry=False, now=NOW)
    assert (did["admitted"], did["candidate"]["admitted"]) == (SETTINGS["admit_per_pass"], CANDIDATE["admit_per_pass"])
    # the candidate's room replaces its run's per-pass limit; the label's only lowers it
    assert planner.bounds == {7: (SETTINGS["max_outstanding"] - 490, False), 17: (CANDIDATE["max_outstanding"] - 45, True)}


def test_while_a_candidates_stem_awaits_its_intake_the_planner_is_given_only_those():
    record, planner = beside(*(arrival(f"c{i}", mark="hold", approved=("v2",)) for i in range(4)))
    planner.taken_in = {"c0", "c1"}
    products.run(record, planner, SETTINGS, dry=False, now=NOW)
    assert planner.asked[17] == ["c2", "c3"]
    planner.taken_in = {"c0", "c1", "c2", "c3"}
    products.run(record, planner, SETTINGS, dry=False, now=NOW)
    assert planner.asked[17] == ["c0", "c1", "c2", "c3"]


def test_a_candidate_is_refused_without_a_current_label_beside_another_candidate_or_under_a_taken_label():
    planner = FakePlanner()
    for record, label in ((FakeRecord([]), "v2"), (FakeRecord([], dict(CURRENT)), "v1")):
        with pytest.raises(ValueError):
            products.make_candidate(record, planner, label, "flight-kept", "why", "ben", dry=False)
    record = FakeRecord([], dict(CURRENT))
    products.make_candidate(record, planner, "v2", "flight-kept", "why", "ben", dry=False)
    with pytest.raises(ValueError):
        products.make_candidate(record, planner, "v3", "flight-kept", "why", "ben", dry=False)
    dry = FakeRecord([], dict(CURRENT))
    assert products.make_candidate(dry, planner, "v2", "flight-kept", "why", "ben", dry=True)["run"] is None and dry.candidate() is None


@pytest.mark.parametrize("store, expiring", [("flight-kept", "s3://b-flight-expiring/v9"), ("other-kept", "s3://b-other-expiring/v9"),
                                             ("flight-expiring", None), ("other-expiring", None)])
def test_a_label_in_a_kept_store_has_the_same_directory_of_its_expiring_twin_and_one_in_an_expiring_store_no_second(
        monkeypatch, store, expiring):
    monkeypatch.setattr(products.Pipeline, "_bucket", lambda self, parameter: "b-" + parameter.split("/")[-1].removesuffix("-bucket"))
    planner = products.Pipeline(None, Store("/nonexistent"), "test")
    assert planner.roots({"label": "v9", "store": store}) == (f"s3://b-{store}/v9", expiring)


def test_the_shipped_settings_name_a_labels_own_topic_for_its_environment_and_the_label():
    assert products.load_settings()["topic"]["name"].format(env="rapid", label="v2") == "rapid.internal.v2"
