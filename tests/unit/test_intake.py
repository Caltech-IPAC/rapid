"""The intake stage on a small synthetic SOC L2 ASDF file and a faked PSF.

Contracts: the FITS file's science header carries
the keywords the difference stage reads and its data are in DN; the SIP header
reproduces the gWCS at the corners and the centre to within the fit's own
bound, ``sip_max_pix_error`` (0.1 px: ``to_fits_sip`` raises when a
fixed-degree fit misses it, and a corner is the domain's edge, where a
polynomial fit is worst); the ``exposures`` and ``l2files`` rows have
exactly their schema columns and the key the file name and the scope give
(the SCA and filter the name's, the ``expid`` the scope's, the id the loop
resolved for the exposure's name), the
``exposures`` row the file's Roman observation identifiers and, with
``[intake] program_id`` unset (``""``, flight's value), the file's own
``PROGRAM``, a set value otherwise (the base's -1), a set value that is not
negative or a file's ``PROGRAM`` that is not positive refused, a program with no ``surveys`` row
written with a warning; the ``exposures`` row is declared only when the
job expects its key; the
manifest names the file's provenance; a file whose own identifiers
contradict its name fails before a manifest; the file name parses as the
stage's docstring says; under another one-to-one naming of exposures the
rows are the same, every ``expid`` the mapping's (the name feeds the check
and no key); a file whose own ePSF
reference is not the one its science PSF names (``EPSFREF``) fails before
a manifest, and one whose PSF names the same reference publishes; the DQ
mask (``[intake] dq_mask_bits``, default 0, nothing masked; flight's
overlay 34671619 with SATURATED, which masks a SATURATED pixel) sets ``SCI``, ``ERR`` and ``VAR_*`` NaN where ``DQ`` has a masked
bit, leaves ``DQ`` as it was, carries ``DQMASK`` and ``NDQMASK`` on each
masked HDU and counts the file's own NaN, the masked pixels and their union
in the manifest; the HLWAS overlay's bits are flight's without
SATURATED; ``[intake] crpix_shift`` (default ``[0, 0]``) is added to
``CRPIX1`` and ``CRPIX2`` and recorded in the manifest, and the HLWAS overlay
carries the measured translation (rapid_docs measurements.md); ``[intake] rederive_wcs``
(default false) reads no reference and keeps the file's
gWCS, and on reads the distortion reference the file names from the
reference store (failing by the file's name when the store lacks it, CRDS
never asked) and writes
the SIP fit of the re-derived gWCS, the manifest naming the reference and
the shift at the centre; the GBTDS overlay turns it on and HLWAS's does not;
``[intake] gaia_proper_motion`` on, a Gaia star that moved by its proper
motion from the copy's ``ref_epoch`` to the frame's mid-exposure reads
offset zero, and off (the shipped value; flight's overlay turns it on) the
offset is the copy's positions' as they are; ``[intake] gw_ghost`` (empty
in the base) sets its SCA's box NaN in ``SCI``, ``ERR`` and ``VAR_*`` over the
file's guide window rows plus the box's row offsets, leaves ``DQ`` as it was,
writes ``NGWGHOST`` and counts the box in the manifest, and flight's box is
WFI12's ghost, columns 2645 to 2668 and window rows plus 0 to 2; the
effective gain [e-/DN] and readout noise [e-] derived from the file's own
``ERR`` and ``VAR_POISSON`` are ``GAINEFF`` and ``RDNOIEFF`` in its PRIMARY and
SCI headers, their units in the comments, the ``l2files`` row's
``gain_eff`` and ``read_noise_eff`` and the manifest's ``effective_gain``,
no HDU carrying ``GAIN`` or ``RDNOISE``, and a file they cannot be derived
from has neither keyword and null columns.
"""

from __future__ import annotations

import contextlib
import gzip
import json
import re
import sys
import types
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import tomllib
from astropy.io import fits
from astropy.wcs import WCS

from rapidpipe.foundation import loop
from rapidpipe.foundation.local import JobContext
from rapidpipe.science import references
from rapidpipe.stages import intake
from tests.support.catalogs import write_gaia_store
from tests.support.network import refuse_network

REPO = Path(__file__).resolve().parents[2]
STEM = "r0034201001001004001_0001_wfi08_f146"
VISIT_ID = "0034201001001004001"            # the file's meta.observation, as rad formats them
OBSERVATION_ID = "003420100100100400101101001"
N = 64
EXPTIME = 294.1
EPSF = "roman_wfi_epsf_0276.asdf"
SETTINGS = {"intake": {"source_root": None, "unsigned": False, "reader": "soc-l2", "sip_degree": 5,
                       "sip_max_pix_error": 0.1, "gzip_level": 1, "program_id": -1,
                       "limmag_nsigma": 5.0, "limmag_clip_sigma": 3.0, "limmag_maxiters": 10,
                       "nominal_zptmag": {"F146": 27.5}, "dq_mask_bits": 0, "gw_ghost": [],
                       "crpix_shift": [0.0, 0.0], "rederive_wcs": False},
            "psf": {"crds_server": "https://crds.invalid"}}
DISTORTION = "roman_wfi_distortion_0003.asdf"
#: Pixels the synthetic file flags, each (y, x, DQ value); (1, 1) is also NaN in the file itself.
FLAGGED = [(1, 1, 1), (2, 3, 33554432), (5, 7, 2 | 1024), (9, 9, 2), (11, 4, 4)]
NATIVE_NAN = [(1, 1), (20, 20)]
#: The file's guide window rows, detector pixels with the 4-px reference border: science rows 10 to 13.
WINDOW_ROWS = (14, 17)
#: The id the loop resolved for STEM's exposure in these tests: any integer, it carries no meaning.
EXPID = 7


def schema_columns(table: str) -> set[str]:
    body = re.search(rf"CREATE TABLE {table} \((.*?)\n\);", (REPO / "database/schema.sql").read_text(),
                     re.S).group(1)
    names = {line.split()[0] for line in body.splitlines()
             if line.strip() and not line.strip().startswith(("UNIQUE", "CHECK", "--"))}
    return names - {"job", "created", "rid"}


