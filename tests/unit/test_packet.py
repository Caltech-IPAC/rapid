"""The packet stage's assembly (``write_set``) on a synthetic object set and two small images.

Contracts: every record is valid 00.12; the trigger is measured on its
difference, science and reference images at its x, y, its history entries
carrying none of it; a member detected after the
trigger is not a previous detection and is not counted in nDiaSources;
each index row's offset and length hold exactly its record; the three
cutouts are (2 half width + 1) pixels square with off-chip pixels zero;
a forced row a predecessor set holds is carried, not measured again,
while a pair it lacks is measured; a difference image's neighbours are
read under its own suffix, so a gzipped epoch gives the packets a plain
one gives, and each gzipped file is decompressed at most once per set,
whichever reader asks and however often. A window image's files are fetched when it is
measured and leave the download cache once it is, the trigger's cutout images and a file a
later image still reads excepted; an image whose pairs are all reused is never fetched. An
unreadable stamp image of the trigger's epoch fails the
set, naming the file; the stamps are the trigger's alone, so a window
epoch's unreadable reference image does not. The forced window is the images covering the triggers'
objects, whichever field each image is centred on (the field rule,
runbook part 12 step 1): an image centred elsewhere that holds an object
is in it, one that holds none is not, the trigger's own always; the
query's reach admits every image of the detector that overlaps the
trigger's.
"""

from __future__ import annotations

import dataclasses
import gzip
import io
import sys

import fastavro
import fastavro.validation
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from astropy.io import fits
from astropy.wcs import WCS

from astropy.time import Time

from rapidpipe.science.alerts import forced as fp
from rapidpipe.science.alerts import kona
from rapidpipe.science.alerts.assemble import build_dia_source, load_schema
from rapidpipe.science.alerts.param_registry import dia_source_id, dia_source_pair
from rapidpipe.science.alerts.crossmatch import REFCAT_COLUMNS
from rapidpipe.science.alerts.records import Source
from rapidpipe.foundation import prefix
from rapidpipe.science.catalogs.readers import catalog_reader
from rapidpipe.science.statistics.sums import Sums
from rapidpipe.stages.packet import (
    CatalogInput, Read, TriggerFiles, WindowImage, _plain, _separation, alert_catalog, cap_triggers,
    covering, measure_forced, measure_triggers, neighbour, packet_outputs,
    reference_background_subtracted, reference_dates, reliability, reuse_read, set_reference_dates,
    sky_errors, trigger_files, window_reach, write_set, xsource_fields)
from tests.support import fakekete
from tests.support.network import refuse_network
from tests.support.catalogs import (
    ra_offset, write_gaia_store, write_hp6_store, write_lvs_store, write_ss_store)

N = 100                       # image side, pixels
RA0, DEC0 = 267.96, -28.72    # image centre
SETTINGS = {"stamp_half_width": 64, "prv_window_days": 365.25, "forced_window_days": 30.0,
            "aperture_diameter_px": 6.0,
            "max_alerts": 2000,
            "gaia_match": True, "ned_match": True, "lvs_match": True,
            "gaia_radius_arcsec": 1.0, "gaia_max_matches": 3,
            "ned_radius_arcsec": 10.0, "ned_max_matches": 3, "ned_host_selection": False,
            "lvs_radius_arcsec": 30.0, "lvs_max_matches": 3,
            "ss_match": True, "ss_cone_radius_deg": 0.15, "ss_radius_arcsec": 12.0, "ss_max_matches": 3,
            "ss_floor_arcsec": 1.0, "ss_along_nsigma": 3.0, "ss_along_cap_arcsec": 4.0,
            "refcat_radius_arcsec": 5.0, "refcat_max_matches": 3}
SOURCE_JOB = {1: 11, 2: 12, 3: 13}    # epoch -> its source set's job
MJD = {1: 61685.0, 2: 61686.0, 3: 61687.0}
SS_DAY = "20271007"                   # the ss day before epoch 2's date (20271008)


@pytest.fixture(autouse=True)
def fake_kete(monkeypatch):
    """The solar-system match runs on tests/support/fakekete.py, never the real kete."""
    monkeypatch.setattr(kona, "_kete", lambda: fakekete)


def write_l2(path, mjd: float) -> None:
    """An L2 file's primary header with the ephemeris cards the intake writes, and one image HDU."""
    header = fits.Header()
    for key, value in (("meta exposure mid_time", f"{Time(mjd, format='mjd').isot}"),
                       ("meta ephemeris time", mjd), ("meta ephemeris ephemeris_reference_frame", "?"),
                       ("meta ephemeris spatial_x", 1.0e8), ("meta ephemeris spatial_y", -1.0e8),
                       ("meta ephemeris spatial_z", 5.0e7), ("meta ephemeris velocity_x", 10.0),
                       ("meta ephemeris velocity_y", 20.0), ("meta ephemeris velocity_z", -5.0)):
        header[key] = value
    fits.HDUList([fits.PrimaryHDU(header=header), fits.ImageHDU(np.zeros((2, 2), np.float32))]).writeto(path)


def wcs() -> WCS:
    w = WCS(naxis=2)
    w.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    w.wcs.crval = [RA0, DEC0]
    w.wcs.crpix = [N / 2 + 0.5, N / 2 + 0.5]
    w.wcs.cdelt = [-0.11 / 3600, 0.11 / 3600]
    return w


def gaussian(size: int, x: float, y: float, sigma: float = 1.2) -> np.ndarray:
    yy, xx = np.mgrid[0:size, 0:size]
    return np.exp(-((xx - x) ** 2 + (yy - y) ** 2) / (2 * sigma ** 2))


def write_epoch(directory, stars: list[tuple[float, float, float]], gzipped: bool = False,
                l2_stem: str | None = None) -> None:
    """An epoch's job directory: difference, uncertainty, PSF, science and reference images, and the
    trigger photometry's science and reference uncertainties and reference PSF (the science
    uncertainty named after the epoch's L2 file, ``<l2_stem>.fits``, the directory's name by
    default)."""
    directory.mkdir()
    l2_stem = l2_stem or directory.name
    header = wcs().to_header()
    image = sum((flux * gaussian(N, x - 1, y - 1) / (2 * np.pi * 1.2 ** 2) for x, y, flux in stars),
                np.zeros((N, N)))  # each star's total is `flux`
    rng = np.random.default_rng(1)
    for name, data in (("zogy_diffimage_masked.fits", image + rng.normal(0, 1, (N, N))),
                       ("zogy_diffimage_uncert_masked.fits", np.ones((N, N))),
                       ("bkg_subbed_science_image.fits", image + 5 + rng.normal(0, 1, (N, N))),
                       (f"{l2_stem}_reformatted_unc.fits", np.ones((N, N))),
                       ("awaicgen_output_mosaic_image_resampled_gainmatched.fits",
                        np.full((N, N), 3.0)),
                       ("awaicgen_output_mosaic_uncert_image_resampled_gainmatched.fits",
                        np.ones((N, N)))):
        fits.PrimaryHDU(data.astype(np.float32), header=header).writeto(directory / name)
    psf = gaussian(21, 10, 10)
    for name in ("diffpsf.fits", "refimage_psf.fits"):
        fits.PrimaryHDU(psf / psf.sum()).writeto(directory / name)
    if gzipped:   # as a difference job publishes them since the trim
        for path in list(directory.iterdir()):
            path.with_name(path.name + ".gz").write_bytes(gzip.compress(path.read_bytes()))
            path.unlink()


def write_refcat(path, columns=REFCAT_COLUMNS, rows: int = 1) -> None:
    """A SExtractor ASCII_HEAD catalog with ``columns``, every value 1."""
    head = "".join(f"# {i:3d} {name}\n" for i, name in enumerate(columns, 1))
    path.write_text(head + "".join(" ".join(["1"] * len(columns)) + "\n" for _ in range(rows)))


def corners() -> tuple[float, ...]:
    ra, dec = wcs().all_pix2world([1, N, N, 1], [1, 1, N, N], 1)
    return tuple(v for pair in zip(ra, dec) for v in pair)


#: The zero point at which 1 DN/s is 1 nJy: the fixtures' default, so their fluxes read the same in both.
NJY_ZPTMAG = 31.4


def source(epoch: int, sid: int, x: float, y: float, aid: int, zptmag: float | None = NJY_ZPTMAG,
           area_map: str | None = None, job: int | None = None) -> Source:
    ra, dec = wcs().all_pix2world([x], [y], 1)
    return Source(sid=sid, source_job=SOURCE_JOB[epoch] if job is None else job, aid=aid, expid=epoch, sca=8, mjdobs=MJD[epoch], ra=float(ra[0]),
                  dec=float(dec[0]), x=x - 1, y=y - 1, band="W146", xerr=0.1, yerr=0.1,
                  fluxfit=500.0, fluxerr=10.0, flags=0, field=1, pid=100 + epoch, exptime=60.0,
                  zptmag=zptmag, pixel_area_map=area_map)


