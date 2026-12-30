"""A failed job tried again by the products duty or by ``vpo retry``, on the real record.

The duty, its database and its Batch are :mod:`tests.db.test_products_stuck`'s: real passes, the real
planner and snapshot, the real row and its record of submissions; Batch alone is played by the test.
"""

from __future__ import annotations

import pytest

from rapidpipe.vpo import products
from rapidpipe.vpo.store import Store
from rapidpipe.foundation import loop
from tests.db.test_products_stuck import BOUNDS, SETTINGS, Pipeline, duty, stem  # noqa: F401 (duty: a fixture)
from tests.db.test_products_stuck import submitted as stuck_submitted

BROKEN = "ResponseStreamingError: An error occurred while reading from response stream: Connection broken"
OTHER = "ToolFailed: bkgest exited with code 35"


def fail(duty, refusal: str = BROKEN) -> int:  # noqa: F811
    """An arrival whose intake ran once and failed; the job."""
    duty.arrive(1)
    duty.one_pass()
    ((job, *_),) = duty.jobs("intake")
    duty.end(job, refusal)
    duty.age(job)
    return job


def by_hand(duty, *jobs: int, dry: bool = False) -> dict:  # noqa: F811
    planner = Pipeline(duty.connect, Store("/nonexistent"), "test", batch=duty.batch)
    return products.retry_run(duty.record, planner, BOUNDS, duty.run_id, list(jobs) or None, dry)


def retried(did: dict) -> list[int]:
    return [j["job"] for j in did["retried"]]


def cause_kept(duty, job: int) -> bool:  # noqa: F811
    ((entries,),) = duty.sql("SELECT attempts FROM jobs WHERE id = %s", (job,))
    return any(e.get("refusal") == BROKEN and e.get("retried") for e in entries.values())


def refuse(**request):
    raise RuntimeError("Batch: no")


@pytest.mark.parametrize("who", ["the duty", "a person"])
def test_a_passing_failure_is_submitted_once_more_and_never_again_whoever_asked(duty, who):  # noqa: F811
    job = fail(duty)
    did = duty.one_pass() if who == "the duty" else by_hand(duty)
    assert did["retried"] == [{"job": job, "stage": "intake", "cause": BROKEN, "tries": 0}]
    assert len(duty.batch.of(job)) == 2 and cause_kept(duty, job)

    did = duty.one_pass()                              # in flight: working, and not submitted twice
    assert retried(did) == [] and did["states"]["working"] == 1 and did["outstanding"] == 1
    assert retried(by_hand(duty)) == [] and len(duty.batch.of(job)) == 2

    duty.end(job, BROKEN)
    did = duty.one_pass()
    assert retried(did) == [] and retried(by_hand(duty)) == [] and len(duty.batch.of(job)) == 2
    assert did["not_retried"] == 1 and did["backlog"] == 0
    assert len(duty.jobs("intake")) == 1

    assert retried(by_hand(duty, job)) == [job]        # past the bound only by naming the job


def test_a_hold_over_an_admitted_arrival_leaves_its_admission_and_its_retry(duty):  # noqa: F811
    job = fail(duty)
    duty.sql("UPDATE arrivals SET mark = 'hold' WHERE file_set = %s", (stem(1),))     # as a hold entry's next marking does
    did = duty.one_pass()
    assert retried(did) == [job] and len(duty.batch.of(job)) == 2
    assert duty.states()[stem(1)][0] == "working" and did["admitted"] == 0
    duty.take_in(job)
    assert duty.one_pass()["submitted"]["reference"] == 1          # and it goes on to its products at the label
    duty.arrive(2)
    duty.sql("UPDATE arrivals SET mark = 'hold' WHERE file_set = %s", (stem(2),))
    assert duty.one_pass()["admitted"] == 0 and stem(2) not in duty.states()   # a hold still stops an admission


def test_a_retried_job_that_works_carries_its_image_on(duty):  # noqa: F811
    job = fail(duty)
    duty.one_pass()
    duty.take_in(job)
    did = duty.one_pass()
    assert did["submitted"]["reference"] == 1 and did["states"]["failed"] == 0


def test_a_retry_batch_refuses_counts_as_the_one(duty, monkeypatch):  # noqa: F811
    job = fail(duty)
    with monkeypatch.context() as patched:
        patched.setattr(duty.batch, "submit_job", refuse)
        with pytest.raises(RuntimeError):
            by_hand(duty)
    ((_, state, refusal, _),) = duty.jobs("intake")
    assert state == "failed" and "Batch: no" in refusal and cause_kept(duty, job)
    did = duty.one_pass()
    assert retried(did) == [] and "recovered" not in did and did["not_retried"] == 1
    assert retried(by_hand(duty, job)) == [job]


