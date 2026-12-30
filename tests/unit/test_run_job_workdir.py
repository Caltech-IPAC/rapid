"""``run_job``'s local working directory under an ``s3://`` outputs root.

Contracts: the directory is removed once its upload has succeeded; a stage
that raises leaves it where it was, for a person; the uploaded manifest's
``metrics`` carry ``peak_rss_kib`` and the container cgroup's memory
peaks, beside the stage's own; the anon and file peaks are the largest
``memory.stat`` values sampled while the stage ran, and a peak whose file
is absent is absent; the throughput fields (throughput-metrics): the
stage's steps, the upload's seconds and bytes (the manifest's own not
counted), the container's CPU seconds beside the same interval's wall from
``cpu.stat``, absent where ``cpu.stat`` is, the host's CPUs and the
process's startup seconds.
"""

from __future__ import annotations

import io
import contextlib
import json
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from rapidpipe.foundation import local

ROOT = "s3://outputs/foundation"


def _parquet() -> bytes:
    stream = io.BytesIO()
    pq.write_table(pa.table({"n": [1, 2]}), stream)
    return stream.getvalue()


#: A small Parquet file's bytes: what the stages here write.
ROWS = _parquet()


class Cursor:
    def __init__(self):
        self.rows = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, statement, params=()):
        if "FROM jobs j JOIN runs r" in statement:
            self.rows = [{"state": "launched", "stage": "trivial", "scope": {}, "run": 3,
                          "published_attempt": None, "refusal": None, "settings": {},
                          "survey": "HLWAS", "dataset": "d"}]
        elif "FROM runs WHERE id" in statement and "FOR SHARE" in statement:
            self.rows = [(None, None, None)]            # the run is not stopped (bookkeeping.admit)
        else:
            self.rows = []

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


class Connection:
    def cursor(self, **_):
        return Cursor()

    def commit(self):
        pass

    def rollback(self):
        pass


@pytest.fixture()
def workdirs(monkeypatch, tmp_path):
    """The working directories ``run_job`` made, with uploads and publication faked."""
    made: list[Path] = []
    real_mkdtemp = local.tempfile.mkdtemp

    def mkdtemp(**kwargs):
        made.append(Path(real_mkdtemp(dir=tmp_path, **kwargs)))
        return str(made[-1])

    monkeypatch.setattr(local.tempfile, "mkdtemp", mkdtemp)
    monkeypatch.setattr(local, "attempts", lambda prefix: set())
    monkeypatch.setattr(local, "put", lambda directory, prefix, before_last=None, **_: before_last())
    monkeypatch.setattr(local, "publish", lambda conn, job, attempt, prefix: {"published": True})
    monkeypatch.setattr(local, "instance_type", lambda: None)
    monkeypatch.setattr(local, "CGROUP", tmp_path / "no-cgroup")
    return made


def connect():
    return contextlib.nullcontext(Connection())


def write_a_file(job):
    (job.path / "out.parquet").write_bytes(ROWS)


def test_the_working_directory_is_removed_after_the_upload(workdirs):
    local.run_job(connect, 5, ROOT, write_a_file)
    (workdir,) = workdirs
    assert workdir.name.startswith("rapidpipe-job-5-1-") and not workdir.exists()


def test_a_failed_stage_leaves_the_working_directory(workdirs):
    def fail(job):
        write_a_file(job)
        raise RuntimeError("the stage failed")

    with pytest.raises(RuntimeError):
        local.run_job(connect, 5, ROOT, fail)
    (workdir,) = workdirs
    assert (workdir / "out.parquet").read_bytes() == ROWS


def test_the_uploaded_manifest_carries_the_peak_memory_beside_the_stages_metrics(workdirs,
                                                                                monkeypatch):
    import json

    uploaded = upload_into(monkeypatch)
    monkeypatch.setattr(local, "_peak_rss_kib", lambda: {"self": 100, "children": 50})

    def with_metrics(job):
        write_a_file(job)
        job.write_manifest([("t", "out.parquet")], metrics={"n": 3})

    local.run_job(connect, 5, ROOT, with_metrics)
    assert uploaded["metrics"]["n"] == 3 and uploaded["metrics"]["peak_rss_kib"] == 150