def build(tmp_path, reuse_first_epoch: bool, gzipped: bool = False, unreadable: str | None = None,
          broken_catalog: str | None = None, zptmags: dict | None = None, area_maps: dict | None = None,
          load_map=None, earlier: Source | None = None, settings: dict | None = None,
          reference_background: bool = True):
    """Two objects: A with members in epochs 1, 2 and 3; B (near the edge) only in epoch 2.

    The packet set is epoch 2's; epoch 3's detection of A is after the trigger.
    ``zptmags`` and ``area_maps`` give an epoch's image its zero point (else 31.4, at which 1 DN/s
    is 1 nJy) and its pixel area map's name (else none); ``load_map`` loads a map by name.
    ``unreadable`` names a file under the job directories (``e1/...``) overwritten with bytes
    that are not FITS. ``broken_catalog`` names a catalog whose copy could not be opened. ``earlier`` is one more
    member of A, before epoch 1. ``reference_background`` is whether the run subtracted the
    reference's background. The records are keyed by the ``xsid`` their ``diaSourceId`` packs.
    """
    zptmags, area_maps = zptmags or {}, area_maps or {}
    write_epoch(tmp_path / "e1", [(50, 50, 400.0)], gzipped)
    write_epoch(tmp_path / "e2", [(50, 50, 500.0), (20, 80, 300.0)], gzipped)
    if unreadable:
        (tmp_path / unreadable).write_bytes(b"not a FITS file")
    diff = "zogy_diffimage_masked.fits" + (".gz" if gzipped else "")

    def beside(e, name):
        return (tmp_path / f"e{e}" / neighbour(name, diff)).as_uri()

    sci_psf = beside(1, "diffpsf.fits")
    (tmp_path / "l2").mkdir()                      # the L2 files, as the intake publishes them
    for e in (1, 2):
        write_l2(tmp_path / "l2" / f"e{e}.fits", MJD[e])
    images = [WindowImage(pid=100 + e, rid=200 + e, expid=e, sca=8, fid=8, band="W146",
                          mjdobs=MJD[e], corners=corners(), diff=(tmp_path / f"e{e}" / diff).as_uri(),
                          diff_psf=beside(e, "diffpsf.fits"),
                          diff_uncert=beside(e, "zogy_diffimage_uncert_masked.fits"),
                          sci=beside(e, "bkg_subbed_science_image.fits"),
                          sci_psf=sci_psf, l2=(tmp_path / "l2" / f"e{e}.fits").as_uri(),
                          exptime=60.0, zptmag=zptmags.get(e, NJY_ZPTMAG),
                          pixel_area_map=area_maps.get(e)) for e in (1, 2)]
    a1, a2, a3 = (source(e, 1, 50, 50, aid=7, zptmag=zptmags.get(e, NJY_ZPTMAG), area_map=area_maps.get(e))
                  for e in (1, 2, 3))
    b2 = source(2, 2, 20, 80, aid=9, zptmag=zptmags.get(2, NJY_ZPTMAG), area_map=area_maps.get(2))
    sums_a, sums_b = Sums(a1.ra, a1.dec), Sums(b2.ra, b2.dec)
    for member in (a1, a2):
        sums_a.add(member.ra, member.dec, member.fluxfit)
    sums_b.add(b2.ra, b2.dec, b2.fluxfit)
    objects = {7: (a1.ra, a1.dec, sums_a), 9: (b2.ra, b2.dec, sums_b)}
    members = {7: [(SOURCE_JOB[1], a1), (SOURCE_JOB[2], a2), (SOURCE_JOB[3], a3)],
               9: [(SOURCE_JOB[2], b2)]}
    if earlier is not None:
        members[7].insert(0, (earlier.source_job, earlier))
    reuse = {}
    if reuse_first_epoch:
        forced_id = fp.forced_measurement_id(201, 7, a1.ra, a1.dec)
        reuse[forced_id] = {"forced_id": forced_id, "aid": 7, "rid": 201, "pid": 101, "expid": 1,
                            "sca": 8, "fid": 8, "band": "W146", "mjdobs": MJD[1], "ra": a1.ra,
                            "dec": a1.dec, "x": 50.0, "y": 50.0, "psf_flux": 12345.0,
                            "psf_fluxerr": 1.0, "science_flux": 54321.0, "science_fluxerr": 1.0,
                            "flags": 0, "time_proc": 61000.0}
    gaia_ra, gaia_dec = wcs().all_pix2world([50.0], [50.0], 1)
    ra_a, dec_a = float(gaia_ra[0]), float(gaia_dec[0])
    (tmp_path / "gaia").mkdir()
    write_gaia_store(tmp_path / "gaia", [
        {"source_id": 42, "ra": ra_a, "dec": dec_a, "pmra": 0.0, "pmdec": 0.0},
        # a star 0.3 degrees away: in the mirror's one leaf, outside the chip's cone
        {"source_id": 43, "ra": ra_a + 0.3, "dec": dec_a + 0.1}])
    # B sits 4.7" from A towards +RA, +Dec (pixel x runs against RA). NED: a host 9" from A
    # towards -RA (within 10" of A, 12.7" from B), one 40" off; LVS: a galaxy 28" from A towards
    # -RA (within 30" of A, 31.5" from B)
    (tmp_path / "ned").mkdir()
    write_hp6_store(tmp_path / "ned", [
        {"ra": ra_a - ra_offset(dec_a, 9.0), "dec": dec_a, "prefname": "HOST-A", "ptype": "G", "z": 0.03},
        {"ra": ra_a - ra_offset(dec_a, 40.0), "dec": dec_a, "prefname": "TOO-FAR", "ptype": "G"}])
    # LVS also lists HOST-A (LVS is a subset of NED, under NED's names), 0.5" from NED's position:
    # the two catalogs share one registration job, so the external index keeps one HOST-A row
    write_lvs_store(tmp_path / "ned", [{"ra": ra_a - ra_offset(dec_a, 28.0), "dec": dec_a,
                                        "objname": "LVS-A", "DistMpc": 62.0},
                                       {"ra": ra_a - ra_offset(dec_a, 9.5), "dec": dec_a,
                                        "objname": "HOST-A", "DistMpc": 120.0}])
    # ss: a known object 0.3" from A (a candidate), one 20" off (outside the match radius, in the
    # cone), one 0.5 degrees away (outside the cone); the day before epoch 2's
    write_ss_store(tmp_path / "ss", SS_DAY, [("2024 AB", ra_a - ra_offset(dec_a, 0.3), dec_a, 18.0),
                                            ("433", ra_a + ra_offset(dec_a, 20.0), dec_a, 11.0),
                                            ("far", ra_a + 0.5, dec_a, 11.0)])
    catalogs = {name: CatalogInput(name, job, catalog_reader(name, (tmp_path / root).as_uri() + "/"))
                for name, root, job in (("gaia", "gaia", 3), ("ned", "ned", 4), ("lvs", "ned", 4),
                                        ("ss", "ss", 6))}       # ned and lvs: one import job
    if broken_catalog:
        catalogs[broken_catalog] = CatalogInput(broken_catalog, catalogs[broken_catalog].job, None,
                                                "RuntimeError: the copy could not be opened")
    read = Read(key={"dataset": "D", "expid": 2, "sca": 8, "fid": 8},
                source_job=SOURCE_JOB[2], object_job={7: 5, 9: 5}, field_of={7: 1, 9: 1},
                flags_zero=2,
                triggers=[a2, b2], aid_of={1: 7, 2: 9}, objects=objects, members=members,
                images=images, trigger_image=images[1], reuse=reuse,
                catalogs=catalogs, refcat_path=None, coverage={7: 2, 9: 1},
                revision="0123456789abcdef0123456789abcdef01234567")
    out = tmp_path / "out"
    out.mkdir()
    summary = write_set(read, {**SETTINGS, **(settings or {})}, out, out.as_uri() + "/", "D", sync_seed="test",
                        reference_background=reference_background,
                        **({"load_map": load_map} if load_map else {}))
    with (out / summary["avro"]).open("rb") as stream:
        records = list(fastavro.reader(stream))
    return out, summary, {dia_source_pair(r["diaSourceId"])[1]: r for r in records}


def test_records_are_valid_and_history_is_bounded_by_the_trigger(tmp_path):
    out, summary, records = build(tmp_path, reuse_first_epoch=False)
    schema = load_schema()
    for record in records.values():
        assert fastavro.validation.validate(record, schema, raise_errors=True)
    a = records[1]
    # midpointMjd: the exposure start plus half its 60 s
    assert [p["midpointMjd"] for p in a["prvDiaSources"]] == [pytest.approx(MJD[1] + 30.0 / 86400.0)]
    assert a["diaSource"]["midpointMjd"] == pytest.approx(MJD[2] + 30.0 / 86400.0)
    assert [f["midpointMjd"] for f in a["prvDiaForcedSources"]] == [pytest.approx(MJD[e] + 30.0 / 86400.0) for e in (1, 2)]
    # the filters table's W146 goes out in Roman's spelling (00.10)
    assert a["diaSource"]["band"] == "F146" and {f["band"] for f in a["prvDiaForcedSources"]} == {"F146"}
    assert a["diaObject"]["nDiaSources"] == 2
    assert records[2]["prvDiaSources"] == [] and records[2]["diaObject"]["nDiaSources"] == 1   # empty, not null
    # the coverage count the read made, beside the detections, as ZTF's ncovhist and ndethist
    assert a["diaObject"]["nCoverage"] == 2 and records[2]["diaObject"]["nCoverage"] == 1
    # the F146 statistics over A's two detections up to the trigger (epoch 3's excluded), B's one;
    # the mean position from the object's sums
    obj = a["diaObject"]
    assert (obj["F146PsfFluxNdata"], obj["F146PsfFluxMean"], obj["F146PsfFluxSigma"]) == (2, 500.0, 0.0)
    assert obj["F146PsfFluxMaxSlope"] == 0.0 and obj["F146PsfFluxErrMean"] == 10.0
    assert obj["F184PsfFluxNdata"] is None and obj["F184PsfFluxMean"] is None
    assert obj["ra"] == pytest.approx(obj["ra0"], abs=1e-9) and obj["dec"] == pytest.approx(obj["dec0"], abs=1e-9)
    assert records[2]["diaObject"]["F146PsfFluxNdata"] == 1 and records[2]["diaObject"]["F146PsfFluxMean"] == 500.0
    assert [m["sourceId"] for m in a["gaiaMatches"]] == [42] and records[2]["gaiaMatches"] == []
    assert [m["prefName"] for m in a["nedMatches"]] == ["HOST-A"] and records[2]["nedMatches"] == []
    assert a["nedMatches"][0]["z"] == pytest.approx(0.03) and a["nedMatches"][0]["sep"] == pytest.approx(9.0, abs=0.02)
    assert [m["prefName"] for m in a["lvsMatches"]] == ["HOST-A", "LVS-A"]     # nearest first
    assert a["lvsMatches"][1]["distMpc"] == pytest.approx(62.0)
    assert [m["prefName"] for m in records[2]["lvsMatches"]] == ["HOST-A"]     # 14" from B, under 30"
    assert a["refStarMatches"] is None
    # the solar-system match: the day before the trigger's date, the predictions in the chip's cone
    assert [(m["designation"], m["predVMag"]) for m in a["ssMatches"]] == [("2024 AB", pytest.approx(23.0))]
    assert a["ssMatches"][0]["sep"] == pytest.approx(0.3, abs=0.01) and a["diaSource"]["isSSCandidate"] is True
    # 00.11: the day has no sigma_t, so no sigmaAlong and the 1" circle: normSep is sep / 1
    assert a["ssMatches"][0]["sigmaAlong"] is None
    assert a["ssMatches"][0]["normSep"] == pytest.approx(a["ssMatches"][0]["sep"] / 1.0, rel=1e-5)
    # B, 4.7" from A, sees the same object within the 12" radius but is no candidate (the day has
    # no sigma_t, so the 1" circle)
    b = records[2]
    assert [m["designation"] for m in b["ssMatches"]] == ["2024 AB"] and b["ssMatches"][0]["sep"] > 4.0
    assert b["diaSource"]["isSSCandidate"] is False
    ss = summary["catalogs"]["ss"]
    assert (ss["release"], ss["n_objects"], ss["n_in_cone"]) == (SS_DAY, 3, 2)
    assert ss["kernels"] == "3.3.0-1"                     # the kernel set kete ran on, by name
    # predicted at the trigger's midpointMjd (its start plus half its 60 s), not the header's own mid-time
    assert ss["mid_time"].startswith("2027-10-08T00:00:30") and ss["gap_days"] == 0.5   # the day's noon to the trigger
    external = pq.read_table(out / "external.parquet").to_pylist()
    assert [(e["sid"], e["catid"], e["catalog_job"]) for e in external] == [
        (1, "42", 3), (1, "HOST-A", 4), (1, "LVS-A", 4), (1, "2024 AB", 6), (2, "HOST-A", 4), (2, "2024 AB", 6)]
    # A's one HOST-A row is the LVS match (9.5"), not NED's closer one (9.0"): LVS wins
    assert external[1]["sep"] == pytest.approx(9.5, abs=0.02)
    assert (summary["gaia_matches"], summary["ned_matches"], summary["lvs_matches"]) == (1, 1, 3)  # match rows
    assert summary["catalogs_failed"] == []
    # each copy's read is recorded: the chip's cone, the rows it held, and for Gaia the row groups
    gaia = summary["catalogs"]["gaia"]
    assert gaia["release"] == "gaia_test" and gaia["ref_epoch"] == 2016.0
    assert gaia["rows"] == 1 and gaia["reads"] and all(len(r) == 3 for r in gaia["reads"])
    assert abs(gaia["cone"]["ra"] - RA0) < 1e-3 and abs(gaia["cone"]["dec"] - DEC0) < 1e-3
    # the half-diagonal (7.8" for 100 px at 0.11"), the 1" radius and 1" slack, plus 11"/yr over
    # the 11.8 years from 2016.0
    assert 132.0 < gaia["cone"]["radius_arcsec"] < 147.0
    ned, lvs = summary["catalogs"]["ned"], summary["catalogs"]["lvs"]
    assert ned["release"] == "NED_TEST" and ned["rows"] == 1 and ned["n_reads"] >= 1      # TOO-FAR is outside the cone
    assert lvs["release"] == "LVS_TEST" and lvs["rows"] == 2 and lvs["n_reads"] == 1
    assert 7.0 + 10.0 < ned["cone"]["radius_arcsec"] < 20.0 and 7.0 + 30.0 < lvs["cone"]["radius_arcsec"] < 40.0


