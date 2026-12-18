# ported-from: alerts/providers.py @ 82bbca68
"""The alert's cross-matches, ported from `dev`'s ``alerts/providers.py``.

Copied from `origin/dev` unchanged: the solar-system association against
KONA predictions (``match_ss_predictions``), the reference-catalog match
(``load_refcat``/``match_refcat``), the nearest-N geometry the matchers
use (``_nearest_within``, `dev`'s 2026-09-23 replacement of the
``nthneighbor`` loop, which returned one row per rank at tied positions),
the NED host match (``select_host_candidates`` to ``match_nedcat``), the
NED-LVS match (``build_lvscat``, ``match_lvscat``) and the Gaia DR3
matcher (``propagate_positions`` to ``match_gaiacat``, schema 00.07).
Pure functions over positions and column arrays; nothing here reaches a
database. The NED, LVS and Gaia column contracts live here, and
:mod:`rapidpipe.science.catalogs.readers` delivers them.

The one departure from `dev` in the NED match (2026-10-30): the host
selection is an argument of :func:`build_nedcat`, ``select_hosts``, which
the packet stage takes from ``[packet] ned_host_selection``, where `dev`
reads the module constant ``NED_SELECTION_ENABLED``; its default is
`dev`'s, off.

The departure in the solar-system association (2026-12-16, rapid_docs
decision-ss-match-uncertainty): a match is judged against an ellipse
aligned with the object's motion and widened along it by its orbit
uncertainty, the list is ordered by ``norm_sep`` and reaches 12 arcsec,
and a source of either sign inside the ellipse is a candidate (:func:`ss_candidate`);
`dev` uses a fixed 0.5 arcsec circle and the nearest within 7.04 arcsec.

KONA: the stage loads `dev`'s nightly predictions JSON
(``{expid: {designation: [ra, dec, vmag]}}``, `dev`'s
``alerts/cli.py:load_kona_predictions``) only when ``[alerts] kona_file`` is
set; ``modules/solarsystem/rapid_kona.py`` is never imported.
"""

import logging
from dataclasses import dataclass
from typing import Any, Callable

import numpy as np

from rapidpipe.science.alerts.records import GaiaMatch, LvsMatch, NedMatch, RefMatch, SSMatch

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Solar-system association (KONA)
# ---------------------------------------------------------------------------

ROMAN_PIXEL_SCALE_ARCSEC = 0.11  # WFI plate scale [arcsec/pixel]

# Report known objects within 12 arcsec, beyond the 129 pixel cutout's corners (10 arcsec),
# so an object whose orbit uncertainty can put it in the frame is listed; `dev` used the
# stamp's inscribed circle, STAMP_HALF_WIDTH * ROMAN_PIXEL_SCALE_ARCSEC (7.04). As shipped
# from [packet] ss_radius_arcsec (rapid_docs decision-ss-match-uncertainty).
SS_MATCH_RADIUS_ARCSEC = 12.0

# Keep at most this many matches per alert, smallest normSep first.
SS_MATCH_NMAX = 3

# The match ellipse (rapid_docs decision-ss-match-uncertainty): half-width SS_FLOOR_ARCSEC
# across the object's motion, and along it
# min(hypot(SS_FLOOR_ARCSEC, SS_ALONG_NSIGMA * sigmaAlong), SS_ALONG_CAP_ARCSEC), never
# less than SS_FLOOR_ARCSEC. A source inside it (normSep <= 1), of either sign, is a
# solar-system candidate (diaSource.isSSCandidate). The floor, the multiplier and the cap
# are [packet] ss_floor_arcsec, ss_along_nsigma and ss_along_cap_arcsec as shipped
# (2026-12-17: floor 1, cap 4, starting values to tune). SS_CANDIDATE_SEP_ARCSEC is `dev`'s
# fixed circle, which a run body predating the ellipse keeps.
SS_CANDIDATE_SEP_ARCSEC = .5
SS_FLOOR_ARCSEC = 1.0
SS_ALONG_NSIGMA = 3.0
SS_ALONG_CAP_ARCSEC = 4.0


def match_ss_predictions(ra: float, dec: float,
                         predictions: dict[str, tuple],
                         radius_arcsec: float = SS_MATCH_RADIUS_ARCSEC,
                         n_max: int = SS_MATCH_NMAX,
                         along_nsigma: float = SS_ALONG_NSIGMA,
                         along_cap_arcsec: float = SS_ALONG_CAP_ARCSEC,
                         floor_arcsec: float = SS_FLOOR_ARCSEC) -> list[SSMatch]:
    """Associate KONA predictions with one detection position.

    Parameters
    ----------
    ra, dec : float
        Detection position, ICRS [deg].
    predictions : dict
        ``{designation: (ra_deg, dec_deg, vmag_or_None, motion_pa_or_None,
        sigma_along_or_None)}`` for the detection's exposure
        (:func:`rapidpipe.science.alerts.kona.predict`); shorter tuples
        (``dev``'s ``(ra, dec[, vmag])``) are read as having no motion and
        no uncertainty.
    radius_arcsec : float, optional
        Maximum angular separation to report.
    n_max : int, optional
        Keep at most this many matches, smallest normSep first.
    along_nsigma, along_cap_arcsec : float, optional
        The match ellipse's widening along the motion: its half-length is
        ``min(hypot(floor_arcsec, along_nsigma * sigma_along),
        along_cap_arcsec)``, never below ``floor_arcsec``.
    floor_arcsec : float, optional
        The ellipse's half-width across the motion and least half-length
        along it.

    Returns
    -------
    list of SSMatch
        The predictions within `radius_arcsec`, sorted by ``norm_sep`` (the
        separation in units of the match ellipse, ties by separation);
        empty when none are close enough. A prediction with no motion
        angle or no ``sigma_along`` has the ``floor_arcsec`` circle.
        Not in `dev`, which sorts by separation (rapid_docs
        decision-ss-match-uncertainty).
    """
    if not predictions:
        return []
    desigs = list(predictions)
    pred = np.array([predictions[d][:2] for d in desigs], dtype=float)
    ra0, dec0 = np.radians(ra), np.radians(dec)
    pra, pdec = np.radians(pred[:, 0]), np.radians(pred[:, 1])

    # Vincenty angular separation (numerically stable at all separations)
    dra = pra - ra0
    num = np.hypot(np.cos(pdec) * np.sin(dra),
                   np.cos(dec0) * np.sin(pdec)
                   - np.sin(dec0) * np.cos(pdec) * np.cos(dra))
    den = (np.sin(dec0) * np.sin(pdec)
           + np.cos(dec0) * np.cos(pdec) * np.cos(dra))
    sep_arcsec = np.degrees(np.arctan2(num, den)) * 3600.0

    # position angle detection -> prediction, East of North [0, 360) deg
    pa_deg = np.degrees(np.arctan2(
        np.sin(dra) * np.cos(pdec),
        np.cos(dec0) * np.sin(pdec)
        - np.sin(dec0) * np.cos(pdec) * np.cos(dra))) % 360.0

    # The match ellipse, aligned with each object's motion: along and across it, its
    # half-length along (widened by the orbit's uncertainty, capped, never below the floor)
    floor = floor_arcsec
    entries = [predictions[d] for d in desigs]
    motion = np.array([e[3] if len(e) > 3 and e[3] is not None else np.nan for e in entries], dtype=float)
    sigma = np.array([e[4] if len(e) > 4 and e[4] is not None else np.nan for e in entries], dtype=float)
    widen = np.isfinite(motion) & np.isfinite(sigma)
    half_along = np.where(widen, np.clip(np.hypot(floor, along_nsigma * np.nan_to_num(sigma)),
                                         floor, max(along_cap_arcsec, floor)), floor)
    offset = np.radians(pa_deg - np.nan_to_num(motion))
    along, across = sep_arcsec * np.cos(offset), sep_arcsec * np.sin(offset)
    norm_sep = np.hypot(along / half_along, across / floor)

    keep = np.flatnonzero(sep_arcsec <= radius_arcsec)
    keep = keep[np.lexsort((sep_arcsec[keep], norm_sep[keep]))][:n_max]
    # entry[2] is the predicted V mag; tolerate pre-vmag KONA output, which
    # wrote (ra, dec) 2-tuples
    return [SSMatch(designation=desigs[i],
                    ra=float(pred[i, 0]), dec=float(pred[i, 1]),
                    sep=float(sep_arcsec[i]), pa=float(pa_deg[i]),
                    predvmag=(entries[i][2] if len(entries[i]) > 2 else None),
                    norm_sep=float(norm_sep[i]),
                    sigma_along=(float(sigma[i]) if np.isfinite(sigma[i]) else None))
            for i in keep]