def test_a_resubmission_batch_refuses_is_named_by_the_pass_which_works_its_later_lanes_and_is_not_made_again(duty, monkeypatch):  # noqa: F811
    job = fail(duty)
    version = duty.record.current()
    duty.record.make_candidate({**version, "label": "v2", "why": "test", "run": duty.world.run("a candidate", SETTINGS)}, "test")
    duty.arrive(2)
    duty.sql("UPDATE arrivals SET mark = 'hold', approved_for = '{v2}' WHERE file_set = %s", (stem(2),))
    taken = duty.batch.submit_job

    def refuse_again(**request):                        # Batch takes a first submission and refuses a second
        if request["jobName"].endswith(loop.RERUN_SUFFIX):
            raise RuntimeError("Batch: no")
        return taken(**request)
    with monkeypatch.context() as patched:
        patched.setattr(duty.batch, "submit_job", refuse_again)
        did = duty.one_pass()
    assert retried(did) == [] and did["refused"] == [{"job": job, "stage": "intake", "refusal": "RuntimeError: Batch: no"}]
    assert did["outstanding"] == 0 and did["not_retried"] == 1 and did["backlog"] == 0
    assert duty.states()[stem(1)] == ("failed", f"intake job {job}: RuntimeError: Batch: no")
    assert did["candidate"]["admitted"] == 1 and did["candidate"]["submitted"]["intake"] == 1     # the lane after it
    assert len(duty.batch.of(job)) == 1 and cause_kept(duty, job)

    did = duty.one_pass()                               # nothing changed: the refused job has had its other try
    assert retried(did) == [] and "refused" not in did and "recovered" not in did and did["not_retried"] == 1
    assert stuck_submitted(did) == stuck_submitted(did["candidate"]) == 0 and len(duty.batch.of(job)) == 1
    assert retried(by_hand(duty, job)) == [job] and len(duty.batch.of(job)) == 2       # a person can still submit it


def test_after_one_refused_resubmission_a_pass_resubmits_nothing_more_the_rest_keep_their_try_and_every_lane_is_worked(
        duty, monkeypatch):  # noqa: F811
    duty.arrive(1, 2)
    duty.one_pass()
    first, second = (job for job, *_ in duty.jobs("intake"))
    for job in (first, second):
        duty.end(job, BROKEN)
        duty.age(job)
    version = duty.record.current()
    duty.record.make_candidate({**version, "label": "v2", "why": "test", "run": duty.world.run("a candidate", SETTINGS)}, "test")
    duty.arrive(3)
    duty.sql("UPDATE arrivals SET mark = 'hold', approved_for = '{v2}' WHERE file_set = %s", (stem(3),))
    duty.arrive(4)
    taken, asked = duty.batch.submit_job, []

    def refuse_again(**request):                        # Batch takes a first submission and refuses a second
        if request["jobName"].endswith(loop.RERUN_SUFFIX):
            asked.append(request["jobName"])
            raise RuntimeError("Batch: no")
        return taken(**request)
    with monkeypatch.context() as patched:
        patched.setattr(duty.batch, "submit_job", refuse_again)
        did = duty.one_pass()
    assert len(asked) == 1 and [r["job"] for r in did["refused"]] == [first] and retried(did) == []
    assert did["not_retried"] == 1 and did["backlog"] == 2                  # the second is still owed, with the new arrival
    assert did["admitted"] == 1 and did["submitted"]["intake"] == 1         # the lane's other work
    assert did["candidate"]["admitted"] == 1 and did["candidate"]["submitted"]["intake"] == 1     # and the lane after it
    assert retried(duty.one_pass()) == [second] and len(duty.batch.of(second)) == 2               # its try was not spent


@pytest.mark.parametrize("told", [True, False], ids=["Batch's record says whose it is", "it does not"])
def test_a_retry_whose_pass_died_after_batch_took_it_counts_as_the_one_and_is_never_doubled(duty, told):  # noqa: F811
    job = fail(duty)
    assert duty.one_pass(kill="after") is None
    assert retried(duty.one_pass()) == []              # too new for Batch to be sure to list
    duty.age(job)
    second = duty.batch.of(job)[-1]
    if not told:
        second["container"]["environment"] = []
    did = duty.one_pass()
    assert did["recovered"] == {"found" if told else "unknown": [job]} and len(duty.batch.of(job)) == 2
    assert did["states"]["working" if told else "failed"] == 1
    duty.end(job, BROKEN)
    assert retried(duty.one_pass()) == [] and len(duty.batch.of(job)) == 2


