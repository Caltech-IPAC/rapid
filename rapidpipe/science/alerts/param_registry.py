# ported-from: alerts/param_registry.py @ 883e3876
"""The alert schema's parameter registry, ported from `dev`.

Source: `origin/dev`'s ``alerts/param_registry.py`` (Emily Everetts, 07/2026),
schema 00.07, edited in the rebuild since (schema 00.12); the
three reliability params (``reliability``, ``reliabilityThreshold``,
``reliabilityVersion``) are `dev`'s since rb-port, their sources the
rebuild's (``[packet]`` for `dev`'s ``[ALERTS]``, ``[difference.rubrat]``
for ``[RUBRAT]``). The `.avsc` files it describes are written from this
registry by ``python -m rapidpipe.science.alerts.gen_schema`` (`dev`'s
``gen_schema.py``) into this package's ``schema/<major>/<minor>/``;
:func:`rapidpipe.science.alerts.assemble.load_schema` refuses a set that
differs from the registry.

`dev`'s original header follows, as `dev` wrote it. In the rebuild, its
``produce.py`` is :mod:`rapidpipe.science.alerts.assemble` (the registry
check, ``_validate_registry``, runs when it is imported) and its
``providers.py`` records are :mod:`rapidpipe.science.alerts.records`.

File:     param_registry.py
Author:   Emily Everetts
Date:     07/2026

Generates RAPID alert schema (current version: VERSION below).
Every schema record and parameter is declared here once, with:

  - avro type + doc     -> gen_schema.py writes the .avsc files from these
  - status + source     -> the IMPLEMENTED/STUB inventory; enforced by
                           produce.py.
  - attr / getter       -> how produce.py reads the value from the normalized
                           record (providers.Source, Object,...). Default attr
                           is the parameter name, while getter must be set for
                           computed values. Checked against the record classes
                           when produce.py is imported.

Avro types are given version-independently; a leading "@" marks a reference
to another record in this schema ("@diaSource" -> "rapid.v01_01.diaSource").
Nullable union types automatically get "default": null in the .avsc.

To change the schema: edit this file, re-run gen_schema.py, and bump VERSION
if the change is not backward compatible. Do NOT edit the .avsc files by hand.

NOTE: declaration order matters -- if order changes, regenerate the .avsc files

Usage:
    python -m rapidpipe.science.alerts.param_registry [--summary]

Gives a summary of fields and statuses in this file.
"""

import operator
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, TypeAlias

from rapidpipe.products.filters import RAPID_TO_ROMAN_FILTER_NAMES

VERSION = "00.12"

# Keep for type checking and function hints
AvroType: TypeAlias = str | list["AvroType"] | dict[str, Any]

ROMAN_FILTERS = ["F062", "F087", "F106", "F129", "F146", "F158", "F184", "F213"]


class Status(Enum):
    """Implementation status of a param, enforced by assemble.py.

    IMPLEMENTED
        Value is read from the normalized record; an error or a None in a
        non-nullable param raises instead of serializing null.
    STUB
        Always serialized as null, even if attr/getter is staged.
    NOT_USED
        Excluded from the .avsc schema and from built records entirely.
    """
    IMPLEMENTED = "implemented"
    STUB = "stub"
    NOT_USED = "not used"


@dataclass(frozen=True)
class Param:
    """Declaration of one alert-schema param (one Avro field).

    Attributes
    ----------
    name : str
        Param name as it appears in the .avsc schema and on the wire.
    avro : str or list or dict
        Version-independent Avro type, or an array dict. A leading "@"
        marks a reference to another record in this schema.
    doc : str
        Description string written into the .avsc schema.
    status : Status
        Implementation status (enum)
    source : str, optional
        Description of where the data comes from (not written to schema).
    attr : str, optional
        Attribute read from the normalized record in records.py.
        Default: `name`.
    getter : callable, optional
        Getter for computed values, overrides `attr`.
    """
    name: str
    avro: AvroType
    doc: str
    status: Status
    source: str | None = None
    attr: str | None = None
    getter: Callable[[Any], Any] | None = None


@dataclass(frozen=True)
class Record:
    """One record of the alert packet: a named group of params.

    Attributes
    ----------
    name : str
        Record name in the schema namespace (e.g. "diaSource").
    doc : str
        The description written into the record's .avsc schema.
    params : tuple of Param
        The record's params, in wire order.
    """
    name: str
    doc: str
    params: tuple[Param, ...]


def is_nullable(avro_type: AvroType) -> bool:
    """Report whether an Avro type spec is nullable.

    Parameters
    ----------
    avro_type : str or list or dict
        Version-independent Avro type spec from a :class:`Param`.

    Returns
    -------
    bool
        True if the type is a union whose first member is "null" (such
        params get ``"default": null`` in the .avsc schema).
    """
    return isinstance(avro_type, list) and bool(avro_type) and avro_type[0] == "null"


IMPLEMENTED = Status.IMPLEMENTED
STUB = Status.STUB
NOT_USED = Status.NOT_USED

# PhotUtils PSFPhotometry bitwise fit-condition flags (sources.flags,
# psfFitFlags), as defined in photutils/psf/flags.py for photutils 3.1
# (requirements.txt allows any 3.x, so revisit these on upgrades):
# 2 fitted position outside image bounds, 4 non-positive flux, 8 possible
# non-convergence, 16 missing parameter covariance, 32 position near a
# positional bound, 512 non-finite fitted position, 1024 non-finite fitted
# flux; and 1 partial fit region, 64 no overlap with data, 128 fully masked,
# 256 too few pixels, 2048 non-finite local background, 4096 fitted position
# outside the fit_shape box (new in photutils 3.1.0).
#
# RAPID's own bit, 1 << 14, the bright-reference-source footprint, rides in
# psfFitFlags too; it is informational (rapidpipe.products.diffimage), so a
# source with only that bit set is alerted and a broker filters on the bit.
#
# A packet's triggers are xsources cut on SExtractor's FLAGS ([associate]
# xsource_flags = 0), not on these PSF-fit flags, so a detection whose fit
# failed is alerted (161 of 1,620 schema 00.08 alerts had a failed-flux bit
# set). The 2026-09-16 note that none was set described dev's sources-table cut.


# ---------------------------------------------------------------------------
# diaSource -- built from records.Source
# ---------------------------------------------------------------------------

def midpoint_mjd(mjdobs: float, exptime: float | None, mjdmid: float | None = None) -> float:
    """The exposure's mid-time: the stored ``mjdmid`` (``l2files.mjdmid``, ``forced.mjdmid``)
    when there is one; else ``mjdobs`` (MJD-OBS, the start) plus half ``exptime``, in days, the
    start alone when the exposure time is unknown. The one definition of ``midpointMjd``, which
    the packet stage and the check scripts share (rapid_docs decision-exposure-midpoint); the
    sum is what a row stored before the columns reads as."""
    if mjdmid is not None:
        return float(mjdmid)
    return float(mjdobs) + (float(exptime) if exptime is not None else 0.0) / 2.0 / 86400.0


#: The low bits of a ``diaSourceId`` hold the xsource's ``xsid``, the bits above them its source
#: set's job: 24 bits for 2,094 times the largest set on SMDC (8,012 xsources, 2026-12-01), 39 for
#: 3.4 million times its largest job id then (161,137), the sign bit clear.
DIA_SOURCE_XSID_BITS = 24
DIA_SOURCE_JOB_BITS = 63 - DIA_SOURCE_XSID_BITS


def dia_source_id(job: int, xsid: int) -> int:
    """The ``diaSourceId`` of the xsource ``(job, xsid)``: ``job << 24 | xsid``.

    The database keys an xsource by its source set's job and its ``xsid``,
    numbered from 1 within the set, so ``xsid`` alone repeats between sets;
    the packed pair does not, and stays a positive Avro ``long``. A job or
    ``xsid`` outside its width (or negative) is refused, never wrapped into
    another pair's id. :func:`dia_source_pair` is the inverse.
    """
    job, xsid = operator.index(job), operator.index(xsid)
    if not 0 <= job < 1 << DIA_SOURCE_JOB_BITS:
        raise ValueError(f"diaSourceId: job {job} outside 0 to 2^{DIA_SOURCE_JOB_BITS} - 1")
    if not 0 <= xsid < 1 << DIA_SOURCE_XSID_BITS:
        raise ValueError(f"diaSourceId: xsid {xsid} outside 0 to 2^{DIA_SOURCE_XSID_BITS} - 1")
    return job << DIA_SOURCE_XSID_BITS | xsid


def dia_source_pair(dia_source_id: int) -> tuple[int, int]:
    """The ``(job, xsid)`` a ``diaSourceId`` packs: ``(id >> 24, id & (2^24 - 1))``."""
    return (dia_source_id >> DIA_SOURCE_XSID_BITS,
            dia_source_id & ((1 << DIA_SOURCE_XSID_BITS) - 1))


#: The field's description, decoding included, for the alert's and every diaSource's id.

def _midpoint(record) -> float:
    return midpoint_mjd(record.mjdobs, getattr(record, "exptime", None), getattr(record, "mjdmid", None))


