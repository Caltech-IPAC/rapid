"""Which of a job's files go to the expiring root it is given (``rapidpipe.products.stores``).

Contracts: with an expiring root, ``run_job`` uploads each stage's files as the one list says, a
file the list does not name expiring, the job's own prefix first and the manifest last, and the
manifest's ``files`` say where each went; without one every file goes under the job's prefix. Every
file a reference's, a difference's or a packet's reader asks for by name, on every conditional
path, and every URL a reference or difference job records, is a kept one. The names are the
readers' own: the files the difference stage fetched, and the packet stage's functions and
constants over what a difference job wrote, under each of SFFT's two sets of names. The launch
passes the root on beside the outputs root it came with, and refuses one no job could use.
"""

from __future__ import annotations

import contextlib
import copy
import json
from pathlib import Path

import pytest

from rapidpipe import launch
from rapidpipe.cli import main as cli
from rapidpipe.foundation import local
from rapidpipe.products import stores
from rapidpipe.science.alerts import forced
from rapidpipe.stages import difference, packet
from tests.unit import test_difference_stage as diffs
from tests.unit import test_reference_stage as refs
from tests.unit import test_run_job_workdir as jobs
from tests.unit.fakes3 import FakeS3
from tests.unit.test_difference_stage import fakes, files, refpsf  # noqa: F401 - fixtures
from tests.unit.test_reference_stage import catalog_kit, frames, psf_files  # noqa: F401 - fixtures

OWN_ROOT, EXPIRING_ROOT = "s3://kept/label", "s3://short/label"

#: Of each stage, files it writes: (kept, expiring). ``new.fits`` is one nobody has listed.
WRITTEN = {
    "intake": (["a_cal.fits.gz", "new.fits"], []),
    "psf": (["sciimage_psf_F146_sca08.fits"], []),
    "packet": (["packets/1-8-8.avro", "forced.parquet"], []),
    "import": (["a_oversampled.fits"], []),
    "reference": (["ref/awaicgen_output_mosaic_image.fits", "ref/awaicgen_output_mosaic_uncert_image.fits",
                   "ref/awaicgen_output_mosaic_cov_map.fits", "ref/awaicgen_output_mosaic_refimsexcat.txt",
                   "ref/refimage_psf.fits", "ref/refimage_psfcat.txt", "ref/refimage_psfcat.parquet"],
                  ["ref/refimage_psfcat_residual.fits", "ref/refimage_psfcat_finder.txt", "ref/new.fits"]),
    "difference": (["diff/sfftdiffimage_masked.fits", "diff/sfftdiffimage_uncert_masked.fits",
                    "diff/bkg_subbed_science_image.fits", "diff/bkg_subbed_science_image_errmesh.fits",
                    "diff/sfftdiffpsf.fits.gz", "diff/refimage_psf.fits.gz", "diff/a_cal_reformatted_unc.fits.gz",
                    "diff/awaicgen_output_mosaic_image_resampled_gainmatched.fits.gz",
                    "diff/awaicgen_output_mosaic_uncert_image_resampled_gainmatched.fits.gz"],
                   ["diff/a_cal.fits.gz", "diff/a_cal_reformatted.fits.gz", "diff/new.fits",
                    "diff/sfftdiffimage_masked_psfcat.parquet", "diff/zogy_diffimage_masked.fits.gz",
                    "diff/awaicgen_output_mosaic_image_resampled.fits.gz"]),
    "a stage nobody has listed": ([], ["new.fits"]),
}


@pytest.fixture()
def s3(monkeypatch):
    fake = FakeS3()
    monkeypatch.setattr("rapidpipe.products.storage.s3_client", lambda: fake)
    monkeypatch.setattr(local, "publish", lambda conn, job, attempt, prefix: {"published": True, "prefix": prefix})
    monkeypatch.setattr(local, "instance_type", lambda: None)
    return fake


def run_stage(monkeypatch, stage: str, names: list[str], expiring_root: str | None) -> dict:
    """``run_job`` over a stage that writes ``names`` and one declared Parquet file."""
    class Cursor(jobs.Cursor):
        def execute(self, statement, params=()):
            super().execute(statement, params)
            for row in self.rows:
                if isinstance(row, dict):
                    row["stage"] = stage

    monkeypatch.setattr(jobs.Connection, "cursor", lambda self, **_: Cursor())

    def write(job):
        for name in names:
            (job.path / name).parent.mkdir(exist_ok=True)
            (job.path / name).write_bytes(name.encode())
        (job.path / "rows.parquet").write_bytes(jobs.ROWS)
        job.write_manifest([("t", "rows.parquet", False)])

    return local.run_job(jobs.connect, 5, OWN_ROOT, write, expiring_root=expiring_root)


