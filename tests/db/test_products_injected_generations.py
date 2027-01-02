"""The products pass works the injected side of a label at ``doubling``: it follows its delivered side.

Contracts (``rapidpipe.vpo.products``, "Under the rule doubling"; ``loop.hand_over``): every generation the delivered
side built is built on the injected side too, in order and from the same frames, however far ahead the delivered side
is; an injected image is searched against the generation of its delivered twin; a generation that cannot be built there
ends its images with a reason, and the later ones and the lane go on; history waits until the delivered side has no
generation left to build.

The label, its copies and its lanes are :mod:`tests.db.test_products_injected_lane`'s and a container's work is
:func:`tests.db.test_products_doubling.end_well`'s. Passes of one exposure each cover one tile, a day apart.
"""

from __future__ import annotations

import json

import pytest

from rapidpipe.foundation import generations as g
from tests.db.test_products_doubling import BROKEN, NO_EARLIER, end_well, stem
from tests.db.test_products_injected_lane import Lanes
from tests.db.test_products_route import route  # noqa: F401 (a fixture)
from tests.db.test_products_stuck import SEEN, duty  # noqa: F401 (duty: a fixture)

TOOL = "ToolFailed: a test"


class Sides(Lanes):
    """A label at ``doubling`` with an injected side, its images named by their pass."""

    generations = {"rule": "doubling"}

    def __init__(self, route, *passes: int):  # noqa: F811
        super().__init__(route)
        self.sql("UPDATE runs SET settings = jsonb_set(settings, '{reference,generations}', %s)", (json.dumps(self.generations),))
        for p in passes:
            self.sql("INSERT INTO arrivals (file_set, delivered, catalogue_rows, filter, program, first_seen, baseline, kept_url, mark,"
                     " rule, rule_date, marked_at) VALUES (%s, '2026-12-14', 1, 'F184', 1, %s, false, %s, 'process', 'process',"
                     " '2026-12-20', now())", (stem(p), SEEN, f"s3://kept/{stem(p)}.fits.gz"))
            self.sql("INSERT INTO injected_copies (version, file_set, delivered, state, changed_at, copy_url, truth_url, made_at)"
                     " VALUES ('2', %s, '2026-12-14', 'made', now(), %s, 't', %s)", (stem(p), f"s3://other-kept/{stem(p)}.asdf", SEEN))
        self.one_pass()

    def take(self, *passes: int, injected: bool) -> None:
        jobs = {scope["file"]: job for job, _, scope in self.jobs("intake", injected)}
        for p in passes:
            self.duty.take_in(jobs[stem(p)])
        self.sql("UPDATE l2files l SET mjdobs = 61000 + substr(j.scope->>'file', 9, 3)::int FROM jobs j WHERE j.id = l.job")

    def intake(self, p: int) -> int:
        """The injected intake of pass ``p``."""
        return next(job for job, _, scope in self.jobs("intake", True) if scope["file"] == stem(p))

    def in_work(self, injected: bool) -> list[int]:
        return [j for j, in self.sql("SELECT id FROM jobs WHERE run = %s AND stage <> 'intake' AND state = 'launched' ORDER BY id",
                                     (self.run(injected),))]

    def work(self, *injected: bool) -> dict:
        """Passes until the named sides have no job in work but intakes: each one's jobs end well between them."""
        for _ in range(20):
            did = self.one_pass()
            jobs = [j for side in injected for j in self.in_work(side)]
            if not jobs:
                return did
            for job in jobs:
                end_well(self.duty, job)
        raise AssertionError("the sides never came to rest")

    def built(self, injected: bool) -> dict[int, set]:
        """A side's generations, in the order they were made: each one's frames by pass."""
        return {scope["generation"]: {int(name[8:11]) for name, _ in self.frames(job)} for job, state, scope in
                self.jobs("reference", injected) if state == "published"}

    def differenced(self, injected: bool, purpose: str = "search") -> dict[int, set]:
        """The passes searched, or given history, each with the passes of the frames of the reference it was given."""
        return {int(file[8:11]): {int(name[8:11]) for name, _ in self.frames(reference)} for file, reference in self.sql(
            "SELECT i.scope->>'file', r.source_job FROM jobs j JOIN job_inputs r ON r.job = j.id AND r.product = 'refimages'"
            " JOIN job_inputs l ON l.job = j.id AND l.product = 'l2files' JOIN jobs i ON i.id = l.source_job"
            " WHERE j.run = %s AND j.stage = 'difference' AND j.scope->>'purpose' = %s ORDER BY j.id", (self.run(injected), purpose))}

    def ends(self, injected: bool) -> dict[int, tuple]:
        c = "injected_" if injected else ""
        return {int(f[8:11]): (s, r) for f, s, r in self.sql(f"SELECT file_set, {c}state, {c}reason FROM admissions ORDER BY 1")}


@pytest.fixture()
def sides(route):  # noqa: F811
    return lambda *passes: Sides(route, *passes)


