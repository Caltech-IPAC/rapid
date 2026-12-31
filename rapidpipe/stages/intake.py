"""``intake``: one SOC L2 ASDF file in, a published ``l2files`` row and its FITS out.

The first stage of a dataset whose L2 inputs are Roman WFI ASDF files (the
SOC simulations; later MAST's deliveries). Its contract is
:class:`rapidpipe.foundation.local.JobContext`: ``run(job)`` writes files
and ``manifest.json`` and returns. The job's scope names one file by its
stem under the run's ``[intake] source_root`` and carries the exposure's
``expid``, the id ``exposure_ids`` holds for the stem's exposure name in
the dataset (the loop resolves it before it submits; a hand run gets it
from ``rapidpipe exposure id``)::

    {"dataset": "r00342", "file": "r0034201001001004001_0001_wfi08_f146", "expid": 7}

The stage first checks that the scope's ``expid`` is that name's id, and
exits 65 when it is not (a hand-typed scope naming another exposure's id,
or a name no id was resolved for): the one way two exposures could still
meet under one id. It then fetches ``<source_root><file>_cal.asdf`` (anonymously when
``unsigned``), converts it to FITS
(:mod:`rapidpipe.science.intake`), gzips it at ``gzip_level``, measures the
limiting magnitude with the science PSF of the ``psfs`` set the job names
as an input (refusing the file, before a manifest, when the PSF names an
ePSF reference, ``EPSFREF``, other than the file's own
``meta.ref_file.epsf``), and declares one ``l2files`` row with the centre, corners,
tessellation field, overlapping fields and HEALPix indexes the import
stage derives the same way, and one ``exposures`` row only when the job
expects the ``exposures`` key (the loop gives that expectation to one
SCA of an exposure; a row nothing binds is not written). The row's
``program_id`` is the file's own ``PROGRAM`` (``meta.observation.program``)
when ``[intake] program_id`` is ``""``, flight's value, so one run can hold
several flight programs; a simulation's dataset sets its fixed negative id
there instead (the base's -1, the SOC GBTDS simulation's). The sign is guarded: a set
value that is not negative, or a file's ``PROGRAM`` that is not positive,
fails the job. A ``program_id`` with no ``surveys`` row is written, with a
warning. Its
Roman observation identifiers (``execution_plan``, ``pass``, ``segment``,
``observation``, ``visit``, ``exposure``, ``visit_id``, ``observation_id``)
are the converted header's
(:func:`rapidpipe.science.intake.exposure_identifiers`), null for a reader
whose header lacks them. The calibrated file
carries the gWCS and the whole ``meta`` tree, so its ``_wcs.asdf`` sidecar
is not read.

The file name, ``r<program:5><plan:2><pass:3><segment:3>
<observation:3><visit:3>_<exposure:4>_wfi<sca:2>_<filter>``, must agree
with the file's own ``meta``; its SCA and filter are the key's. The key's
``expid`` is the scope's: an integer the database handed out for the
exposure's name (the stem up to and including its exposure number, so
program, plan, pass, segment, observation, visit and exposure,
:func:`rapidpipe.foundation.loop.stem_ids`), the same for every SCA of the
exposure, and carrying no meaning (rapid_docs exposure-id). The manifest records the
file's provenance: its observation identifiers, romancal's version and the
Gaia fit's summary.

``[intake] reader`` names the input format. ``soc-l2`` (the default)
is the above. ``openuniverse`` reads OpenUniverse 2024's
``<source_root><filter>/<pointing>/<file>_simple.asdf``
(:mod:`rapidpipe.science.intake_openuniverse`): the stem is
``roman_<survey>_<filter>_<pointing>_wfi<sca>``, the file's own filter and
detector must agree with it, and the exposure's name is the stem up to the
pointing, the index into the survey's observing sequence (one exposure per
pointing). ``rimtimsim`` reads RimTimSim's ``<source_root><stem>.fits.gz``,
converted ``lite`` files (:mod:`rapidpipe.science.intake_rimtimsim`):
the stem is ``rimtimsim_WFI_<filter>_SCA<NN>_<exposure>_lite``, the file's
own filter and SCA must agree with it, and the exposure's name is the
filter and exposure number. ``socsims-lite`` reads the
socsims lite files, the SOC simulation as the same converter wrote it (fake
sources and a TAN-SIP WCS), ``<source_root><stem>_cal_lite.fits.gz`` with the SOC
stem, by the same module: the key and the name are the SOC reader's, the
observation identifiers the stem's.
``kept`` reads the ``fetch`` duty's kept copy of a SOC L2 file
(:mod:`rapidpipe.vpo.fetch`): the one the job's scope names (``source``, its URL, which the
``products`` duty gives), else the newest under ``<source_root><stem>/``
(each kept version is keyed by the file's own date, so the last key is the
newest delivery), with the SOC stem and checks. What the copy is decides how
it is read (:func:`kept_convert`): the SOC's ASDF (``.asdf``, unchanged) as
``soc-l2`` reads it, so the products are those of the SOC's own file; RAPID's
unmasked conversion of it (``.fits.gz``) by
:func:`rapidpipe.science.intake.kept_to_fits`, which sets the run's maker cards
and applies the DQ mask and the ghost box as the ASDF conversion does
(on six flight frames, every byte equal) and cannot re-derive
the WCS: ``rederive_wcs`` needs the ASDF. ``kept-fits`` is the same reader
under the name the settings of older runs carry.

``[intake] dq_mask_bits`` is the DQ mask (0, the base,
masks nothing; flight's overlay sets 34671619, SATURATED included): the conversion sets ``SCI``, ``ERR`` and
``VAR_*`` NaN where ``DQ`` has any of the bits. The manifest's ``dq``
records the bits (an integer) and three pixel counts of the science image: the file's
own NaN (``nan_input``), the masked pixels (``masked``) and the NaN written
(``nan_output``, their union); ``metrics.masked_fraction`` is ``masked``
over the image's pixels.

``[intake] jump_grow`` (0, the base, adds nothing) adds to
that mask every pixel within so many pixels, rows and columns, of one ``DQ``
flags JUMP_DET (1: its 3 x 3), whether or not the bits name the flag;
``dq.jump_grow`` then records it and the counts above include the pixels.
Only ``soc-l2`` files and their kept copies are read this way.

``[intake] gw_ghost`` (empty, the base, masks nothing) lists
guide-window ghost boxes the L2 DQ does not flag, one per SCA: fixed
columns over the rows of the exposure's own guide window
(``meta.guide_star.window_ystart``/``window_ystop``) plus row offsets
(:func:`rapidpipe.science.intake.gw_ghost_pixels`). The conversion sets
the box NaN in ``SCI``, ``ERR`` and ``VAR_*`` as the DQ mask does, leaves
``DQ`` as it was and writes ``NGWGHOST``; the manifest's ``dq.gw_ghost``
counts the box's pixels (0 for an SCA with no box). Only ``soc-l2`` files
and their kept copies carry a guide window; another reader with a box is refused, and a file of
a boxed SCA without window rows passes unmasked, with a warning. Flight's
overlay boxes WFI12's known ghost until the L2 DQ flags it.

``[intake] crpix_shift`` is a translation of the WCS, ``[dx, dy]`` pixels
added to ``CRPIX1`` and ``CRPIX2`` of every HDU that carries them, before
anything reads the header (``[0, 0]``, the base, moves nothing): a
dataset whose WCS sits off its own stars by a constant measured offset
carries the correction on its overlay. When the job names the dataset's
Gaia ``catalogs`` product as an input (the loop does once one is official),
``metrics`` records ``gaia_dx_px``, ``gaia_dy_px`` and ``n_gaia_stars``,
the median offset of the frame's stars from the copy through the shifted
WCS, measured minus predicted (:mod:`rapidpipe.science.astrometry`).
``[intake] gaia_proper_motion`` (false: the copy's positions as they are)
first carries each star by its proper motion from the copy's ``ref_epoch``
to the frame's mid-exposure, for a sky that moves (flight).

``[intake] rederive_wcs`` (false, the base: the file's gWCS) is
the GBTDS WCS fix: the stage reads the distortion reference the file
names (``meta.ref_file.distortion``) by name from the pipeline's reference
store (:mod:`rapidpipe.science.references`), never from CRDS, and fails
naming the file when the store lacks it; the conversion re-derives the gWCS from it before the SIP fit
(:func:`rapidpipe.science.intake.rederive_wcs`, romancal's
``AssignWcsStep`` body). The file's own reference, not CRDS's current
one: r00340 names ``roman_wfi_distortion_0003.asdf``, and the current
context's ``0076`` puts the frame about 1,770 px away. The manifest's
``wcs`` records the reference, the store it was read from and the shift the fix made at the image
centre (``metrics.wcs_shift_dx_px`` and ``_dy_px``).

The effective gain and readout noise
(:mod:`rapidpipe.science.effective_gain`) are derived from the converted
file's own ``ERR`` and ``VAR_POISSON`` (and ``VAR_RNOISE`` or ``VAR_FLAT``),
over its finite pixels with no DQ flag: ``GAINEFF`` [e-/DN] and ``RDNOIEFF``
[e-] in its PRIMARY and SCI headers, the ``l2files`` row's ``gain_eff`` and
``read_noise_eff`` and the manifest's ``effective_gain``. A file without
those arrays, or too few usable pixels, has neither keyword and null
columns. No HDU keeps a ``GAIN`` or ``RDNOISE`` card.

A copy with injected sources is marked in its ASDF tree, and every HDU of the
FITS file made from it carries the mark as ``INJECTED``
(:mod:`rapidpipe.science.injection.mark`). The file's mark and its dataset's
(``datasets.injected``) must be the same catalogue version, or both none: the
stage exits 65 on any other pair, before it converts anything, so no dataset
holds injected pixels without the mark the publisher refuses to send by
(:func:`rapidpipe.foundation.publish_kafka.route`).
"""