def test_a_retry_whose_pass_died_before_batch_was_asked_leaves_the_work_to_be_planned_again(duty):  # noqa: F811
    job = fail(duty)
    assert duty.one_pass(kill="before") is None
    duty.age(job)
    did = duty.one_pass()
    assert did["recovered"] == {"never_submitted": [job]} and did["submitted"]["intake"] == 1
    assert len(duty.batch.of(job)) == 1


def test_a_container_that_died_unrecorded_is_tried_again_once(duty):  # noqa: F811
    duty.arrive(1)
    duty.one_pass()
    ((job, *_),) = duty.jobs("intake")
    for tries in (1, 0):
        duty.batch.of(job)[-1].update(status="FAILED", statusReason="Host EC2 (instance i-0) terminated.")
        assert len(retried(duty.one_pass())) == tries
    assert len(duty.batch.of(job)) == 2


def test_any_other_failure_is_not_tried_again_unless_a_person_names_it(duty):  # noqa: F811
    job = fail(duty, OTHER)
    did = duty.one_pass()
    assert retried(did) == [] and did["not_retried"] == 1 and did["backlog"] == 0
    assert by_hand(duty)["left"] == {"its cause is not a passing one": 1}
    assert retried(by_hand(duty, job)) == [job]


def test_an_image_now_held_is_not_tried_again_even_by_name(duty):  # noqa: F811
    job = fail(duty)
    duty.sql("UPDATE arrivals SET mark = 'hold' WHERE file_set = %s", (stem(1),))
    assert retried(duty.one_pass()) == [] and retried(by_hand(duty, job)) == []


def test_a_stopped_run_is_left_alone(duty):  # noqa: F811
    job = fail(duty)
    duty.sql("UPDATE runs SET stopped = now(), stopped_by = 'test', stopped_why = 'test' WHERE id = %s", (duty.run_id,))
    assert retried(duty.one_pass()) == [] and by_hand(duty, job)["left"] == [{"job": job, "why": "its run is stopped"}]
    assert len(duty.batch.of(job)) == 1


def test_a_failure_batch_is_still_repeating_is_not_submitted_and_stays_in_the_backlog(duty):  # noqa: F811
    job = fail(duty)
    duty.batch.of(job)[0]["status"] = "RUNNABLE"
    did = duty.one_pass()
    assert retried(did) == [] and did["backlog"] == 1 and did["not_retried"] == 0
    assert by_hand(duty, job)["left"] == [{"job": job, "why": "Batch has not ended it"}]


def test_retries_and_new_work_together_stay_under_the_ceiling_and_a_retry_owed_stays_in_the_backlog(duty):  # noqa: F811
    job = fail(duty)
    duty.arrive(2)
    did = duty.one_pass(bounds={**BOUNDS, "max_outstanding": 1})
    assert did["submitted"]["intake"] == 1 and retried(did) == [] and did["outstanding"] == 1
    assert did["backlog"] == 2 and did["not_retried"] == 0
    did = duty.one_pass(bounds={**BOUNDS, "max_outstanding": 2})
    assert retried(did) == [job] and did["outstanding"] == 2


def test_the_dry_form_names_each_job_its_cause_and_its_tries_and_changes_nothing(duty):  # noqa: F811
    job = fail(duty)
    before = duty.sql("SELECT state, batch_job_id, refusal, attempts, launched FROM jobs WHERE id = %s", (job,))
    did = by_hand(duty, dry=True)
    assert did["retried"] == [{"job": job, "stage": "intake", "cause": BROKEN, "tries": 0}]
    assert duty.sql("SELECT state, batch_job_id, refusal, attempts, launched FROM jobs WHERE id = %s", (job,)) == before
    assert len(duty.batch.jobs) == 1


def test_a_run_the_duty_does_not_work_or_a_job_of_another_run_is_refused(duty):  # noqa: F811
    job = fail(duty)
    planner = Pipeline(duty.connect, Store("/nonexistent"), "test", batch=duty.batch)
    with pytest.raises(ValueError, match="not one the products duty works"):
        products.retry_run(duty.record, planner, BOUNDS, duty.run_id + 1, None, False)
    with pytest.raises(ValueError, match="not jobs of run"):
        by_hand(duty, job, job + 1000)
    assert len(duty.batch.jobs) == 1