DIA_SOURCE_PARAMS = (
    # --- Identifiers & associations -------------------------------------
    Param("diaSourceId",   "long",             "Unique identifier for this source detection",
                    IMPLEMENTED, "xsources (job, xsid), packed by dia_source_id()",
                    getter=lambda d: dia_source_id(d.source_job, d.sid)),
    Param("expId",         "long",             "RAPID pipeline exposure identifier",
                    IMPLEMENTED, "sources.expid",  attr="expid"),
    Param("detector",      "int",              "Detector (SCA) number",
                    IMPLEMENTED, "sources.sca",    attr="sca"),
    # Out of 00.10 until the schema's later restructures settle where it belongs (Emily, 2026-12-09).
    # If it returns: per detection, not once per alert, since an object's detections may come
    # from more than one dataset once association spans them, and expId, pid and diaSourceId
    # are unique only within their own.
    # Param("dataset",       "string",           "RAPID dataset of this detection",
    #                 IMPLEMENTED, "xsources.dataset"),
    # diaObjectId (00.09): every one equals the alert's diaObject.diaObjectId (Emily, 2026-12-08).
    # Param("ssObjectId",    ["null", "long"],   "Associated solar system object identifier",
    #                 NOT_USED, "superseded by top-level ssMatches array (MPC designations are strings)"),

    # --- Time ------------------------------------------------------------
    #TODO - make sure final Roman decision is UTC, propagate to other times
    Param("midpointMjd", "double",          "Mid-observation time of the exposure (UTC scale) [MJD]",
                    IMPLEMENTED, "l2files.mjdmid (MJD-AVG); a row without one: mjdobs + exptime / 2",
                    getter=_midpoint),
    Param("timeProcessedMjd",  ["null", "double"],  "Time alert was processed (UTC scale) [MJD]",
                    IMPLEMENTED, "set at assembly time", attr="time_proc"),
    Param("exposureTime",  ["null", "float"],  "Exposure time [s]",
                    IMPLEMENTED, "exposures.exptime", attr="exptime"),
    # Param("timeWithdrawnMjd",  ["null", "double"],  "Time alert was withdrawn (UTC scale) [MJD]",
    #                 NOT_USED, "alert-withdrawal mechanism (not designed)"),

    # --- Position (sky & pixel) -------------------------------------------
    Param("ra",            "double",           "Right ascension; ICRS [deg]",
                    IMPLEMENTED, "xsources.ra (ALPHAWIN_J2000)"),
    Param("dec",           "double",           "Declination; ICRS [deg]",
                    IMPLEMENTED, "xsources.dec (DELTAWIN_J2000)"),
    # TODO (todo item 7): the PSF fit's position (xfit, yfit of xsources.parquet; not in the database) once the fits are bounded
    Param("x",             "float",            "x-pixel position on detector [pixels]",
                    IMPLEMENTED, "xsources.x (XWIN_IMAGE) less 1",   attr="x"),
    Param("y",             "float",            "y-pixel position on detector [pixels]",
                    IMPLEMENTED, "xsources.y (YWIN_IMAGE) less 1",   attr="y"),
    # SExtractor's windowed position uncertainties on the difference image, converted by the
    # packet stage (rapid_docs decision-position-uncertainties); null for a detection stored
    # before xsources kept them
    Param("xErr",          ["null", "float"],  "1-sigma uncertainty in x [pixels]",
                    IMPLEMENTED, "sqrt(xsources.errx2win)", attr="xerr"),
    Param("yErr",          ["null", "float"],  "1-sigma uncertainty in y [pixels]",
                    IMPLEMENTED, "sqrt(xsources.erry2win)", attr="yerr"),
    Param("raErr",         ["null", "float"],  "1-sigma angular uncertainty in right ascension [deg]",
                    # "(dRA*cos(Dec)); null if not stored [deg]",
                    IMPLEMENTED, "xsources.errawinworld, errbwinworld, errthetawinworld",
                    attr="raerr"),
    Param("decErr",        ["null", "float"],  "1-sigma angular uncertainty in dec [deg]",
                    IMPLEMENTED, "xsources.errawinworld, errbwinworld, errthetawinworld",
                    attr="decerr"),

    # --- Photometry --------------------------------------------------------
    # Roman's spelling from 00.10 (Emily, 2026-12-08); the filters table and the packet index keep RAPID's
    Param("band",          "string",           "Filter band name", # (F062, F087, F106, F129, F146, F158, F184, F213)
                    IMPLEMENTED, "filters.filter, in Roman's spelling (W146 -> F146)",
                    getter=lambda d: RAPID_TO_ROMAN_FILTER_NAMES.get(d.band, d.band)),
    # A negative source is measured on the negated difference image and
    # stored positive; psfFlux, apFlux and snr carry it negative, as the
    # forced psfFlux is. The records keep the stored sign (the object
    # statistics sign it themselves, lightcurve.signed_flux).
    Param("psfFlux",       ["null", "float"],  "Flux from PSF-fit on difference image [nJy]",
                    IMPLEMENTED, "sources.fluxfit, in nJy by zeroPoint and pixelAreaFactor",
                    getter=lambda d: d.fluxfit if d.isdiffpos or d.fluxfit is None else -d.fluxfit),
    Param("psfFluxErr",    ["null", "float"],  "Uncertainty in psfFlux [nJy]",
                    IMPLEMENTED, "sources.fluxerr, calibrated as psfFlux", attr="fluxerr"),
    Param("snr",           ["null", "float"],  "Signal-to-noise ratio (psfFlux / psfFluxErr), signed as psfFlux",
                    IMPLEMENTED, "computed: fluxfit / fluxerr",
                    getter=lambda d: d.snr if d.isdiffpos or d.snr is None else -d.snr),
    Param("isNegative",    "boolean",          "Source is from negative subtraction (ref-sci)",
                    IMPLEMENTED, "sources.isdiffpos (inverted; renamed per schema spreadsheet)",
                    getter=lambda d: not d.isdiffpos),
    # The trigger's forced photometry (rapid_docs decision-trigger-forced-photometry): measured by
    # the packet stage (packet.measure_triggers) at (x, y) on the trigger's own images, each
    # aperture of [packet] aperture_diameter_px times its PSF's aperture correction, and stored
    # nowhere, so null on every prvDiaSources entry; the reference's are null when the run
    # subtracts no background from it. apFlux is measured on the positive difference image, so it
    # is signed already: no getter.
    # TODO (rapid_docs open question): store it, so the history carries it.
    # TODO (todo item 7): at the PSF fit's (xfit, yfit) once the difference fits are bounded.
    Param("apFlux",        ["null", "float"],  "Forced aperture flux on difference image, aperture-corrected [nJy]",
                    IMPLEMENTED, "forced.apphot, calibrated as psfFlux", attr="apflux"),
    Param("apFluxErr",     ["null", "float"],  "Uncertainty in apFlux [nJy]",
                    IMPLEMENTED, "forced.apphot, calibrated as psfFlux", attr="apfluxerr"),
    Param("apFlags",       ["null", "long"],   "Bitmask of aperture flags (null=not measured, 0=none): "
                                               "1=aperture off image edge, 2=masked pixel in aperture, 65536=non-finite flux",
                    IMPLEMENTED, "forced.apphot", attr="ap_flags"),
    Param("zeroPoint",     ["null", "float"],  "AB zero point of the image the fluxes were measured on [mag]", # the magnitude of 1 DN/s
                    IMPLEMENTED, "l2files.zptmag of the difference image's L2 file", attr="zptmag"),
    Param("pixelAreaFactor", ["null", "float"], "Pixel area map value at the source position (null=no map)",
                    IMPLEMENTED, "the L2 file's CRDS area reference (l2files.pixel_area_map), interpolated "
                                 "at (x, y)", attr="pixel_area_factor"),
    # --- Forced Photometry ----------------------------------------------------
    # The trigger's, on its science and gain-matched reference images, as apFlux above (the same
    # comment and TODOs): PSF fits by forced.psfphot (position fixed; the science PSF, and the
    # reference PSF the differencers got), apertures by forced.apphot.
    Param("scienceFlux",   ["null", "float"],  "Forced PSF flux on science image [nJy]",
                    IMPLEMENTED, "forced.psfphot, calibrated as psfFlux", attr="science_flux"),
    Param("scienceFluxErr", ["null", "float"], "Uncertainty in scienceFlux [nJy]",
                    IMPLEMENTED, "forced.psfphot, calibrated as psfFlux", attr="science_fluxerr"),
    Param("sciencePsfFitFlags", ["null", "long"], "Bitmask of PSF-fit flags for scienceFlux "
                                                  "(bits as psfFitFlags; 65536=non-finite fit)",
                    IMPLEMENTED, "forced.psfphot", attr="science_psf_flags"),
    Param("refFlux",       ["null", "float"],  "Forced PSF flux on reference image [nJy]",
                    IMPLEMENTED, "forced.psfphot, calibrated as psfFlux", attr="ref_flux"),
    Param("refFluxErr",    ["null", "float"],  "Uncertainty in refFlux [nJy]",
                    IMPLEMENTED, "forced.psfphot, calibrated as psfFlux", attr="ref_fluxerr"),
    Param("refPsfFitFlags", ["null", "long"],  "Bitmask of PSF-fit flags for refFlux "
                                               "(bits as psfFitFlags; 65536=non-finite fit)",
                    IMPLEMENTED, "forced.psfphot", attr="ref_psf_flags"),
    Param("scienceApFlux", ["null", "float"],  "Forced aperture flux on science image, aperture-corrected [nJy]",
                    IMPLEMENTED, "forced.apphot, calibrated as psfFlux", attr="science_apflux"),
    Param("scienceApFluxErr", ["null", "float"], "Uncertainty in scienceApFlux [nJy]",
                    IMPLEMENTED, "forced.apphot, calibrated as psfFlux", attr="science_apfluxerr"),
    Param("scienceApFlags", ["null", "long"],  "Bitmask of aperture flags for scienceApFlux (bits as apFlags)",
                    IMPLEMENTED, "forced.apphot", attr="science_ap_flags"),
    Param("refApFlux",     ["null", "float"],  "Forced aperture flux on reference image, aperture-corrected [nJy]",
                    IMPLEMENTED, "forced.apphot, calibrated as psfFlux", attr="ref_apflux"),
    Param("refApFluxErr",  ["null", "float"],  "Uncertainty in refApFlux [nJy]",
                    IMPLEMENTED, "forced.apphot, calibrated as psfFlux", attr="ref_apfluxerr"),
    Param("refApFlags",    ["null", "long"],   "Bitmask of aperture flags for refApFlux (bits as apFlags)",
                    IMPLEMENTED, "forced.apphot", attr="ref_ap_flags"),
    Param("diffimglimmag", ["null", "float"],  "Estimated 5-sigma limiting magnitude of difference image (stub) [mag]",
                    STUB, "difference-image depth estimate (not computed)"), #TODO: do we need this?

    # --- PSF-fit quality (photutils) ---------------------------------------
    Param("psfQfit",          ["null", "float"],  "PSF-fit quality parameter (stub)",
                    STUB, "not stored: xsources has no qfit column"),
    Param("psfCfit",          ["null", "float"],  "PSF-fit chi parameter",
                    IMPLEMENTED, "sources.cfit", attr="cfit"),
    Param("psfRChi2",        ["null", "float"],  "Reduced chi-square of PSF fit",
                    IMPLEMENTED, "sources.redchi", attr="redchi"),
    Param("psfNdata",       ["null", "int"],    "Number of pixels used in PSF fit", #TODO: used to be npixfit
                    IMPLEMENTED, "sources.npixfit", attr="npixfit"),
    # The three below are DAOStarFinder's detection statistics, not PSF-fit results: the
    # difference stage computes them at the peak of the smoothed difference image within one
    # pixel of the source (rapidpipe.science.difference.xsources.daofind_columns), null for a
    # source that did not pass the database prefilter.
    Param("sharpness",     ["null", "float"],  "DAOFIND sharpness", #: the central pixel's excess over its "
                                            #    "neighbors, over the smoothed peak; high for a cosmic ray, "
                                            #    "low for an extended source",
                    IMPLEMENTED, "xsources.sharpness"),
    Param("roundness1",    ["null", "float"],  "DAOFIND symmetry roundness (0=round)", # from the source's symmetry about its "
                                            #    "center (SROUND); 0 is round",
                    IMPLEMENTED, "xsources.roundness1"),
    Param("roundness2",    ["null", "float"],  "DAOFIND Gaussian-fit roundness (0=round)", # : the difference of the Gaussian fit "
                                            #    "heights along x and y over their mean (GROUND); 0 is round",
                    IMPLEMENTED, "xsources.roundness2"),
    Param("elongation",    ["null", "float"],  "Ratio of the source's windowed A-axis to B-axis (1=round)",
                                            #    "(AWIN_IMAGE / BWIN_IMAGE); 1 is round",
                    IMPLEMENTED, "xsources.awinimage / xsources.bwinimage", attr="elongation"),
    # TODO (Emily, 2026-11-20): peak and psfQfit are stubs; xsources has no such columns.
    Param("peak",          ["null", "float"],  "Peak pixel value in source stamp (stub) [DN]",
                    STUB, "not stored: xsources has no peak column"),
    # Param("psfChi2",       ["null", "float"],  "Chi-square of PSF fit (stub)",
    #                 NOT_USED, "overlaps sources.redchi (reduced chi2) -- decide whether to derive or rename"),
    # Param("psfNdata",      ["null", "int"],    "Number of data points in PSF fit (stub)",
    #                 NOT_USED, "overlaps sources.npixfit -- decide whether to alias or rename"),

    # --- Classification (all stubs) -----------------------------------------
    Param("extendedness",  ["null", "float"],  "Probability of being extended (stub)",
                    STUB, "star/galaxy classification (not run)"),
    Param("reliability",   ["null", "float"],  "Real/bogus score (0=bogus, 1=real, null=unscored)",
                    IMPLEMENTED, "sources.rb (scored in the science pipeline, [EXTRA_CATALOG_COLS] rb_score)",
                    attr="rb"),
    Param("reliabilityThreshold", ["null", "float"], "Score at or above which a classification is real",
                    IMPLEMENTED, "[ALERTS] rb_threshold (must match threshold.json of the [RUBRAT] model)",
                    attr="rb_threshold"),
    Param("reliabilityVersion", ["null", "string"],  "Identifier of the real/bogus model that produced the score",
                    IMPLEMENTED, "[RUBRAT] s3_prefix, last path component", attr="rb_version"),

    # --- Trailed-source fit (all stubs) --------------------------------------
    # Unsure if we will have these in v1
    # Param("trailFlux",     ["null", "float"],  "Trail-fit flux (stub) [nJy]",
    #                 NOT_USED, "trailed-source fitting (not run)"),
    # Param("trailFluxErr",  ["null", "float"],  "Uncertainty in trailFlux (stub) [nJy]",
    #                 NOT_USED, "trailed-source fitting (not run)"),
    # Param("trailLength",   ["null", "float"],  "Trail length (stub) [arcsec]",
    #                 NOT_USED, "trailed-source fitting (not run)"),
    # Param("trailAngle",    ["null", "float"],  "Trail angle (stub) [deg]",
    #                 NOT_USED, "trailed-source fitting (not run)"),

    # --- Dipole fit (all stubs) -----------------------------------------------
    # Unsure if we will have these in v1
    # Param("dipoleMeanFlux", ["null", "float"], "Dipole mean flux (stub) [nJy]",
    #                 NOT_USED, "dipole analysis (not run)"),
    # Param("dipoleFluxErr", ["null", "float"],  "Uncertainty in dipoleMeanFlux (stub) [nJy]",
    #                 NOT_USED, "dipole analysis (not run)"),
    # Param("dipoleLength",  ["null", "float"],  "Dipole separation (stub) [arcsec]",
    #                 NOT_USED, "dipole analysis (not run)"),
    # Param("dipoleAngle",   ["null", "float"],  "Dipole orientation (stub) [deg]",
    #                 NOT_USED, "dipole analysis (not run)"),

    # --- Shape moments ---------------------------------------------------------
    # SExtractor's windowed second moments on the difference image (X2WIN_IMAGE,
    # Y2WIN_IMAGE, XYWIN_IMAGE), as stored (rapid_docs decision-second-moments);
    # null for a detection stored before xsources kept them.
    # TODO: evaluate arcsec^2 on the sky's axes instead of pixel^2 on the detector's.
    Param("ixx",           ["null", "float"],  "Windowed second moment along the detector's x axis [pixel^2]",
                    IMPLEMENTED, "xsources.x2win", attr="ixx"),
    Param("iyy",           ["null", "float"],  "Windowed second moment along the detector's y axis [pixel^2]",
                    IMPLEMENTED, "xsources.y2win", attr="iyy"),
    Param("ixy",           ["null", "float"],  "Windowed cross moment in the detector's x and y [pixel^2]",
                    IMPLEMENTED, "xsources.xywin", attr="ixy"),
    # stubs: SExtractor measures no uncertainty on the moments
    Param("ixxErr",        ["null", "float"],  "Uncertainty in ixx (stub) [pixel^2]",
                    STUB, "not measured"),
    Param("iyyErr",        ["null", "float"],  "Uncertainty in iyy (stub) [pixel^2]",
                    STUB, "not measured"),
    Param("ixyErr",        ["null", "float"],  "Uncertainty in ixy (stub) [pixel^2]",
                    STUB, "not measured"),

    # --- Flags -----------------------------------------------------------------
    Param("psfFitFlags",   ["null", "long"],   "Bitmask of PhotUtils PSFPhotometry fit-condition flags "
                                               "(null=no PSF fit, 0=none): 1 partial fit region, 2 position outside image, "
                                               "4 non-positive flux on the image fitted, 8 possible non-convergence, "
                                               "16 no covariance, 32 position near a bound, 64 no overlap with data, "
                                               "128 fully masked, 256 too few pixels, 512 non-finite position, "
                                               "1024 non-finite flux, 2048 non-finite local background, "
                                               "4096 position outside the fit box, 16384 inside a bright reference "
                                               "source's footprint (RAPID's bit). psfFlux is unreliable with any of "
                                               "4, 8, 16, 1024", # TODO: these follow the PhotUtils version used by the pipeline
                    IMPLEMENTED, "xsources.flagsfit; null with psfFlux when the source was not fitted",
                    attr="flags"),
    # The pixel and flux-failure flags (00.09's pixelFlags_saturated, _bad, _edge, _cr,
    # apFlux_flag, scienceFlux_flag, refFlux_flag) were always-null stubs; 00.10 leaves them
    # out until one is measured, camelCase when added (Emily, 2026-12-08).
    # Param("pixelFlagsSaturated", ["null", "boolean"], "Source has saturated pixels (stub)",
    #                 STUB, "pixel-mask analysis (not run)"),
    # Param("pixelFlagsBad",       ["null", "boolean"], "Source has bad pixels (stub)",
    #                 STUB, "pixel-mask analysis (not run)"),
    # Param("pixelFlagsEdge",      ["null", "boolean"], "Source is near detector edge (stub)",
    #                 STUB, "pixel-mask analysis (not run)"),
    # Param("pixelFlagsCr",        ["null", "boolean"], "Source has cosmic ray pixels (stub)",
    #                 STUB, "pixel-mask analysis (not run)"),
    # centroid_flag and psfFlux_flag (00.09) were fixed functions of psfFitFlags
    # (bits 2|32|512 and 4|8|16|1024); 00.10 sends the mask alone (Emily, 2026-12-08).
    # Param("apFluxFlag",    ["null", "boolean"], "Aperture flux measurement failed (stub)",
    #                 STUB, "may fold into flags bitmask (spreadsheet: 'flags dict?')"),
    # Param("scienceFluxFlag",   ["null", "boolean"], "Science flux measurement failed (stub)",
    #                 STUB, "may fold into flags bitmask (spreadsheet: 'flags dict?')"),
    # Param("refFluxFlag",   ["null", "boolean"], "Reference flux measurement failed (stub)",
    #                 STUB, "may fold into flags bitmask (spreadsheet: 'flags dict?')"),
    # The match ellipse widened along the motion by the orbit's uncertainty, a source of either sign
    # (00.11, Emily, 2026-12-17; rapid_docs decision-ss-match-uncertainty). Was a 0.5 arcsec circle.
    Param("isSSCandidate", ["null", "boolean"], "Known solar system object predicted within its match ellipse (null=not run)",
                    IMPLEMENTED, "computed: crossmatch.ss_candidate, the first ssMatch's normSep at most 1",
                    attr="is_ss_candidate"),

    # --- The reference this detection was made against (moved from diaObject, which is
    # filter-independent while a reference is per field and filter, 2026-11-16) ---
    # Among the exposures coadded into the reference image this detection
    # was made against, those whose footprint holds this position; null if
    # none does.
    Param("firstRefMjd",   ["null", "double"],  "Midpoint MJD of the earliest reference-image exposure covering this "
                                                "position (UTC scale) [MJD]",
                    IMPLEMENTED, "the packet stage: refimimages of the reference the difference job named, "
                                 "joined to l2files (midpoint_mjd of mjdobs, exptime, mjdmid; corners)",
                    attr="first_ref_mjd"),
    Param("lastRefMjd",    ["null", "double"],  "Midpoint MJD of the latest reference-image exposure covering this "
                                                "position (UTC scale) [MJD]",
                    IMPLEMENTED, "the packet stage: refimimages of the reference the difference job named, "
                                 "joined to l2files (midpoint_mjd of mjdobs, exptime, mjdmid; corners)",
                    attr="last_ref_mjd"),
    # A date comparison, not a measurement: true if the object was first
    # detected at or before lastRefMjd, so its light may be in the template.
    Param("refMayContainObject", ["null", "boolean"], "Object's light may be in the reference image based on detection dates (stub)",
                    STUB, "left unfilled until the team agrees it would be read correctly (2026-11-24); "
                          "would be computed at assembly from the object's detections and lastRefMjd"),

    # --- Roman-specific identifiers & tiling ------------------------------------
    Param("field",         "int",              "Roman field identifier",
                    IMPLEMENTED, "sources.field"),
    Param("hp6",           "int",              "HEALPix index at nside=64 (order 6)",
                    IMPLEMENTED, "sources.hp6"),
    Param("hp9",           "int",              "HEALPix index at nside=512 (order 9)",
                    IMPLEMENTED, "sources.hp9"),
    Param("diffImageId",   "long",             "Processing ID for difference image",
                    IMPLEMENTED, "sources.pid (pid in 00.09)", attr="pid"),

    # Roman observation ID hierarchy (meta.observation in the L2 ASDF files):
    # program > plan > pass > segment > observation > visit > exposure.
    # Registered at L2 ingest into the Exposures table since 2026-10-15
    # (migration 20261015); null for exposures ingested before that, and for
    # simulations the program is a negative number keyed in the Surveys table.
    # The concatenated observation hierarchy including the exposure counter.
    Param("observationId",  ["null", "string"], "Roman observation ID; unique per Roman exposure",
                    IMPLEMENTED, "exposures.observation_id", attr="observation_id"),
    Param("program",       ["null", "int"],    "Roman program number (negative for simulations)",
                    IMPLEMENTED, "exposures.program_id", attr="program_id"),
    Param("plan",          ["null", "int"],    "Roman execution plan number",
                    IMPLEMENTED, "exposures.execution_plan", attr="execution_plan"),
    Param("pass",          ["null", "int"],    "Roman pass number",
                    IMPLEMENTED, "exposures.pass", attr="obs_pass"),   # `pass` is a Python keyword
    Param("segment",       ["null", "int"],    "Roman segment number",
                    IMPLEMENTED, "exposures.segment", attr="segment"),
    Param("observation",   ["null", "int"],    "Roman observation number within the segment",
                    IMPLEMENTED, "exposures.observation", attr="observation"),
    # A visit groups several exposures: not a per-image identifier (use expId
    # or observationId for that).
    Param("visit",         ["null", "int"],    "Roman visit number",
                    IMPLEMENTED, "exposures.visit", attr="visit"),
    Param("exposure",      ["null", "int"],    "Roman exposure counter within the visit",
                    IMPLEMENTED, "exposures.exposure", attr="exposure"), #TODO: name something else?
    Param("survey",        ["null", "string"], "Survey title of the program (null=program not associated)",
                    IMPLEMENTED, "surveys.program_title via exposures.program_id", attr="survey"),
    # The L2 file's meta program category, as the surveys table keeps it (CCS, GAS,
    # GI, CAL, COM, ENG, ...); SIM for the simulations' negative programs.
    Param("programCategory", ["null", "string"], "Category of the program, e.g. CCS=core community survey, "
                                                 "COM=commissioning (null=program not associated)",
                    IMPLEMENTED, "surveys.category via exposures.program_id", attr="program_category"),
)