# ---------------------------------------------------------------------------
# Reference-catalog cross-match
#
# The reference-image pipeline runs SExtractor on each field's coadd mosaic
# and registers the catalog in the refimcatalogs table (cattype=1), so a
# chip's counterpart catalog is located from its diffimages row:
#     pid -> diffimages.rfid -> refimcatalogs.filename (s3://...)
# The catalog is staged and parsed once per rfid (many chips share one
# reference image), partitioned into star/galaxy KD-trees by CLASS_STAR,
# and all detections on a chip are matched in one vectorized pass (see
# AlertDataProvider.iter_sources / get_ref_matches).
#
# Matching is in sky coordinates: the mosaic does not share the chip's
# pixel grid, and every alertable source has reference coverage by
# construction (subtraction requires it), so "no match within radius"
# cleanly means "no counterpart above the reference-catalog depth".
# ---------------------------------------------------------------------------

REFCAT_CATTYPE = 1  # refimcatalogs.cattype of the mosaic SExtractor catalog

# Maximum separation for a reported match. TODO: tune against the measured
# chance-coincidence rate (rho * pi * r^2) once run over real fields.
REF_MATCH_RADIUS_ARCSEC = 5.0

# Keep at most this many matches per class (stars / galaxies), nearest first.
REF_MATCH_NMAX = 3

# CLASS_STAR partition: >= STAR_MIN -> star tree, < GALAXY_MAX -> galaxy
# tree. Equal thresholds make the split exhaustive; moving them apart
# excludes an unclassifiable middle band from both trees.
# TODO: settle the threshold(s) with the team (possible three-way split);
# CLASS_STAR is unreliable at faint mags, so each match carries its score.
REFCAT_STAR_MIN_CLASS = 0.5
REFCAT_GALAXY_MAX_CLASS = 0.5

# Mosaic pixel scale, to convert SExtractor pixel sizes to arcsec
# (awaicgen_pixelscale_absolute in cdf/awsBatchSubmitJobs_launch*.ini).
REFCAT_PIXEL_SCALE_ARCSEC = 0.11

# SExtractor writes 99.0 in MAG_*/MAGERR_* for failed measurements.
REFCAT_MAG_SENTINEL = 99.0

# Catalog columns kept by load_refcat(); the rest of the mosaic catalog's
# 115 columns are dropped at parse time. FLUX_RADIUS_1 is the second
# PHOT_FLUXFRAC entry (0.25,0.5,...) = the half-light radius; astropy's
# sextractor reader names vector-column elements NAME, NAME_1, NAME_2, ...
REFCAT_COLUMNS = (
    "NUMBER", "ALPHAWIN_J2000", "DELTAWIN_J2000", "FLAGS", "CLASS_STAR",
    "MAG_AUTO", "MAGERR_AUTO", "ELONGATION", "FWHM_IMAGE",
    "FLUX_RADIUS_1", "KRON_RADIUS",
)


@dataclass
class RefCatalog:
    """One reference image's catalog, partitioned for nearest-N matching.

    Built by load_refcat(). `coords` holds one astropy SkyCoord per class
    ("star" / "galaxy"; None when the class has no rows) -- astropy caches
    the KD-tree on the SkyCoord instance, so matching many detections
    against the same RefCatalog reuses one tree per class. `rows` maps a
    class-subset position back to its original catalog row, and `columns`
    holds the kept columns over the full catalog, in row order.
    """
    columns: dict[str, np.ndarray]
    coords: dict[str, Any]        # class -> SkyCoord of the subset, or None
    rows: dict[str, np.ndarray]   # class -> original row index per subset entry