def distorted_gwcs(ra: float = 9.67, dec: float = -45.2):
    """A TAN gWCS with a quadratic distortion of about two pixels at the corners."""
    from astropy import coordinates, units as u
    from astropy.modeling import models
    from gwcs import coordinate_frames as cf, wcs

    centre = models.Shift(-(N - 1) / 2) & models.Shift(-(N - 1) / 2)
    distortion = models.Mapping((0, 1, 0, 1)) | (
        models.Polynomial2D(2, c1_0=1.0, c2_0=1e-3, c1_1=5e-4)
        & models.Polynomial2D(2, c0_1=1.0, c0_2=-1e-3, c1_1=5e-4))
    scale = models.Scale(0.11 / 3600) & models.Scale(0.11 / 3600)
    sky = models.Pix2Sky_TAN() | models.RotateNative2Celestial(ra, dec, 180)
    detector = cf.Frame2D(name="detector", axes_order=(0, 1), unit=(u.pix, u.pix))
    world = cf.CelestialFrame(reference_frame=coordinates.ICRS(), name="world",
                              unit=(u.deg, u.deg))
    return wcs.WCS(forward_transform=centre | distortion | scale | sky,
                   input_frame=detector, output_frame=world)


def write_asdf(path: Path, stem: str = STEM) -> None:
    """A small WfiImage: every array the converter reads, the meta it needs."""
    from roman_datamodels import datamodels

    ids = intake.parse_stem(stem)
    model = datamodels.ImageModel.create_fake_data(shape=(N, N))
    rng = np.random.default_rng(0)
    model.data = rng.normal(1.0, 0.05, (N, N)).astype(np.float32)
    model.err = np.full((N, N), 0.05, dtype=np.float16)
    model.var_poisson = np.full((N, N), 0.0025, dtype=np.float16)
    model.dq = np.zeros((N, N), dtype=np.uint32)
    for y, x, bits in FLAGGED:
        model.dq[y, x] = bits
    for y, x in NATIVE_NAN:
        model.data[y, x] = np.nan
    meta = model.meta
    meta.wcs = distorted_gwcs()
    meta.instrument.detector = f"WFI{ids['sca']:02d}"
    meta.instrument.optical_element = ids["filter"]
    meta.exposure.exposure_time = EXPTIME
    from astropy.time import Time
    meta.exposure.start_time = Time("2027-07-01T15:28:47.000")
    meta.exposure.end_time = Time("2027-07-01T15:33:41.110")
    for name in ("program", "execution_plan", "pass", "segment", "observation", "visit", "exposure"):
        setattr(meta.observation, name, ids[name])
    meta.observation.visit_id = VISIT_ID
    meta.observation.observation_id = OBSERVATION_ID
    meta.pointing.target_ra, meta.pointing.target_dec = 9.67, -45.2
    meta.photometry.conversion_megajanskys = 0.24
    meta.photometry.pixel_area = 2.72e-13
    meta.wcs_fit_results = {"status": "SUCCESS", "fitgeom": "rshift", "nmatches": 630,
                            "rmse": 0.17, "mae": 0.13}
    meta.calibration_software_version = "0.23.0"
    meta.ref_file.epsf = f"crds://{EPSF}"
    meta.ref_file.distortion = f"crds://{DISTORTION}"
    meta.guide_star.window_ystart, meta.guide_star.window_ystop = WINDOW_ROWS
    path.parent.mkdir(parents=True, exist_ok=True)
    model.save(path)


def fake_connect(psf_filename: str, surveys: tuple[int, ...] = (-1, -4), exposure_ids=None,
                 injected: str | None = None):
    """A connection factory answering the PSF lookup with ``psf_filename``, the surveys lookup from
    ``surveys`` and the exposure-id lookup with ``exposure_ids(dataset, name)``, an id or ``None``
    (every name :data:`EXPID` by default; ``run_intake`` answers its scope's); the dataset's mark is ``injected``."""
    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, statement, params):
            if "FROM surveys" in statement:
                self.row = (1,) if params[0] in surveys else None
                return
            if "FROM datasets" in statement:
                self.row = (injected,)
                return
            if "FROM exposure_ids" in statement:
                held = exposure_ids(*params) if exposure_ids else EXPID
                self.row = None if held is None else (held,)
                return
            assert "FROM psfs" in statement and params[1:] == (8, 8)
            self.row = (psf_filename,)

        def fetchone(self):
            return self.row

    class Connection:
        def cursor(self):
            return Cursor()

    return lambda: contextlib.nullcontext(Connection())


@pytest.fixture()
def source(tmp_path: Path) -> Path:
    src = tmp_path / "source"
    write_asdf(src / f"{STEM}_cal.asdf")
    yy, xx = np.mgrid[:9, :9]
    psf = np.exp(-((xx - 4) ** 2 + (yy - 4) ** 2) / 4.0).astype(np.float32)
    fits.PrimaryHDU(psf / psf.sum()).writeto(src / "psf.fits")
    return src


def run_intake(tmp_path: Path, source: Path, stem: str = STEM, *,
               expects_exposure: bool = True, dq_mask_bits: int = 0,
               crpix_shift: tuple[float, float] = (0.0, 0.0),
               rederive_wcs: bool = False, program_id: int | str = -1,
               surveys: tuple[int, ...] = (-1, -4), expid: int = EXPID, exposure_ids=None,
               gw_ghost=(), pixel_area_map: dict | None = None, scope: dict | None = None,
               jump_grow: int | None = None, injected: str | None = None) -> Path:
    prefix = tmp_path / "outputs"
    prefix.mkdir(parents=True)
    settings = {**SETTINGS, "intake": {**SETTINGS["intake"], "source_root": source.as_uri() + "/",
                                       "dq_mask_bits": dq_mask_bits, "crpix_shift": list(crpix_shift),
                                       "gw_ghost": list(gw_ghost),
                                       "rederive_wcs": rederive_wcs, "program_id": program_id}}
    if jump_grow is not None:
        settings["intake"]["jump_grow"] = jump_grow
    if pixel_area_map is not None:
        settings["pixel_area_map"] = pixel_area_map
    settings["crds_store"] = {"root": (tmp_path / "store").as_uri()}
    expects = [{"kind": "expects", "product": "l2files", "key": {}, "source_job": None,
                "binding": None}]
    if expects_exposure:
        expects.append({"kind": "expects", "product": "exposures", "key": {}, "source_job": None,
                        "binding": None})
    job = JobContext(job=1, run=1, stage="intake", scope={"dataset": "r00342", "file": stem, "expid": expid, **(scope or {})},
                     survey="HLWAS", dataset="r00342", settings=settings,
                     inputs=[{"kind": "input", "product": "psfs", "key": {}, "source_job": 9,
                              "binding": None}, *expects],
                     attempt=1, prefix=prefix.as_uri() + "/",
                     connect=fake_connect((source / "psf.fits").as_uri(), surveys,
                                          exposure_ids or (lambda dataset, name: expid), injected))
    intake.run(job)
    return prefix


def science_header(prefix: Path) -> tuple[fits.Header, np.ndarray, list[str]]:
    with gzip.open(prefix / f"{STEM}_cal.fits.gz") as stream, fits.open(stream) as hdul:
        return hdul["SCI"].header.copy(), hdul["SCI"].data.copy(), [h.name for h in hdul]


