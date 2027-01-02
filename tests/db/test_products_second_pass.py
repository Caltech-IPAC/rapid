"""A label whose tiles' injected sides begin at the second pass, through its three duties on the real tables.

Contracts (``rapidpipe.vpo.products``, "Under the rule doubling"): at ``injected_at_second_pass`` no arrival owes an
injected copy until the replay's clock reaches a second pass on its tile, and then the tile's arrivals do, in the pass
that reaches it; an arrival on a tile seen once is counted as ``no injected side`` by the products line, the copies
duty's figure and the score, is in no backlog and is not taken in even where its copy exists; the same label without the
setting owes a copy of every arrival at its admission. While the replay runs, an image taken after its clock waits for
it, on both sides, and each lane's line says where the clock stands and how many images lie after it. At
``replay_areas`` both are by the clock of the image's own sky area, whatever another area's says.

The label, its copies, its containers and its scores are :mod:`tests.db.test_injected_score_doubling`'s. Passes 1 and 2
are on one tile, a day apart, and pass 3 alone on another.
"""

from __future__ import annotations

import datetime

from rapidpipe.foundation.generations import NO_EARLIER_PASS
from rapidpipe.vpo import injected_copies as copies
from rapidpipe.vpo import injected_score as duty_score
from rapidpipe.vpo import products
from tests.db import test_products_stuck as stuck
from tests.db.test_injected_score_doubling import Scored
from tests.db.test_products_doubling import stem
from tests.db.test_products_injected_lane import FAR
from tests.db.test_products_route import route  # noqa: F401 (a fixture)
from tests.db.test_products_stuck import SEEN, duty  # noqa: F401 (duty: a fixture)

NONE = products.NO_SIDE
LATER = ("waiting", products.AFTER_CLOCK)


class Tiles(Scored):
    """The label, no copy made yet and its delivered images taken in."""

    def __init__(self, route, tmp_path, late: bool, areas: bool = False):  # noqa: F811
        self.generations = {"rule": "doubling", "replay_step_days": 1.0, **({"injected_at_second_pass": True} if late else {}),
                            **({"replay_areas": True} if areas else {})}
        super().__init__(route, tmp_path)
        self.truths = dict(self.sql("SELECT file_set, truth_url FROM injected_copies"))
        self.record = copies.Record(self.duty.world.conn)

    def take(self, *passes: int, injected: bool) -> None:
        jobs = {scope["file"]: job for job, _, scope in self.jobs("intake", injected)}
        for p in passes:
            self.duty.take_in(jobs[stem(p)], ra=FAR if p == 3 else stuck.CENTRE[0])
        self.sql("UPDATE l2files l SET mjdobs = 61000 + substr(j.scope->>'file', 9, 3)::int, zptmag = 31.4, limmag = 26"
                 " FROM jobs j WHERE j.id = l.job")

    def owing(self) -> list[int]:
        """The passes whose arrivals the copies duty finds owed a copy, in its order."""
        return [int(r["file_set"][8:11]) for r in self.record.owed()]

    def figure(self) -> dict:
        return copies.figure(self.record.owed(), datetime.datetime.now(datetime.timezone.utc), self.record.sideless())

    def copy(self, *passes: int) -> None:
        """The copies duty's work: the passes' copies recorded."""
        for p in passes:
            self.sql("INSERT INTO injected_copies (version, file_set, delivered, state, changed_at, copy_url, truth_url, made_at)"
                     " VALUES ('2', %s, '2026-12-14', 'made', now(), %s, %s, %s)",
                     (stem(p), f"s3://other-kept/{stem(p)}.asdf", self.truths[stem(p)], SEEN))

    def clock(self) -> float | None:
        ((clock,),) = self.sql("SELECT max((scope->>'clock')::float8) FROM jobs WHERE run = %s", (self.run(False),))
        return clock

    def work_injected(self, *passes: int) -> None:
        """The passes' copies made and taken in, and both sides worked to their end."""
        self.copy(*passes)
        self.one_pass()
        assert {int(s["file"][8:11]) for *_, s in self.jobs("intake", True)} == set(passes)
        self.take(*passes, injected=True)
        self.to_the_end(history=True)