def upload_into(monkeypatch) -> dict:
    """The manifest as it is uploaded, last, after every other file."""
    uploaded: dict = {}

    def put(directory, prefix, before_last=None, **_):
        before_last()
        uploaded.update(json.loads((Path(directory) / "manifest.json").read_text()))

    monkeypatch.setattr(local, "put", put)
    return uploaded


def write_cgroup(root: Path, anon: int, file: int, peak: int | None = None) -> None:
    root.mkdir(exist_ok=True)
    (root / "memory.stat").write_text(f"anon {anon}\nfile {file}\nkernel 7\n")
    if peak is not None:
        (root / "memory.peak").write_text(f"{peak}\n")


def test_the_manifest_carries_the_largest_cgroup_values_seen_and_memory_peak(workdirs, monkeypatch,
                                                                            tmp_path):
    import json

    root = tmp_path / "cgroup"
    write_cgroup(root, anon=600, file=20)
    monkeypatch.setattr(local, "CGROUP", root)
    uploaded = upload_into(monkeypatch)

    def shrink_anon_grow_file(job):
        write_a_file(job)
        write_cgroup(root, anon=40, file=300, peak=900)
        job.write_manifest([("t", "out.parquet")])

    local.run_job(connect, 5, ROOT, shrink_anon_grow_file)
    assert {k: v for k, v in uploaded["metrics"].items() if k.startswith("cgroup")} == {
        "cgroup_anon_peak_bytes": 600, "cgroup_file_peak_bytes": 300, "cgroup_memory_peak_bytes": 900}


def test_the_sampler_sees_a_peak_that_rises_and_falls_inside_the_stage(tmp_path):
    import time

    write_cgroup(tmp_path, anon=10, file=1)
    with local.CgroupMemory(root=tmp_path, interval=0.01) as memory:
        write_cgroup(tmp_path, anon=700, file=1)
        deadline = time.monotonic() + 5
        while memory.anon != 700 and time.monotonic() < deadline:
            time.sleep(0.01)
        write_cgroup(tmp_path, anon=10, file=1)
    assert memory.peaks()["cgroup_anon_peak_bytes"] == 700


def test_no_cgroup_files_record_no_cgroup_peaks(tmp_path):
    with local.CgroupMemory(root=tmp_path / "absent") as memory:
        pass
    assert memory.peaks() == {}


def test_the_manifest_carries_the_steps_the_upload_the_cpu_and_the_host(workdirs, monkeypatch,
                                                                        tmp_path):
    from rapidpipe.foundation import steps

    root = tmp_path / "cgroup"
    root.mkdir()
    (root / "cpu.stat").write_text("usage_usec 1000000\nuser_usec 900000\nsystem_usec 100000\n")
    monkeypatch.setattr(local, "CGROUP", root)
    uploaded = upload_into(monkeypatch)

    def busy(job):
        with steps.step("science"):
            write_a_file(job)
        (root / "cpu.stat").write_text("usage_usec 3500000\n")
        job.write_manifest([("t", "out.parquet")])

    local.run_job(connect, 5, ROOT, busy)
    metrics = uploaded["metrics"]
    assert metrics["step_science_s"] >= 0 and metrics["step_s3_write_s"] >= 0
    assert metrics["s3_write_bytes"] == len(ROWS)
    assert metrics["cgroup_cpu_s"] == 2.5 and metrics["cgroup_cpu_wall_s"] >= 0
    assert metrics["host_vcpus"] >= 1 and metrics["startup_s"] > 0


def test_no_cpu_stat_records_no_cpu_seconds(workdirs, monkeypatch):
    uploaded = upload_into(monkeypatch)

    def stage(job):
        write_a_file(job)
        job.write_manifest([("t", "out.parquet")])

    local.run_job(connect, 5, ROOT, stage)
    assert not {"cgroup_cpu_s", "cgroup_cpu_wall_s"} & set(uploaded["metrics"])


def test_startup_seconds_is_absent_without_proc(tmp_path):
    assert local.startup_seconds(tmp_path) is None