# ---------------------------------------------------------------------------
# diaForcedSource -- built from records.ForcedPhot
# ---------------------------------------------------------------------------

DIA_FORCED_SOURCE_PARAMS = (
    # --- Identifiers & associations ---
    Param("diaForcedSourceId", "long",            "Unique identifier for this forced source measurement",
                        IMPLEMENTED, "forced_phot: 63-bit hash of (rid, aid, position used); "
                                     "a re-run at a new position is a new measurement", attr="forced_id"),
    # diaObjectId (00.09): every one equals the alert's diaObject.diaObjectId (Emily, 2026-12-08).
    Param("expId",             "long",            "RAPID pipeline exposure identifier",
                        IMPLEMENTED, "diffimages.expid of the measured epoch", attr="expid"),
    Param("detector",          "int",             "Detector (SCA) number",
                        IMPLEMENTED, "diffimages.sca of the measured epoch", attr="sca"),
    # Out of 00.10 with diaSource's dataset (Emily, 2026-12-09).
    # Param("dataset",           "string",          "RAPID dataset of the measured image",
    #                     IMPLEMENTED, "the packet job's dataset (the forced table keeps none, "
    #                                  "and the window reads only its job's dataset)"),

    # --- Position ---
    Param("ra",                "double",          "Right ascension of forced measurement position; ICRS [deg]",
                        IMPLEMENTED, "astroobjects.ra0, the object's initial sky position (first detection)"),
    Param("dec",               "double",          "Declination of forced measurement position; ICRS [deg]",
                        IMPLEMENTED, "astroobjects.dec0, the object's initial sky position (first detection)"),

    # --- Photometry ---
    Param("band",              "string",          "Filter band name",
                        IMPLEMENTED, "filters.filter of the measured epoch, in Roman's spelling (W146 -> F146)",
                        getter=lambda d: RAPID_TO_ROMAN_FILTER_NAMES.get(d.band, d.band)),
    Param("psfFlux",           ["null", "float"], "Forced PSF flux on difference image [nJy]",
                        IMPLEMENTED, "forced_phot.psfphot on the difference image, in nJy by zeroPoint and "
                                     "pixelAreaFactor", attr="flux"),
    Param("psfFluxErr",        ["null", "float"], "Uncertainty in psfFlux [nJy]",
                        IMPLEMENTED, "forced_phot.psfphot, calibrated as psfFlux", attr="fluxerr"),
    Param("scienceFlux",       ["null", "float"], "Forced PSF flux on science image [nJy]",
                        IMPLEMENTED, "forced_phot.psfphot on the background-subtracted science image, "
                                     "calibrated as psfFlux", attr="science_flux"),
    Param("scienceFluxErr",    ["null", "float"], "Uncertainty in scienceFlux [nJy]",
                        IMPLEMENTED, "forced_phot.psfphot, calibrated as psfFlux",
                        attr="science_fluxerr"),
    Param("zeroPoint",         ["null", "float"], "AB zero point of the image the fluxes were measured on [mag]",
                        IMPLEMENTED, "l2files.zptmag of the measured image's L2 file", attr="zptmag"),
    Param("pixelAreaFactor",   ["null", "float"], "Pixel area map value at the measured position (null=no map)",
                        IMPLEMENTED, "the L2 file's CRDS area reference (l2files.pixel_area_map), interpolated "
                                     "at the forced position", attr="pixel_area_factor"),
    # The two fits' masks ORed in packet._measure_image; keeping them apart (Rubin's
    # psfFlux_flag and scienceFlux_flag) would change the forced table.
    Param("psfFitFlags",       "long",            "Bitmask of PhotUtils PSFPhotometry fit-condition flags, "
                                                  "the difference and science fits combined (bits as diaSource.psfFitFlags; 65536=non-finite fit)",
                        IMPLEMENTED, "forced.flags (forced_phot.FLAG_NONFINITE is 1 << 16)", attr="flags"),
    # TODO (2026-09-29): decide where the forced-position reference flux lives.
    # Not here for now. It is one number per object per band (per reference
    # version), so the natural home is the diaObject record; the case for
    # repeating it in every diaForcedSource is that consumers of forced
    # photometry want difference, science and reference flux side by side
    # (Rubin instead carries templateFlux on DiaSource, measured at the
    # DiaObject position). Either way it must be measured at the frozen
    # forced-photometry position, not the detection position.

    # --- Time ---
    Param("midpointMjd",    "double",          "Mid-observation time of the measured exposure (UTC scale) [MJD]",
                        IMPLEMENTED, "forced.mjdmid, the measured image's l2files.mjdmid; a row without "
                        "one: mjdobs + exptime / 2", getter=_midpoint),
    Param("timeProcessedMjd", "double",        "Time measurement was processed (UTC scale) [MJD]",
                        IMPLEMENTED, "time the chip's forced-photometry run started", attr="time_proc"),
    # Param("timeWithdrawnMjd", ["null", "double"], "Time measurement was withdrawn (UTC scale) [MJD]",
    #                     NOT_USED, "alert-withdrawal mechanism (not designed)"),
)


