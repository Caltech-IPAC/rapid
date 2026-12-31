"""The injected-score duty on the real tables: each pair of images of a label scored once both its sides have ended,
again when a side tried again ends, and the command that prints what the scores say.

The label, its passes and its containers are :mod:`tests.db.test_products_injected_lane`'s; the difference and packet
containers' work is done here, through the real publisher, and each copy's truth is a file.
"""

from __future__ import annotations

import datetime
import json

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from rapidpipe.cli import main as cli
from rapidpipe.foundation import publish
from rapidpipe.vpo import injected_score, products
from tests.db import test_products_stuck as stuck
from tests.db.foundation_helpers import source_rows, xsource_rows
from tests.db.test_products_injected_lane import Lanes, copy_url, exposure
from tests.db.test_products_route import route  # noqa: F401 (a fixture)
from tests.db.test_products_stuck import FID, SCA, duty, stem  # noqa: F401 (duty: a fixture)

ZERO = 31.4                                   # an image's zero point, so that DN/s are nJy
TOOL = "ToolFailed: a test"
#: The synthetic sources by id: where, off the images' centre in degrees, and AB at image 1 and at image 2, None when absent.
STEADY, NEW, FAINT = 1, 2, 3
SOURCES = {STEADY: ("steady", 0.00, {1: 22.0, 2: 22.0}), NEW: ("new", 0.01, {1: None, 2: 22.0}),
           FAINT: ("new", 0.02, {1: None, 2: 26.0})}


class Pairs(Lanes):
    """The label ``v2`` of two images of one field, each with its copy's truth, worked to any end on either side."""

    def __init__(self, route, tmp_path):  # noqa: F811
        super().__init__(route)
        self.sql("UPDATE runs SET settings = settings || %s", (json.dumps(
            {"intake": {"limmag_nsigma": 5.0}, "difference": {"paths": {"work_subdirectory": "diff"}}}),))
        for n in (1, 2):
            route.arrive(n)
            self.copy(n)
            path = tmp_path / f"truth-{n}.parquet"
            pq.write_table(pa.Table.from_pylist([
                {"src_id": i, "ra": stuck.CENTRE[0] + off, "dec": stuck.CENTRE[1], "x": 9.0, "y": 9.0, "mag_ab": mags[n],
                 "exposure": exposure(n), "sca": SCA, "mjd": 61000.0 + n, "kind": kind, "placement": "blank", "catalogue_version": "2"}
                for i, (kind, off, mags) in SOURCES.items()]), path)
            self.sql("UPDATE injected_copies SET truth_url = %s WHERE file_set = %s", (path.as_uri(), stem(n)))
        self.one_pass()
        for side in (False, True):
            self.take_in(1, 2, injected=side)
        self.sql("UPDATE l2files SET zptmag = %s, limmag = 25", (ZERO,))
        self.one_pass()
        self.build(injected=False)
        self.one_pass()
        self.build(injected=True)
        self.one_pass()                                                   # every difference is submitted

    def _job(self, stage: str, n: int, injected: bool) -> tuple[int, dict]:
        """The image's latest job of a stage, and its key."""
        ((expid,),) = self.sql("SELECT x.expid FROM exposure_ids x JOIN runs r ON r.dataset = x.dataset WHERE r.id = %s AND x.name = %s",
                               (self.run(injected), exposure(n)))
        job = [j for j, _, scope in self.jobs(stage, injected) if int(scope["expid"]) == expid][-1]
        return job, {"dataset": "v2+injected" if injected else "v2", "expid": expid, "sca": SCA, "fid": FID}

    def fail(self, n: int, injected: bool, stage: str = "difference") -> int:
        job, _ = self._job(stage, n, injected)
        self.duty.end(job, TOOL)
        return job

    def finish(self, n: int, injected: bool, found: tuple = (), attempt: int = 1) -> None:
        """The image's difference and packet containers end well: ``found``, detections ``(source, AB, rb)`` at a synthetic
        source or, for None, at none, each with an alert."""
        job, key = self._job("difference", n, injected)
        ((field, rfid),) = self.sql("SELECT field, rfid FROM refimages WHERE dataset = %s", (key["dataset"],))
        here = {**key, "pid": job, "field": field, "mjdobs": 61000.0}
        corner = {f"{c}{i}": 0.0 for i in range(5) for c in ("ra", "dec")}
        blank = xsource_rows(0.0, SCA, n=1)[0]
        rows = [{**blank, **here, "xsid": i, "num": i, "isdiffpos": True, "rb": rb, "snrfit": 9.0, "fluxfit": 10 ** (0.4 * (ZERO - mag)),
                 "ra": stuck.CENTRE[0] + (SOURCES[at][1] if at else -0.05), "dec": stuck.CENTRE[1]} for i, (at, mag, rb) in enumerate(found, 1)]
        self._publish(job, attempt, {
            "diffimages": [{**key, "pid": job, "rfid": rfid, "field": field, "infobitssci": 0, "infobitsref": 0, "status": 1,
                            "filename": "d.fits", **corner}],
            "sources": [{**r, **here} for r in source_rows(0.0, SCA, n=1)], "xsources": rows or [{**blank, **here, "ra": 1.0}]})
        self.one_pass()
        packet, _ = self._job("packet", n, injected)
        url = self.duty.world.prefix(packet, 1)
        index = [{"source_job": job, "sid": r["xsid"], "object_job": job, "aid": r["xsid"], "expid": key["expid"], "sca": SCA,
                  "trigger_mjd": 61000.0, "filename": "p.avro", "byte_offset": 0, "byte_length": 1} for r in rows]
        self._publish(packet, 1, {
            "packets": [{**key, "source_job": job, "trigger_mjd": 61000.0, "band": "F184", "schema_version": "00.12",
                         "npackets": len(index), "filename": "p.avro", "index_filename": f"{url}/packets.parquet"}],
            **({"packet_index": index} if index else {})})

    def _publish(self, job: int, attempt: int, tables: dict) -> None:
        self.duty.world.write(job, attempt, tables)
        assert publish(self.duty.world.conn, job, attempt, self.duty.world.prefix(job, attempt))["refusal"] is None

    def score(self, **how) -> dict:
        record = injected_score.Record(self.duty.world.conn)
        return injected_score.run(record, injected_score.Scorer(record), how.pop("dry", False), **how)

    def rows(self, n: int) -> dict[int, tuple]:
        """The image's opportunities: ``{source: (outcome, detected, alerted, control)}``."""
        return {i: rest for i, *rest in self.sql("SELECT src_id, outcome, detected, alerted, control FROM opportunity_scores"
                                                 " WHERE label = 'v2' AND file_set = %s ORDER BY 1", (stem(n),))}

    def pair(self, n: int) -> tuple | None:
        found = self.sql("SELECT unpaired, twin_alerts FROM pair_scores WHERE label = 'v2' AND file_set = %s", (stem(n),))
        return found[0] if found else None

    def report(self) -> dict:
        return injected_score.report(self.duty.world.conn, "v2")


