"""The planner's replay with a clock for each sky area, ``[reference.generations] replay_areas``.

Contracts (``rapidpipe.foundation.loop``, "The replay"): an area is the tiles joined by an image that overlaps both,
by a reference's mosaic that reaches the other, or by lying side by side, all filters together; two areas each move
without the other, on the run's one grid of steps; within an area nothing of a step is planned while an earlier
step's work is to plan or in work; a run of one area plans the same jobs as under one clock, pass by pass; the
clocks are read back from the jobs; a job put off holds its own area alone, and one on no tile, or a file still to be
taken in, holds them all; the counts' three figures are of the clocks still behind the time now; a whole pass says
each tile's clock; a generation is handed to an injected side by its own area's clock, and that side's clock on
an area never passes the delivered side's there; a file that joins two areas late puts them at the later of their
clocks.
"""

from __future__ import annotations

import pytest

from rapidpipe.foundation import generations as g
from rapidpipe.foundation import loop
from rapidpipe.products.spatial import field_neighbours
from tests.unit.test_loop import CENTRE, FIELD, SEL, sky_row
from tests.unit.test_loop_generations import DOUBLING, Field, differences, stem

BESIDE = (CENTRE[0] + 0.1, CENTRE[1])          # the next tile
FAR = (CENTRE[0] + 2.0, CENTRE[1])             # sky that shares nothing with CENTRE's
BETWEEN = (CENTRE[0] + 1.0, CENTRE[1])
REFERENCE = DOUBLING["reference"]


def settings(areas: bool, **batch) -> dict:
    return {**DOUBLING, "reference": {**REFERENCE, "generations": {
        "rule": "doubling", "replay_step_days": 1.0, "replay_areas": areas}}, "batch": batch}


class Sky(Field):
    """Images at several centres: ``images`` are (pass, exposure, day, centre), a pass's exposures numbered apart."""

    def __init__(self, *images, areas: bool = True, **batch):
        super().__init__(days=())
        self.snap.settings = settings(areas, **batch)
        for image in images:
            self.add(*image)

    def add(self, p: int, n: int, day: float, centre, size: float = 0.3) -> None:
        name = stem(p).replace("_0001_", f"_{n:04d}_")
        self.snap.l2[100 * p + n, 8, 8] = {**sky_row(*centre, day, 100 * p + n, size=size), "stem": name}
        self.snap.published_stems.add(name)

    def area(self, item: dict) -> int:
        tile = loop._tile_of(item, self.snap.l2)
        return loop.sky_areas(REFERENCE, self.snap.l2)[tile]

    def clocks(self) -> dict[int, float]:
        return loop.replay_clocks(self.snap, self.snap.l2)[1]


#: Two areas whose steps interleave: CENTRE's on days 0, 2 and 4, FAR's on days 1 and 3.
TWO = [(1, 1, 0.0, CENTRE), (2, 1, 2.0, CENTRE), (3, 1, 4.0, CENTRE), (1, 2, 1.0, FAR), (2, 2, 3.0, FAR)]


def near_and_far(sky: Sky) -> tuple[int, int]:
    areas = loop.sky_areas(REFERENCE, sky.snap.l2)
    return areas[FIELD], areas[sky.snap.l2[102, 8, 8]["field"]]


def row(field: int, *overlapfields: int) -> dict:
    return {"field": field, "overlapfields": [field, *overlapfields]}


def test_an_area_is_the_tiles_an_image_a_reference_or_an_edge_joins_all_filters_together():
    def mosaic(pixels: int) -> dict:
        return {**REFERENCE, "mosaic": {**REFERENCE["mosaic"], "naxis1": pixels, "naxis2": pixels}}

    def areas(reference: dict, *rows: dict) -> int:
        return len(set(loop.sky_areas(reference, {(i, 8, 8 + i): r for i, r in enumerate(rows)}).values()))
    small = mosaic(100)
    assert loop.reference_mosaic(small, FIELD)[2] == {FIELD}
    around = {FIELD, *field_neighbours(FIELD)}
    beyond = min(t for n in around for t in field_neighbours(n) if t not in around)     # two tiles away
    assert areas(small, row(FIELD), row(beyond)) == 2
    assert areas(small, row(FIELD, beyond), row(beyond)) == 1                     # one image overlaps both
    assert areas(small, row(FIELD), row(min(around - {FIELD}))) == 1              # side by side, in another filter
    wide = mosaic(round(0.5 / abs(REFERENCE["mosaic"]["cdelt1"])))
    assert beyond in loop.reference_mosaic(wide, FIELD)[2]                        # FIELD's reference takes its frames
    assert areas(wide, row(FIELD), row(beyond)) == 1