# ---------------------------------------------------------------------------
# diaObject -- built from records.ObjectRecord
# ---------------------------------------------------------------------------

def _flux_stat(band: str, field: str):
    """A getter reading one statistic of one filter from ``ObjectRecord.flux_stats``."""
    def get(obj):
        stats = obj.flux_stats.get(band)
        return None if stats is None else getattr(stats, field)
    return get


def _per_filter_flux_params():
    """Build the 8 filters x 8 statistics block of diaObject params.

    Returns
    -------
    tuple of Param
        One param per (Roman filter, flux statistic) pair, read from the
        statistics the packet stage computes over the object's detections up
        to the trigger (``lightcurve.flux_statistics``); null for a filter
        the object has no detection in. The fluxes are the detections'
        diaSource.psfFlux, in nJy, each calibrated by its own image.
    """
    src = ("computed at assembly over the object's detections up to the trigger "
           "(rapidpipe.science.statistics.lightcurve.flux_statistics), from their psfFlux in nJy")
    params = []
    for b in ROMAN_FILTERS:
        params += [
            Param(f"{b}PsfFluxMean",  ["null", "float"], f"Mean PSF flux in {b} [nJy]",
                        IMPLEMENTED, src, getter=_flux_stat(b, "mean")),
            Param(f"{b}PsfFluxMeanErr", ["null", "float"], f"Uncertainty in {b}PsfFluxMean [nJy]",
                        IMPLEMENTED, src, getter=_flux_stat(b, "mean_err")),
            Param(f"{b}PsfFluxSigma", ["null", "float"], f"Std dev of PSF flux in {b} [nJy]",
                        IMPLEMENTED, src, getter=_flux_stat(b, "sigma")),
            Param(f"{b}PsfFluxNdata", ["null", "int"],   f"Number of {b} measurements",
                        IMPLEMENTED, src, getter=_flux_stat(b, "n")),
            Param(f"{b}PsfFluxMin",   ["null", "float"], f"Minimum PSF flux in {b} [nJy]",
                        IMPLEMENTED, src, getter=_flux_stat(b, "min")),
            Param(f"{b}PsfFluxMax",   ["null", "float"], f"Maximum PSF flux in {b} [nJy]",
                        IMPLEMENTED, src, getter=_flux_stat(b, "max")),
            Param(f"{b}PsfFluxMaxSlope", ["null", "float"], f"Maximum slope of PSF flux between any two {b} epochs [nJy/day]",
                        IMPLEMENTED, src, getter=_flux_stat(b, "max_slope")),
            Param(f"{b}PsfFluxErrMean", ["null", "float"], f"Mean of PSF flux errors in {b} [nJy]",
                        IMPLEMENTED, src, getter=_flux_stat(b, "err_mean")),
            # Maybe add Von Neumann ratio: https://metricgate.com/docs/von-neumann-ratio-trend-test/
        ]
    return tuple(params)


