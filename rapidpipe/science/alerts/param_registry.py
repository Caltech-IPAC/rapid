# ported-from: alerts/param_registry.py @ 883e3876
"""The alert schema's parameter registry: every record and field of the alert, declared once.

Source: `origin/dev`'s ``alerts/param_registry.py`` (Emily Everetts, 07/2026),
schema 00.07; its machinery (``Param``, ``Record``, ``Status``, the report) is
`dev`'s, and the declarations are schema 00.10's. The `.avsc` files it describes are written from this
registry by ``python -m rapidpipe.science.alerts.gen_schema`` (`dev`'s
``gen_schema.py``) into this package's ``schema/<major>/<minor>/``;
:func:`rapidpipe.science.alerts.assemble.load_schema` refuses a set that
differs from the registry.

Rules for a field (schema 00.10). An outside reader gets only the `.avsc`
files, so a description is the whole of what a consumer knows:

1. camelCase names, no underscores; ``Ra`` and ``Dec`` inside a name.
2. An uncertainty is ``<name>Err``, and ``<name>`` is in the same record.
3. A time is an MJD (UTC) named ``...Mjd``; an exposure's time is its
   midpoint.
4. A boolean is named for what is true. A catalogue's column keeps the
   catalogue's name, camelCased.
5. A description gives the unit in ``[...]``, a magnitude's system, an
   identifier's scope, and each code or bit the value can hold.
6. No field repeats another or is a fixed function of others in the packet.
7. A field the pipeline cannot fill is a ``# Future:`` comment here, not a
   field sent null. Missing input is sent null, never as 0 or false.
8. A rename, a type change, a change in what a value means, or a change to
   a radius, cap, window or class split named in a description is a new
   VERSION in a new schema directory. Only wording changes in place.
9. Conventions every record shares are in the ``alert`` record's doc.

`dev`'s original header follows, as `dev` wrote it. In the rebuild its
``produce.py`` is :mod:`rapidpipe.science.alerts.assemble` and its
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

VERSION = "00.10"

# Keep for type checking and function hints
AvroType: TypeAlias = str | list["AvroType"] | dict[str, Any]

ROMAN_FILTERS = ["F062", "F087", "F106", "F129", "F146", "F158", "F184", "F213"]


class Status(Enum):
    """Implementation status of a param, enforced by produce.py.

    IMPLEMENTED
        Value is read from the normalized record; an error or a None in a
        non-nullable param raises instead of serializing null.
    STUB
        Always serialized as null, even if attr/getter is staged. Schema
        00.10 declares none (rule 7).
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


def _midpoint(record) -> float:
    return midpoint_mjd(record.mjdobs, getattr(record, "exptime", None), getattr(record, "mjdmid", None))


def roman_band(band: str | None) -> str | None:
    """A filter under Roman's name: ``W146`` and ``F146`` both give ``F146``."""
    if band is None:
        return None
    name = str(band).strip().upper()
    return RAPID_TO_ROMAN_FILTER_NAMES.get(name, name)


def _signed(attr: str):
    """A getter of a difference-image flux signed as science minus reference.

    A negative source is measured on the negated difference image and
    stored with that image's sign; the wire carries the stored value
    negated once (rapid pull request 713, Emily Everetts). The record keeps
    the stored sign, which ``lightcurve.signed_flux`` signs for itself.
    """
    def get(d):
        value = getattr(d, attr)
        return value if value is None or d.isdiffpos else -value
    return get


#: The ``psfFitFlags`` bits that make a ``psfFlux`` unreliable: non-positive flux on the image
#: fitted, possible non-convergence, no covariance, non-finite flux (photutils), and non-finite
#: flux or uncertainty (``forced.FLAG_NONFINITE``).
PSF_FLUX_UNRELIABLE_BITS = 4 | 8 | 16 | 1024 | 65536

_PSF_FIT_FLAGS_DOC = (
    "Bits: 1 fewer pixels fitted than the fit region, 2 position off the image, "
    "4 non-positive flux on the image fitted (before the sign convention), "
    "8 possible non-convergence, 16 no covariance, 32 a fitted parameter near its bound, "
    "64 no overlap with data, 128 fully masked, 256 too few pixels, 512 non-finite position, "
    "1024 non-finite flux, 2048 non-finite background, 4096 position outside the fit box, "
    "16384 inside a bright reference source's footprint, 65536 non-finite flux or uncertainty")