@pytest.mark.parametrize("held", [0, 1])
def test_each_of_two_areas_goes_on_to_its_end_while_a_job_of_the_other_is_in_work(held):
    sky = Sky(*TWO)
    of = near_and_far(sky)
    subs, _ = sky.plan()
    assert {sky.area(s): s["scope"]["clock"] for s in subs} == {of[0]: 1.0, of[1]: 2.0}    # each at its own first step
    for sub in subs:
        sky.publish(sub, state="running" if sky.area(sub) == of[held] else "published")
    made = []
    while subs := sky.step()[0]:
        made += subs
    assert {sky.area(s) for s in made} == {of[1 - held]}
    assert {s["scope"]["expid"] // 100 for s in differences(made, g.SEARCH)} == ({2} if held == 0 else {2, 3})


def test_the_steps_are_the_runs_and_not_the_areas_own():
    sky = Sky((1, 1, 0.25, CENTRE), (1, 2, 5.5, FAR))
    assert sorted(s["scope"]["clock"] for s in sky.plan()[0]) == [1.25, 6.25]


def test_within_an_area_nothing_of_a_step_is_planned_while_an_earlier_steps_work_is_to_plan_or_in_work():
    sky, started = Sky(*TWO), []
    for _ in range(60):
        subs, _ = sky.plan()
        for sub in subs:
            earlier = [j for j in sky.snap.jobs if j["state"] == "running" and sky.area(j) == sky.area(sub)
                       and j["scope"]["clock"] < sub["scope"]["clock"]]
            assert earlier == []
            started.append((sky.area(sub), sub["scope"]["clock"]))
            sub["job"] = sky.publish(sub, state="running")
        running = [j for j in sky.snap.jobs if j["state"] == "running"]
        if not running:
            break
        # The latest started ends first, so that the earliest is the one waited for.
        finish(sky, running[-1])
    for area in near_and_far(sky):
        clocks = [clock for of, clock in started if of == area]
        assert clocks == sorted(clocks) and len(set(clocks)) > 1
    assert {k[0] // 100 for k in sky.snap.packets} == {2, 3}


def finish(sky: Sky, job: dict) -> None:
    """End a running job: planned again as if it were not there, its own submission is published in its place."""
    sky.snap.jobs.remove(job)
    sky.snap.differences.pop(job["id"], None)
    (sub,) = [s for s in sky.plan()[0] if (s["stage"], s["scope"]) == (job["stage"], job["scope"])]
    sky.publish(sub)


@pytest.mark.parametrize("limits", [{}, {"max_submissions": 1}, {"in_flight": 1}])
def test_a_run_of_one_area_plans_the_same_jobs_as_under_one_clock_pass_by_pass(limits):
    images = [(p, n, p * 1.5 + n / 24, centre) for p in (1, 2, 3, 4) for n, centre in ((1, CENTRE), (2, BESIDE))]
    batch = {"max_differences_in_flight": limits["in_flight"]} if "in_flight" in limits else {}
    one, each = Sky(*images, areas=False, **batch), Sky(*images, **batch)
    how = {k: v for k, v in limits.items() if k == "max_submissions"}
    for passes in range(100):
        (subs, counts), (wanted, without) = each.plan(**how), one.plan(**how)
        counts.pop("clocks")                                      # which the run that keeps one does not say
        assert (subs, counts) == (wanted, without)
        if not subs:
            break
        for a, b in zip(subs, wanted):
            each.publish(a)
            one.publish(b)
    assert passes > 10 and counts["replay"]["present"]


def test_the_clocks_read_back_from_the_jobs_are_those_the_passes_left():
    sky, left = Sky(*TWO), {}
    assert set(sky.clocks().values()) == {None}
    while subs := sky.step()[0]:
        left.update({sky.area(s): s["scope"].get("clock", g.PRESENT) for s in subs})
        assert {area: clock for area, clock in sky.clocks().items() if clock is not None} == left
    assert len(left) == 2


def test_an_area_that_has_worked_at_the_time_now_stays_there_and_the_other_goes_on_behind_it():
    sky = Sky((1, 1, 0.0, CENTRE), (1, 2, 99.3, FAR), (2, 2, 99.45, FAR))
    near, far = near_and_far(sky)
    sky.snap.jobs.append({"id": 1, "stage": "reference", "state": "failed", "refusal": "x",
                          "scope": {"field": sky.snap.l2[102, 8, 8]["field"], "fid": 8, "generation": 1, "passes": []}})
    subs, counts = sky.plan()
    assert sky.clocks() == {near: None, far: g.PRESENT}
    assert [(sky.area(s), s["scope"]["clock"]) for s in subs] == [(near, 1.0)]
    assert counts["replay"] == {"clock": 1.0, "present": False, "rows_after": 0}


@pytest.mark.parametrize("limit", ["the run's room for differences", "the pass's submissions"])
def test_a_job_put_off_holds_its_own_area_alone(limit):
    # Each area owes one history difference at its first step, and there is room for one: CENTRE's goes first.
    sky = Sky(*TWO)
    near, far = near_and_far(sky)
    sky.step()
    how = {"max_submissions": 1} if limit == "the pass's submissions" else {}
    if not how:
        sky.snap.settings = settings(True, max_differences_in_flight=1)
    (first,), counts = sky.plan(**how)
    assert sky.area(first) == near and counts["deferred"] + counts["deferred_differences"] == 1
    sky.publish(first)
    (second,), _ = sky.plan(**how)              # CENTRE's has moved on past FAR's, which stands where it was put off
    assert (sky.area(second), second["scope"]["clock"]) == (near, 3.0)
    assert sky.clocks()[far] == 2.0
    sky.snap.settings = settings(True)
    assert {(sky.area(s), s["scope"]["clock"]) for s in sky.plan()[0]} == {(near, 3.0), (far, 2.0)}


@pytest.mark.parametrize("stage", ["psf", "intake"])
def test_a_job_on_no_tile_holds_every_area(stage):
    sky = Sky(*TWO)
    for _ in range(2):
        sky.step()
    sky.snap.jobs.append({"id": 1, "stage": stage, "state": "running", "refusal": None,
                          "scope": {"dataset": "r00342", "file": stem(9), "expid": 900}})
    subs, counts = sky.plan()
    assert subs == [] and counts["replay"] == {"clock": 1.0, "present": False, "rows_after": 3}


def test_the_figures_are_the_earliest_clock_still_behind_and_the_rows_after_their_own():
    sky = Sky(*TWO)
    assert sky.plan()[1]["replay"] == {"clock": 1.0, "present": False, "rows_after": 3}
    near, _ = near_and_far(sky)
    for sub in sky.plan()[0]:
        sky.publish(sub, state="running" if sky.area(sub) == near else "published")
    while sky.step()[0]:
        pass
    # FAR's has nothing left behind the time now; CENTRE's stands where its job is in work.
    assert sky.plan()[1]["replay"] == {"clock": 1.0, "present": False, "rows_after": 2}
    sky.snap.jobs[0]["state"] = "failed"
    sky.drain()
    assert sky.plan()[1]["replay"] == {"clock": 100.0, "present": True, "rows_after": 0}


def test_a_pass_with_nothing_to_take_in_says_where_each_tiles_clock_stands():
    sky = Sky(*TWO)
    far = sky.snap.l2[102, 8, 8]["field"]
    assert sky.plan()[1]["clocks"] == {FIELD: 1.0, far: 2.0}
    for sub in sky.plan()[0]:
        sky.publish(sub, state="running" if sub["scope"]["field"] == FIELD else "published")
    while sky.step()[0]:
        pass
    assert sky.plan()[1]["clocks"] == {FIELD: 1.0, far: g.PRESENT}
    late = stem(7)
    counts = loop.plan(sky.snap, [*sorted(sky.snap.published_stems), late], SEL, ids={loop.stem_ids(late)["name"]: 700})[1]
    assert "clocks" not in counts and "clocks" not in Sky(*TWO, areas=False).plan()[1]


def test_a_tiles_generation_is_handed_over_once_its_own_areas_clock_is_past_its_second_pass():
    sky = Sky(*TWO)
    sky.snap.settings["reference"]["generations"]["injected_at_second_pass"] = True
    far, (near, other) = sky.snap.l2[102, 8, 8]["field"], near_and_far(sky)
    sky.step()                                                    # both areas' first references
    while subs := sky.plan()[0]:
        for sub in subs:
            sky.publish(sub, state="published" if sky.area(sub) == near else "running")
    assert sky.clocks() == {near: 5.0, other: 2.0}                # FAR's is before its second pass, and CENTRE's past that
    assert set(sky.snap.generations) == {(FIELD, 8), (far, 8)} and set(loop.hand_over(sky.snap).generations) == {(FIELD, 8)}
    finish(sky, next(j for j in sky.snap.jobs if j["state"] == "running"))
    sky.drain()
    assert set(loop.hand_over(sky.snap).generations) == {(FIELD, 8), (far, 8)}


def test_an_injected_side_follows_each_area_to_its_delivered_sides_clock_there_and_no_further():
    delivered, injected = Sky(*TWO), Sky(*TWO)
    near, other = near_and_far(delivered)
    delivered.step()
    while subs := delivered.plan()[0]:
        for sub in subs:
            delivered.publish(sub, state="published" if delivered.area(sub) == near else "running")
    assert delivered.clocks() == {near: 5.0, other: 2.0}
    while subs := injected.plan(given=loop.hand_over(delivered.snap))[0]:
        for sub in subs:
            injected.publish(sub)
    assert injected.clocks() == {near: 5.0, other: 2.0}


def test_before_the_first_intakes_are_in_no_area_has_a_clock():
    sky = Sky(*TWO)
    late = stem(7)
    subs, counts = loop.plan(sky.snap, [*sorted(sky.snap.published_stems), late], SEL,
                             ids={loop.stem_ids(late)["name"]: 700})
    assert [s["stage"] for s in subs] == ["intake"]
    assert counts["replay"] == {"clock": None, "present": False, "rows_after": 5}


def test_a_file_that_joins_two_areas_late_puts_them_at_the_later_clock_where_the_rows_behind_it_lose_their_order():
    images = [(1, 1, 0.0, CENTRE), (2, 1, 2.0, CENTRE), (3, 1, 4.0, CENTRE), (4, 1, 5.5, CENTRE), (1, 2, 1.0, FAR),
              (2, 2, 6.0, FAR)]

    def searched(late: bool) -> list[dict[int, float]]:
        """CENTRE's searches of each pass after FAR's area has reached day 7 with CENTRE's held at its first step."""
        sky = Sky(*images)
        near, far = near_and_far(sky)
        sky.step()
        sky.publish(next(s for s in sky.plan()[0] if sky.area(s) == near), state="running")
        while [sky.publish(s) for s in sky.plan()[0]]:
            pass
        assert sky.clocks() == {near: 1.0, far: 7.0}
        sky.snap.jobs = [j for j in sky.snap.jobs if j["state"] != "running"]
        if late:                                # its frame reaches both areas' tiles and neither's references
            sky.add(5, 3, 1.5, BETWEEN, size=1.5)
            assert list(sky.clocks().values()) == [7.0]
        made = [{s["scope"]["expid"]: s["scope"]["clock"] for s in differences(subs, g.SEARCH)} for subs in sky.drain()]
        return [searches for searches in made if searches]
    assert searched(late=False) == [{201: 3.0}, {301: 5.0}, {401: 6.0}]
    assert searched(late=True) == [{201: 7.0}, {301: 7.0, 401: 7.0}]


def test_a_body_stored_without_the_setting_keeps_one_clock():
    assert not g.replay_areas({}) and not g.replay_areas(DOUBLING)
    assert {s["scope"]["clock"] for s in Sky(*TWO, areas=False).plan()[0]} == {1.0}