DIA_OBJECT_PARAMS = (
    # --- Identifier & position -------------------------------------------
    Param("diaObjectId",   "long",             "Unique identifier for this object",
                        IMPLEMENTED, "astroobjects_<field>.aid",  attr="aid"),
    Param("ra0",            "double",           "Right ascension of the object's first associated detection; ICRS [deg]",
                        IMPLEMENTED, "astroobjects_<field>.ra0",  attr="ra0"),
    Param("dec0",           "double",           "Declination of the object's first associated detection; ICRS [deg]",
                        IMPLEMENTED, "astroobjects_<field>.dec0", attr="dec0"),
    # ra and dec were meanRa and meanDec in 00.09; renamed to Rubin's diaObject names (Emily, 2026-12-08)
    # ra, dec, raSigma and decSigma are non-null in 00.10: the trigger is always one of the sums'
    # members (a standard deviation over one detection is 0) (Emily, 2026-12-08)
    Param("ra",                "double",           "Mean right ascension of object centroid; ICRS [deg]",
                        IMPLEMENTED, "the object's position sums over its members (the same as raSigma's)",
                        attr="meanra"),
    Param("dec",               "double",           "Mean declination of object centroid; ICRS [deg]",
                        IMPLEMENTED, "the object's position sums over its members (the same as decSigma's)",
                        attr="meandec"),
    Param("raSigma",         "float",            "Standard deviation of associated right ascensions, times cos(dec) [deg]",
                        IMPLEMENTED, "the object's position sums (statistics.sums.Sums.statistics)", attr="stdevra"),
    Param("decSigma",        "float",            "Standard deviation of associated declinations [deg]",
                        IMPLEMENTED, "the object's position sums (statistics.sums.Sums.statistics)", attr="stdevdec"),

    # --- Source history ----------------------------------------------------
    Param("nDiaSources",   "int",              "Number of associated DIASources, up to and including the trigger",
                        IMPLEMENTED, "astroobjectsmeta_<field>.nsources, else merges_<field> count", attr="nsources"),
    # nCoverage was nDiaCoverage in 00.09 (Emily, 2026-12-08)
    Param("nCoverage",     ["null", "int"],    "Number of L2 images whose footprint holds the object position, "
                                               "up to and including the trigger's",
                        IMPLEMENTED, "the packet stage's count over the dataset's official l2files up to the "
                                     "trigger's mjdobs, the span nDiaSources counts", attr="ncoverage"),
    # first/lastDiaSourceMjd span every detection nDiaSources counts, not only
    # prvDiaSources, which [packet] prv_window_days cuts.
    Param("firstDiaSourceMjd", "double",           "MJD of earliest associated diaSource (UTC scale) [MJD]",
                        IMPLEMENTED, "computed from source history, each detection's midpointMjd",
                        attr="first_mjd"),
    Param("lastDiaSourceMjd",  ["null", "double"], "MJD of latest associated diaSource (UTC scale) [MJD]",
                        IMPLEMENTED, "computed from source history, each detection's midpointMjd",
                        attr="last_mjd"),
    # Out of 00.10 until reprocessing is designed: Rubin's validityStart is a processing time, ours
    # was the trigger's midpoint, equal to diaSource.midpointMjd (Emily, 2026-12-08)
    # Param("validityStartMjd",  "double",    "Start of validity interval for this object summary (UTC scale) [MJD]",
    #                     IMPLEMENTED, "the triggering diaSource's midpointMjd", attr="validity_mjd"),

    # --- Photometric redshift (stubs, 2026-11-16) -------------------------------
    Param("photoZ",        ["null", "float"],  "Photometric redshift of the object or its host (stub)",
                        STUB, "not yet computed; a host's catalog redshift ships in nedMatches/lvsMatches"),
    Param("photoZErr",     ["null", "float"],  "Uncertainty of photoZ (stub)",
                        STUB, "not yet computed"),

    # --- Per-filter flux statistics over the detections up to the trigger ----
) + _per_filter_flux_params()


# ---------------------------------------------------------------------------
# ssMatch -- known solar system object predicted near the triggering source,
# built from records.SSMatch (KONA per-visit predictions, associated at
# alert-assembly time)
# ---------------------------------------------------------------------------

_SS_SRC = "computed at assembly from KONA predictions (modules/solarsystem/rapid_kona.py)"

SS_MATCH_PARAMS = (
    Param("designation",   "string",           "MPC designation of the solar system object",
                        IMPLEMENTED, _SS_SRC),
    Param("ra",            "double",           "Predicted right ascension of the object at midpointMjd; ICRS [deg]",
                        IMPLEMENTED, _SS_SRC),
    Param("dec",           "double",           "Predicted declination of the object at midpointMjd; ICRS [deg]",
                        IMPLEMENTED, _SS_SRC),
    Param("sep",           "float",            "Angular separation from the triggering source position [arcsec]",
                        IMPLEMENTED, _SS_SRC),
    Param("pa",            "float",            "Position angle from the triggering source to the object, East of North [deg]",
                        IMPLEMENTED, _SS_SRC),
    # predVMag, not magV: the "pred" says it is a prediction, not a measured magnitude (Emily, 2026-12-09)
    Param("predVMag",      ["null", "float"],  "Predicted V-band magnitude from MPC H/G (null=no catalogued H) [mag]",
                        IMPLEMENTED, _SS_SRC, attr="predvmag"),
    # 00.11 (Emily, 2026-12-16; rapid_docs decision-ss-match-uncertainty): the match ellipse,
    # ss_floor_arcsec across the motion and min(hypot(ss_floor_arcsec, ss_along_nsigma * sigmaAlong),
    # ss_along_cap_arcsec) along it (shipped 1 and 4 arcsec, 2026-12-17).
    Param("normSep",       "float",            "Separation in units of the orbit-uncertainty match ellipse (<=1 inside)",
                        IMPLEMENTED, "computed: crossmatch.match_ss_predictions", attr="norm_sep"),
    Param("sigmaAlong",    ["null", "float"],  "1-sigma orbit position uncertainty along the object's motion (null=no catalogued uncertainty) [arcsec]",
                        IMPLEMENTED, "computed: kona.sky_motion, from SBDB's sigma_ma over n", attr="sigma_along"),
)