@pytest.fixture()
def pairs(route, tmp_path):  # noqa: F811
    return Pairs(route, tmp_path)


LOST = ["no_difference", False, False]


def test_a_pair_is_scored_once_both_its_sides_have_ended_and_not_before_and_only_once(pairs):
    pairs.finish(2, injected=True, found=((NEW, 22.7, 0.9), (STEADY, 22.0, 0.2)))
    pairs.one_pass()
    assert pairs.score()["scored"] == 0 and pairs.pair(2) is None                     # its delivered side is in work
    pairs.finish(2, injected=False, found=((None, 21.0, 0.5), (None, 21.0, None)))
    pairs.one_pass()
    assert pairs.score(dry=True)["would_score"] == 1 and pairs.pair(2) is None
    did = pairs.score()
    assert (did["scored"], did["unpaired"], did["opportunities"], did["failing"], did["backlog"]) == (1, 0, 3, {}, 0)
    assert pairs.pair(2) == (None, [0.5, None]) and pairs.pair(1) is None
    rows = pairs.rows(2)
    assert rows[NEW] == ["alerted", True, True, False] and rows[STEADY] == ["alerted", True, True, True]
    assert rows[FAINT][1:] == [False, False, True]                                      # within the image's noise: nothing to find
    ((change, measured, rb),) = pairs.sql("SELECT change_njy, measured_njy, rb FROM opportunity_scores WHERE src_id = %s", (NEW,))
    # The reference holds it in one of its two frames, so half its light is expected and found.
    assert change == pytest.approx(10 ** (0.4 * (ZERO - 22.0)) / 2) and measured == pytest.approx(change, rel=0.06)
    assert rb == pytest.approx(0.9)
    assert pairs.score()["scored"] == 0


def test_an_image_that_failed_on_the_injected_side_loses_every_opportunity_and_is_paired(pairs):
    pairs.fail(2, injected=True)
    pairs.finish(2, injected=False)
    pairs.one_pass()
    assert pairs.score()["scored"] == 1 and pairs.pair(2) == (None, [])
    assert {i: r[:3] for i, r in pairs.rows(2).items()} == {i: LOST for i in SOURCES}
    assert pairs.report()["score"]["recovery"]["all"]["opportunities"] == 1


def test_a_pair_whose_delivered_side_failed_is_unpaired_and_counts_in_no_rate(pairs):
    for n in (1, 2):
        pairs.finish(n, injected=True, found=((NEW, 22.7, 0.9),) if n == 2 else ())
    pairs.finish(1, injected=False)
    pairs.fail(2, injected=False)
    pairs.one_pass()
    did = pairs.score()
    assert (did["scored"], did["unpaired"]) == (2, 1) and pairs.pair(2) == (injected_score.NO_TWIN, None)
    said = pairs.report()
    assert said["pairs"] == {"admitted": 2, "paired": 1, "unpaired": {injected_score.NO_TWIN: 1}, "unscored": {"ended": 0, "in work": 0}}
    assert said["score"]["images"] == 1 and said["score"]["recovery"]["all"]["detected"] == 0


