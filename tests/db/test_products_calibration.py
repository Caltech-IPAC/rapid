"""A version label names the calibration inputs its jobs and imports read (keep-current-calibration).

Real passes and commands on the real record, with the shipped settings: the buckets are
:class:`~tests.unit.fakes3.FakeS3`, Batch is :class:`tests.db.test_products_stuck.Batch`, and the PSF
imports run in the pass as they do in the duty. Contracts: a label names each input in its run's
settings and on its row, alike; its intakes and imports read those, with a newer index in the store and
other names installed; a candidate copies or names each and says which differ; one that is not there is
refused by name at the making, and one gone or changed later fails the job that reads it, by name; no
labelled run goes without names or falls back to the newest; and from empty stores the passes say
what the first label awaits, and make it.
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json

import numpy as np
import pytest
from astropy.io import fits

from rapidpipe import launch
from rapidpipe.foundation import create_job
from rapidpipe.foundation.local import run_job
from rapidpipe.products import storage
from rapidpipe.science import crds, inputs, references
from rapidpipe.stages import import_products, intake
from rapidpipe.vpo import products
from rapidpipe.vpo.store import Store
from tests.db import test_products_stuck as stuck
from tests.unit.fakes3 import FakeS3
from tests.unit.test_science_crds import SERVER, server  # noqa: F401 (server: a fixture)

REVISION = "this-code"
IMAGE, OLD_IMAGE = ("d:9", "sha256:" + "9" * 64, REVISION), ("d:1", "sha256:" + "1" * 64, "old-code")
INSTALLED = products.load_settings("dev")
FIRST = INSTALLED["label"]
NAME = INSTALLED["imports"]["psf_set"]
PSFS, COPIES = INSTALLED["imports"]["psf_prefix"], INSTALLED["imports"]["catalogs"]
SCAS = range(1, 19)
#: What each input a person puts in the stores is, one object of it.
OBJECT = {"gaia": ("catalogs", COPIES["gaia"]["prefix"] + "gaia.json"),
          "ned": ("catalogs", COPIES["ned"]["prefix"] + "manifest.json"),
          "lvs": ("catalogs", COPIES["lvs"]["prefix"] + "lvs/nedlvs.parquet")}


def psf(sca: int, value: float = 1.0) -> bytes:
    stamp, out = np.zeros((9, 9), dtype=np.float32), io.BytesIO()
    stamp[4, 4] = value
    fits.PrimaryHDU(stamp, fits.Header({"DETECTOR": f"WFI{sca:02d}", "FILTER": "F184", "OVERSAMP": 3})).writeto(out)
    return out.getvalue()


def index_file(area_map: str, context: str = "roman_0077.pmap") -> bytes:
    maps = [{"detector": "WFI01", "useafter": "2020-01-01T00:00:00", "name": area_map}]
    return (json.dumps({"context": context, "maps": maps}, indent=1) + "\n").encode()


class Planner(products.Pipeline):
    """The duty's own planner on the test's buckets, with one image to choose and one older."""

    images = {None: IMAGE, IMAGE[1]: IMAGE, OLD_IMAGE[1]: OLD_IMAGE}
    root = ""

    def _bucket(self, parameter):
        return parameter.rsplit("/", 1)[-1].removesuffix("-bucket")

    def _definition(self, settings, digest=None):
        return self.images[digest]

    def roots(self, version):
        return self.root, None

    def _launch(self, conn, version, settings, roots, job, stage, spot=None, name_suffix=""):
        """The catalogues' import stays recorded and in work: its container is not played."""


