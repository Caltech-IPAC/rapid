"""The difference stage under ``run(job)``, on a synthetic epoch with the fake tools.

Contracts: a job naming one ``l2files``, one ``refimages`` and one
(science) ``psfs`` row writes ``diffimages`` (one row), ``sources``,
``objects`` and ``memberships`` with exactly their tables' columns from
``database/schema.sql``, sharing the ``pid`` drawn for the job; it
associates its sources with the catalog it read, recording the read and
the catalog key in the manifest; the published difference image and source set are SFFT's, the only
ones registered, and the packet stage's cutout and forced
photometry reads resolve beside it to SFFT's PSF and uncertainty;
a nonzero SFFT exit
fails the job, never a fallback to ZOGY;
the work subdirectory publishes exactly the kept set (the SFFT
image, its uncertainty, mask and PSF, both differencers' PSF-fit catalogs,
and the neighbours the packet stage reads), every FITS gzipped, and nothing else; the tools run in one
order with the reference background subtracted by bkgest; ``max_sources``
caps the source set (its choice is ``source_set``'s, tested with the load
science); the reference
zero point is the reference's ``MAGZP`` unless overridden; the reference
PSF is measured on the resampled, background-subtracted reference over the
covered pixels and is the one ZOGY gets, published and
recorded in the manifest's ``metrics``; with no set named, any measurement
error falls back to the science PSF and sets ``infobitssci`` bit 12;
``[difference] reference_psf = "science"`` gives ZOGY the science PSF for
both images, measuring the reference's only for bit 12, the manifest saying
so; ``"precomputed"`` gives ZOGY the bound
set's row, checked (MD5, an odd square the science PSF's size) and
normalised, and ``"measured"`` with a set named falls back to it on any
measurement error, a fallback that fails its checks failing the job with
both errors; a reference ``psfs`` input the settings do not call for
fails; SFFT and naive catalogs take their detection
overrides; a SExtractor catalog not made sets its differencer and sign's
``infobitssci`` bit and the job goes on, an SFFT sign with no catalog
reading no xsources; ``infobitssci`` is the catalog bits and the grade of
the job's own numbers, written in the published image's header with
``DBPID``, ``JOBID`` and the ``BITnnVAL`` cards (decision-infobitssci-gate);
the science and every difference catalog take the science
``ZPTMAG`` as ``MAG_ZEROPOINT`` and the gain-match runs 0, the run's body unchanged;
the SFFT image is coverage-masked; every bad input fails the
job before a manifest is written; the shipped ``[difference]`` table is
valid. With intake's ``GAINEFF``, ``RDNOIEFF`` and ``ERR`` in the science
file, the reformatted uncertainty image is the L2 err in DN/s, padded with
its median, and every difference uncertainty takes its source variance and
the effective gain times EXPTIME; without them, the simple model and
``sca_gain``; either way the background-subtracted science image and every
difference image carry ``GAINEFF`` [e- per DN/s] and ``RDNOIEFF`` [e-], their
source in the comments, and no published image carries ``GAIN`` or
``RDNOISE``. The science image is published NaN at its masked pixels, the
differencers given 0.0 there, so forced photometry leaves them out.
The gain-matched reference is published NaN where its coverage is below the
difference images' threshold.
"""

from __future__ import annotations

import contextlib
import copy
import json
import re
import tomllib
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from astropy.io import fits

import rapidpipe.stages.difference as difference
from rapidpipe.exitcodes import CommandExit
from rapidpipe.products.diffimage import catalog_outcome_bit
from rapidpipe.science.alerts import forced
from rapidpipe.science.alerts.cutouts import CUTOUT_FILES
from rapidpipe.stages.packet import neighbour
from rapidpipe.science.difference.tools import ToolFailed
from rapidpipe.science.difference import scorers, xsources
from rapidpipe.science.load.catalogs import source_set, sources_prefilter
from rapidpipe.science.spatial import field_center, healpix_indexes, tessellation_field
from rapidpipe.foundation import loop
from rapidpipe.foundation.local import JobContext, failure_reason
from tests.support.fakedifftools import (
    EXPTIME,
    GAIN_EFF,
    NAXIS,
    READ_NOISE_EFF,
    SCIENCE_ERR_DN,
    SCIENCE_NAME,
    TRANSIENT,
    ZPTMAG,
    FakePsfCatalog,
    FakeRbClassifier,
    FakeReferencePsf,
    FakeToolRunner,
    cdf_dir,
    fake_rb_classifier,
    fake_rb_model,
    fake_sip_to_pv,
    write_epoch,
)

REPO = Path(__file__).resolve().parents[2]
THIN = tomllib.loads((REPO / "rapidpipe/settings/base.toml").read_text())
PID, RID, RFID = 31, 7001, 4242
KEY = {"dataset": "D", "expid": 84613, "sca": 7, "fid": 1}
#: The tessellation field whose centre is at RA 0, reached from either side of it.
FIELD_AT_RA_ZERO = tessellation_field(359.99, 10.0)
MJDOBS = 61273.0087


def schema_columns(table: str) -> set[str]:
    body = re.search(rf"CREATE TABLE {table} \((.*?)\n\)[^;]*;", (REPO / "database/schema.sql").read_text(),
                     re.S).group(1)
    names = {line.split()[0] for line in body.splitlines()
             if line.strip() and not line.strip().startswith(("UNIQUE", "CHECK", "--"))}
    return names - {"job", "cell", "created"}


# The socsims [SFFT] block: no cross-convolution, so SFFT writes its plain file names.
SOCSIMS_SFFT = {"crossconv_flag": False, "sfft_bsmask_value": "20000.0", "sfft_bsmask_radius": "30.0",
                "sfft_use_gainmatch_catalogs": False, "sfft_use_segmentation": False}


#: [difference.sources_database_prefilter] with every cut off.
NO_SOURCES_PREFILTER = {"sumrat_prefilter_threshold": "", "rb_prefilter_threshold": "",
                        "snr_prefilter_threshold": ""}


def settings(**tables) -> dict:
    body = copy.deepcopy(THIN["difference"])
    body["sfft"].update(SOCSIMS_SFFT)   # the file names below are this block's; the shipped one is tested on its own
    body["paths"]["cfg_path"] = str(cdf_dir())
    body["statistics"]["clip_correction_seed"] = 1
    for table, values in tables.items():
        if isinstance(values, dict):
            body[table].update(values)
        else:
            body[table] = values
    return {"difference": body, "associate": copy.deepcopy(THIN["associate"])}


def fake_connect(files: dict[str, Path], queries: list, catalogs: dict | None = None):
    """A connection answering the named rows by table, and ``nextval``; ``catalogs`` gives the
    ``objects`` and ``xobjects`` reads' rows (``(job, aid, field, ra0, dec0)``), empty when absent."""
    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, statement, params=()):
            queries.append((statement, params))
            if "FROM l2files" in statement:
                self.row = (RID, files["science"].as_uri(), 140.0, MJDOBS, 0)
            elif "FROM refimages" in statement:
                self.row = (RFID, files["reference"].as_uri(), 0)
            elif "FROM refimcatalogs" in statement:
                self.row = (files["catalog"].as_uri(),)
            elif "FROM psfs" in statement and "psf_set" in statement:
                self.row = files.get("reference_psf_row")      # (psfid, filename, checksum)
            elif "FROM psfs" in statement:
                self.row = (files["science_psf"].as_uri(),)
            elif "FROM objects" in statement:
                self.rows = (catalogs or {}).get("objects", [])    # empty: every source founds
            elif "FROM xobjects" in statement:
                self.rows = (catalogs or {}).get("xobjects", [])   # empty: every xsource founds
            else:
                assert "nextval" in statement
                self.row = (PID,)

        def fetchone(self):
            return self.row

        def fetchall(self):
            return self.rows

    class Connection:
        def cursor(self):
            return Cursor()

        def commit(self):
            pass

    return lambda: contextlib.nullcontext(Connection())


def named_inputs(**changes) -> list[dict]:
    inputs = {
        "l2files": {"kind": "input", "product": "l2files", "key": dict(KEY), "source_job": 2,
                    "binding": None},
        "refimages": {"kind": "input", "product": "refimages",
                      "key": {"dataset": "D", "field": 5321, "fid": 1}, "source_job": 8,
                      "binding": None},
        "psf": {"kind": "input", "product": "psfs", "source_job": 20, "binding": None,
                "key": {"dataset": "D", "fid": 1, "sca": 7, "kind": "science"}},
    }
    inputs.update(changes)
    return [i for i in inputs.values() if i is not None]


@pytest.fixture()
def refpsf():
    return FakeReferencePsf()


@pytest.fixture()
def fakes(monkeypatch, refpsf):
    runner, catalog = FakeToolRunner(), FakePsfCatalog()
    monkeypatch.setattr(difference, "toolkit", lambda: difference.Toolkit(
        runner=runner, sip_to_pv=fake_sip_to_pv, psf_catalog=catalog, reference_psf=refpsf,
        rb_model=fake_rb_model, rb_classifier=fake_rb_classifier))
    return runner, catalog


@pytest.fixture()
def files(tmp_path) -> dict[str, Path]:
    return write_epoch(tmp_path / "inputs")


def run_difference(tmp_path: Path, files, *, body=None, inputs=None, queries=None, catalogs=None) -> Path:
    prefix = tmp_path / "prefix"
    prefix.mkdir(exist_ok=True)
    job = JobContext(job=9, run=3, stage="difference",
                     scope={"expid": KEY["expid"], "sca": KEY["sca"], "fid": KEY["fid"]},
                     survey="S", dataset="D", settings=body or settings(),
                     inputs=inputs or named_inputs(), attempt=1, prefix=prefix.as_uri() + "/",
                     connect=fake_connect(files, [] if queries is None else queries, catalogs))
    difference.run(job)
    return prefix


def read(prefix: Path, table: str) -> list[dict]:
    return pq.read_table(prefix / f"{table}.parquet").to_pylist()


def manifest(prefix: Path) -> dict:
    return json.loads((prefix / "manifest.json").read_text())


# ----------------------------------------------------------------------
# The whole stage
# ----------------------------------------------------------------------


def test_a_scorer_the_run_names_scores_every_xsource_and_changes_no_other_value(tmp_path, files, fakes, monkeypatch):
    """Each scorer is a column of the xsources' file and rows of xsource_scores, one for each xsource the
    database takes; the run that names none has neither, and the same xsources."""
    (tmp_path / "scored").mkdir()
    without = run_difference(tmp_path, files)
    assert not (without / "xsource_scores.parquet").exists()
    weights = {"intercept": 0.0, "columns": [{"name": "nneg", "feature": "nneg", "indicator": False, "missing": 0.0,
                                              "h": 1.0, "mean": 0.0, "sd": 1.0, "weight": 1.0}]}
    kit = difference.toolkit()
    kit.scorers = lambda settings: [scorers.Scorer(s["name"], s["version"], weights) for s in settings["scorers"]]
    monkeypatch.setattr(difference, "toolkit", lambda: kit)
    prefix = run_difference(tmp_path / "scored", files,
                            body=settings(scorers=[{"name": "stand-in", "version": "v1"}]))
    rows = read(prefix, "xsources")
    scored = {x["xsid"]: x.pop("stand-in/v1") for x in rows}
    assert rows and rows == read(without, "xsources")
    assert all(0 <= s <= 1 for s in scored.values())
    assert read(prefix, "xsource_scores") == [
        {"xsid": x["xsid"], "field": x["field"], "scorer": "stand-in", "version": "v1", "score": scored[x["xsid"]]}
        for x in rows if x["flags"] == 0]
    assert set(pq.read_schema(prefix / "xsource_scores.parquet").names) == schema_columns("xsource_scores")
    (declared,) = [o for o in manifest(prefix)["outputs"] if o["table"] == "xsources"]
    assert set(declared["loaded"]["columns"]) == schema_columns("xsources")
    assert manifest(prefix)["difference"]["xsources"]["scorers"] == [{"name": "stand-in", "version": "v1"}]


def test_a_job_writes_its_difference_image_row_and_source_set(tmp_path, files, fakes):
    prefix = run_difference(tmp_path, files)
    assert [o["table"] for o in manifest(prefix)["outputs"]] == [
        "diffimages", "sources", "xsources", "diffimmeta", "objects", "memberships", "xobjects",
        "xmemberships"]
    for table in ("diffimages", "sources", "diffimmeta", "objects", "memberships", "xobjects",
                  "xmemberships"):
        assert set(pq.read_schema(prefix / f"{table}.parquet").names) == schema_columns(table)
    # Of the xsources' file, which holds every one, the database takes those the cross-match accepts.
    (declared,) = [o for o in manifest(prefix)["outputs"] if o["table"] == "xsources"]
    everyone = read(prefix, "xsources")
    assert declared["rows"] == len(everyone) and set(declared["loaded"]["columns"]) == schema_columns("xsources")
    assert declared["loaded"]["where"] == {"flags": 0}
    assert declared["loaded"]["rows"] == sum(x["flags"] == 0 for x in everyone)
    (row,) = read(prefix, "diffimages")
    assert {k: row[k] for k in ("pid", "dataset", "expid", "sca", "fid", "rid", "rfid")} == {
        "pid": PID, **KEY, "rid": RID, "rfid": RFID}
    assert row["jd"] == pytest.approx(MJDOBS + 2400000.5)
    assert row["filename"] == prefix.as_uri() + "/diff/sfftdiffimage_masked.fits"
    sources = read(prefix, "sources")
    assert sources and {s["pid"] for s in sources} == {PID}
    assert {(s["dataset"], s["expid"], s["sca"], s["fid"]) for s in sources} == {
        tuple(KEY.values())}
    recorded = manifest(prefix)["difference"]
    assert (recorded["pid"], recorded["rfid"]) == (PID, RFID)
    assert recorded["zero_point"] == {"value": 17.0, "source": "header"}
    kept, before = recorded["sources_kept"], recorded["sources_before_cap"]
    assert kept["positive"] + kept["negative"] == len(sources)
    assert all(kept[sign] <= before[sign] for sign in ("positive", "negative"))
    # The fixture's negative difference holds nothing: every source is positive.
    assert kept["negative"] == 0 and all(s["isdiffpos"] for s in sources)