from __future__ import annotations

import hashlib
import logging
import re
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

import asdf
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
from astropy.io import fits
from astropy.wcs import WCS

from rapidpipe.exitcodes import CommandExit, ExitCode
from rapidpipe.foundation.local import JobContext
from rapidpipe.foundation.loop import stem_ids
from rapidpipe.foundation.prefix import get, newest
from rapidpipe.foundation.steps import step
from rapidpipe.science import effective_gain, intake_openuniverse, intake_rimtimsim, references
from rapidpipe.science.alerts.crossmatch import (
    GAIA_DEFAULT_REF_EPOCH, GAIA_PM_MAX_ARCSEC_PER_YEAR, epoch_offset_years, propagate_positions)
from rapidpipe.science.catalogs.readers import cone_of_corners, gaia_reader
from rapidpipe.science.astrometry import gaia_offset
from rapidpipe.science.intake import asdf_to_fits, exposure_identifiers, gzip_file, kept_to_fits
from rapidpipe.science.injection import mark as injection_mark
from rapidpipe.science.limmag import limiting_magnitude
from rapidpipe.science.spatial import (
    healpix_indexes, image_centre_and_corners, overlapping_fields, tessellation_field)

log = logging.getLogger(__name__)

#: A SOC L2 file stem: program, plan, pass, segment, observation, visit, exposure, SCA, filter.
STEM = re.compile(r"r(?P<program>\d{5})(?P<execution_plan>\d{2})(?P<pass>\d{3})(?P<segment>\d{3})"
                  r"(?P<observation>\d{3})(?P<visit>\d{3})_(?P<exposure>\d{4})_wfi(?P<sca>\d{2})"
                  r"_(?P<filter>f\d{3})")

