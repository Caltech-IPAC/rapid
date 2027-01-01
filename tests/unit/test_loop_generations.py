"""The planner under ``[reference.generations] rule = "doubling"``, pass after pass on a synthetic field.

Contracts (``rapidpipe.foundation.loop.plan``): a tile's generations are planned one at a time, lowest
first, each naming the binding it replaces and carrying its n and passes in its scope, and none while a
file of the selection is still to be taken in; a generation short of coverage makes no job and holds
neither the next nor the tile, and one failed otherwise holds the tile; an image is differenced against
the generation of its earlier passes and no other, waits for it, or is not searched, each counted under
``images``; a packet is planned from a search alone and names that search's reference after the tile's
official one has moved on; once a tile has nothing in work or left to build, each image that is not
searched, or whose search has its packets, and whose official difference is against another reference
gets a history difference against the official one, replacing its bindings, from which no packet is
planned; a cap leaves out the history first, then references, then packets, then searches. Under
``"once"`` the counts have no ``images`` and a handed reference is as it was; under ``"doubling"`` a pass
handed frames is refused, and one handed its delivered side (``loop.hand_over``) plans what that side made.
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
                for e in sub["expects"]:
                    assert e["binding"] == s.diff_bindings.get(k, {}).get(e["product"])
                s.against[k] = ref
                s.diff_bindings[k] = {"diffimages": 6000 + job, "sources": 7000 + job}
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


def differences(subs: list[dict], purpose: str) -> list[dict]:
    return [s for s in stages(subs, "difference") if s["scope"]["purpose"] == purpose]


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
                for subs in made for s in differences(subs, "search")}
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
    assert [s["scope"]["expid"] for subs in made for s in differences(subs, "search")] == [400, 500, 600]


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


def test_each_settled_image_gets_one_history_difference_against_the_newest_once_the_tile_has_caught_up():
    field = Field()
    made = field.drain()
    newest = field.snap.refs[FIELD, 8]
    history = [[(s["scope"]["expid"] // 100, s["scope"]["generation"], reference_of(s))
                for s in differences(subs, "history")] for subs in made]
    # Generation 4 comes in the third pass; pass 4's packets, whose search came with it, in the fourth.
    assert history == [[], [], [], [(1, 4, newest), (2, 4, newest), (3, 4, newest)], [(4, 4, newest)]]
    assert field.snap.against == {key(p): newest for p in range(1, 7)}
    subs, counts = field.plan()
    assert subs == [] and counts["history_owed"] == 0 and counts["images"] == images(5, 0, no_pass=1)
    assert len(field.snap.packets) == 5 and key(1) not in field.snap.packets


def test_an_image_gets_no_history_before_its_searchs_packets_are_official():
    field = Field(days=DAYS[:3])
    while not (subs := field.plan()[0]) or not stages(subs, "packet"):
        for sub in subs:
            field.publish(sub)
    packets = {s["scope"]["expid"]: s for s in stages(subs, "packet")}
    assert [s["scope"]["expid"] for s in differences(subs, "history")] == [100]
    field.publish(packets[200])
    field.publish(packets[300], state="failed", refusal="ToolFailed: x")
    assert [s["scope"]["expid"] for s in differences(field.plan()[0], "history")] == [100, 200]


def test_a_history_difference_in_work_or_failed_is_not_planned_again_until_the_reference_moves_on():
    field = Field(days=DAYS[:1])
    field.step()
    (history,) = field.plan()[0]
    job = field.publish(history, state="running")
    field.take_in(2, 3.0)
    assert built(field.step()[0]) == [2]
    assert [s["scope"]["expid"] for s in differences(field.plan()[0], "history")] == []    # pass 1's is in work
    next(j for j in field.snap.jobs if j["id"] == job)["state"] = "failed"
    (again,) = differences(field.plan()[0], "history")
    assert again["scope"]["expid"] == 100 and reference_of(again) == field.snap.refs[FIELD, 8]
    field.publish(again, state="failed", refusal="ToolFailed: x")
    _, counts = field.plan()
    assert differences(field.plan()[0], "history") == [] and counts["history_owed"] == 1


def test_no_history_is_planned_while_a_file_is_still_to_be_taken_in():
    field = Field(days=DAYS[:1])
    field.step()
    late = stem(7)
    subs, _ = loop.plan(field.snap, [*sorted(field.snap.published_stems), late], SEL,
                        ids={loop.stem_ids(late)["name"]: 700})
    assert [s["stage"] for s in subs] == ["intake"]


def test_an_image_given_its_history_unsearched_stays_not_searched_when_an_earlier_pass_arrives():
    field = Field(days=())
    field.take_in(3, 9.0)
    field.drain()
    assert field.snap.against == {key(3): field.snap.refs[FIELD, 8]}
    field.take_in(1, 0.0)
    field.take_in(2, 3.0)
    made = field.drain()
    assert [s for subs in made for s in differences(subs, "search") if s["scope"]["expid"] == 300] == []
    assert field.plan()[1]["images"]["not_searched"][g.ALREADY_HISTORY] == 1
    assert field.snap.against == {key(p): field.snap.refs[FIELD, 8] for p in (1, 2, 3)}


def test_a_difference_made_under_no_rule_against_the_official_reference_owes_no_history():
    field = Field(days=DAYS[:1])
    field.step()
    field.snap.diffs[key(1)] = field.snap.sources[key(1)] = 9
    field.snap.against[key(1)] = field.snap.refs[FIELD, 8]                      # reprocess's, say
    assert field.plan()[0] == []


def test_a_short_room_leaves_the_history_out_first_and_searches_take_the_differences_cap_before_it():
    two = Field(days=DAYS[:2])
    two.step()
    two.step()
    other = key(2)[0] + 50, 8, 8                                                # a second image of pass 2
    two.snap.l2[other] = {**two.snap.l2[key(2)], "stem": stem(2).replace("_0001_", "_0002_")}
    subs, counts = two.plan()
    assert [(s["stage"], s["scope"].get("purpose")) for s in subs] == [
        ("difference", "search"), ("packet", None), ("difference", "history")]
    assert counts["history_owed"] == 1
    assert two.plan(max_submissions=2)[0] == subs[:2]
    two.snap.settings = {**DOUBLING, "batch": {"max_differences_in_flight": 1}}
    cut, counts = two.plan()
    assert cut == subs[:2] and counts["deferred_differences"] == 1


def test_under_once_no_image_is_counted_and_under_doubling_handed_frames_are_refused():
    field = Field()
    with pytest.raises(ValueError, match="doubling"):
        field.plan(given={})
    side = loop.hand_over(field.snap)
    field.snap.settings = covering()
    with pytest.raises(ValueError, match="doubling"):
        field.plan(given=side)
    subs, counts = field.plan()
    assert not {"images", "history_owed"} & set(counts) and subs[0]["scope"] == {"field": FIELD, "fid": 8, "sca": 8}


def test_a_pass_handed_its_delivered_side_makes_what_that_side_made_and_nothing_of_its_own():
    delivered, field = Field(), Field()
    made = delivered.drain()
    assert field.plan(given=loop.hand_over(Field().snap))[0] == []               # nothing built there, nothing here
    side, mine = loop.hand_over(delivered.snap), []
    while subs := field.plan(given=side)[0]:
        mine.append(subs)
        for sub in subs:
            field.publish(sub)
        assert len(mine) < 20

    def scopes(passes):
        return sorted((s["stage"], str(s["scope"])) for subs in passes for s in subs)
    assert scopes(mine) == scopes(made)


def test_an_injected_image_whose_tile_has_gone_past_its_generation_is_not_searched():
    """Generation 2 was built there while 1 could not be: 1 is not built after it."""
    two = g.Generation(50, 2, frozenset(), frozenset(), official=True)
    twin = g.Search(g.SEARCH, 1, job=9)
    assert g.due_handed([1, 2], [two], lambda n: None) is None and g.due_handed([1, 2, 4], [two], lambda n: None) == 4
    assert g.search_handed(twin, [two], lambda n: None) == g.Search(g.NOT_SEARCHED, 1, reason=g.NO_SUCH_GENERATION)
    assert g.search_handed(twin, [], lambda n: None) == g.Search(g.WAITS, 1)


# The history rule ``history_needs_another_pass``, and a difference refused for its coverage.

TOO_LITTLE = "CommandExit: measured coverage 0.400000 < 0.5 of the frame, by the resampled reference"


def other_pass(field: Field) -> Field:
    reference = DOUBLING["reference"]
    field.snap.settings = {**DOUBLING, "reference": {
        **reference, "generations": {**reference["generations"], "history_needs_another_pass": True}}}
    return field


def history(made: list[list[dict]]) -> list[tuple[int, int]]:
    """Each history difference made: its image's pass and its reference's generation."""
    return [(s["scope"]["expid"] // 100, s["scope"]["generation"]) for subs in made for s in differences(subs, "history")]


def test_a_tile_seen_once_owes_no_history_once_generation_one_is_official():
    field = other_pass(Field(days=DAYS[:1]))
    assert history(field.drain()) == [] and built(field.plan()[0]) == [] and field.snap.refs
    assert field.plan()[1]["history_owed"] == 0


def test_a_second_pass_owes_both_passes_images_history_against_generation_two_alone():
    field = other_pass(Field(days=DAYS[:1]))
    made = field.drain()
    field.take_in(2, 3.0)
    assert history([*made, *field.drain()]) == [(1, 2), (2, 2)]


def test_a_generation_allowed_two_passes_with_frames_of_the_first_alone_owes_the_first_nothing():
    field = other_pass(Field(days=DAYS[:2]))
    made = []
    while subs := field.plan()[0]:
        for sub in subs:
            if sub["stage"] == "reference" and sub["scope"]["generation"] == 2:
                sub["inputs"] = [i for i in sub["inputs"] if i["product"] != "l2files" or i["key"]["expid"] == 100]
            field.publish(sub)
        made.append(subs)
    assert field.snap.generations[FIELD, 8][-1].frames == {(100, 8)} and history(made) == [(2, 2)]


def refuse(field: Field, purpose: str, passed: int) -> None:
    """Passes, all published, until that image's difference of that purpose, which is refused for its coverage."""
    for _ in range(20):
        for sub in field.plan()[0]:
            if sub["scope"].get("purpose") == purpose and sub["scope"]["expid"] == 100 * passed:
                field.publish(sub, "failed", TOO_LITTLE)
                return
            field.publish(sub)
    raise AssertionError("never planned")