def test_a_job_associates_its_sources_with_the_catalog_it_read_and_records_the_read(
        tmp_path, files, fakes):
    """An empty catalog: every accepted source founds an object in its own field, wherever on the
    image it falls, its own membership at offset zero; the read (no founding job) and the fields
    the publisher locks (each touched field and its neighbours) are in the manifest. The fake
    catalog's sources are at S/N 4, so the cut is lowered to take them."""
    body = settings()
    body["associate"]["min_snr"] = 1.0
    prefix = run_difference(tmp_path, files, body=body)
    recorded = manifest(prefix)
    (row,) = read(prefix, "diffimages")
    sources = {s["sid"]: s for s in read(prefix, "sources")}
    founded, members = read(prefix, "objects"), read(prefix, "memberships")
    assert recorded["reads"] == []
    own = [m for m in members if m["dra"] == 0.0 and m["ddec"] == 0.0]
    assert {m["aid"] for m in own} == {o["aid"] for o in founded}
    field_of = {o["aid"]: o["field"] for o in founded}
    assert all(field_of[m["aid"]] == sources[m["sid"]]["field"] for m in own)
    touched = set(field_of.values())
    assert row["field"] in touched
    near = touched.union(*(difference.field_neighbours(f) for f in touched))
    assert recorded["catalog"] == {"dataset": "D", "fields": sorted(near),
                                   "radius": THIN["associate"]["match_radius"]}
    assert {(m["object_job"], m["source_job"]) for m in members} == {(9, 9)}
    assert recorded["metrics"]["n_objects_founded"] == len(founded)
    assert recorded["metrics"]["n_objects_read"] == 0
    assert recorded["metrics"]["n_sources_out_of_field"] == sum(
        sources[m["sid"]]["field"] != row["field"] for m in own)


def test_a_job_cross_matches_its_xsources_into_xobjects_and_records_the_read(tmp_path, files, fakes):
    """The xsources' cross-match: an empty xobjects catalog, so each accepted xsource (SExtractor
    flags 0, both signs) founds an xobject in its own field with its fluxap as flux0, or joins one
    founded at its position; each xmembership's flux is its xsource's fluxap and it is filed
    under its xobject's field; the read and the xcatalog the publisher locks are recorded."""
    prefix = run_difference(tmp_path, files)
    recorded = manifest(prefix)
    xsources = {x["xsid"]: x for x in read(prefix, "xsources")}
    founded, members = read(prefix, "xobjects"), read(prefix, "xmemberships")
    accepted = {i for i, x in xsources.items() if x["flags"] == 0}
    assert accepted and {m["xsid"] for m in members} == accepted
    assert {(m["object_job"], m["source_job"]) for m in members} == {(9, 9)}
    by_xaid = {o["xaid"]: o for o in founded}
    for m in members:
        x, o = xsources[m["xsid"]], by_xaid[m["xaid"]]
        assert m["flux"] == pytest.approx(x["fluxap"]) and m["field"] == o["field"]
    for o in founded:                                     # the founder: its own position and fluxap
        (founder,) = [xsources[m["xsid"]] for m in members
                      if m["xaid"] == o["xaid"] and m["dra"] == 0.0 and m["ddec"] == 0.0][:1]
        assert (o["ra0"], o["dec0"], o["field"]) == (founder["ra"], founder["dec"], founder["field"])
        assert o["flux0"] == pytest.approx(founder["fluxap"])
    touched = {o["field"] for o in founded}
    near = touched.union(*(difference.field_neighbours(f) for f in touched))
    assert recorded["xcatalog"] == {"dataset": "D", "fields": sorted(near),
                                    "radius": THIN["associate"]["match_radius"]}
    assert [r for r in recorded["reads"] if r["product"] == "xobjects"] == []
    assert recorded["metrics"]["n_xobjects_founded"] == len(founded)
    assert recorded["metrics"]["n_xmemberships"] == len(members)


def test_a_catalog_read_is_recorded_as_one_input_per_founding_job_keyed_by_the_dataset(
        tmp_path, files, fakes):
    """rapid_docs decision-catalog-reads-by-job: each catalogue's read is one input per founding job
    it saw, keyed by the dataset alone, however many fields that job's objects were read in. The
    catalogue's objects sit far from every source, so nothing else about the job changes."""
    body = settings()
    body["associate"]["min_snr"] = 1.0
    far = [(4, 1, 100, 0.0, 0.0), (4, 2, 101, 0.0, 0.1), (6, 3, 100, 0.1, 0.0), (6, 4, 100, 0.1, 0.1)]
    prefix = run_difference(tmp_path, files, body=body, catalogs={"objects": far, "xobjects": far[:3]})
    reads = manifest(prefix)["reads"]
    assert reads == [{"product": product, "key": {"dataset": "D"}, "source_job": owner}
                     for product in ("objects", "xobjects") for owner in (4, 6)]


def test_the_job_publishes_the_kept_set_the_forced_inputs_plain_the_rest_gzipped_and_nothing_else(tmp_path, files, fakes):
    work = run_difference(tmp_path, files) / "diff"
    images = {"sfftdiffimage_masked.fits",                   # the difference
              "sfftdiffimage_uncert_masked.fits",            # its uncertainty
              "awaicgen_output_mosaic_cov_map_resampled.fits",  # its mask
              "sfftdiffpsf.fits",                            # forced photometry
              "bkg_subbed_science_image.fits",               # forced photometry, science cutout
              "awaicgen_output_mosaic_image_resampled_gainmatched.fits",  # template cutout
              "refimage_psf.fits"}                           # the measured reference PSF
    science = SCIENCE_NAME.removesuffix(".fits.gz")
    images |= {f"{science}.fits",                            # published besides
               f"{science}_reformatted.fits", f"{science}_reformatted_unc.fits",
               f"{science}_reformatted_pv.fits",
               "awaicgen_output_mosaic_image_resampled.fits",
               "awaicgen_output_mosaic_uncert_image_resampled.fits",
               "awaicgen_output_mosaic_uncert_image_resampled_gainmatched.fits",
               "sciimage_psf_f184_sca07_normalized.fits",
               "sfftsoln.fits", "sfftdiffimage_masked_negative.fits",
               "zogy_diffimage_masked.fits", "zogy_diffimage_masked_negative.fits",
               "zogy_diffimage_uncert_masked.fits", "diffpsf.fits",
               "scorrimage_masked.fits", "scorrimage_masked_negative.fits",
               "naive_diffimage_masked.fits", "naive_diffimage_masked_negative.fits",
               "naive_diffimage_uncert_masked.fits"}
    images |= {f"{d}_masked_psfcat_residual{sign}.fits"
               for d in ("sfftdiffimage", "zogy_diffimage") for sign in ("", "_negative")}
    catalogs = {f"{d}_masked_psfcat{sign}.parquet"         # the published one and diagnostics
                for d in ("sfftdiffimage", "zogy_diffimage") for sign in ("", "_negative")}
    catalogs |= {"sfftdiffimage_masked.parquet", "sfftdiffimage_masked_negative.parquet"}  # SExtractor's, extras
    texts = {"bkg_subbed_science_image_scigainmatchsexcat.txt",
             "awaicgen_output_mosaic_image_resampled_refgainmatchsexcat.txt"}
    texts |= {f"{d}_masked{sign}.txt" for d in ("sfftdiffimage", "zogy_diffimage", "naive_diffimage")
              for sign in ("", "_negative")}
    texts |= {f"{d}_masked_psfcat{kind}{sign}.txt" for d in ("sfftdiffimage", "zogy_diffimage")
              for kind in ("", "_finder") for sign in ("", "_negative")}
    plain = {"sfftdiffimage_masked.fits", "sfftdiffimage_uncert_masked.fits",   # the forced step's
             "bkg_subbed_science_image.fits"}                                  # inputs, read in part
    errmesh = {forced.SCI_ERROR_BASENAME}
    assert {p.name for p in work.iterdir()} == (
        {name + ".gz" for name in images - plain} | plain | errmesh | catalogs | texts)
    for name in images:
        assert fits.getdata(work / (name if name in plain else name + ".gz")) is not None, name


def mask_science(files: dict[str, Path], pixels: list[tuple[int, int]]) -> None:
    """Set the science file's ``(row, column)`` ``pixels`` to NaN, as intake masks them."""
    with fits.open(files["science"], memmap=False) as hdul:
        for row, column in pixels:
            hdul[1].data[row, column] = np.nan
        hdul.writeto(files["science"], overwrite=True)


def test_the_science_image_is_published_nan_where_masked_and_the_differencers_get_zero_there(
        tmp_path, files, fakes, monkeypatch):
    """A masked pixel is no measurement, so every reader of the published science image sees it NaN;
    the differencers, which take no NaN, are given 0.0 there."""
    runner, _ = fakes
    given = {}
    for tool in ("_zogy", "run_shell"):                    # read as each differencer starts
        def look(call, cwd, _tool=tool, _run=getattr(runner, tool), **options):
            given[_tool] = fits.getdata(Path(cwd) / "bkg_subbed_science_image.fits", memmap=False).copy()
            return _run(call, cwd=cwd, **options)
        monkeypatch.setattr(runner, tool, look)
    masked = [(22, 20), (22, 21), (5, 60)]                 # a star's core, and blank sky
    mask_science(files, masked)
    work = run_difference(tmp_path, files) / "diff"
    science = fits.getdata(work / "bkg_subbed_science_image.fits")
    expected = np.zeros(science.shape, dtype=bool)
    expected[tuple(zip(*masked))] = True
    assert np.array_equal(np.isnan(science), expected)
    assert set(given) == {"_zogy", "run_shell"}
    for image in given.values():
        np.testing.assert_array_equal(image, np.where(expected, 0.0, science))


def test_forced_science_photometry_leaves_a_masked_pixel_out_and_recovers_the_stars_flux(
        tmp_path, files, fakes):
    """On the published science image and error meshes: the PSF fit gives the star's flux from the
    pixels that are left; the aperture sums them and says a pixel is missing."""
    x, y, dn = 20.0, 22.0, 4000.0                          # tests.support.fakedifftools.STARS
    mask_science(files, [(22, 20), (22, 21)])              # its peak pixel and a neighbour
    work = run_difference(tmp_path, files) / "diff"
    image = forced.open_image(str(work / "bkg_subbed_science_image.fits"))
    at = np.array([x + 1.0]), np.array([y + 1.0])           # one-based, as the forced step takes them
    error = forced.error_at(image.data, "science", forced.read_error_meshes(str(work / forced.SCI_ERROR_BASENAME)),
                            gain=image.header["GAINEFF"], mask=image.mask, at=at)
    (psf,) = work.glob("sciimage_psf_*_normalized.fits.gz")
    (flux,), (fluxerr,), _ = forced.psfphot(image.data, error, image.mask, forced.load_psf(str(psf)), *at)
    truth = dn / EXPTIME
    assert abs(flux - truth) < 5 * fluxerr < 0.1 * truth
    _, _, (flags,) = forced.apphot(image.data, error, image.mask, *at, diameter=6.0)
    assert flags & forced.FLAG_AP_MASKED


def uncover_reference(files: dict[str, Path], pixels: list[tuple[int, int]]) -> None:
    """Give the reference no coverage at ``(row, column)`` ``pixels``, its image 0.0 there as SWarp writes it."""
    for role in ("coverage", "reference"):
        with fits.open(files[role], memmap=False) as hdul:
            for row, column in pixels:
                hdul[0].data[row, column] = 0.0
            hdul.writeto(files[role], overwrite=True)


def test_the_gain_matched_reference_is_published_nan_where_uncovered_and_the_differencers_get_no_nan(
        tmp_path, files, fakes, monkeypatch):
    """A pixel the reference does not cover is no measurement: every reader of the published reference
    sees it NaN, by the rule the difference images are masked with."""
    runner, _ = fakes
    name = "awaicgen_output_mosaic_image_resampled_gainmatched.fits"
    given = {}
    for tool in ("_zogy", "run_shell"):                    # read as each differencer starts
        def look(call, cwd, _tool=tool, _run=getattr(runner, tool), **options):
            given[_tool] = fits.getdata(Path(cwd) / name, memmap=False).copy()
            return _run(call, cwd=cwd, **options)
        monkeypatch.setattr(runner, tool, look)
    uncover_reference(files, [(22, 20), (22, 21), (5, 60)])
    body = settings()
    work = run_difference(tmp_path, files, body=body) / "diff"
    reference = fits.getdata(work / (name + ".gz"))
    coverage = fits.getdata(work / "awaicgen_output_mosaic_cov_map_resampled.fits.gz")
    uncovered = coverage < body["difference"]["zogy"]["post_zogy_keep_diffimg_lower_cov_map_thresh"]
    assert uncovered[22, 20] and uncovered[5, 60] and not uncovered.all()
    assert np.array_equal(np.isnan(reference), uncovered)
    assert set(given) == {"_zogy", "run_shell"}
    for image in given.values():
        assert np.isfinite(image).all()
        np.testing.assert_array_equal(image[~uncovered], reference[~uncovered])