DIA_SOURCE_PARAMS = (
    # --- Identifiers ---------------------------------------------------------
    Param("diaSourceId",   "long",             "Unique among RAPID diaSources; a reprocessed detection gets a new one",
                    IMPLEMENTED, "xsources (job, xsid), packed by dia_source_id()",
                    getter=lambda d: dia_source_id(d.source_job, d.sid)),
    Param("expId",         "long",             "RAPID's key for the exposure, not a Roman identifier",
                    IMPLEMENTED, "sources.expid",  attr="expid"),
    Param("detector",      "int",              "WFI detector (SCA), 1 to 18",
                    IMPLEMENTED, "sources.sca",    attr="sca"),
    Param("diffImageId",   "long",             "RAPID's key for the difference image",
                    IMPLEMENTED, "sources.pid", attr="pid"),

    # --- Time ----------------------------------------------------------------
    Param("midpointMjd",   "double",           "Exposure midpoint [MJD]",
                    IMPLEMENTED, "l2files.mjdmid (MJD-AVG); a row without one: mjdobs + exptime / 2",
                    getter=_midpoint),
    Param("exposureTime",  ["null", "float"],  "Exposure time [s]",
                    IMPLEMENTED, "exposures.exptime", attr="exptime"),

    # --- Position: SExtractor's windowed centroid and its uncertainties -------
    Param("ra",            "double",           "Right ascension [deg]",
                    IMPLEMENTED, "sources.ra"),
    Param("dec",           "double",           "Declination [deg]",
                    IMPLEMENTED, "sources.dec"),
    Param("raErr",         ["null", "float"],  "Uncertainty in ra as an angle on the sky (cos dec applied) [deg]",
                    IMPLEMENTED, "xsources.errawinworld, errbwinworld, errthetawinworld", attr="raerr"),
    Param("decErr",        ["null", "float"],  "Uncertainty in dec [deg]",
                    IMPLEMENTED, "xsources.errawinworld, errbwinworld, errthetawinworld", attr="decerr"),
    Param("x",             "float",            "Column on the detector [pixel]",
                    IMPLEMENTED, "xsources XWIN_IMAGE less one", attr="xfit"),
    Param("y",             "float",            "Row on the detector [pixel]",
                    IMPLEMENTED, "xsources YWIN_IMAGE less one", attr="yfit"),
    Param("xErr",          ["null", "float"],  "Uncertainty in x [pixel]",
                    IMPLEMENTED, "sqrt(xsources.errx2win)", attr="xerr"),
    Param("yErr",          ["null", "float"],  "Uncertainty in y [pixel]",
                    IMPLEMENTED, "sqrt(xsources.erry2win)", attr="yerr"),

    # --- Photometry ----------------------------------------------------------
    Param("band",          "string",           "Band",
                    IMPLEMENTED, "filters.filter, under Roman's name", getter=lambda d: roman_band(d.band)),
    Param("isNegative",    "boolean",          "Detected on the reference-minus-science image",
                    IMPLEMENTED, "sources.isdiffpos, inverted", getter=lambda d: not d.isdiffpos),
    Param("psfFlux",       ["null", "float"],  "PSF-fit flux on the difference image [nJy]",
                    IMPLEMENTED, "sources.fluxfit, in nJy by zeroPoint and pixelAreaFactor",
                    getter=_signed("fluxfit")),
    Param("psfFluxErr",    ["null", "float"],  "Uncertainty in psfFlux (null if the fit gave none) [nJy]",
                    IMPLEMENTED, "sources.fluxerr, calibrated as psfFlux", attr="fluxerr"),
    Param("apFlux",        ["null", "float"],  "Flux in a 3-pixel-diameter aperture on the difference image, "
                                               "not aperture-corrected [nJy]",
                    IMPLEMENTED, "xsources.fluxap1 (FLUX_APER_1), calibrated as psfFlux",
                    getter=_signed("apflux")),
    Param("apFluxErr",     ["null", "float"],  "Uncertainty in apFlux [nJy]",
                    IMPLEMENTED, "xsources.fluxerrap1 (FLUXERR_APER_1), calibrated as psfFlux", attr="apfluxerr"),
    Param("zeroPoint",     ["null", "float"],  "AB magnitude of 1 DN/s on this image; fluxes are null without it [mag]",
                    IMPLEMENTED, "l2files.zptmag of the difference image's L2 file", attr="zptmag"),
    Param("pixelAreaFactor", ["null", "float"], "Pixel-area factor the fluxes were multiplied by (null=none applied)",
                    IMPLEMENTED, "the L2 file's CRDS area reference, interpolated at (x, y)",
                    attr="pixel_area_factor"),
    # Future: scienceFlux, scienceFluxErr  Forced PSF flux on the science image [nJy]
    # Future: refFlux, refFluxErr          Forced PSF flux on the reference image [nJy]
    # Future: diffImLimMag                 5-sigma limiting AB magnitude of the difference image [mag]

    # --- PSF fit -------------------------------------------------------------
    Param("psfFitFlags",   ["null", "long"],   "Conditions the PSF fit reported (null=no fit attempted, 0=none). "
                                               + _PSF_FIT_FLAGS_DOC
                                               + ". psfFlux is unreliable if any of 4, 8, 16, 1024, 65536 is set",
                    IMPLEMENTED, "sources.flags (photutils 3.1 bits; RAPID's 1 << 14 and 1 << 16)", attr="flags"),
    Param("psfRChi2",      ["null", "float"],  "Reduced chi-square of the PSF fit",
                    IMPLEMENTED, "sources.redchi", attr="redchi"),
    Param("psfCfit",       ["null", "float"],  "photutils cfit: the fit's central-pixel residual over the fitted flux",
                    IMPLEMENTED, "sources.cfit", attr="cfit"),
    Param("psfNdata",      ["null", "int"],    "Pixels used in the PSF fit",
                    IMPLEMENTED, "sources.npixfit", attr="npixfit"),
    # Future: psfQfit                      photutils qfit (xsources has no column)
    # Future: peak                         Peak pixel value [DN/s] (xsources has no column)
    # Future: pixelFlags_saturated, pixelFlags_bad, pixelFlags_edge, pixelFlags_cr
    # Future: apFlux_flag, scienceFlux_flag, refFlux_flag

    # --- Detection shape -----------------------------------------------------
    Param("sharpness",     ["null", "float"],  "DAOFIND sharpness (high=cosmic ray, low=extended)",
                    IMPLEMENTED, "xsources.sharpness"),
    Param("roundness1",    ["null", "float"],  "DAOFIND symmetry roundness, SROUND (0=round)",
                    IMPLEMENTED, "xsources.roundness1"),
    Param("roundness2",    ["null", "float"],  "DAOFIND Gaussian-fit roundness, GROUND (0=round)",
                    IMPLEMENTED, "xsources.roundness2"),
    Param("elongation",    ["null", "float"],  "Windowed major over minor axis (1=round)",
                    IMPLEMENTED, "xsources.awinimage / xsources.bwinimage"),
    Param("ixx",           ["null", "float"],  "Windowed second moment along x [pixel^2]",
                    IMPLEMENTED, "xsources.x2win"),
    Param("iyy",           ["null", "float"],  "Windowed second moment along y [pixel^2]",
                    IMPLEMENTED, "xsources.y2win"),
    Param("ixy",           ["null", "float"],  "Windowed cross moment [pixel^2]",
                    IMPLEMENTED, "xsources.xywin"),
    # Future: ixxErr, iyyErr, ixyErr       (SExtractor measures none)
    # Future: extendedness                 Probability of being extended

    # --- Real/bogus ----------------------------------------------------------
    Param("reliability",   ["null", "float"],  "Real/bogus score, 0 (bogus) to 1 (real)",
                    IMPLEMENTED, "sources.rb", attr="rb"),
    Param("reliabilityThreshold", ["null", "float"], "RAPID's threshold when this alert was assembled: "
                                               "reliability at or above it is called real",
                    IMPLEMENTED, "[packet] rb_threshold", attr="rb_threshold"),
    Param("reliabilityVersion", ["null", "string"], "Real/bogus model identifier recorded when this alert "
                                               "was assembled",
                    IMPLEMENTED, "[packet] rb_version, else the [difference.rubrat] model", attr="rb_version"),

    # --- The reference this detection was made against -------------------------
    Param("firstRefMjd",   ["null", "double"], "Midpoint of the earliest exposure in the reference image "
                                               "that covers this position [MJD]",
                    IMPLEMENTED, "the packet stage: refimimages of the reference, joined to l2files",
                    attr="first_ref_mjd"),
    Param("lastRefMjd",    ["null", "double"], "Midpoint of the latest such exposure [MJD]",
                    IMPLEMENTED, "the packet stage: refimimages of the reference, joined to l2files",
                    attr="last_ref_mjd"),
    # Future: refMayContainObject          Object first detected at or before lastRefMjd (rapid issue 630)

    # --- Roman's identifiers (meta.observation in the L2 file) ------------------
    Param("observationId", ["null", "string"], "Roman's observation ID of the exposure",
                    IMPLEMENTED, "exposures.observation_id", attr="observation_id"),
    Param("program",       ["null", "int"],    "Roman program number (negative=simulation)",
                    IMPLEMENTED, "exposures.program_id", attr="program_id"),
    Param("plan",          ["null", "int"],    "Roman execution plan number within the program",
                    IMPLEMENTED, "exposures.execution_plan", attr="execution_plan"),
    Param("pass",          ["null", "int"],    "Roman pass number within the plan",
                    IMPLEMENTED, "exposures.pass", attr="obs_pass"),   # `pass` is a Python keyword
    Param("segment",       ["null", "int"],    "Roman segment number within the pass",
                    IMPLEMENTED, "exposures.segment"),
    Param("observation",   ["null", "int"],    "Roman observation number within the segment",
                    IMPLEMENTED, "exposures.observation"),
    Param("visit",         ["null", "int"],    "Roman visit number within the observation",
                    IMPLEMENTED, "exposures.visit"),
    Param("exposure",      ["null", "int"],    "Roman exposure number within the visit",
                    IMPLEMENTED, "exposures.exposure"),
    Param("survey",        ["null", "string"], "Survey title of the program",
                    IMPLEMENTED, "surveys.program_title via exposures.program_id"),
    # Future: trailFlux, trailFluxErr, trailLength, trailAngle
    # Future: dipoleMeanFlux, dipoleFluxErr, dipoleLength, dipoleAngle
)