def test_each_detection_s_id_packs_its_own_set_s_job_with_its_xsid(tmp_path):
    """A's trigger and its two previous detections share xsid 1, each in a set of its own: the
    packet's ids are distinct, and each decodes to its own detection's (job, xsid)."""
    earlier = source(1, 1, 50, 50, aid=7, job=10)
    earlier.mjdobs = MJD[1] - 1.0
    _, _, records = build(tmp_path, reuse_first_epoch=False, earlier=earlier)
    a = records[1]
    job_of = {MJD[1] - 1.0: 10, MJD[1]: SOURCE_JOB[1], MJD[2]: SOURCE_JOB[2]}  # by each detection's start
    detections = [a["diaSource"], *a["prvDiaSources"]]
    ids = [d["diaSourceId"] for d in detections]
    assert len(set(ids)) == 3 and a["diaSourceId"] == a["diaSource"]["diaSourceId"]
    for d in detections:
        start = round(d["midpointMjd"] - 30.0 / 86400.0, 6)
        assert dia_source_pair(d["diaSourceId"]) == (job_of[start], 1)


def test_a_catalog_that_cannot_be_opened_ships_its_field_null_and_is_recorded(tmp_path):
    out, summary, records = build(tmp_path, reuse_first_epoch=False, broken_catalog="ned")
    schema = load_schema()
    for record in records.values():
        assert fastavro.validation.validate(record, schema, raise_errors=True)
        assert record["nedMatches"] is None                       # did not run, not "nothing found"
    assert [m["sourceId"] for m in records[1]["gaiaMatches"]] == [42]
    assert [m["prefName"] for m in records[1]["lvsMatches"]] == ["HOST-A", "LVS-A"]
    assert summary["catalogs_failed"] == ["ned"] and summary["ned_matches"] == 0
    assert summary["catalogs"]["ned"] == {"error": "RuntimeError: the copy could not be opened"}
    external = pq.read_table(out / "external.parquet").to_pylist()
    assert [e["catid"] for e in external] == ["42", "HOST-A", "LVS-A", "2024 AB", "HOST-A", "2024 AB"]


def test_index_rows_locate_their_records(tmp_path):
    out, summary, _ = build(tmp_path, reuse_first_epoch=False)
    index = pq.read_table(out / "packets.parquet").to_pylist()
    data = (out / summary["avro"]).read_bytes()
    with (out / summary["avro"]).open("rb") as stream:
        header_end = next(fastavro.block_reader(stream)).offset
    assert len(index) == 2
    for row in index:
        chunk = data[:header_end] + data[row["byte_offset"]:row["byte_offset"] + row["byte_length"]]
        (record,) = list(fastavro.reader(io.BytesIO(chunk)))
        assert record["diaSourceId"] == dia_source_id(row["source_job"], row["sid"])
        assert record["diaObject"]["diaObjectId"] == row["aid"]
        assert row["filename"] == out.as_uri() + "/" + summary["avro"]


def test_cutouts_are_full_size_with_off_chip_pixels_zero(tmp_path):
    _, _, records = build(tmp_path, reuse_first_epoch=False)
    for record in records.values():
        for name in ("cutoutDifference", "cutoutScience", "cutoutReference"):
            stamp = fits.getdata(io.BytesIO(record[name]))
            assert stamp.shape == (129, 129)
    # B sits at pixel (20, 80) of a 100-pixel image: the stamp's columns left
    # of the chip and rows above it are off-chip; the reference is 3.0 on-chip.
    reference = fits.getdata(io.BytesIO(records[2]["cutoutReference"]))
    assert np.all(reference[:, :64 - 19] == 0.0) and np.all(reference[64 + 21:, :] == 0.0)
    assert np.allclose(reference[64 - 19:64 + 21, 64 - 19:], 3.0, atol=0.3)   # quantized (00.09)


def test_forced_rows_a_predecessor_holds_are_reused_not_measured(tmp_path):
    out, summary, records = build(tmp_path, reuse_first_epoch=True)
    forced = {(r["aid"], r["rid"]): r for r in pq.read_table(out / "forced.parquet").to_pylist()}
    assert set(forced) == {(7, 201), (7, 202), (9, 201), (9, 202)}
    assert forced[(7, 201)]["psf_flux"] == 12345.0 and forced[(7, 201)]["time_proc"] == 61000.0
    assert summary["forced_reused"] == 1 and summary["forced_measured"] == 3
    assert (summary["packets"], summary["packets_snr_gt20"]) == (2, 2)  # both triggers at S/N 50
    # the measured epoch-2 flux of A is near its injected 500 (unit-sum PSF, unit noise)
    assert abs(forced[(7, 202)]["psf_flux"] - 500.0) < 50.0
    carried = {round(f["midpointMjd"] - 30.0 / 86400.0, 6): f["psfFlux"] for f in records[1]["prvDiaForcedSources"]}
    # the record's psfFlux is an Avro float; its midpointMjd the start plus half the 60 s
    assert carried == {MJD[1]: 12345.0, MJD[2]: pytest.approx(forced[(7, 202)]["psf_flux"], rel=1e-6)}
    # every row carries its image's mid-time: the measured ones, and the reused one, which was
    # measured before the column and is given its image's
    assert {k: r["mjdmid"] for k, r in forced.items()} == {
        k: pytest.approx(MJD[k[1] - 200] + 30.0 / 86400.0, abs=1e-9) for k in forced}


def test_a_stored_mid_time_is_the_midpoint_and_the_sum_stands_in_without_one(tmp_path):
    from rapidpipe.science.alerts.param_registry import midpoint_mjd
    assert midpoint_mjd(61000.0, 60.0, 61000.25) == 61000.25
    assert midpoint_mjd(61000.0, 60.0) == pytest.approx(61000.0 + 30.0 / 86400.0, abs=1e-10)
    assert midpoint_mjd(61000.0, None) == 61000.0
    image = WindowImage(pid=1, rid=1, expid=1, sca=8, fid=8, band="W146", mjdobs=61000.0, corners=(),
                        diff=tmp_path, diff_psf=tmp_path, diff_uncert=None, sci=tmp_path, sci_psf=None,
                        exptime=60.0)
    assert image.midpoint == pytest.approx(61000.0 + 30.0 / 86400.0, abs=1e-10)
    image.mjdmid = 61000.25
    assert image.midpoint == 61000.25
    trigger = source(2, 1, 50, 50, aid=7)
    assert build_dia_source(trigger)["midpointMjd"] == pytest.approx(MJD[2] + 30.0 / 86400.0, abs=1e-10)
    trigger.mjdmid = MJD[2] + 0.25
    assert build_dia_source(trigger)["midpointMjd"] == MJD[2] + 0.25


def test_the_cap_keeps_the_highest_absolute_snr_triggers_in_sid_order():
    """dev's _cut_to_max_sources by |S/N|: a strong negative source outranks a weak positive one,
    a missing S/N ranks last, order by sid is kept, -1 keeps everything and 0 keeps none."""
    def trigger(sid, fluxfit, fluxerr):
        return Source(sid=sid, aid=sid, expid=2, sca=8, mjdobs=MJD[2], ra=RA0, dec=DEC0, x=1.0,
                      y=1.0, band="W146", xerr=0.1, yerr=0.1, fluxfit=fluxfit, fluxerr=fluxerr,
                      flags=0, field=1, pid=102, exptime=60.0)
    triggers = [trigger(1, 50.0, 10.0),      # S/N 5
                trigger(2, -900.0, 10.0),    # S/N -90: a negative source, the strongest
                trigger(3, 300.0, 10.0),     # S/N 30
                trigger(4, 100.0, 0.0)]      # no S/N
    kept, dropped = cap_triggers(triggers, 2)
    assert [s.sid for s in kept] == [2, 3] and dropped == 2
    kept, dropped = cap_triggers(triggers, 3)
    assert [s.sid for s in kept] == [1, 2, 3] and dropped == 1
    assert cap_triggers(triggers, -1) == (triggers, 0)
    assert cap_triggers(triggers, 4) == (triggers, 0)
    assert cap_triggers(triggers, 0) == ([], 4)


def test_an_image_without_a_science_psf_is_measured_on_its_difference_only(tmp_path):
    """dev 01f89299: no psfs row for the image's filter and SCA skips the science product; the
    difference is still measured and the row is kept, its science fluxes null."""
    write_epoch(tmp_path / "e1", [(50, 50, 400.0)])
    ra, dec = (float(v[0]) for v in wcs().all_pix2world([50.0], [50.0], 1))
    image = WindowImage(pid=101, rid=201, expid=1, sca=8, fid=8, band="W146", mjdobs=MJD[1],
                        corners=corners(), diff=(tmp_path / "e1" / "zogy_diffimage_masked.fits").as_uri(),
                        diff_psf=(tmp_path / "e1" / "diffpsf.fits").as_uri(),
                        diff_uncert=(tmp_path / "e1" / "zogy_diffimage_uncert_masked.fits").as_uri(),
                        sci=(tmp_path / "e1" / "bkg_subbed_science_image.fits").as_uri(), sci_psf=None)
    rows, measured = measure_forced([image], [fp.Position(7, ra, dec)], {}, 61000.0)
    (row,) = rows
    assert measured == 1 and row["rid"] == 201 and abs(row["psf_flux"] - 400.0) < 50.0
    assert row["science_flux"] is None and row["science_fluxerr"] is None
    assert row["x"] == pytest.approx(50.0, abs=1e-6) and row["flags"] == 0   # dev's one-based x


