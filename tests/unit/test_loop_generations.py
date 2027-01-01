"""The planner under ``[reference.generations] rule = "doubling"``, pass after pass on a synthetic field.

Contracts (``rapidpipe.foundation.loop.plan``): a tile's generations are planned one at a time, lowest
first, each naming the binding it replaces and carrying its n and passes in its scope, and none while a
file of the selection is still to be taken in; a generation short of coverage makes no job and holds
neither the next nor the tile, and one failed otherwise holds the tile; an image is differenced against
the generation of its earlier passes and no other, waits for it, or is not searched, each counted under
``images``; a packet is planned from a search alone and names that search's reference after the tile's
official one has moved on; a cap leaves out references first, then packets, then searches. Under
``"once"`` the counts have no ``images`` and a handed reference is as it was; under ``"doubling"`` a pass
handed frames is refused.
"""

from __future__ import annotations

import dataclasses

import pytest

from rapidpipe.foundation import generations as g
from rapidpipe.foundation import loop
from tests.unit.test_loop import CENTRE, FIELD, SEL, covering, sky_row, snap, stages

NO_PASS, SHORT = g.NO_EARLIER_PASS, g.SHORT_OF_COVERAGE
DOUBLING = {**covering(), "reference": {**covering()["reference"], "generations": {"rule": "doubling"}}}
#: Six passes' days: the second and third an hour apart, the others days.
DAYS = (0.0, 3.0, 3.0 + 1 / 24, 6.0, 9.0, 12.0)


def stem(p: int) -> str:
    return f"r0104305{p:03d}001004001_0001_wfi08_f146"


def key(p: int) -> tuple[int, int, int]:
    return 100 * p, 8, 8


class Field:
    """One tile met by one frame a pass; :meth:`step` plans a pass and publishes all it submitted."""

    def __init__(self, days=DAYS, size: float = 0.3, sizes: dict[int, float] = {}):
        self.snap = snap(settings=DOUBLING, at=100.0, jobs=[])
        self.next = 1000
        for p, day in enumerate(days, 1):
            self.take_in(p, day, sizes.get(p, size))

    def take_in(self, p: int, day: float, size: float = 0.3) -> None:
        self.snap.l2[key(p)] = {**sky_row(*CENTRE, day, p, size=size), "stem": stem(p)}
        self.snap.published_stems.add(stem(p))

    def plan(self, **kw) -> tuple[list[dict], dict]:
        return loop.plan(self.snap, sorted(self.snap.published_stems), SEL, **kw)

    def publish(self, sub: dict, state: str = "published", refusal: str | None = None) -> int:
        """Record the job and, when published, bind what it expects, as the publisher does."""
        s, job, scope = self.snap, self.next, sub["scope"]
        self.next += 1
        row = {"id": job, "stage": sub["stage"], "state": state, "scope": scope, "refusal": refusal}
        s.jobs.append(row)
        frames = frozenset((i["key"]["expid"], i["key"]["sca"]) for i in sub["inputs"] if i["product"] == "l2files")
        if sub["stage"] == "reference":
            tile = scope["field"], scope["fid"]
            refused = loop.coverage_refused(row)
            if state == "published" or refused:
                if state == "published":
                    assert sub["expects"][0]["binding"] == s.ref_bindings.get(tile)
                    s.refs[tile], s.ref_bindings[tile] = job, 5000 + job
                before = [dataclasses.replace(x, official=x.official and refused) for x in s.generations.get(tile, [])]
                s.generations[tile] = [*before, g.Generation(job, *g.scope_generation(scope), frames, not refused, refused)]
            return job
        k = scope["expid"], scope["sca"], scope["fid"]
        if sub["stage"] == "difference":
            (ref,) = [i["source_job"] for i in sub["inputs"] if i["product"] == "refimages"]
            s.differences[job] = g.scope_difference(scope, ref)
        if state == "published":
            for product in [e["product"] for e in sub["expects"]]:
                {"diffimages": s.diffs, "sources": s.sources, "packets": s.packets}[product][k] = job
        return job

    def step(self) -> tuple[list[dict], dict]:
        subs, counts = self.plan()
        for sub in subs:
            self.publish(sub)
        return subs, counts

    def drain(self) -> list[list[dict]]:
        made = []
        while subs := self.step()[0]:
            made.append(subs)
            assert len(made) < 20
        return made


def built(subs: list[dict]) -> list[int]:
    return [s["scope"]["generation"] for s in stages(subs, "reference")]


def reference_of(sub: dict) -> int:
    (ref,) = [i["source_job"] for i in sub["inputs"] if i["product"] == "refimages"]
    return ref


def images(searched: int, waiting: int, **not_searched: int) -> dict:
    return {"searched": searched, "waiting": waiting,
            "not_searched": {{"no_pass": NO_PASS, "short": SHORT}[k]: n for k, n in not_searched.items()}}


