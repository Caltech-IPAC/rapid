"""The products duty (rapidpipe.vpo.products) on a faked record and planner: one stated contract each."""

from __future__ import annotations

import dataclasses
import datetime

from rapidpipe import vpo
from rapidpipe.vpo import arrivals, products
from rapidpipe.vpo.store import Store

NOW = datetime.datetime(2026, 12, 21, 3, 0, tzinfo=datetime.timezone.utc)
SEEN = datetime.datetime(2026, 12, 20, 4, 0, tzinfo=datetime.timezone.utc)
SETTINGS = {"label": "v1", "admit_per_pass": 10, "max_outstanding": 500}


LOAD = {"name": "load-case", "store": "flight-expiring", "admit_per_pass": 100, "max_outstanding": 50}
WITH_LOAD = {**SETTINGS, "load_case": LOAD}


def arrival(name: str, mark: str = "process", delivered: int = 0, approved: tuple = (), seen: int = 0,
            rule: str = "process") -> dict:
    return {"file_set": name, "delivered": datetime.datetime(2026, 12, 1) + datetime.timedelta(days=delivered),
            "first_seen": SEEN + datetime.timedelta(hours=seen), "mark": mark, "approved_for": list(approved),
            "filter": "F158", "rule": rule}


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

    def eligible(self, label, rules=(None, False)):
        prefix, inside = rules
        out = []
        for r in self.rows:
            m = self.admitted.get((label, r["file_set"], r["delivered"]))
            ours = r["rule"].startswith(prefix) if prefix else False
            if (r["mark"] == "process" and ours == inside) or (not inside and label in r["approved_for"]) or m:
                out.append({**r, **(m or {})})
        return out

    def admit(self, label, rows, now):
        for r in rows:
            self.admitted[label, r["file_set"], r["delivered"]] = {"admitted_at": now, "state": "admitted"}

    def update(self, label, found, now):
        for (k, f, d), m in self.admitted.items():
            if k == label and f in found:
                m["state"], m["reason"], m["finished_at"] = found[f]

    def unrecorded(self, urls):
        return []

    def under(self, label):
        return {f for k, f, _ in self.admitted if k == label}


class FakePlanner:
    """The pipeline: each stem's intake is submitted once; ``outstanding`` jobs are in Batch."""

    def __init__(self, outstanding: int = 0, waits: list | None = None, stopped=None, unsettled=None,
                 load_outstanding: int = 0, candidate_outstanding: int = 0):
        self.jobs, self.pending, self.waits, self.made, self.rooms = set(), outstanding, waits or [], 0, []
        self.bounds = {}                  # by run: (room, whether it replaces the run's per-pass limit)
        self.stopped, self.why, self.load_pending, self.asked = stopped, unsettled, load_outstanding, {}
        self.candidate_pending = candidate_outstanding
        self.taken_in = set()             # stems whose intake has ended

    def make(self, settings, dry=False):
        self.made += not dry
        return {"label": settings["label"], "run": 7}

    LANES = {"v1": 8, "v2": 9}            # each label's load-case run

    def lane(self, version, load):
        run = self.LANES.get(version["label"])
        return run and {**version, "run": run, "stopped": self.stopped}

    def copy_version(self, version, label, why, who, dry, image=None, sets=()):
        return {**version, "label": label, "run": None if dry else 17, "why": why}

    def unsettled(self, load, unrecorded):
        return self.why

    def recover(self, version, dry):
        return {}

    def awaiting_intake(self, version, stems):
        return [s for s in stems if s not in self.taken_in]

    def setup(self, version, filters, dry):
        return self.waits

    def outstanding(self, version):
        return {7: self.pending, 8: self.load_pending, 17: self.candidate_pending}.get(version["run"], 0)

    def submit(self, version, stems, room, max_intake, dry, own_bound=False, sources=None, owed=None):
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