def load_refcat(path: str) -> RefCatalog:
    """Parse a reference-image SExtractor catalog for cross-matching.

    Parameters
    ----------
    path : str
        Path to the staged catalog file (SExtractor ASCII_HEAD format).

    Returns
    -------
    RefCatalog
        The parsed, star/galaxy-partitioned catalog.

    Raises
    ------
    ValueError
        When the file is unreadable, empty, or missing expected columns: a
        recorded reference catalog is a required input, and `dev`'s
        degradation to "not run" shipped every alert with null matches.
    """
    from astropy import units as u
    from astropy.coordinates import SkyCoord
    from astropy.io import ascii as astropy_ascii

    try:
        # typed Any: pylance mis-infers astropy's ascii.read overloads
        table: Any = astropy_ascii.read(path, format="sextractor")
    except Exception as exc:
        raise ValueError(f"reference catalog {path} could not be parsed: {exc}") from exc
    if len(table) == 0:
        raise ValueError(f"reference catalog {path} is empty")
    missing = [c for c in REFCAT_COLUMNS if c not in table.colnames]
    if missing:
        raise ValueError(f"reference catalog {path} is missing columns {missing}"
                         " (SExtractor parameter file changed?)")

    columns = {name: np.asarray(table[name], dtype=float)
               for name in REFCAT_COLUMNS}
    class_star = columns["CLASS_STAR"]
    masks = {"star": class_star >= REFCAT_STAR_MIN_CLASS,
             "galaxy": class_star < REFCAT_GALAXY_MAX_CLASS}
    coords: dict[str, Any] = {}
    rows: dict[str, np.ndarray] = {}
    for cls, mask in masks.items():
        # np.flatnonzero keeps the subset -> original-row mapping that
        # match_refcat() needs to recover full catalog rows from KD-tree
        # indices (which are positions within the subset)
        idx = np.flatnonzero(mask)
        rows[cls] = idx
        coords[cls] = (SkyCoord(columns["ALPHAWIN_J2000"][idx] * u.deg,
                                columns["DELTAWIN_J2000"][idx] * u.deg)
                       if idx.size else None)
    return RefCatalog(columns=columns, coords=coords, rows=rows)


def _ref_match_from_row(columns: dict[str, np.ndarray], row: int,
                        sep: float, pa: float) -> RefMatch:
    """Build one RefMatch from catalog row `row` at the given sep/PA."""
    def val(name: str) -> float:
        return float(columns[name][row])

    mag: float | None = val("MAG_AUTO")
    mag_err: float | None = val("MAGERR_AUTO")
    if mag is not None and mag >= REFCAT_MAG_SENTINEL:
        mag = mag_err = None
    return RefMatch(
        source_id=str(int(val("NUMBER"))),
        ra=val("ALPHAWIN_J2000"), dec=val("DELTAWIN_J2000"),
        sep=sep, pa=pa,
        class_star=val("CLASS_STAR"), flags=int(val("FLAGS")),
        mag_auto=mag, mag_err_auto=mag_err,
        elong=val("ELONGATION"),
        fwhm=val("FWHM_IMAGE") * REFCAT_PIXEL_SCALE_ARCSEC,
        half_light_radius=val("FLUX_RADIUS_1") * REFCAT_PIXEL_SCALE_ARCSEC,
        kron_radius=val("KRON_RADIUS"),
    )


def _nearest_within(src: Any, coords: Any, radius_arcsec: float,
                    n_max: int) -> list[tuple[int, int, float, float]]:
    """The nearest `n_max` catalog rows within `radius_arcsec` of each source.

    Shared by match_refcat() and match_gaiacat(). One KD-tree query on
    unit vectors for the ``n_max`` nearest rows per source with a chord
    distance bound, then separation and position angle (astropy, on the
    hits only) and the same ``sep <= radius`` mask as before.

    This replaced a loop over ``match_to_catalog_sky(nthneighbor=n)`` on
    2026-09-23. That call is the same KD-tree query keeping only rank n,
    and when catalog rows share a position the ranks tie, so it returned
    the SAME row for every rank (3C 273's 16 absorption-line rows came
    back as one row three times; ~0.1% of rows in that pixel, none in
    others). One query for k rows returns k distinct rows. Measured on a
    chip's 20k detections vs 300-200k catalog rows: 1.3-3.7x faster than
    the loop, identical indices wherever positions are not tied.

    Parameters
    ----------
    src, coords : astropy.coordinates.SkyCoord
        Detection positions (1-D) and catalog positions (1-D, non-empty).
    radius_arcsec : float
        Maximum separation to report.
    n_max : int
        Rows kept per source.

    Returns
    -------
    list of (source index, catalog index, sep [arcsec], pa [deg E of N])
        Grouped by source in input order, nearest first; ties in
        separation are broken by catalog index, so the order is
        deterministic.
    """
    from scipy.spatial import cKDTree

    n_src, n_cat = len(src), len(coords)
    if n_src == 0 or n_cat == 0 or n_max <= 0:
        return []
    k = min(n_max, n_cat)
    # plain arrays from here on: indexing SkyCoord objects per hit pair
    # cost more than the whole old loop (measured 2026-09-23)
    src_ra, src_dec = np.radians(src.ra.deg), np.radians(src.dec.deg)
    cat_ra, cat_dec = np.radians(coords.ra.deg), np.radians(coords.dec.deg)
    cat_xyz = _unit_vectors(cat_ra, cat_dec)
    src_xyz = _unit_vectors(src_ra, src_dec)
    chord = 2.0 * np.sin(np.radians(radius_arcsec / 3600.0) / 2.0)
    dist, idx = cKDTree(cat_xyz).query(src_xyz, k=k,
                                       distance_upper_bound=chord * (1.0 + 1e-9))
    dist = np.asarray(dist).reshape(n_src, k)
    idx = np.asarray(idx).reshape(n_src, k)
    ii, jj = np.nonzero(np.isfinite(dist))                  # misses are inf
    if ii.size == 0:
        return []
    cat_idx = idx[ii, jj]
    sep, pa = _sep_pa(src_ra[ii], src_dec[ii], cat_ra[cat_idx], cat_dec[cat_idx])
    keep = sep <= radius_arcsec                             # exact angular test
    ii, cat_idx, sep, pa = ii[keep], cat_idx[keep], sep[keep], pa[keep]
    order = np.lexsort((cat_idx, sep, ii))
    return [(int(ii[o]), int(cat_idx[o]), float(sep[o]), float(pa[o]))
            for o in order]


def _unit_vectors(ra_rad: np.ndarray, dec_rad: np.ndarray) -> np.ndarray:
    """(N, 3) unit vectors for positions in radians."""
    cos_dec = np.cos(dec_rad)
    return np.column_stack((cos_dec * np.cos(ra_rad), cos_dec * np.sin(ra_rad),
                            np.sin(dec_rad)))