#: The filters table's fids by RAPID filter name (schema.sql).
FIDS = {"F184": 1, "H158": 2, "J129": 3, "K213": 4, "R062": 5, "Y106": 6, "Z087": 7, "W146": 8}

#: The readers of the ``fetch`` duty's kept copies: one reader, and the name older runs' settings carry.
KEPT_READERS = ("kept", "kept-fits")

#: Rows of a converted file are good: the conversion finished.
STATUS_GOOD = 1

#: The ``meta.wcs_fit_results`` entries the manifest keeps.
WCS_FIT_SUMMARY = ("status", "fitgeom", "nmatches", "rmse", "mae", "proper_rot")


def parse_stem(stem: str) -> dict[str, int | str]:
    """The identifiers a SOC L2 file name carries; ``ValueError`` for another name."""
    match = STEM.fullmatch(stem)
    if match is None:
        raise ValueError(f"{stem!r} is not a SOC L2 file stem")
    fields = {k: int(v) for k, v in match.groupdict().items() if k != "filter"}
    return {**fields, "filter": match["filter"].upper()}


def run(job: JobContext) -> None:
    settings = job.settings["intake"]
    stem = job.scope["file"]
    if job.scope["dataset"] != job.dataset:
        raise ValueError(f"scope dataset {job.scope['dataset']!r} is not the run's {job.dataset!r}")
    reader = settings["reader"]
    if reader not in READERS:
        raise ValueError(f"[intake] reader {reader!r} is not one of {sorted(READERS)}")
    gw_ghost = list(settings["gw_ghost"])
    if gw_ghost and reader not in SOC_READERS:
        raise ValueError(f"[intake] gw_ghost needs a guide window, which only soc-l2 files and their"
                         f" kept copies carry, not {reader!r}'s")
    ghost_setting = {"gw_ghost": gw_ghost} if gw_ghost else {}
    # An older run's settings lack the key: 0.
    jump_grow = int(settings.get("jump_grow", 0))
    if jump_grow and reader not in SOC_READERS:
        raise ValueError(f"[intake] jump_grow reads L2's JUMP_DET flag, which only soc-l2 files and their"
                         f" kept copies carry, not {reader!r}'s")
    grow_setting = {"jump_grow": jump_grow} if jump_grow else {}
    # An older run's settings lack the [pixel_area_map] table: no lookup.
    area_settings = job.settings.get("pixel_area_map", {"lookup": False})
    if area_settings["lookup"] and reader not in SOC_READERS:
        raise ValueError(f"[pixel_area_map] lookup chooses a map by a file's detector and start time, "
                         f"which only soc-l2 files and their kept copies carry, not {reader!r}'s")
    ids = READERS[reader]["parse_stem"](stem)
    expid = _check_expid(job, stem)
    timings: dict[str, float] = {}
    mark = time.monotonic()

    def lap(step: str) -> None:
        nonlocal mark
        now = time.monotonic()
        timings[step] = round(now - mark, 3)
        mark = now

    source = settings["source_root"].rstrip("/") + "/" + READERS[reader]["source_key"](stem)
    if reader in KEPT_READERS:
        source = job.scope.get("source") or newest(source, unsigned=bool(settings["unsigned"]))
    asdf_path = get(source, unsigned=bool(settings["unsigned"]))
    lap("fetch")
    injected = _check_mark(job, asdf_path, source)
    area_map = area_source = None
    if area_settings["lookup"]:
        with step("pixel_area_map"):
            area_map, area_source = pixel_area_map(asdf_path, job.settings)
        lap("pixel_area_map")

    fits_name = f"{stem}_cal.fits.gz"
    with tempfile.TemporaryDirectory(prefix="rapidpipe-intake-") as scratch:
        fits_path = Path(scratch) / f"{stem}_cal.fits"
        distortion = None
        if settings["rederive_wcs"]:
            distortion_store = references.location(job.settings, "distortion")
            distortion = references.read(distortion_store, ref_file(asdf_path, "distortion"), get)
            lap("distortion")
        with step("convert"):
            conversion = READERS[reader]["convert"](
                asdf_path, fits_path, distortion=distortion, sip_degree=int(settings["sip_degree"]),
                sip_max_pix_error=float(settings["sip_max_pix_error"]),
                nominal_zptmag=settings["nominal_zptmag"], swname="rapidpipe intake",
                swvers=f"job {job.job}",  # the job names its run, the run its revision
                created=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                dq_mask_bits=int(settings["dq_mask_bits"]), **ghost_setting, **grow_setting)
        lap("convert")
        shift = [float(v) for v in settings["crpix_shift"]]
        if any(shift):
            _shift_crpix(fits_path, shift)
        if area_map is not None:
            _write_pamref(fits_path, area_map)
        with step("effective_gain"):
            effective = effective_gain.effective_gain_from_fits(fits_path)
            gain_eff = None if effective is None else effective["gain"]
            read_noise_eff = None if effective is None else effective["readout_noise"]
            # No GAIN or RDNOISE in the file, so no tool adds the Poisson noise a second time.
            effective_gain.update_fits_keywords(fits_path, extnames=("PRIMARY", "SCI"), gain=gain_eff,
                                                readout_noise=read_noise_eff, units="DN")
        injection_mark.write([fits_path], injected)
        lap("effective_gain")
        with step("gzip"):
            gzip_file(fits_path, job.path / fits_name, int(settings["gzip_level"]))
        lap("gzip")
        with step("gaia"):
            with fits.open(fits_path) as hdul:
                primary, header = hdul[0].header.copy(), hdul[1].header.copy()
                n_pixels = int(hdul[1].data.size)
                nan_output = int(np.count_nonzero(np.isnan(hdul[1].data)))
                gaia = _gaia_metrics(job, hdul[1].data, WCS(header), header)
        if reader in SOC_READERS:
            _check_key(stem, ids, header)  # the openuniverse reader checks its file's own in the conversion
        fid = FIDS[header["FILTER"]]
        psf = _science_psf(job, fid, ids["sca"])
        _check_epsf(stem, primary, psf)
        with step("limmag"):
            limmag = limiting_magnitude(fits_path, psf,
                                        settings["limmag_nsigma"], settings["limmag_clip_sigma"],
                                        settings["limmag_maxiters"])
        lap("limmag" if gaia is None else "limmag_gaia")
        fits_bytes = fits_path.stat().st_size

    key = {"dataset": job.dataset, "expid": expid, "sca": ids["sca"], "fid": fid}
    l2file = _l2file(job, header, key, fits_name, limmag)
    l2file["pixel_area_map"] = area_map
    l2file["gain_eff"], l2file["read_noise_eff"] = gain_eff, read_noise_eff
    dateobs = datetime.fromisoformat(header["DATE-OBS"])
    exposure = {"dataset": job.dataset, "expid": expid, "dateobs": dateobs,
                "exptime": float(header["EXPTIME"]),
                "program_id": program_id(settings["program_id"], header, stem),
                **exposure_identifiers(header)}
    tables = [("l2files", [l2file])]
    if any(i["kind"] == "expects" and i["product"] == "exposures" for i in job.inputs):
        tables.insert(0, ("exposures", [exposure]))
        _warn_unknown_program(job, exposure["program_id"])
    outputs = []
    for table, rows in tables:
        pq.write_table(pa.Table.from_pylist(rows), job.path / f"{table}.parquet")
        outputs.append((table, f"{table}.parquet"))
    lap("rows")
    fit = primary_fit(primary)
    masked = conversion["dq_masked"] or 0
    dq = {"mask_bits": int(settings["dq_mask_bits"]), "masked": masked,
          "nan_input": conversion["sci_nan_input"], "nan_output": nan_output, **grow_setting}
    if gw_ghost:
        dq["gw_ghost"] = conversion["gw_ghost"] or 0
    metrics = {"masked_fraction": masked / n_pixels}
    wcs = {"rederived": distortion is not None}
    if distortion is not None:
        dx, dy = conversion["wcs_shift_px"]
        wcs |= {"distortion": distortion.name, "store": distortion_store, "shift_px": [round(dx, 4), round(dy, 4)]}
        metrics |= {"wcs_shift_dx_px": dx, "wcs_shift_dy_px": dy}
    area = {"pixel_area_map": {"name": area_map, **area_source}} if area_settings["lookup"] else {}
    job.write_manifest(
        outputs, source=source,
        provenance={**ids,
                    "romancal": primary.get("HIERARCH meta calibration_software_version"),
                    "wcs_fit_results": fit},
        dq=dq, wcs=wcs, metrics={**metrics, **(gaia or {})},
        crpix_shift=shift, **area,
        effective_gain=None if effective is None else {
            "gain_eff": gain_eff, "read_noise_eff": read_noise_eff,
            "gain_p16": effective["gain_p16"], "gain_p84": effective["gain_p84"],
            "gain_npix": effective["gain_npix"], "rnoise_npix": effective["rnoise_npix"],
            "var_rnoise_source": effective["var_rnoise_source"]},
        conversion={"hdus": conversion["hdus"], "asdf_bytes": asdf_path.stat().st_size,
                    "fits_bytes": fits_bytes, "fits_gz_bytes": (job.path / fits_name).stat().st_size,
                    "timings_s": timings})
    log.info("intake %s: %s", stem, timings)