# ---------------------------------------------------------------------------
# diaForcedSource -- built from records.ForcedPhot
# ---------------------------------------------------------------------------

DIA_FORCED_SOURCE_PARAMS = (
    Param("diaForcedSourceId", "long",         "63-bit hash of the L2 image, the object and the position; names "
                                               "what was measured, so a remeasurement or a new difference image "
                                               "keeps it",
                        IMPLEMENTED, "forced.forced_measurement_id(rid, aid, ra, dec)", attr="forced_id"),
    Param("expId",             "long",         "RAPID's key for the exposure; equals diaSource.expId for the same "
                                               "exposure",
                        IMPLEMENTED, "diffimages.expid of the measured epoch", attr="expid"),
    Param("detector",          "int",          "WFI detector (SCA), 1 to 18",
                        IMPLEMENTED, "diffimages.sca of the measured epoch", attr="sca"),
    Param("midpointMjd",       "double",       "Exposure midpoint [MJD]",
                        IMPLEMENTED, "forced.mjdmid; a row without one: mjdobs + exptime / 2", getter=_midpoint),
    Param("band",              "string",       "Band",
                        IMPLEMENTED, "filters.filter of the measured epoch, under Roman's name",
                        getter=lambda d: roman_band(d.band)),
    Param("psfFlux",           ["null", "float"], "PSF flux on the difference image [nJy]",
                        IMPLEMENTED, "forced_phot.psfphot on the difference image, calibrated", attr="flux"),
    Param("psfFluxErr",        ["null", "float"], "Uncertainty in psfFlux [nJy]",
                        IMPLEMENTED, "forced_phot.psfphot, calibrated as psfFlux", attr="fluxerr"),
    Param("scienceFlux",       ["null", "float"], "PSF flux on the science image [nJy]",
                        IMPLEMENTED, "forced_phot.psfphot on the background-subtracted science image",
                        attr="science_flux"),
    Param("scienceFluxErr",    ["null", "float"], "Uncertainty in scienceFlux [nJy]",
                        IMPLEMENTED, "forced_phot.psfphot, calibrated as psfFlux", attr="science_fluxerr"),
    Param("zeroPoint",         ["null", "float"], "AB magnitude of 1 DN/s on this image, used for both fluxes; "
                                               "they are null without it [mag]",
                        IMPLEMENTED, "l2files.zptmag of the measured image's L2 file", attr="zptmag"),
    Param("pixelAreaFactor",   ["null", "float"], "Pixel-area factor both fluxes were multiplied by "
                                               "(null=none applied)",
                        IMPLEMENTED, "the L2 file's CRDS area reference at the forced position",
                        attr="pixel_area_factor"),
    Param("psfFitFlags",       "long",         "Conditions of the fits attempted, ORed, so a bit may belong to "
                                               "either and does not mark a particular flux unreliable; bits as "
                                               "diaSource.psfFitFlags (0=none)",
                        IMPLEMENTED, "forced.flags, the OR of the difference and science fits' flags", attr="flags"),
)


