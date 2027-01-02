"""The products pass works a label whose run builds its references in generations, through each state of its images.

Contracts (``rapidpipe.vpo.products``, "Under the rule doubling"): an image the planner does not search is ``not
searched``, an end, and one whose generation is not built is ``waiting``; the pass gives the planner's counts of both
and of history; history changes no image's state; a failed job history waits on is tried again once; and
``database/2027-01-01-admissions-not-searched.sql`` widens an older database's two checks to ``schema.sql``'s.

The duty, its database and its Batch are :mod:`tests.db.test_products_stuck`'s; a container's work is done by the test
through the real publisher. Three passes of one exposure each cover one tile, a day apart.
"""

from __future__ import annotations

import contextlib
from pathlib import Path

import pytest

from rapidpipe.foundation import publish
from rapidpipe.foundation.generations import FRAME_NOT_COVERED
from tests.db.test_products_stuck import FID, SCA, SEEN, Duty, duty  # noqa: F401 (duty: a fixture)

BROKEN = "IncompleteReadError: a broken read"
NO_EARLIER = "no earlier pass"
SCRIPT = Path(__file__).resolve().parents[2] / "database" / "2027-01-01-admissions-not-searched.sql"


def stem(p: int) -> str:
    return f"r0034201{p:03d}001004001_0001_wfi{SCA:02d}_f184"


def end_well(duty: Duty, job: int) -> None:
    """A reference's, difference's or packet's container: what its stage writes, published."""
    ((stage, scope, dataset),) = duty.sql("SELECT j.stage, j.scope, r.dataset FROM jobs j JOIN runs r ON r.id = j.run WHERE j.id = %s", (job,))
    if stage == "reference":
        outputs = {"refimages": [{"dataset": dataset, "field": scope["field"], "fid": FID, "filename": "r.fits",
                                  "checksum": "0" * 32, "status": 1, "nframes": 1}]}
    else:
        ((rid, field, mjd, ra, dec),) = duty.sql("SELECT rid, field, mjdobs, ra0, dec0 FROM l2files WHERE dataset = %s AND expid = %s",
                                                (dataset, scope["expid"]))
        key = {"dataset": dataset, "expid": scope["expid"], "sca": SCA, "fid": FID}
        corners = {f"{a}{i}": v for i in range(5) for a, v in (("ra", ra), ("dec", dec))}
    if stage == "difference":
        outputs = {"diffimages": [{**key, **corners, "rid": rid, "field": field, "jd": 2460000.5, "infobitssci": 0, "infobitsref": 0,
                                   "status": 1, "filename": "d.fits"}],
                   "sources": [{"sid": 1, **key, "pid": scope["expid"], "id": 1, "field": field, "hp6": 0, "hp9": 0, "mjdobs": mjd,
                                "ra": ra, "dec": dec, "xfit": 1.0, "yfit": 1.0, "xerr": 0.1, "yerr": 0.1, "fluxfit": 100.0,
                                "fluxerr": 1.0, "flags": 0, "qfit": 0.0, "cfit": 0.0, "npixfit": 9, "sharpness": 0.5,
                                "roundness1": 0.0, "roundness2": 0.0, "peak": 10.0}]}
    elif stage == "packet":
        ((source,),) = duty.sql("SELECT source_job FROM job_inputs WHERE job = %s AND product = 'sources'", (job,))
        outputs = {"packets": [{**key, "source_job": source, "trigger_mjd": mjd, "band": "F184", "schema_version": "00.13",
                                "npackets": 0, "filename": "p.avro", "index_filename": "p.parquet"}]}
    world = duty.world
    world.write(job, 1, outputs)
    assert publish(world.conn, job, 1, world.prefix(job, 1))["refusal"] is None