def test_the_forced_reference_fit_leaves_an_uncovered_pixel_out_and_recovers_the_stars_flux(
        tmp_path, files, fakes):
    """Measured as the packet stage measures it, on the published reference, uncertainty and PSF."""
    x, y, dn = 20.0, 22.0, 4000.0                          # tests.support.fakedifftools.STARS
    uncover_reference(files, [(22, 20), (22, 21)])         # its peak pixel and a neighbour
    prefix = run_difference(tmp_path, files)
    work = prefix / "diff"
    image = forced.open_image(str(work / "awaicgen_output_mosaic_image_resampled_gainmatched.fits.gz"),
                              str(work / "awaicgen_output_mosaic_uncert_image_resampled_gainmatched.fits.gz"))
    at = np.array([x + 1.0]), np.array([y + 1.0])          # one-based, as the packet stage takes them
    psf = forced.load_psf(str(work / "sciimage_psf_f184_sca07_normalized.fits.gz"))    # the synthetic stars' own
    (flux,), (fluxerr,), _ = forced.psfphot(image.data, image.error, image.mask, psf, *at)
    truth = dn / EXPTIME * manifest(prefix)["difference"]["scalefacref"]
    assert abs(flux - truth) < 5 * fluxerr < 0.1 * truth
    _, _, (flags,) = forced.apphot(image.data, image.error, image.mask, *at, diameter=6.0)
    assert flags & forced.FLAG_AP_MASKED


def test_the_published_source_set_is_sffts_positive_catalog(tmp_path, files, fakes, monkeypatch):
    runner, catalog = fakes
    kit = difference.toolkit()

    def zogy_ids_apart(settings_, **kwargs):  # the fake's catalogs are alike; ZOGY's ids are moved
        outcome = catalog(settings_, **kwargs)
        if "zogy" in kwargs["label"] and kwargs["parquet"] and outcome.produced:
            table = pq.read_table(kwargs["parquet"])
            ids = table.column("id").to_numpy() + 1000
            pq.write_table(table.set_column(0, "id", pa.array(ids)), kwargs["parquet"])
        return outcome

    monkeypatch.setattr(difference, "toolkit", lambda: difference.Toolkit(
        runner=runner, sip_to_pv=kit.sip_to_pv, psf_catalog=zogy_ids_apart,
        reference_psf=kit.reference_psf, rb_model=kit.rb_model, rb_classifier=kit.rb_classifier))
    prefix = run_difference(tmp_path, files)
    work = prefix / "diff"
    sfft_catalog = pq.read_table(work / "sfftdiffimage_masked_psfcat.parquet")
    zogy_catalog = pq.read_table(work / "zogy_diffimage_masked_psfcat.parquet")
    (row,) = read(prefix, "diffimages")
    header = fits.getheader(work / "sfftdiffimage_masked.fits")
    expected, _ = source_set(
        sfft_catalog, KEY, PID, MJDOBS, header["NAXIS1"], header["NAXIS2"],
        max_sources=THIN["difference"]["max_sources"],
        **sources_prefilter(THIN["difference"]))
    sources = read(prefix, "sources")
    assert [(s["sid"], s["xfit"], s["yfit"]) for s in sources] == [
        (s["sid"], s["xfit"], s["yfit"]) for s in expected.to_pylist()]
    assert sources and not {s["sid"] for s in sources} & set(zogy_catalog.column("id").to_pylist())
    assert all(s["isdiffpos"] for s in sources)
    assert manifest(prefix)["difference"]["differencer"] == "sfft"


def test_the_packet_stage_reads_resolve_to_sffts_files_beside_the_published_image(
        tmp_path, files, fakes):
    """The packet stage takes the cutout and forced photometry files beside ``diffimages.filename``."""
    prefix = run_difference(tmp_path, files)
    (row,) = read(prefix, "diffimages")
    plain = row["filename"].rsplit("/", 1)[-1].removesuffix(".gz")
    assert plain == "sfftdiffimage_masked.fits"
    beside = {forced.DIFF_PSF_BASENAMES[plain], forced.DIFF_UNCERT_BASENAMES[plain],
              forced.SCI_ERROR_BASENAME, *CUTOUT_FILES.values()}
    assert beside >= {"sfftdiffpsf.fits", "sfftdiffimage_uncert_masked.fits"}
    published = frozenset(manifest(prefix)["difference"]["published"]["files"])
    assert forced.SCI_ERROR_BASENAME in published
    for name in beside:
        assert (prefix / "diff" / neighbour(name, row["filename"], published)).is_file(), name


def test_the_shipped_default_publishes_sffts_cross_convolved_block(tmp_path, files, fakes):
    """The shipped SFFT block cross-convolves: its decorrelated image is the published one."""
    body = settings()
    body["difference"]["sfft"] = copy.deepcopy(THIN["difference"]["sfft"])
    prefix = run_difference(tmp_path, files, body=body)
    assert manifest(prefix)["difference"]["differencer"] == "sfft"
    (row,) = read(prefix, "diffimages")
    assert row["filename"].endswith("/diff/sfftdiffimage_dconv_masked.fits")
    for name in ("sfftsoln_cconv", "sfftdiffimage_dconv_masked_negative", "sfftdiffimage_cconv_masked",
                 "sfftdiffimage_cconv_masked_negative"):  # the cross-convolved pair too
        assert (prefix / "diff" / f"{name}.fits.gz").is_file(), name
    for name in ("sfftdiffimage_cconv_masked", "sfftdiffimage_cconv_masked_negative"):  # detected on
        assert (prefix / "diff" / f"{name}.txt").is_file(), name


def test_under_sfft_every_candidate_is_scored_and_each_source_carries_its_score(tmp_path, files,
                                                                             fakes):
    prefix = run_difference(tmp_path, files)
    work = prefix / "diff"
    scored = pq.read_table(work / "sfftdiffimage_masked_psfcat.parquet")
    assert scored.column_names[-2:] == ["rb_score", "rb_label"]
    assert "rb_score" not in pq.read_table(work / "sfftdiffimage_masked_psfcat_negative.parquet").column_names
    assert "rb_score" not in pq.read_table(work / "zogy_diffimage_masked_psfcat.parquet").column_names
    rb = manifest(prefix)["difference"]["rb"]
    assert rb["rows"] == rb["scored"] == scored.num_rows > 0
    assert rb["version"] == "2026-10-06_canonical9_seed42"
    by_id = dict(zip(scored.column("id").to_pylist(), zip(scored.column("rb_score").to_pylist(),
                                                           scored.column("rb_label").to_pylist())))
    sources = read(prefix, "sources")
    assert sources and all((s["rb"], s["rblabel"]) == pytest.approx(by_id[s["sid"]]) for s in sources)


def _unprefiltered(prefix: Path, catalog: str) -> list[int]:
    """The source ids kept with no prefilter: bounds, finite ratio, the cap."""
    header = fits.getheader(next((prefix / "diff").glob("*diffimage_masked.fits.gz")))
    table, _ = source_set(pq.read_table(prefix / "diff" / catalog), KEY, PID, MJDOBS,
                          header["NAXIS1"], header["NAXIS2"], max_sources=THIN["difference"]["max_sources"])
    return table.column("sid").to_pylist()


def test_sfft_with_the_prefilter_disabled_keeps_the_set_before_it(tmp_path, files, fakes,
                                                                  monkeypatch):
    """No sumrat on any source, so the prefilter would drop every one; "" bypasses all of it."""
    monkeypatch.setattr(difference.columns, "add_pixel_columns", lambda *args: 0)
    prefix = run_difference(tmp_path, files,
                            body=settings(sources_database_prefilter=NO_SOURCES_PREFILTER))
    expected = _unprefiltered(prefix, "sfftdiffimage_masked_psfcat.parquet")
    assert expected and [s["sid"] for s in read(prefix, "sources")] == expected


def test_the_kernel_fit_masking_keys_reach_sfft_and_a_body_without_them_runs_it_unmasked(
        tmp_path, files, fakes):
    """A run created before [difference.sfft]'s kernel-fit masking keys existed lacks them: its SFFT
    command is the empty keys' one; each key set reaches the command."""
    runner, _ = fakes
    masks = ("sfft_zero_margin", "sfft_bsmask_isoarea", "sfft_bsmask_isofactor")
    older = settings()
    for key in masks:
        del older["difference"]["sfft"][key]
    for name, body in (("older", older), ("empty", settings()),
                       ("set", settings(sfft=dict(zip(masks, ("2", "2000", "2.0")))))):
        (tmp_path / name).mkdir()
        run_difference(tmp_path / name, files, body=body)
    older_cmd, empty_cmd, set_cmd = runner.shell_calls
    assert older_cmd.replace(str(tmp_path / "older"), "") == empty_cmd.replace(str(tmp_path / "empty"), "")
    assert "--zeromargin" not in older_cmd and "--bsmaskisoarea" not in older_cmd
    assert "--zeromargin 2" in set_cmd and "--bsmaskisoarea 2000 --bsmaskisofactor 2.0" in set_cmd


def test_run_zogy_false_skips_zogy_and_publishes_the_same_sfft_rows(tmp_path, files, fakes):
    """[difference.zogy] run_zogy false: no ZOGY command, file or catalog, no ZOGY bit
    even where its SExtractor catalogs would fail, and SFFT's rows as with ZOGY run."""
    runner, catalog = fakes
    zogy_labels = ("positive zogy difference image", "negative zogy difference image")
    runner.sextractor_fail = ("zogy_diffimage",)
    (tmp_path / "with").mkdir()
    (tmp_path / "without").mkdir()
    with_zogy = run_difference(tmp_path / "with", files)
    assert "zogy" in runner.tools_called()
    runner.calls.clear(); runner.shell_calls.clear(); catalog.calls.clear()
    prefix = run_difference(tmp_path / "without", files, body=settings(zogy={"run_zogy": False}))
    assert "zogy" not in runner.tools_called() and "sfft" in runner.tools_called()
    assert not [c for c in catalog.calls if c["label"] in zogy_labels]
    assert not [p.name for p in prefix.rglob("*") if "zogy" in p.name or "scorr" in p.name]
    m = manifest(prefix)["difference"]
    assert m["differencer"] == "sfft" and m["zogy_source_counts"] is None
    (row,) = read(prefix, "diffimages")
    zogy_bits = catalog_outcome_bit("zogy", "positive") | catalog_outcome_bit("zogy", "negative")
    (with_row,) = read(with_zogy, "diffimages")
    assert with_row["infobitssci"] & zogy_bits == zogy_bits and row["infobitssci"] & zogy_bits == 0
    assert with_row["infobitssci"] & ~zogy_bits == row["infobitssci"]
    assert row["filename"].endswith("/diff/sfftdiffimage_masked.fits")
    for table in ("sources", "xsources", "objects", "memberships", "xobjects", "xmemberships"):
        assert read(prefix, table) == read(with_zogy, table), table
    assert read(prefix, "sources")


def test_a_nonzero_sfft_exit_fails_the_job_without_falling_back_to_zogy(tmp_path, files, fakes):
    runner, _ = fakes
    runner.sfft_exit_code = 3
    with pytest.raises(ToolFailed) as failed:
        run_difference(tmp_path, files)
    assert (failed.value.tool, failed.value.returncode) == ("sfft", 3)
    assert not (tmp_path / "prefix" / "manifest.json").exists()


def test_skip_loading_sources_records_declares_an_empty_set_and_still_loads_xsources(
        tmp_path, files, fakes):
    (tmp_path / "loaded").mkdir()
    (tmp_path / "skipped").mkdir()
    loaded = manifest(run_difference(tmp_path / "loaded", files))
    prefix = run_difference(tmp_path / "skipped", files,
                            body=settings(skip_loading_sources_records=True))
    recorded = manifest(prefix)
    assert [o["table"] for o in recorded["outputs"]] == [
        "diffimages", "sources", "xsources", "diffimmeta", "objects", "memberships", "xobjects",
        "xmemberships"]
    assert "sources" in recorded["empty_ok"]
    assert read(prefix, "sources") == [] and read(prefix, "xsources")
    assert set(pq.read_schema(prefix / "sources.parquet").names) == schema_columns("sources")
    assert read(prefix, "objects") == [] and read(prefix, "memberships") == []
    assert read(prefix, "xmemberships")                   # the xsources are still cross-matched
    assert recorded["difference"]["sources_loaded"] is False
    assert loaded["difference"]["sources_loaded"] is True
    # The quality metrics are the computed set's either way.
    for name in ("n_sources", "n_candidates", "core_fraction"):
        assert recorded["metrics"].get(name) == loaded["metrics"].get(name)


@pytest.mark.parametrize("value", ["yes", 1, None])
def test_skip_loading_sources_records_must_be_a_boolean(value):
    body = settings(skip_loading_sources_records=value)["difference"]
    with pytest.raises(ValueError, match="skip_loading_sources_records"):
        difference.check_settings(body)


def test_tools_run_in_dev_order_with_the_reference_background_from_bkgest(tmp_path, files, fakes):
    runner, _ = fakes
    run_difference(tmp_path, files)
    assert runner.tools_called() == [
        "sextractor",                   # science-image catalog
        "swarp", "swarp", "swarp",      # reference image, coverage map, uncertainty
        "bkgest", "bkgest",             # science image, then the resampled reference
        "sextractor", "sextractor",     # gain-match catalogs, science then reference
        "zogy",
        "sextractor", "sextractor",     # ZOGY positive, negative
        "sextractor", "sextractor",     # SFFT positive, negative
        "sextractor", "sextractor",     # naive positive, negative
        "sfft",
    ]
    swarp = [c for c in runner.calls if c[0].endswith("swarp")]
    assert [c[c.index("-SUBTRACT_BACK") + 1] for c in swarp] == ["N", "N", "N"]
    reference_bkgest = [c for c in runner.calls if c[0].endswith("bkgest")][1]
    assert reference_bkgest[reference_bkgest.index("-i") + 1] == (
        "awaicgen_output_mosaic_image_resampled_bkgest_input.fits")