def kept_convert(kept_path: Path, fits_path: Path, **conversion) -> dict:
    """A kept copy as the intake's FITS file, by what the copy is: the SOC's ASDF through the SOC
    file's own conversion, RAPID's FITS conversion through ``kept_to_fits``.

    An ASDF copy is keyed by its file date. It is opened here under the SOC's name, ``fits_path``'s
    with ``.asdf``, since the conversion writes the name it opens (``ORIGFILE``, ``meta filename``).
    """
    if kept_path.suffix != ".asdf":
        return kept_to_fits(kept_path, fits_path, **conversion)
    named = fits_path.with_suffix(".asdf")
    named.symlink_to(kept_path.resolve())
    return asdf_to_fits(named, fits_path, **conversion)


#: Each ``[intake] reader``: its stem parser (the identifiers checked against the file's own), the
#: file's path under the source root and its conversion. The exposure's name is the loop's
#: :func:`~rapidpipe.foundation.loop.stem_ids`, one branch per reader, and its id the scope's.
READERS = {
    "soc-l2": {"parse_stem": parse_stem, "source_key": lambda stem: stem + "_cal.asdf",
               "convert": asdf_to_fits},
    "openuniverse": {"parse_stem": intake_openuniverse.parse_stem,
                     "source_key": intake_openuniverse.source_key,
                     "convert": intake_openuniverse.simple_model_to_fits},
    "rimtimsim": {"parse_stem": intake_rimtimsim.parse_stem, "source_key": intake_rimtimsim.source_key,
                  "convert": intake_rimtimsim.lite_to_fits},
    "socsims-lite": {"parse_stem": parse_stem, "source_key": intake_rimtimsim.source_key,
                     "convert": intake_rimtimsim.lite_to_fits},
    **dict.fromkeys(KEPT_READERS, {"parse_stem": parse_stem, "source_key": lambda stem: stem + "/",
                                   "convert": kept_convert}),
}

