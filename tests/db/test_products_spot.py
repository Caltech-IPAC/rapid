"""The products duty's bulk work on Spot, on the real record.

The duty, its database and its Batch are :mod:`tests.db.test_products_stuck`'s. The duty's own ``[batch.spot]`` has
a backlog of two; each test is of the current label's lane and of a candidate's.
"""

from __future__ import annotations

import pytest

from rapidpipe.foundation import loop
from rapidpipe.vpo import products
from tests.db.test_products_stuck import BOUNDS, SETTINGS, duty, stem  # noqa: F401 (duty: a fixture)

SPOT, PROMPT = "test-queue-bulk", "test-queue-prompt"
RECLAIMED = "Host EC2 (instance i-0) terminated."


def name_spot(monkeypatch, table: dict | None) -> None:
    """Give the duty's settings the ``[batch.spot]`` ``table``, or none."""
    shipped = products.load_settings()
    monkeypatch.setattr(products, "load_settings", lambda name=None: {**shipped, "batch": {"spot": table} if table else {}})


class Lane:
    """One lane of the duty: its arrivals, its figures and its intakes."""

    def __init__(self, duty, candidate: bool):  # noqa: F811
        self.duty, self.candidate, self.run = duty, candidate, duty.run_id
        if candidate:
            self.run = duty.world.run("a candidate", SETTINGS)
            duty.record.make_candidate({**duty.record.current(), "label": "v2", "why": "test", "run": self.run}, "test")

    def arrive(self, *numbers: int) -> None:
        self.duty.arrive(*numbers)
        if self.candidate:
            self.duty.sql("UPDATE arrivals SET mark = 'hold', approved_for = '{v2}'")

    def one_pass(self, room: int = 50) -> dict:
        did = self.duty.one_pass(bounds={**BOUNDS, "max_outstanding": room,
                                         "candidate": {**BOUNDS["candidate"], "max_outstanding": room}})
        return did["candidate"] if self.candidate else did

    def queues(self) -> list[list[str]]:
        """Of each intake, in order, the queue of each of its submissions."""
        return [[b["jobQueue"].rsplit("/", 1)[-1] for b in self.duty.batch.of(job)]
                for (job,) in self.duty.sql("SELECT id FROM jobs WHERE run = %s AND stage = 'intake' ORDER BY id", (self.run,))]

    def first(self) -> int:
        ((job,),) = self.duty.sql("SELECT min(id) FROM jobs WHERE run = %s AND stage = 'intake'", (self.run,))
        return job

    def reclaim(self, job: int) -> None:
        self.duty.batch.of(job)[-1].update(status="FAILED", statusReason=RECLAIMED)


@pytest.fixture(params=[False, True], ids=["the current label", "a candidate"])
def lane(duty, request, monkeypatch):  # noqa: F811
    name_spot(monkeypatch, {"queue": "{env}-queue-bulk", "backlog": 2})
    return Lane(duty, request.param)


def test_more_than_the_backlog_of_a_stage_goes_to_spot_and_its_last_jobs_or_a_few_to_the_prompt_queue(lane):
    lane.arrive(1, 2, 3, 4)
    assert lane.one_pass()["spot"]["submitted"] == 2
    assert lane.queues() == [[SPOT], [SPOT], [PROMPT], [PROMPT]]
    lane.arrive(5, 6)
    assert lane.one_pass()["spot"]["submitted"] == 0 and lane.queues()[4:] == [[PROMPT], [PROMPT]]


def test_a_lane_far_behind_with_little_room_is_still_worked_on_spot(lane):
    lane.arrive(1, 2, 3, 4)
    lane.one_pass(room=1)
    assert lane.queues() == [[SPOT]]


def test_a_reclaimed_job_is_rerun_once_on_the_prompt_queue_and_its_second_failure_is_the_images(lane):
    lane.arrive(1, 2, 3)
    lane.one_pass()
    job = lane.first()
    lane.reclaim(job)
    did = lane.one_pass()
    assert did["retried"] == [{"job": job, "stage": "intake", "cause": f"Batch FAILED: {RECLAIMED}", "tries": 0}]
    assert lane.queues()[0] == [SPOT, PROMPT] and did["states"]["working"] == 3 and did["submitted"]["reference"] == 0
    assert did["spot"] == {"submitted": 0, "reclaims": 1, "run": {"submissions": {SPOT: 1, PROMPT: 3}, "reclaims": 1,
                                                                 "lost_job_hours": 0.0}}
    lane.reclaim(job)
    did = lane.one_pass()
    assert did["retried"] == [] and lane.queues()[0] == [SPOT, PROMPT] and did["spot"]["reclaims"] == 0
    assert did["states"]["failed"] == did["not_retried"] == 1


def test_a_rerun_batch_refuses_is_named_and_the_pass_goes_on(lane, monkeypatch):
    lane.arrive(1, 2, 3, 4)
    lane.one_pass()
    first = lane.first()
    for job in (first, first + 1):                      # the two on Spot
        lane.reclaim(job)
    lane.arrive(5)
    taken = lane.duty.batch.submit_job

    def refuse_again(**request):
        if request["jobName"].endswith(loop.RERUN_SUFFIX):
            raise RuntimeError("Batch: no")
        return taken(**request)
    with monkeypatch.context() as patched:
        patched.setattr(lane.duty.batch, "submit_job", refuse_again)
        did = lane.one_pass()
    assert [r["job"] for r in did["refused"]] == [first] and did["retried"] == [] and did["submitted"]["intake"] == 1
    assert [r["job"] for r in lane.one_pass()["retried"]] == [first + 1]        # its try was not spent


def test_without_a_spot_queue_the_duty_submits_every_job_to_the_prompt_queue(lane, monkeypatch):
    name_spot(monkeypatch, None)
    lane.arrive(1, 2, 3, 4)
    assert "spot" not in lane.one_pass() and lane.queues() == [[PROMPT]] * 4


def test_a_runs_own_spot_table_stands_before_the_dutys(duty, monkeypatch):  # noqa: F811
    name_spot(monkeypatch, {"queue": "{env}-queue-bulk", "backlog": 2})
    duty.sql("UPDATE runs SET settings = jsonb_set(settings, '{batch}', '{\"spot\": {\"queue\": \"own\", \"backlog\": 0}}')"
             " WHERE id = %s", (duty.run_id,))
    lane = Lane(duty, False)
    lane.arrive(1)
    lane.one_pass()
    assert lane.queues() == [["own"]]