def test_the_fits_file_has_devs_layout_and_the_keywords_the_difference_stage_reads(tmp_path, source):
    header, data, names = science_header(run_intake(tmp_path, source))
    assert names[:2] == ["PRIMARY", "SCI"] and {"ERR", "DQ", "VAR_POISSON"} <= set(names)
    for keyword in ("FILTER", "EXPTIME", "DATE-OBS", "MJD-OBS", "SCA_NUM", "ZPTMAG", "TARGRA",
                    "TARGDEC", "CRVAL1", "CRPIX1", "CD1_1", "CD2_2", "A_ORDER", "B_ORDER"):
        assert keyword in header, keyword
    assert header["FILTER"] == "W146" and header["SCA_NUM"] == 8 and header["BUNIT"] == "DN"
    assert all(f"{p}_{i}_{j}" in header for p in ("A", "B", "AP", "BP") for i in range(6) for j in range(6))
    assert np.isclose(np.nanmedian(data), EXPTIME, rtol=0.01)  # DN/s of about 1 times EXPTIME


def test_the_mid_time_is_the_files_own_then_the_middle_of_start_and_end_then_half_the_exposure():
    from astropy.time import Time
    from rapidpipe.science.intake import exposure_mid_mjd
    start, end = Time("2027-07-01T00:00:00.000"), Time("2027-07-01T00:04:54.110")
    own = Time("2027-07-01T00:02:30.000")                  # not halfway: the file's own wins
    assert exposure_mid_mjd(own, start, end, 294.11) == pytest.approx(own.mjd, abs=1e-10)
    assert exposure_mid_mjd("2027-07-01T00:02:30.000", start, end, 294.11) == pytest.approx(own.mjd, abs=1e-10)
    assert exposure_mid_mjd(None, start, end, 200.0) == pytest.approx(start.mjd + 147.055 / 86400.0, abs=1e-10)
    assert exposure_mid_mjd(None, start, None, 200.0) == pytest.approx(start.mjd + 100.0 / 86400.0, abs=1e-10)


def test_the_converted_file_carries_the_mid_time_as_mjd_avg_between_its_start_and_end(tmp_path, source):
    from astropy.time import Time
    header, _, _ = science_header(run_intake(tmp_path, source))
    start, end = Time("2027-07-01T15:28:47.000").mjd, Time("2027-07-01T15:33:41.110").mjd
    assert header["MJD-OBS"] == pytest.approx(start, abs=1e-9)
    assert start < header["MJD-AVG"] < end


def test_the_zptmag_is_the_files_own_and_the_nominal_table_only_without_photometry():
    """The intake's fallback reads the table the reference stage also uses."""
    from rapidpipe.science.intake import compute_zptmag

    table = {"F146": 27.01}
    calibrated = types.SimpleNamespace(meta=types.SimpleNamespace(
        photometry=types.SimpleNamespace(conversion_megajanskys=0.24, pixel_area=2.72e-13)))
    assert compute_zptmag(calibrated, "F146", table) == pytest.approx(
        -2.5 * np.log10(0.24 * 1.0e6 * 2.72e-13 / 3631.0))
    assert compute_zptmag(types.SimpleNamespace(meta=types.SimpleNamespace()), "F146", table) == 27.01
    unset = types.SimpleNamespace(meta=types.SimpleNamespace(
        photometry=types.SimpleNamespace(conversion_megajanskys=None, pixel_area=None)))
    assert compute_zptmag(unset, "F146", table) == 27.01


def test_the_sip_header_reproduces_the_gwcs_within_the_fits_own_bound(tmp_path, source):
    header, _, _ = science_header(run_intake(tmp_path, source))
    gwcs = distorted_gwcs()
    x = np.array([0, N - 1, N - 1, 0, (N - 1) / 2])
    y = np.array([0, 0, N - 1, N - 1, (N - 1) / 2])
    ra_s, dec_s = WCS(header).all_pix2world(x, y, 0)
    ra_g, dec_g = gwcs(x, y)
    offset_px = np.hypot((ra_s - ra_g) * np.cos(np.radians(dec_g)), dec_s - dec_g) * 3600 / 0.11
    assert offset_px.max() < SETTINGS["intake"]["sip_max_pix_error"]


def test_the_rows_have_their_schema_columns_and_the_key_the_name_and_the_scope_give(tmp_path, source):
    prefix = run_intake(tmp_path, source, expid=4321)
    (exposure,) = pq.read_table(prefix / "exposures.parquet").to_pylist()
    (l2file,) = pq.read_table(prefix / "l2files.parquet").to_pylist()
    assert set(exposure) == schema_columns("exposures")
    assert set(l2file) == schema_columns("l2files")
    expid = 4321                      # the scope's, the id the loop resolved for r0034201001001004001_0001
    assert (exposure["dataset"], exposure["expid"], exposure["program_id"]) == ("r00342", expid, -1)
    assert {k: exposure[k] for k in ("execution_plan", "pass", "segment", "observation", "visit",
                                     "exposure", "visit_id", "observation_id")} == {
        "execution_plan": 1, "pass": 1, "segment": 1, "observation": 4, "visit": 1, "exposure": 1,
        "visit_id": VISIT_ID, "observation_id": OBSERVATION_ID}
    assert (l2file["dataset"], l2file["expid"], l2file["sca"], l2file["fid"]) == ("r00342", expid, 8, 8)
    assert l2file["filename"] == (prefix.as_uri() + "/") + f"{STEM}_cal.fits.gz"
    assert np.isfinite(l2file["limmag"]) and l2file["overlapfields"] and l2file["field"] > 0


def test_the_manifest_names_the_provenance(tmp_path, source):
    manifest = json.loads((run_intake(tmp_path, source) / "manifest.json").read_text())
    assert [o["table"] for o in manifest["outputs"]] == ["exposures", "l2files"]
    assert manifest["source"].endswith(f"{STEM}_cal.asdf")
    provenance = manifest["provenance"]
    assert (provenance["program"], provenance["pass"], provenance["observation"], provenance["visit"],
            provenance["exposure"]) == (342, 1, 4, 1, 1)
    assert provenance["romancal"] == "0.23.0"
    assert provenance["wcs_fit_results"]["status"] == "SUCCESS"
    assert provenance["wcs_fit_results"]["rmse"] == pytest.approx(0.17)


def test_the_exposures_row_is_declared_only_when_the_job_expects_it(tmp_path, source):
    expected = json.loads((run_intake(tmp_path / "a", source) / "manifest.json").read_text())
    assert [o["table"] for o in expected["outputs"]] == ["exposures", "l2files"]
    sibling = run_intake(tmp_path / "b", source, expects_exposure=False)
    assert [o["table"] for o in json.loads((sibling / "manifest.json").read_text())["outputs"]] \
        == ["l2files"]
    assert not (sibling / "exposures.parquet").exists()


