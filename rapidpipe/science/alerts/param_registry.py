# ported-from: alerts/param_registry.py @ 883e3876
"""The alert schema's parameter registry, ported verbatim from `dev`.

Source: `origin/dev`'s ``alerts/param_registry.py`` (Emily Everetts, 07/2026),
schema 00.07, byte-identical below this docstring apart from the module path
in the usage line and the bright-footprint comment on ``psfFitFlags``; the
three reliability params (``reliability``, ``reliabilityThreshold``,
``reliabilityVersion``) are `dev`'s since rb-port, their sources the
rebuild's (``[packet]`` for `dev`'s ``[ALERTS]``, ``[difference.rubrat]``
for ``[RUBRAT]``). The `.avsc` files it describes are written from this
registry by ``python -m rapidpipe.science.alerts.gen_schema`` (`dev`'s
``gen_schema.py``) into this package's ``schema/<major>/<minor>/``;
:func:`rapidpipe.science.alerts.assemble.load_schema` refuses a set that
differs from the registry.

`dev`'s original header follows.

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

VERSION = "00.09"

# Keep for type checking and function hints
AvroType: TypeAlias = str | list["AvroType"] | dict[str, Any]

ROMAN_FILTERS = ["F062", "F087", "F106", "F129", "F146", "F158", "F184", "F213"]


class Status(Enum):
    """Implementation status of a param, enforced by produce.py.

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
        Attribute read from the normalized record in providers.py.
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

# Shared stub-source descriptions
_FP = "forced photometry (products not integrated)"

# PhotUtils PSFPhotometry bitwise fit-condition flags (sources.flags), as
# defined in photutils/psf/_components.py define_flags() for photutils 3.0.0.
# The pipeline installs photutils unpinned, so revisit these on upgrades.
# Bits not named here: 1 partial fit region, 64 no overlap with data,
# 128 fully masked, 256 too few pixels, 2048 non-finite local background.
_PSF_FLAG_POS_OUTSIDE_IMAGE = 1 << 1   # fitted position outside image bounds
_PSF_FLAG_NONPOS_FLUX = 1 << 2         # non-positive flux
_PSF_FLAG_NO_CONVERGENCE = 1 << 3      # possible non-convergence
_PSF_FLAG_NO_COVARIANCE = 1 << 4       # missing parameter covariance
_PSF_FLAG_POS_AT_BOUND = 1 << 5        # position near a positional bound
_PSF_FLAG_NONFINITE_POS = 1 << 9       # non-finite fitted position
_PSF_FLAG_NONFINITE_FLUX = 1 << 10     # non-finite fitted flux

# RAPID-defined semantics for the derived boolean flag params; keeps alert
# consumers insulated from photutils bit-layout changes.
#
# RAPID's own bit, 1 << 14, the bright-reference-source footprint, rides in
# psfFitFlags too; it is informational (rapidpipe.products.diffimage), so a
# source with only that bit set is alerted and a broker filters on the bit.
#
# NOTE (2026-09-16): alerts are produced only for sources with flags == 0 --
# the population the cross-match associates; see providers.ALERTABLE_FLAGS
# and the comment block above it. Both derived booleans below are therefore
# ALWAYS False on the wire. They date from when flagged detections were
# expected to be alertable. Keep them (a stable schema, and a future-proof
# slot if the rule changes) or drop them at the next schema bump -- but do
# it deliberately; do not let a consumer discover it.
_CENTROID_FAIL_BITS = (_PSF_FLAG_POS_OUTSIDE_IMAGE | _PSF_FLAG_POS_AT_BOUND
                       | _PSF_FLAG_NONFINITE_POS)
_PSFFLUX_FAIL_BITS = (_PSF_FLAG_NONPOS_FLUX | _PSF_FLAG_NO_CONVERGENCE
                      | _PSF_FLAG_NO_COVARIANCE | _PSF_FLAG_NONFINITE_FLUX)


# ---------------------------------------------------------------------------
# diaSource -- built from providers.Source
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
_DIA_SOURCE_ID_DECODING = ("the source set's job and the source's id within the set packed as "
                           "job * 2^24 + xsid; decode with job = id >> 24, xsid = id & (2^24 - 1)")


def _midpoint(record) -> float:
    return midpoint_mjd(record.mjdobs, getattr(record, "exptime", None), getattr(record, "mjdmid", None))