#: The readers of a SOC L2 file, the ASDF or its kept copy: the file's own identifiers, guide window and
#: detector and start time are in either.
SOC_READERS = ("soc-l2", *KEPT_READERS)


def ref_file(path: Path, reftype: str) -> str:
    """The CRDS reference of ``reftype`` the L2 file (or its kept FITS conversion) names, without the
    ``crds://`` scheme."""
    if path.name.endswith((".fits", ".fits.gz")):
        return PurePosixPath(str(fits.getheader(path, 0)[f"HIERARCH meta ref_file {reftype}"])).name
    with asdf.open(path, lazy_load=True, memmap=False) as af:
        return PurePosixPath(str(af["roman"]["meta"]["ref_file"][reftype])).name


def pixel_area_map(asdf_path: Path, settings: dict) -> tuple[str | None, dict]:
    """The CRDS name of an L2 file's pixel area map, and where the name came from.

    The file's own ``meta.ref_file.area`` when it names a file, else the
    index the run names (``[calibration] area_index``, a version label's) or,
    when it names none, the area store's newest
    (:func:`rapidpipe.science.references.area_index`):
    the detector's map with the latest date at or before the exposure's
    start. CRDS is never asked. An exposure with no applicable entry, or a
    store with no index, is unresolved: no map is recorded for the image,
    never the nearest one, and the manifest says why. An intake does not
    fail for want of a map; an index that is there and cannot be read fails
    it, and so does a named one that is gone or changed.

    TODO(crds-area-keyword): flight L2 files carry ``INCOMPLETE`` in
    ``meta.ref_file.area``, so the file gives none today. If CRDS fills
    it, the index can be retired.

    Parameters
    ----------
    asdf_path : pathlib.Path
        The L2 ASDF file, or its kept FITS conversion (``.fits.gz``), whose primary carries the same leaves.
    settings : dict
        The run's settings.

    Returns
    -------
    tuple of (str or None, dict)
        The map's name, e.g. ``roman_wfi_area_0085.asdf``, and the
        manifest's record of it: ``source`` (``file`` or ``index``; None
        when unresolved), with ``index`` the index's URL when one was
        read and ``unresolved`` the reason when no name was found.
    """
    if asdf_path.name.endswith((".fits", ".fits.gz")):     # a kept conversion: the same leaves, as cards
        primary = fits.getheader(asdf_path, 0)
        named = PurePosixPath(str(primary.get("HIERARCH meta ref_file area", ""))).name
        detector = str(primary["HIERARCH meta instrument detector"])
        start = primary["HIERARCH meta exposure start_time"]
    else:
        with asdf.open(asdf_path, lazy_load=True, memmap=False) as af:
            meta = af["roman"]["meta"]
            named = PurePosixPath(str(meta["ref_file"].get("area", ""))).name
            detector = str(meta["instrument"]["detector"])
            start = meta["exposure"]["start_time"]
    if named.endswith(".asdf"):
        return named, {"source": "file"}
    start = str(getattr(start, "isot", start))[:19]
    store = references.location(settings, "area")
    bound = settings.get("calibration", {}).get("area_index", "")
    try:
        index, index_name = references.area_index(store, get, bound)
    except references.MissingReference as error:
        if bound:
            raise
        log.warning("pixel area map: unresolved for %s at %s: %s", detector, start, error)
        return None, {"source": None, "unresolved": str(error)}
    name = references.area_map_at(index, detector, start)
    if name is None:
        reason = f"{store}/{index_name} has no area map for {detector} at or before {start}"
        log.warning("pixel area map: unresolved: %s", reason)
        return None, {"source": None, "index": f"{store}/{index_name}", "unresolved": reason}
    return name, {"source": "index", "index": f"{store}/{index_name}"}