# ---------------------------------------------------------------------------
# refMatch -- reference-image catalog source near the triggering source,
# built from records.RefMatch (per-field mosaic SExtractor catalog, matched
# at alert-assembly time; see crossmatch.py).
#
# Match-record envelope convention (enforced by assemble._validate_registry):
# every *Match record opens with a string identifier followed by
# ra, dec, sep, pa; survey/catalog-specific fields come after, keeping their
# native column semantics. Future external catalogs (Gaia, NED, ...) each
# get their own record and alert array following the same convention.
# ---------------------------------------------------------------------------

_REF_SRC = ("computed at assembly from the reference-image mosaic SExtractor "
            "catalog (refimcatalogs cattype=1, located via diffimages.rfid)")

REF_MATCH_PARAMS = (
    Param("sourceId",      "string",           "SExtractor NUMBER of the reference source, unique within "
                                               "this field's mosaic catalog", #TODO: change to refCatID
                        IMPLEMENTED, _REF_SRC, attr="source_id"),
    Param("ra",            "double",           "Right ascension of the reference source; ICRS [deg]",
                        IMPLEMENTED, _REF_SRC),
    Param("dec",           "double",           "Declination of the reference source; ICRS [deg]",
                        IMPLEMENTED, _REF_SRC),
    Param("sep",           "float",            "Angular separation from the triggering source position [arcsec]",
                        IMPLEMENTED, _REF_SRC),
    Param("pa",            "float",            "Position angle from the triggering source to the reference "
                                               "source, East of North [deg]",
                        IMPLEMENTED, _REF_SRC),
    # The star/galaxy arrays are split at classStar 0.5; recorded so
    # consumers can re-cut.
    Param("classStar",     "float",            "SExtractor CLASS_STAR star/galaxy score (1=point-like, 0=extended)",
                        IMPLEMENTED, _REF_SRC, attr="class_star"),
    Param("flags",         "int",              "SExtractor extraction FLAGS bitmask of the reference source",
                        IMPLEMENTED, _REF_SRC),
    # AB, on the reference image's MAGZP; null when the measurement failed.
    Param("magAuto",       ["null", "float"],  "SExtractor MAG_AUTO, Kron-like aperture magnitude [mag]",
                        IMPLEMENTED, _REF_SRC, attr="mag_auto"),
    Param("magErrAuto",    ["null", "float"],  "Uncertainty in magAuto [mag]",
                        IMPLEMENTED, _REF_SRC, attr="mag_err_auto"),
    Param("elongation",    ["null", "float"],  "SExtractor ELONGATION (major/minor axis ratio)",
                        IMPLEMENTED, _REF_SRC + " (elong in 00.09)", attr="elong"),
    Param("fwhm",          ["null", "float"],  "FWHM assuming a Gaussian core (FWHM_IMAGE) [arcsec]",
                        IMPLEMENTED, _REF_SRC),
    # FLUX_RADIUS at fraction 0.5; with magAuto, supports size-normalized
    # host separations.
    Param("halfLightRadius", ["null", "float"], "Radius enclosing half of the source flux [arcsec]",
                        IMPLEMENTED, _REF_SRC, attr="half_light_radius"),
    # Dimensionless; multiplies the profile's A_IMAGE, per SExtractor.
    Param("kronRadius",    ["null", "float"],  "SExtractor KRON_RADIUS, Kron aperture scale factor",
                        IMPLEMENTED, _REF_SRC, attr="kron_radius"),
)


# ---------------------------------------------------------------------------
# nedMatch -- NED (NASA/IPAC Extragalactic Database) object near the
# triggering source, built from records.NedMatch. Follows the same
# *Match envelope as refMatch above.
#
# With [packet] ned_host_selection on, only objects passing
# crossmatch.select_host_candidates() are matched; it is off as shipped
# (since 2026-09-18), so every NED entry near the position is a candidate.
# Each match carries its own `type` so consumers can cut.
# ---------------------------------------------------------------------------

_NED_SRC = ("Computed at assembly from the local NED copy (crossmatch.match_nedcat; "
            "host selection by [packet] ned_host_selection, off as shipped)")

NED_MATCH_PARAMS = (
    # NED has no stable numeric object id in this product, so the name is the key.
    Param("prefName",      "string",           "NED preferred object name",
                        IMPLEMENTED, _NED_SRC, attr="prefname"),
    Param("ra",            "double",           "Right ascension of the NED object; ICRS [deg]",
                        IMPLEMENTED, _NED_SRC),
    Param("dec",           "double",           "Declination of the NED object; ICRS [deg]",
                        IMPLEMENTED, _NED_SRC),
    Param("sep",           "float",            "Angular separation from the triggering source position [arcsec]",
                        IMPLEMENTED, _NED_SRC),
    Param("pa",            "float",            "Position angle from the triggering source to the NED object, "
                                               "East of North [deg]",
                        IMPLEMENTED, _NED_SRC),
    Param("type",          ["null", "string"], "NED preferred object type, e.g. G, GPair, QSO (null=unclassified)",
                        IMPLEMENTED, _NED_SRC, attr="ptype"),
    # z's frame is as published (assumed heliocentric, not CMB-corrected; NED
    # does not document it). zFlag is the technique (S = spectroscopic,
    # P = photometric, M = modelled), a 2-character method and an optional
    # '?' (uncertain), e.g. 'SLS'; zFlag[0] == 'S' for a secure host redshift.
    Param("z",             ["null", "float"],  "NED-preferred redshift (see zFlag)",
                        IMPLEMENTED, _NED_SRC),
    Param("zUnc",          ["null", "float"],  "Uncertainty in z (null=unpublished)",
                        IMPLEMENTED, _NED_SRC, attr="zunc"),
    Param("zFlag",         ["null", "string"], "NED redshift code; leading 'S' (spectroscopic), 'P' (photometric), or 'M' (modeled)",
                        IMPLEMENTED, _NED_SRC, attr="zflag"),
)


# ---------------------------------------------------------------------------
# lvsMatch -- NED-LVS (Local Volume Sample) galaxy near the triggering
# source, built from records.LvsMatch. Same *Match envelope as nedMatch;
# prefName is the same NED preferred name, so the two arrays join by it.
#
# NED-LVS is NED's vetted galaxy sample within 1000 Mpc, carrying what the
# object directory lacks: adopted distances, angular diameters, photometry,
# SFR and stellar mass (Cook et al. 2023, DOI 10.26132/NED8). Every row is a
# galaxy, so there is no host-candidate selection. Types follow the source
# precision (E = float, D = double); every emitted measurement carries its
# uncertainty; the two quality flags keep NED-LVS's polarity (True = bad).
# ---------------------------------------------------------------------------

_LVS_SRC = "computed at assembly from the local NED-LVS table (crossmatch.match_lvscat)"