def test_a_live_set_arrival_is_marked_process_by_its_named_rule_and_a_dry_pass_would_admit_it():
    import pandas as pd

    tie, rules = arrivals.load_rules(name="dev")
    live = pd.DataFrame([{"file_set": "r0140001061001001001_0001_wfi08", "program": 1400, "filter": "F146",
                          "detector": "WFI08", "exposure_type": "WFI_IMAGE",
                          "exposure_start": pd.Timestamp("2026-12-23T18:00:00"), "later_version": False,
                          "kept_url": "s3://kept/l2/r0140001061001001001_0001_wfi08.fits.gz"}])
    marked = arrivals.mark(live, rules).iloc[0]
    assert (marked["mark"], marked["rule"]) == ("process", "live-set")
    record = FakeRecord([{**arrival(marked["file_set"]), "filter": "F146"}], {"label": "v1", "run": 7})
    did = products.run(record, FakePlanner(), SETTINGS, dry=True, now=NOW)
    assert did["admitted"] == 1 and record.admitted == {}


V1 = {"label": "v1", "run": 7}


def test_a_load_case_arrival_is_admitted_at_its_own_run_and_never_at_the_label():
    record, planner = FakeRecord([arrival("live"), arrival("load", rule="load-case-1043")], V1), FakePlanner()
    did = products.run(record, planner, WITH_LOAD, dry=False, now=NOW)
    assert record.under("v1") == {"live"} and record.under("v1/load-case") == {"load"}
    assert planner.asked == {7: ["live"], 8: ["load"]} and did["load_case"]["run"] == 8


def test_with_the_load_cases_run_stopped_or_at_its_ceiling_a_live_arrival_is_still_admitted_and_submitted():
    for planner in (FakePlanner(stopped="2026-12-21T05:00:00Z"), FakePlanner(load_outstanding=LOAD["max_outstanding"])):
        record = FakeRecord([arrival("live", seen=30), arrival("load", rule="load-case-1043")], V1)
        did = products.run(record, planner, WITH_LOAD, dry=False, now=NOW)
        assert record.under("v1") == {"live"} and did["submitted"] == {"intake": 1}
        assert (7, "live") in planner.jobs and (8, "load") not in planner.jobs


def test_the_load_case_is_admitted_only_once_its_supply_has_settled_and_then_whole():
    rows = [arrival(f"l{i}", rule="load-case-1087") for i in range(30)]
    record = FakeRecord(rows, V1)
    did = products.run(record, FakePlanner(unsettled="the fetch duty's last pass left 900 versions to take"),
                       WITH_LOAD, dry=False, now=NOW)
    assert did["load_case"]["admitted"] == 0 and record.under("v1/load-case") == set()
    did = products.run(record, FakePlanner(), WITH_LOAD, dry=False, now=NOW)
    assert did["load_case"]["admitted"] == 30 and did["load_case"]["supply"] == "settled"


class Supply:
    """The catalogue, the fetch duty's record and the real arrivals pass over them, for one load-case file set."""

    def __init__(self, root, monkeypatch):
        monkeypatch.setenv("RAPIDPIPE_VPO_SETTINGS", "dev")
        from tests.unit.test_vpo_arrivals import Memory
        self.store = Store(str(root / "soc"))
        self.record = Memory(self.store)
        self.store.put("poll/20261220T040337Z.json", b"{}")

    def lists(self, rows: list[tuple]) -> None:
        """The catalogue's rows of the file set, each ``(filedate, the kept copy's own date or None)`` and,
        for a version the catalogue met after its first poll, when it first saw it."""
        import pandas as pd

        from tests.support.vpo import Fetched
        from tests.unit.test_vpo_arrivals import _put, _row
        listed = [_row("a", filedate, *seen, start="2026-10-18T08:35:24") for filedate, _, *seen in rows]
        _put(self.store, "exposures", listed)
        self.store.saved = Fetched()
        self.store.saved.write([{
            "fileSetName": "a", "filedate": pd.Timestamp(r["filedate"]).isoformat(), "productLevel": r["productLevel"],
            "state": "kept", "key": f"l2/a/{own}.fits.gz"} for r, (_, own, *_) in zip(listed, rows) if own])

    def arrivals_pass(self, fails: bool = False) -> None:
        def work(store, dry):
            if fails:
                raise RuntimeError("the database is unreachable")
            return arrivals.run(store, self.record, arrivals.load_rules(name="dev"), dry, NOW.replace(tzinfo=None))
        line = vpo.run_pass(self.store, dataclasses.replace(vpo.DUTIES["arrivals"], work=work))
        assert line["state"] == ("failed" if fails else "ok")

    def unsettled(self) -> str | None:
        def unrecorded(urls):
            return [u for u in urls if u not in set(self.record.frame["kept_url"].dropna())]
        return self.planner().unsettled(LOAD, unrecorded)

    def planner(self):
        """The pipeline reading this supply's two records in place of the database's."""
        from tests.support.vpo import Versions
        planner = products.Pipeline(None, self.store, "test")
        planner.supply = lambda: (Versions(self.store).read(), self.store.saved.read())
        return planner