# ---------------------------------------------------------------------------
# diaObjectBandStats -- one band's statistics, built from a (band,
# lightcurve.FluxStatistics) pair by band_stats()
# ---------------------------------------------------------------------------

_BAND_SRC = "lightcurve.flux_statistics over the object's reliable detections up to the trigger"

DIA_OBJECT_BAND_STATS_PARAMS = (
    Param("band",            "string",           "Band",
                        IMPLEMENTED, _BAND_SRC, getter=lambda bs: bs[0]),
    Param("nData",           "int",              "Number of detections counted",
                        IMPLEMENTED, _BAND_SRC, getter=lambda bs: bs[1].n),
    Param("psfFluxMean",     "float",            "Mean psfFlux [nJy]",
                        IMPLEMENTED, _BAND_SRC, getter=lambda bs: bs[1].mean),
    Param("psfFluxMeanErr",  ["null", "float"],  "sqrt(sum of psfFluxErr^2) / nData, the errors taken as independent "
                                                 "(null unless every counted detection has psfFluxErr) [nJy]",
                        IMPLEMENTED, _BAND_SRC, getter=lambda bs: bs[1].mean_err),
    Param("psfFluxSigma",    "float",            "Population standard deviation of psfFlux (0 when nData=1) [nJy]",
                        IMPLEMENTED, _BAND_SRC, getter=lambda bs: bs[1].sigma),
    Param("psfFluxMin",      "float",            "Minimum psfFlux [nJy]",
                        IMPLEMENTED, _BAND_SRC, getter=lambda bs: bs[1].min),
    Param("psfFluxMax",      "float",            "Maximum psfFlux [nJy]",
                        IMPLEMENTED, _BAND_SRC, getter=lambda bs: bs[1].max),
    Param("psfFluxMaxSlope", ["null", "float"],  "Largest absolute slope between two counted detections with "
                                                 "different midpointMjd (null if no such pair) [nJy/day]",
                        IMPLEMENTED, _BAND_SRC, getter=lambda bs: bs[1].max_slope),
    Param("psfFluxErrMean",  ["null", "float"],  "Mean of the psfFluxErr that exist (null if none) [nJy]",
                        IMPLEMENTED, _BAND_SRC, getter=lambda bs: bs[1].err_mean),
    # Future: Von Neumann ratio
)


def band_stats(obj) -> list[tuple[str, Any]]:
    """The object's ``(band, FluxStatistics)`` pairs, in the order of the band list."""
    return [(band, obj.flux_stats[band]) for band in ROMAN_FILTERS if band in obj.flux_stats]


# ---------------------------------------------------------------------------
# diaObject -- built from records.ObjectRecord
# ---------------------------------------------------------------------------

DIA_OBJECT_PARAMS = (
    Param("diaObjectId",   "long",             "Its founding position packed into an integer, each axis rounded "
                                               "to 1/3300 arcsec. Within a dataset, alerts with the same "
                                               "diaObjectId were founded in the same position bin; which "
                                               "detections belong to it can change when RAPID reprocesses",
                        IMPLEMENTED, "xobjects.xaid (spatial.radec_index of the founding position)", attr="aid"),
    Param("ra",            "double",           "Mean ra of its detections, computed across the 0/360 wrap [deg]",
                        IMPLEMENTED, "the object's position sums over its members", attr="meanra"),
    Param("dec",           "double",           "Mean dec of its detections [deg]",
                        IMPLEMENTED, "the object's position sums over its members", attr="meandec"),
    Param("raSigma",       "float",            "Population standard deviation of its detections' ra, times cos dec "
                                               "(0 for one detection) [deg]",
                        IMPLEMENTED, "the object's position sums over its members", attr="stdevra"),
    Param("decSigma",      "float",            "Population standard deviation of its detections' dec "
                                               "(0 for one detection) [deg]",
                        IMPLEMENTED, "the object's position sums over its members", attr="stdevdec"),
    Param("forcedRa",      "double",           "ra of its founding detection, the one that created it (not always "
                                               "its earliest): where forced photometry is measured and nCoverage "
                                               "counted [deg]",
                        IMPLEMENTED, "xobjects.ra0", attr="ra0"),
    Param("forcedDec",     "double",           "dec of its founding detection [deg]",
                        IMPLEMENTED, "xobjects.dec0", attr="dec0"),
    Param("nDiaSources",   "int",              "Number of detections",
                        IMPLEMENTED, "the members at or before the trigger, the trigger counted", attr="nsources"),
    Param("firstDiaSourceMjd", "double",       "Midpoint of its earliest detection [MJD]",
                        IMPLEMENTED, "assemble_alert(), over the detections nDiaSources counts", attr="first_mjd"),
    Param("nCoverage",     ["null", "int"],    "Exposure-detector images whose footprint, in the L2 product RAPID "
                                               "currently adopts, holds forcedRa, forcedDec; counted when this "
                                               "alert was assembled, over all dates, later than the trigger included",
                        IMPLEMENTED, "the packet stage's count over the dataset's official l2files",
                        attr="ncoverage"),
    Param("bandStats",     {"type": "array", "items": "@diaObjectBandStats"},
                                               "One entry per band with nData >= 1, in the order of the band list",
                        IMPLEMENTED, "assemble.build_dia_object()", getter=band_stats),
    # Future: photoZ, photoZErr            Photometric redshift of the object or its host
)


