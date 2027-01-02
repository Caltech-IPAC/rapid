"""The injected-score duty on a label at ``[reference.generations] rule = "doubling"``, on the real tables.

Contracts (``rapidpipe.vpo.injected_score``): what each pairing of two sides' ends makes of a pair; a pair's score is of
its searches, whether it is made before or after history differences took their bindings; a pair not searched on either
side is recorded, counted apart and in no rate; and a label's injected run is read with its delivered side handed over
(``rapidpipe.vpo.run_rows``).

The label, its passes and its planner are :mod:`tests.db.test_products_injected_generations`'s: three passes of one
exposure, a day apart, on one tile. Each container publishes here what the score reads.
"""

from __future__ import annotations

import json

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from rapidpipe.foundation import generations as g
from rapidpipe.foundation import publish
from rapidpipe.vpo import injected_score as duty_score
from rapidpipe.vpo import run_rows
from tests.db import test_products_stuck as stuck
from tests.db.foundation_helpers import source_rows, xsource_rows
from tests.db.test_products_doubling import NO_EARLIER, stem
from tests.db.test_products_injected_generations import TOOL, Sides
from tests.db.test_products_route import route  # noqa: F401 (a fixture)
from tests.db.test_products_stuck import FID, SCA, duty  # noqa: F401 (duty: a fixture)

ZERO = 31.4                                   # an image's zero point, so that DN/s are nJy
#: The one synthetic source's AB at each pass.
MAGS = {1: 24.0, 2: 22.0, 3: 21.0}
NJY = {p: 10 ** (0.4 * (ZERO - m)) for p, m in MAGS.items()}
NS = duty_score.NOT_SEARCHED