def test_the_supply_is_unsettled_while_a_kept_version_is_not_in_the_arrivals_record_failed_pass_or_not(tmp_path, monkeypatch):
    supply = Supply(tmp_path, monkeypatch)
    supply.lists([("2026-10-20T00:00:00", None)])
    supply.arrivals_pass()
    assert "to take" in supply.unsettled()
    supply.lists([("2026-10-20T00:00:00", "20261020")])
    assert "lacks 1 of its kept copies" in supply.unsettled()               # its last pass worked, before the copy was kept
    supply.arrivals_pass(fails=True)
    assert "lacks 1 of its kept copies" in supply.unsettled()


def test_the_supply_is_settled_once_the_records_agree_failed_pass_or_not_and_whatever_is_written_after(tmp_path, monkeypatch):
    supply = Supply(tmp_path, monkeypatch)
    supply.lists([("2026-10-20T00:00:00", "20261020")])
    supply.arrivals_pass()
    assert supply.unsettled() is None
    supply.arrivals_pass(fails=True)
    supply.lists([("2026-10-20T00:00:00", "20261020")])                     # the fetch record written again, later than any pass
    assert supply.unsettled() is None


def test_a_version_still_to_fetch_first_seen_dated_or_not_leaves_the_supply_unsettled_and_the_lanes_after_it_worked(tmp_path, monkeypatch):
    supply = Supply(tmp_path, monkeypatch)                           # one met at the catalogue's first poll, one after it
    supply.lists([("2026-10-20T00:00:00", None), ("2026-10-21T00:00:00", None, "2026-12-22T09:00:00")])
    record = FakeRecord([arrival("load", rule="load-case-1043"), arrival("new", mark="hold", approved=("v2",))], V1)
    record.next = {"label": "v2", "run": 17}
    planner = FakePlanner()
    planner.unsettled = supply.planner().unsettled
    did = products.run(record, planner, WITH_LOAD, dry=False, now=NOW)
    assert "2 of its versions to take" in did["load_case"]["supply"] and did["load_case"]["admitted"] == 0
    assert did["candidate"]["admitted"] == 1 and (17, "new") in planner.jobs
    assert "to take" in did["candidate"]["load_case"]["supply"]
    again = products.run(record, planner, WITH_LOAD, dry=False, now=NOW)
    for lane in (again, again["load_case"], again["candidate"], again["candidate"]["load_case"]):
        assert lane["admitted"] == 0 and sum(lane["submitted"].values()) == 0


def test_a_tied_delivery_shares_its_kept_copy_and_a_later_delivery_needs_its_own_in_the_arrivals_record(tmp_path, monkeypatch):
    supply = Supply(tmp_path, monkeypatch)
    tied = [("2026-10-20T00:00:00", "20261020"), ("2026-10-20T00:00:03", "20261020")]
    supply.lists(tied)
    supply.arrivals_pass()
    assert len(supply.record.frame) == 1 and supply.unsettled() is None
    supply.lists([*tied, ("2026-11-02T00:00:00", "20261102")])
    assert "20261102" in supply.unsettled()
    supply.arrivals_pass()
    assert len(supply.record.frame) == 2 and supply.unsettled() is None


