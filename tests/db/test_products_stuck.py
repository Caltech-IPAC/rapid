"""The products duty's passes against the real planner, snapshot and record: no admitted image is
left in a state nothing moves.

A pass is killed while it submits (:class:`Killed` is raised where the process would die, before or
after Batch takes the job) and the next one is a new planner on the same database. Batch is
:class:`Batch`, which keeps the submissions as ``ListJobs`` and ``DescribeJobs`` give them back;
its containers' work is done by the test, publishing real rows through the real publisher. Every
pass is ``products.run`` on a real ``Record``.
"""

from __future__ import annotations

import datetime
import os

import pytest

from rapidpipe.foundation import create_job, loop, publish
from rapidpipe.products.coverage import make_refimage_wcs
from rapidpipe.products.spatial import overlapping_fields, tessellation_field
from rapidpipe.science import inputs
from rapidpipe.vpo import products
from rapidpipe.vpo.store import Store
from tests.db.proof.fixture import CURRENT, DATASET, SURVEY, World
from tests.db.test_publish_pool import pooler  # noqa: F401 (a fixture)

FID, SCA = 1, 1                          # F184
PIX = 0.11 / 3600.0
CENTRE = (150.0293, 2.01472)             # a tile's centre, as tests/unit/test_loop.py has it
SETTINGS = {"reference": {"selection": {"selection_type": "coverage", "min_frames": 1, "max_frames": 50,
                                        "min_coverage_depth": 1, "min_coverage_fraction": 0.5, "max_coverage_depth": 4,
                                        "max_coverage_fraction": 1.0, "coverage_estimate_tolerance": 0.05},
                          "mosaic": {"naxis1": 9100, "naxis2": 9100, "cdelt1": -0.000030555555556,
                                     "cdelt2": 0.000030555555556, "rotation": 0.0, "ra_center": "", "dec_center": ""}},
            "difference": {}, "batch": {}, "packet": {f"{n}_match": False for n in ("gaia", "ned", "lvs", "ss")},
            "calibration": {"psf_set": {"name": "S", "prefix": "psf-set/S/", "digest": "sha256:0"}}}
BOUNDS = {"label": "v1", "admit_per_pass": 100, "max_outstanding": 100,
          "candidate": {"admit_per_pass": 100, "max_outstanding": 50}}
SEEN = datetime.datetime(2026, 12, 20, 4, 0, tzinfo=datetime.timezone.utc)
REFUSED = "CommandExit: measured coverage 0.4812 < 0.5"


class Killed(BaseException):
    """The pass's process dying: nothing after it runs."""


class Batch:
    """AWS Batch: its jobs, and where the next submission's pass is killed (``before`` or ``after`` it is taken)."""

    def __init__(self):
        self.jobs, self.kill, self.at = {}, None, datetime.datetime.now(datetime.timezone.utc)

    def submit_job(self, **request):
        if self.kill == "before":
            raise Killed
        batch_id = f"batch-{len(self.jobs) + 1}"
        self.jobs[batch_id] = {"jobId": batch_id, "jobName": request["jobName"], "status": "RUNNING",
                               "jobQueue": f"arn:aws:batch:r:a:job-queue/{request['jobQueue']}",
                               "jobDefinition": request["jobDefinition"],
                               "createdAt": self.at.timestamp() * 1000, "container": request["containerOverrides"]}
        if self.kill == "after":
            raise Killed
        return {"jobId": batch_id}

    def get_paginator(self, name):
        assert name == "list_jobs"
        return self

    def paginate(self, jobQueue, filters):
        (wanted,) = filters[0]["values"]
        return [{"jobSummaryList": [{k: j[k] for k in ("jobId", "createdAt")} for j in self.jobs.values()
                                    if j["jobName"] == wanted and j["jobQueue"].endswith("/" + jobQueue)]}]

    def describe_jobs(self, jobs):
        return {"jobs": [self.jobs[j] for j in jobs if j in self.jobs]}

    def of(self, job: int) -> list[dict]:
        return [b for b in self.jobs.values() if b["container"]["command"][-1] == str(job)]