def tiles(route, tmp_path, late: bool, areas: bool = False) -> Tiles:  # noqa: F811
    made = Tiles(route, tmp_path, late, areas)
    made.sql("DELETE FROM injected_copies")
    return made


def test_a_tile_seen_once_has_no_injected_side_on_the_three_counts_and_a_tile_seen_twice_is_scored(route, tmp_path):  # noqa: F811
    sides = tiles(route, tmp_path, late=True)
    assert sides.jobs("intake", True) == []                       # the copies that were there are not taken in
    assert sides.owing() == [] and sides.figure()[NONE] == 3 and sides.figure()["backlog"] == 0
    sides.take(1, 2, 3, injected=False)
    for _ in range(10):
        injected = sides.one_pass()["injected"]
        if sides.owing():
            break
        assert sides.clock() == 61002.0 and injected["states"][NONE] == 3 and injected["backlog"] == 0
        for job in sides.in_work(False):
            sides.publish(job)
    assert sides.clock() == 61003.0 and sides.owing() == [1, 2]    # the pass whose clock reached pass 2
    assert injected["states"][NONE] == 1 and injected["states"]["not admitted"] == injected["backlog"] == 2

    sides.work_injected(1, 2)
    sides.copy(3)                                                 # as another label of the version may have it made
    did = sides.one_pass()["injected"]
    assert {k: n for k, n in did["states"].items() if n} == {"finished": 1, "not searched": 1, NONE: 1}
    assert did["backlog"] == did["outstanding"] == did["references"]["held"] == did["history"]["owed"] == 0
    assert sides.ends(True) == {1: ("not searched", NO_EARLIER_PASS), 2: ("finished", None), 3: (None, None)}
    assert sides.figure()[NONE] == 1 and sides.figure()["backlog"] == 0
    did = sides.score()
    assert (did["scored"], did["not_searched"], did["unpaired"], did["backlog"]) == (2, 1, 0, 0)
    said = duty_score.report(sides.duty.world.conn, "v2")
    assert said["pairs"] == {"admitted": 3, "paired": 1, "not_searched": 1, NONE: 1, "unpaired": {},
                             "unscored": {"ended": 0, "in work": 0}}
    assert "1 with no injected side, 0 unpaired, 0 unscored" in duty_score.text(said)


def test_without_the_setting_every_arrival_is_owed_a_copy_at_its_admission_and_none_is_without_a_side(route, tmp_path):  # noqa: F811
    sides = tiles(route, tmp_path, late=False)
    sides.sql("UPDATE admissions SET injected_state = NULL, injected_reason = NULL, injected_admitted_at = NULL, injected_changed_at = NULL")
    assert sides.owing() == [1, 2, 3] and NONE not in sides.figure()
    sides.take(1, 2, 3, injected=False)
    sides.copy(1, 2, 3)
    sides.one_pass()
    sides.take(1, 2, 3, injected=True)
    sides.to_the_end(history=True)
    did = sides.one_pass()["injected"]
    assert NONE not in did["states"] and did["states"]["not searched"] == 2 and did["backlog"] == 0
    assert sides.score()["scored"] == 3
    assert duty_score.report(sides.duty.world.conn, "v2")["pairs"] == {
        "admitted": 3, "paired": 1, "not_searched": 2, "unpaired": {}, "unscored": {"ended": 0, "in work": 0}}


def test_a_dry_pass_records_nothing_and_the_next_one_does(route, tmp_path):  # noqa: F811
    sides = tiles(route, tmp_path, late=True)
    sides.take(1, 2, 3, injected=False)
    while sides.clock() != 61003.0:
        sides.one_pass()
        for job in sides.in_work(False):
            sides.publish(job)
    sides.sql("UPDATE admissions SET injected_reason = NULL")
    sides.one_pass(dry=True)
    assert sides.owing() == []
    sides.one_pass()
    assert sides.owing() == [1, 2]