class Scored(Sides):
    """The two sides, each copy with its truth, each container publishing what the score reads."""

    def __init__(self, route, tmp_path):  # noqa: F811
        super().__init__(route, *MAGS)
        self.sql("UPDATE runs SET settings = settings || %s", (json.dumps(
            {"intake": {"limmag_nsigma": 5.0}, "difference": {"paths": {"work_subdirectory": "diff"}}}),))
        for p, mag in MAGS.items():
            path = tmp_path / f"truth-{p}.parquet"
            pq.write_table(pa.Table.from_pylist([
                {"src_id": 1, "ra": stuck.CENTRE[0], "dec": stuck.CENTRE[1], "x": 9.0, "y": 9.0, "mag_ab": mag, "mjd": 61000.0 + p,
                 "exposure": stem(p).rsplit("_", 2)[0], "sca": SCA, "kind": "new", "placement": "blank", "catalogue_version": "2"}]), path)
            self.sql("UPDATE injected_copies SET truth_url = %s WHERE file_set = %s", (path.as_uri(), stem(p)))

    def take(self, *passes: int, injected: bool) -> None:
        super().take(*passes, injected=injected)
        self.sql("UPDATE l2files SET zptmag = %s, limmag = 26", (ZERO,))

    def publish(self, job: int) -> None:
        """A container's work. A search finds the source on the injected side, and one thing elsewhere on the delivered; a
        history difference finds it a third fainter."""
        ((stage, scope, dataset, run),) = self.sql(
            "SELECT j.stage, j.scope, r.dataset, r.id FROM jobs j JOIN runs r ON r.id = j.run WHERE j.id = %s", (job,))
        inputs = self.sql("SELECT product, source_job FROM job_inputs WHERE job = %s", (job,))
        if stage == "reference":
            outputs = {"refimages": [{"rfid": job, "dataset": dataset, "field": scope["field"], "fid": FID, "filename": "r.fits",
                                      "checksum": "0" * 32, "status": 1, "nframes": 1}],
                       "refimimages": [{"rfid": job, "rid": r} for p, r in inputs if p == "l2files"]}
        else:
            key = {"dataset": dataset, "expid": scope["expid"], "sca": SCA, "fid": FID}
            ((field, mjd),) = self.sql("SELECT field, mjdobs FROM l2files WHERE dataset = %s AND expid = %s", (dataset, scope["expid"]))
        if stage == "difference":
            injected, here = run == self.run(True), {**key, "pid": job, "field": field, "mjdobs": mjd}
            outputs = {
                "diffimages": [{**key, **{f"{c}{i}": 0.0 for i in range(5) for c in ("ra", "dec")}, "pid": job, "field": field,
                                "rfid": next(r for p, r in inputs if p == "refimages"), "infobitssci": 0, "infobitsref": 0,
                                "status": 1, "filename": "d.fits"}],
                "sources": [{**source_rows(0.0, SCA, n=1)[0], **here}],
                "xsources": [{**xsource_rows(0.0, SCA, n=1)[0], **here, "ra": stuck.CENTRE[0] - (0 if injected else 0.05),
                              "dec": stuck.CENTRE[1], "isdiffpos": True, "rb": 0.9, "snrfit": 9.0,
                              "fluxfit": NJY[round(mjd - 61000)] * (0.67 if scope["purpose"] == "history" else 1.0)}]}
        elif stage == "packet":
            source = next(r for p, r in inputs if p == "sources")
            outputs = {"packets": [{**key, "source_job": source, "trigger_mjd": mjd, "band": "F184", "schema_version": "00.13",
                                    "npackets": 1, "filename": "p.avro",
                                    "index_filename": f"{self.duty.world.prefix(job, 1)}/packets.parquet"}],
                       "packet_index": [{"source_job": source, "sid": 1, "object_job": source, "aid": 1, "expid": key["expid"],
                                         "sca": SCA, "trigger_mjd": mjd, "filename": "p.avro", "byte_offset": 0, "byte_length": 1}]}
        world = self.duty.world
        world.write(job, 1, outputs)
        assert publish(world.conn, job, 1, world.prefix(job, 1))["refusal"] is None

    def to_the_end(self, history: bool) -> None:
        """Passes until nothing is in work but, without ``history``, the history differences."""
        for _ in range(20):
            self.one_pass()
            jobs = [j for j, purpose in self.sql("SELECT id, scope->>'purpose' FROM jobs WHERE stage NOT IN ('intake', 'import')"
                                                 " AND state = 'launched' ORDER BY id") if history or purpose != "history"]
            if not jobs:
                return
            for job in jobs:
                self.publish(job)
        raise AssertionError("the sides never came to rest")

    def score(self) -> dict:
        record = duty_score.Record(self.duty.world.conn)
        return duty_score.run(record, duty_score.Scorer(record), False)

    def kept(self) -> dict[int, tuple]:
        """What is kept of each pass's pair: ``(unpaired, twin_alerts, its opportunities)``."""
        rows = {int(f[8:11]): (why, alerts, []) for f, why, alerts in self.sql("SELECT file_set, unpaired, twin_alerts FROM pair_scores")}
        for f, *row in self.sql(f"SELECT file_set, {', '.join(duty_score.COLUMNS)} FROM opportunity_scores ORDER BY file_set, src_id"):
            rows[int(f[8:11])][2].append(dict(zip(duty_score.COLUMNS, row)))
        return rows

    def official(self) -> set[int]:
        return {j for j, in self.sql("SELECT job FROM diffimages_official")}


@pytest.fixture()
def sides(route, tmp_path):  # noqa: F811
    return Scored(route, tmp_path)


def _in(sides: Scored) -> Scored:
    for injected in (False, True):
        sides.take(*MAGS, injected=injected)
    return sides


def _as_searched(kept: dict[int, tuple]) -> None:
    """Pass 2 searched against pass 1, and pass 3 against passes 1 and 2; pass 1 not searched."""
    assert kept[1] == (duty_score.NEITHER, None, [])
    for p, before in ((2, NJY[1]), (3, (NJY[1] + NJY[2]) / 2)):
        why, alerts, (row,) = kept[p]
        assert why is None and alerts == [pytest.approx(0.9)] and row["outcome"] == "alerted"
        assert row["change_njy"] == pytest.approx(NJY[p] - before) and row["measured_njy"] == pytest.approx(NJY[p], rel=1e-5)


def test_a_pair_scored_before_history_took_its_bindings_scores_the_same_when_scored_again_after(sides):
    _in(sides).to_the_end(history=False)
    did = sides.score()
    assert (did["scored"], did["unpaired"], did["not_searched"], did["failing"], did["backlog"]) == (3, 0, 1, {}, 0)
    before, bound = sides.kept(), sides.official()
    _as_searched(before)
    sides.to_the_end(history=True)
    assert len(sides.official() - bound) == 4                     # passes 1 and 2 of each side: pass 2's search no more
    assert sides.score()["scored"] == 0                            # history ends no side, so nothing is owed
    sides.sql("UPDATE admissions SET changed_at = changed_at + interval '1 second'")
    assert sides.score()["scored"] == 3 and sides.kept() == before