def test_the_classifier_is_loaded_once_from_the_fetched_model_and_scores_every_catalog(
        tmp_path, fakes, monkeypatch):
    """The real/bogus classifier runs in the stage's process: loaded once per job from the
    model ``rb_model`` fetched, it scores both PSF-fit catalogs and the SExtractor sources."""
    runner, catalog = fakes
    loaded, classifier = [], FakeRbClassifier()

    def load(model, rubrat):
        loaded.append(model.prefix)
        return classifier

    monkeypatch.setattr(difference, "toolkit", lambda: difference.Toolkit(
        runner=runner, sip_to_pv=fake_sip_to_pv, psf_catalog=catalog,
        reference_psf=FakeReferencePsf(), rb_model=fake_rb_model, rb_classifier=load))
    prefix = run_difference(tmp_path, write_epoch(tmp_path / "inputs", vanished=True))
    d = manifest(prefix)["difference"]
    assert loaded == [d["rb"]["model"]]
    rows = [d["rb"]["rows"], d["rb_negative"]["rows"]]
    assert [call["rows"] for call in classifier.calls[:2]] == rows
    assert len(classifier.calls) == 2 + len(d["xsources"]["scored"])


def test_each_scoring_call_s_rows_and_session_runs_are_the_job_s_metrics(tmp_path, fakes, monkeypatch):
    """The four scoring calls (both PSF-fit catalogs, both xsources signs) on the job's one
    session: each its rows and session runs, and the session's settings, in the metrics."""
    runner, catalog = fakes
    classifier = FakeRbClassifier()
    monkeypatch.setattr(difference, "toolkit", lambda: difference.Toolkit(
        runner=runner, sip_to_pv=fake_sip_to_pv, psf_catalog=catalog,
        reference_psf=FakeReferencePsf(), rb_model=fake_rb_model,
        rb_classifier=lambda model, rubrat: classifier))
    prefix = run_difference(tmp_path, write_epoch(tmp_path / "inputs", vanished=True))
    m = manifest(prefix)["metrics"]
    calls = ["psf_positive", "psf_negative"] + [f"xs_{s}" for s in manifest(prefix)["difference"]["xsources"]["scored"]]
    assert [m[f"rb_{c}_rows"] for c in calls] == [call["rows"] for call in classifier.calls]
    assert all(m[f"rb_{c}_runs"] == 1 for c in calls)
    assert m["rb_intra_op_threads"] == m["rb_vcpus"] == 1 and m["rb_inter_op_threads"] == 1
    assert m["rb_score_ms"] >= 0


def test_zogy_gets_the_reference_psf_measured_on_the_resampled_reference(
        tmp_path, files, fakes, refpsf):
    runner, _ = fakes
    prefix = run_difference(tmp_path, files)
    zogy = next(a for a in runner.calls if a[1].endswith("py_zogy.py"))
    assert zogy[4:6] == ["sciimage_psf_f184_sca07_normalized.fits", "refimage_psf.fits"]
    (call,) = refpsf.calls
    # The 65 x 65 resampled reference less its uncovered 3-column strip (coverage 0).
    assert call["shape"] == (65, 65) and call["usable"] == 65 * 62
    stamp = fits.getdata(prefix / "diff" / "refimage_psf.fits.gz")
    assert stamp.shape == (61, 61) and stamp.sum() == pytest.approx(1.0, abs=1e-5)


def test_the_manifest_records_the_reference_psf_metrics(tmp_path, files, fakes, refpsf):
    recorded = manifest(run_difference(tmp_path, files))
    metrics = recorded["metrics"]
    assert {"refpsf_sigma_px", "refpsf_stars", "sci_psf_sigma_px", "psf_centroid_offset_x_px",
            "psf_centroid_offset_y_px", "psf_centroid_offset_radial_px", "ref_sigma_px",
            "ref_sci_sigma_ratio", "noise_correlation",
            "usable_fraction", "n_candidates", "n_sources", "n_sources_snr_gt20",
            "refpsf_s", "pixel_columns_s", "gzip_s"} <= set(metrics)
    # Every metric is a number; one the job cannot make is absent (the fake finds no stars).
    assert all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in metrics.values())
    assert not {"core_fraction", "registration_dx_px"} & set(metrics)
    # The quality metrics are the positive sources'; the negatives are counted beside them.
    assert metrics["n_sources"] == recorded["difference"]["sources_kept"]["positive"]
    assert metrics["n_candidates"] == recorded["difference"]["sources_before_cap"]["positive"]
    assert metrics["n_sources_negative"] == recorded["difference"]["sources_kept"]["negative"]
    assert 0 < metrics["usable_fraction"] <= 1
    assert (metrics["refpsf_sigma_px"], metrics["refpsf_stars"]) == (refpsf.sigma, refpsf.stars)
    assert metrics["ref_sigma_px"] == refpsf.sigma
    assert metrics["noise_correlation"] > 0
    # The science PSF is the fixture's 9 x 9 Gaussian of sigma 1.2, centred.
    assert refpsf.calls[0]["science_psf_shape"] == (9, 9)
    assert 1.0 < metrics["sci_psf_sigma_px"] < 1.2
    assert (metrics["psf_centroid_offset_x_px"], metrics["psf_centroid_offset_y_px"]) == \
        pytest.approx((0.0, 0.0), abs=1e-6)
    assert recorded["difference"]["refpsf"]["stars"] == refpsf.stars


def test_sfft_and_naive_catalogs_take_their_detection_overrides(tmp_path, files, fakes):
    runner, _ = fakes
    run_difference(tmp_path, files)
    catalogs = [c for c in runner.calls if c[0].endswith("sex")
                and "rapidSexParamsDiffImage.inp" in c[c.index("-PARAMETERS_NAME") + 1]]
    zogy, sfft_runs, naive_runs = catalogs[:2], catalogs[2:4], catalogs[4:]

    def option(call, name):
        return call[call.index(name) + 1]

    assert {option(c, "-DETECT_MINAREA") for c in zogy} == {"5"}
    assert {option(c, "-FILTER") for c in zogy} == {"N"}
    for call in sfft_runs + naive_runs:
        assert (option(call, "-FILTER"), option(call, "-DETECT_MINAREA")) == ("Y", "2")
        assert option(call, "-FILTER_NAME") == f"{cdf_dir()}/rapidSexDiffImageSfftFilter.conv"
    # The negative SFFT catalog is named after its detection image.
    assert option(sfft_runs[1], "-CATALOG_NAME") == "sfftdiffimage_masked_negative.txt"


def _difference_catalog_calls(runner):
    return [c for c in runner.calls if c[0].endswith("sex")
            and "rapidSexParamsDiffImage.inp" in c[c.index("-PARAMETERS_NAME") + 1]]


def test_every_difference_catalog_takes_the_l2_dq_as_its_flag_image(tmp_path, fakes):
    """Rapid_docs decision difference-dq-flags: one flag image, all six runs, the DQ bits in the catalogs."""
    runner, _ = fakes
    dq = np.zeros((NAXIS, NAXIS), dtype=np.uint32)
    x, y = int(TRANSIENT[0]), int(TRANSIENT[1])
    dq[y - 1:y + 2, x - 1:x + 2] = np.uint32(1 << 31) | 4     # bit 31 and JUMP_DET under the transient
    prefix = run_difference(tmp_path, write_epoch(tmp_path / "inputs", dq=dq))
    calls = _difference_catalog_calls(runner)
    assert len(calls) == 6                                     # ZOGY, SFFT and naive, both signs
    flag_image = SCIENCE_NAME.removesuffix(".gz").replace(".fits", "_dqflags.fits")
    for call in calls:
        assert call[call.index("-FLAG_IMAGE") + 1] == flag_image
        assert call[call.index("-FLAG_TYPE") + 1] == "OR"
    # The other SExtractor runs name no flag image.
    assert all("-FLAG_IMAGE" not in c for c in runner.calls if c[0].endswith("sex") and c not in calls)
    work = prefix / "diff"
    assert not (work / flag_image).exists() and not (work / (flag_image + ".gz")).exists()
    catalog = pq.read_table(work / "sfftdiffimage_masked.parquet").to_pydict()
    flagged = [(f, n) for f, n, cx, cy in zip(catalog["IMAFLAGS_ISO"], catalog["NIMAFLAGS_ISO"],
                                             catalog["X_IMAGE"], catalog["Y_IMAGE"])
               if abs(cx - 1 - x) <= 1 and abs(cy - 1 - y) <= 1]
    assert flagged == [(2 ** 31 + 4, 1)]
    assert sum(f != 0 for f in catalog["IMAFLAGS_ISO"]) == 1
    assert any(line.split()[catalog_column(work / "sfftdiffimage_masked.txt", "IMAFLAGS_ISO")] == "2147483652"
               for line in (work / "sfftdiffimage_masked.txt").read_text().splitlines()
               if not line.startswith("#"))


def catalog_column(path: Path, name: str) -> int:
    """The zero-based column of ``name`` in a SExtractor ASCII_HEAD catalog."""
    for line in path.read_text().splitlines():
        fields = line.split()
        if line.startswith("#") and len(fields) > 2 and fields[2] == name:
            return int(fields[1]) - 1
    raise KeyError(name)


def test_without_dq_the_flag_image_is_all_zero_and_every_catalog_is_made(tmp_path, files, fakes):
    runner, _ = fakes
    prefix = run_difference(tmp_path, files)
    calls = _difference_catalog_calls(runner)
    assert len(calls) == 6 and all("-FLAG_IMAGE" in c for c in calls)
    (row,) = read(prefix, "diffimages")
    assert not row["infobitssci"] & 63                         # no catalog-not-made bit
    catalog = pq.read_table(prefix / "diff" / "sfftdiffimage_masked.parquet").to_pydict()
    assert catalog["IMAFLAGS_ISO"] and not any(catalog["IMAFLAGS_ISO"]) and not any(catalog["NIMAFLAGS_ISO"])


@pytest.mark.parametrize("differencers", [{}, {"zogy": {"run_zogy": False},
                                               "naive_diffimage": {"naive_diffimage_flag": False}}],
                         ids=["all", "sfft-only"])
def test_catalog_magnitudes_are_on_the_science_zero_point_and_the_gain_match_stays_at_zero(
        tmp_path, files, fakes, differencers):
    """Every difference catalog, however many differencers run, takes the science ZPTMAG."""
    runner, _ = fakes
    body = settings(**differencers)
    run_difference(tmp_path, files, body=body)
    sex = [c for c in runner.calls if c[0].endswith("sex")]
    by_params = {}
    for call in sex:
        params = Path(call[call.index("-PARAMETERS_NAME") + 1]).name
        by_params.setdefault(params, []).append(float(call[call.index("-MAG_ZEROPOINT") + 1]))
    assert by_params["rapidSexParamsSciImage.inp"] == [ZPTMAG]
    assert by_params["rapidSexParamsDiffImage.inp"] and set(by_params["rapidSexParamsDiffImage.inp"]) == {ZPTMAG}
    assert set(by_params["rapidSexParamsGainMatch.inp"]) == {0.0}
    for table in ("sextractor_sciimage", "sextractor_diffimage", "sextractor_gainmatch"):
        assert body["difference"][table]["sextractor_mag_zeropoint"] == "0.0"


def test_a_science_image_without_zptmag_leaves_the_catalog_zero_point_and_warns(tmp_path, caplog):
    image = tmp_path / "sci.fits"
    fits.PrimaryHDU().writeto(image)
    body = settings()["difference"]
    with caplog.at_level("WARNING"):
        assert difference.with_catalog_zero_point(body, image) is body
    assert "no ZPTMAG" in caplog.text


def test_the_naive_subtraction_makes_no_psf_fit_catalog_and_sets_no_naive_bit(
        tmp_path, files, fakes):
    _, catalog = fakes
    labels = ("positive naive difference image", "negative naive difference image")
    catalog.fail = labels
    prefix = run_difference(tmp_path, files)
    assert not [c for c in catalog.calls if c["label"] in labels]
    (row,) = read(prefix, "diffimages")
    naive_bits = catalog_outcome_bit("naive", "positive") | catalog_outcome_bit("naive", "negative")
    assert row["infobitssci"] & naive_bits == 0


def test_the_sfft_image_is_masked_by_the_reference_coverage(tmp_path, files, fakes, monkeypatch):
    seen = {}
    trim = difference.trim

    def look_then_trim(work_dir, **kept):   # the trim gzips the image; read it first, not mapped
        seen["masked"] = fits.getdata(work_dir / "sfftdiffimage_masked.fits", memmap=False)
        seen["unmasked"] = (work_dir / "sfftdiffimage_unmasked.fits").is_file()
        return trim(work_dir, **kept)

    monkeypatch.setattr(difference, "trim", look_then_trim)
    run_difference(tmp_path, files)
    assert np.isnan(seen["masked"][:, :3]).all() and np.isfinite(seen["masked"][:, 10:-10]).any()
    assert seen["unmasked"]