LVS_MATCH_PARAMS = (
    # NED-LVS's objname: the same name as nedMatch.prefName, so the two arrays join by it.
    Param("prefName",      "string",           "NED preferred object name (NED-LVS objname)",
                        IMPLEMENTED, _LVS_SRC, attr="prefname"),
    Param("ra",            "double",           "Right ascension of the NED object; ICRS [deg]",
                        IMPLEMENTED, _LVS_SRC),
    Param("dec",           "double",           "Declination of the NED object; ICRS [deg]",
                        IMPLEMENTED, _LVS_SRC),
    Param("sep",           "float",            "Angular separation from the triggering source position [arcsec]",
                        IMPLEMENTED, _LVS_SRC),
    Param("pa",            "float",            "Position angle from the triggering source to the NED object, "
                                               "East of North [deg]",
                        IMPLEMENTED, _LVS_SRC),
    Param("type",          ["null", "string"], "NED preferred object type (NED-LVS objtype), e.g. G, GPair, QSO "
                                               "(null=unclassified)",
                        IMPLEMENTED, _LVS_SRC, attr="objtype"),
    Param("z",             ["null", "float"],  "NED-LVS fiducial redshift, heliocentric",
                        IMPLEMENTED, _LVS_SRC),
    Param("zUnc",          ["null", "float"],  "Uncertainty in z (null=unpublished)",
                        IMPLEMENTED, _LVS_SRC, attr="z_unc"),
    Param("zTech",         ["null", "string"], "How z was measured (SPEC=spectroscopic, PHOT=photometric, "
                                               "INFD=inferred, MOD=modeled, UNKN=unknown)",
                        IMPLEMENTED, _LVS_SRC, attr="z_tech"),
    # zQual and diamQual keep NED-LVS's polarity as published: true flags a problem.
    Param("zQual",         ["null", "boolean"], "NED-LVS flags the redshift as unreliable",
                        IMPLEMENTED, _LVS_SRC, attr="z_qual"),
    Param("distMpc",       ["null", "float"],  "The distance NED-LVS adopts for this galaxy [Mpc]",
                        IMPLEMENTED, _LVS_SRC, attr="DistMpc"),
    Param("distMpcUnc",    ["null", "float"],  "Uncertainty in distMpc [Mpc]",
                        IMPLEMENTED, _LVS_SRC, attr="DistMpc_unc"),
    # 'Redshift' for 99% of galaxies; 'zIndependent' is a NED-D measurement
    # (Cepheids, TRGB, SNe Ia, ...).
    Param("distMethod",    ["null", "string"], "Source of distMpc: 'Redshift' or 'zIndependent'",
                        IMPLEMENTED, _LVS_SRC, attr="DistMpc_method"),
    # About 19% of NED-LVS galaxies have no fiducial diameter.
    Param("diam",          ["null", "float"],  "Angular major-axis diameter 2a (null=no fiducial diameter) [arcsec]",
                        IMPLEMENTED, _LVS_SRC, attr="Diam"),
    Param("diamBA",        ["null", "float"],  "Minor-to-major axis ratio of the diameter ellipse",
                        IMPLEMENTED, _LVS_SRC, attr="Diam_ba"),
    Param("diamPA",        ["null", "float"],  "Position angle of the diameter ellipse, East of North [deg]",
                        IMPLEMENTED, _LVS_SRC, attr="Diam_pa"),
    Param("diamQual",      ["null", "boolean"], "NED-LVS flags the diameter as highly uncertain",
                        IMPLEMENTED, _LVS_SRC, attr="Diam_qual"),
    Param("ebv",           ["null", "float"],  "Foreground Milky Way reddening E(B-V), Schlafly & Finkbeiner "
                                               "2011 [mag]",
                        IMPLEMENTED, _LVS_SRC),
    Param("magKs",         ["null", "float"],  "2MASS Ks apparent magnitude, Vega system [mag]",
                        IMPLEMENTED, _LVS_SRC, attr="m_Ks"),
    Param("magKsUnc",      ["null", "float"],  "Uncertainty in magKs [mag]",
                        IMPLEMENTED, _LVS_SRC, attr="m_Ks_unc"),
    Param("magW1",         ["null", "float"],  "WISE W1 apparent magnitude, Vega system [mag]",
                        IMPLEMENTED, _LVS_SRC, attr="m_W1"),
    Param("magW1Unc",      ["null", "float"],  "Uncertainty in magW1 [mag]",
                        IMPLEMENTED, _LVS_SRC, attr="m_W1_unc"),
    Param("magNUV",        ["null", "float"],  "GALEX NUV apparent magnitude, AB system [mag]",
                        IMPLEMENTED, _LVS_SRC, attr="m_NUV"),
    Param("magNUVUnc",     ["null", "float"],  "Uncertainty in magNUV [mag]",
                        IMPLEMENTED, _LVS_SRC, attr="m_NUV_unc"),
    Param("sfr",           ["null", "double"], "Star-formation rate from the FUV+W4 hybrid scaling relation "
                                               "[Msun/yr]",
                        IMPLEMENTED, _LVS_SRC, attr="SFR_hybrid"),
    Param("sfrUnc",        ["null", "double"], "Uncertainty in sfr [Msun/yr]",
                        IMPLEMENTED, _LVS_SRC, attr="SFR_hybrid_unc"),
    Param("mStar",         ["null", "double"], "Stellar mass from the W1 luminosity scaling relation [Msun]",
                        IMPLEMENTED, _LVS_SRC, attr="Mstar"),
    Param("mStarUnc",      ["null", "double"], "Uncertainty in mStar [Msun]",
                        IMPLEMENTED, _LVS_SRC, attr="Mstar_unc"),
)


# ---------------------------------------------------------------------------
# gaiaMatch -- one Gaia DR3 source near the triggering source
#
# Built from records.GaiaMatch (match_gaiacat over the local 28-column
# copy of LINCC's Gaia DR3 HATS catalog). Gaia reaches G ~ 21, so most
# Roman detections match nothing; a match says "a known star (or quasar /
# galaxy candidate) sits here", with its motion, brightness, variability
# and non-single-star flags. Positions are PROPAGATED by proper motion to
# the detection's epoch before matching, and ra/dec/sep/pa are at that
# epoch. Types follow the source precision (float32 columns -> float;
# ra/dec double).
# ---------------------------------------------------------------------------

_GAIA_SRC = "computed at assembly from the local Gaia DR3 copy (crossmatch.match_gaiacat)"

GAIA_MATCH_PARAMS = (
    Param("sourceId",      "long",             "Gaia DR3 source_id (stable within DR3; changes between releases)",
                        IMPLEMENTED, _GAIA_SRC, attr="source_id"),
    # ra and dec are propagated by proper motion to the trigger's exposure midpoint (its midpointMjd).
    Param("ra",            "double",           "Right ascension of the source at the triggering source's epoch; "
                                               "ICRS [deg]",
                        IMPLEMENTED, _GAIA_SRC),
    Param("dec",           "double",           "Declination of the source at the triggering source's epoch; "
                                               "ICRS [deg]",
                        IMPLEMENTED, _GAIA_SRC),
    Param("sep",           "float",            "Angular separation from the triggering source position, at its "
                                               "epoch [arcsec]",
                        IMPLEMENTED, _GAIA_SRC),
    Param("pa",            "float",            "Position angle from the triggering source to the Gaia source, "
                                               "East of North [deg]",
                        IMPLEMENTED, _GAIA_SRC),
    Param("pmRa",          ["null", "float"],  "Proper motion in right ascension, pmra*cos(dec) [mas/yr]",
                        IMPLEMENTED, _GAIA_SRC + " (pmRA in 00.09)", attr="pmra"),
    Param("pmDec",         ["null", "float"],  "Proper motion in declination [mas/yr]",
                        IMPLEMENTED, _GAIA_SRC, attr="pmdec"),
    Param("parallax",      ["null", "float"],  "Parallax [mas]",
                        IMPLEMENTED, _GAIA_SRC),
    Param("parallaxErr",   ["null", "float"],  "Uncertainty in parallax [mas]",
                        IMPLEMENTED, _GAIA_SRC + " (parallaxUnc in 00.09)", attr="parallax_error"),
    # ruwe > 1.4 suggests a poor single-star fit (binary, blend).
    Param("ruwe",          ["null", "float"],  "Renormalized unit weight error of the astrometric fit",
                        IMPLEMENTED, _GAIA_SRC),
    Param("magG",          ["null", "float"],  "Mean G magnitude, Vega [mag]",
                        IMPLEMENTED, _GAIA_SRC, attr="phot_g_mean_mag"),
    Param("magBP",         ["null", "float"],  "Mean integrated BP magnitude, Vega [mag]",
                        IMPLEMENTED, _GAIA_SRC, attr="phot_bp_mean_mag"),
    Param("magRP",         ["null", "float"],  "Mean integrated RP magnitude, Vega [mag]",
                        IMPLEMENTED, _GAIA_SRC, attr="phot_rp_mean_mag"),
    Param("bpRp",          ["null", "float"],  "BP - RP colour [mag]",
                        IMPLEMENTED, _GAIA_SRC, attr="bp_rp"),
    # Low fluxOverErrG for a source's magnitude indicates variability.
    Param("fluxOverErrG",  ["null", "float"],  "Mean G flux divided by its error",
                        IMPLEMENTED, _GAIA_SRC, attr="phot_g_mean_flux_over_error"),
    Param("photVariableFlag", ["null", "boolean"], "Gaia phot_variable_flag is VARIABLE (false=any other value: "
                                                   "not analyzed, or not variable)",
                        IMPLEMENTED, _GAIA_SRC + " (variable in 00.09)", attr="phot_variable_flag"),
    Param("nonSingleStar", ["null", "int"],    "Gaia non_single_star binary flags (1=astrometric, 2=spectroscopic, "
                                               "4=eclipsing)",
                        IMPLEMENTED, _GAIA_SRC, attr="non_single_star"),
    Param("inQsoCandidates",    ["null", "boolean"], "Source is in Gaia's quasar-candidates table",
                        IMPLEMENTED, _GAIA_SRC, attr="in_qso_candidates"),
    Param("inGalaxyCandidates", ["null", "boolean"], "Source is in Gaia's galaxy-candidates table",
                        IMPLEMENTED, _GAIA_SRC, attr="in_galaxy_candidates"),
    Param("probStar",      ["null", "float"],  "DSC combined-model probability that the source is a star",
                        IMPLEMENTED, _GAIA_SRC, attr="classprob_dsc_combmod_star"),
    Param("probGalaxy",    ["null", "float"],  "DSC combined-model probability that the source is a galaxy",
                        IMPLEMENTED, _GAIA_SRC, attr="classprob_dsc_combmod_galaxy"),
    Param("probQuasar",    ["null", "float"],  "DSC combined-model probability that the source is a quasar",
                        IMPLEMENTED, _GAIA_SRC, attr="classprob_dsc_combmod_quasar"),
    # A possible blend or duplicate.
    Param("duplicatedSource", ["null", "boolean"], "Gaia removed another source within ~2 arcsec during processing",
                        IMPLEMENTED, _GAIA_SRC, attr="duplicated_source"),
    # High ipdFracMultiPeak indicates a blend or resolved pair.
    Param("ipdFracMultiPeak", ["null", "int"], "Percentage of Gaia image windows with more than one peak",
                        IMPLEMENTED, _GAIA_SRC, attr="ipd_frac_multi_peak"),
)


# ---------------------------------------------------------------------------
# alert (top level) -- structural params, filled by assemble.assemble_alert(),
# ---------------------------------------------------------------------------