def test_a_file_whose_identifiers_contradict_its_name_fails_before_a_manifest(tmp_path, source):
    other = "r0034201002001004001_0001_wfi08_f146"  # pass 2 by name
    (source / f"{STEM}_cal.asdf").rename(source / f"{other}_cal.asdf")  # pass 1 inside
    with pytest.raises(ValueError, match="identifiers"):
        run_intake(tmp_path, source, stem=other)
    assert not (tmp_path / "outputs" / "manifest.json").exists()


def test_a_set_program_id_is_the_rows_whatever_the_file_says(tmp_path, source):
    (exposure,) = pq.read_table(run_intake(tmp_path, source, program_id=-4) / "exposures.parquet").to_pylist()
    assert exposure["program_id"] == -4  # the file's PROGRAM is 342


def test_an_unset_program_id_is_each_files_own_program(tmp_path, source):
    flight = "r0104901001001002001_0001_wfi08_f146"
    write_asdf(source / f"{flight}_cal.asdf", flight)
    programs = [pq.read_table(run_intake(tmp_path / stem, source, stem, program_id="",
                                         surveys=(342, 1049)) / "exposures.parquet")
                .column("program_id").to_pylist() for stem in (STEM, flight)]
    assert programs == [[342], [1049]]


def test_a_program_with_no_surveys_row_is_written_with_a_warning(tmp_path, source, caplog):
    with caplog.at_level("WARNING", logger=intake.log.name):
        known = run_intake(tmp_path / "known", source, program_id="", surveys=(342,))
    assert not [r for r in caplog.records if "surveys" in r.getMessage()]
    with caplog.at_level("WARNING", logger=intake.log.name):
        unknown = run_intake(tmp_path / "unknown", source, program_id="", surveys=())
    assert [r.getMessage() for r in caplog.records if "surveys" in r.getMessage()] == [
        "program_id 342 is not in the surveys table"]
    for prefix in (known, unknown):
        assert pq.read_table(prefix / "exposures.parquet").column("program_id").to_pylist() == [342]


def test_an_unset_program_id_refuses_a_file_with_no_program():
    assert intake.program_id("", fits.Header({"PROGRAM": 1049}), STEM) == 1049
    assert intake.program_id(-3, fits.Header(), STEM) == -3
    with pytest.raises(ValueError, match="no PROGRAM"):
        intake.program_id("", fits.Header(), STEM)


@pytest.mark.parametrize("setting, program", [(1049, 1049), (0, 342), ("", 0), ("", -4)])
def test_the_program_id_sign_guard_refuses_a_set_id_not_negative_and_a_file_program_not_positive(
        setting, program):
    """A simulation's set id is negative and flight's own PROGRAM positive, so the two never share one."""
    with pytest.raises(ValueError, match="not negative" if setting != "" else "not positive"):
        intake.program_id(setting, fits.Header({"PROGRAM": program}), STEM)


def test_flight_reads_the_files_program_and_every_simulation_resolves_to_a_negative_id():
    from rapidpipe.foundation.layers import resolve

    settings = REPO / "rapidpipe/settings"
    for path in sorted((settings / "datasets").glob("*.toml")):
        program = resolve(settings / "base.toml", path)[0]["intake"]["program_id"]
        if path.stem == "flight":
            assert program == "", path.name
        else:
            assert isinstance(program, int) and program < 0, path.name


def test_the_stem_parses():
    ids = intake.parse_stem("r0034201013001014018_0003_wfi18_f213")
    assert ids == {"program": 342, "execution_plan": 1, "pass": 13, "segment": 1, "observation": 14,
                   "visit": 18, "exposure": 3, "sca": 18, "filter": "F213"}
    with pytest.raises(ValueError):
        intake.parse_stem("r00342_0001_wfi08_f146")


def test_a_readers_name_function_is_the_only_thing_a_naming_change_touches(tmp_path, source, monkeypatch):
    """The name feeds the check against exposure_ids and no key: under another one-to-one naming, with the
    ids keyed by the new names, the rows are the same."""
    def rows(prefix):
        return [pq.read_table(prefix / f"{t}.parquet").to_pylist() for t in ("exposures", "l2files")]

    before = rows(run_intake(tmp_path / "before", source, expid=55,
                             exposure_ids=lambda d, n: 55 if n == "r0034201001001004001_0001" else None))
    original = loop.stem_ids
    monkeypatch.setattr(intake, "stem_ids", lambda stem: {**original(stem), "name": "x/" + original(stem)["name"]})
    after = rows(run_intake(tmp_path / "after", source, expid=55,
                            exposure_ids=lambda d, n: 55 if n == "x/r0034201001001004001_0001" else None))
    # The file's URL and the gzip's checksum carry the attempt's prefix and the conversion's time.
    volatile = ("filename", "checksum")
    strip = [[{k: v for k, v in row.items() if k not in volatile} for row in table] for table in before]
    assert [[{k: v for k, v in row.items() if k not in volatile} for row in table] for table in after] == strip


def _name_epsf(source: Path, name: str) -> None:
    with fits.open(source / "psf.fits", mode="update") as hdul:
        hdul[0].header["EPSFREF"] = name


def test_a_psf_from_the_files_own_epsf_reference_is_accepted(tmp_path, source):
    _name_epsf(source, EPSF)
    assert (run_intake(tmp_path, source) / "manifest.json").exists()


def test_a_psf_from_another_epsf_reference_refuses_the_file_before_a_manifest(tmp_path, source):
    _name_epsf(source, "roman_wfi_epsf_0999.asdf")
    with pytest.raises(ValueError, match="roman_wfi_epsf_0999.asdf"):
        run_intake(tmp_path, source)
    assert not (tmp_path / "outputs" / "manifest.json").exists()


def hdus(prefix: Path) -> dict[str, fits.ImageHDU]:
    with gzip.open(prefix / f"{STEM}_cal.fits.gz") as stream, fits.open(stream) as hdul:
        return {h.name: h.copy() for h in hdul[1:] if h.is_image}


def test_dq_mask_bits_zero_is_devs_behaviour_nothing_masked(tmp_path, source):
    prefix = run_intake(tmp_path, source)
    images = hdus(prefix)
    assert all("DQMASK" not in h.header for h in images.values())
    assert np.isnan(images["SCI"].data).sum() == len(NATIVE_NAN)
    manifest = json.loads((prefix / "manifest.json").read_text())
    assert manifest["dq"] == {"mask_bits": 0, "masked": 0, "nan_input": 2, "nan_output": 2}
    assert manifest["metrics"] == {"masked_fraction": 0.0}