def primary_fit(primary) -> dict:
    """The Gaia fit's summary, from the primary header's ``meta wcs_fit_results`` cards."""
    return {name: primary.get(f"HIERARCH meta wcs_fit_results {name}") for name in WCS_FIT_SUMMARY}


def program_id(setting: int | str, header, stem: str) -> int:
    """The ``exposures`` row's program: the setting when a dataset sets one, else the file's own ``PROGRAM``.

    Parameters
    ----------
    setting : int or str
        ``[intake] program_id``; ``""`` means unset.
    header : astropy.io.fits.Header
        The converted file's science header.
    stem : str
        The file's stem, for the error message.

    Returns
    -------
    int
        The program number.

    The sign tells a simulation from flight: a set value must be negative
    (a simulation's id) and a file's own ``PROGRAM`` positive, else
    ``ValueError``.
    """
    if setting != "":
        if int(setting) >= 0:
            raise ValueError(f"{stem}: [intake] program_id {setting} is not negative; a set value is a "
                             f"simulation's id, and \"\" reads each file's own PROGRAM")
        return int(setting)
    if header.get("PROGRAM") is None:
        raise ValueError(f"{stem}: [intake] program_id is unset and the file has no PROGRAM")
    if int(header["PROGRAM"]) <= 0:
        raise ValueError(f"{stem}: the file's PROGRAM {header['PROGRAM']} is not positive; a simulation's "
                         f"overlay sets its negative [intake] program_id")
    return int(header["PROGRAM"])


def _warn_unknown_program(job: JobContext, program: int) -> None:
    """Log a warning when ``program`` has no ``surveys`` row; the row is written either way.

    Parameters
    ----------
    job : JobContext
        The intake job, for its database connection.
    program : int
        The ``exposures`` row's ``program_id``.
    """
    with job.connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM surveys WHERE program_id = %s", (program,))
        known = cur.fetchone() is not None
    if not known:
        log.warning("program_id %d is not in the surveys table", program)