class World:
    def __init__(self, connect, tmp_path, s3):
        @contextlib.contextmanager
        def closing():
            """A connection closed with its block, as the duty's are: a pass's 19 imports each open several."""
            with contextlib.closing(connect()) as conn:
                yield conn
        self.connect, self.s3, self.batch = closing, s3, stuck.Batch()
        self.record = products.Record(connect())
        self.planner = Planner(closing, Store("s3://kept/vpo"), "test", batch=self.batch)
        self.planner.root = (tmp_path / "outputs").as_uri()
        self.conn = connect()

    def sql(self, statement, params=()):
        with self.conn.cursor() as cur:
            cur.execute(statement, params)
            rows = cur.fetchall() if cur.description else []
        self.conn.commit()
        return rows

    # -- the stores
    def put_psfs(self, prefix: str = PSFS, value: float = 1.0, parts=("phavg", "oversampled", "phavg_ref")) -> None:
        for sca in SCAS:
            for part, name in (("phavg", f"sciimage_psf_phavg_fid1_sca{sca:02d}"), ("oversampled", f"epsf_os3_f184_sca{sca:02d}"),
                               ("phavg_ref", f"refimage_psf_fid1_sca{sca:02d}")):
                if part in parts:
                    self.s3.seed("inputs", f"{prefix}{part}/F184/{name}.fits", psf(sca, value))

    def put_index(self, area_map: str, day: int, **more) -> str:
        body = index_file(area_map, **more)
        name = f"index-202612{day:02d}T142000Z-{hashlib.sha256(body).hexdigest()[:12]}.json"
        self.s3.seed("catalogs", f"crds/area/{name}", body)
        return name

    def fill(self) -> str:
        self.put_psfs()
        for bucket, key in OBJECT.values():
            self.s3.seed(bucket, key, b"one")
        return self.put_index("roman_wfi_area_0001.asdf", 1)

    # -- the duty and a person's commands
    def one_pass(self, dry: bool = False) -> dict:
        return products.run(self.record, self.planner, products.load_settings(), dry)

    def candidate(self, label: str = "v2", dry: bool = False, **named) -> dict:
        return products.make_candidate(self.record, self.planner, label, "flight-kept", "a test", "ben", dry, **named)

    def named(self, label: str) -> tuple[dict, dict]:
        """What the label's run names in its settings, and what its row says."""
        ((settings, row),) = self.sql("SELECT r.settings, v.calibration FROM processing_versions v JOIN runs r ON r.id = v.run"
                                      " WHERE v.label = %s", (label,))
        return inputs.named(settings), {k: v for k, v in row.items() if k in ("area_index", *inputs.PARTS)}

    def settings(self, label: str) -> dict:
        return self.sql("SELECT r.settings FROM processing_versions v JOIN runs r ON r.id = v.run WHERE v.label = %s", (label,))[0][0]

    def imports(self, label: str) -> list[tuple]:
        return self.sql("SELECT j.state, coalesce(j.refusal, ''), j.scope, j.id FROM jobs j JOIN processing_versions v ON v.run = j.run"
                        " WHERE v.label = %s AND j.stage = 'import' ORDER BY j.id", (label,))

    def psf_imports(self, label: str) -> list[tuple]:
        return [j for j in self.imports(label) if "psf" in j[2]]

    def forget(self, label: str) -> None:
        """Make the label one of before: its run names nothing, its image older."""
        self.sql("UPDATE runs SET settings = settings - 'calibration' WHERE id = (SELECT run FROM processing_versions WHERE label = %s)", (label,))
        self.sql("UPDATE processing_versions SET image_digest = %s, job_definition = %s, calibration = '{}' WHERE label = %s",
                 (OLD_IMAGE[1], OLD_IMAGE[0], label))