ALERT_PARAMS = (
    # --- Provenance ---------------------------------------------------------
    Param("schemaVersion",  "string",           "Version of the alert schema used to serialize this packet",
                        IMPLEMENTED, "param_registry.VERSION (set in assemble.py)"),
    # The commit alone: rapidpipe.__version__ has stayed 0.1.0 since 2026-09-21 and no
    # release is cut, so the commit is what tells builds apart (Emily, 2026-12-08).
    Param("pipelineVersion", "string",        "Commit of the RAPID pipeline that produced this alert",
                        IMPLEMENTED, "stages/packet.py: pipeline_version(), the first 8 hex of "
                                     "RAPID_SOURCE_REVISION, the commit the image was built from, "
                                     "else of the run's runs.revision"),
    Param("timeProcessedMjd", "double",       "Time the alert was assembled (UTC scale) [MJD]",
                        IMPLEMENTED, "set at assembly time; the same value as diaSource.timeProcessedMjd"),

    # --- Triggering source detection --------------------------------------------
    # The source set's job and the source's id within the set, packed as
    # job * 2^24 + xsid; decode with job = id >> 24, xsid = id & (2^24 - 1).
    Param("diaSourceId",    "long",           "Identifier of the triggering diaSource",
                        IMPLEMENTED, "assemble.assemble_alert(), by dia_source_id()"),
    Param("diaSource",      "@diaSource",     "Triggering source detection",
                        IMPLEMENTED, "assemble.assemble_alert()"),

    # --- Object history ------------------------------------------------------
    # Empty, never null, without earlier detections: the history read always runs (00.10, Emily,
    # 2026-12-08; null in 00.09)
    Param("prvDiaSources",      {"type": "array", "items": "@diaSource"},
                                "Previous detections of the same object",
                        IMPLEMENTED, "assemble.assemble_alert()"),
    Param("diaObject",          "@diaObject",            "Summary object record",
                        IMPLEMENTED, "assemble.assemble_alert()"),
    Param("prvDiaForcedSources", ["null", {"type": "array", "items": "@diaForcedSource"}],
                                 "Forced photometry history at the object position",
                        IMPLEMENTED, "stages/packet.py: measure_forced() over the forced window, "
                                     "reused forced rows calibrated at assembly"),

    # --- Solar system -----------------------------------------------------------
    # KONA predictions: at most 3, smallest normSep first, within 12 arcsec as
    # shipped (beyond the cutout's corners; 7.04, its inscribed circle, before 00.11);
    # empty if none. Null: not run.
    Param("ssMatches",          ["null", {"type": "array", "items": "@ssMatch"}],
                                "Known solar system objects near the source, smallest normSep first (null=not run)",
                        IMPLEMENTED, "assemble.assemble_alert() via crossmatch.match_ss_predictions() "
                                     "([packet] ss_radius_arcsec, ss_max_matches, ss_along_nsigma, "
                                     "ss_along_cap_arcsec)"),

    # --- Reference-catalog cross-match -------------------------------------------
    # Reference-image catalog (the field's coadd SExtractor catalog), split
    # by classStar at 0.5: at most 3 of each, nearest first, within 5 arcsec
    # as shipped; empty if none, a full array (3) may be crowded. Null: not
    # run (catalog unavailable).
    Param("refStarMatches",     ["null", {"type": "array", "items": "@refMatch"}],
                                "Nearest reference-image sources classified as stars (null=not run)",
                        IMPLEMENTED, "assemble.assemble_alert() via crossmatch.match_refcat() "
                                     "([packet] refcat_radius_arcsec, refcat_max_matches)"),
    Param("refGalaxyMatches",   ["null", {"type": "array", "items": "@refMatch"}],
                                "Nearest reference-image sources classified as galaxies (null=not run)",
                        IMPLEMENTED, "assemble.assemble_alert() via crossmatch.match_refcat() "
                                     "([packet] refcat_radius_arcsec, refcat_max_matches)"),

    # --- External-catalog cross-match ---------------------------------------------
    # NED: at most 3, nearest first, within 10 arcsec as shipped; empty if
    # none, and a full array (3) means the neighborhood may extend beyond
    # what is reported. Null: not run (disabled, or NED unavailable). Not
    # restricted to host galaxies as shipped (ned_host_selection off): an
    # unrestricted NED match is ~98% non-galaxy at this depth, so consumers
    # should cut on each match's type.
    Param("nedMatches",         ["null", {"type": "array", "items": "@nedMatch"}],
                                "Nearest NED objects (null=not run)",
                        IMPLEMENTED, "assemble.assemble_alert() via crossmatch.match_nedcat() "
                                     "([packet] ned_radius_arcsec, ned_max_matches, ned_host_selection)"),
    # NED-LVS: NED's vetted local-volume sample (D < 1000 Mpc) with
    # distances, angular diameters, photometry, SFR and stellar mass. At
    # most 3, nearest first, within 30 arcsec as shipped; empty if none, a
    # full array (3) may be crowded. Null: not run (disabled, or the table
    # unavailable). Joins to nedMatches by prefName.
    Param("lvsMatches",         ["null", {"type": "array", "items": "@lvsMatch"}],
                                "Nearest NED Local Volume Sample galaxies (null=not run)",
                        IMPLEMENTED, "assemble.assemble_alert() via crossmatch.match_lvscat() "
                                     "([packet] lvs_radius_arcsec, lvs_max_matches)"),
    # Gaia: at most 3, nearest first, within 1 arcsec as shipped; catalog
    # positions propagated by proper motion to the trigger's epoch. A
    # known-star veto and variable/non-single-star tag; Gaia reaches G ~ 21,
    # so most detections match nothing (empty). Null: not run (disabled, or
    # the copy unavailable). In the bulge the chance-coincidence rate at
    # 1 arcsec is ~0.3 per detection, so consumers should cut on sep.
    Param("gaiaMatches",        ["null", {"type": "array", "items": "@gaiaMatch"}],
                                "Nearest Gaia DR3 sources, proper-motion corrected (null=not run)",
                        IMPLEMENTED, "assemble.assemble_alert() via crossmatch.match_gaiacat() "
                                     "([packet] gaia_radius_arcsec, gaia_max_matches)"),

    # --- Image cutouts ----------------------------------------------------------
    # Each cutout is a FITS file as fpack writes it: an empty primary HDU and
    # the image as a RICE tile-compressed extension (HDU 1); lossy, pixels
    # quantized to a quarter of the background noise. Read with
    # rapid_alert_packet.read_cutout.
    Param("cutoutDifference",   ["null", "bytes"],   "FITS cutout of difference image: HDU 1, RICE tile-compressed, lossy; pixel unit is its BUNIT",
                        IMPLEMENTED, "cutouts.extract_stamp() in stages/packet.py"),
    Param("cutoutScience",      ["null", "bytes"],   "FITS cutout of science image: HDU 1, RICE tile-compressed, lossy; pixel unit is its BUNIT",
                        IMPLEMENTED, "cutouts.extract_stamp() in stages/packet.py"),
    Param("cutoutReference",     ["null", "bytes"],   "FITS cutout of reference image: HDU 1, RICE tile-compressed, lossy; pixel unit is its BUNIT",
                        IMPLEMENTED, "cutouts.extract_stamp() in stages/packet.py"),

    # --- Observation metadata (dropped, 2026-12-08) --------------------------------
    # observationReason is diaSource.programCategory, per detection as program and
    # survey are. No L2 file carries a target name (the nearest cards are the
    # aperture, WFI_CEN, and TARGRA/TARGDEC).
    # Param("observationReason",  ["null", "string"],     "Reason for observation (e.g. survey, ToO)",
    #                     NOT_USED, "replaced by diaSource.programCategory"),
    # Param("targetName",         ["null", "string"],     "Target name if targeted observation",
    #                     NOT_USED, "no L2 file carries one"),
)


# ---------------------------------------------------------------------------
# Record registry, in Avro dependency order (referenced records first)
# ---------------------------------------------------------------------------

RECORDS = (
    Record("diaSource",       "Individual source detection on a difference image",       DIA_SOURCE_PARAMS),
    Record("diaForcedSource", "Forced photometry measurement at a diaObject position",   DIA_FORCED_SOURCE_PARAMS),
    Record("diaObject",       "Astronomical object derived from DIASources",             DIA_OBJECT_PARAMS),
    Record("ssMatch",         "Known solar system object predicted near the triggering source", SS_MATCH_PARAMS),
    Record("refMatch",        "Reference-image catalog source near the triggering source",             REF_MATCH_PARAMS),
    Record("nedMatch",        "NED object near the triggering source",                                 NED_MATCH_PARAMS),
    Record("lvsMatch",        "NED-LVS local-volume galaxy near the triggering source",                LVS_MATCH_PARAMS),
    Record("gaiaMatch",       "Gaia DR3 source near the triggering source, at its epoch",             GAIA_MATCH_PARAMS),
    Record("alert",           "Top-level alert record",                                  ALERT_PARAMS),
)


# ---------------------------------------------------------------------------
# Status report: python -m rapidpipe.science.alerts.param_registry [--summary]
# ---------------------------------------------------------------------------

def print_report(summary: bool = False) -> None:
    """Print the implemented/stub status of every param, per record.

    Parameters
    ----------
    summary : bool, optional
        If True, print only the per-record counts; if False (the default),
        also list every param with its status mark and source.
    """
    mark = {IMPLEMENTED: "x", STUB: " ", NOT_USED: "-"}
    total_implemented = total_stub = 0

    for record in RECORDS:
        counts = {status: sum(1 for p in record.params if p.status is status)
                  for status in Status}
        total_implemented += counts[IMPLEMENTED]
        total_stub += counts[STUB]

        line = (f"{record.name}: {len(record.params)} params -- "
                f"{counts[IMPLEMENTED]} implemented, {counts[STUB]} stub")
        if counts[NOT_USED]:
            line += f", {counts[NOT_USED]} not used"
        print(f"\n{line}")

        if not summary:
            print("-" * len(line))
            for p in record.params:
                print(f"  [{mark[p.status]}] {p.name:<26} {p.source or ''}")

    print(f"\nTotal: {total_implemented} implemented, {total_stub} stub "
          f"([x] = implemented, [ ] = stub, [-] = not used)")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(
        description="Show implemented vs stub alert schema params")
    parser.add_argument("--summary", action="store_true",
                        help="per-record counts only")
    print_report(summary=parser.parse_args().summary)