class Passes:
    """The duty's label at ``doubling``, its images named by their pass."""

    def __init__(self, duty: Duty):  # noqa: F811
        connect = duty.connect

        @contextlib.contextmanager
        def closing():
            """A connection closed with its block, as the duty's are: a pass opens several."""
            with contextlib.closing(connect()) as conn:
                yield conn
        duty.connect = closing
        self.duty, self.sql, self.one_pass = duty, duty.sql, duty.one_pass
        self.sql("UPDATE runs SET settings = jsonb_set(settings, '{reference,generations}', '{\"rule\": \"doubling\"}')")

    def taken_in(self, *passes: int) -> dict:
        """The passes' images arrive and are taken in, in order; the pass after."""
        self.sql("INSERT INTO arrivals (file_set, delivered, catalogue_rows, filter, first_seen, baseline, mark, rule,"
                 " rule_date, marked_at) SELECT f, '2026-12-14', 1, 'F184', %s, false, 'process', 'process',"
                 " '2026-12-20', %s FROM unnest(%s::text[]) f", (SEEN, SEEN, [stem(p) for p in passes]))
        self.one_pass()
        for job, *_ in self.duty.jobs("intake"):
            if self.state_of(job) == "launched":
                self.duty.take_in(job)
        # the helper dates a frame by its job's id, which in a long session is in the future: no pass has then ended
        self.sql("UPDATE l2files l SET mjdobs = 61000 + substr(j.scope->>'file', 9, 3)::int FROM jobs j WHERE j.id = l.job")
        return self.one_pass()

    def state_of(self, job: int) -> str:
        ((state,),) = self.sql("SELECT state FROM jobs WHERE id = %s", (job,))
        return state

    def in_work(self, stage: str, purpose: str | None = None) -> dict[int | None, int]:
        """The jobs of a stage, a difference's of one purpose, in work: by pass, a reference's by generation."""
        found = self.sql("SELECT j.id, j.scope, i.scope->>'file' FROM jobs j LEFT JOIN l2files l ON l.expid::text = j.scope->>'expid'"
                         " LEFT JOIN jobs i ON i.id = l.job WHERE j.stage = %s AND j.state = 'launched' ORDER BY j.id", (stage,))
        return {int(file[8:11]) if file else scope["generation"]: job for job, scope, file in found
                if purpose is None or scope["purpose"] == purpose}

    def end_well(self, job: int) -> None:
        end_well(self.duty, job)

    def states(self) -> dict[int, str]:
        return {int(f[8:11]): s for f, (s, _) in self.duty.states().items()}


@pytest.fixture()
def passes(duty):  # noqa: F811
    return Passes(duty)


def test_each_image_goes_to_its_end_and_history_is_counted_apart(passes):
    did = passes.taken_in(1, 2, 3)
    assert passes.states() == {1: "not searched", 2: "waiting", 3: "waiting"}
    assert passes.duty.states()[stem(1)][1] == NO_EARLIER
    assert did["images"] == {"searched": 0, "waiting": 2, "not_searched": {NO_EARLIER: 1}}
    assert did["states"]["not searched"] == 1 and did["backlog"] == did["waiting_on"]["reference"] == 2
    assert did["history"] == {"owed": 0, "in_work": 0, "failed": 0}

    passes.end_well(passes.in_work("reference")[1])
    passes.one_pass()                                     # pass 2's search, and the reference pass 3 waits for
    assert passes.states() == {1: "not searched", 2: "working", 3: "waiting"}
    passes.end_well(passes.in_work("difference")[2])
    passes.one_pass()
    passes.end_well(passes.in_work("packet")[2])
    passes.end_well(passes.in_work("reference")[2])
    did = passes.one_pass()                               # no later generation is due: pass 3's search, and history for 1 and 2
    assert passes.states() == {1: "not searched", 2: "finished", 3: "working"}
    assert sorted(passes.in_work("difference", "history")) == [1, 2]
    assert did["history"] == {"owed": 2, "in_work": 2, "failed": 0} and did["backlog"] == 1

    for job in passes.in_work("difference").values():
        passes.end_well(job)
    passes.one_pass()
    passes.end_well(passes.in_work("packet")[3])
    did = passes.one_pass()
    assert passes.states() == {1: "not searched", 2: "finished", 3: "finished"}
    assert did["images"] == {"searched": 2, "waiting": 0, "not_searched": {NO_EARLIER: 1}}
    assert did["history"] == {"owed": 0, "in_work": 0, "failed": 0} and did["backlog"] == did["outstanding"] == 0