def test_a_refused_search_leaves_its_image_not_searched_and_still_owed_its_history_against_a_later_generation():
    field = other_pass(Field(days=DAYS[:2]))
    refuse(field, "search", 2)
    _, counts = field.plan()
    assert counts["images"]["not_searched"] == {NO_PASS: 1, g.FRAME_NOT_COVERED: 1} and counts["failed"] == []
    made = field.drain()
    assert [s for subs in made for s in differences(subs, "search") + stages(subs, "packet")] == []
    assert history(made) == [(1, 2), (2, 2)]
    assert loop.image_searches(field.snap)[key(2)] == g.Search(g.NOT_SEARCHED, 1, reason=g.FRAME_NOT_COVERED)
    twin = loop.hand_over(field.snap).searches[loop._named(stem(2), 8)]
    assert twin.reason == g.FRAME_NOT_COVERED


def test_a_refused_search_is_not_made_again_as_history_against_the_same_reference():
    field = Field(days=DAYS[:2])                    # without the other rule: generation 1 would be tried
    field.step()
    (search,) = differences(field.plan()[0], "search")
    field.publish(search, "failed", TOO_LITTLE)
    field.snap.at = 3.4                             # pass 2 has not ended: generation 1 is the newest
    subs, counts = field.plan()
    assert history([subs]) == [(1, 1)] and differences(subs, "search") == [] and counts["history_owed"] == 1


def test_a_refused_history_is_not_planned_again_until_a_later_generation_and_leaves_the_image_as_it_was():
    field = other_pass(Field(days=DAYS[:3]))
    refuse(field, "history", 2)
    field.drain()
    searched = field.snap.packets[key(2)], field.snap.diffs[key(2)], field.snap.against[key(2)]
    subs, counts = field.plan()
    assert subs == [] and counts["failed"] == [] and counts["history_owed"] == 0
    assert loop.image_searches(field.snap)[key(2)].state == g.SEARCH and field.snap.differences[searched[1]].purpose == g.SEARCH
    for p, day in ((4, 6.0), (5, 9.0)):
        field.take_in(p, day)
    made = field.drain()
    assert (2, 4) in history(made) and field.snap.packets[key(2)] == searched[0]