def test_a_pair_first_scored_after_history_took_its_bindings_has_the_score_of_its_searches(sides):
    _in(sides).to_the_end(history=True)
    assert sides.score()["scored"] == 3
    _as_searched(sides.kept())


def test_what_each_pairing_of_two_ends_makes_of_a_pair(sides):
    """The table, row by row, on pass 3's pair: why it is in no rate, and whether its opportunities are kept."""
    _in(sides).to_the_end(history=True)
    sides.sql("DELETE FROM admissions WHERE file_set <> %s", (stem(3),))
    alone = f"{{}}: {NO_EARLIER}"
    table = {("finished", "finished"): (None, True), ("finished", "failed"): (None, True),
             ("finished", NS): (alone.format(duty_score.DELIVERED_ALONE), False),
             ("failed", "finished"): (duty_score.NO_TWIN, True), ("failed", "failed"): (duty_score.NO_TWIN, True),
             ("failed", NS): (duty_score.NO_TWIN, False),
             (NS, "finished"): (alone.format(duty_score.INJECTED_ALONE), True), (NS, "failed"): (duty_score.INJECTED_FAILED, True),
             (NS, NS): (duty_score.NEITHER, False)}
    assert set(table) == set(duty_score.PAIRINGS) and len(table) == len(duty_score.ENDED) ** 2
    for (delivered, injected), (why, kept) in table.items():
        sides.sql("UPDATE admissions SET state = %s, reason = %s, injected_state = %s, injected_reason = %s, changed_at = now()",
                  (delivered, NO_EARLIER if delivered == NS else None, injected, NO_EARLIER if injected == NS else None))
        did = sides.score()
        assert did["scored"] == 1 and did["failing"] == {}, (delivered, injected)
        assert did["unpaired"] == (why not in (None, duty_score.NEITHER)) and did.get("not_searched", 0) == (why == duty_score.NEITHER)
        assert (sides.kept()[3][0], bool(sides.kept()[3][2])) == (why, kept), (delivered, injected)
        pairs = duty_score.report(sides.duty.world.conn, "v2")["pairs"]
        assert (pairs["paired"], pairs.get("not_searched", 0), pairs["unscored"]["ended"]) == (why is None, why == duty_score.NEITHER, 0)


def test_an_injected_image_whose_search_failed_is_a_loss_against_the_reference_it_was_given(sides):
    _in(sides)
    while not (search := [j for j, _, s in sides.jobs("difference", True) if s["purpose"] == "search"]):
        sides.one_pass()
        for job in sides.in_work(False) + [j for j in sides.in_work(True) if j in {i for i, *_ in sides.jobs("reference", True)}]:
            sides.publish(job)
    sides.duty.end(search[0], TOOL)                                # pass 2's, the first
    sides.to_the_end(history=True)
    assert sides.ends(True)[2][0] == "failed"
    sides.score()
    why, _, (row,) = sides.kept()[2]
    assert why is None and row["outcome"] == "no_difference" and row["change_njy"] == pytest.approx(NJY[2] - NJY[1])


def test_the_printed_score_counts_the_pairs_not_searched_apart_and_in_no_rate(sides):
    _in(sides).to_the_end(history=True)
    sides.score()
    said = duty_score.report(sides.duty.world.conn, "v2")
    assert said["pairs"] == {"admitted": 3, "paired": 2, "not_searched": 1, "unpaired": {}, "unscored": {"ended": 0, "in work": 0}}
    assert said["score"]["images"] == said["score"]["recovery"]["all"]["opportunities"] == 2
    assert "3 admitted, 2 paired and scored, 1 not searched on either side, 0 unpaired, 0 unscored" in duty_score.text(said)


def test_an_injected_run_is_read_with_its_delivered_side_handed_over(sides):
    """By its own passes the image of pass 2 would wait for generation 1; its twin's failed intake ends it."""
    sides.take(1, 2, injected=True)
    sides.take(1, injected=False)
    sides.duty.end(next(j for j, _, s in sides.jobs("intake", False) if s["file"] == stem(2)), TOOL)
    sides.one_pass()
    assert sides.ends(True)[2] == (NS, g.TWIN_NOT_TAKEN_IN)
    images = run_rows.load(sides.duty.world.conn, sides.run(True))["images"]
    assert images["not_searched"].tolist() == [True, True]