@pytest.mark.parametrize("stage", WRITTEN)
def test_each_stages_files_go_where_the_list_says(monkeypatch, s3, stage):
    kept, expiring = WRITTEN[stage]
    result = run_stage(monkeypatch, stage, kept + expiring, EXPIRING_ROOT)
    attempt = f"label/3/{stage}/5/1/"
    assert result["prefix"] == f"s3://kept/{attempt}"
    assert set(s3._objects) == {("kept", attempt + n) for n in (*kept, "rows.parquet", "manifest.json")} | {
        ("short", attempt + n) for n in expiring}
    uploads = [key.removeprefix(attempt) for op, key in s3.calls if op == "upload_file"]
    assert uploads == [*sorted([*kept, "rows.parquet"]), *sorted(expiring), "manifest.json"]
    manifest = json.loads(s3._objects["kept", attempt + "manifest.json"])
    assert manifest["expiring_prefix"] == f"s3://short/{attempt}"
    assert {f["path"]: f["store"] for f in manifest["files"]} == {
        **dict.fromkeys((*kept, "rows.parquet", "manifest.json"), "own"), **dict.fromkeys(expiring, "expiring")}
    assert all(f["bytes"] == len(s3._objects["kept" if f["store"] == "own" else "short", attempt + f["path"]])
               for f in manifest["files"] if f["path"] != "manifest.json")


@pytest.mark.parametrize("stage", WRITTEN)
def test_without_an_expiring_root_every_file_goes_under_the_jobs_prefix(monkeypatch, s3, stage):
    names = sum(WRITTEN[stage], [])
    run_stage(monkeypatch, stage, names, None)
    attempt = f"label/3/{stage}/5/1/"
    assert set(s3._objects) == {("kept", attempt + n) for n in (*names, "rows.parquet", "manifest.json")}
    manifest = json.loads(s3._objects["kept", attempt + "manifest.json"])
    assert {f["store"] for f in manifest["files"]} == {"own"} and "expiring_prefix" not in manifest


# ----------------------------------------------------------------------
# What the readers ask for
# ----------------------------------------------------------------------


def expired(stage: str, prefix: Path) -> set[str]:
    """The base names of the files a ``stage`` job's attempt at ``prefix`` would send to the expiring root."""
    manifest = json.loads((prefix / "manifest.json").read_text())
    declared = {o["path"] for o in manifest["outputs"]}
    paths = [p.relative_to(prefix).as_posix() for p in prefix.rglob("*") if p.is_file()]
    return {p.rsplit("/", 1)[-1] for p in paths if not stores.kept(stage, p, declared)}


def recorded_urls(prefix: Path) -> set[str]:
    """The base names of the attempt's own files its Parquet files record a URL of."""
    import pyarrow.parquet as pq

    urls = [row["filename"] for path in prefix.glob("*.parquet") if "filename" in pq.read_schema(path).names
            for row in pq.read_table(path).to_pylist()]
    return {u.rsplit("/", 1)[-1] for u in urls if u.startswith(prefix.as_uri())}


def test_what_the_difference_and_the_packet_read_of_a_reference_is_kept(
        tmp_path, monkeypatch, frames, psf_files, catalog_kit, fakes, files):  # noqa: F811
    catalog_kit()
    monkeypatch.setenv("RAPIDPIPE_WORK", str(tmp_path / "work"))
    (tmp_path / "r").mkdir()
    (tmp_path / "d").mkdir()
    prefix = refs.run_reference(tmp_path / "r", frames, body=refs.catalog_body("measured", ""),
                                psf_inputs=[refs.psf_input("science"), *refs.measured_expects()], psfs=psf_files)
    gone = expired("reference", prefix)
    assert gone                                     # the list lets something of a reference go
    # The mosaic, the catalogs (cattype 1 is the difference's and the packet's) and the measured PSF.
    assert recorded_urls(prefix) and not recorded_urls(prefix) & gone
    fetched = []
    monkeypatch.setattr(difference, "get", lambda url, _get=difference.get: fetched.append(url) or _get(url))
    diffs.run_difference(tmp_path / "d", files)
    anchor = files["reference"].as_uri().rsplit("/", 1)[0] + "/"
    asked = {u.removeprefix(anchor) for u in fetched if u.startswith(anchor)}
    assert len(asked) >= 3                          # the mosaic and the two siblings taken beside it
    assert all(stores.kept("reference", f"ref/{name}", ()) for name in asked)
    assert asked <= {p.name for p in (prefix / "ref").iterdir()}