class Pipeline(products.Pipeline):
    """The real planner, its imports in place and its stores' buckets named for them."""

    def setup(self, version, filters, dry):
        return []

    def _bucket(self, parameter):
        return parameter.removeprefix("pipeline/s3/").removesuffix("-bucket")


def stem(n: int) -> str:
    return f"r0034201001001004{n:03d}_0001_wfi{SCA:02d}_f184"


class Duty:
    """The duty on the test database: arrivals marked process, a current label and its run."""

    def __init__(self, connect, tmp_path):
        self.connect, self.batch = connect, Batch()
        self.world = World(connect(), tmp_path)
        self.run_id = self.world.run("stuck states", SETTINGS, live=True)
        self.world.job(self.run_id, "import", {"psf": 1}, {"psfs": [{
            "psfid": 1, "dataset": DATASET, "fid": FID, "sca": SCA, "kind": "science", "psf_set": None,
            "filename": "psf.fits", "checksum": "0" * 32, "status": 1}]},
            expects=[{"product": "psfs", "key": {"dataset": DATASET, "fid": FID, "sca": SCA, "kind": "science"},
                      "binding": CURRENT}])
        self.record = products.Record(connect())
        self.record.make_current({"label": "v1", "run": self.run_id, "why": "test", "job_definition": "d:1",
                                  "image_digest": "sha256:0", "calibration": inputs.named(SETTINGS), "store": "flight-kept"})

    def arrive(self, *numbers: int) -> None:
        self.sql("INSERT INTO arrivals (file_set, delivered, catalogue_rows, filter, first_seen, baseline, mark, rule,"
                 " rule_date, marked_at) SELECT f, '2026-12-14', 1, 'F184', %s, false, 'process', 'process',"
                 " '2026-12-20', %s FROM unnest(%s::text[]) f", (SEEN, SEEN, [stem(n) for n in numbers]))

    def sql(self, statement: str, params: tuple = ()) -> list[tuple]:
        with self.world.conn.cursor() as cur:
            cur.execute(statement, params)
            rows = cur.fetchall() if cur.description else []
        self.world.conn.commit()
        return rows

    def one_pass(self, kill: str | None = None, bounds: dict = BOUNDS) -> dict | None:
        """A pass by a new process; ``None`` when it was killed."""
        planner = Pipeline(self.connect, Store("/nonexistent"), "test", batch=self.batch)
        self.batch.kill, self.batch.at = kill, datetime.datetime.now(datetime.timezone.utc)
        try:
            return products.run(self.record, planner, bounds, dry=False)
        except Killed:
            return None
        finally:
            self.batch.kill = None

    def jobs(self, stage: str) -> list[tuple]:
        """The run's jobs of a stage: ``(id, state, refusal, scope)``."""
        return self.sql("SELECT id, state, refusal, scope FROM jobs WHERE run = %s AND stage = %s ORDER BY id",
                        (self.run_id, stage))

    def age(self, job: int, interval: str = "10 minutes") -> None:
        """Make a job's row, and any Batch job of it, that much older, each as long after or before the row as it was."""
        ((moved,),) = self.sql("UPDATE jobs SET launched = launched - %s::interval WHERE id = %s"
                                        " RETURNING extract(epoch FROM %s::interval)::float8", (interval, job, interval))
        for held in self.batch.of(job):
            held["createdAt"] -= moved * 1000

    def take_in(self, job: int, ra: float = CENTRE[0], dec: float = CENTRE[1], size: float = 0.3) -> None:
        """The intake's container: a frame of ``size`` degrees at ``(ra, dec)``, published; as the stage
        does, its exposure's row is written only when the job expects it."""
        ((scope,),) = self.sql("SELECT scope FROM jobs WHERE id = %s", (job,))
        sca = loop.stem_ids(scope["file"])["sca"]
        claims = bool(self.sql("SELECT 1 FROM job_inputs WHERE job = %s AND kind = 'expects' AND product = 'exposures'", (job,)))
        n = int(size / PIX)
        w = make_refimage_wcs(ra, dec, n, n, -PIX, PIX, 0.0)
        sky = w.pixel_to_world([-0.5, n - 0.5, n - 0.5, -0.5], [-0.5, -0.5, n - 0.5, n - 0.5])
        field, start = tessellation_field(ra, dec), datetime.datetime(2026, 12, 14)
        key = {"dataset": scope["dataset"], "expid": scope["expid"], "sca": sca, "fid": FID}
        row = {"rid": job, **key, "field": field, "hp6": 0, "hp9": 0, "dateobs": start, "mjdobs": 61000.0 + job,
               "exptime": 60.0, "filename": f"{job}.fits", "checksum": "0" * 32, "status": 1, "crval1": ra, "crval2": dec,
               "crpix1": 1.0, "crpix2": 1.0, "cd11": 1e-5, "cd12": 0.0, "cd21": 0.0, "cd22": 1e-5, "ra": ra, "dec": dec,
               "overlapfields": [int(f) for f in overlapping_fields(ra, dec, *w.wcs.crpix, -PIX, 0.0, 0.0, PIX, n, n, field=field)],
               "ra0": ra, "dec0": dec, **{f"ra{i + 1}": float(v) for i, v in enumerate(sky.ra.deg)},
               **{f"dec{i + 1}": float(v) for i, v in enumerate(sky.dec.deg)}}
        exposure = {"dataset": scope["dataset"], "expid": scope["expid"], "dateobs": start, "exptime": 60.0, "program_id": 342}
        self.world.write(job, 1, {"l2files": [row], **({"exposures": [exposure]} if claims else {})})
        done = publish(self.world.conn, job, 1, self.world.prefix(job, 1))
        assert done["refusal"] is None

    def end(self, job: int, refusal: str) -> None:
        """A container that ran and failed."""
        self.sql("UPDATE jobs SET state = 'failed', ended = now(), refusal = %s WHERE id = %s", (refusal, job))
        for held in self.batch.of(job):
            held["status"] = "FAILED"

    def states(self) -> dict[str, tuple]:
        return {f: (s, r) for f, s, r in self.sql("SELECT file_set, state, reason FROM admissions")}