# ---------------------------------------------------------------------------
# Match records. Each holds the catalogue's identifier where a reader can use
# it elsewhere, then ra, dec and sep (enforced by assemble._validate_registry).
# sep is the value the selection and ordering used. The records keep pa, which
# the packet set's `external` table stores; the wire does not carry it.
# ---------------------------------------------------------------------------

_SS_SRC = "computed at assembly from KONA predictions (rapidpipe.science.alerts.kona)"

SS_MATCH_PARAMS = (
    Param("designation",   "string",           "MPC designation",
                        IMPLEMENTED, _SS_SRC),
    Param("ra",            "double",           "Predicted position [deg]",
                        IMPLEMENTED, _SS_SRC),
    Param("dec",           "double",           "Predicted position [deg]",
                        IMPLEMENTED, _SS_SRC),
    Param("sep",           "float",            "Separation from diaSource [arcsec]",
                        IMPLEMENTED, _SS_SRC),
    Param("magV",          ["null", "float"],  "Predicted apparent V magnitude from MPC H and G, with G = 0.15 "
                                               "when MPC gives none; Vega [mag]",
                        IMPLEMENTED, _SS_SRC, attr="predvmag"),
)

_REF_SRC = ("computed at assembly from the reference-image mosaic SExtractor "
            "catalog (refimcatalogs cattype=1, located via diffimages.rfid)")

REF_MATCH_PARAMS = (
    Param("ra",            "double",           "Position [deg]",
                        IMPLEMENTED, _REF_SRC),
    Param("dec",           "double",           "Position [deg]",
                        IMPLEMENTED, _REF_SRC),
    Param("sep",           "float",            "Separation from diaSource [arcsec]",
                        IMPLEMENTED, _REF_SRC),
    Param("classStar",     "float",            "SExtractor CLASS_STAR, 0 (extended) to 1 (point-like)",
                        IMPLEMENTED, _REF_SRC, attr="class_star"),
    Param("flags",         "int",              "SExtractor FLAGS bits: 1 neighbours, 2 blended, 4 saturated, "
                                               "8 truncated, 16 aperture incomplete, 32 isophote incomplete, "
                                               "64 deblend overflow, 128 extraction overflow",
                        IMPLEMENTED, _REF_SRC),
    Param("magAuto",       ["null", "float"],  "MAG_AUTO in the trigger's band, AB [mag]",
                        IMPLEMENTED, _REF_SRC, attr="mag_auto"),
    Param("magAutoErr",    ["null", "float"],  "Uncertainty in magAuto [mag]",
                        IMPLEMENTED, _REF_SRC, attr="mag_err_auto"),
    Param("elongation",    ["null", "float"],  "Major over minor axis (1=round)",
                        IMPLEMENTED, _REF_SRC, attr="elong"),
    Param("fwhm",          ["null", "float"],  "FWHM of a Gaussian core [arcsec]",
                        IMPLEMENTED, _REF_SRC),
    Param("halfLightRadius", ["null", "float"], "Radius enclosing half the flux [arcsec]",
                        IMPLEMENTED, _REF_SRC, attr="half_light_radius"),
    Param("kronRadius",    ["null", "float"],  "KRON_RADIUS, in units of the semi-major axis",
                        IMPLEMENTED, _REF_SRC, attr="kron_radius"),
)

_NED_SRC = ("computed at assembly from the local NED copy (crossmatch.match_nedcat; host "
            "selection by [packet] ned_host_selection, off as shipped)")

_NED_Z_TECH = {"S": "SPEC", "P": "PHOT", "M": "MOD"}


def _ned_z_tech(match) -> str | None:
    """NED's redshift technique from the first letter of its code (``SLS`` gives ``SPEC``)."""
    return _NED_Z_TECH.get(match.zflag[0]) if match.zflag else None


def _ned_z_unreliable(match) -> bool | None:
    """Whether NED's redshift code ends in ``?``; null without a code."""
    return match.zflag.rstrip().endswith("?") if match.zflag else None


NED_MATCH_PARAMS = (
    Param("prefName",      "string",           "NED preferred name: the key for a NED lookup",
                        IMPLEMENTED, _NED_SRC, attr="prefname"),
    Param("ra",            "double",           "Position [deg]",
                        IMPLEMENTED, _NED_SRC),
    Param("dec",           "double",           "Position [deg]",
                        IMPLEMENTED, _NED_SRC),
    Param("sep",           "float",            "Separation from diaSource [arcsec]",
                        IMPLEMENTED, _NED_SRC),
    Param("type",          ["null", "string"], "NED preferred object type code (listed in this record's doc)",
                        IMPLEMENTED, _NED_SRC, attr="ptype"),
    Param("z",             ["null", "float"],  "NED preferred redshift, heliocentric as NED defines it",
                        IMPLEMENTED, _NED_SRC),
    Param("zErr",          ["null", "float"],  "Uncertainty in z",
                        IMPLEMENTED, _NED_SRC, attr="zunc"),
    Param("zTech",         ["null", "string"], "How z was measured: SPEC, PHOT or MOD (modelled)",
                        IMPLEMENTED, "the first letter of NED's redshift code (S, P, M)", getter=_ned_z_tech),
    Param("zUnreliable",   ["null", "boolean"], "NED marks z as uncertain",
                        IMPLEMENTED, "a trailing ? on NED's redshift code", getter=_ned_z_unreliable),
)

_LVS_SRC = "computed at assembly from the local NED-LVS table (crossmatch.match_lvscat)"

