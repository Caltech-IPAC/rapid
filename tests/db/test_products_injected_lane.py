"""The products pass works a label's injected side: one more lane, from the injected copies and with the delivered
side's own references, in the room the delivered side left, holding nothing of it.

The commands, the record, the planner and Batch are :mod:`tests.db.test_products_route`'s: real passes on the real tables.
A copy is recorded as the injected-copies duty records it, and a container's work is done by the test through the real publisher.
"""

from __future__ import annotations

import datetime
import json

import pytest

from rapidpipe.foundation import create_job, publish
from rapidpipe.vpo import products
from tests.db import test_products_stuck as stuck
from tests.db.test_products_route import route  # noqa: F401 (a fixture)
from tests.db.test_products_stuck import BOUNDS, FID, duty, stem  # noqa: F401 (duty: a fixture)

BROKEN = "IncompleteReadError: a broken read"
FAR = stuck.CENTRE[0] + 2.0              # a frame there is of another field


def copy_url(n: int, version: str = "2") -> str:
    return f"s3://other-kept/injected/{version}/l2/{stem(n)}/20261214.asdf"


class Lanes:
    """A label ``v2`` with an injected side, made current, whose image reads the copy an intake names."""

    def __init__(self, route, reads: str = "either"):  # noqa: F811
        self.route, self.sql, self.duty = route, route.sql, route.duty
        self.sql("UPDATE processing_versions SET calibration = calibration || jsonb_build_object('kept_copy', %s::text)", (reads,))
        route.candidate("v2", injected="2")
        route.move("v2")

    def copy(self, *numbers: int, version: str = "2", state: str = "made") -> None:
        for n in numbers:
            made = (copy_url(n, version), "t", stuck.SEEN) if state == "made" else (None, None, None)
            self.sql("INSERT INTO injected_copies (version, file_set, delivered, state, changed_at, copy_url, truth_url, made_at)"
                     " VALUES (%s, %s, '2026-12-14', %s, now(), %s, %s, %s)", (version, stem(n), state, *made))

    def one_pass(self, ceiling: int = 100, **how) -> dict:
        bounds = {**BOUNDS, "max_outstanding": ceiling}
        return self.route.one_pass({**bounds, "candidate": bounds}, **how)

    def run(self, injected: bool, label: str = "v2") -> int:
        ((run,),) = self.sql(f"SELECT {'injected_run' if injected else 'run'} FROM processing_versions WHERE label = %s", (label,))
        return run

    def jobs(self, stage: str, injected: bool) -> list[tuple]:
        """A side's jobs of a stage: ``(id, state, scope)``."""
        return self.sql("SELECT id, state, scope FROM jobs WHERE run = %s AND stage = %s ORDER BY id", (self.run(injected), stage))

    def take_in(self, *numbers: int, injected: bool, **where) -> None:
        """The images' intakes end well."""
        jobs = {scope["file"]: job for job, _, scope in self.jobs("intake", injected)}
        for n in numbers:
            self.duty.take_in(jobs[stem(n)], **where)

    def frames(self, job: int) -> set[tuple]:
        """The frames a reference job is given, as the producer names them."""
        return set(self.sql("SELECT e.name, l.sca FROM job_inputs i JOIN l2files l ON l.job = i.source_job JOIN exposure_ids e"
                            " ON e.dataset = l.dataset AND e.expid = l.expid WHERE i.job = %s AND i.product = 'l2files'", (job,)))

    def build(self, injected: bool) -> int:
        """The side's one reference job in work ends well, built from the frames it was given."""
        ((job, scope, dataset),) = self.sql("SELECT j.id, j.scope, r.dataset FROM jobs j JOIN runs r ON r.id = j.run WHERE j.run = %s"
                                            " AND j.stage = 'reference' AND j.state = 'launched'", (self.run(injected),))
        rids = [r for r, in self.sql("SELECT source_job FROM job_inputs WHERE job = %s AND product = 'l2files'", (job,))]
        self.duty.world.write(job, 1, {
            "refimages": [{"rfid": job, "dataset": dataset, "field": scope["field"], "fid": scope["fid"], "filename": "r.fits",
                           "checksum": "0" * 32, "status": 1, "nframes": len(rids)}],
            "refimimages": [{"rfid": job, "rid": r} for r in rids]})
        assert publish(self.duty.world.conn, job, 1, self.duty.world.prefix(job, 1))["refusal"] is None
        return job

    def states(self, injected: bool) -> dict[int, tuple]:
        c = "injected_" if injected else ""
        return {int(f[17:20]): (s, r) for f, s, r in self.sql(
            f"SELECT file_set, {c}state, {c}reason FROM admissions WHERE label = 'v2' ORDER BY 1")}


