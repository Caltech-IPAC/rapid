"""The products duty's pass making several submissions at a time, on the real record.

The duty, its database and its Batch are :mod:`tests.db.test_products_stuck`'s; the run's settings name
four at a time, and Batch answers only once four submissions wait on it, each holding its run's share
lock on a connection of its own.
"""

from __future__ import annotations

import threading

import pytest

from tests.db.test_products_stuck import SETTINGS, duty, submitted  # noqa: F401 (duty: a fixture)

AT_ONCE = {**SETTINGS, "batch": {**SETTINGS.get("batch", {}), "submissions_at_once": 4}}


@pytest.fixture()
def four(duty, monkeypatch):  # noqa: F811
    """The duty with a candidate whose run makes four submissions at a time; ``refused`` names the intakes Batch refuses."""
    version = duty.record.current()
    run = duty.world.run("four at a time", AT_ONCE)
    duty.record.make_candidate({**version, "label": "v2", "why": "test", "run": run}, "test")
    duty.four, duty.refused = run, 0
    taken, together, one = duty.batch.submit_job, threading.Barrier(4, timeout=20), threading.Lock()

    def submit_job(**request):
        together.wait()
        with one:
            if duty.refused:
                duty.refused -= 1
                raise RuntimeError("Batch: no")
            return taken(**request)
    monkeypatch.setattr(duty.batch, "submit_job", submit_job)
    return duty


def _approve(duty, *numbers: int) -> None:  # noqa: F811
    duty.arrive(*numbers)
    duty.sql("UPDATE arrivals SET mark = 'hold', approved_for = '{v2}' WHERE rule = 'process'")


def _intakes(duty) -> list[tuple]:  # noqa: F811
    return duty.sql("SELECT id, state, refusal, batch_job_id FROM jobs WHERE run = %s AND stage = 'intake' ORDER BY id", (duty.four,))


def test_eight_intakes_go_four_at_a_time_and_each_row_names_its_own_batch_job(four):
    _approve(four, *range(1, 9))
    did = four.one_pass()["candidate"]
    rows = _intakes(four)
    assert submitted(did) == did["submitted"]["intake"] == did["outstanding"] == len(rows) == 8
    assert all([b["jobId"] for b in four.batch.of(job)] == [batch_id] for job, _, _, batch_id in rows)


def test_a_submission_batch_refuses_fails_its_own_job_and_the_others_are_submitted(four):
    _approve(four, *range(1, 9))
    four.refused = 1
    with pytest.raises(RuntimeError, match="Batch: no"):
        four.one_pass()
    rows = _intakes(four)
    assert sorted(state for _, state, _, _ in rows) == ["failed"] + ["launched"] * 7
    assert [(refusal, batch_id) for _, state, refusal, batch_id in rows if state == "failed"] == [("RuntimeError: Batch: no", None)]
    did = four.one_pass()["candidate"]                      # the next pass: the seven are in work, the failed one is held
    assert submitted(did) == 0 and did["outstanding"] == 7 and len(_intakes(four)) == 8