def test_the_trigger_is_measured_on_its_three_images_at_its_position(tmp_path):
    """A's trigger: 500 on the difference (unit noise), the same plus a flat 5 on the science
    image, a flat 3 and no star on the reference; each aperture 6 px across and corrected by its
    PSF's encircled fraction; its earlier detection carries none of it."""
    out, summary, records = build(tmp_path, reuse_first_epoch=False)
    photometry = summary["trigger_photometry"]
    assert {k: photometry[k] for k in ("triggers", "aperture_diameter_px", "science_psf_fit", "reference")} == {
        "triggers": 2, "aperture_diameter_px": 6.0, "science_psf_fit": True, "reference": True}
    corrections = photometry["aperture_corrections"]
    assert set(corrections) == {"difference", "science", "reference"}
    assert all(1.0 < c < 1.2 for c in corrections.values())   # a sigma 1.2 px Gaussian in a 3 px radius
    area = np.pi * 3.0 ** 2
    a = records[1]["diaSource"]
    assert a["apFlux"] == pytest.approx(500.0, abs=5 * a["apFluxErr"]) and a["apFlags"] == 0
    assert a["scienceApFlux"] == pytest.approx(500.0 + 5.0 * area * corrections["science"],
                                               abs=5 * a["scienceApFluxErr"])
    assert a["scienceApFlags"] == 0
    assert a["scienceFlux"] is not None and a["sciencePsfFitFlags"] is not None
    assert a["refApFlux"] == pytest.approx(3.0 * area * corrections["reference"], rel=1e-3)
    assert a["refApFlags"] == 0 and a["refFlux"] is not None and a["refPsfFitFlags"] is not None
    assert records[2]["diaSource"]["apFlux"] == pytest.approx(300.0, abs=5 * records[2]["diaSource"]["apFluxErr"])
    (earlier,) = records[1]["prvDiaSources"]
    assert all(earlier[name] is None for name in (
        "apFlux", "apFluxErr", "apFlags", "scienceFlux", "sciencePsfFitFlags", "scienceApFlux",
        "refFlux", "refPsfFitFlags", "refApFlux", "refApFlags"))


@pytest.mark.parametrize("least, measured", [(0.25, False), (0.0, True), (None, True)])
def test_forced_min_psf_light_nulls_the_history_and_the_trigger_fits_of_a_masked_core(
        tmp_path, monkeypatch, least, measured):
    """A star with only its wings unmasked, on every image: under ``[packet] forced_min_psf_light`` its
    PSF fluxes are null and flagged in the packet and in the forced file; at 0, or in a run's body from
    before the key, it is measured. The aperture is not cut."""
    write = write_epoch

    def write_masked(directory, *args, **kwargs):
        write(directory, *args, **kwargs)
        for name in ("zogy_diffimage_masked.fits", "bkg_subbed_science_image.fits",
                     "awaicgen_output_mosaic_image_resampled_gainmatched.fits"):
            with fits.open(directory / name, mode="update") as hdul:
                hdul[0].data[47:52, 47:52] = np.nan        # A's core, 5 x 5
    monkeypatch.setattr(sys.modules[__name__], "write_epoch", write_masked)
    settings = {} if least is None else {"forced_min_psf_light": least}
    out, summary, records = build(tmp_path, reuse_first_epoch=False, settings=settings)
    a = records[1]
    assert fastavro.validation.validate(a, load_schema(), raise_errors=True)
    forced_rows = [r for r in pq.read_table(out / "forced.parquet").to_pylist() if r["aid"] == 7]
    assert len(a["prvDiaForcedSources"]) == len(forced_rows) == 2
    fits_of_a = [(f[name], f[name + "Err"], f["psfFitFlags"]) for f in a["prvDiaForcedSources"]
                 for name in ("psfFlux", "scienceFlux")]
    fits_of_a += [(r[name], r[name + "err"], r["flags"]) for r in forced_rows for name in ("psf_flux", "science_flux")]
    fits_of_a += [(a["diaSource"][name], a["diaSource"][name + "Err"], a["diaSource"][flags])
                  for name, flags in (("scienceFlux", "sciencePsfFitFlags"), ("refFlux", "refPsfFitFlags"))]
    for flux, fluxerr, flags in fits_of_a:
        assert (flux is not None and fluxerr is not None) is measured
        assert bool(flags & fp.FLAG_LOW_LIGHT) is not measured
    assert a["diaSource"]["scienceApFlux"] is not None
    assert records[2]["diaSource"]["scienceFlux"] is not None      # the other trigger's core is whole


def test_the_trigger_photometrys_files_are_named_as_the_difference_job_published_them():
    """Since round 4 the forced step's inputs are plain and every other image gzipped: each file is
    the published one, whichever form the job gave it; an import, with no list, is all plain."""
    plain = {"sfftdiffimage_masked.fits", "sfftdiffimage_uncert_masked.fits", "bkg_subbed_science_image.fits"}
    names = plain | {"l2_reformatted_unc.fits.gz", "refimage_psf.fits.gz", "diffpsf.fits.gz", REFERENCE_STAMP + ".gz",
                     "awaicgen_output_mosaic_uncert_image_resampled_gainmatched.fits.gz"}
    image = WindowImage(
        pid=1, rid=1, expid=1, sca=8, fid=8, band="W146", mjdobs=MJD[2], corners=corners(),
        diff="s3://b/p/sfftdiffimage_masked.fits", diff_psf="s3://b/p/diffpsf.fits.gz",
        diff_uncert="s3://b/p/sfftdiffimage_uncert_masked.fits", sci="s3://b/p/bkg_subbed_science_image.fits",
        sci_psf=None, l2="s3://b/i/l2.fits.gz", exptime=60.0, published=frozenset(names))
    assert set(trigger_files(image).urls()) == {f"s3://b/p/{name}" for name in names}
    imported = trigger_files(dataclasses.replace(image, published=None, diff_psf="s3://b/p/diffpsf.fits"))
    assert set(imported.urls()) == {f"s3://b/p/{name.removesuffix('.gz')}" for name in names}


def test_a_run_that_subtracts_no_reference_background_sends_no_reference_photometry(tmp_path):
    out, summary, records = build(tmp_path, reuse_first_epoch=False, reference_background=False)
    assert summary["trigger_photometry"]["reference"] is False
    assert set(summary["trigger_photometry"]["aperture_corrections"]) == {"difference", "science"}
    a = records[1]["diaSource"]
    assert all(a[name] is None for name in ("refFlux", "refFluxErr", "refPsfFitFlags",
                                            "refApFlux", "refApFluxErr", "refApFlags"))
    assert a["apFlux"] is not None and a["scienceApFlux"] is not None


def test_a_negative_trigger_measures_negative_and_an_aperture_off_the_chip_is_flagged(tmp_path):
    """Measured on the positive (sci - ref) image, a negative source's apFlux is negative; one on
    the chip's first column has its apertures flagged on every image."""
    write_epoch(tmp_path / "e1", [(50, 50, -400.0)])
    e1 = tmp_path / "e1"
    files = TriggerFiles(diff=(e1 / "zogy_diffimage_masked.fits").as_uri(),
                         diff_uncert=(e1 / "zogy_diffimage_uncert_masked.fits").as_uri(),
                         diff_psf=(e1 / "diffpsf.fits").as_uri(),
                         sci=(e1 / "bkg_subbed_science_image.fits").as_uri(),
                         sci_uncert=(e1 / "e1_reformatted_unc.fits").as_uri(), sci_psf=None,
                         ref=(e1 / "awaicgen_output_mosaic_image_resampled_gainmatched.fits").as_uri(),
                         ref_uncert=(e1 / "awaicgen_output_mosaic_uncert_image_resampled_gainmatched.fits").as_uri(),
                         ref_psf=(e1 / "refimage_psf.fits").as_uri())
    negative, edge = source(1, 1, 50, 50, aid=7), source(1, 2, 1, 50, aid=8)
    summary = measure_triggers([negative, edge], files, 6.0)
    assert summary["science_psf_fit"] is False and negative.science_flux is None   # no science PSF
    assert negative.apflux == pytest.approx(-400.0, abs=5 * negative.apfluxerr) and negative.ap_flags == 0
    assert all(flags & fp.FLAG_AP_EDGE for flags in (edge.ap_flags, edge.science_ap_flags, edge.ref_ap_flags))


@pytest.mark.parametrize("swarp, bkgest, expected", [
    ("N", False, False), ("Y", False, True), (" n ", True, True)])
def test_the_reference_is_measured_only_when_the_run_subtracts_its_background(swarp, bkgest, expected):
    settings = {"difference": {"swarp": {"swarp_subtract_back": swarp},
                               "bkgest": {"subtract_from_reference": bkgest}}}
    assert reference_background_subtracted(settings) is expected


def test_a_gzipped_epoch_gives_the_packets_a_plain_one_gives(tmp_path):
    assert neighbour("diffpsf.fits", "s3://b/p/zogy_diffimage_masked.fits.gz") == "diffpsf.fits.gz"
    assert neighbour("diffpsf.fits", "s3://b/p/zogy_diffimage_masked.fits") == "diffpsf.fits"
    (tmp_path / "plain").mkdir(), (tmp_path / "gzipped").mkdir()
    _, _, plain = build(tmp_path / "plain", reuse_first_epoch=False)
    _, _, gzipped = build(tmp_path / "gzipped", reuse_first_epoch=False, gzipped=True)
    assert plain.keys() == gzipped.keys()
    for sid, record in plain.items():
        for name in ("cutoutDifference", "cutoutScience", "cutoutReference"):
            assert gzipped[sid][name] == record[name]
        assert [(f["psfFlux"], f["scienceFlux"]) for f in gzipped[sid]["prvDiaForcedSources"]] == [
            (f["psfFlux"], f["scienceFlux"]) for f in record["prvDiaForcedSources"]]


def test_a_file_url_epoch_is_left_as_published(tmp_path, monkeypatch):
    """A ``file://`` product is the published file itself: the set reads it and leaves it."""
    monkeypatch.setattr(prefix, "_cache", tmp_path / "cache")
    build(tmp_path, reuse_first_epoch=False, gzipped=True)
    for epoch in ("e1", "e2"):
        assert all(path.suffix == ".gz" for path in (tmp_path / epoch).iterdir())


def test_a_staged_download_is_decompressed_beside_itself_and_removed(tmp_path, monkeypatch):
    monkeypatch.setattr(prefix, "_cache", tmp_path / "cache")
    staged = tmp_path / "cache" / "bucket" / "diffpsf.fits.gz"
    staged.parent.mkdir(parents=True)
    staged.write_bytes(gzip.compress(b"plain"))
    assert _plain(staged).read_bytes() == b"plain"
    assert sorted(p.name for p in staged.parent.iterdir()) == ["diffpsf.fits"]