@pytest.fixture()
def lanes(route):  # noqa: F811
    return Lanes(route)


def intakes(did: dict) -> int:
    return did["submitted"].get("intake", 0)


# --- which lanes, in which order, in what room -------------------------------------------------------

def test_the_injected_sides_come_after_both_labels_the_current_labels_first(route, lanes):  # noqa: F811
    route.arrive(1)
    lanes.copy(1)
    route.candidate("v3")
    route.approve(1, label="v3")
    did = lanes.one_pass()
    order = [r for r, in lanes.sql("SELECT run FROM jobs WHERE stage = 'intake' ORDER BY id")]
    assert order == [lanes.run(False), lanes.run(False, "v3"), lanes.run(True), lanes.run(True, "v3")]
    assert intakes(did["injected"]) == intakes(did["candidate"]["injected"]) == 1


def test_an_injected_side_submits_only_what_its_delivered_side_left_and_nothing_when_that_is_nothing(route, lanes):  # noqa: F811
    for n in (1, 2, 3):
        route.arrive(n)
    lanes.copy(1, 2, 3)
    did = lanes.one_pass(ceiling=3)                                       # the delivered side fills it
    assert intakes(did) == 3 and did["injected"]["room"] == 0 and stuck.submitted(did["injected"]) == 0
    assert lanes.jobs("intake", True) == [] and lanes.states(True)[1] == ("admitted", "not yet taken in")
    did = lanes.one_pass(ceiling=5)
    assert (did["injected"]["room"], intakes(did["injected"])) == (2, 2)
    assert stuck.submitted(lanes.one_pass(ceiling=5)["injected"]) == 0


def test_an_injected_sides_jobs_count_against_the_labels_one_bound(route, lanes):  # noqa: F811
    route.arrive(1)
    lanes.copy(1)
    lanes.one_pass(ceiling=2)                                             # one job of each side
    route.arrive(2)
    did = lanes.one_pass(ceiling=2)
    assert (did["room"], intakes(did), did["outstanding"]) == (0, 0, 1)
    assert intakes(lanes.one_pass(ceiling=3)) == 1


def test_the_delivered_sides_retries_come_before_the_injected_sides_work(route, lanes):  # noqa: F811
    route.arrive(1)
    lanes.one_pass()
    lanes.duty.end(lanes.jobs("intake", False)[0][0], BROKEN)
    lanes.copy(1)
    did = lanes.one_pass(ceiling=1)
    assert len(did["retried"]) == 1 and did["injected"]["room"] == 0 and lanes.jobs("intake", True) == []


def test_with_no_room_nothing_the_dataset_lacks_is_imported(route, lanes, monkeypatch):  # noqa: F811
    asked = {}
    monkeypatch.setattr(route.planner, "setup", lambda version, wanted, dry: asked.update({version["dataset"]: dry}) or ["psfs"])
    route.arrive(1)
    lanes.sql("INSERT INTO admissions (label, file_set, delivered, admitted_at, state, changed_at)"
              " VALUES ('v2', %s, '2026-12-14', now(), 'admitted', now())", (stem(1),))
    create_job(lanes.duty.world.conn, lanes.run(False), "psf", {})
    lanes.one_pass(ceiling=1)
    assert asked == {"v2": False, "v2+injected": True}
    lanes.one_pass(ceiling=2)
    assert asked["v2+injected"] is False


# --- what it takes in --------------------------------------------------------------------------------