def test_the_pixel_columns_add_three_columns_and_change_nothing_else(tmp_path, files, fakes,
                                                                    monkeypatch):
    """Identical inputs with the columns step and without it: the
    same source ids in the same order, every other column of every row and catalog, and every
    published image's pixels; the SFFT catalogs and the source set gain sumrat, nneg and nbad."""
    (tmp_path / "with").mkdir()
    (tmp_path / "without").mkdir()
    unfiltered = settings(sources_database_prefilter=NO_SOURCES_PREFILTER,  # no sumrat, no cut
                          xsources_database_prefilter={"sumrat_prefilter_threshold": ""})
    after = run_difference(tmp_path / "with", files, body=unfiltered)
    monkeypatch.setattr(difference.columns, "add_pixel_columns", lambda *args: 0)
    before = run_difference(tmp_path / "without", files, body=unfiltered)
    new = ["sumrat", "nneg", "nbad"]
    old_sources, new_sources = (pq.read_table(p / "sources.parquet") for p in (before, after))
    assert new_sources.num_rows and new_sources.column("sid").equals(old_sources.column("sid"))
    kept = [c for c in old_sources.column_names if c not in new]
    assert new_sources.select(kept).equals(old_sources.select(kept))
    assert all(old_sources.column(c).null_count == old_sources.num_rows for c in new)
    assert all(new_sources.column(c).null_count < new_sources.num_rows for c in new)
    for path in sorted((before / "diff").iterdir()):
        twin = after / "diff" / path.name
        if path.suffix == ".parquet":
            old, now = pq.read_table(path), pq.read_table(twin)
            gained = new if path.name.startswith("sfft") and "psfcat" in path.name else []
            assert sorted(now.column_names) == sorted(old.column_names + gained), path.name
            assert now.select(old.column_names).equals(old), path.name
        elif path.suffix == ".txt":
            assert twin.read_text() == path.read_text(), path.name
        else:
            np.testing.assert_array_equal(fits.getdata(twin), fits.getdata(path), err_msg=path.name)
    ignore = {"filename", "checksum"}           # the prefix's own URI; the gzip of a DATE card
    assert [{k: v for k, v in r.items() if k not in ignore} for r in read(before, "diffimages")] == [
        {k: v for k, v in r.items() if k not in ignore} for r in read(after, "diffimages")]


def test_max_sources_caps_each_sign_and_records_the_count_before_it(tmp_path, fakes):
    files = write_epoch(tmp_path / "inputs", vanished=True)
    prefix = run_difference(tmp_path, files, body=settings(max_sources=1))
    recorded = manifest(prefix)["difference"]
    assert recorded["sources_kept"] == {"positive": 1, "negative": 1}
    assert len(read(prefix, "sources")) == 2
    assert all(recorded["sources_before_cap"][sign] >= 1 for sign in ("positive", "negative"))


def test_the_negative_psf_fit_catalog_loads_into_sources_scored_and_associated(tmp_path, fakes):
    """The negative SFFT PSF-fit catalog is loaded too, isdiffpos false: a star that
    vanished from the science image is a negative source, numbered after the positive catalog's
    ids, scored on the negated difference, and associated as a positive one is; the quality
    metrics stay the positive sources'."""
    runner, _ = fakes
    files = write_epoch(tmp_path / "inputs", vanished=True)
    body = settings()
    body["associate"]["min_snr"] = 1.0
    prefix = run_difference(tmp_path, files, body=body)
    recorded = manifest(prefix)
    work = prefix / "diff"
    positive_ids = pq.read_table(work / "sfftdiffimage_masked_psfcat.parquet").column("id").to_pylist()
    negative = pq.read_table(work / "sfftdiffimage_masked_psfcat_negative.parquet")
    assert negative.num_rows > 0 and negative.column_names[-2:] == ["rb_score", "rb_label"]
    sources = read(prefix, "sources")
    negatives = [s for s in sources if not s["isdiffpos"]]
    positives = [s for s in sources if s["isdiffpos"]]
    assert negatives and positives
    assert sorted(s["sid"] for s in negatives) == sorted(
        max(positive_ids) + i for i in negative.column("id").to_pylist())
    assert len({s["sid"] for s in sources}) == len(sources)
    assert all(s["rb"] is not None for s in negatives)
    assert any(abs(s["xfit"] - 46.0) < 1.5 and abs(s["yfit"] - 30.0) < 1.5 for s in negatives)
    d, metrics = recorded["difference"], recorded["metrics"]
    assert d["sources_kept"] == {"positive": len(positives), "negative": len(negatives)}
    assert d["rb_negative"]["scored"] == negative.num_rows == metrics["n_rb_scored_negative"]
    assert (metrics["n_sources"], metrics["n_sources_negative"]) == (len(positives), len(negatives))
    members = {m["sid"] for m in read(prefix, "memberships")}
    assert {s["sid"] for s in negatives} <= members


def test_the_manifest_records_the_xsources_counts_the_gate_reads(tmp_path, files, fakes):
    """n_xsources_read_positive is the positive SExtractor catalog's rows before the cuts and
    n_xsources_snr_gt20 the kept positive xsources above PSF-fit S/N 20 (decision-gate-xsources-fraction)."""
    prefix = run_difference(tmp_path, files)
    recorded = manifest(prefix)
    metrics, xsources = recorded["metrics"], read(prefix, "xsources")
    assert metrics["n_xsources_read_positive"] == recorded["difference"]["xsources"]["read"]["positive"]
    assert metrics["n_xsources_read_positive"] >= sum(1 for x in xsources if x["isdiffpos"])
    assert metrics["n_xsources_snr_gt20"] == sum(
        1 for x in xsources if x["isdiffpos"] and x["snrfit"] is not None and x["snrfit"] > 20)



def test_the_published_sfft_sextractor_catalogs_carry_the_extra_columns_on_every_source(tmp_path, files, fakes):
    """Both SFFT SExtractor catalogs gain the extra columns on every row, before the prefilter,
    and each has a Parquet copy of the same rows (decision-sfft-catalog-extra-columns)."""
    prefix = run_difference(tmp_path, files)
    recorded, kept = manifest(prefix), read(prefix, "xsources")
    names = [name for _, name, _, _ in xsources.CATALOG_COLUMNS]
    for sign, suffix in (("positive", ""), ("negative", "_negative")):
        catalog = xsources.read_catalog(prefix / "diff" / f"sfftdiffimage_masked{suffix}.txt")
        table = pq.read_table(prefix / "diff" / f"sfftdiffimage_masked{suffix}.parquet")
        written = names if "RB_SCORE" in catalog.colnames else names[:-2]   # rb only when scored
        assert catalog.colnames[-len(written):] == written and table.column_names[-len(written):] == written
        assert len(catalog) == table.num_rows == recorded["difference"]["xsources"]["read"][sign]
        assert len(catalog) >= sum(1 for x in kept if x["isdiffpos"] == (sign == "positive"))
        # The xsources' sumrat is the catalog's, by source number.
        sumrat = dict(zip(table.column("NUMBER").to_pylist(), table.column("SUMRAT").to_pylist()))
        for x in kept:
            if x["isdiffpos"] == (sign == "positive") and x["sumrat"] is not None:
                assert x["sumrat"] == pytest.approx(sumrat[x["num"]], rel=1e-6)

def test_a_job_writes_dev_s_diffimmeta_row_with_the_gates_numbers(tmp_path, files, fakes):
    """diffimmeta carries its columns from the job's gain match and both signs' SExtractor rows,
    of the image's field and that field's centre, and the gate's numbers from its metrics
    (decision-diffimmeta)."""
    prefix = run_difference(tmp_path, files)
    recorded = manifest(prefix)
    d, metrics = recorded["difference"], recorded["metrics"]
    (meta,) = read(prefix, "diffimmeta")
    (image,) = read(prefix, "diffimages")
    hp6, hp9 = healpix_indexes(*field_center(image["field"]))
    assert {k: meta[k] for k in ("pid", "field", "hp6", "hp9", "fid", "sca")} == {
        "pid": PID, "field": image["field"], "hp6": hp6, "hp9": hp9, "fid": KEY["fid"], "sca": KEY["sca"]}
    counts = d["sfft_source_counts"]["sextractor"]
    assert meta["nsexcatsources"] == counts["positive"] + counts["negative"]
    assert meta["nsexcatsources"] >= meta["n_xsources_read_positive"]
    residual = d["registration_residual"]
    assert [meta[k] for k in ("scalefacref", "dxrmsfin", "dyrmsfin", "dxmedianfin", "dymedianfin")] == \
        pytest.approx([d["scalefacref"], residual["x_rms"], residual["y_rms"], residual["x_median"],
                       residual["y_median"]], rel=1e-6)
    assert meta["n_xsources_read_positive"] == metrics["n_xsources_read_positive"]
    assert meta["n_xsources_prefiltered"] == d["xsources"]["kept"]["positive"]
    assert meta["n_xsources_snr_gt20"] == metrics["n_xsources_snr_gt20"]
    assert meta["usable_fraction"] == pytest.approx(metrics["usable_fraction"], rel=1e-6)
    # The fake finds no stars: the residuals and the registration offset are not computed.
    assert (meta["core_fraction"], meta["ring_fraction"], meta["registration_px"]) == (None, None, None)
    for name in ("sciimage_gmedian", "sciimage_gdatascale", "sciimage_percentpixsat", "sciimage_fwhm"):
        assert meta[name] == pytest.approx(metrics[name], rel=1e-6), name
    # The resampled reference's PSF measurement (decision-infobitssci-refpsf-bits).
    for name in difference.REFPSF_NUMBERS:
        if d["refpsf"]["measurement"][name] is None:
            assert meta[name] is None and name not in metrics, name
            continue
        assert meta[name] == pytest.approx(d["refpsf"]["measurement"][name], rel=1e-6), name
        assert meta[name] == pytest.approx(metrics[name], rel=1e-6), name
    assert meta["refpsf_stars"] == 40
    # The fake's measurement chose no stars, so no science star was measured.
    assert (meta["sci_star_sigma_px"], meta["ref_sci_added_variance_px2"]) == (None, None)
    assert meta["psf_centroid_offset_radial_px"] == pytest.approx(
        np.hypot(meta["psf_centroid_offset_x_px"], meta["psf_centroid_offset_y_px"]), abs=1e-6)


def test_refpsf_numbers_are_the_measurement_and_on_too_few_stars_the_count_that_passed():
    from rapidpipe.science.difference.refpsf import ReferencePsf, TooFewStars

    measured = ReferencePsf(stamp=np.ones((3, 3)) / 9, stars=38, detections=90, passed_cuts=38, sigma_px=1.08,
                            centroid_px=(0.04, -0.01), star_sigma_px=1.1)
    numbers = difference.refpsf_numbers(measured, (0.01, 0.03, 0.947), None)
    assert set(numbers) == set(difference.REFPSF_NUMBERS)
    assert (numbers["refpsf_stars"], numbers["refpsf_sigma_px"], numbers["ref_sigma_px"]) == (38, 1.08, 1.1)
    assert numbers["sci_psf_sigma_px"] == 0.947
    assert numbers["ref_sci_sigma_ratio"] == pytest.approx(1.1 / 0.947)
    assert (numbers["psf_centroid_offset_x_px"], numbers["psf_centroid_offset_y_px"]) == pytest.approx((0.03, -0.04))
    assert numbers["psf_centroid_offset_radial_px"] == pytest.approx(0.05)      # sqrt(0.03**2 + 0.04**2)
    few = difference.refpsf_numbers(None, (0.0, 0.0, 0.947), TooFewStars(7))
    assert few == {**dict.fromkeys(difference.REFPSF_NUMBERS), "refpsf_stars": 7, "sci_psf_sigma_px": 0.947}
    other = difference.refpsf_numbers(None, (0.0, 0.0, 0.947), ValueError("centroid still off"))
    assert other == {**dict.fromkeys(difference.REFPSF_NUMBERS), "sci_psf_sigma_px": 0.947}
    assert difference.refpsf_numbers(measured, (0.0, 0.0, 0.0), None)["ref_sci_sigma_ratio"] is None


def test_diffimmeta_row_takes_the_registration_offset_and_leaves_what_was_not_computed_null():
    metrics = {"registration_dx_px": 0.3, "registration_dy_px": -0.4, "usable_fraction": 0.99,
               "core_fraction": 0.01, "ring_fraction": -0.005, "n_xsources_read_positive": 150,
               "n_xsources_snr_gt20": 12, "sciimage_gmedian": 0.5, "sciimage_gdatascale": 0.04,
               "sciimage_percentpixsat": 0.2, "sciimage_fwhm": 0.31}
    row = difference.diffimmeta_row(pid=1, key=KEY, field=FIELD_AT_RA_ZERO, nsexcatsources=150,
                                    scalefacref=1.1, gain_match=(0.05, 0.06, 0.01, -0.02),
                                    prefiltered=80, metrics=metrics)
    assert row["registration_px"] == [pytest.approx(0.5)]
    assert (row["n_xsources_prefiltered"], row["n_xsources_snr_gt20"], row["core_fraction"]) == ([80], [12], [0.01])
    assert (row["sciimage_gmedian"], row["sciimage_percentpixsat"], row["sciimage_fwhm"]) == ([0.5], [0.2], [0.31])
    bare = difference.diffimmeta_row(pid=1, key=KEY, field=FIELD_AT_RA_ZERO, nsexcatsources=0, scalefacref=1.0,
                                     gain_match=(0, 0, 0, 0), prefiltered=None,
                                     metrics={"registration_dx_px": 0.3})
    assert all(bare[k] == [None] for k in ("n_xsources_read_positive", "n_xsources_prefiltered",
                                            "n_xsources_snr_gt20", "usable_fraction", "registration_px",
                                            "core_fraction", "ring_fraction", "sciimage_gmedian",
                                            "sciimage_gdatascale", "sciimage_percentpixsat", "sciimage_fwhm",
                                            *difference.REFPSF_NUMBERS))
    pa.table(row, schema=difference.DIFFIMMETA_SCHEMA)
    pa.table(bare, schema=difference.DIFFIMMETA_SCHEMA)