def test_the_flight_mask_masks_a_saturated_pixel(tmp_path, source):
    from roman_datamodels.dqflags import pixel

    from rapidpipe.foundation.layers import resolve

    settings = REPO / "rapidpipe/settings"
    body, _ = resolve(settings / "base.toml", settings / "datasets/flight.toml")
    bits = body["intake"]["dq_mask_bits"]
    assert bits & int(pixel.SATURATED)
    images = hdus(run_intake(tmp_path, source, dq_mask_bits=bits))
    assert (9, 9, int(pixel.SATURATED)) in FLAGGED
    assert np.isnan(images["SCI"].data[9, 9]) and np.isnan(images["ERR"].data[9, 9])
    assert int(images["DQ"].data[9, 9]) == int(pixel.SATURATED)


def test_the_mask_sets_sci_err_and_var_nan_keeps_dq_and_counts_the_union(tmp_path, source, caplog):
    bits = 1 | 1024 | 33554432  # DO_NOT_USE, DEAD, UNRELIABLE_FLAT
    with caplog.at_level("INFO"):
        prefix = run_intake(tmp_path, source, dq_mask_bits=bits)
    assert "DQ mask 33555457 (DO_NOT_USE+DEAD+UNRELIABLE_FLAT): 3 pixels" in caplog.text
    images = hdus(prefix)
    masked = {(y, x) for y, x, flags in FLAGGED if flags & bits}
    assert masked == {(1, 1), (2, 3), (5, 7)}
    for name in ("SCI", "ERR", "VAR_POISSON"):
        data, header = images[name].data, images[name].header
        assert all(np.isnan(data[y, x]) for y, x in masked), name
        assert header["DQMASK"] == bits and header["NDQMASK"] == len(masked), name
    assert np.isfinite(images["SCI"].data[9, 9]) and np.isfinite(images["ERR"].data[11, 4])
    assert "DQMASK" not in images["DQ"].header
    assert {(y, x, int(images["DQ"].data[y, x])) for y, x, _ in FLAGGED} == set(FLAGGED)
    union = masked | set(NATIVE_NAN)
    assert {tuple(p) for p in np.argwhere(np.isnan(images["SCI"].data))} == union
    manifest = json.loads((prefix / "manifest.json").read_text())
    assert manifest["dq"] == {"mask_bits": bits, "masked": 3, "nan_input": 2,
                              "nan_output": len(union)}
    assert manifest["metrics"]["masked_fraction"] == pytest.approx(3 / N**2)


def test_the_flight_ghost_box_is_wfi12s_fixed_columns_over_the_window_rows():
    from rapidpipe.foundation.layers import resolve
    from rapidpipe.science.intake import gw_ghost_pixels

    settings = REPO / "rapidpipe/settings"
    base, _ = resolve(settings / "base.toml")
    assert base["intake"]["gw_ghost"] == []
    body, _ = resolve(settings / "base.toml", settings / "datasets/flight.toml")
    ghosts = body["intake"]["gw_ghost"]
    # r0104901001001002002_0003_wfi12_f158: window rows 1804 to 1819, the ghost at science rows 1801 to 1816
    box = gw_ghost_pixels((4088, 4088), 12, 1804, 1819, ghosts)
    rows, cols = np.nonzero(box.any(axis=1))[0], np.nonzero(box.any(axis=0))[0]
    assert (rows.min(), rows.max(), cols.min(), cols.max()) == (1800, 1817, 2645, 2668)
    assert box.sum() == 18 * 24
    assert gw_ghost_pixels((4088, 4088), 7, 1804, 1819, ghosts) is None
    assert gw_ghost_pixels((4088, 4088), 12, None, None, ghosts) is None  # no window: passes, unmasked


def test_the_ghost_box_is_nan_in_sci_err_and_var_keeps_dq_and_is_counted(tmp_path, source):
    ghost = {"sca": 8, "columns": [30, 33], "rows": [0, 2]}
    prefix = run_intake(tmp_path, source, gw_ghost=[ghost])
    images = hdus(prefix)
    box = np.zeros((N, N), dtype=bool)
    box[10:16, 30:34] = True  # science rows 10 to 13 of the window, plus 0 to 2
    for name in ("SCI", "ERR", "VAR_POISSON"):
        assert np.isnan(images[name].data[box]).all() and images[name].header["NGWGHOST"] == 24, name
    assert {tuple(p) for p in np.argwhere(np.isnan(images["SCI"].data))} == \
        {tuple(p) for p in np.argwhere(box)} | set(NATIVE_NAN)
    assert "NGWGHOST" not in images["DQ"].header and not images["DQ"].data[box].any()
    manifest = json.loads((prefix / "manifest.json").read_text())
    assert manifest["dq"]["gw_ghost"] == 24 and manifest["dq"]["nan_output"] == 24 + len(NATIVE_NAN)


def test_dq_flag_names_decodes_the_mask_in_bit_order():
    from rapidpipe.science.intake import dq_flag_names

    assert dq_flag_names(34671619) == "DO_NOT_USE+SATURATED+DEAD+HOT+NONLINEAR+NO_LIN_CORR+UNRELIABLE_FLAT"
    assert dq_flag_names(0) == ""


def test_the_hlwas_mask_is_238s_named_bits_without_saturated():
    from roman_datamodels.dqflags import pixel

    overlay = tomllib.loads((REPO / "rapidpipe/settings/datasets/hlwas-r00342.toml").read_text())
    names = ("DO_NOT_USE", "DEAD", "HOT", "NONLINEAR", "NO_LIN_CORR", "UNRELIABLE_FLAT")
    named = 0
    for name in names:
        named |= int(pixel[name])
    assert overlay["intake"]["dq_mask_bits"] == named
    assert named | int(pixel.SATURATED) == 34671619  # flight's mask
    assert not named & int(pixel.SATURATED) and not named & int(pixel.JUMP_DET)


def test_crpix_shift_defaults_to_nothing_and_translates_the_wcs_by_the_setting(tmp_path, source):
    shipped = tomllib.loads((REPO / "rapidpipe/settings/base.toml").read_text())
    assert shipped["intake"]["crpix_shift"] == [0.0, 0.0]
    still, _, _ = science_header(run_intake(tmp_path / "still", source))
    prefix = run_intake(tmp_path / "moved", source, crpix_shift=(0.25, -0.5))
    moved, _, _ = science_header(prefix)
    assert moved["CRPIX1"] == pytest.approx(still["CRPIX1"] + 0.25)
    assert moved["CRPIX2"] == pytest.approx(still["CRPIX2"] - 0.5)
    world = WCS(still).all_pix2world([[10.0, 20.0]], 0)
    assert WCS(moved).all_world2pix(world, 0)[0] == pytest.approx([10.25, 19.5], abs=1e-4)
    assert json.loads((prefix / "manifest.json").read_text())["crpix_shift"] == [0.25, -0.5]