def test_it_takes_in_the_admitted_whose_copy_at_the_labels_version_is_recorded_each_from_that_copy(route, lanes):  # noqa: F811
    for n in (1, 2, 3, 4):
        route.arrive(n)
    route.arrive(5, mark="hold", rule="a-cut")                            # never admitted, its copy recorded for another label
    lanes.copy(1, 5)
    lanes.copy(2, state="rendering")
    lanes.copy(3, version="1")
    did = lanes.one_pass()["injected"]
    ((_, _, scope),) = lanes.jobs("intake", True)
    assert (scope["file"], scope["source"], scope["dataset"]) == (stem(1), copy_url(1), "v2+injected")
    assert {n: s for n, (s, _) in lanes.states(True).items()} == {1: "working", 2: None, 3: None, 4: None}
    assert (did["admitted"], did["states"]["not admitted"], did["backlog"]) == (1, 3, 4)
    assert {scope["source"] for *_, scope in lanes.jobs("intake", False)} == {route.kept(n, "2026-12-14") for n in (1, 2, 3, 4)}
    lanes.copy(4)
    assert lanes.one_pass()["injected"]["admitted"] == 1 and lanes.jobs("intake", True)[-1][2]["source"] == copy_url(4)


def test_a_label_whose_image_cannot_read_the_copy_an_intake_names_takes_none_in(route):  # noqa: F811
    lanes = Lanes(route, reads="named")
    route.arrive(1)
    lanes.copy(1)
    did = lanes.one_pass()
    assert intakes(did) == 1 and lanes.jobs("intake", True) == []
    assert lanes.states(True)[1] == ("waiting", products.ASDF_KEPT) and did["injected"]["waiting_on"]["kept asdf"] == 1


# --- its references ----------------------------------------------------------------------------------

def test_a_reference_is_planned_only_after_its_delivered_twin_and_from_the_same_frames(route, lanes):  # noqa: F811
    for n in (1, 2):
        route.arrive(n)
    lanes.copy(1, 2)
    lanes.one_pass()
    lanes.take_in(1, 2, injected=True)                                    # frames enough to choose from, and no twin yet
    did = lanes.one_pass()
    assert lanes.jobs("reference", True) == lanes.jobs("reference", False) == [] and did["injected"]["references"]["official"] == 0
    assert "once the label's delivered side has its own" in lanes.states(True)[1][1]

    lanes.take_in(1, 2, injected=False)
    lanes.one_pass()
    ((twin, *_),) = lanes.jobs("reference", False)                        # in work, not official
    lanes.one_pass()
    assert lanes.jobs("reference", True) == []

    route.arrive(3)                                                       # a later frame of the field, in before the injected one is planned
    lanes.copy(3)
    lanes.one_pass()
    lanes.take_in(3, injected=True)
    assert lanes.build(injected=False) == twin
    lanes.one_pass()
    ((job, _, scope),) = lanes.jobs("reference", True)
    assert lanes.frames(job) == lanes.frames(twin) == {(exposure(n), stuck.SCA) for n in (1, 2)}
    assert scope["fid"] == FID and lanes.states(True)[3][0] == "waiting"
    lanes.build(injected=True)
    did = lanes.one_pass()["injected"]
    assert did["submitted"]["difference"] == 3 and did["submitted"]["reference"] == 0 and len(lanes.jobs("reference", True)) == 1


def exposure(n: int) -> str:
    """The producer's name of the exposure of ``stem(n)``."""
    return stem(n).rsplit("_", 2)[0]


def test_a_reference_waits_for_every_frame_of_its_twin(route, lanes):  # noqa: F811
    for n in (1, 2):
        route.arrive(n)
    lanes.copy(1)
    lanes.one_pass()
    lanes.take_in(1, 2, injected=False)
    lanes.take_in(1, injected=True)
    lanes.one_pass()
    lanes.build(injected=False)
    did = lanes.one_pass()["injected"]
    assert lanes.jobs("reference", True) == [] and did["references"]["held"] == 1
    assert lanes.states(True)[1][0] == "waiting" and exposure(2) in lanes.states(True)[1][1]
    lanes.copy(2)
    lanes.one_pass()
    lanes.take_in(2, injected=True)
    assert lanes.one_pass()["injected"]["submitted"]["reference"] == 1


# --- its states, its failures and what they leave alone -----------------------------------------------

