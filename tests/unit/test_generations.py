"""The reference rule ``doubling``, sentence by sentence, on synthetic tiles.

Contracts (``rapidpipe.foundation.generations``): a pass is a program, plan and pass number, and a
tile's passes are ordered by when they ended; generation n, for n = 1, 2, 4 and so on, is due once its
n-th pass has been quiet for more than twelve hours, the lowest above the official one first; one short
of coverage, by the planner's estimate or the stage's refusal, is passed over and holds nothing, and is
due again only with a frame it did not have; an image is searched against the generation of exactly the
first n of the passes that ended twelve hours before its own began, n the largest power of two not above
their number, and no other, and is otherwise not searched, with the reason, or waits; each settled image
whose official difference is not against the official reference is owed a history difference once the
tile has nothing left to build. The setting is refused with a ``before_mjd``, without coverage
selection, and with any other value; a body without it is ``once``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from rapidpipe.foundation import generations as g
from rapidpipe.foundation import layers, loop

HOUR = 1 / 24
SHIPPED = Path(loop.__file__).parents[1] / "settings" / "base.toml"


def pid(p: int) -> g.PassId:
    return (1043, 5, p)


def key(p: int, frame: int = 1) -> g.L2Key:
    return (100 * p + frame, 1, 5)


class Tile:
    """A tile met by ``times``, pass number to its frames' ``mjdobs``, and what was built of it.

    The selection takes every frame of the passes it is given; ``short`` are the generations whose
    estimated coverage it refuses."""

    def __init__(self, times: dict[int, list[float]], short: tuple[int, ...] = ()):
        self.times, self.short, self.built = times, short, []

    @property
    def passes(self) -> list[g.Pass]:
        frames = {key(p, i): (t, pid(p)) for p, ts in self.times.items() for i, t in enumerate(ts)}
        return g.passes_on_tile([(k, t) for k, (t, _) in frames.items()], {k: p for k, (_, p) in frames.items()})

    def choose(self, n: int) -> g.Choice:
        rows = sorted((e, s, 1000 + e) for p in self.passes[:n] for e, s, _ in p.keys)
        return rows, f"estimated coverage 0.2 < 0.4 at {n}" if n in self.short else None

    def due(self, now: float) -> int | None:
        return g.due_generation(self.passes, self.built, now, self.choose)

    def build(self, n: int, refused: bool = False) -> int:
        """Generation ``n`` built from the tile as it stands: official in the last one's place, or refused."""
        job = 50 + len(self.built)
        if not refused:
            self.built = [g.Generation(b.job, b.n, b.passes, b.frames, False, b.refused) for b in self.built]
        self.built.append(g.Generation(job, n, frozenset(p.id for p in self.passes[:n]),
                                       frozenset((e, s) for e, s, _ in self.choose(n)[0]),
                                       official=not refused, refused=refused))
        return job

    def catch_up(self, now: float) -> list[int]:
        made = []
        while (n := self.due(now)) is not None:
            self.build(n)
            made.append(n)
        return made

    def search(self, p: int) -> g.Search:
        return g.search_of(pid(p), self.passes, self.built, self.choose)


def days(*starts: float) -> dict[int, list[float]]:
    """Passes 1, 2, ... of two frames a minute apart, beginning at ``starts``."""
    return {p: [t, t + HOUR / 60] for p, t in enumerate(starts, 1)}


# The passes.

def test_passes_are_told_apart_by_program_plan_and_number_and_ordered_by_when_they_ended():
    """A begins first and ends last: it is after B, whichever began first."""
    a, b, other_plan = (1043, 5, 1), (1043, 5, 2), (1043, 6, 1)
    frames = {(1, 1, 5): (0.0, a), (2, 1, 5): (25 * HOUR, a), (3, 1, 5): (5 * HOUR, b), (4, 1, 5): (3.0, other_plan)}
    found = g.passes_on_tile([(k, t) for k, (t, _) in frames.items()], {k: p for k, (_, p) in frames.items()})
    assert [p.id for p in found] == [b, a, other_plan]
    assert (found[1].first, found[1].last, found[1].keys) == (0.0, 25 * HOUR, {(1, 1, 5), (2, 1, 5)})