def test_a_failed_job_only_history_waits_on_is_tried_again_once_and_fails_no_image(passes):
    passes.taken_in(1, 2)
    passes.end_well(passes.in_work("reference")[1])
    passes.one_pass()
    passes.end_well(passes.in_work("difference")[2])
    passes.one_pass()
    passes.end_well(passes.in_work("packet")[2])
    second = passes.in_work("reference")[2]               # no image is searched against it
    passes.duty.end(second, BROKEN)
    assert [r["job"] for r in passes.one_pass()["retried"]] == [second]
    passes.end_well(second)
    passes.one_pass()
    lost = passes.in_work("difference", "history")[1]
    passes.duty.end(lost, BROKEN)
    did = passes.one_pass()
    assert [r["job"] for r in did["retried"]] == [lost] and did["history"]["in_work"] == 2
    passes.duty.end(lost, BROKEN)
    passes.end_well(passes.in_work("difference", "history")[2])
    did = passes.one_pass()
    assert did["retried"] == [] and did["history"] == {"owed": 1, "in_work": 0, "failed": 1}
    assert passes.states() == {1: "not searched", 2: "finished"} and did["backlog"] == did["not_retried"] == 0


def test_an_image_whose_generation_failed_for_good_is_failed_on_its_reference(passes):
    passes.taken_in(1, 2)
    passes.duty.end(passes.in_work("reference")[1], "ToolFailed: a test")
    did = passes.one_pass()
    assert passes.states() == {1: "not searched", 2: "failed"} and did["failed_on"] == {"own job": 0, "reference": 1}
    assert did["references"]["failed"] == 1 and did["backlog"] == 0


def test_the_dated_file_widens_the_two_checks_to_schema_sqls(conn):
    def checks(cur):
        cur.execute("SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid = 'admissions'::regclass"
                    " AND contype = 'c' ORDER BY 1")
        return cur.fetchall()
    with conn.cursor() as cur:
        fresh = checks(cur)
        for column in ("state", "injected_state"):        # as the files before it left them
            cur.execute(f"ALTER TABLE admissions DROP CONSTRAINT admissions_{column}_check, ADD CONSTRAINT admissions_{column}_check"
                        f" CHECK ({column} IN ('admitted', 'waiting', 'working', 'finished', 'failed'))")
        assert checks(cur) != fresh
        cur.execute(SCRIPT.read_text().replace("BEGIN;", "").replace("COMMIT;", ""))
        assert checks(cur) == fresh


def test_an_image_whose_search_is_refused_for_its_coverage_is_not_searched_with_that_reason(passes):
    passes.taken_in(1, 2)
    passes.end_well(passes.in_work("reference")[1])
    passes.one_pass()
    passes.duty.end(passes.in_work("difference", "search")[2],
                    "CommandExit: measured coverage 0.400000 < 0.5 of the frame, by the resampled reference")
    did = passes.one_pass()
    assert passes.duty.states()[stem(2)][:2] == ("not searched", FRAME_NOT_COVERED)
    assert did["retried"] == [] and did["states"]["failed"] == did["backlog"] == 0
    assert did["images"]["not_searched"] == {NO_EARLIER: 1, FRAME_NOT_COVERED: 1}
    passes.end_well(passes.in_work("reference")[2])
    passes.one_pass()
    assert sorted(passes.in_work("difference", "history")) == [1, 2]      # against the later generation