def test_the_hlwas_overlay_carries_the_measured_translation():
    overlay = tomllib.loads((REPO / "rapidpipe/settings/datasets/hlwas-r00342.toml").read_text())
    assert overlay["intake"]["crpix_shift"] == [0.12, -0.99]


#: The re-derived gWCS the faked romancal assigns: the file's moved this many pixels in declination.
SHIFT_PX = 3.0


@pytest.fixture()
def fake_romancal(monkeypatch, tmp_path):
    """romancal's ``load_wcs`` faked to assign a moved gWCS, the file's distortion reference in the store."""
    calls = []

    def load_wcs(model, reference_files):
        calls.append(reference_files)
        model.meta["wcs"] = distorted_gwcs(dec=-45.2 + SHIFT_PX * 0.11 / 3600)
        return model

    module = types.ModuleType("romancal.assign_wcs.assign_wcs")
    module.load_wcs = load_wcs
    for name in ("romancal", "romancal.assign_wcs"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    monkeypatch.setitem(sys.modules, "romancal.assign_wcs.assign_wcs", module)

    (tmp_path / "store" / "distortion").mkdir(parents=True)
    (tmp_path / "store" / "distortion" / DISTORTION).write_bytes(b"distortion")
    return calls


def test_rederive_wcs_defaults_to_devs_behaviour_the_files_own_gwcs(tmp_path, source, fake_romancal):
    prefix = run_intake(tmp_path, source)
    assert fake_romancal == []
    manifest = json.loads((prefix / "manifest.json").read_text())
    assert manifest["wcs"] == {"rederived": False}
    assert "wcs_shift_dx_px" not in manifest["metrics"]


def test_rederive_wcs_fits_the_gwcs_rederived_from_the_files_own_distortion_reference_read_from_the_store(
        tmp_path, source, fake_romancal, monkeypatch):
    attempts = refuse_network(monkeypatch)
    prefix = run_intake(tmp_path, source, rederive_wcs=True)
    assert attempts == []
    assert Path(fake_romancal[0]["distortion"]) == tmp_path / "store" / "distortion" / DISTORTION
    header, _, _ = science_header(prefix)
    moved = distorted_gwcs(dec=-45.2 + SHIFT_PX * 0.11 / 3600)
    centre = (N - 1) / 2
    ra_s, dec_s = WCS(header).all_pix2world([centre], [centre], 0)
    ra_g, dec_g = moved(centre, centre)
    assert np.hypot((ra_s[0] - ra_g) * np.cos(np.radians(dec_g)), dec_s[0] - dec_g) * 3600 / 0.11 \
        < SETTINGS["intake"]["sip_max_pix_error"]
    manifest = json.loads((prefix / "manifest.json").read_text())
    assert manifest["wcs"]["rederived"] and manifest["wcs"]["distortion"] == DISTORTION
    assert manifest["wcs"]["store"] == f"{(tmp_path / 'store').as_uri()}/distortion"
    shift = np.hypot(manifest["metrics"]["wcs_shift_dx_px"], manifest["metrics"]["wcs_shift_dy_px"])
    assert shift == pytest.approx(SHIFT_PX, abs=0.05)


def test_a_distortion_reference_the_store_lacks_fails_the_intake_naming_the_file_and_contacts_no_one(
        tmp_path, source, fake_romancal, monkeypatch):
    (tmp_path / "store" / "distortion" / DISTORTION).unlink()
    attempts = refuse_network(monkeypatch)
    with pytest.raises(references.MissingReference, match=DISTORTION) as failure:
        run_intake(tmp_path, source, rederive_wcs=True)
    assert failure.value.name == DISTORTION and attempts == [] and fake_romancal == []
    assert not (tmp_path / "outputs" / "manifest.json").exists()


def test_the_gbtds_overlay_rederives_the_wcs_and_hlwas_does_not():
    overlays = REPO / "rapidpipe/settings/datasets"
    gbtds = tomllib.loads((overlays / "gbtds-r00340.toml").read_text())
    hlwas = tomllib.loads((overlays / "hlwas-r00342.toml").read_text())
    assert gbtds["intake"]["rederive_wcs"] is True
    assert "rederive_wcs" not in hlwas.get("intake", {})


PM_MAS_YR = (-15.0, 12.0)      # (pmra, pmdec): about 1.4 and 1.1 px over ten years


def gaia_frame(tmp_path: Path, proper_motion: bool):
    """A frame at 2026.0 whose stars sit on its WCS, and a 2016.0 copy that moved by ``PM_MAS_YR``."""
    from rapidpipe.science.alerts.crossmatch import propagate_positions
    from tests.unit.test_astrometry import frame, grid, tan_wcs

    w, stars = tan_wcs(), grid()
    ra, dec = w.all_pix2world(stars[:, 0], stars[:, 1], 0)
    pmra, pmdec = (np.full(len(stars), v) for v in PM_MAS_YR)
    ra16, dec16 = propagate_positions(ra, dec, -pmra, -pmdec, 10.0)
    path = tmp_path / "gaia"
    path.mkdir()
    write_gaia_store(path, [{"ra": float(r), "dec": float(d), "pmra": float(PM_MAS_YR[0]),
                             "pmdec": float(PM_MAS_YR[1])} for r, d in zip(ra16, dec16)])

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, statement, params):
            assert "FROM catalogs" in statement

        def fetchone(self):
            return (path.as_uri() + "/",)

    class Connection:
        def cursor(self):
            return Cursor()

    job = types.SimpleNamespace(
        settings={"intake": {"gaia_proper_motion": proper_motion}},
        inputs=[{"kind": "input", "product": "catalogs", "source_job": 3,
                 "key": {"dataset": "flight", "name": "gaia", "version": 1}}],
        connect=lambda: contextlib.nullcontext(Connection()))
    mid = 51544.5 + 26.0 * 365.25                                 # 2026.0
    header = fits.Header({"MJD-OBS": mid - 30.0 / 86400.0, "EXPTIME": 60.0, "MJD-AVG": mid})
    return job, frame(stars), w, header, (ra16, dec16)


def test_with_proper_motion_a_star_moved_by_it_reads_offset_zero(tmp_path):
    job, image, w, header, _ = gaia_frame(tmp_path, proper_motion=True)
    measured = intake._gaia_metrics(job, image, w, header)
    assert measured["n_gaia_stars"] > 0
    assert measured["gaia_dx_px"] == pytest.approx(0.0, abs=0.03)
    assert measured["gaia_dy_px"] == pytest.approx(0.0, abs=0.03)


