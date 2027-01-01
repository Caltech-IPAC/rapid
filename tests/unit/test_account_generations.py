"""The run account under ``[reference.generations] rule = "doubling"``, on the planner tests' synthetic tile.

Contracts (:mod:`rapidpipe.foundation.account`): an image the rule does not search is ``not_searched`` with and
without its history difference, which is ``history_only`` and never ``unaccounted``; a searched image's history
difference is counted by its search's packet set; an image waiting for a generation is told by that generation's
job, not by the earlier reference its tile has; ``generations`` counts the run's images by what the rule does
with them and the tiles by generation.
"""

from __future__ import annotations

import pytest

from rapidpipe.foundation import account, loop
from tests.unit.test_loop import stages
from tests.unit.test_loop_generations import NO_PASS, SHORT, Field, differences, key

COVERAGE = "ReferenceCoverage: short of coverage"


def told(field: Field, mine: set[int] | None = None) -> tuple[dict, dict, dict]:
    """The account's ``inputs`` and ``differences``, those not zero and no example, and its ``generations``; ``mine`` the passes
    the run took in, every one of the field's without it."""
    rows = [{"expid": k[0], "sca": k[1], "fid": k[2], "field": r["field"], "mjdobs": r["mjdobs"], "job": r["job"]}
            for k, r in field.snap.l2.items() if mine is None or k[0] // 100 in mine]
    searches = loop.image_searches(field.snap)
    got = account.completeness(field.snap.jobs, rows, field.snap, searches=searches)
    return (*({k: v for k, v in got[part].items() if v and k != "examples"} for part in ("inputs", "differences")),
            account.by_generation(rows, field.snap, searches))


def test_a_finished_tile_has_no_unaccounted_image_and_its_unsearched_ones_are_counted_with_their_reason():
    field = Field()
    field.drain()
    inputs, differences_, of = told(field)
    assert inputs == {"difference_published": 5, "not_searched": 1}
    assert differences_ == {"packet_set_published": 5, "history_only": 1}
    assert of == {"images": {"searched": 5, "waiting": 0, "not_searched": {NO_PASS: 1}}, "tiles": 1,
                  "built": {1: 1, 2: 1, 4: 1}, "newest": {4: 1}, "refused": {}}
    assert told(field, mine={1, 2})[2]["images"] == {"searched": 1, "waiting": 0, "not_searched": {NO_PASS: 1}}


def test_an_image_whose_generation_is_short_of_coverage_is_not_searched_though_it_has_no_difference():
    field = Field(days=(0.0, 3.0), size=0.05, sizes={})
    assert field.drain() == []
    inputs, differences_, of = told(field)
    assert inputs == {"not_searched": 2} and differences_ == {}
    assert of["images"]["not_searched"] == {NO_PASS: 1, SHORT: 1} and of["newest"] == {}


@pytest.mark.parametrize("state, want", [("failed", "reference_failed"), ("running", "reference_outstanding")])
def test_an_image_waiting_for_a_generation_is_told_by_that_generations_job(state, want):
    field = Field(days=(0.0, 3.0, 6.0))
    field.step()                                                         # generation 1
    for sub in field.plan()[0]:
        field.publish(sub, *(("published",) if sub["stage"] != "reference" else (state, "ToolFailed: x")))
    inputs, _, of = told(field)
    assert inputs == {"difference_published": 1, "not_searched": 1, want: 1}
    assert of["images"]["waiting"] == 1 and of["newest"] == {1: 1}


def test_a_search_that_failed_is_a_failed_difference_and_its_image_counts_as_searched():
    field = Field(days=(0.0, 3.0))
    field.step()
    (search,) = differences(field.plan()[0], "search")
    field.publish(search, "failed", "ToolFailed: x")
    inputs, _, of = told(field)
    assert inputs["difference_failed"] == 1 and of["images"]["searched"] == 1


def test_a_searched_image_with_no_packet_set_is_still_unaccounted():
    field = Field(days=(0.0, 3.0))
    field.step()
    (search,) = differences(field.plan()[0], "search")
    field.publish(search)
    assert told(field)[1] == {"unaccounted": 1}
    (packet,) = stages(field.plan()[0], "packet")
    field.publish(packet, "failed", "ToolFailed: x")
    assert told(field)[1] == {"packet_failed": 1}


def test_what_an_image_is_searched_against_reads_the_same_outside_a_pass_as_in_one():
    field = Field()
    for _ in range(4):
        counts = field.step()[1]
        assert counts["images"] is not None
        assert told(field)[2]["images"] == field.plan()[1]["images"]
    assert loop.image_searches(field.snap)[key(6)].n == 4