def test_generations_one_and_two_reached_before_the_injected_side_has_either_are_both_built_there_in_order(sides):
    lanes = sides(1, 2, 3)
    lanes.take(1, 2, 3, injected=False)
    lanes.work(False)                                             # the delivered side to its end, the injected with no frame
    assert lanes.built(False) == {1: {1}, 2: {1, 2}} and lanes.jobs("reference", True) == []
    lanes.take(3, injected=True)
    did = lanes.one_pass()["injected"]                            # its twin was searched against generation 2
    assert lanes.ends(True)[3][0] == "waiting" and stem(1).rsplit("_", 2)[0] in lanes.ends(True)[3][1]
    assert did["images"]["waiting"] == 1 and did["references"]["held"] == 1

    lanes.take(1, 2, injected=True)
    lanes.one_pass()
    assert [s["generation"] for *_, s in lanes.jobs("reference", True)] == [1]     # one at a time
    did = lanes.work(True)["injected"]
    assert list(lanes.built(True).items()) == [(1, {1}), (2, {1, 2})]
    assert lanes.differenced(True) == lanes.differenced(False) == {2: {1}, 3: {1, 2}}
    assert lanes.differenced(True, "history") == lanes.differenced(False, "history") == {1: {1, 2}, 2: {1, 2}}
    assert lanes.ends(True) == lanes.ends(False) == {1: ("not searched", NO_EARLIER), 2: ("finished", None), 3: ("finished", None)}
    assert did["images"] == {"searched": 2, "waiting": 0, "not_searched": {NO_EARLIER: 1}}
    assert did["history"] == {"owed": 0, "in_work": 0, "failed": 0} and did["backlog"] == did["outstanding"] == 0


def test_a_generation_with_a_frame_whose_intake_failed_for_good_is_passed_over_and_its_images_end(sides):
    """Pass 2's injected intake fails: generation 2, pass 3's, is of passes 1 and 2."""
    lanes = sides(1, 2, 3)
    lanes.take(1, 2, 3, injected=False)
    lanes.take(1, 3, injected=True)
    lanes.duty.end(lanes.intake(2), TOOL)
    did = lanes.work(False, True)["injected"]
    assert lanes.built(True) == {1: {1}} and lanes.differenced(True) == {}
    ends = lanes.ends(True)
    assert ends[3] == ("not searched", g.FRAME_LOST) and ends[2][0] == "failed" and ends[1] == ("not searched", NO_EARLIER)
    assert did["backlog"] == did["outstanding"] == did["history"]["owed"] == 0 and did["references"]["held"] == 0
    assert lanes.differenced(True, "history") == {1: {1}, 3: {1}}   # against its own newest
    assert {s for s, _ in lanes.ends(False).values()} == {"finished", "not searched"}


def test_a_frame_whose_intake_is_still_owed_its_other_try_is_waited_for(sides):
    lanes = sides(1, 2)
    lanes.take(1, 2, injected=False)
    lanes.take(2, injected=True)
    lanes.work(False)
    lanes.duty.end(lanes.intake(1), BROKEN)
    did = lanes.one_pass(ceiling=0)["injected"]             # no room for the other try
    assert did["retried"] == [] and lanes.ends(True)[2][0] == "waiting"
    assert [r["job"] for r in lanes.one_pass()["injected"]["retried"]] == [lanes.intake(1)]
    lanes.take(1, injected=True)
    lanes.work(True)
    assert lanes.differenced(True) == {2: {1}} and lanes.ends(True)[2][0] == "finished"


@pytest.mark.parametrize("refusal, end", [("CommandExit: measured coverage 0.4812 < 0.5", ("not searched", g.SHORT_OF_COVERAGE)),
                                          (TOOL, ("failed", None))])
def test_a_handed_generation_whose_job_fails_there_ends_its_images_and_waits_for_nothing(sides, refusal, end):
    lanes = sides(1, 2)
    lanes.take(1, 2, injected=False)
    lanes.work(False)
    lanes.take(1, 2, injected=True)
    lanes.one_pass()
    ((first, *_),) = lanes.jobs("reference", True)
    lanes.duty.end(first, refusal)
    did = lanes.work(True)["injected"]
    state, reason = lanes.ends(True)[2]
    assert state == end[0] and (reason == end[1] if end[1] else TOOL in reason) and did["backlog"] == 0
    # refused, it is passed over and the next is built; failed, it holds the tile
    assert lanes.built(True) == ({2: {1, 2}} if end[1] else {})


@pytest.mark.parametrize("lost", ["its intake", "its reference"])
def test_an_image_whose_delivered_twin_can_have_no_search_ends_with_the_reason(sides, lost):
    lanes = sides(1, 2)
    lanes.take(1, 2, injected=True)
    lanes.take(*((1,) if lost == "its intake" else (1, 2)), injected=False)
    if lost == "its intake":
        lanes.duty.end(next(j for j, _, s in lanes.jobs("intake", False) if s["file"] == stem(2)), TOOL)
    lanes.one_pass()
    if lost == "its reference":
        assert lanes.ends(True)[2][0] == "waiting"
        lanes.duty.end(lanes.jobs("reference", False)[0][0], TOOL)
        lanes.one_pass()
    else:
        lanes.work(False, True)
    assert lanes.ends(False)[2][0] == "failed"
    assert lanes.ends(True)[2] == ("not searched", g.TWIN_NOT_TAKEN_IN if lost == "its intake" else g.TWINS_REFERENCE_FAILED)


def test_no_history_is_made_there_while_the_delivered_side_may_build_another_generation(sides):
    lanes = sides(1, 2)
    lanes.take(1, 2, injected=False)
    lanes.take(1, 2, injected=True)
    lanes.one_pass()
    end_well(lanes.duty, lanes.in_work(False)[0])                  # generation 1; the next pass plans 2
    for _ in range(2):
        lanes.one_pass()
        for job in lanes.in_work(True):
            end_well(lanes.duty, job)
    assert lanes.built(True) == {1: {1}} and lanes.ends(False)[1][0] == "not searched"
    lanes.one_pass()
    assert lanes.differenced(True, "history") == {}
    lanes.work(False, True)
    assert lanes.differenced(True, "history") == {1: {1, 2}, 2: {1, 2}}