def test_each_gzipped_file_is_decompressed_once_per_set(tmp_path, monkeypatch):
    """Both readers and every role: the trigger's difference and science images feed forced, the
    cutouts and the trigger photometry, which also reads the science and reference uncertainties
    and the reference PSF; epoch 1's PSF is also every epoch's science PSF (a repeated request)."""
    opened = []
    init = gzip.GzipFile.__init__

    def counting(self, filename=None, mode=None, *args, **kwargs):
        fileobj = kwargs.get("fileobj") or (args[1] if len(args) > 1 else None)
        if not (mode or getattr(fileobj, "mode", "rb")).startswith("w"):
            opened.append(str(filename or fileobj.name))
        init(self, filename, mode, *args, **kwargs)

    monkeypatch.setattr(gzip.GzipFile, "__init__", counting)
    build(tmp_path, reuse_first_epoch=False, gzipped=True)
    roles = ["zogy_diffimage_masked", "zogy_diffimage_uncert_masked", "diffpsf",
             "bkg_subbed_science_image"]
    read = {f"e{e}/{role}.fits.gz" for e in (1, 2) for role in roles} | {
        f"e2/{name}.gz" for name in (REFERENCE_STAMP, "e2_reformatted_unc.fits",
                                     "awaicgen_output_mosaic_uncert_image_resampled_gainmatched.fits",
                                     "refimage_psf.fits")}
    assert sorted(str(tmp_path / name) for name in read) == sorted(opened)


def _image(job: int, ra0: float, dec0: float, half: float = 0.06) -> dict:
    """A window candidate: a square footprint ``2 half`` degrees on a side centred at (ra0, dec0)."""
    c = half / np.cos(np.radians(dec0))
    corners = [(ra0 - c, dec0 - half), (ra0 + c, dec0 - half), (ra0 + c, dec0 + half),
               (ra0 - c, dec0 + half)]
    row = {"job": job, "ra0": ra0, "dec0": dec0}
    for n, (ra, dec) in enumerate(corners, start=1):
        row[f"ra{n}"], row[f"dec{n}"] = ra, dec
    return row


def test_the_window_is_the_images_covering_an_object_whichever_field_they_are_centred_on():
    own = _image(1, RA0, DEC0)
    east = _image(2, RA0 + 0.1 / np.cos(np.radians(DEC0)), DEC0)   # overlaps own's east half
    far = _image(3, RA0 - 0.1 / np.cos(np.radians(DEC0)), DEC0)    # overlaps own's west half
    obj = (RA0 + 0.05 / np.cos(np.radians(DEC0)), DEC0)            # in own and east, not far
    assert [d["job"] for d in covering([own, east, far], [obj], own=1)] == [1, 2]
    assert [d["job"] for d in covering([own, east, far], [], own=1)] == [1]


def test_the_reach_admits_every_overlapping_image_of_the_detector():
    """The farthest overlap is corner on corner: centres just under two half-diagonals apart."""
    own = _image(1, RA0, DEC0)
    c = 0.95 * 0.12 / np.cos(np.radians(DEC0))
    corner_on_corner = _image(2, RA0 + c, DEC0 + 0.95 * 0.12)
    assert covering([corner_on_corner], [(RA0 + 0.058 / np.cos(np.radians(DEC0)), DEC0 + 0.058)], own=1)
    assert _separation(RA0, DEC0, corner_on_corner["ra0"], corner_on_corner["dec0"]) <= window_reach(own)


def _frames() -> tuple[list[dict], tuple, tuple, tuple]:
    """A reference's three frames, and positions in the first two, the first and third, and none."""
    step = 0.1 / np.cos(np.radians(DEC0))
    frames = [{**_image(1, RA0, DEC0), "mjdobs": 61000.0},
              {**_image(2, RA0 + step, DEC0), "mjdobs": 61200.0},     # overlaps the first's east half
              {**_image(3, RA0 - step, DEC0), "mjdobs": 60900.0}]     # overlaps the first's west half
    return frames, (RA0 + step / 2, DEC0), (RA0 - step / 2, DEC0), (RA0, DEC0 + 1.0)


def test_the_reference_dates_are_those_of_the_frames_whose_footprint_holds_the_position():
    """rapid_docs decision-reference-dates: not the whole mosaic's dates; none where no frame holds it."""
    frames, east, west, outside = _frames()
    assert reference_dates(frames, [east, west, outside]) == [
        (61000.0, 61200.0), (60900.0, 61000.0), (None, None)]
    assert reference_dates(frames[1:2], [east]) == [(61200.0, 61200.0)]   # one frame: first is last
    assert reference_dates([], [east]) == [(None, None)] and reference_dates(frames, []) == []


def test_the_reference_dates_are_the_frames_midpoints():
    """00.10: a frame's stored mid-time, else its start plus half its exposure, as midpointMjd."""
    frames, east, _, _ = _frames()
    frames[0].update(mjdmid=61000.25)                       # stored: taken as is
    frames[1].update(exptime=172.8)                         # none stored: 61200 + 0.001 d
    assert reference_dates(frames, [east]) == [(61000.25, pytest.approx(61200.001))]


def test_each_detection_takes_the_reference_its_own_difference_job_named():
    """A set whose job named no reference leaves its dates null; sets sharing a reference have
    its frames read once; a reference that is not the packet job's own named input is recorded
    as a read, once."""
    from types import SimpleNamespace

    from rapidpipe.stages.packet import JOB_REFERENCES_SQL, REFERENCE_FRAMES_SQL

    frames, east, west, _ = _frames()
    key = {"dataset": "d", "field": 7, "fid": 8}

    class Cursor:
        asked = {}

        def execute(self, sql, params):
            self.sql, self.asked[sql] = sql, params

        def fetchall(self):
            if self.sql == JOB_REFERENCES_SQL:
                return [{"job": 10, "ref_job": 5, "rfid": 801, **key},
                        {"job": 11, "ref_job": 5, "rfid": 801, **key},
                        {"job": 20, "ref_job": 6, "rfid": 802, **key, "fid": 9}]
            return ([{**f, "ref_job": 5, "rfid": 801} for f in frames[:2]]
                    + [{**f, "ref_job": 6, "rfid": 802} for f in frames[2:]])

    def detection(position):
        return SimpleNamespace(ra=position[0], dec=position[1], first_ref_mjd=None, last_ref_mjd=None)

    own, shared, earlier, uncovered, imported = (detection(p) for p in (east, east, west, east, east))
    cursor = Cursor()
    reads = set_reference_dates(cursor, {10: [own], 11: [shared], 20: [earlier, uncovered], 30: [imported]},
                                named={"source_job": 5})
    assert cursor.asked[JOB_REFERENCES_SQL] == ([10, 11, 20, 30],)
    assert cursor.asked[REFERENCE_FRAMES_SQL] == ([5, 6], [801, 802])   # each reference once
    assert (own.first_ref_mjd, own.last_ref_mjd) == (61000.0, 61200.0)
    assert (shared.first_ref_mjd, shared.last_ref_mjd) == (61000.0, 61200.0)
    assert (earlier.first_ref_mjd, earlier.last_ref_mjd) == (60900.0, 60900.0)
    assert (uncovered.first_ref_mjd, uncovered.last_ref_mjd) == (None, None)   # outside its reference's frame
    assert (imported.first_ref_mjd, imported.last_ref_mjd) == (None, None)     # its job named none
    assert reads == [{"product": "refimages", "key": {**key, "fid": 9}, "source_job": 6}]


def test_a_detections_reference_dates_reach_its_record_and_the_date_comparison_stays_unfilled():
    detection = source(2, 1, 50, 50, aid=1)
    record = build_dia_source(detection)
    assert (record["firstRefMjd"], record["lastRefMjd"]) == (None, None)
    detection.first_ref_mjd, detection.last_ref_mjd = 61000.0, 61200.0
    record = build_dia_source(detection)
    assert (record["firstRefMjd"], record["lastRefMjd"]) == (61000.0, 61200.0)
    assert record["refMayContainObject"] is None


REFERENCE_STAMP = "awaicgen_output_mosaic_image_resampled_gainmatched.fits"


def test_an_unreadable_stamp_image_of_the_trigger_fails_the_set(tmp_path):
    with pytest.raises(ValueError, match=f"template image .*e2/{REFERENCE_STAMP}"):
        build(tmp_path, reuse_first_epoch=False, unreadable=f"e2/{REFERENCE_STAMP}")


def test_an_unreadable_reference_image_of_a_window_epoch_does_not(tmp_path):
    _, summary, _ = build(tmp_path, reuse_first_epoch=False, unreadable=f"e1/{REFERENCE_STAMP}")
    assert summary["packets"] == 2


def test_reliability_is_the_threshold_and_the_models_version_or_the_set_one():
    rubrat = {"model_prefix": "", "model_key": "rubrat/m-2026"}
    run = {"packet": {"rb_threshold": 0.5134, "rb_version": ""}, "difference": {"rubrat": rubrat}}
    assert reliability(run) == (0.5134, "m-2026")
    rubrat["model_prefix"] = "s3://elsewhere/models/m-other/"
    assert reliability(run) == (0.5134, "m-other")
    run["packet"]["rb_version"] = "named"
    assert reliability(run) == (0.5134, "named")


def test_the_pipeline_version_is_the_images_commit_else_the_runs_cut_to_8_hex_and_never_null(monkeypatch):
    from rapidpipe.stages.packet import pipeline_version

    run_revision = "65fdf2a2d0c1b2a3e4f5061728394a5b6c7d8e9f"
    monkeypatch.setenv("RAPID_SOURCE_REVISION", "8ac9aa588e01ab089f096a4ed778b04387c59b02")
    assert pipeline_version(run_revision) == "8ac9aa58"          # the image's commit wins
    monkeypatch.setenv("RAPID_SOURCE_REVISION", "  ")
    assert pipeline_version(run_revision) == "65fdf2a2"
    monkeypatch.delenv("RAPID_SOURCE_REVISION")
    assert pipeline_version(run_revision) == "65fdf2a2"           # job local from a checkout
    with pytest.raises(ValueError, match="no pipeline version"):
        pipeline_version("")


def _xsource_row(**columns) -> dict:
    """An xsource row as the packet stage reads it, fitted unless ``columns`` say otherwise."""
    return {"source_job": 11, "sid": 3, "x": 50.0, "y": 40.0, "fluxap1": 380.0, "fluxerrap1": 12.0,
            "fluxfit": 400.0, "snrfit": 40.0, "flagsfit": 4, "redchi": 1.25,
            "awinimage": 1.5, "bwinimage": 1.2, "errx2win": 4.0e-4, "erry2win": 9.0e-4,
            "errawinworld": 4.0e-7, "errbwinworld": 3.0e-7, "errthetawinworld": 0.0,
            "x2win": 0.61, "y2win": 0.58, "xywin": -0.047, **columns}


def test_the_pixel_uncertainties_are_the_roots_of_sextractors_variances():
    fields = xsource_fields(_xsource_row())
    assert (fields["xerr"], fields["yerr"]) == (pytest.approx(0.02), pytest.approx(0.03))
    assert not {"errx2win", "erry2win", "errawinworld", "errbwinworld", "errthetawinworld"} & set(fields)


@pytest.mark.parametrize("theta, expected", [
    (0.0, (4.0e-7, 3.0e-7)),                       # the long axis along right ascension
    (90.0, (3.0e-7, 4.0e-7)),                      # and along declination
    (-90.0, (3.0e-7, 4.0e-7)),
    (30.0, (14.25 ** 0.5 * 1e-7, 10.75 ** 0.5 * 1e-7))])