LVS_MATCH_PARAMS = (
    Param("prefName",      "string",           "NED preferred name; equals nedMatch.prefName for the same object",
                        IMPLEMENTED, _LVS_SRC, attr="prefname"),
    Param("ra",            "double",           "Position [deg]",
                        IMPLEMENTED, _LVS_SRC),
    Param("dec",           "double",           "Position [deg]",
                        IMPLEMENTED, _LVS_SRC),
    Param("sep",           "float",            "Separation from diaSource [arcsec]",
                        IMPLEMENTED, _LVS_SRC),
    Param("type",          ["null", "string"], "NED preferred object type code (listed in nedMatch's doc)",
                        IMPLEMENTED, _LVS_SRC, attr="objtype"),
    Param("z",             ["null", "float"],  "NED-LVS redshift, heliocentric",
                        IMPLEMENTED, _LVS_SRC),
    Param("zErr",          ["null", "float"],  "Uncertainty in z",
                        IMPLEMENTED, _LVS_SRC, attr="z_unc"),
    Param("zTech",         ["null", "string"], "How z was measured: SPEC, PHOT, INFD (inferred), MOD (modelled) "
                                               "or UNKN",
                        IMPLEMENTED, _LVS_SRC, attr="z_tech"),
    Param("zUnreliable",   ["null", "boolean"], "NED-LVS flags z as unreliable",
                        IMPLEMENTED, _LVS_SRC, attr="z_qual"),
    Param("dist",          ["null", "float"],  "Distance NED-LVS adopts [Mpc]",
                        IMPLEMENTED, _LVS_SRC, attr="DistMpc"),
    Param("distErr",       ["null", "float"],  "Uncertainty in dist [Mpc]",
                        IMPLEMENTED, _LVS_SRC, attr="DistMpc_unc"),
    Param("distMethod",    ["null", "string"], "\"Redshift\" (dist from z) or \"zIndependent\"",
                        IMPLEMENTED, _LVS_SRC, attr="DistMpc_method"),
    Param("diam",          ["null", "float"],  "Major-axis angular diameter [arcsec]",
                        IMPLEMENTED, _LVS_SRC, attr="Diam"),
    Param("diamBA",        ["null", "float"],  "Minor over major axis",
                        IMPLEMENTED, _LVS_SRC, attr="Diam_ba"),
    Param("diamPA",        ["null", "float"],  "Position angle of the major axis, East of North [deg]",
                        IMPLEMENTED, _LVS_SRC, attr="Diam_pa"),
    Param("diamUncertain", ["null", "boolean"], "NED-LVS flags diam as highly uncertain",
                        IMPLEMENTED, _LVS_SRC, attr="Diam_qual"),
    Param("ebv",           ["null", "float"],  "Milky Way E(B-V), Schlafly & Finkbeiner 2011 [mag]",
                        IMPLEMENTED, _LVS_SRC),
    Param("magKs",         ["null", "float"],  "2MASS Ks, Vega [mag]",
                        IMPLEMENTED, _LVS_SRC, attr="m_Ks"),
    Param("magKsErr",      ["null", "float"],  "Uncertainty in magKs [mag]",
                        IMPLEMENTED, _LVS_SRC, attr="m_Ks_unc"),
    Param("magW1",         ["null", "float"],  "WISE W1, Vega [mag]",
                        IMPLEMENTED, _LVS_SRC, attr="m_W1"),
    Param("magW1Err",      ["null", "float"],  "Uncertainty in magW1 [mag]",
                        IMPLEMENTED, _LVS_SRC, attr="m_W1_unc"),
    Param("magNUV",        ["null", "float"],  "GALEX NUV, AB [mag]",
                        IMPLEMENTED, _LVS_SRC, attr="m_NUV"),
    Param("magNUVErr",     ["null", "float"],  "Uncertainty in magNUV [mag]",
                        IMPLEMENTED, _LVS_SRC, attr="m_NUV_unc"),
    Param("sfr",           ["null", "double"], "Star formation rate, FUV+W4 hybrid [Msun/yr]",
                        IMPLEMENTED, _LVS_SRC, attr="SFR_hybrid"),
    Param("sfrErr",        ["null", "double"], "Uncertainty in sfr [Msun/yr]",
                        IMPLEMENTED, _LVS_SRC, attr="SFR_hybrid_unc"),
    Param("mStar",         ["null", "double"], "Stellar mass from W1 [Msun]",
                        IMPLEMENTED, _LVS_SRC, attr="Mstar"),
    Param("mStarErr",      ["null", "double"], "Uncertainty in mStar [Msun]",
                        IMPLEMENTED, _LVS_SRC, attr="Mstar_unc"),
)

_GAIA_SRC = "computed at assembly from the local Gaia DR3 copy (crossmatch.match_gaiacat)"