@pytest.fixture()
def world(connect, tmp_path, monkeypatch):
    for name in ("RAPID_PARAMETER_PATH", "RAPID_DB_SECRET_ID", "RAPIDPIPE_BATCH_JOB_NAME_PREFIX"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("RAPIDPIPE_VPO_SETTINGS", "dev")
    monkeypatch.setenv(references.BUCKET_VARIABLE, "catalogs")
    monkeypatch.setenv("RAPID_SOURCE_REVISION", REVISION)                     # the duty runs in the image it chooses
    s3 = FakeS3()
    monkeypatch.setattr(storage, "s3_client", lambda unsigned=False: s3)
    made = World(connect, tmp_path, s3)
    try:
        yield made
    finally:
        made.conn.rollback()
        made.record.conn.rollback()
        made.sql("DELETE FROM admissions")
        made.sql("DELETE FROM processing_versions")
        made.sql("DELETE FROM arrivals")


def arrive(world) -> None:
    world.sql("INSERT INTO arrivals (file_set, delivered, catalogue_rows, filter, first_seen, baseline, mark, rule, rule_date,"
              " marked_at) VALUES (%s, '2026-12-14', 1, 'F184', %s, false, 'process', 'process', '2026-12-20', %s)",
              (stuck.stem(1), stuck.SEEN, stuck.SEEN))


def kept_copy(tmp_path):
    """A kept copy's header, as far as the area lookup reads it."""
    path, header = tmp_path / "kept.fits", fits.Header()
    header["HIERARCH meta instrument detector"] = "WFI01"
    header["HIERARCH meta exposure start_time"] = "2026-12-14T00:00:00"
    header["HIERARCH meta ref_file area"] = "INCOMPLETE"
    fits.PrimaryHDU(header=header).writeto(path)
    return path


def other_names() -> dict:
    settings = copy.deepcopy(INSTALLED)
    settings["imports"].update(psf_prefix="psf-set/OTHER/", psf_set="OTHER")
    for entry in settings["imports"]["catalogs"].values():
        entry.update(version="OTHER", prefix="OTHER/")
    return settings


def test_a_label_names_every_input_in_its_runs_settings_and_on_its_row_and_the_two_agree(world):
    index = world.fill()
    world.one_pass()
    world.candidate()
    for label in (FIRST, "v2"):
        settings, row = world.named(label)
        assert settings == row and set(row) == {"area_index", *inputs.PARTS}
        assert row["area_index"] == index and row["psf_set"]["name"] == NAME
        assert row["reference_psf_set"]["name"] == world.settings(label)["difference"]["reference_psf_set"]
        assert all(row[kind]["digest"].startswith("sha256:") for kind in inputs.PARTS)
        assert {k: row["gaia"][k] for k in ("version", "prefix")} == COPIES["gaia"]


def test_a_labels_intake_reads_the_index_it_names_with_a_newer_one_in_the_store(world, tmp_path):
    index = world.fill()
    world.one_pass()
    newer = world.put_index("roman_wfi_area_0002.asdf", 2)
    name, source = intake.pixel_area_map(kept_copy(tmp_path), world.settings(FIRST))
    assert name == "roman_wfi_area_0001.asdf" and source["index"].endswith(index)
    unlabelled = {k: v for k, v in world.settings(FIRST).items() if k != "calibration"}
    assert intake.pixel_area_map(tmp_path / "kept.fits", unlabelled)[1]["index"].endswith(newer)


def test_a_labels_dataset_imports_what_the_label_names_with_other_names_installed(world, monkeypatch):
    world.fill()
    world.one_pass()
    monkeypatch.setattr(products, "load_settings", other_names)
    world.sql("UPDATE jobs SET state = 'failed', refusal = 'NeverSubmitted: a test'")      # so the catalogues' import is planned again
    arrive(world)
    world.one_pass()
    scope = [j for j in world.imports(FIRST) if "gaia" in j[2]][-1][2]
    named = world.named(FIRST)[0]
    for kind in inputs.CATALOGS:
        assert scope[kind] == {**named[kind], "prefix": f"s3://catalogs/{COPIES[kind]['prefix']}"}
    assert scope["ss"]["version"] == "OTHER"                                  # the rolling one, which no label names
    jobs = world.psf_imports(FIRST)
    assert len(jobs) == 19 and {state for state, *_ in jobs} == {"published"}
    assert {s["psf"]["psf_set"] for _, _, s, _ in jobs} == {NAME, named["reference_psf_set"]["name"]}
    assert {s["psf"]["bound"]["prefix"] for _, _, s, _ in jobs} == {f"s3://inputs/{PSFS}"}


class OwnRoots(Planner):
    """The test's planner with the duty's own roots and submissions."""

    roots, _launch = products.Pipeline.roots, products.Pipeline._launch


@pytest.mark.parametrize("image", ["this code's", "an older one"])
def test_a_labels_jobs_are_given_both_roots_and_its_imports_here_write_under_the_kept_one_alone(world, monkeypatch, image):
    monkeypatch.setattr(launch, "job_environment", lambda settings: {})       # the brokers' endpoint is a parameter
    world.planner = OwnRoots(world.planner.connect, world.planner.store, "test", batch=world.batch)
    world.fill()
    if image == "this code's":
        arrive(world)
        world.one_pass()                                                    # the label is made and its imports with it
    else:
        world.one_pass()
        world.sql("UPDATE processing_versions SET image_digest = %s, job_definition = %s", (OLD_IMAGE[1], OLD_IMAGE[0]))
        arrive(world)
        world.one_pass()
    assert world.record.current()["store"] == "flight-kept"
    (submitted,) = world.batch.jobs.values()                                # the catalogues' import, a Batch job
    given = {e["name"]: e["value"] for e in submitted["container"]["environment"]}
    assert (given["RAPIDPIPE_OUTPUTS_ROOT"], given["RAPIDPIPE_EXPIRING_ROOT"]) == (f"s3://flight-kept/{FIRST}", f"s3://flight-expiring/{FIRST}")

    jobs = world.psf_imports(FIRST)
    assert len(jobs) == 19 and {state for state, *_ in jobs} == {"published"}
    ((run,),) = world.sql("SELECT run FROM processing_versions")
    wrote = {(bucket, key) for bucket, key in world.s3._objects if bucket not in ("inputs", "catalogs")}
    places = {f"{FIRST}/{run}/import/{job}/1/" for *_, job in jobs}
    assert {bucket for bucket, _ in wrote} == {"flight-kept"}
    assert {"/".join(key.split("/")[:5]) + "/" for _, key in wrote} == places
    files = {name for (name,) in world.sql("SELECT filename FROM psfs WHERE dataset = (SELECT dataset FROM runs WHERE id = %s)", (run,))}
    assert len(files) == 36 and files <= {f"s3://{bucket}/{key}" for bucket, key in wrote}


def test_a_candidate_copies_every_input_though_the_store_gained_a_newer_index_and_other_names_are_installed(world, monkeypatch):
    index = world.fill()
    world.one_pass()
    world.put_index("roman_wfi_area_0002.asdf", 2)
    monkeypatch.setattr(products, "load_settings", other_names)
    assert world.candidate()["differs"] == []
    assert world.named("v2") == world.named(FIRST) and world.named("v2")[0]["area_index"] == index
    assert "differs in: nothing" in world.sql("SELECT why FROM processing_versions WHERE label = 'v2'")[0][0]
    assert world.settings("v2") == world.settings(FIRST)


def test_a_candidate_says_exactly_which_inputs_named_for_it_differ(world):
    world.fill()
    world.one_pass()
    newer = world.put_index("roman_wfi_area_0002.asdf", 2, context="roman_0078.pmap")
    world.put_psfs("psf-set/NEW/", 2.0)
    first = world.named(FIRST)[0]

    def differing(*sets) -> list[str]:
        made = world.candidate(dry=True, image="production", sets=sets)["differs"]
        assert all(line.startswith("calibration input ") for line in made)
        return [line.split()[2].rstrip(":") for line in made]
    assert differing('calibration.area_index=""') == differing(f'calibration.area_index="{newer}"') == ["area_index"]
    assert differing('calibration.psf_set.name="NEW"', 'calibration.psf_set.prefix="psf-set/NEW/"') == ["psf_set"]
    both = ('difference.reference_psf_set="NEW_phavg"', 'calibration.reference_psf_set.prefix="psf-set/NEW/"')
    assert differing(*both) == ["reference_psf_set"]
    assert differing(*both, 'calibration.area_index=""') == ["area_index", "reference_psf_set"]
    world.candidate(image="production", sets=['calibration.area_index=""'])
    settings, row = world.named("v2")
    assert settings == row == {**first, "area_index": newer}
    assert world.sql("SELECT calibration ->> 'crds_context' FROM processing_versions WHERE label = 'v2'") == [("roman_0078.pmap",)]


@pytest.mark.parametrize("sets, says", [
    (['calibration.area_index="index-20270101T000000Z-abcdefabcdef.json"'], "area_index index-20270101"),
    (['calibration.psf_set.name="GONE"', 'calibration.psf_set.prefix="psf-set/GONE/"'], "psf_set GONE"),
    (['calibration.gaia.version="DR4"', 'calibration.gaia.prefix="gaia/DR4/"'], "gaia DR4"),
    (['calibration.psf_set.prefix="psf-set/GONE/"'], "name and prefix change together")])
def test_an_input_named_and_not_there_is_refused_at_the_making_by_name(world, sets, says):
    world.fill()
    world.one_pass()
    for dry in (True, False):
        with pytest.raises(ValueError, match=says):
            world.candidate(dry=dry, image="production", sets=sets)
    assert world.record.candidate() is None and world.sql("SELECT count(*) FROM runs WHERE dataset = 'v2'") == [(0,)]


def test_a_candidate_is_refused_a_name_whose_contents_changed_since_the_label_named_it(world):
    world.fill()
    world.one_pass()
    world.s3.seed(*OBJECT["lvs"], b"two")
    with pytest.raises(ValueError, match="calibration input lvs .*changed"):
        world.candidate()


def test_a_named_index_that_disappears_or_changes_fails_the_intake_by_name_and_is_not_replaced_by_the_newest(world, tmp_path):
    index = world.fill()
    world.one_pass()
    world.put_index("roman_wfi_area_0002.asdf", 2)
    path, run = kept_copy(tmp_path), world.record.current()["run"]

    def refusal() -> str:
        with world.connect() as conn:
            job = create_job(conn, run, "intake", {})
        with pytest.raises((references.MissingReference, references.ChangedInput)):
            run_job(world.connect, job, world.planner.root, lambda j: intake.pixel_area_map(path, j.settings))
        ((state, why),) = world.sql("SELECT state, refusal FROM jobs WHERE id = %s", (job,))
        assert state == "failed" and index in why
        return why
    from rapidpipe.foundation import prefix
    world.s3.seed("catalogs", f"crds/area/{index}", index_file("roman_wfi_area_0009.asdf"))
    prefix.discard(prefix.get(f"s3://catalogs/crds/area/{index}"))            # a new job's process has no download of it
    assert refusal().startswith(products.CHANGED)
    prefix.discard(prefix.get(f"s3://catalogs/crds/area/{index}"))
    del world.s3._objects["catalogs", f"crds/area/{index}"]
    assert refusal().startswith("MissingReference: ")


@pytest.mark.parametrize("change", ["changed", "gone"])
def test_a_file_changed_under_a_named_psf_set_fails_its_import_once_by_name_and_the_import_is_made_when_it_is_back(world, change):
    world.fill()
    world.one_pass()
    key = ("inputs", f"{PSFS}phavg/F184/sciimage_psf_phavg_fid1_sca01.fits")
    good = world.s3._objects.pop(key)
    if change == "changed":
        world.s3.seed(*key, psf(1, 7.0))
    arrive(world)
    for _ in range(2):                                                       # the second pass fails no second job
        did = world.one_pass()
        assert did["admitted"] == 0 and any(f"psf_set {NAME}" in w for w in did["setup"])
        ((state, why, *_),) = world.psf_imports(FIRST)
        assert state == "failed" and why.startswith(products.CHANGED) and f"psf_set {NAME}" in why
    world.s3.seed(*key, good)
    world.one_pass()
    assert [state for state, *_ in world.psf_imports(FIRST)] == ["failed"] + ["published"] * 19


def test_a_catalogue_copy_changed_before_its_import_is_awaited_by_name_and_imported_when_it_is_back(world):
    world.fill()
    world.one_pass()
    world.s3.seed(*OBJECT["gaia"], b"two")
    ((_, _, scope, job),) = world.imports(FIRST)
    with pytest.raises(references.ChangedInput, match="gaia DR3"):           # the import's container
        run_job(world.connect, job, world.planner.root, import_products.run)
    ((state, why, *_),) = world.imports(FIRST)
    assert state == "failed" and why.startswith(products.CHANGED) and "gaia DR3" in why
    assert any("gaia DR3" in w for w in world.one_pass()["setup"]) and len(world.imports(FIRST)) == 1
    world.s3.seed(*OBJECT["gaia"], b"one")
    world.one_pass()
    assert [state for state, *_ in world.imports(FIRST)] == ["failed", "launched"]


def test_a_label_that_names_nothing_is_given_no_import_and_no_copy_and_its_cure_is_a_candidate_with_a_newer_image(world):
    world.fill()
    world.one_pass()
    world.forget(FIRST)
    arrive(world)
    before = len(world.imports(FIRST))
    did = world.one_pass()
    assert any(f"{FIRST} does not name its psf_set" in w for w in did["setup"]) and did["admitted"] == 0
    assert len(world.imports(FIRST)) == before
    with pytest.raises(ValueError, match="needs a newer --image"):
        world.candidate()
    world.candidate(image="production")
    settings, row = world.named("v2")
    assert settings == row and set(row) == {"area_index", *inputs.PARTS}


def test_every_run_made_for_a_label_names_its_inputs(world):
    world.fill()
    world.one_pass()
    world.candidate()
    first = world.named(FIRST)[0]
    runs = world.sql("SELECT settings FROM runs")
    assert set(first) == {"area_index", *inputs.PARTS} and len(runs) == 2 and all(inputs.named(settings) == first for (settings,) in runs)


def test_from_empty_stores_the_passes_say_what_the_first_label_awaits_and_make_it_when_all_is_there(world, server, tmp_path):  # noqa: F811
    arrive(world)

    def awaited() -> list[str]:
        for dry in (True, False):
            did = world.one_pass(dry)
            assert did["label"] is None and did["backlog"] == 1
        assert world.sql("SELECT count(*) FROM runs") == [(0,)] and world.record.current() is None
        return [line.split()[0] for line in did["awaits"]]
    assert awaited() == ["area_index", *inputs.PARTS]
    world.put_psfs(parts=("phavg", "phavg_ref"))
    assert awaited() == ["area_index", *(kind for kind in inputs.PARTS if kind != "reference_psf_set")]     # half a PSF set is none
    world.put_psfs()
    for bucket, key in OBJECT.values():
        world.s3.seed(bucket, key, b"one")
    assert awaited() == ["area_index"]
    crds.sync(str(tmp_path / "crds"), SERVER)                                # the calibration duty's work, into a directory
    (index,) = (tmp_path / "crds" / "area").glob("index-*.json")
    world.s3.seed("catalogs", f"crds/area/{index.name}", index.read_bytes())
    assert "would_make" in world.one_pass(dry=True)
    assert world.one_pass()["label"] == FIRST
    assert world.named(FIRST)[1]["area_index"] == index.name