def test_each_sides_line_says_where_the_replays_clock_stands_and_the_images_after_it_wait_for_it(route, tmp_path):  # noqa: F811
    sides = Tiles(route, tmp_path, late=False)                    # every image has its copy, and its intake is in work
    did = sides.one_pass()
    assert did["replay"] == did["injected"]["replay"] == {"clock": None, "present": False, "after": 0}    # no image's time is known
    sides.take(1, 2, 3, injected=False)
    sides.take(1, 2, 3, injected=True)
    did = sides.one_pass()
    for side, injected in ((did, False), (did["injected"], True)):
        assert side["replay"] == {"clock": 61002.0, "present": False, "after": 2}       # the end of the first day
        assert side["waiting_on"] == {"kept asdf": 0, "several copies": 0, "clock": 2, "reference": 0}
        assert sides.ends(injected) == {1: ("not searched", NO_EARLIER_PASS), 2: LATER, 3: LATER}
    version = sides.duty.record.current()
    for side in products.sides(version):                          # a command, which makes no planner's pass, reads the same
        assert route.planner.states(side, [stem(3)], [])[stem(3)][:2] == LATER

    sides.to_the_end(history=True)
    did = sides.one_pass()
    for side in (did, did["injected"]):
        assert side["replay"]["present"] and side["replay"]["after"] == 0 and "clock" not in side["waiting_on"]
    assert sides.ends(False) == {1: ("not searched", NO_EARLIER_PASS), 2: ("finished", None), 3: ("not searched", NO_EARLIER_PASS)}


def test_with_a_clock_for_each_area_an_image_waits_for_its_own_areas_alone_on_both_sides(route, tmp_path):  # noqa: F811
    sides = Tiles(route, tmp_path, late=False, areas=True)
    sides.take(1, 2, 3, injected=False)
    sides.take(1, 2, 3, injected=True)
    did = sides.one_pass()                                        # pass 3, the latest, is the first of its area
    for side, injected in ((did, False), (did["injected"], True)):
        assert side["replay"] == {"clock": 61002.0, "present": False, "after": 1} and "clocks" not in side
        assert sides.ends(injected)[2] == LATER and sides.ends(injected)[3] == ("not searched", NO_EARLIER_PASS)
    version = sides.duty.record.current()
    for side in products.sides(version):                          # a command, which makes no planner's pass, reads the same
        found = route.planner.states(side, [stem(2), stem(3)], [])
        assert found[stem(2)][:2] == LATER and found[stem(3)][:2] == ("not searched", NO_EARLIER_PASS)

    sides.to_the_end(history=True)
    did = sides.one_pass()
    for side in (did, did["injected"]):
        assert side["replay"]["present"] and side["replay"]["after"] == 0


def test_with_a_clock_for_each_area_a_copy_is_owed_when_the_tiles_own_clock_reaches_its_second_pass(route, tmp_path):  # noqa: F811
    sides = tiles(route, tmp_path, late=True, areas=True)
    sides.take(1, 2, 3, injected=False)
    sides.one_pass()
    assert sides.clock() == 61004.0 and sides.owing() == []       # another area's clock is past pass 2's time
    for _ in range(10):
        for job in sides.in_work(False):
            sides.publish(job)
        sides.one_pass()
        if sides.owing():
            break
    assert sides.owing() == [1, 2]
    ((own,),) = sides.sql("SELECT max((scope->>'clock')::float8) FROM jobs WHERE (scope->>'clock')::float8 < 61004")
    assert own == 61003.0


def test_a_label_without_a_step_length_says_nothing_of_a_clock(route, tmp_path):  # noqa: F811
    sides = Tiles(route, tmp_path, late=False)
    sides.sql("UPDATE runs SET settings = settings #- '{reference,generations,replay_step_days}'")
    sides.take(1, 2, 3, injected=False)
    sides.take(1, 2, 3, injected=True)
    did = sides.one_pass()
    for side, injected in ((did, False), (did["injected"], True)):
        assert "replay" not in side and "clock" not in side["waiting_on"] and sides.ends(injected)[2] != LATER