DIA_SOURCE_PARAMS = (
    # --- Identifiers & associations -------------------------------------
    Param("diaSourceId",   "long",             "Unique identifier for this source detection: "
                                                + _DIA_SOURCE_ID_DECODING,
                    IMPLEMENTED, "xsources (job, xsid), packed by dia_source_id()",
                    getter=lambda d: dia_source_id(d.source_job, d.sid)),
    Param("expId",         "long",             "RAPID-assigned exposure identifier (pipeline database serial, "
                                                "not a Roman SOC identifier; see observation_id)",
                    IMPLEMENTED, "sources.expid",  attr="expid"),
    Param("detector",      "int",              "Detector (SCA) number",
                    IMPLEMENTED, "sources.sca",    attr="sca"),
    Param("diaObjectId",   "long",   "Associated diaObject identifier",
                    IMPLEMENTED, "merges_<field>.aid", attr="aid"),
    Param("ssObjectId",    ["null", "long"],   "Associated solar system object identifier",
                    NOT_USED, "superseded by top-level ssMatches array (MPC designations are strings)"),

    # --- Time ------------------------------------------------------------
    #TODO - make sure final Roman decision is UTC, propagate to other times
    Param("midpointMjd", "double",          "Mid-observation time of the exposure, as its L2 file gives it (UTC scale) [MJD]",
                    IMPLEMENTED, "l2files.mjdmid (MJD-AVG); a row without one: mjdobs + exptime / 2",
                    getter=_midpoint),
    Param("timeProcessedMjd",  ["null", "double"],  "Time alert was processed (UTC scale) [MJD]",
                    IMPLEMENTED, "set at assembly time", attr="time_proc"),
    Param("exposureTime",  ["null", "float"],  "Exposure time [s]",
                    IMPLEMENTED, "exposures.exptime", attr="exptime"),
    Param("timeWithdrawnMjd",  ["null", "double"],  "Time alert was withdrawn (UTC scale) [MJD]",
                    NOT_USED, "alert-withdrawal mechanism (not designed)"),

    # --- Position (sky & pixel) -------------------------------------------
    Param("ra",            "double",           "Right ascension; ICRS [deg]",
                    IMPLEMENTED, "sources.ra"),
    Param("dec",           "double",           "Declination; ICRS [deg]",
                    IMPLEMENTED, "sources.dec"),
    Param("x",             "float",            "x-pixel position on detector [pixels]",
                    IMPLEMENTED, "sources.xfit",   attr="xfit"),
    Param("y",             "float",            "y-pixel position on detector [pixels]",
                    IMPLEMENTED, "sources.yfit",   attr="yfit"),
    # SExtractor's windowed position uncertainties on the difference image, converted by the
    # packet stage (rapid_docs decision-position-uncertainties); null for a detection stored
    # before xsources kept them
    Param("xErr",          ["null", "float"],  "1-sigma uncertainty in x; null if not stored [pixels]",
                    IMPLEMENTED, "sqrt(xsources.errx2win)", attr="xerr"),
    Param("yErr",          ["null", "float"],  "1-sigma uncertainty in y; null if not stored [pixels]",
                    IMPLEMENTED, "sqrt(xsources.erry2win)", attr="yerr"),
    Param("raErr",         ["null", "float"],  "1-sigma angular uncertainty in right ascension "
                    "(dRA*cos(Dec)); null if not stored [deg]",
                    IMPLEMENTED, "xsources.errawinworld, errbwinworld, errthetawinworld",
                    attr="raerr"),
    Param("decErr",        ["null", "float"],  "1-sigma angular uncertainty in dec; null if not "
                    "stored [deg]",
                    IMPLEMENTED, "xsources.errawinworld, errbwinworld, errthetawinworld",
                    attr="decerr"),

    # --- Photometry --------------------------------------------------------
    Param("band",          ["null", "string"], "Filter band name (F062, F087, F106, F129, F146, F158, F184, F213)",
                    IMPLEMENTED, "filters.filter"),
    Param("psfFlux",       ["null", "float"],  "Flux from PSF-fit on difference image [nJy]",
                    IMPLEMENTED, "sources.fluxfit, in nJy by zeroPoint and pixelAreaFactor", attr="fluxfit"),
    Param("psfFluxErr",    ["null", "float"],  "Uncertainty in psfFlux [nJy]",
                    IMPLEMENTED, "sources.fluxerr, calibrated as psfFlux", attr="fluxerr"),
    Param("snr",           ["null", "float"],  "Signal-to-noise ratio (psfFlux / psfFluxErr)",
                    IMPLEMENTED, "computed: fluxfit / fluxerr"),
    Param("isNegative",    "boolean",          "true if source is from negative (ref minus sci) subtraction",
                    IMPLEMENTED, "sources.isdiffpos (inverted; renamed per schema spreadsheet)",
                    getter=lambda d: not d.isdiffpos),
    Param("apFlux",        ["null", "float"],  "Aperture flux on difference image (stub) [nJy]",
                    IMPLEMENTED, "xsources.fluxap1 (FLUX_APER_1, 3 px; null for a source), calibrated as "
                                 "psfFlux; no aperture correction", attr="apflux"),
    Param("apFluxErr",     ["null", "float"],  "Uncertainty in apFlux (stub) [nJy]",
                    IMPLEMENTED, "xsources.fluxerrap1 (FLUXERR_APER_1), calibrated as psfFlux", attr="apfluxerr"),
    Param("zeroPoint",     ["null", "float"],  "AB zero point of the image the fluxes were measured on: "
                                               "the magnitude of 1 DN/s [mag]",
                    IMPLEMENTED, "l2files.zptmag of the difference image's L2 file", attr="zptmag"),
    Param("pixelAreaFactor", ["null", "float"], "Pixel area map value at the source position, a factor in "
                                                "the fluxes; null when the image has no map",
                    IMPLEMENTED, "the L2 file's CRDS area reference (l2files.pixel_area_map), interpolated "
                                 "at (xfit, yfit)", attr="pixel_area_factor"),
    # --- Forced Photometry ---------------------------------------------------- #TODO
    Param("scienceFlux",   ["null", "float"],  "Forced PSF flux on science image (stub) [nJy]", #TODO: why is this not in diaForcedSource???
                    STUB, _FP),
    Param("scienceFluxErr", ["null", "float"], "Uncertainty in scienceFlux (stub) [nJy]",
                    STUB, _FP),
    Param("refFlux",  ["null", "float"],  "Forced PSF flux on reference image (stub) [nJy]",
                    STUB, _FP),
    Param("refFluxErr", ["null", "float"], "Uncertainty in reference Flux (stub) [nJy]",
                    STUB, _FP),
    Param("diffimglimmag", ["null", "float"],  "Expected 5-sigma limiting magnitude of difference image (stub) [mag]",
                    STUB, "difference-image depth estimate (not computed)"), #TODO: do we need this?

    # --- PSF-fit quality (photutils) ---------------------------------------
    Param("psfQfit",          ["null", "float"],  "PSF-fit quality parameter",
                    STUB, "not stored: xsources has no qfit column"),
    Param("psfCfit",          ["null", "float"],  "PSF-fit chi parameter",
                    IMPLEMENTED, "sources.cfit", attr="cfit"),
    Param("psfRChi2",        ["null", "float"],  "Reduced chi-square of PSF fit",
                    IMPLEMENTED, "sources.redchi", attr="redchi"),
    Param("psfNdata",       ["null", "int"],    "Number of pixels used in  PSF fit", #TODO: used to be npixfit
                    IMPLEMENTED, "sources.npixfit", attr="npixfit"),
    # The three below are DAOStarFinder's detection statistics, not PSF-fit results: the
    # difference stage computes them at the peak of the smoothed difference image within one
    # pixel of the source (rapidpipe.science.difference.xsources.daofind_columns), null for a
    # source that did not pass the database prefilter.
    Param("sharpness",     ["null", "float"],  "DAOFIND sharpness: the central pixel's excess over its "
                                               "neighbors, over the smoothed peak; high for a cosmic ray, "
                                               "low for an extended source",
                    IMPLEMENTED, "xsources.sharpness"),
    Param("roundness1",    ["null", "float"],  "DAOFIND roundness from the source's symmetry about its "
                                               "center (SROUND); 0 is round",
                    IMPLEMENTED, "xsources.roundness1"),
    Param("roundness2",    ["null", "float"],  "DAOFIND roundness: the difference of the Gaussian fit "
                                               "heights along x and y over their mean (GROUND); 0 is round",
                    IMPLEMENTED, "xsources.roundness2"),
    Param("elongation",    ["null", "float"],  "Ratio of the source's windowed long to short width "
                                               "(AWIN_IMAGE / BWIN_IMAGE); 1 is round",
                    IMPLEMENTED, "xsources.awinimage / xsources.bwinimage", attr="elongation"),
    # TODO (Emily, 2026-11-20): peak and psfQfit are stubs; xsources has no such columns.
    Param("peak",          ["null", "float"],  "Peak pixel value in source stamp [DN]",
                    STUB, "not stored: xsources has no peak column"),
    # Param("psfChi2",       ["null", "float"],  "Chi-square of PSF fit (stub)",
    #                 NOT_USED, "overlaps sources.redchi (reduced chi2) -- decide whether to derive or rename"),
    # Param("psfNdata",      ["null", "int"],    "Number of data points in PSF fit (stub)",
    #                 NOT_USED, "overlaps sources.npixfit -- decide whether to alias or rename"),

    # --- Classification (all stubs) -----------------------------------------
    Param("extendedness",  ["null", "float"],  "Probability of being extended (stub)",
                    STUB, "star/galaxy classification (not run)"),
    Param("reliability",   ["null", "float"],  "Real/bogus score from the RuBR-AT classifier, 0 (bogus) to "
                                               "1 (real); null when the detection was not scored",
                    IMPLEMENTED, "sources.rb (scored in the science pipeline, [EXTRA_CATALOG_COLS] rb_score)",
                    attr="rb"),
    Param("reliabilityThreshold", ["null", "float"], "Score at or above which the classifier calls a detection "
                                               "real",
                    IMPLEMENTED, "[ALERTS] rb_threshold (must match threshold.json of the [RUBRAT] model)",
                    attr="rb_threshold"),
    Param("reliabilityVersion", ["null", "string"],  "Identifier of the real/bogus model that produced the score",
                    IMPLEMENTED, "[RUBRAT] s3_prefix, last path component", attr="rb_version"),

    # --- Trailed-source fit (all stubs) --------------------------------------
    # Unsure if we will have these in v1
    Param("trailFlux",     ["null", "float"],  "Trail-fit flux (stub) [nJy]",
                    NOT_USED, "trailed-source fitting (not run)"),
    Param("trailFluxErr",  ["null", "float"],  "Uncertainty in trailFlux (stub) [nJy]",
                    NOT_USED, "trailed-source fitting (not run)"),
    Param("trailLength",   ["null", "float"],  "Trail length (stub) [arcsec]",
                    NOT_USED, "trailed-source fitting (not run)"),
    Param("trailAngle",    ["null", "float"],  "Trail angle (stub) [deg]",
                    NOT_USED, "trailed-source fitting (not run)"),

    # --- Dipole fit (all stubs) -----------------------------------------------
    # Unsure if we will have these in v1
    Param("dipoleMeanFlux", ["null", "float"], "Dipole mean flux (stub) [nJy]",
                    NOT_USED, "dipole analysis (not run)"),
    Param("dipoleFluxErr", ["null", "float"],  "Uncertainty in dipoleMeanFlux (stub) [nJy]",
                    NOT_USED, "dipole analysis (not run)"),
    Param("dipoleLength",  ["null", "float"],  "Dipole separation (stub) [arcsec]",
                    NOT_USED, "dipole analysis (not run)"),
    Param("dipoleAngle",   ["null", "float"],  "Dipole orientation (stub) [deg]",
                    NOT_USED, "dipole analysis (not run)"),

    # --- Shape moments ---------------------------------------------------------
    # SExtractor's windowed second moments on the difference image, as stored (rapid_docs
    # decision-second-moments); null for a detection stored before xsources kept them.
    # TODO: evaluate arcsec^2 on the sky's axes instead of pixel^2 on the detector's.
    Param("ixx",           ["null", "float"],  "Windowed second moment of the source along the "
                    "detector's x axis (X2WIN_IMAGE); null if not stored [pixel^2]",
                    IMPLEMENTED, "xsources.x2win", attr="ixx"),
    Param("iyy",           ["null", "float"],  "Windowed second moment of the source along the "
                    "detector's y axis (Y2WIN_IMAGE); null if not stored [pixel^2]",
                    IMPLEMENTED, "xsources.y2win", attr="iyy"),
    Param("ixy",           ["null", "float"],  "Windowed cross moment of the source in the "
                    "detector's x and y (XYWIN_IMAGE); null if not stored [pixel^2]",
                    IMPLEMENTED, "xsources.xywin", attr="ixy"),
    # stubs: SExtractor measures no uncertainty on the moments
    Param("ixxErr",        ["null", "float"],  "Uncertainty in ixx (stub) [pixel^2]",
                    STUB, "not measured"),
    Param("iyyErr",        ["null", "float"],  "Uncertainty in iyy (stub) [pixel^2]",
                    STUB, "not measured"),
    Param("ixyErr",        ["null", "float"],  "Uncertainty in ixy (stub) [pixel^2]",
                    STUB, "not measured"),

    # --- Flags -----------------------------------------------------------------
    Param("psfFitFlags",   "long",             "Bitmask of PhotUtils PSFPhotometry fit-condition flags; "
                                                "bit definitions follow the photutils version used by the pipeline",
                    IMPLEMENTED, "sources.flags (PhotUtils PSFPhotometry bitmask)", attr="flags"),
    Param("pixelFlags_saturated", ["null", "boolean"], "Source has saturated pixels (stub)",
                    STUB, "pixel-mask analysis (not run)"),
    Param("pixelFlags_bad",       ["null", "boolean"], "Source has bad pixels (stub)",
                    STUB, "pixel-mask analysis (not run)"),
    Param("pixelFlags_edge",      ["null", "boolean"], "Source is near detector edge (stub)",
                    STUB, "pixel-mask analysis (not run)"),
    Param("pixelFlags_cr",        ["null", "boolean"], "Source has cosmic ray pixels (stub)",
                    STUB, "pixel-mask analysis (not run)"),
    Param("centroid_flag", ["null", "boolean"], "Centroid measurement failed (position outside image, "
                                                "at a fit bound, or non-finite)",
                    IMPLEMENTED, "derived from sources.flags (PhotUtils bits 2|32|512)",
                    getter=lambda d: bool(d.flags & _CENTROID_FAIL_BITS)),
    Param("apFlux_flag",   ["null", "boolean"], "Aperture flux measurement failed (stub)",
                    STUB, "may fold into flags bitmask (spreadsheet: 'flags dict?')"),
    Param("psfFlux_flag",  ["null", "boolean"], "PSF flux measurement failed (non-positive or non-finite "
                                                "flux, non-convergence, or missing covariance)",
                    IMPLEMENTED, "derived from sources.flags (PhotUtils bits 4|8|16|1024)",
                    getter=lambda d: bool(d.flags & _PSFFLUX_FAIL_BITS)),
    Param("scienceFlux_flag",  ["null", "boolean"], "Science flux measurement failed (stub)",
                    STUB, "may fold into flags bitmask (spreadsheet: 'flags dict?')"),
    Param("refFlux_flag",  ["null", "boolean"], "Reference flux measurement failed (stub)",
                    STUB, "may fold into flags bitmask (spreadsheet: 'flags dict?')"),
    Param("isSSCandidate", ["null", "boolean"], "Suspected solar system object: a known SS object is predicted "
                                                "within SS_CANDIDATE_SEP_ARCSEC of this source (see ssMatches); "
                                                "null if association was not run for this detection",
                    IMPLEMENTED, "computed: KONA predictions within providers.SS_CANDIDATE_SEP_ARCSEC",
                    attr="is_ss_candidate"), #TODO: tune the separation cut

    # --- The reference this detection was made against (moved from diaObject, which is
    # filter-independent while a reference is per field and filter, 2026-11-16) ---
    Param("firstRefMjd",   ["null", "double"],  "Start MJD of the earliest exposure, among those coadded into the "
                                                "reference image this detection was made against, whose footprint "
                                                "holds this position; null if none does (UTC scale) [MJD]",
                    IMPLEMENTED, "the packet stage: refimimages of the reference the difference job named, "
                                 "joined to l2files (mjdobs and corners)", attr="first_ref_mjd"),
    Param("lastRefMjd",    ["null", "double"],  "Start MJD of the latest exposure, among those coadded into the "
                                                "reference image this detection was made against, whose footprint "
                                                "holds this position; null if none does (UTC scale) [MJD]",
                    IMPLEMENTED, "the packet stage: refimimages of the reference the difference job named, "
                                 "joined to l2files (mjdobs and corners)", attr="last_ref_mjd"),
    Param("refMayContainObject", ["null", "boolean"], "true if the object was first detected at or before lastRefMjd, "
                                                      "so its light may be in the template; a date comparison, not a "
                                                      "measurement (stub)",
                    STUB, "left unfilled until the team agrees it would be read correctly (2026-11-24); "
                          "would be computed at assembly from the object's detections and lastRefMjd"),

    # --- Roman-specific identifiers & tiling ------------------------------------
    Param("field",         "int",              "Roman field identifier",
                    IMPLEMENTED, "sources.field"),
    Param("hp6",           "int",              "HEALPix index at nside=64 (order 6)",
                    IMPLEMENTED, "sources.hp6"),
    Param("hp9",           "int",              "HEALPix index at nside=512 (order 9)",
                    IMPLEMENTED, "sources.hp9"),
    Param("pid",           "long",             "Processing ID for science image",
                    IMPLEMENTED, "sources.pid"),

    # Roman observation ID hierarchy (meta.observation in the L2 ASDF files):
    # program > plan > pass > segment > observation > visit > exposure.
    # Registered at L2 ingest into the Exposures table since 2026-10-15
    # (migration 20261015); null for exposures ingested before that, and for
    # simulations the program is a negative number keyed in the Surveys table.
    Param("observation_id", ["null", "string"], "Roman observation ID: concatenated observation hierarchy "
                                                "including the exposure counter; uniquely identifies the "
                                                "Roman exposure",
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
    Param("visit",         ["null", "int"],    "Roman visit number; a visit groups multiple exposures, so "
                                                "this is NOT a per-image identifier -- use expId or "
                                                "observation_id for that",
                    IMPLEMENTED, "exposures.visit", attr="visit"),
    Param("exposure",      ["null", "int"],    "Roman exposure counter within the visit",
                    IMPLEMENTED, "exposures.exposure", attr="exposure"), #TODO: name something else?
    Param("survey",        ["null", "string"], "Survey title of the program (null when the program is "
                                                "not yet in the Surveys table)",
                    IMPLEMENTED, "surveys.program_title via exposures.program_id", attr="survey"),
)


# ---------------------------------------------------------------------------
# diaForcedSource -- built from providers.ForcedPhot
# ---------------------------------------------------------------------------

DIA_FORCED_SOURCE_PARAMS = (
    # --- Identifiers & associations ---
    Param("diaForcedSourceId", "long",            "Unique identifier for this forced source measurement",
                        IMPLEMENTED, "forced_phot: 63-bit hash of (rid, aid, position used); "
                                     "a re-run at a new position is a new measurement", attr="forced_id"),
    Param("diaObjectId",       "long",            "Associated diaObject identifier",
                        IMPLEMENTED, "astroobjects.aid (the position the photometry was forced at)", attr="aid"),
    Param("expId",             "long",            "RAPID-assigned exposure identifier",
                        IMPLEMENTED, "diffimages.expid of the measured epoch", attr="expid"),
    Param("detector",          "int",             "Detector (SCA) number",
                        IMPLEMENTED, "diffimages.sca of the measured epoch", attr="sca"),

    # --- Position ---
    Param("ra",                "double",          "Right ascension of forced measurement position; ICRS [deg]",
                        IMPLEMENTED, "astroobjects.ra0, the object's initial sky position (first detection)"),
    Param("dec",               "double",          "Declination of forced measurement position; ICRS [deg]",
                        IMPLEMENTED, "astroobjects.dec0, the object's initial sky position (first detection)"),

    # --- Photometry ---
    Param("band",              ["null", "string"], "Filter band name",
                        IMPLEMENTED, "filters.filter of the measured epoch"),
    Param("psfFlux",           ["null", "float"], "Forced PSF flux on difference image [nJy]",
                        IMPLEMENTED, "forced_phot.psfphot on the difference image, in nJy by zeroPoint and "
                                     "pixelAreaFactor", attr="flux"),
    Param("psfFluxErr",        ["null", "float"], "Uncertainty in psfFlux [nJy]",
                        IMPLEMENTED, "forced_phot.psfphot, calibrated as psfFlux", attr="fluxerr"),
    # TODO: drop "(stub)" from the two doc strings below at the next schema
    # version bump; the wording is baked into the checked-in .avsc files.
    Param("scienceFlux",       ["null", "float"], "Forced PSF flux on science image (stub) [nJy]",
                        IMPLEMENTED, "forced_phot.psfphot on the background-subtracted science image, "
                                     "calibrated as psfFlux", attr="science_flux"),
    Param("scienceFluxErr",    ["null", "float"], "Uncertainty in scienceFlux (stub) [nJy]",
                        IMPLEMENTED, "forced_phot.psfphot, calibrated as psfFlux",
                        attr="science_fluxerr"),
    Param("zeroPoint",         ["null", "float"], "AB zero point of the image the fluxes were measured on: "
                                                  "the magnitude of 1 DN/s [mag]",
                        IMPLEMENTED, "l2files.zptmag of the measured image's L2 file", attr="zptmag"),
    Param("pixelAreaFactor",   ["null", "float"], "Pixel area map value at the measured position, a factor in "
                                                  "the fluxes; null when the image has no map",
                        IMPLEMENTED, "the L2 file's CRDS area reference (l2files.pixel_area_map), interpolated "
                                     "at the forced position", attr="pixel_area_factor"),
    # TODO (2026-09-29): decide where the forced-position reference flux lives.
    # Not here for now. It is one number per object per band (per reference
    # version), so the natural home is the diaObject record; the case for
    # repeating it in every diaForcedSource is that consumers of forced
    # photometry want difference, science and reference flux side by side
    # (Rubin instead carries templateFlux on DiaSource, measured at the
    # DiaObject position). Either way it must be measured at the frozen
    # forced-photometry position, not the detection position.

    # --- Time ---
    Param("midpointMjd",    "double",          "Mid-observation time of the measured exposure, as its L2 file gives it (UTC scale) [MJD]",
                        IMPLEMENTED, "forced.mjdmid, the measured image's l2files.mjdmid; a row without "
                        "one: mjdobs + exptime / 2", getter=_midpoint),
    Param("timeProcessedMjd", "double",        "Time measurement was processed (UTC scale) [MJD]",
                        IMPLEMENTED, "time the chip's forced-photometry run started", attr="time_proc"),
    Param("timeWithdrawnMjd", ["null", "double"], "Time measurement was withdrawn (UTC scale) [MJD]",
                        NOT_USED, "alert-withdrawal mechanism (not designed)"),
)


# ---------------------------------------------------------------------------
# diaObject -- built from providers.ObjectRecord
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
    Param("ra0",            "double",           "First measured right ascension of object centroid; ICRS [deg]",
                        IMPLEMENTED, "astroobjects_<field>.ra0",  attr="ra0"),
    Param("dec0",           "double",           "First measured declination of object centroid; ICRS [deg]",
                        IMPLEMENTED, "astroobjects_<field>.dec0", attr="dec0"),
    Param("meanRa",            ["null", "double"], "Mean right ascension of object centroid; ICRS [deg]",
                        IMPLEMENTED, "the object's position sums over its members (the same as raSigma's)",
                        attr="meanra"),
    Param("meanDec",           ["null", "double"], "Mean declination of object centroid; ICRS [deg]",
                        IMPLEMENTED, "the object's position sums over its members (the same as decSigma's)",
                        attr="meandec"),
    Param("raSigma",         ["null", "float"],  "Standard deviation of associated right ascensions [deg]",
                        IMPLEMENTED, "astroobjectsmeta_<field>.stdevra (null until statistics run)", attr="stdevra"),
    Param("decSigma",        ["null", "float"],  "Standard deviation of associated declinations [deg]",
                        IMPLEMENTED, "astroobjectsmeta_<field>.stdevdec (null until statistics run)", attr="stdevdec"),

    # --- Source history ----------------------------------------------------
    Param("nDiaSources",   "int",              "Total number of associated DIASources, over the whole history",
                        IMPLEMENTED, "astroobjectsmeta_<field>.nsources, else merges_<field> count", attr="nsources"),
    Param("nDiaCoverage",  ["null", "int"],    "Number of L2 images whose footprint held the object position, "
                                               "over the whole history",
                        IMPLEMENTED, "the packet stage's count over the dataset's official l2files", attr="ncoverage"),
    Param("firstDiaSourceMjd", ["null", "double"], "MJD of earliest associated diaSource (UTC scale) [MJD]",
                        IMPLEMENTED, "computed from source history", attr="first_mjd"),
    Param("lastDiaSourceMjd",  ["null", "double"], "MJD of latest associated diaSource (UTC scale) [MJD]",
                        IMPLEMENTED, "computed from source history", attr="last_mjd"),
    Param("validityStartMjd",  "double",    "Start of validity interval for this object summary (UTC scale) [MJD]",
                        IMPLEMENTED, "triggering source mjdobs", attr="validity_mjd"),

    # --- Photometric redshift (stubs, 2026-11-16) -------------------------------
    Param("photoZ",        ["null", "float"],  "Photometric redshift of the object or its host (stub)",
                        STUB, "not yet computed; a host's catalog redshift ships in nedMatches/lvsMatches"),
    Param("photoZErr",     ["null", "float"],  "Uncertainty of photoZ (stub)",
                        STUB, "not yet computed"),

    # --- Per-filter flux statistics over the detections up to the trigger ----
) + _per_filter_flux_params()