def test_diffimmeta_s_healpix_indexes_are_of_a_field_centre_across_ra_zero():
    ra, dec = field_center(FIELD_AT_RA_ZERO)
    assert ra < 1.0 or ra > 359.0                   # the field straddles RA 0
    row = difference.diffimmeta_row(pid=1, key=KEY, field=FIELD_AT_RA_ZERO, nsexcatsources=0, scalefacref=1.0,
                                    gain_match=(0, 0, 0, 0), prefiltered=None, metrics={})
    assert (row["hp6"][0], row["hp9"][0]) == healpix_indexes(ra % 360.0, dec) == healpix_indexes(ra - 360.0, dec)


def _grade_inputs(recorded: dict) -> dict:
    """The numbers the job graded, read back from its manifest."""
    metrics = recorded["metrics"]
    return {**{k: metrics.get(k) for k in (
        "sciimage_gmedian", "sciimage_gdatascale", "sciimage_percentpixsat", "sciimage_fwhm", "sciimage_maglim",
        "usable_fraction", "registration_px", "n_xsources_read_positive", "n_xsources_snr_gt20",
        "core_fraction", "ring_fraction")},
        "sfft_n_pos_sxcat_sources": recorded["difference"]["sfft_source_counts"]["sextractor"]["positive"],
        "refpsf_failed": recorded["difference"]["refpsf"]["measure_error"] is not None,
        **recorded["difference"]["refpsf"]["measurement"]}


def test_infobitssci_is_the_grade_of_the_jobs_numbers_and_is_written_in_the_published_header(
        tmp_path, files, fakes):
    """decision-infobitssci-gate: the bits are set before the row is written and stamped before the gzip."""
    from rapidpipe.foundation import gate

    prefix = run_difference(tmp_path, files)
    recorded = manifest(prefix)
    (row,) = read(prefix, "diffimages")
    assert row["infobitssci"] == recorded["metrics"]["infobitssci"] == gate.grade(_grade_inputs(recorded))
    # The fake's epoch: a bright sky, a shallow image and a sparse catalog, nothing fatal.
    assert row["infobitssci"] == (1 << 6) | (1 << 10) | (1 << 11)
    published = prefix / "diff" / "sfftdiffimage_masked.fits"
    header = fits.getheader(published)
    assert (header["INFOBITS"], header["DBPID"], header["JOBID"]) == (row["infobitssci"], PID, 9)
    assert [header[f"BIT{b:02d}VAL"] for b in range(22)] == [1 << b for b in range(22)]
    assert header.comments["BIT10VAL"] == "SCIIMG MAGLIM is < 22 mag"
    assert header.comments["BIT21VAL"] == "RADIAL OFFSET REF-VS-SCI PSFS > 0.05"
    assert list(header).index("BIT18VAL") == list(header).index("BIT17VAL") + 1
    assert list(header).index("BIT00VAL") == list(header).index("JOBID") + 1
    import hashlib
    assert row["checksum"] == hashlib.md5(published.read_bytes()).hexdigest()


def test_the_runs_gate_thresholds_move_the_bits_and_the_header_comments(tmp_path, files, fakes):
    body = settings()
    body["gate"] = {"sciimage_gmedian_max": 1.0e6, "maglim_min": 5.0, "sfft_n_pos_sxcat_sources_min": 0}
    prefix = run_difference(tmp_path, files, body=body)
    (row,) = read(prefix, "diffimages")
    assert row["infobitssci"] == 0
    header = fits.getheader(prefix / "diff" / "sfftdiffimage_masked.fits")
    assert header.comments["BIT06VAL"] == "SCIIMG GMEDIAN > 1e+06 DN/S"
    assert header.comments["BIT10VAL"] == "SCIIMG MAGLIM is < 5 mag"


@pytest.mark.parametrize("gate_table, centroid, sci_star_sigma, bit", [
    ({"refpsf_stars_min": 41}, (0.0, 0.0), None, 18),              # the fake builds from 40 stars
    ({}, (0.0, 0.0), 1.33, 19),                                     # 1.37**2 - 1.33**2 = 0.108 px^2
    ({}, (0.0, 0.0), 0.90, 20),                                     # 1.067 px^2
    ({}, (0.0, 0.0), 1.25, None),                                   # 0.314 px^2, inside both
    ({}, (0.03, 0.05), None, 21),                                   # 0.058 px off the science PSF's
])
def test_the_resampled_references_psf_sets_bits_18_to_21(tmp_path, files, fakes, refpsf, monkeypatch,
                                                         gate_table, centroid, sci_star_sigma, bit):
    body = settings()
    body["gate"] = {"sciimage_gmedian_max": 1.0e6, "maglim_min": 5.0, "sfft_n_pos_sxcat_sources_min": 0,
                    **gate_table}
    refpsf.centroid = centroid
    if sci_star_sigma is not None:      # the science image's stars, at the measurement's own
        monkeypatch.setattr(difference.quality, "star_sigma", lambda image, stars: sci_star_sigma)
    prefix = run_difference(tmp_path, files, body=body)
    (row,) = read(prefix, "diffimages")
    assert row["infobitssci"] == (0 if bit is None else 1 << bit)
    (meta,) = read(prefix, "diffimmeta")
    if bit == 21:
        assert meta["psf_centroid_offset_radial_px"] > 0.05
    if sci_star_sigma is not None:
        assert meta["sci_star_sigma_px"] == pytest.approx(sci_star_sigma)
        assert meta["ref_sci_added_variance_px2"] == pytest.approx(refpsf.sigma ** 2 - sci_star_sigma ** 2, rel=1e-5)
        assert manifest(prefix)["metrics"]["ref_sci_added_variance_px2"] == pytest.approx(
            refpsf.sigma ** 2 - sci_star_sigma ** 2)


def test_under_science_the_added_variance_is_measured_at_the_measurements_own_stars(
        tmp_path, files, fakes, refpsf, monkeypatch):
    """The science image's stars are measured where the reference PSF's were chosen, not at the
    catalog stars the residuals use when the measurement was not given to the differencers."""
    body = settings()
    body["difference"]["reference_psf"] = "science"
    refpsf.stars_xy = np.array([[20.0, 20.0], [40.0, 30.0]])
    monkeypatch.setattr(difference.quality, "star_sigma",
                        lambda image, stars: 1.25 if stars is refpsf.stars_xy else 9.0)
    prefix = run_difference(tmp_path, files, body=body)
    (meta,) = read(prefix, "diffimmeta")
    assert meta["sci_star_sigma_px"] == pytest.approx(1.25)
    assert meta["ref_sci_added_variance_px2"] == pytest.approx(1.37 ** 2 - 1.25 ** 2, rel=1e-5)
    assert "ref_sci_added_variance_px2" not in manifest(prefix)["metrics"]      # not used: not a metric


def test_added_variance_is_the_difference_of_the_squares_and_null_without_either():
    assert difference.added_variance({"ref_sigma_px": 1.100}, 0.952) == {
        "sci_star_sigma_px": 0.952, "ref_sci_added_variance_px2": pytest.approx(0.303696)}
    assert difference.added_variance({"ref_sigma_px": 1.1}, None) == {
        "sci_star_sigma_px": None, "ref_sci_added_variance_px2": None}
    assert difference.added_variance({"ref_sigma_px": None}, 0.95)["ref_sci_added_variance_px2"] is None


@pytest.mark.parametrize("sign, catalog_name", [("positive", "sfftdiffimage_masked.txt"),
                                                 ("negative", "sfftdiffimage_masked_negative.txt")])
def test_an_sfft_sign_with_no_sextractor_catalog_sets_its_bit_and_reads_no_xsources(tmp_path, files, fakes,
                                                                                  sign, catalog_name):
    runner, _ = fakes
    runner.sextractor_fail = (catalog_name,)        # the other sign's name does not contain it
    prefix = run_difference(tmp_path, files)
    recorded = manifest(prefix)
    other = {"positive": "negative", "negative": "positive"}[sign]
    (row,) = read(prefix, "diffimages")
    assert row["infobitssci"] & catalog_outcome_bit("sfft", sign)
    assert not row["infobitssci"] & catalog_outcome_bit("sfft", other)
    counts = recorded["difference"]["sfft_source_counts"]["sextractor"]
    assert counts[sign] is None and counts[other] is not None
    assert recorded["difference"]["xsources"]["read"][sign] == 0
    assert not [x for x in read(prefix, "xsources") if x["isdiffpos"] == (sign == "positive")]
    (meta,) = read(prefix, "diffimmeta")
    assert meta["nsexcatsources"] == counts[other]
    assert not (prefix / "diff" / catalog_name).exists()
    if sign == "positive":                  # bit 11 is not judged on a catalog not made
        assert not row["infobitssci"] & (1 << 11)
    else:
        assert read(prefix, "xsources") and row["infobitssci"] & (1 << 11)


def test_a_naive_sign_with_no_sextractor_catalog_sets_its_bits_and_the_job_goes_on(tmp_path, files, fakes):
    runner, _ = fakes
    runner.sextractor_fail = ("naive_diffimage_masked",)
    prefix = run_difference(tmp_path, files)
    (row,) = read(prefix, "diffimages")
    naive_bits = catalog_outcome_bit("naive", "positive") | catalog_outcome_bit("naive", "negative")
    assert row["infobitssci"] & naive_bits == naive_bits
    assert not list((prefix / "diff").glob("naive_diffimage_masked*.txt"))


def test_science_image_numbers_are_in_dn_per_second_over_the_finite_pixels():
    stats = {"gmed": 140.0, "gsigma": 7.0, "satcount": 3, "pixcount": 400, "nancount": 100}
    assert difference.science_image_numbers(stats, 140.0) == {
        "sciimage_gmedian": 1.0, "sciimage_gdatascale": 0.05, "sciimage_percentpixsat": 1.0}
    assert difference.science_image_numbers({**stats, "nancount": 400}, 140.0)["sciimage_percentpixsat"] is None


def test_zero_point_override_wins_over_the_reference_header(tmp_path, files, fakes):
    prefix = run_difference(tmp_path, files, body=settings(awaicgen={"zprefimg": 26.5}))
    assert manifest(prefix)["difference"]["zero_point"] == {"value": 26.5, "source": "override"}


# ----------------------------------------------------------------------
# Refusals, each before a manifest
# ----------------------------------------------------------------------


def test_a_reference_without_magzp_and_no_override_fails(tmp_path, fakes):
    files = write_epoch(tmp_path / "inputs", magzp=None)
    with pytest.raises(ValueError, match="no MAGZP"):
        run_difference(tmp_path, files)
    assert not (tmp_path / "prefix" / "manifest.json").exists()


@pytest.mark.parametrize("error", [None, ValueError("refpsf: centroid still off")])
def test_measured_without_a_set_falls_back_to_the_science_psf_and_sets_bit_12(tmp_path, files, fakes,
                                                                              refpsf, error):
    """Too few stars, or any other error, does not stop the job (decision-infobitssci-gate)."""
    refpsf.stars, refpsf.error = 7, error
    prefix = run_difference(tmp_path, files)
    record = manifest(prefix)["difference"]["refpsf"]
    assert (record["mode"], record["fallback"], record["fallback_psf"]) == ("measured", True, "science")
    assert record["measure_error"] == str(error or "refpsf: 7 stars, 10 needed")
    stamp = fits.getdata(prefix / "diff" / "refimage_psf.fits.gz")
    science = fits.getdata(files["science_psf"]).astype(float)
    assert stamp == pytest.approx(science / science.sum(), abs=1e-6)
    (row,) = read(prefix, "diffimages")
    assert row["infobitssci"] & (1 << 12)
    assert "refpsf_stars" not in manifest(prefix)["metrics"]
    # Too few stars records the count that passed, so bit 18 comes with bit 12; another error records none.
    (meta,) = read(prefix, "diffimmeta")
    assert record["measurement"]["refpsf_stars"] == meta["refpsf_stars"] == (None if error else 7)
    assert bool(row["infobitssci"] & (1 << 18)) == (error is None)
    assert meta["sci_psf_sigma_px"] is not None and meta["psf_centroid_offset_radial_px"] is None


@pytest.mark.parametrize("inputs, message", [
    (named_inputs(psf=None), "one psfs"),
    (named_inputs(refpsf={"kind": "input", "product": "psfs", "source_job": 21, "binding": None,
                          "key": {"dataset": "D", "fid": 1, "sca": 7, "kind": "reference"}}),
     "one psfs"),
    (named_inputs(gaia={"kind": "input", "product": "catalogs", "key": {}, "source_job": 1,
                        "binding": None}), "not \\['catalogs'\\]"),
    (named_inputs(l2files={"kind": "input", "product": "l2files", "source_job": 2,
                           "binding": None, "key": {**KEY, "expid": 1}}), "is not the epoch"),
])
def test_inputs_the_stage_does_not_take_fail(tmp_path, files, fakes, inputs, message):
    # A declared input the stage cannot use is exit 65, input rejected, with its reason.
    with pytest.raises(CommandExit, match=message) as stopped:
        run_difference(tmp_path, files, inputs=inputs)
    assert stopped.value.code == 65
    assert not (tmp_path / "prefix" / "manifest.json").exists()


def test_two_science_psfs_fail(tmp_path, files, fakes):
    science_twice = named_inputs(refpsf={
        "kind": "input", "product": "psfs", "source_job": 21, "binding": None,
        "key": {"dataset": "D", "fid": 1, "sca": 7, "kind": "science"}})
    with pytest.raises(CommandExit, match="one psfs input") as stopped:
        run_difference(tmp_path, files, inputs=science_twice)
    assert stopped.value.code == 65
    assert not (tmp_path / "prefix" / "manifest.json").exists()


def test_the_shipped_difference_table_is_valid():
    difference.check_settings(THIN["difference"])
    assert THIN["difference"]["max_sources"] == THIN["import"]["max_sources"] == -1   # no cap
    assert THIN["packet"]["max_alerts"] == 2000                                       # the one cap
    difference.check_settings(settings(max_sources=0)["difference"])                 # 0 keeps none
    with pytest.raises(ValueError, match="max_sources"):
        difference.check_settings(settings(max_sources=-2)["difference"])