def test_without_proper_motion_the_offset_is_the_copys_positions_as_they_are(tmp_path):
    from rapidpipe.science.astrometry import gaia_offset

    job, image, w, header, (ra16, dec16) = gaia_frame(tmp_path, proper_motion=False)
    measured = intake._gaia_metrics(job, image, w, header)
    assert measured == gaia_offset(image, w, ra16, dec16)
    assert abs(measured["gaia_dy_px"]) > 0.5


def test_the_shipped_setting_reads_the_copy_as_it_is_and_flight_propagates():
    shipped = tomllib.loads((REPO / "rapidpipe/settings/base.toml").read_text())
    flight = tomllib.loads((REPO / "rapidpipe/settings/datasets/flight.toml").read_text())
    assert shipped["intake"]["gaia_proper_motion"] is False
    assert flight["intake"]["gaia_proper_motion"] is True


class _Nodes:
    """A datamodel-shaped mapping whose ``unreadable`` nodes raise on access."""

    def __init__(self, nodes: dict, unreadable: set):
        self.nodes, self.unreadable = nodes, unreadable

    def keys(self):
        return list(self.nodes)

    def __getitem__(self, key):
        if key in self.unreadable:
            raise OSError(f"block of {key} is corrupt")
        return self.nodes[key]


def test_an_unreadable_masked_node_fails_intake_and_an_unknown_extra_is_skipped():
    from rapidpipe.science.intake import asdf_image_nodes, asdf_table_nodes

    image = np.zeros((4, 4), dtype=np.float32)
    nodes = {"meta": {}, "data": image, "err": image, "extra": image}
    for read in (asdf_image_nodes, asdf_table_nodes):
        with pytest.raises(OSError, match="err"):
            read(_Nodes(nodes, {"err"}))
    assert [name for name, _ in asdf_image_nodes(_Nodes(nodes, {"extra"}))] == ["data", "err"]
    assert asdf_table_nodes(_Nodes(nodes, {"extra"})) == []


# The pixel area map's name: the file's own, else the area store's index; CRDS is never asked.

AREA_MAP = "roman_wfi_area_0101.asdf"
AREA_SETTINGS = {"lookup": True, "store": ""}
#: WFI08's area references change on 2027-03-01 and 2027-09-01; the synthetic file starts 2027-07-01.
INDEX = {"maps": [
    {"detector": "WFI08", "useafter": "2026-10-13T00:00:00", "name": "roman_wfi_area_0080.asdf"},
    {"detector": "WFI08", "useafter": "2027-03-01T00:00:00", "name": AREA_MAP},
    {"detector": "WFI08", "useafter": "2027-09-01T00:00:00", "name": "roman_wfi_area_0120.asdf"},
    {"detector": "WFI16", "useafter": "2027-06-01T00:00:00", "name": "roman_wfi_area_0116.asdf"}]}
INDEX_NAME = "index-20270901T142000Z-0123456789ab.json"


def area_store(tmp_path: Path, index: dict | None = INDEX, name: str = INDEX_NAME) -> dict:
    """Settings whose reference store is under ``tmp_path``, its area prefix holding ``index`` as ``name``."""
    (tmp_path / "store" / "area").mkdir(parents=True, exist_ok=True)
    if index is not None:
        (tmp_path / "store" / "area" / name).write_text(json.dumps(index))
    return {"pixel_area_map": AREA_SETTINGS, "crds_store": {"root": (tmp_path / "store").as_uri()}}


def started(source: Path, target: Path, start: str) -> Path:
    """A copy of the synthetic file whose exposure starts at ``start``."""
    from astropy.time import Time
    from roman_datamodels import datamodels

    with datamodels.open(source / f"{STEM}_cal.asdf") as model:
        model.meta.exposure.start_time = Time(start)
        model.save(target)
    return target


def test_the_area_map_name_is_the_files_own_when_it_names_one_and_no_index_is_read(
        tmp_path, source, monkeypatch):
    from roman_datamodels import datamodels

    named = tmp_path / "named.asdf"
    with datamodels.open(source / f"{STEM}_cal.asdf") as model:
        model.meta.ref_file.area = "crds://roman_wfi_area_0085.asdf"
        model.save(named)
    attempts = refuse_network(monkeypatch)
    settings = area_store(tmp_path, index=None)
    assert intake.pixel_area_map(named, settings) == ("roman_wfi_area_0085.asdf", {"source": "file"})
    assert attempts == []


@pytest.mark.parametrize("start, name", [("2027-08-31T23:59:59", AREA_MAP),
                                         ("2027-09-01T00:00:00", "roman_wfi_area_0120.asdf"),
                                         ("2027-09-01T00:00:01", "roman_wfi_area_0120.asdf")])
def test_an_exposure_either_side_of_a_change_of_area_reference_gets_the_map_of_its_own_side(
        tmp_path, source, monkeypatch, start, name):
    attempts = refuse_network(monkeypatch)
    settings = area_store(tmp_path)
    found = intake.pixel_area_map(started(source, tmp_path / "dated.asdf", start), settings)
    index = f"{(tmp_path / 'store').as_uri()}/area/{INDEX_NAME}"
    assert found == (name, {"source": "index", "index": index}) and attempts == []


def test_an_exposure_before_every_entry_of_its_detector_is_unresolved_and_never_given_the_nearest_map(
        tmp_path, source, monkeypatch, caplog):
    attempts = refuse_network(monkeypatch)
    settings = area_store(tmp_path)
    with caplog.at_level("WARNING"):
        name, record = intake.pixel_area_map(started(source, tmp_path / "early.asdf", "2026-10-12T23:00:00"),
                                             settings)
    assert name is None and record["source"] is None and attempts == []
    assert "WFI08" in record["unresolved"] and "2026-10-12T23:00:00" in record["unresolved"]
    assert record["unresolved"] in caplog.text


def test_a_store_with_no_index_leaves_the_map_unresolved_and_says_so(tmp_path, source, monkeypatch):
    attempts = refuse_network(monkeypatch)
    name, record = intake.pixel_area_map(source / f"{STEM}_cal.asdf", area_store(tmp_path, index=None))
    assert name is None and record["source"] is None and "index-*.json" in record["unresolved"]
    assert attempts == []


def test_the_newest_index_is_the_one_read(tmp_path, source):
    older = {"maps": [{"detector": "WFI08", "useafter": "2026-10-13T00:00:00", "name": "roman_wfi_area_0080.asdf"}]}
    area_store(tmp_path, older, "index-20270301T142000Z-ffffffffffff.json")
    area_store(tmp_path, older, "index.json")
    name, record = intake.pixel_area_map(source / f"{STEM}_cal.asdf", area_store(tmp_path))
    assert name == AREA_MAP and record["index"].endswith(INDEX_NAME)