@pytest.mark.parametrize("injected", [True, False], ids=["the injected side", "the delivered side"])
def test_a_pair_is_scored_again_and_its_rows_replaced_when_a_failed_side_tried_again_ends(route, pairs, injected):  # noqa: F811
    found = ((NEW, 22.7, 0.9),)
    job = pairs.fail(2, injected=injected)
    pairs.finish(2, injected=not injected, found=() if injected else found)
    pairs.one_pass()
    assert pairs.score()["scored"] == 1
    before = pairs.pair(2)
    assert before == ((None, []) if injected else (injected_score.NO_TWIN, None))
    assert pairs.rows(2)[NEW][:3] == (LOST if injected else ["alerted", True, True])

    products.retry_run(route.record, route.planner, stuck.BOUNDS, pairs.run(injected), [job], False)
    pairs.one_pass()
    assert pairs.score()["scored"] == 0 and pairs.pair(2) == before                    # in work again: the old score stands,
    assert pairs.report()["pairs"]["unscored"] == {"ended": 0, "in work": 2}            # and is in no figure
    pairs.finish(2, injected=injected, found=found if injected else (), attempt=1)
    pairs.one_pass()
    did = pairs.score()
    assert (did["scored"], did["unpaired"], did["backlog"]) == (1, 0, 0) and pairs.pair(2) == (None, [])
    assert pairs.rows(2)[NEW][:3] == ["alerted", True, True] and len(pairs.rows(2)) == len(SOURCES)
    assert pairs.sql("SELECT count(*) FROM pair_scores") == [(1,)]


def test_a_pair_that_cannot_be_scored_is_named_holds_no_other_and_stays_in_the_backlog(pairs, tmp_path):
    for n in (1, 2):
        for side in (True, False):
            pairs.finish(n, injected=side)
    pairs.one_pass()
    pairs.sql("UPDATE injected_copies SET truth_url = NULL, state = 'failed', copy_url = NULL, made_at = NULL WHERE file_set = %s", (stem(1),))
    late = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=5)
    did = pairs.score(now=late)
    assert (did["scored"], did["backlog"], did["oldest_hours"]) == (1, 1, 5.0)
    assert did["failing"]["count"] == 1 and "no truth" in did["failing"]["reasons"][0]["reason"] and pairs.pair(2) is not None


def test_a_pass_starts_no_pair_once_its_time_is_gone(pairs):
    for side in (True, False):
        pairs.finish(2, injected=side)
    pairs.one_pass()
    assert (pairs.score(seconds=0)["scored"], pairs.score()["scored"]) == (0, 1)


def test_a_record_with_no_injected_side_owes_nothing(route):  # noqa: F811
    route.arrive(1)
    route.one_pass()
    record = injected_score.Record(route.duty.world.conn)
    assert injected_score.run(record, None, False) == {"scored": 0, "unpaired": 0, "opportunities": 0, "failing": {}, "backlog": 0,
                                                       "oldest_hours": None}


def test_the_command_prints_a_labels_score_and_refuses_a_label_without_one(pairs, capsys):
    for side in (True, False):
        pairs.finish(2, injected=side, found=((NEW, 22.7, 0.9),) if side else ((None, 21.0, 0.5),))
    pairs.one_pass()
    pairs.score()
    capsys.readouterr()
    assert cli.main(["vpo", "score", "v2"]) == 0
    printed = capsys.readouterr().out
    assert "score of v2" in printed and "1 paired and scored" in printed and "1.0 alerts an image" in printed
    assert cli.main(["vpo", "score", "v2", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["score"]["recovery"]["all"]["alerted"] == 1
    assert cli.main(["vpo", "score", "v1"]) == cli.main(["vpo", "score", "v7"]) == 65
    said = capsys.readouterr()
    assert said.out == "" and "v1 has no injected side" in said.err and "no label v7" in said.err


def test_the_markers_move_prints_the_score_of_the_new_label_and_of_the_one_it_replaces(route, pairs, capsys, monkeypatch):  # noqa: F811
    for n in (1, 2):
        for side in (True, False):
            pairs.finish(n, injected=side)
    pairs.one_pass()
    pairs.score()
    monkeypatch.setattr(products, "_connections", lambda store: ({"topic": {"name": "t"}}, route.planner.connect, route.planner))

    def current(label: str) -> tuple[dict, str]:
        capsys.readouterr()
        assert cli.main(["vpo", "current", label, "--topic", "none", "--why", "a test", "--root", "/nonexistent"]) == 0
        line, _, rest = capsys.readouterr().out.partition("\n")
        return json.loads(line), rest
    route.candidate("v3", injected="2")
    made, printed = current("v3")
    assert (made["current"], made["retired"]) == ("v3", "v2")
    assert "score of v3" in printed and "score of v2" in printed and "2 paired and scored" in printed
    route.candidate("v4", injected="none")
    _, printed = current("v4")
    assert "score of v3" in printed and "score of v4" not in printed
    assert route.labels()["v4"] == "current"
    route.candidate("v5")
    monkeypatch.setattr(injected_score, "report", lambda *a: 1 / 0)                    # it decides nothing, broken or not
    assert "not read (ZeroDivisionError" in current("v5")[1] and route.labels()["v5"] == "current"