def test_while_a_load_case_stem_awaits_its_intake_the_planner_is_given_only_those():
    record = FakeRecord([arrival(f"l{i}", rule="load-case-1043") for i in range(4)], V1)
    planner = FakePlanner()
    planner.taken_in = {"l0", "l1"}
    products.run(record, planner, WITH_LOAD, dry=False, now=NOW)
    assert planner.asked[8] == ["l2", "l3"]
    planner.taken_in = {"l0", "l1", "l2", "l3"}
    products.run(record, planner, WITH_LOAD, dry=False, now=NOW)
    assert planner.asked[8] == ["l0", "l1", "l2", "l3"]


def test_the_load_case_rules_mark_only_its_kept_first_versions_and_take_none_of_the_live_set():
    import pandas as pd

    tie, rules = arrivals.load_rules(name="dev")

    def row(name, program, start, detector=8, kept=True, later=False, filter="F146"):
        return {"file_set": name, "program": program, "filter": filter, "detector": detector,
                "exposure_type": "WFI_IMAGE", "exposure_start": pd.Timestamp(start), "later_version": later,
                "kept_url": f"s3://kept/l2/{name}.fits.gz" if kept else None}
    D = pd.DataFrame([row("a", 1043, "2026-10-18T08:35:24"), row("b", 1043, "2026-10-18T08:35:24", kept=False),
                      row("c", 1043, "2026-12-14T22:44:15", filter="F158"), row("d", 1087, "2026-10-10T03:33:28"),
                      row("e", 1087, "2026-10-09T12:00:16.47", detector=15), row("f", 1087, "2026-10-09T12:00:16.47", detector=16),
                      row("g", 1087, "2026-10-10T03:33:28", later=True), row("h", 1043, "2026-12-06T12:26:09", filter="F158")])
    got = dict(zip(D.file_set, arrivals.mark(D, rules).rule))
    assert got == {"a": "load-case-1043", "b": "november-cut", "c": "process", "d": "load-case-1087",
                   "e": "load-case-1087-first", "f": "november-cut", "g": "november-cut", "h": "load-case-1043"}


def test_the_load_case_selections_take_its_frames_and_no_neighbour():
    import pandas as pd

    from rapidpipe.vpo import fetch

    def row(name, program, start, detector="WFI08"):
        return {"fileSetName": name, "program": program, "exposure_start_time": pd.Timestamp(start),
                "detector": detector, "optical_element": "F146", "exposure_type": "WFI_IMAGE", "pass": 1, "l2": True}
    E = pd.DataFrame([row("a", 1043, "2026-09-28T05:37:27"), row("b", 1043, "2026-09-21T11:19:54"),
                      row("c", 1043, "2026-12-14T22:23:41"), row("d", 1087, "2026-10-10T00:09:51"),
                      row("e", 1087, "2026-10-09T13:54:49"), row("f", 1087, "2026-10-09T12:00:16.47", "WFI15"),
                      row("g", 1087, "2026-10-09T12:00:16.47", "WFI16")])
    taken = set(fetch.select(E, fetch.load_selections("dev")).fileSetName)
    assert taken == {"a", "d", "f"}


V2_LOAD = [arrival(f"l{i}", rule="load-case-1043") for i in range(3)]
CURRENT = {"label": "v1", "run": 7, "job_definition": "dev-pipeline:8", "image_digest": "sha256:aa", "calibration": {}}


def test_the_load_cases_room_replaces_its_runs_per_pass_limit_and_the_labels_own_lane_keeps_it():
    record, planner = FakeRecord([arrival("live"), arrival("load", rule="load-case-1043")], V1), FakePlanner()
    products.run(record, planner, WITH_LOAD, dry=False, now=NOW)
    assert planner.bounds == {7: (SETTINGS["max_outstanding"], False), 8: (LOAD["max_outstanding"], True)}


