"""The five deployment parameters the pipeline reads, resolved under the reader's environment.

Contracts: in production's environment the shipped names are the paths
production's parameters have; in another environment each is under that
environment; a name a run's settings give whole is used as written in any
environment; a host reader with no store setting reads its default under
its environment; a process told no environment is refused. Each is asserted on the name the reader itself asks SSM
for, with ``PGHOST`` set and unset: where the database is does not say
which environment this is.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from rapidpipe import launch
from rapidpipe.foundation import publish_kafka
from rapidpipe.science import references
from rapidpipe.science.difference import realbogus

SHIPPED = tomllib.loads((Path(launch.__file__).parents[1] / "settings" / "base.toml").read_text())
PRODUCTION = {"/rapid/pipeline/s3/catalogs-bucket", "/rapid/pipeline/s3/inputs-bucket",
              "/rapid/scratch/kafka/bootstrap-servers", "/rapid/scratch/kafka/topic",
              "/rapid/scratch/kafka/max-request-bytes"}


class Ssm:
    """Answers every name, and a tree walk with the four database keys, remembering the names asked."""

    def __init__(self):
        self.asked = []

    def get_parameter(self, Name):
        self.asked.append(Name)
        return {"Parameter": {"Value": "1"}}

    def get_parameters_by_path(self, Path, **_):
        return {"Parameters": [{"Name": f"{Path}/db/{key}", "Value": "1"}
                               for key in ("server", "port", "name", "secret-id")]}


@pytest.fixture(autouse=True, params=["PGHOST set", "PGHOST unset"])
def a_host_process(request, monkeypatch):
    monkeypatch.setattr(references, "_buckets", {})
    monkeypatch.setattr(launch, "_environments", {})
    for name in (references.BUCKET_VARIABLE, realbogus.BUCKET_VARIABLE, *publish_kafka.ENVIRONMENT.values(),
                 "AWS_BATCH_JOB_ID", "PGHOST"):
        monkeypatch.delenv(name, raising=False)
    if request.param == "PGHOST set":
        monkeypatch.setenv("PGHOST", "db.invalid")


def asked(settings):
    """The names the store's, the model's and the launcher's readers ask for under ``settings``."""
    ssm = Ssm()
    references.location(settings, "epsf", ssm)
    realbogus.model_prefix(settings["difference"]["rubrat"], ssm)
    launch.job_environment(settings, ssm)
    return ssm.asked


def test_in_productions_environment_the_shipped_names_are_productions_paths(monkeypatch):
    monkeypatch.setenv("RAPID_PARAMETER_PATH", "/rapid/pipeline")
    assert sorted(asked(SHIPPED)) == sorted(PRODUCTION)


def test_in_another_environment_each_shipped_name_is_under_that_environment(monkeypatch):
    monkeypatch.setenv("RAPID_PARAMETER_PATH", "/example/pipeline")
    assert sorted(asked(SHIPPED)) == sorted(name.replace("/rapid/", "/example/", 1) for name in PRODUCTION)


def test_a_name_a_run_gives_whole_is_used_as_written_in_any_environment(monkeypatch):
    monkeypatch.setenv("RAPID_PARAMETER_PATH", "/example/pipeline")
    own = {"crds_store": {"bucket_parameter": "/own/store"},
           "difference": {"rubrat": {"model_prefix": "", "model_bucket_parameter": "/own/model", "model_key": "m"}},
           "kafka": {"bootstrap_servers_parameter": "/own/servers", "topic_parameter": "/own/topic",
                     "max_request_bytes_parameter": "/own/bytes"}}
    assert sorted(asked(own)) == ["/own/bytes", "/own/model", "/own/servers", "/own/store", "/own/topic"]


def test_a_host_reader_with_no_store_setting_reads_its_default_under_its_environment(monkeypatch):
    monkeypatch.setenv("RAPID_PARAMETER_PATH", "/example/pipeline")
    ssm = Ssm()
    references.kernel_set({}, ssm)      # as ``store ingest-ss`` asks, on the admin host
    assert ssm.asked == ["/example/pipeline/s3/catalogs-bucket"]


def test_a_process_told_no_environment_is_refused_and_told_which_variable_to_set(tmp_path):
    """A process of its own, so nothing here supplies one."""
    untold = {k: v for k, v in os.environ.items() if k not in ("RAPID_PARAMETER_PATH", "RAPIDPIPE_VPO_SETTINGS")}
    done = subprocess.run([sys.executable, "-m", "rapidpipe.cli.main", "vpo", "show", "fetch", "--root", str(tmp_path)],
                          env=untold, capture_output=True, text=True)
    assert done.returncode == 64 and "set RAPID_PARAMETER_PATH" in done.stderr