@pytest.mark.parametrize("crossconv", [False, True])
def test_what_a_packet_reads_of_a_difference_is_kept(tmp_path, files, fakes, crossconv):  # noqa: F811
    """Its own image's and a past epoch's: with the difference's own PSF (``fit_model = "native"``, or
    an image with no science PSF row) and with a science PSF, with the error meshes."""
    body = diffs.settings()
    if crossconv:
        body["difference"]["sfft"] = copy.deepcopy(diffs.THIN["difference"]["sfft"])
        assert body["difference"]["sfft"]["crossconv_flag"] is True
    prefix = diffs.run_difference(tmp_path, files, body=body)
    (row,) = diffs.read(prefix, "diffimages")
    published = frozenset(diffs.manifest(prefix)["difference"]["published"]["files"])
    diff = row["filename"]
    plain = diff.rsplit("/", 1)[-1]

    def beside(name):
        return packet._beside_url(diff, name, published)

    asked = set()
    for sci_psf in (None, "s3://psfs/science.fits"):
        image = packet.WindowImage(
            pid=1, rid=1, expid=1, sca=7, fid=1, band="F184", mjdobs=1.0, corners=(0.0,) * 8, diff=diff,
            diff_psf=beside(forced.DIFF_PSF_BASENAMES[plain]), diff_uncert=beside(forced.DIFF_UNCERT_BASENAMES[plain]),
            sci=beside(forced.SCI_BASENAME), sci_psf=sci_psf, l2="s3://l2/" + files["science"].name,
            sci_error=beside(forced.SCI_ERROR_BASENAME), published=published)
        asked |= {*packet.trigger_files(image).urls(), *packet._files(image)} - {sci_psf}
    names = {u.rsplit("/", 1)[-1] for u in asked}
    assert len(names) == 9 and all((prefix / "diff" / name).is_file() for name in names)
    gone = expired("difference", prefix)
    assert gone and not gone & (names | recorded_urls(prefix))


# ----------------------------------------------------------------------
# How a job is given the root
# ----------------------------------------------------------------------


@pytest.fixture()
def roots(monkeypatch):
    monkeypatch.setenv("RAPIDPIPE_BATCH_JOB_QUEUE", "queue")
    monkeypatch.setenv("RAPIDPIPE_OUTPUTS_ROOT", OWN_ROOT)
    monkeypatch.setenv(stores.EXPIRING_ROOT, EXPIRING_ROOT)
    monkeypatch.delenv("RAPID_DB_SECRET_ID", raising=False)


def submitted_environment(**kwargs) -> dict[str, str]:
    sent = []

    class Batch:
        def submit_job(self, **request):
            sent.append(request)
            return {"jobId": "b"}

    launch.submit(7, "difference", job_definition="d:1", client=Batch(), **kwargs)
    return {e["name"]: e["value"] for e in sent[0]["containerOverrides"]["environment"]}


def test_a_submission_passes_the_expiring_root_on_with_its_own_outputs_root_only(roots, monkeypatch):
    assert submitted_environment() == {"RAPIDPIPE_OUTPUTS_ROOT": OWN_ROOT, stores.EXPIRING_ROOT: EXPIRING_ROOT}
    # A root the caller names (a label's) is not paired with this process's expiring one, only with its own.
    assert submitted_environment(outputs_root="s3://other/x") == {"RAPIDPIPE_OUTPUTS_ROOT": "s3://other/x"}
    assert submitted_environment(outputs_root="s3://other/x", expiring_root="s3://short/x") == {
        "RAPIDPIPE_OUTPUTS_ROOT": "s3://other/x", stores.EXPIRING_ROOT: "s3://short/x"}
    monkeypatch.delenv(stores.EXPIRING_ROOT)
    assert submitted_environment() == {"RAPIDPIPE_OUTPUTS_ROOT": OWN_ROOT}


@pytest.mark.parametrize("expiring", ["file:///tmp/x", OWN_ROOT + "/"])
def test_an_expiring_root_no_job_could_use_is_refused_before_anything_is_sent(roots, monkeypatch, expiring):
    monkeypatch.setenv(stores.EXPIRING_ROOT, expiring)
    with pytest.raises(launch.LaunchError, match=stores.EXPIRING_ROOT):
        submitted_environment()


@pytest.mark.parametrize("given", [EXPIRING_ROOT, None])
def test_job_run_gives_the_job_the_expiring_root_of_its_environment(roots, monkeypatch, capsys, given):
    if given is None:
        monkeypatch.delenv(stores.EXPIRING_ROOT)
    taken = {}
    monkeypatch.setattr(cli, "connect", lambda **_: contextlib.nullcontext(None))
    monkeypatch.setattr(cli.foundation, "job_show", lambda conn, job: {"run": 3, "stage": "difference"})
    monkeypatch.setattr(cli.foundation, "run_job", lambda connect, job, root, run, **kwargs: taken.update(
        kwargs, root=root) or {"job": job, "published": True, "group": 1, "refusal": None, "live": True})
    assert cli.main(["job", "run", "--job", "7"]) == 0
    assert (taken["root"], taken["expiring_root"]) == (OWN_ROOT, given)
