"""Which images have an injected side under ``[reference.generations] injected_at_second_pass``, and what is handed over.

Contracts (``rapidpipe.foundation.loop``: the counts' ``injected_side``, and ``hand_over``): on a tile seen once no image has
one and no generation is handed over, whatever was built there; a second pass that lies after the clock changes
nothing; once the clock has reached it every image of the tile taken before the clock has one, a frame of the
generation handed over or not; so has a frame of that generation whose own tile is seen once; without the setting
every generation is handed over.
"""

from __future__ import annotations

import dataclasses

import pytest

from rapidpipe.foundation import generations as g
from rapidpipe.foundation import loop
from tests.unit.test_loop import CENTRE, FIELD, sky_row
from tests.unit.test_loop_generations import DOUBLING, Field, key, stem

BESIDE = (CENTRE[0] + 0.1, CENTRE[1])         # the next tile, whose frames reach this one's reference


def settings(**generations) -> dict:
    return {**DOUBLING, "reference": {**DOUBLING["reference"], "generations": {
        "rule": "doubling", "injected_at_second_pass": True, **generations}}}


class Late(Field):
    """The field of :class:`Field` in a run with the setting."""

    def __init__(self, *days: float, **generations):
        super().__init__(days=days)
        self.snap.settings = settings(**generations)

    def also(self, p: int, day: float, n: int, centre=CENTRE) -> str:
        """Another image of pass ``p``, the exposure ``n`` of its visit; its stem."""
        name = stem(p).replace("_0001_", f"_{n:04d}_")
        self.snap.l2[100 * p + n, 8, 8] = {**sky_row(*centre, day, 100 * p + n, size=0.3), "stem": name}
        self.snap.published_stems.add(name)
        return name

    def owing(self) -> set[str]:
        return set(self.plan()[1]["injected_side"])


def test_on_a_tile_seen_once_no_image_has_one_and_its_generation_is_not_handed_over():
    field = Late(0.0)
    field.also(1, 0.01, 2)
    field.drain()
    assert [x.n for x in field.snap.generations[FIELD, 8]] == [1]
    assert field.owing() == set() and loop.hand_over(field.snap).generations == {}
    field.snap.settings = DOUBLING
    assert list(loop.hand_over(field.snap).generations[FIELD, 8]) == [1]


def test_two_passes_closer_than_the_quiet_time_are_no_second_pass():
    assert Late(0.0, 0.3).owing() == set()


def test_a_second_pass_counts_from_when_the_clock_reaches_it_and_brings_every_image_before_the_clock():
    field = Late(0.0, 3.0, 6.0, replay_step_days=1.0)
    unused = field.also(1, 0.01, 2)
    field.step()
    field.snap.generations[FIELD, 8] = [dataclasses.replace(x, frames=frozenset({(100, 8)})) for x in field.snap.generations[FIELD, 8]]
    found = {}
    while True:
        subs, counts = field.step()
        found.setdefault(counts["replay"]["clock"], set()).add(frozenset(counts["injected_side"]))
        if not subs:
            break
    both = {stem(1), unused, stem(2)}
    assert found == {1.0: {frozenset()}, 4.0: {frozenset(both)}, 7.0: {frozenset(both | {stem(3)})},
                     100.0: {frozenset(both | {stem(3)})}}


def test_a_frame_of_a_neighbouring_tiles_generation_has_one_though_its_own_tile_is_seen_once():
    field = Late(0.0)
    beside, far = field.also(1, 0.01, 2, BESIDE), field.also(1, 0.02, 3, (CENTRE[0] + 2.0, CENTRE[1]))
    field.step()
    (built,) = field.snap.generations[FIELD, 8]
    assert (102, 8) in built.frames and field.owing() == set()
    field.take_in(2, 3.0)
    assert field.owing() == {stem(1), stem(2), beside} and far not in field.owing()
    assert set(loop.hand_over(field.snap).generations) == {(FIELD, 8)}


def test_a_replaying_runs_generation_is_handed_over_once_its_jobs_carry_a_clock_past_the_second_pass():
    field = Late(0.0, 3.0, replay_step_days=1.0)
    seen = []
    while subs := field.step()[0]:
        seen.append(({s["scope"]["clock"] for s in subs}, set(loop.hand_over(field.snap).generations)))
    assert seen[0] == ({1.0}, set())
    assert all(handed == ({(FIELD, 8)} if max(clock) > 3.0 else set()) for clock, handed in seen)
    assert seen[-1][1] == {(FIELD, 8)} and key(2) in field.snap.packets


def test_without_the_setting_the_counts_do_not_say():
    assert "injected_side" not in Field().plan()[1]


@pytest.mark.parametrize("body, on", [({}, False), (DOUBLING, False), (settings(), True)])
def test_a_run_stored_without_the_setting_has_it_off(body, on):
    assert g.injected_at_second_pass(body) is on