@pytest.fixture()
def duty(connect, tmp_path, monkeypatch):
    for name in ("RAPID_DB_SECRET_ID", "RAPIDPIPE_BATCH_JOB_NAME_PREFIX"):
        monkeypatch.delenv(name, raising=False)
    made = Duty(connect, tmp_path)
    try:
        yield made
    finally:
        made.world.conn.rollback()
        made.record.conn.rollback()
        made.sql("DELETE FROM admissions")
        made.sql("DELETE FROM processing_versions")
        made.sql("DELETE FROM arrivals WHERE rule = 'process'")


def submitted(did: dict) -> int:
    return sum(did["submitted"].values())


def test_a_reference_refused_for_coverage_is_planned_again_once_the_rule_gives_it_a_new_frame_and_not_before(duty):
    duty.arrive(1)
    duty.one_pass()
    duty.take_in(duty.jobs("intake")[0][0])
    assert duty.one_pass()["submitted"]["reference"] == 1
    duty.end(duty.jobs("reference")[0][0], REFUSED)
    did = duty.one_pass()
    state, reason = duty.states()[stem(1)]
    assert submitted(did) == 0 and state == "waiting"
    assert f"reference job {duty.jobs('reference')[0][0]} " in reason and "1 frames" in reason

    duty.arrive(2)                                    # a frame of another field: not one the rule gives this reference
    duty.one_pass()
    duty.take_in(duty.jobs("intake")[1][0], ra=CENTRE[0] + 2.0)
    duty.one_pass()
    fields = [j[3]["field"] for j in duty.jobs("reference")]
    assert len(fields) == len(set(fields)) == 2

    duty.arrive(3)
    duty.one_pass()
    duty.take_in(duty.jobs("intake")[2][0])
    assert duty.one_pass()["submitted"]["reference"] == 1
    again = duty.jobs("reference")[-1]
    assert again[3]["field"] == fields[0]
    assert len(duty.sql("SELECT 1 FROM job_inputs WHERE job = %s AND product = 'l2files'", (again[0],))) == 2
    duty.end(again[0], REFUSED)
    assert submitted(duty.one_pass()) == 0 and submitted(duty.one_pass()) == 0
    assert "2 frames" in duty.states()[stem(1)][1]