def test_a_pass_that_ended_late_is_not_an_earlier_pass_of_an_image_though_it_began_first():
    tile = Tile({1: [0.0, 25 * HOUR], 2: [5 * HOUR], 3: [30 * HOUR]})
    tile.catch_up(now=100.0)
    first = next(b for b in tile.built if b.n == 1)
    assert first.passes == {pid(2)} and tile.search(3) == g.Search(g.SEARCH, 1, job=first.job)


def test_a_row_with_no_pass_in_its_stem_is_an_error_that_names_it():
    good = {"stem": "r0104305006001005001_0001_wfi01_f158"}
    assert loop.row_passes({(1, 1, 5): good}) == {(1, 1, 5): (1043, 5, 6)}
    for stem in (None, "roman_tds_H158_1012_wfi01_simple"[:-7]):
        with pytest.raises(ValueError, match="expid 7 sca 1 fid 5"):
            loop.row_passes({(1, 1, 5): good, (7, 1, 5): {"stem": stem}})


# The generations.

def test_a_generation_is_due_once_its_last_pass_has_been_quiet_for_more_than_twelve_hours():
    tile = Tile({1: [10.0, 10.25]})
    assert tile.due(10.25 + 0.5) is None
    assert tile.due(10.25 + 0.5 + HOUR) == 1


def test_a_tile_met_all_at_once_is_built_one_two_four_and_no_further_than_its_passes():
    tile = Tile(days(0, 3, 6, 9, 12, 15))
    assert tile.catch_up(now=100.0) == [1, 2, 4]
    assert [len(b.passes) for b in tile.built] == [1, 2, 4] and tile.built[2].passes == {pid(p) for p in (1, 2, 3, 4)}


def test_a_generation_short_of_coverage_by_the_estimate_is_passed_over_and_the_next_still_built():
    tile = Tile(days(0, 3, 6, 9), short=(1,))
    assert tile.due(now=100.0) == 2
    assert tile.catch_up(now=100.0) == [2, 4]
    assert tile.search(2) == g.Search(g.NOT_SEARCHED, 1, reason=g.SHORT_OF_COVERAGE)
    assert tile.search(3).state == g.SEARCH


def test_one_the_stage_refused_is_passed_over_until_its_frames_would_differ():
    tile = Tile(days(0, 3))
    tile.build(1, refused=True)
    assert tile.due(now=100.0) == 2
    assert tile.search(2) == g.Search(g.NOT_SEARCHED, 1, reason=g.SHORT_OF_COVERAGE)
    tile.times[1].append(0.1)                               # a frame of the first pass it was not given
    assert tile.due(now=100.0) == 1 and tile.search(2) == g.Search(g.WAITS, 1)


def test_a_lower_generation_never_replaces_a_higher_one():
    tile = Tile(days(0, 3), short=(1,))
    tile.catch_up(now=100.0)
    tile.short = ()                                         # its frames now cover enough
    assert tile.due(now=100.0) is None
    assert tile.search(2) == g.Search(g.NOT_SEARCHED, 1, reason=g.NO_SUCH_GENERATION)


# The search.

def test_an_image_is_searched_against_the_largest_power_of_two_of_its_earlier_passes_and_waits_until_it_is_built():
    tile = Tile(days(0, 3, 6, 9, 12, 15))
    assert tile.search(1) == g.Search(g.NOT_SEARCHED, reason=g.NO_EARLIER_PASS)
    assert [tile.search(p) for p in (2, 3, 4, 5, 6)] == [g.Search(g.WAITS, n) for n in (1, 2, 2, 4, 4)]
    tile.build(1)
    assert tile.search(2) == g.Search(g.SEARCH, 1, job=50) and tile.search(3) == g.Search(g.WAITS, 2)
    tile.catch_up(now=100.0)                                # the first is superseded, and still pass 2's reference
    assert [tile.search(p).job for p in (2, 3, 4, 5, 6)] == [50, 51, 51, 52, 52]