def test_the_sky_uncertainties_are_the_error_ellipses_extent_along_each_axis(theta, expected):
    fields = xsource_fields(_xsource_row(errthetawinworld=theta))
    assert (fields["raerr"], fields["decerr"]) == pytest.approx(expected)


def test_a_round_error_ellipse_gives_its_radius_at_any_angle():
    assert sky_errors(2.0e-7, 2.0e-7, 37.0) == pytest.approx((2.0e-7, 2.0e-7))


def test_an_xsource_stored_before_the_columns_has_null_uncertainties():
    """A row published before xsources kept the position errors reads them as null."""
    fields = xsource_fields(_xsource_row(errx2win=None, erry2win=None, errawinworld=None,
                                         errbwinworld=None, errthetawinworld=None))
    assert (fields["xerr"], fields["yerr"], fields["raerr"], fields["decerr"]) == (None,) * 4


def test_the_second_moments_are_sextractors_as_stored():
    """``ixx``, ``iyy``, ``ixy`` are the windowed moments unchanged, in pixel^2; the cross term may be negative."""
    fields = xsource_fields(_xsource_row())
    assert (fields["ixx"], fields["iyy"], fields["ixy"]) == pytest.approx((0.61, 0.58, -0.047))
    assert not {"x2win", "y2win", "xywin"} & set(fields)


@pytest.mark.parametrize("missing", [None, float("nan"), float("inf")])
def test_a_second_moment_not_stored_or_not_finite_is_null(missing):
    fields = xsource_fields(_xsource_row(x2win=missing, xywin=missing))
    assert (fields["ixx"], fields["ixy"]) == (None, None)
    assert fields["iyy"] == pytest.approx(0.58)


@pytest.mark.parametrize("bad", [{"errx2win": -1.0e-4}, {"errx2win": float("nan")}])
def test_a_variance_that_is_negative_or_not_finite_gives_a_null_uncertainty(bad):
    fields = xsource_fields(_xsource_row(**bad))
    assert fields["xerr"] is None and fields["yerr"] == pytest.approx(0.03)


@pytest.mark.parametrize("bad", [{"errawinworld": None}, {"errbwinworld": float("inf")},
                                 {"errthetawinworld": None}, {"errawinworld": -1.0e-7}])
def test_an_incomplete_error_ellipse_gives_null_sky_uncertainties(bad):
    fields = xsource_fields(_xsource_row(**bad))
    assert (fields["raerr"], fields["decerr"]) == (None, None)
    assert fields["xerr"] == pytest.approx(0.02)   # the pixel uncertainties stand on their own


def test_elongation_is_the_long_width_over_the_short():
    assert xsource_fields(_xsource_row())["elongation"] == pytest.approx(1.25)
    assert "awinimage" not in xsource_fields(_xsource_row())


@pytest.mark.parametrize("widths", [{"awinimage": None}, {"bwinimage": None}, {"bwinimage": 0.0},
                                    {"awinimage": float("nan")}])
def test_elongation_is_null_without_both_widths(widths):
    assert xsource_fields(_xsource_row(**widths))["elongation"] is None


@pytest.mark.parametrize("unfitted", [{"fluxfit": None}, {"snrfit": None}, {"snrfit": 0.0},
                                      {"fluxfit": float("nan")}, {"snrfit": float("inf")}])
def test_an_unfitted_xsource_has_no_psf_flux_or_flags_and_keeps_its_aperture(unfitted):
    """psfFlux is never the aperture's (00.10): no fit, so psfFlux, psfFluxErr and psfFitFlags are null;
    SExtractor's position stays."""
    fields = xsource_fields(_xsource_row(**unfitted))
    assert (fields["fluxfit"], fields["fluxerr"], fields["flags"]) == (None, None, None)
    assert (fields["xapflux"], fields["xapfluxerr"]) == (380.0, 12.0)
    assert (fields["x"], fields["y"]) == (49.0, 39.0)


def test_an_unfitted_trigger_ranks_by_its_aperture_snr_under_the_cap():
    """As it did when 00.09 sent the aperture as its psfFlux; a trigger with no S/N at all ranks last."""
    def trigger(sid, **flux):
        return Source(sid=sid, aid=sid, expid=2, sca=8, mjdobs=MJD[2], ra=RA0, dec=DEC0, x=1.0,
                      y=1.0, band="W146", xerr=0.1, yerr=0.1, flags=None, field=1, pid=102,
                      exptime=60.0, **flux)
    fitted = trigger(1, fluxfit=100.0, fluxerr=10.0)                  # S/N 10
    aperture = trigger(2, xapflux=300.0, xapfluxerr=10.0)             # no fit, aperture S/N 30
    nothing = trigger(3)
    assert cap_triggers([fitted, aperture, nothing], 1)[0] == [aperture]
    assert cap_triggers([fitted, aperture, nothing], 2)[0] == [fitted, aperture]


def test_a_fitted_xsource_carries_its_fit_and_zero_based_pixels():
    fields = xsource_fields(_xsource_row())
    assert (fields["fluxfit"], fields["fluxerr"], fields["flags"]) == (400.0, 10.0, 4)
    assert (fields["xapflux"], fields["xapfluxerr"]) == (380.0, 12.0)
    assert "apflux" not in fields                  # the forced aperture is the trigger photometry's
    assert (fields["x"], fields["y"], fields["redchi"]) == (49.0, 39.0, 1.25)   # XWIN_IMAGE less one
    source = Source.from_row({**fields, "expid": 1, "sca": 8, "mjdobs": MJD[1], "ra": RA0,
                              "dec": DEC0, "band": "F184"})
    assert source.snr == 40.0                      # [packet] max_alerts ranks by the fit's S/N


def test_alert_catalog_is_xsources_and_refuses_the_retired_sources_path():
    """A body without the key, stored before it, reads the xsources like every other; one naming
    the retired sources path is refused by name, never read against the dropped table."""
    assert alert_catalog({"packet": {}}) == "xsources"
    assert alert_catalog({"packet": {"alert_catalog": "xsources"}}) == "xsources"
    with pytest.raises(ValueError, match="retired with the sources table"):
        alert_catalog({"packet": {"alert_catalog": "sources"}})
    with pytest.raises(ValueError, match="alert_catalog"):
        alert_catalog({"packet": {"alert_catalog": "objects"}})


def test_the_base_settings_carry_no_alert_catalog_key():
    import tomllib
    from pathlib import Path

    base = Path(__file__).resolve().parents[2] / "rapidpipe" / "settings" / "foundation-thin.toml"
    body = tomllib.loads(base.read_text())
    assert "alert_catalog" not in body["packet"] and alert_catalog(body) == "xsources"


def test_the_alert_catalog_reads_the_xsources_tables():
    from rapidpipe.stages.packet import ALERT_CATALOG, MEMBERSHIPS_SQL, ORIGINS_SQL, TRIGGER_SQL

    x = ALERT_CATALOG
    assert "FROM xmemberships " in x.sql(TRIGGER_SQL) and "xsid AS sid" in x.sql(TRIGGER_SQL)
    assert "FROM xobjects o " in x.sql(ORIGINS_SQL)
    assert "FROM xmemberships m " in x.sql(MEMBERSHIPS_SQL)


# The nJy calibration: each flux by its own image's zero point and pixel area map.

#: A tilted plane over the image, steeper along x than y: map[y, x] = 1 + 1e-3 x + 1e-5 y.
PLANE = 1.0 + 1e-3 * np.arange(N)[None, :] + 1e-5 * np.arange(N)[:, None]
#: Its value where A (pixel 50, 50) and B (pixel 20, 80) sit, the pixels 1-based as the fixture places them.
AT_A, AT_B = 1.0 + 1e-3 * 49 + 1e-5 * 49, 1.0 + 1e-3 * 19 + 1e-5 * 79


def test_each_flux_is_calibrated_by_its_own_images_zero_point_and_area_map(tmp_path):
    maps, loaded = {"one.asdf": PLANE, "two.asdf": PLANE + 0.5}, []

    def load(name):
        loaded.append(name)
        return maps[name]

    # epoch 1 at zero point 28.9 (10 nJy per DN/s) on map one; epoch 2, the trigger's, at 26.4 (100) on map two
    out, summary, records = build(tmp_path, reuse_first_epoch=True, zptmags={1: 28.9, 2: 26.4},
                                  area_maps={1: "one.asdf", 2: "two.asdf"}, load_map=load)
    assert loaded == ["one.asdf", "two.asdf"]                    # each distinct map once
    close = lambda value: pytest.approx(value, rel=1e-5)         # noqa: E731 - Avro floats are 32-bit
    a, b = records[1], records[2]
    trigger = a["diaSource"]
    assert (trigger["zeroPoint"], trigger["pixelAreaFactor"]) == (close(26.4), close(AT_A + 0.5))
    assert trigger["psfFlux"] == close(500.0 * 100.0 * (AT_A + 0.5))
    assert trigger["psfFluxErr"] == close(10.0 * 100.0 * (AT_A + 0.5)) and trigger["snr"] == close(50.0)
    assert b["diaSource"]["pixelAreaFactor"] == close(AT_B + 0.5)    # x along the map's second axis
    # the previous detection, epoch 1's, by epoch 1's zero point and map
    (previous,) = a["prvDiaSources"]
    assert (previous["zeroPoint"], previous["pixelAreaFactor"]) == (close(28.9), close(AT_A))
    assert previous["psfFlux"] == close(500.0 * 10.0 * AT_A)
    # the object's statistics are of the calibrated fluxes
    obj = a["diaObject"]
    assert obj["F146PsfFluxNdata"] == 2
    assert obj["F146PsfFluxMean"] == close((500.0 * 10.0 * AT_A + 500.0 * 100.0 * (AT_A + 0.5)) / 2)
    # forced photometry: epoch 1's row is reused (12345 and 54321 DN/s at pixel 50, 50, 1-based)
    reused, measured = a["prvDiaForcedSources"]
    assert (reused["zeroPoint"], reused["pixelAreaFactor"]) == (close(28.9), close(AT_A))
    assert reused["psfFlux"] == close(12345.0 * 10.0 * AT_A)
    assert reused["scienceFlux"] == close(54321.0 * 10.0 * AT_A)
    assert measured["zeroPoint"] == close(26.4)
    assert measured["pixelAreaFactor"] == pytest.approx(AT_A + 0.5, abs=2e-4)   # at its fitted position
    # the forced table keeps the instrumental fluxes
    rows = {r["rid"]: r for r in pq.read_table(out / "forced.parquet").to_pylist() if r["aid"] == 7}
    assert (rows[201]["psf_flux"], rows[201]["science_flux"]) == (12345.0, 54321.0)
    calibration = summary["calibration"]
    assert calibration["maps"] == ["one.asdf", "two.asdf"] and calibration["sources"] == 4
    assert calibration["sources_without_zero_point"] == 0 and calibration["maps_missing"] == []
    # epoch 3's detection of A is on an image that names no map
    assert calibration["zero_point_only"] == [{"map": None, "images": [{"expid": 3, "sca": 8}]}]
    assert "calibration_s" in summary["timing_s"]