def test_the_bright_footprint_flag_is_set_beside_the_fit_bits_and_drops_nothing():
    import pyarrow as pa

    from rapidpipe.products.diffimage import SOURCE_FLAG_BRIGHT_FOOTPRINT

    sources = pa.table({"xfit": [100.0, 103.0, 300.0], "yfit": [100.0, 100.0, 300.0],
                        "flags": pa.array([0, 4, 0], pa.int16())})
    flux_at_15 = 10 ** (0.4 * (25.0 - 15.0))     # radius 9.5 px on zero point 25
    rows = np.array([[0, 0, flux_at_15, 1000.0, 1.0],      # aperture S/N 1000: a footprint
                     [0, 0, flux_at_15, 50.0, 1.0]])       # S/N 50: none
    xy = np.array([[95.0, 100.0], [300.0, 300.0]])
    flagged, inside = difference.flag_bright_footprint(sources, xy, rows, 25.0)
    assert inside.tolist() == [True, True, False]
    assert flagged.column("flags").to_pylist() == [
        SOURCE_FLAG_BRIGHT_FOOTPRINT, 4 | SOURCE_FLAG_BRIGHT_FOOTPRINT, 0]
    assert flagged.schema == sources.schema


@pytest.mark.parametrize("stars", [40, 7])
def test_reference_psf_science_gives_zogy_the_science_psf_for_both_and_measures_only_for_bit_12(
        tmp_path, files, fakes, refpsf, stars):
    body = settings()
    body["difference"]["reference_psf"] = "science"
    runner, _ = fakes
    refpsf.stars = stars
    prefix = run_difference(tmp_path, files, body=body)
    assert len(refpsf.calls) == 1
    zogy = next(a for a in runner.calls if a[1].endswith("py_zogy.py"))
    assert zogy[4:6] == ["sciimage_psf_f184_sca07_normalized.fits", "refimage_psf.fits"]
    stamp = fits.getdata(prefix / "diff" / "refimage_psf.fits.gz")
    science = fits.getdata(files["science_psf"]).astype(float)
    assert stamp == pytest.approx(science / science.sum(), abs=1e-6)
    recorded = manifest(prefix)
    record = recorded["difference"]["refpsf"]
    assert record["mode"] == "science"
    assert not {"refpsf_stars", "refpsf_sigma_px", "ref_sci_sigma_ratio"} & set(recorded["metrics"])
    (row,) = read(prefix, "diffimages")
    if stars < 10:
        assert record["measure_error"] == "refpsf: 7 stars, 10 needed" and row["infobitssci"] & (1 << 12)
    else:
        assert (record["measure_error"], record["measured_stars"]) == (None, stars)
        assert record["measured_sigma_px"] == refpsf.sigma and not row["infobitssci"] & (1 << 12)
    # diffimmeta holds the measurement under every mode, though the differencers did not get it.
    (meta,) = read(prefix, "diffimmeta")
    assert meta["refpsf_stars"] == stars
    assert (meta["ref_sigma_px"] is None) == (stars < 10)


def test_reference_psf_science_takes_the_metrics_stars_from_the_reference_catalog(tmp_path):
    from astropy.wcs import WCS

    from rapidpipe.science.difference import metrics as quality
    from tests.support.fakedifftools import _gaussian, wcs_header

    n = 160
    stars = [(50.0, 60.0, 900.0), (110.0, 52.0, 700.0), (80.0, 105.0, 500.0)]
    reference = np.zeros((n, n))
    for x, y, flux in stars:
        reference += flux * _gaussian(n, x, y, 1.5) / (2 * np.pi * 1.5 ** 2)
    science = np.roll(reference, 1, axis=1)               # one pixel in x
    holes = np.zeros((n, n), dtype=bool)
    header = wcs_header(n, sip=False)
    ra, dec = WCS(header).all_pix2world([s[0] for s in stars] + [400.0],
                                        [s[1] for s in stars] + [400.0], 0)
    catalog = [[r, d, flux, flux, 1.0] for r, d, flux in zip(ra, dec, [900.0, 700.0, 500.0, 999.0])]

    found, stars_xy = difference._catalog_stars(catalog, header, reference, science, holes)

    assert found[:, :2] == pytest.approx(np.array(stars)[:, :2], abs=1e-6)   # off the image: dropped
    assert found[:, 2].tolist() == [900.0, 700.0, 500.0]                     # FLUX_AUTO
    assert len(stars_xy) == 3
    recorded = quality.registration(science, reference, stars_xy)
    assert recorded["registration_dx_px"] == pytest.approx(1.0, abs=0.05)
    # The job's own metric pass on those rows: core, ring and the ring count present.
    for name, data in (("ref", reference), ("diff", 0.1 * reference), ("cov", np.ones((n, n)))):
        fits.PrimaryHDU(data.astype(np.float32)).writeto(tmp_path / f"{name}.fits")
    sources = pa.table({"xfit": [50.0], "yfit": [70.0], "fluxfit": [100.0], "fluxerr": [1.0]})
    catalog = pa.table({"x_fit": [50.0], "y_fit": [70.0], "flux_fit": [100.0], "flux_err": [1.0]})
    difference._quality_metrics(
        recorded, found, holes, thresh=0.5, candidates=1, sources=sources, catalog=catalog,
        in_footprint=np.array([False]), gainmatched_reference=tmp_path / "ref.fits",
        difference=tmp_path / "diff.fits", coverage=tmp_path / "cov.fits", reference_xy=found[:, :2])
    assert recorded["n_residual_stars"] == 3
    assert recorded["n_sources_ring_snr_gt20"] == 1                 # 10 px from the star at (50, 60)
    assert {"core_fraction", "ring_fraction", "registration_dy_px"} <= set(recorded)


def test_the_measured_psfs_finder_stars_lose_the_one_whose_core_is_masked(tmp_path, files, fakes, refpsf, monkeypatch):
    """Core and ring read no star with a masked core when the PSF measurement gives the stars too."""
    from dataclasses import replace

    from rapidpipe.science.difference import metrics as quality

    monkeypatch.setattr(quality, "MARGIN_PX", 16)          # the fixture's frame is 65 px across
    stars = [(30.0, 44.0), (20.0, 22.0), (40.0, 18.0)]     # tests.support.fakedifftools.STARS, by flux
    rows = np.array([(x, y, 1000.0 - k) for k, (x, y) in enumerate(stars)])
    monkeypatch.setattr(type(refpsf), "__call__", lambda self, *a, _call=type(refpsf).__call__:
                        replace(_call(self, *a), found=rows))
    mask_science(files, [(22, 20)])                        # (row, column) of the second
    recorded = manifest(run_difference(tmp_path, files))["difference"]
    assert recorded["refpsf"]["mode"] == "measured" and not recorded["refpsf"].get("fallback")
    assert [(s["x"], s["y"]) for s in recorded["residual_stars"]] == [stars[0], stars[2]]


def test_the_sources_and_the_xsources_prefilters_are_set_apart(tmp_path, files, fakes):
    """sources_database_prefilter cuts the source set alone, xsources_database_prefilter the xsources alone."""
    def run(name, **tables):
        (tmp_path / name).mkdir()
        prefix = run_difference(tmp_path / name, files, body=settings(**tables))
        return ([(s["isdiffpos"], s["sid"]) for s in read(prefix, "sources")],
                [(x["isdiffpos"], x["num"]) for x in read(prefix, "xsources")])

    sources, xsources_rows = run("shipped")
    assert sources and xsources_rows
    shut = {"sumrat_prefilter_threshold": 1e9}   # every finite sumrat is at or below it
    assert run("x", xsources_database_prefilter=shut) == (sources, [])
    assert run("s", sources_database_prefilter=shut) == ([], xsources_rows)


# ----------------------------------------------------------------------
# The reference PSF set: "precomputed", and "measured"'s fallback
# ----------------------------------------------------------------------

PSFID, PSF_SET = 77, "1043_20260928"


def reference_input(psf_set=PSF_SET) -> dict:
    return {"kind": "input", "product": "psfs", "source_job": 21, "binding": None,
            "key": {"dataset": "D", "psf_set": psf_set, "fid": 1, "sca": 7, "kind": "reference"}}


def with_set(files, tmp_path, *, size=9, checksum=None, missing=False) -> dict:
    """``files`` with a set's reference PSF: a ``size`` square Gaussian of sigma 1.5, not normalised."""
    path = tmp_path / "set" / "refimage_psf_fid1.fits"
    path.parent.mkdir(exist_ok=True)
    if not missing:
        rows, cols = np.indices((size, size), dtype=float)
        c = (size - 1) / 2
        stamp = 4.0 * np.exp(-((cols - c) ** 2 + (rows - c) ** 2) / (2 * 1.5 ** 2))
        fits.PrimaryHDU(stamp.astype(np.float32)).writeto(path, overwrite=True)
    import hashlib
    digest = checksum or (hashlib.md5(path.read_bytes()).hexdigest() if not missing else "0" * 32)
    return {**files, "reference_psf_row": (PSFID, path.as_uri(), digest), "reference_psf_path": path}


def set_body(mode: str, psf_set: str = PSF_SET) -> dict:
    body = settings()
    body["difference"]["reference_psf"] = mode
    body["difference"]["reference_psf_set"] = psf_set
    return body


def test_precomputed_gives_zogy_the_bound_sets_row_checked_and_normalised(tmp_path, files, fakes, refpsf):
    runner, _ = fakes
    files, queries = with_set(files, tmp_path), []
    prefix = run_difference(tmp_path, files, body=set_body("precomputed"),
                            inputs=named_inputs(refpsf=reference_input()), queries=queries)
    assert len(refpsf.calls) == 1               # measured for bit 12 only
    zogy = next(a for a in runner.calls if a[1].endswith("py_zogy.py"))
    assert zogy[4:6] == ["sciimage_psf_f184_sca07_normalized.fits", "refimage_psf.fits"]
    stamp = fits.getdata(prefix / "diff" / "refimage_psf.fits.gz")
    source = fits.getdata(files["reference_psf_path"]).astype(float)
    assert stamp == pytest.approx(source / source.sum(), abs=1e-6)
    assert fits.getheader(prefix / "diff" / "refimage_psf.fits.gz")["PSFID"] == PSFID
    # The row is read by job, set, fid and sca.
    (statement, params), = [q for q in queries if "psf_set" in q[0]]
    assert params == (21, "D", PSF_SET, 1, 7)
    record = manifest(prefix)["difference"]["refpsf"]
    assert record["mode"] == "precomputed" and record["psf_set"] == PSF_SET
    assert (record["measure_error"], record["measured_stars"]) == (None, refpsf.stars)
    assert record["psfs"] == {"psfid": PSFID, "filename": files["reference_psf_row"][1],
                              "checksum": files["reference_psf_row"][2]}
    assert "refpsf_stars" not in manifest(prefix)["metrics"]


@pytest.mark.parametrize("error", [None, ValueError("refpsf: centroid still off")])
def test_measured_with_a_set_falls_back_to_it_on_any_measurement_error(tmp_path, files, fakes, refpsf,
                                                                      error):
    refpsf.stars, refpsf.error = 7, error
    files = with_set(files, tmp_path)
    prefix = run_difference(tmp_path, files, body=set_body("measured"),
                            inputs=named_inputs(refpsf=reference_input()))
    record = manifest(prefix)["difference"]["refpsf"]
    assert record["mode"] == "measured" and record["fallback"] is True
    assert record["measure_error"] == str(error or "refpsf: 7 stars, 10 needed")
    assert record["psfs"]["psfid"] == PSFID and record["psf_set"] == PSF_SET
    stamp = fits.getdata(prefix / "diff" / "refimage_psf.fits.gz")
    source = fits.getdata(files["reference_psf_path"]).astype(float)
    assert stamp == pytest.approx(source / source.sum(), abs=1e-6)


def test_measured_with_a_set_uses_the_measurement_when_it_succeeds(tmp_path, files, fakes, refpsf):
    files = with_set(files, tmp_path)
    prefix = run_difference(tmp_path, files, body=set_body("measured"),
                            inputs=named_inputs(refpsf=reference_input()))
    record = manifest(prefix)["difference"]["refpsf"]
    assert (record["fallback"], record["measure_error"], record["stars"]) == (False, None, refpsf.stars)
    assert "psfs" not in record
    assert fits.getdata(prefix / "diff" / "refimage_psf.fits.gz").shape == (61, 61)   # the fake's


@pytest.mark.parametrize("change, message", [
    ({"checksum": "f" * 32}, "is not the row's checksum"),
    ({"size": 11}, "is not the science PSF's odd square"),
    ({"missing": True}, "no such file"),
])
def test_a_precomputed_file_failing_its_checks_exits_65(tmp_path, files, fakes, change, message):
    files = with_set(files, tmp_path, **change)
    with pytest.raises(CommandExit, match=message) as stopped:
        run_difference(tmp_path, files, body=set_body("precomputed"),
                       inputs=named_inputs(refpsf=reference_input()))
    assert stopped.value.code == 65
    assert not (tmp_path / "prefix" / "manifest.json").exists()


def test_a_fallback_failing_its_checks_fails_the_job_with_both_errors(tmp_path, files, fakes, refpsf,
                                                                      caplog):
    refpsf.stars = 7
    files = with_set(files, tmp_path, checksum="f" * 32)
    with pytest.raises(CommandExit, match=r"checksum .*; the measurement before it: refpsf: 7 stars") as stopped:
        run_difference(tmp_path, files, body=set_body("measured"),
                       inputs=named_inputs(refpsf=reference_input()))
    assert stopped.value.code == 65
    assert "refpsf: 7 stars" in caplog.text and "checksum" in caplog.text
    assert not (tmp_path / "prefix" / "manifest.json").exists()


