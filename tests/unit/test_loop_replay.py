"""The planner's replay, ``[reference.generations] replay_step_days``, pass after pass on a synthetic field.

Contracts (``rapidpipe.foundation.loop``, "The replay"): references, differences and packets are planned from
the rows taken before the clock, at the clock; it stands at the end of a step of the run's own grid and moves
to the end of the next step that holds a row once nothing is planned there, no job of the run is in work and
no file is still to be taken in, passing a step with no row in the same pass; a failed job does not hold it;
before the intakes are all in the first step is not fixed; it never passes the time now, where it stays and
the plan is that of the run without the setting; a run continued starts from the clock its jobs carry; the
counts say where it stands and how many rows lie after it. A label's injected side keeps a clock of its own on
its delivered side's steps: it makes what that side made, each job at the clock that side made it at and in that
order, history step by step included; its clock never passes the delivered side's; nothing of a step is planned
while a job of an earlier step of its own is in work; a pass that follows a delivered side that replays nothing
keeps none.
"""

from __future__ import annotations

import contextlib

import pytest

from rapidpipe.foundation import generations as g
from rapidpipe.foundation import loop
from tests.unit.test_loop import CENTRE, SEL, sky_row, stages
from tests.unit.test_loop_generations import DOUBLING, Field, built, differences, key, stem


def replaying(step: float) -> dict:
    reference = DOUBLING["reference"]
    return {**DOUBLING, "reference": {**reference, "generations": {"rule": "doubling", "replay_step_days": step}}}