def _sep_pa(ra1: np.ndarray, dec1: np.ndarray, ra2: np.ndarray,
            dec2: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Separation [arcsec] and position angle [deg, E of N] from 1 to 2,
    all in radians in; the Vincenty and position-angle formulas astropy's
    ``separation`` / ``position_angle`` use, so results agree to rounding."""
    dra = ra2 - ra1
    sin_dra, cos_dra = np.sin(dra), np.cos(dra)
    sin_d1, cos_d1 = np.sin(dec1), np.cos(dec1)
    sin_d2, cos_d2 = np.sin(dec2), np.cos(dec2)
    num1 = cos_d2 * sin_dra
    num2 = cos_d1 * sin_d2 - sin_d1 * cos_d2 * cos_dra
    den = sin_d1 * sin_d2 + cos_d1 * cos_d2 * cos_dra
    sep = np.degrees(np.arctan2(np.hypot(num1, num2), den)) * 3600.0
    pa = np.degrees(np.arctan2(num1, num2)) % 360.0
    return sep, pa


def match_refcat(ra: Any, dec: Any, catalog: RefCatalog,
                 radius_arcsec: float = REF_MATCH_RADIUS_ARCSEC,
                 n_max: int = REF_MATCH_NMAX,
                 ) -> list[tuple[list[RefMatch], list[RefMatch]]]:
    """Match detection positions against a reference catalog.

    One vectorized pass for any number of detections: per class the
    nth-nearest catalog neighbor of every detection is queried for
    n = 1..n_max (astropy reuses the KD-tree cached on the class
    SkyCoord), then matches beyond `radius_arcsec` are dropped --
    nthneighbor always returns something, so the radius is a mask on the
    result, not a query parameter. This is also why the per-class match
    count doubles as a crowding diagnostic: len == n_max means the
    neighborhood may extend beyond what is reported.

    Parameters
    ----------
    ra, dec : float or array-like
        Detection position(s), ICRS [deg].
    catalog : RefCatalog
        The parsed catalog from load_refcat().
    radius_arcsec : float, optional
        Maximum separation to report.
    n_max : int, optional
        Keep at most this many matches per class, nearest first.

    Returns
    -------
    list of (list of RefMatch, list of RefMatch)
        Per detection, in input order: (star matches, galaxy matches),
        each nearest-first and at most `n_max` long.
    """
    from astropy import units as u
    from astropy.coordinates import SkyCoord

    ra = np.atleast_1d(np.asarray(ra, dtype=float))
    dec = np.atleast_1d(np.asarray(dec, dtype=float))
    src = SkyCoord(ra * u.deg, dec * u.deg)
    results: list[tuple[list[RefMatch], list[RefMatch]]] = \
        [([], []) for _ in range(ra.size)]

    for slot, cls in enumerate(("star", "galaxy")):
        coords = catalog.coords[cls]
        if coords is None:
            continue  # class has no catalog rows
        subset_to_row = catalog.rows[cls]
        # nearest-first, distinct rows even at tied positions
        for i, sub_idx, sep_arcsec, pa_deg in _nearest_within(
                src, coords, radius_arcsec, n_max):
            results[i][slot].append(_ref_match_from_row(
                catalog.columns, int(subset_to_row[sub_idx]), sep_arcsec, pa_deg))
    return results


@dataclass
class NedCatalog:
    """One sky slice of a catalog, ready to match (NED's, NED-LVS's and Gaia's).

    Built by build_nedcat(), build_lvscat() and build_gaiacat(). `columns`
    holds the catalog's columns over the kept rows. `coords` is one astropy
    SkyCoord over those rows (astropy caches the KD-tree on it, so every
    detection on a chip reuses one tree), or None when no rows survived,
    which matches to [] rather than to "not run".
    """
    columns: dict[str, np.ndarray]
    coords: Any                   # SkyCoord over the kept rows, or None
    n_input: int = 0              # rows before selection, for logging


# ---------------------------------------------------------------------------
# NED cross-match
#
# The nearest NED objects to each detection, as candidate host galaxies:
# where refMatch answers "is there a galaxy here in our own reference
# image", this one answers "is this a known extragalactic object, and what
# is its redshift". The matcher only ever sees column arrays: the packet
# stage reads the chip's cone of the team's order-6 copy of the object
# directory (rapidpipe.science.catalogs.readers.Hp6NedReader). Geometry is
# identical to the reference-catalog match.
# ---------------------------------------------------------------------------

# Maximum separation for a reported match. Larger than
# REF_MATCH_RADIUS_ARCSEC because NED positions are heterogeneous (the
# preferred position comes from whichever catalog supplied the preferred
# name) and a transient sits at a physical offset from its host's
# catalogued center. TODO: tune with the shifted-position null test (offset
# every detection by +60" in Dec and count matches = the empirical
# false-association rate); see dev's alerts/scratch/ned-crossmatch-design-notes.md
NED_MATCH_RADIUS_ARCSEC = 10.0

# Keep at most this many matches, nearest first.
NED_MATCH_NMAX = 3

# Column names the matcher works in, independent of access path. Readers
# must deliver missing numerics as NaN and missing strings as None. Only
# prefname/ra/dec are required; the rest are filled with nulls when a
# backend lacks them.
NED_COLUMNS = ("prefname", "ra", "dec", "ptype", "z", "zunc", "zflag")
NED_REQUIRED_COLUMNS = ("prefname", "ra", "dec")

# Numerical slack added to every query cone so a NED object exactly at the
# match radius from the outermost detection is still inside the slice.
NED_CONE_SLACK_ARCSEC = 1.0

# ===========================================================================
# HOST-CANDIDATE SELECTION: the main tunable of this cross-match.
# Change it in select_host_candidates() and nowhere else; the matcher and
# the stage route through that one function.
#
# Why: NED's object directory is not a galaxy catalog, it is every source
# every ingested survey reported. Measured on the HLTDS-like field
# 2026-09-14 (3.88' cone, 566 objects): IrS 482 (85%), UvS 67 (12%),
# G 12 (2%), RadioS 3, SN 2. Chance-coincidence rho*pi*r^2 per detection
# at 10": 1.04 unselected (a spurious "host" on essentially every alert)
# vs 0.022 selected, ~47x purity. Matching that by radius instead would
# need ~1.5", far too tight for host association. The two are not
# interchangeable levers. The excluded rows are not worthless, but "a
# survey detected something here" is already answered, from our own deeper
# mosaic, by refGalaxyMatches.
#
# SETTLED 2026-09-22: the local copy and NED's TAP table agree, ptype /
# prefphytype is empty for 96-99% of rows; the web service's populated
# "Type" (IrS/UvS...) was the outlier. The measurements above were taken
# through the web service, so the type mix they quote is not what this
# code now sees; the row counts and chance-coincidence rates still hold.
#
# DISABLED by default (Emily, 2026-09-18), pending a re-evaluation against
# the local HATS copy of NED (release 36.1_20260527_v2): in the two leaf
# files inspected, 96-99% of rows carry an empty ptype, so the allowlist-
# or-redshift rule keeps only 0.2-2.5% of NED. Cost while off, measured
# 2026-09-14: ~1 chance-coincidence match per detection at 10", so
# nedMatches is populated on essentially every alert and the emitted
# `type` is what tells a host from a catalogue detection. NED_MATCH_NMAX
# (3) caps the volume. The switch is [packet] ned_host_selection; the
# rule's own pieces below stay here until the rule is rewritten.
# ===========================================================================

# NED preferred types accepted as candidate hosts. Excludes GGroup/GClstr
# (system centroids, degree-scale), PofG (a knot inside a galaxy that is
# itself catalogued), stellar and "!"-prefixed Galactic types, and the
# wavelength-domain types IrS/UvS/RadioS/XrayS/GammaS/VisS (position
# uncertainties of 10"-1000").
NED_HOST_TYPES = frozenset({"G", "GPair", "GTrpl", "G_Lens", "QSO"})

# Escape hatch against the completeness cut: an untyped or IrS-typed entry
# carrying a redshift is almost certainly a real galaxy NED has not
# classified, and at Roman depth faint hosts are disproportionately the
# unclassified ones. Cheap, because redshifts are rare among those rows.
# Tighten to spectroscopic only by also requiring zflag[0] == "S".
NED_KEEP_ANY_TYPE_WITH_REDSHIFT = True


def select_host_candidates(ptype: Any, z: Any, enabled: bool = True,
                           keep_any_type_with_redshift: bool = NED_KEEP_ANY_TYPE_WITH_REDSHIFT,
                           ) -> np.ndarray:
    """Boolean mask of NED rows to treat as candidate host galaxies.

    The single point of change for which NED objects can become a match;
    see the comment block above for the measurements behind it.

    Parameters
    ----------
    ptype : array-like
        NED preferred object type per row; None/"" for unclassified.
    z : array-like
        NED preferred redshift per row; NaN where absent.
    enabled : bool, optional
        False keeps every row (the production default, see above).
    keep_any_type_with_redshift : bool, optional
        The escape hatch.

    Returns
    -------
    numpy.ndarray of bool
        True for rows eligible to be matched. All True when not `enabled`.
    """
    ptype = np.asarray(ptype, dtype=object)
    z = np.asarray(z, dtype=float)

    if not enabled:
        return np.ones(ptype.shape, dtype=bool)

    # Explicit loop over a frozenset: row counts are hundreds, and `in`
    # handles None/"" without the dtype games np.isin would need.
    keep = np.array([p in NED_HOST_TYPES for p in ptype], dtype=bool)
    if keep_any_type_with_redshift:
        keep |= np.isfinite(z)
    return keep


def build_nedcat(table: dict[str, Any], select_hosts: bool = False) -> NedCatalog | None:
    """Apply the host-candidate selection and build the match tree.

    Parameters
    ----------
    table : dict
        Column arrays keyed by NED_COLUMNS. prefname/ra/dec required;
        ptype/z/zunc/zflag filled with nulls when the backend lacks them.
    select_hosts : bool, optional
        Apply select_host_candidates(); off by default, `dev`'s setting.

    Returns
    -------
    NedCatalog or None
        None (with a logged warning) when required columns are missing;
        the cross-match then degrades to "not run", not to "no matches".
    """
    from astropy import units as u
    from astropy.coordinates import SkyCoord

    missing = [c for c in NED_REQUIRED_COLUMNS if c not in table]
    if missing:
        logger.warning("NED slice is missing required columns %s; "
                       "cross-match skipped", missing)
        return None

    n_input = len(np.asarray(table["prefname"], dtype=object))
    columns: dict[str, np.ndarray] = {}
    for name in NED_COLUMNS:
        numeric = name in ("ra", "dec", "z", "zunc")
        if name in table:
            values = table[name]
        else:
            values = np.full(n_input, np.nan if numeric else None,
                             dtype=float if numeric else object)
        columns[name] = np.asarray(values, dtype=float if numeric else object)

    keep = select_host_candidates(columns["ptype"], columns["z"], enabled=select_hosts)
    columns = {name: values[keep] for name, values in columns.items()}
    n_kept = int(keep.sum())
    logger.debug("NED slice: %d rows, %d candidate hosts kept",
                 n_input, n_kept)

    coords = (SkyCoord(columns["ra"] * u.deg, columns["dec"] * u.deg)
              if n_kept else None)
    return NedCatalog(columns=columns, coords=coords, n_input=n_input)


def _ned_match_from_row(columns: dict[str, np.ndarray], row: int,
                        sep: float, pa: float) -> NedMatch:
    """Build one NedMatch from slice row `row` at the given sep/PA.

    Absent values become None, not NaN or "": the alert schema types
    z/zunc/type/zflag as nullable unions, and a NaN would serialize as a
    number that is not one.
    """
    def text(name: str) -> str | None:
        value = columns[name][row]
        return (str(value).strip() or None) if value is not None else None

    def number(name: str) -> float | None:
        value = float(columns[name][row])
        return value if np.isfinite(value) else None

    return NedMatch(
        prefname=str(columns["prefname"][row]),
        ra=float(columns["ra"][row]), dec=float(columns["dec"][row]),
        sep=sep, pa=pa,
        ptype=text("ptype"), z=number("z"),
        zunc=number("zunc"), zflag=text("zflag"),
    )


def match_nedcat(ra: Any, dec: Any, catalog: NedCatalog,
                 radius_arcsec: float = NED_MATCH_RADIUS_ARCSEC,
                 n_max: int = NED_MATCH_NMAX,
                 ) -> list[list[NedMatch]]:
    """Match detection positions against a NED slice.

    Same vectorized nearest-N strategy as match_refcat(), with one tree
    instead of a star/galaxy pair: one KD-tree query for the n_max nearest
    candidate hosts of every detection within `radius_arcsec` (see
    _nearest_within). A result of length n_max means the neighborhood may
    extend beyond what is reported.

    Parameters
    ----------
    ra, dec : float or array-like
        Detection position(s), ICRS [deg].
    catalog : NedCatalog
        The slice from build_nedcat().
    radius_arcsec : float, optional
        Maximum separation to report.
    n_max : int, optional
        Keep at most this many matches, nearest first.

    Returns
    -------
    list of list of NedMatch
        Per detection, in input order, nearest-first and at most `n_max`
        long. An empty list means "no candidate host within the radius";
        "could not run" is signalled by the caller, not here.
    """
    from astropy import units as u
    from astropy.coordinates import SkyCoord

    ra = np.atleast_1d(np.asarray(ra, dtype=float))
    dec = np.atleast_1d(np.asarray(dec, dtype=float))
    results: list[list[NedMatch]] = [[] for _ in range(ra.size)]

    coords = catalog.coords
    if coords is None:
        return results  # no candidate hosts in this slice

    src = SkyCoord(ra * u.deg, dec * u.deg)
    # nearest-first, distinct rows even at tied positions
    for i, cat_idx, sep_arcsec, pa_deg in _nearest_within(src, coords,
                                                          radius_arcsec, n_max):
        results[i].append(_ned_match_from_row(catalog.columns, cat_idx,
                                              sep_arcsec, pa_deg))
    return results


# ---------------------------------------------------------------------------
# NED-LVS cross-match
#
# The nearest NED-LVS galaxies to each detection. NED-LVS is NED's vetted
# local-volume sample (D < 1000 Mpc, ~2.1 M galaxies) and carries what the
# object directory lacks: adopted distances, angular diameters, photometry,
# SFR and stellar mass. Ingested by the catalog store (ingest-lvs) into
# <prefix>/lvs/nedlvs.parquet and read by LvsReader, which holds the whole
# table in memory and answers the NED reader's cone contract. The geometry
# (_nearest_within), the per-chip cone and the three-state
# null/[]/populated contract are the NED cross-match's, reused as they are;
# only the columns and the match record differ. Every LVS row is a galaxy,
# so there is no selection step.
#
# Nearest LVS_MATCH_NMAX within LVS_MATCH_RADIUS_ARCSEC for now. The planned
# follow-up is a directional-light-radius criterion built from Diam,
# Diam_ba and Diam_pa, which is why those columns are carried.
# ---------------------------------------------------------------------------

# Maximum separation for a reported match. Wider than NED's 10": LVS
# galaxies are nearby and subtend arcminutes, so a transient at a real
# physical offset from its host sits well outside 10", and at LVS's ~51
# objects/deg^2 the chance-coincidence rate rho*pi*r^2 at 30" is 0.011 per
# detection (NED's at 10" is ~1).
LVS_MATCH_RADIUS_ARCSEC = 30.0

# Keep at most this many matches, nearest first.
LVS_MATCH_NMAX = 3

# Columns the matcher works in: the NED-LVS FITS names, as the parquet
# keeps them and as the LvsMatch attributes are spelled. The reader delivers
# exactly these: missing numerics as NaN, missing strings as None,
# logicals as bool. Only objname/ra/dec are required; the rest are filled
# with nulls when a backend lacks them.
LVS_STRING_COLUMNS = ("objname", "objtype", "z_tech", "DistMpc_method")
LVS_BOOL_COLUMNS = ("z_qual", "Diam_qual")
LVS_NUMERIC_COLUMNS = ("ra", "dec", "z", "z_unc",
                       "DistMpc", "DistMpc_unc", "Diam", "Diam_ba", "Diam_pa",
                       "ebv", "m_Ks", "m_Ks_unc", "m_W1", "m_W1_unc",
                       "m_NUV", "m_NUV_unc", "SFR_hybrid", "SFR_hybrid_unc",
                       "Mstar", "Mstar_unc")
LVS_COLUMNS = LVS_STRING_COLUMNS + LVS_BOOL_COLUMNS + LVS_NUMERIC_COLUMNS
LVS_REQUIRED_COLUMNS = ("objname", "ra", "dec")


def _known(value: Any, cast: Callable[[Any], Any]) -> Any:
    """``cast(value)``, or None when the catalog does not know it (None or NaN).

    A catalog's int or logical null stays null on the wire (00.10): read as
    0 or False it would look like a real value (Emily, 2026-12-08).
    """
    if value is None or (isinstance(value, (float, np.floating)) and np.isnan(value)):
        return None
    return cast(value)


def build_lvscat(table: dict[str, Any]) -> NedCatalog | None:
    """Build the match tree over a NED-LVS slice.

    Parameters
    ----------
    table : dict
        Column arrays keyed by LVS_COLUMNS. objname/ra/dec required; the
        rest filled with nulls (NaN / None) when absent.

    Returns
    -------
    NedCatalog or None
        The tree-built slice; None (with a logged warning) when required
        columns are missing, so the cross-match degrades to "not run".
        An empty slice has coords=None and matches to [].
    """
    from astropy import units as u
    from astropy.coordinates import SkyCoord

    missing = [c for c in LVS_REQUIRED_COLUMNS if c not in table]
    if missing:
        logger.warning("NED-LVS slice is missing required columns %s; "
                       "cross-match skipped", missing)
        return None

    n = len(np.asarray(table["objname"], dtype=object))
    columns: dict[str, np.ndarray] = {}
    for name in LVS_COLUMNS:
        if name in LVS_NUMERIC_COLUMNS:
            dtype, fill = float, np.nan
        else:                                  # strings, and logicals with None for unknown
            dtype, fill = object, None
        values = table[name] if name in table else np.full(n, fill, dtype=dtype)
        columns[name] = np.asarray(values, dtype=dtype)
    logger.debug("NED-LVS slice: %d rows", n)

    coords = (SkyCoord(columns["ra"] * u.deg, columns["dec"] * u.deg)
              if n else None)
    return NedCatalog(columns=columns, coords=coords, n_input=n)


def _lvs_match_from_row(columns: dict[str, np.ndarray], row: int,
                        sep: float, pa: float) -> LvsMatch:
    """Build one LvsMatch from slice row `row` at the given sep/PA.

    Absent values become None, never NaN or "" (the schema types them as
    nullable unions). The LvsMatch attributes are the column names (except
    objname -> prefname), so the optional fields are assembled by name from
    the three column groups.
    """
    def text(name: str) -> str | None:
        value = columns[name][row]
        return (str(value).strip() or None) if value is not None else None

    def number(name: str) -> float | None:
        value = float(columns[name][row])
        return value if np.isfinite(value) else None

    optional: dict[str, Any] = {}
    optional.update({name: text(name) for name in LVS_STRING_COLUMNS
                     if name != "objname"})
    optional.update({name: _known(columns[name][row], bool) for name in LVS_BOOL_COLUMNS})
    optional.update({name: number(name) for name in LVS_NUMERIC_COLUMNS
                     if name not in ("ra", "dec")})
    return LvsMatch(prefname=str(columns["objname"][row]),
                    ra=float(columns["ra"][row]), dec=float(columns["dec"][row]),
                    sep=sep, pa=pa, **optional)


def match_lvscat(ra: Any, dec: Any, catalog: NedCatalog,
                 radius_arcsec: float = LVS_MATCH_RADIUS_ARCSEC,
                 n_max: int = LVS_MATCH_NMAX,
                 ) -> list[list[LvsMatch]]:
    """Match detection positions against a NED-LVS slice.

    match_nedcat() with the LVS row builder: one KD-tree query for the
    n_max nearest galaxies of every detection within `radius_arcsec` (see
    _nearest_within). A result of length n_max means the neighborhood may
    extend beyond what is reported.

    Returns
    -------
    list of list of LvsMatch
        Per detection, in input order, nearest-first and at most `n_max`
        long. An empty list means "no LVS galaxy within the radius";
        "could not run" is signalled by the caller, not here.
    """
    from astropy import units as u
    from astropy.coordinates import SkyCoord

    ra = np.atleast_1d(np.asarray(ra, dtype=float))
    dec = np.atleast_1d(np.asarray(dec, dtype=float))
    results: list[list[LvsMatch]] = [[] for _ in range(ra.size)]

    coords = catalog.coords
    if coords is None:
        return results  # no LVS galaxies in this slice

    src = SkyCoord(ra * u.deg, dec * u.deg)
    for i, cat_idx, sep_arcsec, pa_deg in _nearest_within(src, coords,
                                                          radius_arcsec, n_max):
        results[i].append(_lvs_match_from_row(catalog.columns, cat_idx,
                                              sep_arcsec, pa_deg))
    return results


# ---------------------------------------------------------------------------
# Gaia cross-match
#
# The nearest Gaia DR3 sources to each detection: a star veto / variable-
# star tag for the bulge, where NED has nothing. The local copy is the
# 28-column projection of LINCC's HATS catalog that alerts/catalog_store.py
# (ingest-gaia) writes, read per chip by alerts/catalog_readers.py
# GaiaReader, one cone per chip. The geometry (_nearest_within) and the
# three-state null/[]/populated contract are the reference-catalog match's.
#
# What differs is the epoch. Gaia positions are given at the catalog's
# reference epoch (J2016.0 for DR3) and bulge stars move; by Roman's first
# season that is 11 years of drift. So, once per chip, every Gaia row in
# the cone is moved to the exposure's epoch by its proper motion BEFORE the
# tree is built (propagate_positions), and the fetched cone is widened by
# the largest drift any Gaia star can have over that interval so a star
# that moves INTO the chip's cone is not missed (GAIA_PM_MAX_ARCSEC_PER_YEAR).
# A new Gaia release resets the clock: the reference epoch comes from the
# copy's ingest record, not from here.
# ---------------------------------------------------------------------------

# Maximum separation for a reported match. Gaia's astrometry is ~mas and
# Roman's ~0.1", so a true counterpart sits well inside 1"; the radius is
# generous for unmodelled motion. In the bulge (1.27 M Gaia sources per
# deg^2) the chance-coincidence rate rho*pi*r^2 at 1" is ~0.3 per
# detection -- consumers must cut on `sep`.
GAIA_MATCH_RADIUS_ARCSEC = 1.0

# Keep at most this many matches, nearest first.
GAIA_MATCH_NMAX = 3

# Largest proper motion in Gaia: Barnard's star, 10.4"/yr. The chip cone
# is widened by this times the epoch offset so any star that could drift
# into the cone is fetched; ~120" for an 11-year offset, which roughly
# doubles the bulge cone's rows (still one parquet row group).
GAIA_PM_MAX_ARCSEC_PER_YEAR = 11.0

# Reference epoch used when the reader does not state one (a bare
# callable in tests). Gaia DR3 positions are at J2016.0.
GAIA_DEFAULT_REF_EPOCH = 2016.0

# Columns the matcher works in -- the Gaia DR3 gaia_source names, as the
# local copy keeps them and the GaiaMatch attributes are spelled. The
# reader delivers exactly these: missing numerics as NaN, ints as 0,
# bools as False, the variability flag as its string. The copy also holds
# the position/proper-motion errors and astrometric_excess_noise, which
# nothing reads yet.
GAIA_INT_COLUMNS = ("source_id", "non_single_star", "ipd_frac_multi_peak")
GAIA_BOOL_COLUMNS = ("duplicated_source", "in_qso_candidates", "in_galaxy_candidates")
GAIA_STRING_COLUMNS = ("phot_variable_flag",)
GAIA_NUMERIC_COLUMNS = ("ra", "dec", "pmra", "pmdec", "parallax", "parallax_error",
                        "ruwe", "phot_g_mean_mag", "phot_bp_mean_mag",
                        "phot_rp_mean_mag", "bp_rp", "phot_g_mean_flux_over_error",
                        "classprob_dsc_combmod_star", "classprob_dsc_combmod_galaxy",
                        "classprob_dsc_combmod_quasar")
GAIA_COLUMNS = GAIA_INT_COLUMNS + GAIA_BOOL_COLUMNS + GAIA_STRING_COLUMNS + GAIA_NUMERIC_COLUMNS
GAIA_REQUIRED_COLUMNS = ("source_id", "ra", "dec")

# Gaia's phot_variable_flag value meaning "classified variable" (the other
# value is "NOT_AVAILABLE": not analysed, which is most sources).
GAIA_VARIABLE_FLAG = "VARIABLE"


def epoch_offset_years(mjd: float, ref_epoch: float) -> float:
    """Years from the Julian epoch `ref_epoch` (e.g. 2016.0) to `mjd`."""
    ref_mjd = 51544.5 + (ref_epoch - 2000.0) * 365.25     # J2000.0 = MJD 51544.5
    return (mjd - ref_mjd) / 365.25


def propagate_positions(ra: np.ndarray, dec: np.ndarray, pmra: np.ndarray,
                        pmdec: np.ndarray, dt_years: float,
                        ) -> tuple[np.ndarray, np.ndarray]:
    """Move catalog positions by proper motion over `dt_years`.

    Linear in time: ``dec += pmdec * dt`` and ``ra += pmra * dt / cos(dec)``,
    with Gaia's `pmra` already including the cos(dec) factor and both in
    mas/yr. A missing proper motion (NaN) moves nothing. Parallactic
    motion is ignored (< 1 mas for all but the nearest stars; a Roman
    pixel is 110 mas). Accurate to well under 0.1" for any Gaia star over
    decades, except the handful within a few parsecs, which a 1" match
    radius still absorbs.
    """
    ra = np.asarray(ra, dtype=float)
    dec = np.asarray(dec, dtype=float)
    dra = np.nan_to_num(np.asarray(pmra, dtype=float)) * dt_years / 3.6e6
    ddec = np.nan_to_num(np.asarray(pmdec, dtype=float)) * dt_years / 3.6e6
    new_dec = np.clip(dec + ddec, -90.0, 90.0)
    new_ra = (ra + dra / np.cos(np.radians(dec))) % 360.0
    return new_ra, new_dec


def build_gaiacat(table: dict[str, Any], dt_years: float = 0.0) -> NedCatalog | None:
    """Propagate a Gaia slice to the detection epoch and build its tree.

    Parameters
    ----------
    table : dict
        Column arrays keyed by GAIA_COLUMNS. source_id/ra/dec required; the
        rest filled with nulls (NaN / 0 / False / None) when absent.
    dt_years : float, optional
        Years from the catalog's reference epoch to the exposure; the
        slice's `ra`/`dec` are replaced by the propagated positions.

    Returns
    -------
    NedCatalog or None
        The tree-built slice; None (with a
        logged warning) when required columns are missing -- the cross-
        match then degrades to "not run". An empty slice has coords=None
        and matches to [].
    """
    from astropy import units as u
    from astropy.coordinates import SkyCoord

    missing = [c for c in GAIA_REQUIRED_COLUMNS if c not in table]
    if missing:
        logger.warning("Gaia slice is missing required columns %s; "
                       "cross-match skipped", missing)
        return None

    n = len(np.asarray(table["source_id"]))
    columns: dict[str, np.ndarray] = {}
    for name in GAIA_COLUMNS:
        if name in GAIA_NUMERIC_COLUMNS:
            dtype, fill = float, np.nan
        elif name == "source_id":              # required, so never filled
            dtype, fill = np.int64, 0
        else:                                  # strings, and flag ints and bools with None for unknown
            dtype, fill = object, None
        values = table[name] if name in table else np.full(n, fill, dtype=dtype)
        columns[name] = np.asarray(values, dtype=dtype)
    if n and dt_years:
        columns["ra"], columns["dec"] = propagate_positions(
            columns["ra"], columns["dec"], columns["pmra"], columns["pmdec"], dt_years)
    logger.debug("Gaia slice: %d rows, propagated %.2f yr", n, dt_years)

    coords = (SkyCoord(columns["ra"] * u.deg, columns["dec"] * u.deg)
              if n else None)
    return NedCatalog(columns=columns, coords=coords, n_input=n)


def _gaia_match_from_row(columns: dict[str, np.ndarray], row: int,
                         sep: float, pa: float) -> GaiaMatch:
    """Build one GaiaMatch from slice row `row` at the given sep/PA.

    Absent values become None (the schema types them as nullable unions),
    ints and bools included (00.10; they were 0 and False); the variability
    flag string becomes the boolean "is VARIABLE", None without one.
    """
    def number(name: str) -> float | None:
        value = float(columns[name][row])
        return value if np.isfinite(value) else None

    optional: dict[str, Any] = {}
    optional.update({name: _known(columns[name][row], int) for name in GAIA_INT_COLUMNS
                     if name != "source_id"})
    optional.update({name: _known(columns[name][row], bool) for name in GAIA_BOOL_COLUMNS})
    optional.update({name: number(name) for name in GAIA_NUMERIC_COLUMNS
                     if name not in ("ra", "dec")})
    optional["phot_variable_flag"] = _known(columns["phot_variable_flag"][row],
                                            lambda flag: str(flag).strip() == GAIA_VARIABLE_FLAG)
    return GaiaMatch(source_id=int(columns["source_id"][row]),
                     ra=float(columns["ra"][row]), dec=float(columns["dec"][row]),
                     sep=sep, pa=pa, **optional)


def match_gaiacat(ra: Any, dec: Any, catalog: NedCatalog,
                  radius_arcsec: float = GAIA_MATCH_RADIUS_ARCSEC,
                  n_max: int = GAIA_MATCH_NMAX,
                  ) -> list[list[GaiaMatch]]:
    """Match detection positions against a (propagated) Gaia slice.

    One KD-tree query for the
    n_max nearest sources of every detection within `radius_arcsec` (see
    _nearest_within). Per detection, in input order, nearest first and at
    most `n_max` long; an empty list means "no Gaia source within the
    radius"; "could not run" is signalled by the provider, not here.
    """
    from astropy import units as u
    from astropy.coordinates import SkyCoord

    ra = np.atleast_1d(np.asarray(ra, dtype=float))
    dec = np.atleast_1d(np.asarray(dec, dtype=float))
    results: list[list[GaiaMatch]] = [[] for _ in range(ra.size)]

    coords = catalog.coords
    if coords is None:
        return results  # no Gaia sources in this slice

    src = SkyCoord(ra * u.deg, dec * u.deg)
    for i, cat_idx, sep_arcsec, pa_deg in _nearest_within(src, coords,
                                                          radius_arcsec, n_max):
        results[i].append(_gaia_match_from_row(catalog.columns, cat_idx,
                                               sep_arcsec, pa_deg))
    return results


# ---------------------------------------------------------------------------
# Per-image passes: `dev`'s provider methods, over plain records
# ---------------------------------------------------------------------------

def ss_candidate(matches: "list[SSMatch] | None") -> "bool | None":
    """``diaSource.isSSCandidate``: the source's first ssMatch is inside its ellipse.

    None when the match did not run (``matches`` None), as `dev`'s
    ``AlertDataProvider.get_ss_matches``; else True when the first match
    (the smallest ``norm_sep``, :func:`match_ss_predictions`) has
    ``norm_sep`` at most 1, for a source of either sign: a negative one
    there is most likely the object's own hole in the reference (a slow
    mover), no more a transient. `dev` flags a source whose nearest match is
    within 0.5 arcsec (rapid_docs decision-ss-match-uncertainty).
    """
    if matches is None:
        return None
    return bool(matches and matches[0].norm_sep is not None and matches[0].norm_sep <= 1.0)