def test_frames_of_a_reference_failed_otherwise_are_failed_with_its_refusal_and_it_is_not_planned_again(duty):
    duty.arrive(1)
    duty.one_pass()
    duty.take_in(duty.jobs("intake")[0][0])
    duty.one_pass()
    duty.end(duty.jobs("reference")[0][0], "ToolFailed: awaicgen exited with code 4")
    duty.arrive(2)
    duty.one_pass()
    duty.take_in(duty.jobs("intake")[1][0])
    did = duty.one_pass()
    assert submitted(did) == 0 and did["failed_on"] == {"own job": 0, "reference": 2}
    assert {s for s, _ in duty.states().values()} == {"failed"}
    assert all("awaicgen exited with code 4" in r for _, r in duty.states().values())


def test_an_intake_shown_never_submitted_is_made_again_the_references_wait_for_it_and_it_takes_no_room(duty):
    duty.arrive(1)
    duty.one_pass()
    duty.take_in(duty.jobs("intake")[0][0])
    duty.arrive(2)
    assert duty.one_pass(kill="before") is None
    lost = duty.jobs("intake")[1]
    assert lost[1] == "launched" and duty.batch.of(lost[0]) == []
    duty.age(lost[0])

    did = duty.one_pass(bounds={**BOUNDS, "max_outstanding": 1})             # room for one job: the lost row takes none
    assert did["recovered"] == {"never_submitted": [lost[0]]}
    assert did["submitted"]["intake"] == 1 and did["submitted"]["reference"] == 0
    first, old, new = duty.jobs("intake")
    assert old[1] == "failed" and old[2].startswith(loop.NEVER_SUBMITTED) and new[3]["file"] == stem(2)
    assert duty.states()[stem(2)] == ("working", f"intake job {new[0]} launched")

    did = duty.one_pass()                                                    # the new intake is pending like any other
    assert submitted(did) == 0 and "recovered" not in did
    duty.take_in(new[0])
    assert duty.one_pass()["submitted"]["reference"] == 1
    assert len(duty.sql("SELECT 1 FROM job_inputs WHERE job = %s AND product = 'l2files'",
                        (duty.jobs("reference")[0][0],))) == 2
    assert submitted(duty.one_pass()) == 0


def test_a_job_batch_took_before_the_pass_died_is_read_as_any_job_and_never_submitted_twice(duty):
    duty.arrive(1)
    assert duty.one_pass(kill="after") is None
    ((job, state, _, _),) = duty.jobs("intake")
    assert state == "launched"
    duty.age(job)
    did = duty.one_pass()
    assert did["recovered"] == {"found": [job]} and submitted(did) == 0 and len(duty.batch.jobs) == 1
    assert duty.sql("SELECT batch_job_id FROM jobs WHERE id = %s", (job,)) == [("batch-1",)]
    duty.batch.jobs["batch-1"].update(status="FAILED", statusReason="Host EC2 (instance i-0) terminated.")
    (again,) = duty.one_pass()["retried"]                                     # its container's death is seen, as any job's
    assert again["job"] == job and again["cause"].startswith("Batch FAILED")


def test_a_job_whose_container_recorded_itself_is_found_by_that_record(duty):
    duty.arrive(1)
    duty.one_pass(kill="after")
    ((job, *_),) = duty.jobs("intake")
    duty.sql("UPDATE jobs SET state = 'running', attempts = '{\"batch-1\": {\"started\": \"2026-12-21T00:00:00+00:00\"}}'"
             " WHERE id = %s", (job,))
    did = duty.one_pass()
    assert did["recovered"] == {"found": [job]} and submitted(did) == 0