def test_an_image_without_a_zero_point_gives_null_fluxes_and_the_others_keep_theirs(tmp_path):
    out, summary, records = build(tmp_path, reuse_first_epoch=False, zptmags={2: None})
    for record in records.values():
        assert fastavro.validation.validate(record, load_schema(), raise_errors=True)
        trigger = record["diaSource"]
        assert trigger["psfFlux"] is None and trigger["psfFluxErr"] is None and trigger["zeroPoint"] is None
    (previous,) = records[1]["prvDiaSources"]
    assert previous["psfFlux"] == 500.0 and previous["zeroPoint"] == pytest.approx(NJY_ZPTMAG)
    assert summary["calibration"]["sources_without_zero_point"] == 2       # the two triggers


def _area_map_file(path) -> bytes:
    import asdf

    asdf.AsdfFile({"roman": {"meta": {"reftype": "AREA"}, "data": PLANE.astype(np.float32)}}).write_to(path)
    return path.read_bytes()


def test_a_set_whose_area_map_the_store_lacks_is_issued_by_zero_point_alone_and_its_manifest_names_the_map_and_images(
        tmp_path, monkeypatch, caplog):
    from rapidpipe.stages import packet

    attempts = refuse_network(monkeypatch)
    (tmp_path / "store" / "area").mkdir(parents=True)
    _area_map_file(tmp_path / "store" / "area" / "one.asdf")         # epoch 1's map; epoch 2's, gone.asdf, is absent
    # crds_server: a run created before the store carries it in its settings; no job reads it
    load = packet.area_map_loader({"pixel_area_map": {"store": "", "crds_server": "https://crds.invalid"},
                                   "crds_store": {"root": (tmp_path / "store").as_uri()}})
    with caplog.at_level("WARNING"):
        out, summary, records = build(tmp_path, reuse_first_epoch=True, zptmags={1: 28.9, 2: 26.4},
                                      area_maps={1: "one.asdf", 2: "gone.asdf"}, load_map=load)
    assert attempts == [] and "gone.asdf is not in the reference store" in caplog.text
    close = lambda value: pytest.approx(value, rel=1e-5)         # noqa: E731 - Avro floats are 32-bit
    assert sorted(records) == [1, 2]                              # the set is issued, both packets
    for record in records.values():
        assert fastavro.validation.validate(record, load_schema(), raise_errors=True)
    # the trigger's image, epoch 2, lacks its map: zero point alone (100 nJy per DN/s), no factor
    trigger = records[1]["diaSource"]
    assert (trigger["zeroPoint"], trigger["pixelAreaFactor"]) == (close(26.4), None)
    assert trigger["psfFlux"] == close(500.0 * 100.0)
    assert records[2]["diaSource"]["psfFlux"] == close(500.0 * 100.0)             # B, the same image
    # epoch 1's image has its map: corrected (10 nJy per DN/s at A's position)
    (previous,) = records[1]["prvDiaSources"]
    assert (previous["zeroPoint"], previous["pixelAreaFactor"]) == (close(28.9), close(AT_A))
    assert previous["psfFlux"] == close(500.0 * 10.0 * AT_A)
    reused, measured = records[1]["prvDiaForcedSources"]
    assert reused["psfFlux"] == close(12345.0 * 10.0 * AT_A) and measured["pixelAreaFactor"] is None
    calibration = summary["calibration"]
    assert calibration["maps"] == ["gone.asdf", "one.asdf"] and calibration["maps_missing"] == ["gone.asdf"]
    assert calibration["zero_point_only"] == [{"map": None, "images": [{"expid": 3, "sca": 8}]},
                                              {"map": "gone.asdf", "images": [{"expid": 2, "sca": 8}]}]


def test_the_loader_reads_a_runs_own_store_in_place_of_the_deployments(tmp_path, monkeypatch):
    from rapidpipe.stages import packet

    attempts = refuse_network(monkeypatch)
    (tmp_path / "own").mkdir()
    _area_map_file(tmp_path / "own" / "one.asdf")
    load = packet.area_map_loader({"pixel_area_map": {"store": (tmp_path / "own").as_uri() + "/"},
                                   "crds_store": {"root": (tmp_path / "absent").as_uri()}})
    assert load("one.asdf")[49, 19] == pytest.approx(PLANE[49, 19], rel=1e-6) and attempts == []


def test_a_map_that_is_in_the_store_and_cannot_be_read_fails_the_job(tmp_path):
    from rapidpipe.stages import packet

    (tmp_path / "area").mkdir()
    (tmp_path / "area" / "one.asdf").write_bytes(b"not an ASDF file")
    load = packet.area_map_loader({"crds_store": {"root": tmp_path.as_uri()}})
    with pytest.raises(Exception, match="(?i)asdf|not"):
        load("one.asdf")


@pytest.mark.parametrize("lookahead", [0, 1, 2])
def test_a_window_image_s_files_never_reach_the_disk_but_the_cutouts(tmp_path, monkeypatch, lookahead):
    """Fetched into memory as measurement reaches them: at every measurement the download cache
    holds only the trigger's cutout images, which the read fetched to disk and which stay for the
    cutouts; a file several images read (epoch 1's PSF, every epoch's science PSF here) is
    fetched once."""
    from tests.unit.fakes3 import FakeS3
    from rapidpipe.products import storage
    from rapidpipe.stages.packet import _beside_url, cutout_files

    s3 = FakeS3()
    for e in (1, 2, 3):
        write_epoch(tmp_path / f"e{e}", [(50, 50, 400.0)], gzipped=True)
        for path in (tmp_path / f"e{e}").iterdir():
            s3.seed("b", f"e{e}/{path.name}", path.read_bytes())
    monkeypatch.setattr(storage, "s3_client", lambda unsigned=False: s3)
    cache = tmp_path / "cache"
    monkeypatch.setattr(prefix, "_cache", cache)
    diff = {e: f"s3://b/e{e}/zogy_diffimage_masked.fits.gz" for e in (1, 2, 3)}
    shared_psf = _beside_url(diff[1], "diffpsf.fits")
    images = [WindowImage(pid=100 + e, rid=200 + e, expid=e, sca=8, fid=8, band="W146",
                          mjdobs=MJD[1] + e, corners=corners(), diff=diff[e],
                          diff_psf=_beside_url(diff[e], "diffpsf.fits"),
                          diff_uncert=_beside_url(diff[e], "zogy_diffimage_uncert_masked.fits"),
                          sci=_beside_url(diff[e], "bkg_subbed_science_image.fits"),
                          sci_psf=shared_psf) for e in (1, 2, 3)]
    keep = cutout_files(diff[2])                 # epoch 2 is the trigger's: _read fetched these
    for url in keep:
        prefix.get(url)

    def held(epoch):
        """The epoch's files in the cache, by plain name, gzipped or not."""
        folder = cache / "b" / f"e{epoch}"
        return {p.name.removesuffix(".gz") for p in folder.iterdir()} if folder.exists() else set()

    seen = {}
    measure = fp.forced_photometry

    def observing(path, psf, positions, rid, product, **kw):
        seen.setdefault(rid, {e: held(e) for e in (1, 2, 3)})
        return measure(path, psf, positions, rid=rid, product=product, **kw)

    monkeypatch.setattr(fp, "forced_photometry", observing)
    ra, dec = (float(v[0]) for v in wcs().all_pix2world([50.0], [50.0], 1))
    rows, measured = measure_forced(images, [fp.Position(7, ra, dec)], {}, 61000.0,
                                    keep=frozenset(keep), lookahead=lookahead)
    assert measured == 3 and sorted(r["rid"] for r in rows) == [201, 202, 203]
    cutouts = {"zogy_diffimage_masked.fits", "bkg_subbed_science_image.fits",
               "awaicgen_output_mosaic_image_resampled_gainmatched.fits"}
    for rid in (201, 202, 203):
        assert seen[rid] == {1: set(), 2: cutouts, 3: set()}
    assert held(1) == set() and held(2) == cutouts and held(3) == set()   # before the job's cleanup
    fetched = [key for call, key in s3.calls if call == "download_fileobj"]
    assert fetched.count("e1/diffpsf.fits.gz") == 1 and len(fetched) == len(set(fetched))


def test_the_forced_step_records_its_division_per_image(tmp_path, monkeypatch):
    """Every part of a window image's cost is counted beside the steps: the images measured, the
    call's elapsed seconds, the fetch threads' download and gunzip, and each read, conversion and fit;
    the parts of the measuring thread never exceed its elapsed seconds and the step keeps its own."""
    from tests.unit.fakes3 import FakeS3
    from rapidpipe.foundation import steps
    from rapidpipe.products import storage
    from rapidpipe.stages.packet import _beside_url

    s3 = FakeS3()
    for e in (1, 2):
        write_epoch(tmp_path / f"e{e}", [(50, 50, 400.0)], gzipped=True)
        for path in (tmp_path / f"e{e}").iterdir():
            s3.seed("b", f"e{e}/{path.name}", path.read_bytes())
    monkeypatch.setattr(storage, "s3_client", lambda unsigned=False: s3)
    monkeypatch.setattr(prefix, "_cache", tmp_path / "cache")
    diff = {e: f"s3://b/e{e}/zogy_diffimage_masked.fits.gz" for e in (1, 2)}
    images = [WindowImage(pid=100 + e, rid=200 + e, expid=e, sca=8, fid=8, band="W146",
                          mjdobs=MJD[1] + e, corners=corners(), diff=diff[e],
                          diff_psf=_beside_url(diff[e], "diffpsf.fits"),
                          diff_uncert=_beside_url(diff[e], "zogy_diffimage_uncert_masked.fits"),
                          sci=_beside_url(diff[e], "bkg_subbed_science_image.fits"),
                          sci_psf=_beside_url(diff[e], "diffpsf.fits")) for e in (1, 2)]
    ra, dec = (float(v[0]) for v in wcs().all_pix2world([50.0], [50.0], 1))
    steps.reset()
    with steps.step("forced"):
        rows, measured = measure_forced(images, [fp.Position(7, ra, dec)], {}, 61000.0)
    got = steps.metrics()
    steps.reset()
    assert measured == 2 and got["forced_images"] == 2
    parts = ("forced_read_diff_s", "forced_read_uncert_s", "forced_read_science_s", "forced_read_psf_s",
             "forced_convert_diff_s", "forced_convert_uncert_s", "forced_convert_science_s", "forced_mask_s",
             "forced_wcs_s", "forced_project_s", "forced_error_science_s", "forced_psf_s", "forced_fit_s",
             "forced_remove_s", "forced_fetch_wait_s", "forced_fetch_download_s", "forced_fetch_gunzip_s",
             "forced_elapsed_s", "step_forced_s", "step_s3_read_s")
    assert all(got[name] >= 0 for name in parts), sorted(set(parts) - set(got))
    own = ("forced_read_diff_s", "forced_read_uncert_s", "forced_read_science_s", "forced_convert_diff_s",
           "forced_convert_uncert_s", "forced_convert_science_s", "forced_mask_s", "forced_wcs_s",
           "forced_project_s", "forced_error_science_s", "forced_psf_s", "forced_fit_s", "forced_remove_s",
           "forced_fetch_wait_s")
    assert sum(got[name] for name in own) <= got["forced_elapsed_s"] + 0.01
    assert got["step_forced_s"] + got["step_s3_read_s"] == pytest.approx(got["forced_elapsed_s"], abs=0.05)