def test_a_run_whose_settings_carry_crds_server_and_its_own_store_reads_that_stores_index_json_and_contacts_no_one(
        tmp_path, source, monkeypatch):
    own = tmp_path / "own"
    own.mkdir()
    (own / "index.json").write_text(json.dumps(INDEX))
    attempts = refuse_network(monkeypatch)
    settings = {"pixel_area_map": {"lookup": True, "store": own.as_uri() + "/",
                                   "crds_server": "https://crds.invalid", "crds_context": "roman-operational"},
                "psf": {"crds_server": "https://crds.invalid"}}
    found = intake.pixel_area_map(source / f"{STEM}_cal.asdf", settings)
    assert found == (AREA_MAP, {"source": "index", "index": f"{own.as_uri()}/index.json"})
    assert attempts == []


def test_under_lookup_the_name_is_the_pamref_keyword_the_l2files_column_and_in_the_manifest(
        tmp_path, source, monkeypatch):
    attempts = refuse_network(monkeypatch)
    area_store(tmp_path)
    prefix = run_intake(tmp_path, source, pixel_area_map=AREA_SETTINGS)
    with gzip.open(prefix / f"{STEM}_cal.fits.gz") as stream, fits.open(stream) as hdul:
        assert hdul[0].header["PAMREF"] == AREA_MAP
    (l2file,) = pq.read_table(prefix / "l2files.parquet").to_pylist()
    assert l2file["pixel_area_map"] == AREA_MAP
    manifest = json.loads((prefix / "manifest.json").read_text())
    assert manifest["pixel_area_map"] == {"name": AREA_MAP, "source": "index",
                                          "index": f"{(tmp_path / 'store').as_uri()}/area/{INDEX_NAME}"}
    assert "pixel_area_map" in manifest["conversion"]["timings_s"] and attempts == []


def test_an_unresolved_map_is_null_in_the_row_and_named_with_its_reason_in_the_manifest(
        tmp_path, source, monkeypatch):
    attempts = refuse_network(monkeypatch)
    prefix = run_intake(tmp_path, source, pixel_area_map=AREA_SETTINGS)        # the store has no index
    (l2file,) = pq.read_table(prefix / "l2files.parquet").to_pylist()
    recorded = json.loads((prefix / "manifest.json").read_text())["pixel_area_map"]
    assert l2file["pixel_area_map"] is None and recorded["name"] is None
    assert "index-*.json" in recorded["unresolved"] and attempts == []


@pytest.mark.parametrize("table", [None, {**AREA_SETTINGS, "lookup": False}])
def test_without_lookup_or_its_settings_table_no_index_is_read_and_no_name_is_recorded(
        tmp_path, source, monkeypatch, table):
    monkeypatch.setattr(references, "area_index", lambda store, get: pytest.fail("the index was read"))
    prefix = run_intake(tmp_path, source, pixel_area_map=table)
    with gzip.open(prefix / f"{STEM}_cal.fits.gz") as stream, fits.open(stream) as hdul:
        assert "PAMREF" not in hdul[0].header
    (l2file,) = pq.read_table(prefix / "l2files.parquet").to_pylist()
    assert l2file["pixel_area_map"] is None
    assert "pixel_area_map" not in json.loads((prefix / "manifest.json").read_text())


def test_lookup_under_a_reader_other_than_soc_l2_is_refused(tmp_path):
    settings = {"intake": {**SETTINGS["intake"], "reader": "rimtimsim"}, "pixel_area_map": AREA_SETTINGS}
    job = JobContext(job=1, run=1, stage="intake", scope={"dataset": "r00342", "file": STEM},
                     survey="HLWAS", dataset="r00342", settings=settings, inputs=[], attempt=1,
                     prefix=tmp_path.as_uri() + "/", connect=fake_connect(""))
    with pytest.raises(ValueError, match="pixel_area_map"):
        intake.run(job)


def test_the_effective_gain_is_gaineff_in_the_headers_the_row_and_the_manifest_and_gain_is_gone(
        tmp_path, source):
    prefix = run_intake(tmp_path, source)
    (l2file,) = pq.read_table(prefix / "l2files.parquet").to_pylist()
    # The file's data are about 1 DN/s and its var_poisson 0.0025 (float16): g = data / (var_poisson t).
    assert l2file["gain_eff"] == pytest.approx(1.0 / (float(np.float16(0.0025)) * EXPTIME), rel=0.01)
    assert np.isfinite(l2file["read_noise_eff"]) and l2file["read_noise_eff"] >= 0.0
    with gzip.open(prefix / f"{STEM}_cal.fits.gz") as stream, fits.open(stream, checksum=True) as hdul:
        for hdu in (hdul["PRIMARY"], hdul["SCI"]):
            assert hdu.header["GAINEFF"] == pytest.approx(l2file["gain_eff"], rel=1e-6)
            assert hdu.header.comments["GAINEFF"] == "[e-/DN] effective gain from L2 var_poisson"
            assert hdu.header["RDNOIEFF"] == pytest.approx(l2file["read_noise_eff"], rel=1e-6, abs=1e-6)
            assert hdu.header.comments["RDNOIEFF"] == "[e-] effective readout noise from L2 err"
        for hdu in hdul:
            assert "GAIN" not in hdu.header and "RDNOISE" not in hdu.header
            assert hdu.verify_checksum() == 1, hdu.name
    recorded = json.loads((prefix / "manifest.json").read_text())["effective_gain"]
    assert recorded["gain_eff"] == pytest.approx(l2file["gain_eff"])
    assert recorded["var_rnoise_source"] == "err**2 - var_poisson" and recorded["gain_npix"] > 0


def test_a_file_without_an_effective_gain_has_no_gaineff_and_null_columns(tmp_path, source, monkeypatch):
    monkeypatch.setattr(intake.effective_gain, "effective_gain_from_fits", lambda path: None)
    prefix = run_intake(tmp_path, source)
    (l2file,) = pq.read_table(prefix / "l2files.parquet").to_pylist()
    assert l2file["gain_eff"] is None and l2file["read_noise_eff"] is None
    with gzip.open(prefix / f"{STEM}_cal.fits.gz") as stream, fits.open(stream) as hdul:
        for hdu in hdul:
            assert not {"GAIN", "RDNOISE", "GAINEFF", "RDNOIEFF"} & set(hdu.header)
    assert json.loads((prefix / "manifest.json").read_text())["effective_gain"] is None