def _check_key(stem: str, ids: dict, header) -> None:
    """The file's own identifiers must be the ones its name gives."""
    own = {"program": header["PROGRAM"], "execution_plan": header["EXECPLAN"], "pass": header["PASS"],
           "segment": header["SEGMENT"], "observation": header["OBSERVTN"], "visit": header["VISIT"],
           "exposure": header["EXPOSURE"], "sca": header["SCA_NUM"]}
    named = {k: ids[k] for k in own}
    if own != named:
        raise ValueError(f"{stem}: the file's own identifiers {own} are not its name's {named}")


def _check_mark(job: JobContext, path: Path, source: str) -> str | None:
    """The catalogue version ``path`` is an injected copy of, checked to be its dataset's mark.

    Parameters
    ----------
    job : JobContext
        The intake job: its dataset, and its connection for the read.
    path : pathlib.Path
        The fetched input file.
    source : str
        The file's URL, for the message.

    Returns
    -------
    str or None
        The version, ``None`` for a delivered file.

    Raises
    ------
    CommandExit
        Exit 65 when the file's mark is not the dataset's: an injected copy in a dataset not marked
        with its version, or a delivered file in a marked one.
    """
    version = injection_mark.read([path])
    with job.connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT injected FROM datasets WHERE name = %s", (job.dataset,))
        marked = cur.fetchone()[0]
    if version != marked:
        file_is = "a delivered file" if version is None else f"an injected copy of catalogue version {version}"
        dataset_is = "not marked injected" if marked is None else f"marked injected, catalogue version {marked}"
        raise CommandExit(int(ExitCode.INPUT_REJECTED), f"{source} is {file_is} and dataset {job.dataset} is {dataset_is}:"
                                                   " a dataset holds only the files its mark says")
    return version


def _check_expid(job: JobContext, stem: str) -> int:
    """The scope's ``expid``, checked to be the id ``exposure_ids`` holds for the stem's exposure name.

    Parameters
    ----------
    job : JobContext
        The intake job: its scope's ``expid`` and ``dataset``, its connection for the read.
    stem : str
        The file's stem; its name is :func:`~rapidpipe.foundation.loop.stem_ids`'.

    Returns
    -------
    int
        The scope's ``expid``.

    Raises
    ------
    CommandExit
        Exit 65 when the table holds another id for the name, or none (a
        hand-typed scope, or a name the loop never resolved), naming the
        name and both ids; the one way two exposures could still meet
        under one id.
    """
    ids = stem_ids(stem)
    if ids is None:
        raise ValueError(f"{stem!r} is not a stem any reader names")
    name, expid = ids["name"], int(job.scope["expid"])
    with job.connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT expid FROM exposure_ids WHERE dataset = %s AND name = %s", (job.dataset, name))
        row = cur.fetchone()
    held = None if row is None else int(row[0])
    if held != expid:
        reason = (f"which is {held}" if held is not None
                  else "which has none: the loop resolves it before it submits, and a hand run gets it"
                       " from 'rapidpipe exposure id'")
        raise CommandExit(int(ExitCode.INPUT_REJECTED),
                          f"{stem}: the scope's expid {expid} is not the id of exposure {name!r} in dataset"
                          f" {job.dataset}, {reason}")
    return expid


def _check_epsf(stem: str, primary, psf: Path) -> None:
    """The file's own CRDS ePSF reference must be the one its science PSF names (``EPSFREF``).

    The ``psf`` stage writes the name; a PSF file without it (an import
    whose source never named one) is accepted.
    """
    named = fits.getheader(psf, 0).get("EPSFREF")
    own = primary.get("HIERARCH meta ref_file epsf")
    if named is not None and own is not None and PurePosixPath(str(own)).name != named:
        raise ValueError(f"{stem}: the file names the ePSF reference {own}; its science PSF is "
                         f"from {named}")


def _shift_crpix(path: Path, shift: list[float]) -> None:
    """Add ``shift`` to ``CRPIX1`` and ``CRPIX2`` of every HDU of the FITS file that has them."""
    with fits.open(path, mode="update") as hdul:
        for hdu in hdul:
            for axis, delta in enumerate(shift, start=1):
                if f"CRPIX{axis}" in hdu.header:
                    hdu.header[f"CRPIX{axis}"] += delta


def _write_pamref(path: Path, name: str) -> None:
    """Write the pixel area map's CRDS name as the FITS file's primary ``PAMREF`` keyword."""
    with fits.open(path, mode="update") as hdul:
        hdul[0].header["PAMREF"] = (name, "CRDS area reference (pixel area map)")