GAIA_MATCH_PARAMS = (
    Param("sourceId",      "long",             "Gaia DR3 source_id",
                        IMPLEMENTED, _GAIA_SRC, attr="source_id"),
    Param("ra",            "double",           "Position [deg]",
                        IMPLEMENTED, _GAIA_SRC),
    Param("dec",           "double",           "Position [deg]",
                        IMPLEMENTED, _GAIA_SRC),
    Param("sep",           "float",            "Separation from diaSource [arcsec]",
                        IMPLEMENTED, _GAIA_SRC),
    Param("pmRa",          ["null", "float"],  "Proper motion in ra, cos dec applied [mas/yr]",
                        IMPLEMENTED, _GAIA_SRC, attr="pmra"),
    Param("pmDec",         ["null", "float"],  "Proper motion in dec [mas/yr]",
                        IMPLEMENTED, _GAIA_SRC, attr="pmdec"),
    Param("parallax",      ["null", "float"],  "Parallax [mas]",
                        IMPLEMENTED, _GAIA_SRC),
    Param("parallaxErr",   ["null", "float"],  "Uncertainty in parallax [mas]",
                        IMPLEMENTED, _GAIA_SRC, attr="parallax_error"),
    Param("ruwe",          ["null", "float"],  "Renormalised unit weight error of the astrometric fit",
                        IMPLEMENTED, _GAIA_SRC),
    Param("magG",          ["null", "float"],  "G, Vega [mag]",
                        IMPLEMENTED, _GAIA_SRC, attr="phot_g_mean_mag"),
    Param("magBP",         ["null", "float"],  "BP, Vega [mag]",
                        IMPLEMENTED, _GAIA_SRC, attr="phot_bp_mean_mag"),
    Param("magRP",         ["null", "float"],  "RP, Vega [mag]",
                        IMPLEMENTED, _GAIA_SRC, attr="phot_rp_mean_mag"),
    Param("fluxOverErrG",  ["null", "float"],  "Mean G flux over its error",
                        IMPLEMENTED, _GAIA_SRC, attr="phot_g_mean_flux_over_error"),
    Param("flaggedVariable", ["null", "boolean"], "Gaia phot_variable_flag is VARIABLE (false=Gaia gives another "
                                               "value)",
                        IMPLEMENTED, _GAIA_SRC, attr="phot_variable_flag"),
    Param("nonSingleStar", ["null", "int"],    "Gaia non_single_star bits: 1 astrometric, 2 spectroscopic, "
                                               "4 eclipsing binary (0=none)",
                        IMPLEMENTED, _GAIA_SRC, attr="non_single_star"),
    Param("inQsoCandidates", ["null", "boolean"], "In Gaia's quasar candidates table",
                        IMPLEMENTED, _GAIA_SRC, attr="in_qso_candidates"),
    Param("inGalaxyCandidates", ["null", "boolean"], "In Gaia's galaxy candidates table",
                        IMPLEMENTED, _GAIA_SRC, attr="in_galaxy_candidates"),
    Param("probStar",      ["null", "float"],  "Gaia DSC combined probability of a star",
                        IMPLEMENTED, _GAIA_SRC, attr="classprob_dsc_combmod_star"),
    Param("probGalaxy",    ["null", "float"],  "Gaia DSC combined probability of a galaxy",
                        IMPLEMENTED, _GAIA_SRC, attr="classprob_dsc_combmod_galaxy"),
    Param("probQuasar",    ["null", "float"],  "Gaia DSC combined probability of a quasar",
                        IMPLEMENTED, _GAIA_SRC, attr="classprob_dsc_combmod_quasar"),
    Param("duplicatedSource", ["null", "boolean"], "Gaia found duplicate observations of this source and kept one "
                                               "(duplicated_source); a hint of crowding or a blend",
                        IMPLEMENTED, _GAIA_SRC, attr="duplicated_source"),
    Param("ipdFracMultiPeak", ["null", "int"], "Percent of Gaia's windows on this source with more than one peak",
                        IMPLEMENTED, _GAIA_SRC, attr="ipd_frac_multi_peak"),
)


# ---------------------------------------------------------------------------
# alert (top level) -- filled by assemble.assemble_alert()
# ---------------------------------------------------------------------------

_CUTOUT_DOC = ("a FITS file, image in HDU 1, RICE tile-compressed, lossy (quantized to a quarter of the "
               "background noise). Pixel values are not nJy: their unit is HDU 1's BUNIT. The three stamps "
               "share the science image's pixel grid; a pixel off the detector is 0.0 and cannot be told "
               "from a measured zero")

ALERT_PARAMS = (
    Param("schemaVersion",  "string",          "\"00.10\"; identifies the schema once the record is separated "
                                               "from its framing",
                        IMPLEMENTED, "param_registry.VERSION"),
    Param("pipelineVersion", "string",         "Git revision of the RAPID pipeline that made this alert",
                        IMPLEMENTED, "runs.revision of the packet job's run"),
    Param("dataset",        "string",          "RAPID dataset; expId, diffImageId and diaObjectId have meaning within it",
                        IMPLEMENTED, "the packet job's dataset"),
    Param("timeProcessedMjd", "double",        "When RAPID began writing the set of alerts this one belongs to [MJD]",
                        IMPLEMENTED, "packet.write_set()'s one clock read"),
    Param("diaSource",      "@diaSource",      "The detection that triggered this alert",
                        IMPLEMENTED, "assemble.assemble_alert()"),
    Param("diaObject",      "@diaObject",      "Its object, as of this detection",
                        IMPLEMENTED, "assemble.assemble_alert()"),
    Param("prvDiaSources",  {"type": "array", "items": "@diaSource"},
                                               "The object's other detections with midpointMjd in [t - 365.25, t), "
                                               "t being diaSource.midpointMjd; oldest first",
                        IMPLEMENTED, "packet.history() ([packet] prv_window_days)"),
    Param("prvDiaForcedSources", ["null", {"type": "array", "items": "@diaForcedSource"}],
                                               "Forced photometry at diaObject.forcedRa, forcedDec: one entry per "
                                               "image with midpointMjd in [t - 30, t], the trigger's included, on "
                                               "which a fit was attempted, failed fits included; oldest first",
                        IMPLEMENTED, "packet.measure_forced() ([packet] forced_window_days)"),
    Param("ssMatches",      ["null", {"type": "array", "items": "@ssMatch"}],
                                               "Known solar system objects predicted within 7.04 arcsec of "
                                               "diaSource at t; at most 3, nearest first",
                        IMPLEMENTED, "crossmatch.associate_ss() ([packet] ss_radius_arcsec, ss_max_matches)"),
    Param("refStarMatches", ["null", {"type": "array", "items": "@refMatch"}],
                                               "Reference-image sources with classStar >= 0.5 within 5 arcsec; "
                                               "at most 3, nearest first",
                        IMPLEMENTED, "crossmatch.match_refcat() ([packet] refcat_radius_arcsec, refcat_max_matches)"),
    Param("refGalaxyMatches", ["null", {"type": "array", "items": "@refMatch"}],
                                               "Reference-image sources with classStar < 0.5 within 5 arcsec; "
                                               "at most 3, nearest first",
                        IMPLEMENTED, "crossmatch.match_refcat() ([packet] refcat_radius_arcsec, refcat_max_matches)"),
    Param("nedMatches",     ["null", {"type": "array", "items": "@nedMatch"}],
                                               "NED objects of any type within 10 arcsec; at most 3, nearest first",
                        IMPLEMENTED, "crossmatch.match_nedcat() ([packet] ned_radius_arcsec, ned_max_matches)"),
    Param("lvsMatches",     ["null", {"type": "array", "items": "@lvsMatch"}],
                                               "NED Local Volume Sample entries within 30 arcsec; at most 3, "
                                               "nearest first",
                        IMPLEMENTED, "crossmatch.match_lvscat() ([packet] lvs_radius_arcsec, lvs_max_matches)"),
    Param("gaiaMatches",    ["null", {"type": "array", "items": "@gaiaMatch"}],
                                               "Gaia DR3 sources within 1 arcsec of diaSource, each at the position "
                                               "gaiaMatch describes; at most 3, nearest first",
                        IMPLEMENTED, "crossmatch.match_gaiacat() ([packet] gaia_radius_arcsec, gaia_max_matches)"),
    Param("cutoutDifference", ["null", "bytes"], "Difference image stamp centred on diaSource: " + _CUTOUT_DOC,
                        IMPLEMENTED, "cutouts.extract_stamp() in stages/packet.py"),
    Param("cutoutScience",  ["null", "bytes"], "Background-subtracted science image stamp; format as cutoutDifference",
                        IMPLEMENTED, "cutouts.extract_stamp() in stages/packet.py"),
    Param("cutoutReference", ["null", "bytes"], "Reference image stamp, resampled to the science grid and "
                                               "gain-matched; format as cutoutDifference",
                        IMPLEMENTED, "cutouts.extract_stamp() in stages/packet.py"),
    # Future: observationReason            Reason for the observation
    # Future: targetName                   Target name of a targeted observation
)