def test_each_images_state_is_recorded_as_a_delivered_images_is_and_told_apart(route, lanes):  # noqa: F811
    for n in (1, 2):
        route.arrive(n)
    lanes.copy(1, 2)
    lanes.one_pass()
    lanes.take_in(1, injected=True)
    lanes.duty.end(lanes.jobs("intake", True)[1][0], "ToolFailed: a test")
    ((expid,),) = lanes.sql("SELECT expid FROM l2files")
    packet = create_job(lanes.duty.world.conn, lanes.run(True), "packet", {"expid": expid, "sca": stuck.SCA, "fid": FID})
    ended = datetime.datetime(2026, 12, 21, 5, tzinfo=datetime.timezone.utc)
    lanes.sql("UPDATE jobs SET state = 'published', published_attempt = 1, ended = %s WHERE id = %s", (ended, packet))
    did = lanes.one_pass()
    states = lanes.states(True)
    assert states[1] == ("finished", None) and states[2][0] == "failed" and "ToolFailed: a test" in states[2][1]
    assert lanes.sql("SELECT injected_finished_at FROM admissions WHERE file_set = %s", (stem(1),)) == [(ended,)]
    assert did["injected"]["states"]["finished"] == did["injected"]["states"]["failed"] == did["injected"]["not_retried"] == 1
    assert did["states"]["working"] == 2 and did["failing"] == {} and {s for s, _ in lanes.states(False).values()} == {"working"}
    json.dumps(did, default=str)


def test_a_failed_job_is_tried_again_once_for_a_passing_cause_and_not_for_another(route, lanes):  # noqa: F811
    for n in (1, 2):
        route.arrive(n)
    lanes.copy(1, 2)
    lanes.one_pass()
    broken, tool = (job for job, *_ in lanes.jobs("intake", True))
    lanes.duty.end(broken, BROKEN)
    lanes.duty.end(tool, "ToolFailed: a test")
    did = lanes.one_pass()
    assert [r["job"] for r in did["injected"]["retried"]] == [broken] and did["retried"] == []
    lanes.duty.end(broken, BROKEN)
    did = lanes.one_pass()["injected"]
    assert did["retried"] == [] and did["not_retried"] == 2


@pytest.mark.parametrize("wrong", ["a job failed", "a job is slow", "Batch refuses its retry", "its imports fail", "its run is stopped"])
def test_what_goes_wrong_on_the_injected_side_changes_nothing_of_the_delivered_side(route, lanes, monkeypatch, wrong):  # noqa: F811
    route.arrive(1)
    lanes.copy(1)
    lanes.one_pass()
    lanes.take_in(1, injected=False)
    lanes.one_pass()
    ((job, *_),) = lanes.jobs("intake", True)
    refuse = wrong == "Batch refuses its retry"
    if refuse or wrong == "a job failed":
        lanes.duty.end(job, BROKEN if refuse else "ToolFailed: a test")
    if wrong == "its run is stopped":
        lanes.sql("UPDATE runs SET stopped = now(), stopped_by = 'ben', stopped_why = 'a test' WHERE id = %s", (lanes.run(True),))
    setup, launch = route.planner.setup, route.planner._launch

    def failing_setup(version, *more):
        if version.get("side"):
            raise RuntimeError("the catalogs import failed")
        return setup(version, *more)

    def failing_launch(conn, version, *more, **how):
        if version.get("side"):
            raise RuntimeError("Batch says no")
        return launch(conn, version, *more, **how)
    if wrong == "its imports fail":
        monkeypatch.setattr(route.planner, "setup", failing_setup)
    if refuse:
        monkeypatch.setattr(route.planner, "_launch", failing_launch)
    lanes.build(injected=False)
    did = lanes.one_pass()
    injected = did["injected"]
    assert did["submitted"]["difference"] == 1 and did["retried"] == [] and "refused" not in did
    assert did["backlog"] == 1 and did["failing"] == {} and did["not_retried"] == 0 and lanes.states(False)[1][0] == "working"
    assert did["sends"]["topic"]
    said = {"a job failed": lambda: injected["not_retried"] == 1, "a job is slow": lambda: injected["states"]["working"] == 1,
            "Batch refuses its retry": lambda: "Batch says no" in injected["refused"][0]["refusal"],
            "its imports fail": lambda: injected == {"error": "RuntimeError: the catalogs import failed"},
            "its run is stopped": lambda: list(injected) == ["stopped"]}
    assert said[wrong]()


def test_a_dry_pass_says_what_the_injected_side_would_submit_and_changes_nothing(route, lanes):  # noqa: F811
    route.arrive(1)
    lanes.one_pass()
    lanes.copy(1)
    did = lanes.one_pass(dry=True)["injected"]
    assert did["admitted"] == intakes(did) == 1
    assert lanes.jobs("intake", True) == [] and lanes.states(True)[1] == (None, None)