def _gaia_metrics(job: JobContext, image, wcs, header) -> dict | None:
    """The Gaia offset metrics, when the job names a ``catalogs`` input; else ``None``.

    The catalog is the dataset's Gaia mirror (rapid_docs
    ``decision-gaia-mirror``); the frame's cone of it, the footprint's
    centre and half-diagonal, is read through
    :class:`rapidpipe.science.catalogs.readers.GaiaReader`. Under
    ``[intake] gaia_proper_motion`` the cone is widened by the largest
    proper motion over the epoch offset and each star is carried from the
    mirror's ``ref_epoch`` to the frame's mid-exposure by its proper motion
    (the packet stage's propagation). A cone the mirror cannot serve fails
    the job.
    """
    named = [i for i in job.inputs if i["kind"] == "input" and i["product"] == "catalogs"]
    if not named:
        return None
    key = named[0]["key"]
    with job.connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT location FROM catalogs WHERE job = %s AND dataset = %s AND name = %s"
                    " AND version = %s", (named[0]["source_job"], key["dataset"], key["name"],
                                          key["version"]))
        row = cur.fetchone()
    if row is None:
        raise ValueError(f"no catalogs row for {key} in job {named[0]['source_job']}")
    reader = gaia_reader(row[0])
    ny, nx = np.asarray(image).shape
    corners = wcs.all_pix2world([[0.5, 0.5], [nx + 0.5, 0.5], [nx + 0.5, ny + 0.5], [0.5, ny + 0.5]], 1)
    ra0, dec0, radius = cone_of_corners(tuple(float(v) for v in np.asarray(corners).ravel()))
    propagate = bool(job.settings["intake"]["gaia_proper_motion"])
    dt = 0.0
    if propagate:
        mjd = float(header["MJD-AVG"])                 # the exposure's mid-time
        ref_epoch = reader.ref_epoch if reader.ref_epoch is not None else GAIA_DEFAULT_REF_EPOCH
        dt = epoch_offset_years(mjd, ref_epoch)
        radius += GAIA_PM_MAX_ARCSEC_PER_YEAR * abs(dt)
    gaia = reader(ra0, dec0, radius)
    if gaia is None:
        raise ValueError(f"Gaia mirror {reader.root} cannot serve the frame's cone at {ra0:.5f} {dec0:.5f}")
    ra, dec = gaia["ra"], gaia["dec"]
    if propagate:
        ra, dec = propagate_positions(ra, dec, gaia["pmra"], gaia["pmdec"], dt)
    return gaia_offset(np.asarray(image, float), wcs, ra, dec)


def _science_psf(job: JobContext, fid: int, sca: int) -> Path:
    """The science PSF file of the ``psfs`` set the job names as an input."""
    psf_jobs = [i["source_job"] for i in job.inputs if i["kind"] == "input" and i["product"] == "psfs"]
    if not psf_jobs:
        raise ValueError("an intake job names its science-image PSF as a psfs input")
    with job.connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT filename FROM psfs WHERE job = ANY(%s) AND fid = %s AND sca = %s"
                    " AND kind = 'science'", (psf_jobs, fid, sca))
        row = cur.fetchone()
    if row is None:
        raise ValueError(f"no science psfs row for fid {fid} sca {sca} in jobs {psf_jobs}")
    return get(row[0])


def _l2file(job: JobContext, header, key: dict, fits_name: str, limmag: float) -> dict:
    digest = hashlib.md5()  # the checksum column: the MD5 of the gzipped file
    with (job.path / fits_name).open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    naxis1, naxis2 = header["NAXIS1"], header["NAXIS2"]
    centre, corners = image_centre_and_corners(WCS(header), naxis1, naxis2)
    footprint = {"ra0": centre["ra"], "dec0": centre["dec"]}
    for n, (ra, dec) in enumerate(corners, start=1):
        footprint[f"ra{n}"], footprint[f"dec{n}"] = ra, dec
    field = tessellation_field(footprint["ra0"], footprint["dec0"])
    hp6, hp9 = healpix_indexes(footprint["ra0"], footprint["dec0"])
    wcs_columns = {"crval1": header["CRVAL1"], "crval2": header["CRVAL2"],
                   "crpix1": header["CRPIX1"], "crpix2": header["CRPIX2"],
                   "cd11": header["CD1_1"], "cd12": header["CD1_2"],
                   "cd21": header["CD2_1"], "cd22": header["CD2_2"]}
    return {
        **key, "field": field, "hp6": hp6, "hp9": hp9,
        "dateobs": datetime.fromisoformat(header["DATE-OBS"]), "mjdobs": float(header["MJD-OBS"]),
        "exptime": float(header["EXPTIME"]), "mjdmid": float(header["MJD-AVG"]),
        "infobits": 0, "filename": job.prefix + fits_name,
        "checksum": digest.hexdigest(), "status": STATUS_GOOD, **wcs_columns,
        "ra": header["TARGRA"], "dec": header["TARGDEC"], "zptmag": header["ZPTMAG"], "limmag": limmag,
        "overlapfields": overlapping_fields(*wcs_columns.values(), naxis1, naxis2, field=field),
        **footprint,
    }