# ---------------------------------------------------------------------------
# Record registry, in Avro dependency order (referenced records first)
# ---------------------------------------------------------------------------

_ALERT_DOC = (
    "RAPID alert, schema 00.10: one detection on a Roman WFI difference image, with its object, history "
    "and catalogue matches. Conventions in every record: times are MJD (UTC); a time of an exposure is "
    "its midpoint. Fluxes are nJy; a flux on a difference image is signed as science minus reference. "
    "ra and dec are ICRS degrees; sep is the separation from diaSource in arcsec. Pixels are zero-based. "
    "band is Roman's optical element: F062, F087, F106, F129, F146, F158, F184 or F213. nameErr is the "
    "1-sigma uncertainty of name in the same unit. null means the value is unavailable, never zero or "
    "false; a null array means that step did not run and an empty array means it ran and returned "
    "nothing. The radii, caps, windows and class split named in a description are the ones used.")

_NED_DOC = (
    "An object in RAPID's copy of NED. type is one of NED's object type codes: * star or point source, "
    "** double star, *Ass stellar association, *Cl star cluster, AbLS absorption line system, Blue* blue "
    "star, C* carbon star, EmLS emission line source, EmObj emission object, exG* extragalactic star, "
    "Flare* flare star, G galaxy, GammaS gamma ray source, GClstr cluster of galaxies, GGroup group of "
    "galaxies, GPair galaxy pair, GTrpl galaxy triple, G_Lens lensed image of a galaxy, HII HII region, "
    "IrS infrared source, MCld molecular cloud, Neb nebula, Nova nova, Other other, PN planetary nebula, "
    "PofG part of a galaxy, Psr pulsar, QGroup group of QSOs, QSO quasi-stellar object, Q_Lens lensed "
    "image of a QSO, RadioS radio source, Red* red star, RfN reflection nebula, SN supernova, SNR "
    "supernova remnant, UvES ultraviolet excess source, UvS ultraviolet source, V* variable star, VisS "
    "visual source, WD* white dwarf, WR* Wolf-Rayet star, XrayS X-ray source. A leading ! marks an object "
    "in the Milky Way (!Flar* for a flare star).")

RECORDS = (
    Record("diaSource",
           "One detection on a difference image, of the object in the alert's diaObject. Positions and "
           "their uncertainties are SExtractor windowed centroids.",
           DIA_SOURCE_PARAMS),
    Record("diaForcedSource",
           "One forced PSF measurement at the alert's diaObject.forcedRa, forcedDec on one Roman L2 image "
           "(one exposure, one detector): on its difference image and on its science image. The two fits "
           "are independent: one failing or not being attempted leaves its own flux null and does not "
           "affect the other.",
           DIA_FORCED_SOURCE_PARAMS),
    Record("diaObjectBandStats",
           "Statistics over the object's detections in one band that have a psfFlux and none of "
           "psfFitFlags bits 4, 8, 16, 1024, 65536.",
           DIA_OBJECT_BAND_STATS_PARAMS),
    Record("diaObject",
           "The object as of the triggering detection. Its statistics are over all of its detections with "
           "midpointMjd up to and including the trigger's, with no window.",
           DIA_OBJECT_PARAMS),
    Record("ssMatch",
           "A known solar system object as seen from Roman at the triggering detection's midpointMjd.",
           SS_MATCH_PARAMS),
    Record("refMatch",
           "A source in the SExtractor catalogue of the reference image the triggering detection was "
           "differenced against (same field and band).",
           REF_MATCH_PARAMS),
    Record("nedMatch", _NED_DOC, NED_MATCH_PARAMS),
    Record("lvsMatch",
           "An entry in the NED Local Volume Sample (Cook et al. 2023): a galaxy, or a pair or triple as "
           "type says.",
           LVS_MATCH_PARAMS),
    Record("gaiaMatch",
           "A Gaia DR3 source. ra, dec and sep are at the triggering detection's midpointMjd, propagated by "
           "proper motion, when pmRa and pmDec are both present; otherwise at Gaia's epoch, 2016.0.",
           GAIA_MATCH_PARAMS),
    Record("alert", _ALERT_DOC, ALERT_PARAMS),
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