class Replay(Field):
    """The field of :class:`Field` in a run that replays it."""

    def __init__(self, days, step: float = 1.0):
        super().__init__(days=days)
        self.snap.settings = replaying(step)

    def clocks(self) -> list[tuple[float, list[tuple]]]:
        """Every pass to the last, each with its clock and what it planned, all of it published at once."""
        made = []
        while True:
            subs, counts = self.step()
            made.append((counts["replay"]["clock"], [(s["stage"], s["scope"].get("purpose"), s["scope"].get("generation"),
                                                      s["scope"].get("expid", 0) // 100) for s in subs]))
            if not subs:
                return made
            assert len(made) < 40


SEARCH, HISTORY = g.SEARCH, g.HISTORY


def test_three_passes_on_three_days_are_worked_in_the_order_they_were_taken():
    made = Replay((0.0, 1.0, 2.0)).clocks()
    assert made == [
        (1.0, [("reference", None, 1, 0)]),
        (1.0, [("difference", HISTORY, 1, 1)]),
        (2.0, [("difference", SEARCH, 1, 2)]),
        (2.0, [("packet", None, None, 2)]),
        (2.0, [("reference", None, 2, 0)]),
        (2.0, [("difference", HISTORY, 2, 1), ("difference", HISTORY, 2, 2)]),
        (3.0, [("difference", SEARCH, 2, 3)]),
        (3.0, [("packet", None, None, 3)]),
        (100.0, [])]


def test_every_job_planned_behind_the_present_carries_the_clock_it_was_planned_at():
    field = Replay((0.0, 1.0, 2.0))
    while subs := field.plan()[0]:
        clock = field.plan()[1]["replay"]["clock"]
        assert {s["scope"]["clock"] for s in subs} == {clock}
        for sub in subs:
            field.publish(sub)


@pytest.mark.parametrize("stage", ["difference", "packet"])
def test_a_generation_waits_for_the_steps_searches_and_packets_in_work_and_not_for_failed_ones(stage):
    field = Replay((0.0, 1.0, 2.0))
    while not (subs := stages(field.plan()[0], stage)) or subs[0]["scope"].get("purpose") == HISTORY:
        field.step()
    job = field.publish(subs[0], state="running")
    assert field.plan()[0] == []
    next(j for j in field.snap.jobs if j["id"] == job)["state"] = "failed"
    subs, counts = field.plan()
    assert built(subs) == [2] and counts["replay"]["clock"] == 2.0


def test_two_passes_an_hour_apart_fall_in_one_step():
    made = Replay((0.0, 3.0, 3.0 + 1 / 24)).clocks()
    searches = [(clock, [expid for stage, purpose, _, expid in subs if purpose == SEARCH]) for clock, subs in made]
    assert [s for s in searches if s[1]] == [(4.0, [2, 3])]


def test_a_step_with_no_frame_is_passed_in_the_pass_that_ends_the_step_before_it():
    clocks = [clock for clock, _ in Replay((0.0, 5.5)).clocks()]
    assert sorted(set(clocks)) == [1.0, 6.0, 100.0]


def test_steps_are_spans_from_the_earliest_frame_that_hold_their_start_and_not_their_end():
    assert [g.step_end(0.25, 1.0, t) for t in (0.25, 1.2, 1.25, 3.0)] == [1.25, 1.25, 2.25, 3.25]
    for first, step, n in ((61380.1, 0.1, 7), (61380.3, 0.7, 1001), (61402.123456, 1.0, 49)):
        edge = first + n * step
        assert edge < g.step_end(first, step, edge) <= edge + step * 1.001


@pytest.mark.parametrize("state", ["launched", "running"])
def test_the_clock_waits_for_a_job_in_work_and_not_for_a_failed_one(state):
    field = Replay((0.0, 1.0, 2.0))
    field.step()
    ((history,), _) = field.plan()
    job = field.publish(history, state=state)
    subs, counts = field.plan()
    assert subs == [] and counts["replay"] == {"clock": 1.0, "present": False, "rows_after": 2}
    next(j for j in field.snap.jobs if j["id"] == job)["state"] = "failed"
    subs, counts = field.plan()
    assert counts["replay"]["clock"] == 2.0 and [s["scope"]["expid"] for s in differences(subs, SEARCH)] == [200]


def test_the_clock_waits_for_work_the_passs_limits_put_off():
    field = Replay((0.0, 1.0, 2.0))
    field.step()
    subs, counts = field.plan(max_submissions=0)
    assert subs == [] and counts["deferred"] == 1 and counts["replay"]["clock"] == 1.0
    field.snap.settings = {**field.snap.settings, "batch": {"max_differences_in_flight": 1}}
    field.snap.jobs.append({"id": 1, "stage": "difference", "state": "running", "refusal": None,
                            "scope": {"expid": 999, "sca": 8, "fid": 8}})
    subs, counts = field.plan()
    assert subs == [] and counts["deferred_differences"] == 1 and counts["replay"]["clock"] == 1.0


def test_a_run_whose_earliest_image_finishes_its_intake_last_begins_at_that_images_step():
    field = Replay(())
    field.take_in(2, 3.2)
    field.take_in(3, 4.2)
    first = stem(1)
    listed = [*sorted(field.snap.published_stems), first]
    ids = {loop.stem_ids(first)["name"]: 100}
    (intake,), counts = loop.plan(field.snap, listed, SEL, ids=ids)
    assert intake["stage"] == "intake" and counts["replay"] == {"clock": None, "present": False, "rows_after": 2}
    field.snap.jobs.append({"id": 1, "stage": "intake", "state": "running", "scope": intake["scope"], "refusal": None})
    subs, counts = loop.plan(field.snap, listed, SEL, ids=ids)
    assert subs == [] and counts["replay"]["clock"] is None
    field.snap.jobs[0]["state"] = "published"
    field.take_in(1, 0.5)
    subs, counts = loop.plan(field.snap, listed, SEL)
    assert counts["replay"] == {"clock": 1.5, "present": False, "rows_after": 2} and built(subs) == [1]


def test_the_clock_does_not_move_while_a_file_is_still_to_be_taken_in_and_its_steps_work_goes_on():
    field = Replay((0.0, 1.0, 2.0))
    while field.plan()[1]["replay"]["clock"] < 2.0:
        field.step()
    for sub in differences(field.plan()[0], SEARCH):
        field.publish(sub)
    late = stem(7)
    listed = [*sorted(field.snap.published_stems), late]
    ids = {loop.stem_ids(late)["name"]: 700}
    for _ in range(3):
        subs, counts = loop.plan(field.snap, listed, SEL, ids=ids)
        assert counts["replay"]["clock"] == 2.0 and not differences(subs, SEARCH) and built(subs) == []
        for sub in stages(subs, "packet"):
            field.publish(sub)
    assert key(2) in field.snap.packets
    # One whose PSF's job failed is never taken in, and holds neither the references nor the clock.
    field.snap.psfs.clear()
    field.snap.jobs.append({"id": 1, "stage": "psf", "state": "failed", "refusal": "x",
                            "scope": {"dataset": "r00342", "file": late}})
    assert built(loop.plan(field.snap, listed, SEL, ids=ids)[0]) == [2]


def test_at_the_time_now_the_plan_is_that_of_the_same_run_without_the_setting():
    days = (0.0, 1.0, 2.0)
    field, plain = Replay(days, step=1000.0), Field(days=days)
    for _ in range(8):                          # the first step has not ended: the clock is the time now at once
        (subs, counts), (wanted, without) = field.step(), plain.step()
        replay = counts.pop("replay")
        assert (subs, counts) == (wanted, without) and replay == {"clock": 100.0, "present": True, "rows_after": 0}


def test_a_run_that_has_worked_at_the_time_now_stays_there_whatever_is_taken_in_later():
    field, plain = Replay((0.0, 99.5)), Field(days=(0.0, 99.5))
    assert field.clocks()[-1] == (100.0, [])
    plain.drain()
    for f in (field, plain):
        f.take_in(3, 50.0)
        f.take_in(4, 60.0)
        f.snap.jobs.append({"id": 1, "stage": "intake", "state": "running", "refusal": None,
                            "scope": {"dataset": "r00342", "file": stem(5), "expid": 500}})
    (subs, counts), (wanted, _) = field.plan(), plain.plan()
    assert counts["replay"]["present"] and subs and [s["scope"] for s in subs] == [s["scope"] for s in wanted]


def test_a_run_continued_resumes_at_the_step_its_jobs_carry():
    field = Replay((0.0, 1.0, 2.0))
    while field.plan()[1]["replay"]["clock"] < 3.0:
        field.step()
    (search,) = field.step()[0]
    assert search["scope"]["clock"] == 3.0
    assert g.recorded_clock(j["scope"] for j in field.snap.jobs) == 3.0
    subs, counts = field.plan()
    assert counts["replay"]["clock"] == 3.0 and [s["stage"] for s in subs] == ["packet"]


def test_a_job_made_by_hand_says_nothing_of_the_clock():
    assert g.recorded_clock([]) is None
    assert g.recorded_clock([{"expid": 1, "sca": 8, "fid": 8}, {"file": "x"}]) is None
    assert g.recorded_clock([{"purpose": SEARCH, "generation": 1, "clock": 5.0}, {"expid": 1, "clock": 4.0}]) == 5.0
    assert g.recorded_clock([{"generation": 1, "clock": 5.0}, {"generation": 2}]) == g.PRESENT


def test_only_the_selected_rows_are_on_the_clock():
    field = Replay((1.0, 2.0))
    field.snap.l2[900, 9, 8] = {**sky_row(*CENTRE, 0.0, 9), "stem": stem(9).replace("wfi08", "wfi09")}
    assert field.plan()[1]["replay"] == {"clock": 2.0, "present": False, "rows_after": 1}


def test_a_pass_that_follows_a_delivered_side_that_replays_nothing_keeps_no_clock():
    days = (0.0, 1.0)
    delivered, field = Field(days=days), Replay(days)
    delivered.drain()
    subs, counts = field.plan(given=loop.hand_over(delivered.snap))
    assert "replay" not in counts and built(subs) == [1] and "clock" not in subs[0]["scope"]


def worked(field: Field) -> list[tuple]:
    """The run's jobs in the order they were made, each with the clock it carries."""
    return [(j["scope"].get("clock"), j["stage"], j["scope"].get("purpose"), j["scope"].get("generation"),
             j["scope"].get("expid", 0) // 100) for j in field.snap.jobs]


def follow(injected: Field, delivered: Field) -> list[dict]:
    """One pass of the injected side, handed its delivered side as it stands."""
    return injected.plan(given=loop.hand_over(delivered.snap))[0]


def catch_up(injected: Field, delivered: Field) -> None:
    for _ in range(40):
        subs = follow(injected, delivered)
        if not subs:
            return
        for sub in subs:
            injected.publish(sub)
    raise AssertionError("the injected side never came to rest")


DAYS = (0.0, 1.0, 2.0)


def test_an_injected_side_makes_what_its_delivered_side_made_at_the_same_clocks_and_in_the_same_order():
    delivered, injected = Replay(DAYS), Replay(DAYS)
    delivered.clocks()
    catch_up(injected, delivered)
    assert worked(injected) == worked(delivered)
    assert {clock for clock, stage, purpose, *_ in worked(injected) if purpose == HISTORY} == {1.0, 2.0}   # step by step


def test_an_injected_sides_clock_never_passes_its_delivered_sides():
    delivered, injected = Replay(DAYS), Replay(DAYS)
    assert follow(injected, delivered) == []                           # the delivered side has no clock yet
    while delivered.step()[0]:
        catch_up(injected, delivered)
        there = g.recorded_clock(j["scope"] for j in delivered.snap.jobs)
        assert g.recorded_clock(j["scope"] for j in injected.snap.jobs) <= there
        assert {j["scope"]["expid"] for j in injected.snap.jobs if "expid" in j["scope"]} <= {
            k[0] for k, row in injected.snap.l2.items() if row["mjdobs"] < there}
    assert worked(injected) == worked(delivered)


def test_an_injected_side_plans_nothing_of_a_step_while_its_own_history_of_the_step_before_is_in_work():
    delivered, injected = Replay(DAYS), Replay(DAYS)
    delivered.clocks()                                                  # the delivered side is through: all is handed
    while not differences(subs := follow(injected, delivered), HISTORY) or subs[0]["scope"]["clock"] < 2.0:
        for sub in subs:
            injected.publish(sub)
    running = [injected.publish(sub, state="running") for sub in subs]
    assert follow(injected, delivered) == []                            # pass 3's search waits, though its reference is there
    for job in injected.snap.jobs:
        if job["id"] in running:
            job["state"] = "failed"                                     # a failed job holds its own work and not the clock
    (search,) = follow(injected, delivered)
    assert (search["scope"]["purpose"], search["scope"]["expid"], search["scope"]["clock"]) == (SEARCH, 300, 3.0)


def test_the_dry_run_gives_the_clock_and_the_rows_after_it(monkeypatch):
    field = Replay((0.0, 1.0, 2.0))
    monkeypatch.setattr(loop, "snapshot", lambda conn, run: field.snap)
    monkeypatch.setattr(loop, "known_exposure_ids", lambda conn, dataset, names: {})
    plan = loop.dry_run(lambda: contextlib.nullcontext(None), 12, SEL, sorted(field.snap.published_stems))
    assert plan["replay"] == {"clock": 1.0, "present": False, "rows_after": 2}
    assert [s["stage"] for s in plan["submissions"]] == ["reference"]