# ---------------------------------------------------------------------------
# ssMatch -- known solar system object predicted near the triggering source,
# built from providers.SSMatch (KONA per-visit predictions, associated at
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
    Param("predVMag",      ["null", "float"],  "Predicted V-band magnitude from MPC H/G photometric parameters; "
                                               "null when the object has no catalogued H [mag]",
                        IMPLEMENTED, _SS_SRC, attr="predvmag"),
)


# ---------------------------------------------------------------------------
# refMatch -- reference-image catalog source near the triggering source,
# built from providers.RefMatch (per-field mosaic SExtractor catalog, matched
# at alert-assembly time; see the cross-match section of providers.py).
#
# Match-record envelope convention (enforced by produce._validate_registry):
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
    Param("classStar",     "float",            "SExtractor CLASS_STAR star/galaxy score (1 = point-like); the "
                                               "star/galaxy array split uses providers.REFCAT_STAR_MIN_CLASS, "
                                               "recorded here so consumers can re-cut",
                        IMPLEMENTED, _REF_SRC, attr="class_star"),
    Param("flags",         "int",              "SExtractor extraction FLAGS bitmask of the reference source "
                                               "(2 = blended, 4 = saturated, ...)",
                        IMPLEMENTED, _REF_SRC),
    Param("magAuto",       ["null", "float"],  "Kron-like automatic-aperture magnitude MAG_AUTO (AB, on the "
                                               "reference image's MAGZP); null when the measurement failed [mag]",
                        IMPLEMENTED, _REF_SRC, attr="mag_auto"),
    Param("magErrAuto",    ["null", "float"],  "Uncertainty in magAuto; null with magAuto [mag]",
                        IMPLEMENTED, _REF_SRC, attr="mag_err_auto"),
    Param("elong",         ["null", "float"],  "SExtractor ELONGATION (major/minor axis ratio)",
                        IMPLEMENTED, _REF_SRC),
    Param("fwhm",          ["null", "float"],  "FWHM assuming a Gaussian core (FWHM_IMAGE) [arcsec]",
                        IMPLEMENTED, _REF_SRC),
    Param("halfLightRadius", ["null", "float"], "Radius enclosing half of the source flux (FLUX_RADIUS at "
                                               "fraction 0.5); with magAuto, supports size-normalized host "
                                               "separations [arcsec]",
                        IMPLEMENTED, _REF_SRC, attr="half_light_radius"),
    Param("kronRadius",    ["null", "float"],  "Kron aperture scale factor (KRON_RADIUS, dimensionless; "
                                               "multiplies the profile's A_IMAGE per SExtractor convention)",
                        IMPLEMENTED, _REF_SRC, attr="kron_radius"),
)