def test_a_six_pass_tile_builds_one_two_four_in_turn_and_searches_each_pass_against_its_own():
    field = Field()
    subs, counts = field.plan()
    assert [s["stage"] for s in subs] == ["reference"] and counts["images"] == images(0, 5, no_pass=1)
    assert subs[0]["scope"] == {"field": FIELD, "fid": 8, "sca": 8, "generation": 1, "passes": [[1043, 5, 1]]}

    made = field.drain()
    assert [built(subs) for subs in made] == [[1], [2], [4], [], []]
    frames = [[i["source_job"] for i in s["inputs"] if i["product"] == "l2files"]
              for subs in made for s in stages(subs, "reference")]
    assert frames == [[1], [1, 2], [1, 2, 3, 4]]
    job_of = {x.n: x.job for x in field.snap.generations[FIELD, 8]}
    searched = {s["scope"]["expid"] // 100: (s["scope"]["purpose"], s["scope"]["generation"], reference_of(s))
                for subs in made for s in stages(subs, "difference")}
    assert searched == {p: ("search", n, job_of[n]) for p, n in ((2, 1), (3, 1), (4, 2), (5, 4), (6, 4))}
    # Each packet names its search's reference, whatever the official one was when it was planned.
    packets = {s["scope"]["expid"] // 100: reference_of(s) for subs in made for s in stages(subs, "packet")}
    assert packets == {p: job for p, (_, _, job) in searched.items()}
    subs, counts = field.plan()
    assert subs == [] and counts["images"] == images(5, 0, no_pass=1) and counts["held"] == []


def test_a_tile_has_one_reference_job_in_work_and_its_searches_go_on_beside_it():
    field = Field()
    field.step()
    two, search = stages(field.plan()[0], "reference")[0], stages(field.plan()[0], "difference")
    field.publish(two, state="running")
    assert [s["scope"]["expid"] for s in search] == [200, 300]
    subs, counts = field.step()
    assert stages(subs, "reference") == [] and len(stages(subs, "difference")) == 2
    assert counts["images"] == images(2, 3, no_pass=1)


def test_a_generation_failed_otherwise_holds_the_tile_and_one_refused_for_coverage_does_not():
    field = Field()
    field.publish(field.plan()[0][0], state="failed", refusal="ToolFailed: awaicgen")
    subs, counts = field.plan()
    assert subs == [] and counts["images"] == images(0, 5, no_pass=1)

    field = Field()
    field.publish(field.plan()[0][0], state="failed", refusal="CommandExit: measured coverage 0.3 < 0.5")
    subs, counts = field.plan()
    assert built(subs) == [2] and counts["images"] == images(0, 3, no_pass=1, short=2)


def test_a_generation_short_by_the_planners_estimate_makes_no_job_and_the_next_is_built():
    field = Field(sizes={1: 0.05})
    subs, counts = field.plan()
    assert built(subs) == [2] and counts["images"] == images(0, 3, no_pass=1, short=2)
    made = [subs for subs in field.drain()]
    assert [s["scope"]["expid"] for subs in made for s in stages(subs, "difference")] == [400, 500, 600]


def test_no_generation_is_planned_while_a_file_is_still_to_be_taken_in_but_for_one_whose_psf_failed():
    field, late = Field(), stem(7)
    listed = [*sorted(field.snap.published_stems), late]
    ids = {loop.stem_ids(late)["name"]: 700}
    subs, _ = loop.plan(field.snap, listed, SEL, ids=ids)
    assert [s["stage"] for s in subs] == ["intake"]
    field.snap.psfs.clear()
    assert [s["stage"] for s in loop.plan(field.snap, listed, SEL, ids=ids)[0]] == ["psf"]
    field.snap.jobs.append({"id": 1, "stage": "psf", "state": "failed", "refusal": "x",
                            "scope": {"dataset": "r00342", "file": late}})
    assert built(loop.plan(field.snap, listed, SEL, ids=ids)[0]) == [1]


def test_a_pass_is_not_closed_until_it_has_been_quiet_on_the_snapshots_clock():
    field = Field(days=(0.0, 3.0))
    field.snap.at = 0.4
    assert field.plan()[0] == []
    field.snap.at = 0.6
    assert built(field.plan()[0]) == [1]


def test_a_short_room_keeps_searches_then_packets_then_references():
    field = Field()
    field.step()                                            # generation 1
    field.publish(stages(field.plan()[0], "difference")[0])  # pass 2's search, its packet due
    subs, _ = field.plan()
    assert [s["stage"] for s in subs] == ["difference", "packet", "reference"]
    for room in (1, 2):
        cut, counts = field.plan(max_submissions=room)
        assert cut == subs[:room] and counts["deferred"] == 3 - room


def test_no_packet_is_planned_from_a_difference_that_is_no_search():
    field = Field(days=DAYS[:2])
    field.step()
    field.step()
    (search,) = field.snap.differences
    assert [s["stage"] for s in field.plan()[0]].count("packet") == 1
    for other in (dataclasses.replace(field.snap.differences[search], purpose=g.HISTORY), None):
        field.snap.differences = {search: other} if other else {}
        assert stages(field.plan()[0], "packet") == []


def test_under_once_no_image_is_counted_and_under_doubling_handed_frames_are_refused():
    field = Field()
    with pytest.raises(ValueError, match="doubling"):
        field.plan(given={})
    field.snap.settings = covering()
    subs, counts = field.plan()
    assert "images" not in counts and subs[0]["scope"] == {"field": FIELD, "fid": 8, "sca": 8}