@pytest.mark.parametrize("body, inputs, message", [
    (set_body("precomputed"), named_inputs(), "of each key kind \\['reference', 'science'\\]"),
    (set_body("measured"), named_inputs(), "of each key kind \\['reference', 'science'\\]"),
    (set_body("precomputed"), named_inputs(refpsf=reference_input("other")), "reference_psf_set"),
    (settings(), named_inputs(refpsf=reference_input()), "of each key kind \\['science'\\]"),
])
def test_the_reference_psf_input_must_be_the_one_the_settings_call_for(tmp_path, files, fakes, body,
                                                                       inputs, message):
    with pytest.raises(CommandExit, match=message) as stopped:
        run_difference(tmp_path, with_set(files, tmp_path), body=body, inputs=inputs)
    assert stopped.value.code == 65


def test_precomputed_without_a_set_or_an_unknown_mode_fails_the_settings_check():
    with pytest.raises(ValueError, match="names no reference_psf_set"):
        difference.check_settings(set_body("precomputed", "")["difference"])
    with pytest.raises(ValueError, match="not one of"):
        difference.check_settings(set_body("static")["difference"])
    assert difference.psf_kinds(settings()["difference"]) == ["science"]
    assert difference.psf_kinds(set_body("science")["difference"]) == ["science"]
    assert difference.psf_kinds(set_body("measured")["difference"]) == ["reference", "science"]


# ----------------------------------------------------------------------
# The effective gain and the L2 err
# ----------------------------------------------------------------------

DIFFERENCE_IMAGES = ("sfftdiffimage_masked.fits", "sfftdiffimage_masked_negative.fits",
                     "zogy_diffimage_masked.fits", "zogy_diffimage_masked_negative.fits",
                     "naive_diffimage_masked.fits", "naive_diffimage_masked_negative.fits")


def _recorded_uncertainties(monkeypatch) -> list[dict]:
    calls = []
    original = difference.uncertainty.compute_diffimage_uncertainty

    def record(sca_gain, *args, science_err_filename=None, **kwargs):
        calls.append({"gain": sca_gain, "output": Path(args[-1]).name,
                      "err": None if science_err_filename is None else Path(science_err_filename).name})
        return original(sca_gain, *args, science_err_filename=science_err_filename, **kwargs)

    monkeypatch.setattr(difference.uncertainty, "compute_diffimage_uncertainty", record)
    return calls


def published(work, name: str):
    """The difference job's file ``name``: plain for the forced step's inputs, else gzipped."""
    return work / name if (work / name).is_file() else work / (name + ".gz")


def test_with_the_l2_err_the_uncertainty_is_the_err_and_the_effective_gain_is_written(
        tmp_path, fakes, monkeypatch):
    calls = _recorded_uncertainties(monkeypatch)
    work = run_difference(tmp_path, write_epoch(tmp_path / "inputs", err=True, gain_card=True)) / "diff"
    science = SCIENCE_NAME.removesuffix(".fits.gz")
    unc = fits.getdata(work / f"{science}_reformatted_unc.fits.gz")
    assert unc.shape == (65, 65)
    expected = SCIENCE_ERR_DN / EXPTIME
    inner = np.delete(unc[:64, :64].ravel(), 10 * 64 + 20)       # the NaN pixel is repaired before ZOGY
    np.testing.assert_allclose(inner, expected, rtol=1e-6)
    np.testing.assert_allclose(unc[64, :], expected, rtol=1e-6)  # padded with the err's median
    assert {c["output"] for c in calls} == {"zogy_diffimage_uncert_masked.fits",
                                            "sfftdiffimage_uncert_masked.fits",
                                            "naive_diffimage_uncert_masked.fits"}
    for call in calls:
        assert call["err"] == f"{science}_reformatted_unc.fits"
        assert call["gain"] == pytest.approx(GAIN_EFF * EXPTIME)
    for name in ("bkg_subbed_science_image.fits", *DIFFERENCE_IMAGES):
        header = fits.getheader(published(work, name), 0)
        assert header["GAINEFF"] == pytest.approx(GAIN_EFF * EXPTIME), name
        assert header.comments["GAINEFF"] == "[e- per DN/s] effective gain x EXPTIME"
        assert header["RDNOIEFF"] == pytest.approx(READ_NOISE_EFF)
        assert header.comments["RDNOIEFF"] == "[e-] effective readout noise from L2 err"


def test_without_the_l2_err_the_simple_model_and_the_settings_gain_are_used_and_written(
        tmp_path, files, fakes, monkeypatch):
    calls = _recorded_uncertainties(monkeypatch)
    body = settings()
    work = run_difference(tmp_path, files, body=body) / "diff"
    sca_gain = float(body["difference"]["instrument"]["sca_gain"])
    sca_readout_noise = float(body["difference"]["instrument"]["sca_readout_noise"])
    assert calls and all(c["err"] is None and c["gain"] == pytest.approx(sca_gain * EXPTIME) for c in calls)
    for name in ("bkg_subbed_science_image.fits", *DIFFERENCE_IMAGES):
        header = fits.getheader(published(work, name), 0)
        assert header["GAINEFF"] == pytest.approx(sca_gain * EXPTIME), name
        assert header.comments["GAINEFF"] == "[e- per DN/s] [instrument] sca_gain x EXPTIME"
        assert header["RDNOIEFF"] == pytest.approx(sca_readout_noise)
        assert header.comments["RDNOIEFF"] == "[e-] [instrument] sca_readout_noise"


@pytest.mark.parametrize("err", [True, False], ids=["err", "no err"])
def test_no_published_image_carries_gain_or_rdnoise(tmp_path, fakes, err):
    work = run_difference(tmp_path, write_epoch(tmp_path / "inputs", err=err, gain_card=True)) / "diff"
    images = [p for p in work.iterdir() if p.name.endswith((".fits", ".fits.gz"))]
    assert len(images) > 20
    assert work / "bkg_subbed_science_image.fits" in images            # the forced step's plain inputs too
    for path in images:
        with fits.open(path) as hdul:
            for hdu in hdul:
                assert "GAIN" not in hdu.header and "RDNOISE" not in hdu.header, path.name


# ----------------------------------------------------------------------
# The floor on the reference's share of the frame
# ----------------------------------------------------------------------

@pytest.mark.parametrize("rows", [4, 5, 6])
def test_a_frame_under_the_floor_is_refused_with_its_share_and_one_on_it_or_above_has_it_recorded(tmp_path, rows):
    coverage = np.zeros((10, 10), dtype="float32")
    coverage[:rows] = 0.1                                  # above 0, and below the difference's own threshold
    coverage[rows:, 0] = np.nan
    fits.PrimaryHDU(coverage).writeto(tmp_path / "cov.fits")
    assert difference.covered_share(tmp_path / "cov.fits", {}) == {}
    if rows < 5:
        with pytest.raises(CommandExit, match=r"measured coverage 0\.400000 < 0\.5 ") as refused:
            difference.covered_share(tmp_path / "cov.fits", {"reference_covered_fraction_min": 0.5})
        row = {"stage": "difference", "state": "failed", "refusal": failure_reason(refused.value)}
        assert refused.value.code == 65 and loop.coverage_refused(row, "difference") and not loop.coverage_refused(row)
    else:
        assert difference.covered_share(tmp_path / "cov.fits", {"reference_covered_fraction_min": 0.5}) == {
            "reference_covered_fraction": pytest.approx(rows / 10)}


def test_the_floor_ends_the_job_before_anything_is_subtracted_and_the_share_is_the_gates(tmp_path, files, fakes, monkeypatch):
    runner, _ = fakes
    graded = []
    monkeypatch.setattr(difference.gate, "grade", lambda m, s=None, _grade=difference.gate.grade: graded.append(m) or _grade(m, s))
    share = manifest(run_difference(tmp_path, files, body=settings(reference_covered_fraction_min=0.5)))["metrics"][
        "reference_covered_fraction"]
    assert 0.5 < share < 1 and graded[0]["reference_covered_fraction"] == share      # the fake's strip has no coverage
    before = len(runner.calls)
    (tmp_path / "again").mkdir()
    with pytest.raises(CommandExit, match="measured coverage"):
        run_difference(tmp_path / "again", files, body=settings(reference_covered_fraction_min=1.0))
    assert not any("bkgest" in str(call) for call in runner.calls[before:])
    assert not (tmp_path / "again" / "prefix" / "manifest.json").exists()


# ----------------------------------------------------------------------
# [difference] rendered_reference_root
# ----------------------------------------------------------------------


def write_render(directory: Path, data: np.ndarray) -> str:
    """The science frame's render, as it is found under the root this returns."""
    directory.mkdir()
    fits.PrimaryHDU(data=data.astype(np.float32)).writeto(directory / "r0034001004001029016_0001_wfi07_f184_rendered.fits")
    return directory.as_uri()


def reference_given(monkeypatch) -> list[np.ndarray]:
    """The reference on the science grid as the first step after the resample takes it, sky included."""
    given = []
    original = difference.background.subtract_reference_background

    def look(runner, work_dir, code, include, reference, *args):
        given.append(fits.getdata(work_dir / reference, memmap=False).astype(float))
        return original(runner, work_dir, code, include, reference, *args)

    monkeypatch.setattr(difference.background, "subtract_reference_background", look)
    return given


def test_with_no_rendered_reference_root_the_reference_is_the_resampled_coadd(tmp_path, files, fakes, monkeypatch):
    """Empty, as shipped, runs the commands and leaves the files of a body without the key."""
    runner, _ = fakes
    assert THIN["difference"]["rendered_reference_root"] == ""
    given, runs = reference_given(monkeypatch), []
    without = settings()
    del without["difference"]["rendered_reference_root"]
    for name, body in (("empty", settings()), ("without", without)):
        runner.calls.clear()
        (tmp_path / name).mkdir()
        prefix = run_difference(tmp_path / name, files, body=body)
        assert "rendered_reference" not in manifest(prefix)["difference"]
        runs.append((list(runner.calls), sorted(p.relative_to(prefix) for p in prefix.rglob("*"))))
    assert runs[0] == runs[1]
    for reference in given:
        np.testing.assert_array_equal(reference, fits.getdata(files["reference"]).astype(float))


def test_a_render_stands_where_the_resampled_reference_did_on_its_zero_point(tmp_path, fakes, monkeypatch):
    """Every render pixel at its own place, scaled to the reference's zero point, sky in; its NaN, the padded
    row and column and the coadd's own uncovered strip are uncovered, 0.0 as SWarp writes them."""
    files = write_epoch(tmp_path / "inputs", magzp=ZPTMAG + 2.5)        # ten times the science image's DN/s
    render = 3.0 + np.arange(NAXIS * NAXIS, dtype=float).reshape(NAXIS, NAXIS) / 1000.0
    render[30, 41] = np.nan
    root = write_render(tmp_path / "rendered", render)
    given = reference_given(monkeypatch)
    prefix = run_difference(tmp_path, files, body=settings(rendered_reference_root=root))
    expected = np.zeros((NAXIS + 1, NAXIS + 1))
    expected[:-1, :-1] = 10.0 * np.nan_to_num(render)
    expected[:, :3] = 0.0                                               # write_epoch's uncovered strip
    (reference,) = given
    np.testing.assert_allclose(reference, expected, rtol=1e-6)
    coverage = fits.getdata(prefix / "diff" / "awaicgen_output_mosaic_cov_map_resampled.fits.gz")
    np.testing.assert_array_equal(coverage, np.where(expected == 0.0, 0.0, 5.0))
    image = fits.getdata(prefix / "diff" / "sfftdiffimage_masked.fits")
    np.testing.assert_array_equal(np.isnan(image), coverage == 0.0)
    recorded = manifest(prefix)["difference"]["rendered_reference"]
    assert recorded["url"].startswith(root) and recorded["unit_factor"] == pytest.approx(10.0)


@pytest.mark.parametrize("shape, message", [(None, "rendered reference missing"),
                                            ((NAXIS + 1, NAXIS + 1), "is the wrong shape")])
def test_a_render_missing_or_misshapen_ends_the_job_by_name_and_the_coadd_is_not_used(
        tmp_path, files, fakes, shape, message):
    runner, _ = fakes
    root = (tmp_path / "rendered").as_uri() if shape is None else write_render(tmp_path / "rendered", np.ones(shape))
    with pytest.raises(CommandExit, match=message) as refused:
        run_difference(tmp_path, files, body=settings(rendered_reference_root=root))
    assert refused.value.code == 65
    assert "bkgest" not in runner.tools_called() and not (tmp_path / "prefix" / "manifest.json").exists()


def test_the_kernel_fit_leaves_out_the_pixels_a_render_does_not_cover(tmp_path, files, fakes):
    """A render is 0 on the star cores it has no model of, where the frame is not: SFFT is told to leave those
    pixels out of its fit. A margin the run sets stands, and without a render the command is as it was."""
    runner, _ = fakes
    root = write_render(tmp_path / "rendered", np.ones((NAXIS, NAXIS)))
    for name, body in (("render", settings(rendered_reference_root=root)), ("coadd", settings()),
                       ("set", settings(rendered_reference_root=root, sfft={"sfft_zero_margin": "2"}))):
        (tmp_path / name).mkdir()
        run_difference(tmp_path / name, files, body=body)
    render_cmd, coadd_cmd, set_cmd = runner.shell_calls
    assert "--zeromargin 0 " in render_cmd and "--zeromargin" not in coadd_cmd and "--zeromargin 2 " in set_cmd