def test_another_databases_job_of_the_same_name_is_not_the_rows(duty):
    duty.arrive(1)
    duty.one_pass(kill="after")
    ((job, *_),) = duty.jobs("intake")
    duty.age(job)
    for variable in duty.batch.jobs["batch-1"]["container"]["environment"]:
        if variable["name"] == "PGDATABASE":
            variable["value"] = "another"
    assert duty.one_pass()["recovered"] == {"never_submitted": [job]}


@pytest.mark.parametrize("how", ["older than Batch keeps a job", "a job of its name that does not say its database"])
def test_a_job_that_cannot_be_told_is_failed_under_its_own_reason_and_not_planned_again(duty, how):
    duty.arrive(1)
    old = how.startswith("older")
    duty.one_pass(kill="before" if old else "after")
    ((job, *_),) = duty.jobs("intake")
    duty.age(job, "8 days" if old else "10 minutes")
    for held in duty.batch.jobs.values():
        held["container"]["environment"] = []
    did = duty.one_pass()
    assert did["recovered"] == {"unknown": [job]} and submitted(did) == 0
    ((_, state, refusal, _),) = duty.jobs("intake")
    assert state == "failed" and refusal.startswith(products.UNKNOWN) and duty.states()[stem(1)][0] == "failed"
    assert submitted(duty.one_pass()) == 0


def test_a_job_too_new_for_batch_to_be_sure_to_list_is_left_for_the_next_pass(duty):
    duty.arrive(1)
    duty.one_pass(kill="before")
    ((job, *_),) = duty.jobs("intake")
    did = duty.one_pass()
    assert did["recovered"] == {"too_new": [job]} and submitted(did) == 0 and duty.jobs("intake")[0][1] == "launched"


def test_an_import_cut_off_with_its_pass_is_failed_by_name_and_takes_no_room(duty):
    job = create_job(duty.world.conn, duty.run_id, "import", {"source_dir": "/tmp/x", "psf": {"kind": "science"}}, [], [])
    duty.sql("UPDATE jobs SET state = 'running', started = now() WHERE id = %s", (job,))
    planner = Pipeline(duty.connect, Store("/nonexistent"), "test", batch=duty.batch)
    version = duty.record.current()
    assert planner.outstanding(version) == 1
    assert planner.recover(version, dry=True) == {"never_submitted": [job]} and planner.outstanding(version) == 1
    planner.recover(version, dry=False)
    ((state, refusal),) = duty.sql("SELECT state, refusal FROM jobs WHERE id = %s", (job,))
    assert state == "failed" and refusal.startswith(loop.NEVER_SUBMITTED) and planner.outstanding(version) == 0


def test_a_pass_started_while_another_runs_does_nothing_and_says_so(duty, monkeypatch, tmp_path):
    planner = Pipeline(duty.connect, Store(str(tmp_path)), "test", batch=duty.batch)
    monkeypatch.setattr(products, "_connections", lambda store: (BOUNDS, duty.connect, planner))
    duty.arrive(1)
    with products.only_pass(duty.connect) as mine:
        assert mine
        did = products.work(Store(str(tmp_path)), dry=False)
        assert "another products pass" in did["nothing_done"] and (did["backlog"], did["failing"]) == (1, {})
        assert duty.jobs("intake") == [] and duty.states() == {}
    did = products.work(Store(str(tmp_path)), dry=False)
    assert "nothing_done" not in did and did["submitted"]["intake"] == 1


def test_the_lock_holds_through_a_pooler_that_shares_its_connections_and_ends_with_the_pass(pooler):  # noqa: F811
    with products.only_pass(pooler) as mine:
        with products.only_pass(pooler) as other:
            assert mine and not other
        with products.only_pass(pooler) as other:
            assert not other
    with products.only_pass(pooler) as mine:
        assert mine