def test_the_load_case_is_counted_and_not_worked_at_a_label_nobody_asked_for_it_at():
    record, planner = FakeRecord([*V2_LOAD, arrival("live")], dict(CURRENT)), FakePlanner()
    planner.LANES = {}
    products.make_candidate(record, planner, "v2", "flight-kept", "why", "ben", dry=False)
    did = products.run(record, planner, WITH_LOAD, dry=False, now=NOW)
    for part in (did, did["candidate"]):
        assert part["load_case"]["images"] == 3 and part["load_case"]["not_asked"] == "not asked for at this label"
    assert {k for k, *_ in record.admitted} == {"v1"} and did["backlog"] == 1


def test_a_candidate_is_given_the_approved_alone_after_the_current_labels_work_and_under_the_load_cases_ceiling():
    record = FakeRecord([arrival("both", approved=("v2",)), arrival("live"), *V2_LOAD], dict(CURRENT))
    record.next, planner = {"label": "v2", "run": 17}, FakePlanner(load_outstanding=LOAD["max_outstanding"] - 5)
    did = products.run(record, planner, WITH_LOAD, dry=False, now=NOW)
    assert record.under("v1") == {"both", "live"} and record.under("v2") == {"both"}
    assert list(planner.asked) == [7, 8, 17, 9]                              # the order of the pass
    assert planner.bounds[17] == (LOAD["max_outstanding"] - did["load_case"]["outstanding"], True)
    assert planner.bounds[9][0] == planner.bounds[17][0] - 1                 # and the candidate's own work counts too
    assert {"backlog", "oldest_hours", "hours", "states"} <= set(did["candidate"])


def test_a_candidate_made_by_one_command_has_the_load_case_admitted_at_its_own_run_while_the_label_admits_live():
    record, planner = FakeRecord([*V2_LOAD, arrival("live", seen=30)], dict(CURRENT)), FakePlanner()
    made = products.make_candidate(record, planner, "v2", "flight-kept", "a second label", "ben", dry=False)
    did = products.run(record, planner, WITH_LOAD, dry=False, now=NOW)
    assert made["copy_of"] == "v1" and record.candidate()["image_digest"] == CURRENT["image_digest"]
    assert record.under("v2/load-case") == {"l0", "l1", "l2"} and record.under("v1") == {"live"}
    busy = did["load_case"]["outstanding"]                  # the current label's load case, counted against the ceiling
    assert did["candidate"]["load_case"]["run"] == 9 and planner.bounds[9] == (LOAD["max_outstanding"] - busy, True)
    again = products.run(record, planner, WITH_LOAD, dry=False, now=NOW)["candidate"]["load_case"]
    assert again["admitted"] == 0 and sum(again["submitted"].values()) == 0


def test_the_candidates_load_case_shares_the_ceiling_with_the_current_ones():
    record = FakeRecord(V2_LOAD, dict(CURRENT))
    record.next = {"label": "v2", "run": 17}
    planner = FakePlanner(load_outstanding=LOAD["max_outstanding"] - 5)
    did = products.run(record, planner, WITH_LOAD, dry=False, now=NOW)
    assert planner.bounds[9][0] == LOAD["max_outstanding"] - did["load_case"]["outstanding"] < 5


def test_the_current_labels_load_case_and_a_candidate_with_jobs_out_stay_under_the_one_ceiling_together():
    out = LOAD["max_outstanding"] - 2                                        # the candidate's own jobs, launched or running
    for candidate in ({"label": "v2", "run": 17}, {"label": "v2", "run": 17, "stopped": "2026-12-23T05:00:00Z"}):
        record, planner = FakeRecord(V2_LOAD, dict(CURRENT)), FakePlanner(candidate_outstanding=out)
        record.next = candidate
        did = products.run(record, planner, WITH_LOAD, dry=False, now=NOW)
        assert sum(did["load_case"]["submitted"].values()) == 2 < len(V2_LOAD)   # work is left, and the room is the remainder
        assert did["load_case"]["outstanding"] + out <= LOAD["max_outstanding"]
        assert planner.bounds[9][0] == 0                                     # and the candidate's load case has none left


def test_a_candidate_is_refused_without_a_current_label_beside_another_candidate_or_under_a_taken_label():
    import pytest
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
