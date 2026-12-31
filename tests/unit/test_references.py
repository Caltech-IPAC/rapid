"""``rapidpipe.science.references``: where a run's reference store is, and what it holds.

Contracts: a run whose settings have no ``[crds_store]`` table (one
created before the store) reads the deployment's store, the bucket its
SSM parameter names under ``crds/<kind>``, the parameter read once per
process; ``[crds_store] root`` replaces the deployment's; a run's own
``epsf_cache`` or area ``store`` replaces either for its kind and reads no
parameter; a file the store lacks is :class:`MissingReference` naming the
file and the store, on S3 as on disk; the newest index of an S3 prefix is
the last dated one, the fixed ``index.json`` only when there is none; a
run's kete kernel set is ``kete/<[packet] ss_kernels>`` in the same bucket,
or under the run's own ``ss_kernels_root``, and a run created before the
key reads the set the shipped settings name; a Batch job takes the
deployment's bucket from its environment and asks no parameter, with the
variable or without it.
"""

from __future__ import annotations

import json

import pytest

from rapidpipe.foundation.prefix import get
from rapidpipe.products import storage
from rapidpipe.science import references
from tests.unit.fakes3 import FakeS3


class Ssm:
    def __init__(self):
        self.asked = []

    def get_parameter(self, Name):
        self.asked.append(Name)
        return {"Parameter": {"Value": "the-bucket"}}


@pytest.fixture(autouse=True)
def no_remembered_bucket(monkeypatch):
    monkeypatch.setattr(references, "_buckets", {})
    monkeypatch.delenv(references.BUCKET_VARIABLE, raising=False)
    monkeypatch.delenv("AWS_BATCH_JOB_ID", raising=False)
    monkeypatch.setenv("RAPID_PARAMETER_PATH", "/rapid/pipeline")


class NoSsm:
    def get_parameter(self, Name):
        pytest.fail(f"the parameter {Name} was read")


@pytest.fixture()
def s3(monkeypatch):
    fake = FakeS3()
    monkeypatch.setattr(storage, "s3_client", lambda unsigned=False: fake)
    return fake


def test_a_run_created_before_the_store_reads_the_deployments_by_its_parameter_read_once():
    ssm, old = Ssm(), {"psf": {"crds_server": "https://crds.invalid", "epsf_cache": ""},
                       "pixel_area_map": {"store": "", "crds_server": "https://crds.invalid"}}
    assert [references.location(old, kind, ssm) for kind in references.KINDS] == [
        "s3://the-bucket/crds/epsf", "s3://the-bucket/crds/area", "s3://the-bucket/crds/distortion",
        "s3://the-bucket/crds/photom"]
    assert ssm.asked == ["/rapid/pipeline/s3/catalogs-bucket"]


def test_a_root_replaces_the_deployments_store_and_a_runs_own_prefix_replaces_either_for_its_kind():
    ssm = Ssm()
    settings = {"crds_store": {"root": "file:///refs/", "bucket_parameter": "/unused", "key": "crds"},
                "psf": {"epsf_cache": "s3://mine/epsf/"}, "pixel_area_map": {"store": "s3://mine/maps"}}
    assert [references.location(settings, kind, ssm) for kind in references.KINDS] == [
        "s3://mine/epsf", "s3://mine/maps", "file:///refs/distortion", "file:///refs/photom"]
    assert ssm.asked == []
    with pytest.raises(ValueError, match="'gain' is not one of the store's kinds"):
        references.location(settings, "gain", ssm)


def test_a_file_the_store_lacks_is_missing_by_name_on_s3_and_one_it_holds_is_read(s3):
    s3.seed("the-bucket", "crds/epsf/roman_wfi_epsf_0098.asdf", b"an ePSF")
    assert references.read("s3://the-bucket/crds/epsf", "roman_wfi_epsf_0098.asdf", get).read_bytes() == b"an ePSF"
    with pytest.raises(references.MissingReference) as failure:
        references.read("s3://the-bucket/crds/epsf", "roman_wfi_epsf_0044.asdf", get)
    assert str(failure.value) == "roman_wfi_epsf_0044.asdf is not in the reference store s3://the-bucket/crds/epsf"


def test_the_newest_dated_index_of_an_s3_prefix_is_read_and_index_json_only_when_there_is_none(s3):
    def index(name):
        return json.dumps({"maps": [{"detector": "WFI01", "useafter": "2020-01-01T00:00:00", "name": name}]}).encode()

    store = "s3://the-bucket/crds/area"
    with pytest.raises(references.MissingReference, match="index-"):
        references.area_index(store, get)
    s3.seed("the-bucket", "crds/area/index.json", index("legacy.asdf"))
    s3.seed("the-bucket", "crds/area/roman_wfi_area_0009.asdf", b"a map")
    s3.seed("the-bucket", "crds/area/deeper/index-20990101T000000Z-aaaaaaaaaaaa.json", index("deeper.asdf"))
    assert references.area_index(store, get)[1] == "index.json"
    s3.seed("the-bucket", "crds/area/index-20270101T142000Z-ffffffffffff.json", index("older.asdf"))
    s3.seed("the-bucket", "crds/area/index-20270102T142000Z-0a0a0a0a0a0a.json", index("newer.asdf"))
    found, name = references.area_index(store, get)
    assert name == "index-20270102T142000Z-0a0a0a0a0a0a.json" and found["maps"][0]["name"] == "newer.asdf"


def test_a_runs_kernel_set_is_in_the_deployments_bucket_by_name_or_under_its_own_root():
    import tomllib
    from pathlib import Path
    shipped = tomllib.loads((Path(references.__file__).parents[1] / "settings/base.toml").read_text())
    ssm = Ssm()
    assert references.kernel_set({}, ssm) == references.kernel_set(shipped, ssm) == "s3://the-bucket/kete/3.3.0-1"
    assert ssm.asked == ["/rapid/pipeline/s3/catalogs-bucket"]
    own = {"packet": {"ss_kernels": "4.0.0-1", "ss_kernels_root": "s3://scratch/copies/"}}
    assert references.kernel_set(own, Ssm()) == "s3://scratch/copies/4.0.0-1"


def test_a_job_given_the_bucket_in_its_environment_reads_no_parameter(monkeypatch):
    monkeypatch.setenv(references.BUCKET_VARIABLE, "given-bucket")
    assert references.location({}, "epsf", NoSsm()) == "s3://given-bucket/crds/epsf"
    assert references.kernel_set({}, NoSsm()) == f"s3://given-bucket/kete/{references.KERNEL_SET}"


def test_a_batch_job_without_the_bucket_is_a_usage_error_and_reads_no_parameter(monkeypatch):
    from rapidpipe.exitcodes import CommandExit, ExitCode

    monkeypatch.setenv("AWS_BATCH_JOB_ID", "a-batch-job")
    for read in (lambda: references.location({}, "area", NoSsm()), lambda: references.kernel_set({}, NoSsm())):
        with pytest.raises(CommandExit, match=references.BUCKET_VARIABLE) as raised:
            read()
        assert raised.value.code == ExitCode.USAGE
    own = {"crds_store": {"root": "s3://mine/refs"}, "packet": {"ss_kernels_root": "s3://mine/kete"}}
    assert references.location(own, "area", NoSsm()) == "s3://mine/refs/area"     # the run's own needs neither
    assert references.kernel_set(own, NoSsm()).startswith("s3://mine/kete/")