def test_an_image_whose_pairs_are_all_reused_is_never_fetched(tmp_path, monkeypatch):
    from tests.unit.fakes3 import FakeS3
    from rapidpipe.products import storage

    s3 = FakeS3()
    monkeypatch.setattr(storage, "s3_client", lambda unsigned=False: s3)
    monkeypatch.setattr(prefix, "_cache", tmp_path / "cache")
    url = "s3://b/e1/zogy_diffimage_masked.fits.gz"   # absent: a fetch would fail
    image = WindowImage(pid=101, rid=201, expid=1, sca=8, fid=8, band="W146", mjdobs=MJD[1],
                        corners=corners(), diff=url, diff_psf=url, diff_uncert=None, sci=url,
                        sci_psf=None)
    ra, dec = (float(v[0]) for v in wcs().all_pix2world([50.0], [50.0], 1))
    forced_id = fp.forced_measurement_id(201, 7, ra, dec)
    rows, measured = measure_forced([image], [fp.Position(7, ra, dec)],
                                    {forced_id: {"forced_id": forced_id, "aid": 7}}, 61000.0)
    # the reused row had no mid-time (measured before the column) and is given its image's
    assert (rows, measured) == ([{"forced_id": forced_id, "aid": 7, "mjdmid": MJD[1]}], 0) and s3.calls == []


def test_a_reused_pair_held_by_several_sets_takes_the_latest_processed_copy_in_any_row_order():
    """Copies of one forced_id differ in their set's job and time_proc: the read keeps the copy
    of the latest time_proc, then of the highest job, whatever order the table returns them in,
    and the kept row carries no job."""
    from itertools import permutations

    from rapidpipe.stages.packet import REUSE_COLUMNS, reuse_rows

    def row(forced_id, job, time_proc):
        return {**{c: 0 for c in REUSE_COLUMNS}, "forced_id": forced_id, "job": job, "time_proc": time_proc}

    copies = [row(1, 30, 61000.5), row(1, 10, 61000.9), row(1, 20, 61000.9), row(2, 40, 61000.1)]

    class Cursor:
        def __init__(self, rows):
            self.rows = rows

        def execute(self, query, params):
            pass

        def fetchall(self):                      # the sets read
            return []

        def __iter__(self):
            return iter([dict(r) for r in self.rows])

    for order in permutations(copies):
        reuse, sets = reuse_rows(Cursor(order), [7], [1], [4], [99])
        assert sets == {}
        assert sorted(reuse) == [1, 2]
        assert reuse[1] == {k: v for k, v in row(1, 20, 61000.9).items() if k != "job"}, order
        assert reuse[2]["time_proc"] == 61000.1 and "job" not in reuse[2]


class _NoReads:
    def execute(self, *args, **kwargs):
        raise AssertionError("the database was read")


def test_forced_rows_kept_out_of_the_database_are_not_declared_nor_reused():
    """Off, ``forced`` is declared as a file alone, so the publisher loads no row of it, and no stored
    row is read for reuse; on (and absent, as in a body stored before the key), both happen. The
    alerts' index and the catalog matches are files alone either way."""
    off = {"forced_in_database": False}
    def split(packet):
        outputs = packet_outputs(packet)
        return [o[0] for o in outputs if o[2:] == ()], [o[0] for o in outputs if o[2:] == (False,)]

    assert split(off) == (["packets"], ["packet_index", "forced", "external"])
    assert reuse_read(_NoReads(), off, [1], [7], [101], [11]) == ({}, {})
    for on in ({"forced_in_database": True}, {}):
        assert split(on) == (["packets", "forced"], ["packet_index", "external"])
        with pytest.raises(AssertionError, match="read"):
            reuse_read(_NoReads(), on, [1], [7], [101], [11])


def test_the_forced_file_and_the_packets_history_do_not_depend_on_where_its_rows_are_kept(tmp_path):
    for kept in (True, False):
        (tmp_path / str(kept)).mkdir()
        out, summary, records = build(tmp_path / str(kept), reuse_first_epoch=False,
                                      settings={"forced_in_database": kept})
        assert len(pq.read_table(out / "forced.parquet")) == summary["forced_rows"] == 4
        assert summary["forced_in_database"] is kept
        assert {sid: len(r["prvDiaForcedSources"]) for sid, r in records.items()} == {1: 2, 2: 2}


def test_a_neighbour_is_read_under_the_name_its_difference_job_published():
    """A difference job's manifest lists what it published: since round 4 the forced step's three
    inputs and the science error meshes plain, every other image gzipped. Without that list (an
    import) every neighbour follows the difference's own suffix."""
    published = frozenset({"sfftdiffimage_masked.fits", "sfftdiffimage_uncert_masked.fits",
                           "bkg_subbed_science_image.fits", fp.SCI_ERROR_BASENAME, "sfftdiffpsf.fits.gz",
                           "awaicgen_output_mosaic_image_resampled_gainmatched.fits.gz"})
    diff = "s3://b/p/diff/sfftdiffimage_masked.fits"
    assert neighbour("bkg_subbed_science_image.fits", diff, published) == "bkg_subbed_science_image.fits"
    assert neighbour(fp.SCI_ERROR_BASENAME, diff, published) == fp.SCI_ERROR_BASENAME
    assert neighbour("sfftdiffpsf.fits", diff, published) == "sfftdiffpsf.fits.gz"
    assert neighbour("awaicgen_output_mosaic_image_resampled_gainmatched.fits", diff, published).endswith(".gz")
    assert neighbour("sfftdiffpsf.fits", diff) == "sfftdiffpsf.fits"              # an import's
    assert neighbour("sfftdiffpsf.fits", diff + ".gz") == "sfftdiffpsf.fits.gz"   # before round 4, no list


def _window_rows(tmp_path, monkeypatch, forms):
    """``measure_forced`` on one image per form of the same pixels, two stars ten rows from its
    edges: ``"gzipped"`` as published before round 4 (read whole, error from Background2D),
    ``"plain"`` as since (read in part, error from its meshes file). Returns each form's measured
    rows by form and the step's counts."""
    from tests.unit.fakes3 import FakeS3
    from rapidpipe.foundation import steps
    from rapidpipe.products import storage
    from rapidpipe.stages.packet import _beside_url

    stars = [(30, 20, 400.0), (70, 85, 300.0)]   # bands 47 rows apart: two requests a file
    tmp_path.mkdir()
    s3 = FakeS3()
    images = []
    for e, form in enumerate(forms, 1):
        folder = tmp_path / f"{form}{e}"
        write_epoch(folder, stars, gzipped=form == "gzipped")
        if form == "plain":
            fp.write_error_meshes(folder / fp.SCI_ERROR_BASENAME,
                                  fp.science_error_meshes(str(folder / fp.SCI_BASENAME)))
        for path in folder.iterdir():
            s3.seed("b", f"{folder.name}/{path.name}", path.read_bytes())
        diff = f"s3://b/{folder.name}/zogy_diffimage_masked.fits" + (".gz" if form == "gzipped" else "")
        images.append(WindowImage(
            pid=100 + e, rid=200 + e, expid=e, sca=8, fid=8, band="W146", mjdobs=MJD[1] + e,
            corners=corners(), diff=diff, diff_psf=_beside_url(diff, "diffpsf.fits"),
            diff_uncert=_beside_url(diff, "zogy_diffimage_uncert_masked.fits"),
            sci=_beside_url(diff, "bkg_subbed_science_image.fits"), sci_psf=_beside_url(diff, "diffpsf.fits"),
            sci_error=_beside_url(diff, fp.SCI_ERROR_BASENAME) if form == "plain" else None))
    monkeypatch.setattr(storage, "s3_client", lambda unsigned=False: s3)
    monkeypatch.setattr(prefix, "_cache", tmp_path / "cache")
    ra, dec = wcs().all_pix2world([x for x, _, _ in stars], [y for _, y, _ in stars], 1)
    steps.reset()
    with steps.step("forced"):
        rows, measured = measure_forced(images, [fp.Position(7 + i, float(r), float(d))
                                                 for i, (r, d) in enumerate(zip(ra, dec))], {}, 61000.0)
    counts = steps.metrics()
    steps.reset()
    assert measured == 2 * len(forms)
    by_form = {form: sorted((r for r in rows if r["rid"] == 200 + e), key=lambda r: r["aid"])
               for e, form in enumerate(forms, 1)}
    return by_form, counts


MEASURED = ("aid", "x", "y", "psf_flux", "psf_fluxerr", "science_flux", "science_fluxerr", "flags")


def test_a_plain_window_image_is_read_in_part_and_measures_what_the_gzipped_one_does(tmp_path, monkeypatch):
    """Round 4: a window image published plain with its science error meshes is read in part (each
    of its three inputs' header, then one request a band of rows about the positions) and its
    science error comes from the meshes file, no whole-image Background2D; its measurements are the
    gzipped image's, read whole, bit for bit; one window may mix both forms."""
    alone, counts = _window_rows(tmp_path / "a", monkeypatch, ["plain"])
    assert counts["forced_fetch_part_files"] == 3 and counts["forced_fetch_requests"] == 3 * (1 + 2)
    assert counts["forced_fetch_part_rows"] < 3 * N
    assert "forced_read_errmesh_s" in counts and "forced_error_background2d_s" not in counts
    old, counts = _window_rows(tmp_path / "b", monkeypatch, ["gzipped"])
    assert "forced_fetch_part_files" not in counts and "forced_error_background2d_s" in counts
    mixed, _ = _window_rows(tmp_path / "c", monkeypatch, ["gzipped", "plain"])
    pick = lambda rows: [tuple(r[k] for k in MEASURED) for r in rows]   # noqa: E731
    assert pick(alone["plain"]) == pick(old["gzipped"]) == pick(mixed["plain"]) == pick(mixed["gzipped"])
    assert all(np.isfinite(r["science_fluxerr"]) for r in alone["plain"])


def test_a_file_that_is_not_a_plain_float32_image_is_read_whole(tmp_path, monkeypatch):
    """A read in part takes the bytes of an unscaled float32 primary image; any other plain file
    (here float64) is fetched whole, as before round 4."""
    from tests.unit.fakes3 import FakeS3
    from rapidpipe.stages.packet import _stage_part

    s3 = FakeS3()
    data = np.arange(N * N, dtype=np.float64).reshape(N, N)
    path = tmp_path / "d.fits"
    fits.PrimaryHDU(data, header=wcs().to_header()).writeto(path)
    s3.seed("b", "d.fits", path.read_bytes())
    ra, dec = wcs().all_pix2world([50.0], [50.0], 1)
    got, fetched = _stage_part("s3://b/d.fits", [fp.Position(1, float(ra[0]), float(dec[0]))], s3)
    assert isinstance(got, bytes) and got == path.read_bytes()