# ---------------------------------------------------------------------------
# nedMatch -- NED (NASA/IPAC Extragalactic Database) object near the
# triggering source, built from providers.NedMatch. Follows the same
# *Match envelope as refMatch above.
#
# Only objects passing providers.select_host_candidates() are matched, so
# these are candidate host galaxies rather than every NED entry near the
# position -- see that function for the selection and why it exists. Each
# match carries its own `type` so consumers can re-cut.
# ---------------------------------------------------------------------------

_NED_SRC = ("computed at assembly from NED, restricted to candidate host "
            "galaxies (providers.select_host_candidates)")

NED_MATCH_PARAMS = (
    Param("prefName",      "string",           "NED preferred object name; the key for any NED lookup "
                                               "(NED has no stable numeric object id in this product)",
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
    Param("type",          ["null", "string"], "NED preferred object type (G, GPair, QSO, ...); null when NED "
                                               "has not classified the entry.",
                        IMPLEMENTED, _NED_SRC, attr="ptype"),
    Param("z",             ["null", "float"],  "NED preferred redshift; null when NED has none. Frame is as "
                                               "published (assumed heliocentric, not CMB-corrected -- NED does "
                                               "not document this); check zFlag before using",
                        IMPLEMENTED, _NED_SRC),
    Param("zUnc",          ["null", "float"],  "Uncertainty in z; null when NED gives none",
                        IMPLEMENTED, _NED_SRC, attr="zunc"),
    Param("zFlag",         ["null", "string"], "NED redshift code: technique (S = spectroscopic, P = "
                                               "photometric, M = modelled) + 2-char method + optional '?' "
                                               "(uncertain), e.g. 'SLS'. Require zFlag[0] == 'S' for a secure "
                                               "host redshift; without this z is not interpretable",
                        IMPLEMENTED, _NED_SRC, attr="zflag"),
)


# ---------------------------------------------------------------------------
# lvsMatch -- NED-LVS (Local Volume Sample) galaxy near the triggering
# source, built from providers.LvsMatch. Same *Match envelope as nedMatch;
# prefName is the same NED preferred name, so the two arrays join by it.
#
# NED-LVS is NED's vetted galaxy sample within 1000 Mpc, carrying what the
# object directory lacks: adopted distances, angular diameters, photometry,
# SFR and stellar mass (Cook et al. 2023, DOI 10.26132/NED8). Every row is a
# galaxy, so there is no host-candidate selection. Types follow the source
# precision (E = float, D = double); every emitted measurement carries its
# uncertainty; the two quality flags keep NED-LVS's polarity (True = bad).
# ---------------------------------------------------------------------------

_LVS_SRC = "computed at assembly from the local NED-LVS table (providers.match_lvscat)"

LVS_MATCH_PARAMS = (
    Param("prefName",      "string",           "NED preferred object name (NED-LVS objname); the same name as "
                                               "nedMatch.prefName, so the two arrays join by it",
                        IMPLEMENTED, _LVS_SRC, attr="prefname"),
    Param("ra",            "double",           "Right ascension of the galaxy; ICRS [deg]",
                        IMPLEMENTED, _LVS_SRC),
    Param("dec",           "double",           "Declination of the galaxy; ICRS [deg]",
                        IMPLEMENTED, _LVS_SRC),
    Param("sep",           "float",            "Angular separation from the triggering source position [arcsec]",
                        IMPLEMENTED, _LVS_SRC),
    Param("pa",            "float",            "Position angle from the triggering source to the galaxy, "
                                               "East of North [deg]",
                        IMPLEMENTED, _LVS_SRC),
    Param("objType",       ["null", "string"], "NED preferred object type (G, GPair, ...)",
                        IMPLEMENTED, _LVS_SRC, attr="objtype"),
    Param("z",             ["null", "float"],  "NED-LVS fiducial redshift, heliocentric; null when none",
                        IMPLEMENTED, _LVS_SRC),
    Param("zUnc",          ["null", "float"],  "Uncertainty in z; null when unpublished",
                        IMPLEMENTED, _LVS_SRC, attr="z_unc"),
    Param("zTech",         ["null", "string"], "How z was measured: SPEC, PHOT, UNKN, INFD (inferred) or MOD "
                                               "(modelled); the redshift-quality handle",
                        IMPLEMENTED, _LVS_SRC, attr="z_tech"),
    Param("zQual",         "boolean",          "NED-LVS redshift quality flag: True = flagged UNRELIABLE "
                                               "(NED-LVS polarity, kept as published)",
                        IMPLEMENTED, _LVS_SRC, attr="z_qual"),
    Param("distMpc",       ["null", "float"],  "The distance NED-LVS adopts for this galaxy [Mpc]",
                        IMPLEMENTED, _LVS_SRC, attr="DistMpc"),
    Param("distMpcUnc",    ["null", "float"],  "Uncertainty in distMpc [Mpc]",
                        IMPLEMENTED, _LVS_SRC, attr="DistMpc_unc"),
    Param("distMethod",    ["null", "string"], "Which measurement distMpc came from: 'Redshift' (from z; 99% "
                                               "of galaxies) or 'zIndependent' (a NED-D measurement -- "
                                               "Cepheids, TRGB, SNe Ia, ...; distMpc is then that value)",
                        IMPLEMENTED, _LVS_SRC, attr="DistMpc_method"),
    Param("diam",          ["null", "float"],  "Angular major-axis diameter 2a; null when NED-LVS has no "
                                               "fiducial diameter (~19% of galaxies) [arcsec]",
                        IMPLEMENTED, _LVS_SRC, attr="Diam"),
    Param("diamBA",        ["null", "float"],  "Minor-to-major axis ratio of the diameter ellipse",
                        IMPLEMENTED, _LVS_SRC, attr="Diam_ba"),
    Param("diamPA",        ["null", "float"],  "Position angle of the diameter ellipse, East of North [deg]",
                        IMPLEMENTED, _LVS_SRC, attr="Diam_pa"),
    Param("diamQual",      "boolean",          "NED-LVS diameter quality flag: True = flagged HIGHLY UNCERTAIN "
                                               "(NED-LVS polarity, kept as published)",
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
# Built from providers.GaiaMatch (match_gaiacat over the local 28-column
# copy of LINCC's Gaia DR3 HATS catalog). Gaia reaches G ~ 21, so most
# Roman detections match nothing; a match says "a known star (or quasar /
# galaxy candidate) sits here", with its motion, brightness, variability
# and non-single-star flags. Positions are PROPAGATED by proper motion to
# the detection's epoch before matching, and ra/dec/sep/pa are at that
# epoch. Types follow the source precision (float32 columns -> float;
# ra/dec double).
# ---------------------------------------------------------------------------

_GAIA_SRC = "computed at assembly from the local Gaia DR3 copy (providers.match_gaiacat)"

GAIA_MATCH_PARAMS = (
    Param("sourceId",      "long",             "Gaia DR3 source_id (stable within DR3; changes between releases)",
                        IMPLEMENTED, _GAIA_SRC, attr="source_id"),
    Param("ra",            "double",           "Right ascension of the source PROPAGATED by proper motion to the "
                                               "triggering source's epoch (mjdobs); ICRS [deg]",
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
    Param("pmRA",          ["null", "float"],  "Proper motion in right ascension, pmra*cos(dec) [mas/yr]",
                        IMPLEMENTED, _GAIA_SRC, attr="pmra"),
    Param("pmDec",         ["null", "float"],  "Proper motion in declination [mas/yr]",
                        IMPLEMENTED, _GAIA_SRC, attr="pmdec"),
    Param("parallax",      ["null", "float"],  "Parallax [mas]",
                        IMPLEMENTED, _GAIA_SRC),
    Param("parallaxUnc",   ["null", "float"],  "Uncertainty in parallax [mas]",
                        IMPLEMENTED, _GAIA_SRC, attr="parallax_error"),
    Param("ruwe",          ["null", "float"],  "Renormalised unit weight error of the astrometric fit; > 1.4 "
                                               "suggests a poor single-star fit (binary, blend)",
                        IMPLEMENTED, _GAIA_SRC),
    Param("magG",          ["null", "float"],  "Mean G magnitude, Vega [mag]",
                        IMPLEMENTED, _GAIA_SRC, attr="phot_g_mean_mag"),
    Param("magBP",         ["null", "float"],  "Mean integrated BP magnitude, Vega [mag]",
                        IMPLEMENTED, _GAIA_SRC, attr="phot_bp_mean_mag"),
    Param("magRP",         ["null", "float"],  "Mean integrated RP magnitude, Vega [mag]",
                        IMPLEMENTED, _GAIA_SRC, attr="phot_rp_mean_mag"),
    Param("bpRp",          ["null", "float"],  "BP - RP colour [mag]",
                        IMPLEMENTED, _GAIA_SRC, attr="bp_rp"),
    Param("fluxOverErrG",  ["null", "float"],  "Mean G flux divided by its error; low values at a given "
                                               "magnitude indicate variability",
                        IMPLEMENTED, _GAIA_SRC, attr="phot_g_mean_flux_over_error"),
    Param("variable",      "boolean",          "True if Gaia's variability analysis classified the source as "
                                               "VARIABLE (phot_variable_flag); False also when not analysed",
                        IMPLEMENTED, _GAIA_SRC, attr="phot_variable_flag"),
    Param("nonSingleStar", "int",              "Gaia non_single_star bit flags: 0 none, 1 astrometric binary, "
                                               "2 spectroscopic binary, 4 eclipsing binary",
                        IMPLEMENTED, _GAIA_SRC, attr="non_single_star"),
    Param("inQsoCandidates",    "boolean",     "True if the source is in Gaia's quasar-candidates table",
                        IMPLEMENTED, _GAIA_SRC, attr="in_qso_candidates"),
    Param("inGalaxyCandidates", "boolean",     "True if the source is in Gaia's galaxy-candidates table",
                        IMPLEMENTED, _GAIA_SRC, attr="in_galaxy_candidates"),
    Param("probStar",      ["null", "float"],  "DSC combined-model probability that the source is a star",
                        IMPLEMENTED, _GAIA_SRC, attr="classprob_dsc_combmod_star"),
    Param("probGalaxy",    ["null", "float"],  "DSC combined-model probability that the source is a galaxy",
                        IMPLEMENTED, _GAIA_SRC, attr="classprob_dsc_combmod_galaxy"),
    Param("probQuasar",    ["null", "float"],  "DSC combined-model probability that the source is a quasar",
                        IMPLEMENTED, _GAIA_SRC, attr="classprob_dsc_combmod_quasar"),
    Param("duplicatedSource", "boolean",       "True if Gaia removed another source within ~2 arcsec during "
                                               "processing (possible blend or duplicate)",
                        IMPLEMENTED, _GAIA_SRC, attr="duplicated_source"),
    Param("ipdFracMultiPeak", "int",           "Percentage of Gaia image windows with more than one peak; high "
                                               "values indicate a blend or resolved pair",
                        IMPLEMENTED, _GAIA_SRC, attr="ipd_frac_multi_peak"),
)


# ---------------------------------------------------------------------------
# alert (top level) -- structural params, filled by produce.assemble_alert(),
# ---------------------------------------------------------------------------

ALERT_PARAMS = (
    # --- Provenance ---------------------------------------------------------
    Param("schemaVersion",  ["null", "string"], "Version of the alert schema used to serialize this packet",
                        IMPLEMENTED, "param_registry.VERSION (set in produce.py)"),
    Param("pipelineVersion", ["null", "string"], "Version of the RAPID pipeline that produced this alert (stub)",
                        STUB, "pipeline build/release identifier (not plumbed through)"),

    # --- Triggering source detection --------------------------------------------
    Param("diaSourceId",    "long",           "Identifier for the triggering diaSource: "
                                              + _DIA_SOURCE_ID_DECODING,
                        IMPLEMENTED, "produce.assemble_alert(), by dia_source_id()"),
    Param("diaSource",      "@diaSource",     "Triggering source detection",
                        IMPLEMENTED, "produce.assemble_alert()"),

    # --- Object history ------------------------------------------------------
    Param("prvDiaSources",      ["null", {"type": "array", "items": "@diaSource"}],
                                "Previous detections of the same object",
                        IMPLEMENTED, "produce.assemble_alert()"),
    Param("diaObject",          ["null", "@diaObject"],  "Summary object record",
                        IMPLEMENTED, "produce.assemble_alert()"),
    Param("prvDiaForcedSources", ["null", {"type": "array", "items": "@diaForcedSource"}],
                                 "Forced photometry history at the object position",
                        IMPLEMENTED, _FP),

    # --- Solar system -----------------------------------------------------------
    Param("ssMatches",          ["null", {"type": "array", "items": "@ssMatch"}],
                                "Nearest known solar system objects (max 3) within the cutout radius "
                                "(SS_MATCH_RADIUS_ARCSEC, ~7 arcsec) of the triggering source; "
                                "null if association was not run, empty if none found",
                        IMPLEMENTED, "produce.assemble_alert() via provider.get_ss_matches()"),

    # --- Reference-catalog cross-match -------------------------------------------
    Param("refStarMatches",     ["null", {"type": "array", "items": "@refMatch"}],
                                "Nearest star-classified reference-catalog sources (max 3, nearest "
                                "first) within REF_MATCH_RADIUS_ARCSEC of the triggering source; "
                                "null if matching was not run (catalog unavailable), empty if none "
                                "within the radius; a full array (3) means the neighborhood may "
                                "extend beyond what is reported (crowding)",
                        IMPLEMENTED, "produce.assemble_alert() via provider.get_ref_matches()"),
    Param("refGalaxyMatches",   ["null", {"type": "array", "items": "@refMatch"}],
                                "Nearest galaxy-classified reference-catalog sources (max 3, nearest "
                                "first) within REF_MATCH_RADIUS_ARCSEC of the triggering source; "
                                "null/empty semantics as refStarMatches",
                        IMPLEMENTED, "produce.assemble_alert() via provider.get_ref_matches()"),

    # --- External-catalog cross-match ---------------------------------------------
    Param("nedMatches",         ["null", {"type": "array", "items": "@nedMatch"}],
                                "Nearest NED candidate host galaxies (max 3, nearest first) within "
                                "NED_MATCH_RADIUS_ARCSEC of the triggering source; null if matching "
                                "was not run (disabled, or NED unavailable/unreachable), empty if "
                                "none within the radius; a full array (3) means the neighborhood may "
                                "extend beyond what is reported. Restricted to host candidates by "
                                "providers.select_host_candidates -- an unrestricted NED match is "
                                "~98% non-galaxy at this depth",
                        IMPLEMENTED, "produce.assemble_alert() via provider.get_ned_matches()"),
    Param("lvsMatches",         ["null", {"type": "array", "items": "@lvsMatch"}],
                                "Nearest NED-LVS galaxies (max 3, nearest first) within "
                                "LVS_MATCH_RADIUS_ARCSEC (30 arcsec) of the triggering source -- NED's "
                                "vetted local-volume sample (D < 1000 Mpc) with distances, angular "
                                "diameters, photometry, SFR and stellar mass; null if matching was "
                                "not run (disabled, or the table unavailable), empty if none within "
                                "the radius; a full array (3) means the neighborhood may extend "
                                "beyond what is reported. Joins to nedMatches by prefName",
                        IMPLEMENTED, "produce.assemble_alert() via provider.get_lvs_matches()"),
    Param("gaiaMatches",        ["null", {"type": "array", "items": "@gaiaMatch"}],
                                "Nearest Gaia DR3 sources (max 3, nearest first) within "
                                "GAIA_MATCH_RADIUS_ARCSEC (1 arcsec) of the triggering source, with "
                                "catalog positions propagated by proper motion to its epoch -- a "
                                "known-star veto and variable/non-single-star tag (Gaia reaches "
                                "G ~ 21, so most detections match nothing); null if matching was "
                                "not run (disabled, or the copy unavailable), empty if none within "
                                "the radius. In the bulge the chance-coincidence rate at 1 arcsec is "
                                "~0.3 per detection: cut on sep",
                        IMPLEMENTED, "produce.assemble_alert() via provider.get_gaia_matches()"),

    # --- Image cutouts ----------------------------------------------------------
    Param("cutoutDifference",   ["null", "bytes"],   "RICE-compressed FITS cutout of difference image: an empty primary HDU and the image as a "
                                                     "tile-compressed extension (HDU 1), as fpack writes; lossy, pixels quantized to a "
                                                     "quarter of the background noise",
                        IMPLEMENTED, "provider get_cutouts()"),
    Param("cutoutScience",      ["null", "bytes"],   "RICE-compressed FITS cutout of science image: an empty primary HDU and the image as a "
                                                     "tile-compressed extension (HDU 1), as fpack writes; lossy, pixels quantized to a "
                                                     "quarter of the background noise",
                        IMPLEMENTED, "provider get_cutouts()"),
    Param("cutoutReference",     ["null", "bytes"],   "RICE-compressed FITS cutout of reference image: an empty primary HDU and the image as a "
                                                     "tile-compressed extension (HDU 1), as fpack writes; lossy, pixels quantized to a "
                                                     "quarter of the background noise",
                        IMPLEMENTED, "provider get_cutouts()"),

    # --- Observation metadata (all stubs) ----------------------------------------
    Param("observation_reason", ["null", "string"],     "Reason for observation (e.g. survey, ToO)",
                        STUB, "observation metadata (not propagated in pipeline)"),
    Param("target_name",        ["null", "string"],     "Target name if targeted observation",
                        STUB, "observation metadata (not propagated in pipeline)"),
)


# ---------------------------------------------------------------------------
# Record registry, in Avro dependency order (referenced records first)
# ---------------------------------------------------------------------------

RECORDS = (
    Record("diaSource",       "Individual source detection on a difference image",       DIA_SOURCE_PARAMS),
    Record("diaForcedSource", "Forced photometry measurement at a diaObject position",   DIA_FORCED_SOURCE_PARAMS),
    Record("diaObject",       "Astronomical object derived from DIASources",             DIA_OBJECT_PARAMS),
    Record("ssMatch",         "Known solar system object predicted near the triggering source (stub)", SS_MATCH_PARAMS),
    Record("refMatch",        "Reference-image catalog source near the triggering source",             REF_MATCH_PARAMS),
    Record("nedMatch",        "NED candidate host galaxy near the triggering source",                  NED_MATCH_PARAMS),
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