def test_of_two_passes_an_hour_apart_the_second_is_not_searched_against_the_first():
    tile = Tile(days(0, 1 * HOUR))
    tile.catch_up(now=100.0)
    assert tile.search(2) == g.Search(g.NOT_SEARCHED, reason=g.NO_EARLIER_PASS)


def test_an_earlier_pass_that_arrives_after_generation_one_was_built_is_not_chased():
    """Passes 2 and 3 are in, and generation 1 is made of 2; then 1 arrives."""
    tile = Tile({2: [3.0], 3: [6.0]})
    tile.build(1)
    assert tile.search(3) == g.Search(g.SEARCH, 1, job=50)
    tile.times[1] = [0.0]
    assert tile.search(2) == g.Search(g.NOT_SEARCHED, 1, reason=g.NO_SUCH_GENERATION)
    assert tile.search(3) == g.Search(g.WAITS, 2) and tile.due(now=100.0) == 2
    tile.build(2)
    assert tile.search(3) == g.Search(g.SEARCH, 2, job=51)


# The history.

def test_the_third_of_three_passes_is_searched_against_generation_one_and_owed_history_against_two():
    """Passes 2 and 3 are an hour apart, so each has pass 1 alone before it."""
    tile = Tile(days(0, 3, 3 + 1 * HOUR))
    assert tile.catch_up(now=100.0) == [1, 2]
    images = {key(p): tile.search(p) for p in (1, 2, 3)}
    assert images[key(3)] == g.Search(g.SEARCH, 1, job=50)
    against = {key(2): 50, key(3): 50}

    def owed(packets, against=against, building=False):
        return g.history_owed(images, packets, against, 51, building)
    assert owed({key(3)}) == [key(1), key(3)]               # 2's search has no packet set yet: not settled
    assert owed({key(2), key(3)}, building=True) == []      # a generation is still to come
    assert owed({key(2), key(3)}) == [key(1), key(2), key(3)]
    assert owed({key(2), key(3)}, {key(p): 51 for p in (1, 2, 3)}) == []


def test_an_image_whose_search_used_the_newest_generation_is_owed_no_history():
    tile = Tile(days(0, 3))
    tile.build(1)
    images = {key(p): tile.search(p) for p in (1, 2)}
    assert g.history_owed(images, {key(2)}, {key(2): 50}, 50, False) == [key(1)]


# The record and the setting.

def test_a_generations_scope_reads_back_as_written_and_any_other_reference_is_none():
    passes = Tile(days(0, 3)).passes
    assert g.scope_generation({"field": 7, **g.generation_scope(2, [p.id for p in passes])}) == (2, {pid(1), pid(2)})
    assert g.scope_generation({"field": 7, "fid": 5, "sca": 1}) is None


def test_the_setting_is_once_by_default_and_doubling_is_refused_where_it_cannot_hold():
    body, _ = layers.resolve(SHIPPED)
    assert g.rule_of(body) == g.rule_of({}) == g.ONCE
    doubling, covering = 'reference.generations.rule="doubling"', 'reference.selection.selection_type="coverage"'
    assert g.rule_of(layers.resolve(SHIPPED, None, [doubling, covering])[0]) == g.DOUBLING
    for sets, named in (([doubling, covering, "reference.selection.before_mjd=61000.0"], "before_mjd"),
                        ([doubling], "selection_type"), (['reference.generations.rule="thrice"'], "thrice")):
        with pytest.raises(layers.LayerError, match=named):
            layers.resolve(SHIPPED, None, sets)


def test_with_another_pass_needed_an_image_is_owed_history_only_against_frames_of_a_pass_not_its_own():
    images = {key(p): g.Search(g.NOT_SEARCHED, reason=g.NO_EARLIER_PASS) for p in (1, 2)}
    pass_of = {key(p): pid(p) for p in (1, 2)}

    def owed(*built_from):
        return g.history_owed(images, set(), {}, 50, False, pass_of, {pid(p) for p in built_from})
    assert owed(1) == [key(2)] and owed(2) == [key(1)] and owed(1, 2) == [key(1), key(2)]
