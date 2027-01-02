"""Spatial derivations from a sky position or a WCS: HEALPix indexes, tiles, sky cells, separations.

Pure functions over numpy/healpy and the closed-form Roman tessellation
only -- no other `rapidpipe` import, no settings, no database -- so
``rapidpipe.foundation`` can derive a row's sky cell, and the reference's
coverage its tiles, without importing ``rapidpipe.science``
(``tests/unit/test_dependency_direction.py``). They give the ``hp6``,
``hp9``, ``field`` and ``overlapfields`` columns the image tables carry.
``rapidpipe.science.spatial`` re-exports them beside the crossmatch
helpers built on the same tessellation.

``tessellation_field`` wraps ``database.modules.utils.roman_tessellation_db.
RomanTessellationClosedForm``, which is arithmetic with no file and no I/O.

``overlapping_fields`` finds every tile an image touches by exact geometry:
the image's edges as great circles against the tessellation's axis-aligned
RA/Dec tile rectangles, not a bounding box or a grid of samples.
"""

from __future__ import annotations

import math
from functools import lru_cache
from typing import Iterable

import healpy as hp
import numpy as np

from database.modules.utils.roman_tessellation_db import RomanTessellationClosedForm

#: Level-6 and level-9 HEALPix NSIDE.
_NSIDE6 = 2 ** 6
_NSIDE9 = 2 ** 9


def healpix_indexes(ra: float, dec: float) -> tuple[int, int]:
    """Return ``(hp6, hp9)``: the level-6 and level-9 NESTED HEALPix indexes.

    ``hp.ang2pix(nside, ra, dec, nest=True, lonlat=True)`` at ``nside=64``
    and ``nside=512``.
    """
    hp6 = int(hp.ang2pix(_NSIDE6, ra, dec, nest=True, lonlat=True))
    hp9 = int(hp.ang2pix(_NSIDE9, ra, dec, nest=True, lonlat=True))
    return hp6, hp9


#: The HEALPix level of a sky cell: 13.7 arcminutes across, about two detectors. One small region
#: (a program of 67 fields on the Kepler field) is 12 of them, and a field with its neighbours is in
#: at most 4.
SKY_CELL_LEVEL = 8


@lru_cache(maxsize=1 << 16)
def sky_cell(field: int) -> int:
    """The sky cell of a Roman tessellation field: the level-8 HEALPix cell (NESTED) holding its centre.

    Every row of a table divided by sky (``database/schema.sql``, "The pieces of the divided
    tables") carries its field's cell, so a field's rows are in one piece of each table.
    """
    tessellation = RomanTessellationClosedForm()
    tessellation.get_center_sky_position(int(field))
    return int(hp.ang2pix(2 ** SKY_CELL_LEVEL, tessellation.ra0, tessellation.dec0, nest=True, lonlat=True))


def sky_cells(fields: Iterable[int]) -> list[int]:
    """The sky cells of ``fields``, each once, ascending: what a read of those fields names."""
    return sorted({sky_cell(int(f)) for f in fields})


def field_neighbours(rtid: int) -> list[int]:
    """rtids of every tile sharing an edge or corner with ``rtid``.

    Thin wrapper over ``RomanTessellationClosedForm.get_all_neighboring_rtids``;
    that class's docstring says what its certification covers. The difference
    and packet stages read a field's neighbours beside it, since an object or
    a source near a tile's edge may be filed under the next tile.
    """
    return [int(n) for n in RomanTessellationClosedForm().get_all_neighboring_rtids(int(rtid))]


def within(ra1: float, dec1: float, ra2: float, dec2: float, radius: float) -> bool:
    """q3c's ``q3c_join`` test: the separation is strictly less than ``radius`` degrees.

    ``sin²(Δdec/2) + cos dec1 cos dec2 sin²(Δra/2) < sin²(r/2)``, evaluated
    in q3c's order so a pair on the boundary falls the same side. The
    in-memory matcher (``rapidpipe.science.crossmatch.memory``) and the
    publisher's reconcile (``rapidpipe.foundation.catalog``) share it.
    """
    d1, d2 = math.radians(dec1), math.radians(dec2)
    s_dec = math.sin((d1 - d2) / 2)
    s_ra = math.sin(math.radians(ra1 - ra2) / 2)
    sindist = s_dec * s_dec + math.cos(d1) * math.cos(d2) * s_ra * s_ra
    return sindist < math.sin(math.radians(radius) / 2) ** 2


def ra_offset(ra: float, ra0: float) -> float:
    """``ra - ra0`` in degrees, wrapped into [-180, 180)."""
    return (ra - ra0 + 180.0) % 360.0 - 180.0


def unit_vector(ra: float, dec: float) -> tuple[float, float, float]:
    """Return the ``(x, y, z)`` unit vector for ``(ra, dec)`` in degrees.

    ``x = cos(dec) cos(ra)``, ``y = cos(dec) sin(ra)``, ``z = sin(dec)``.
    """
    alpha = math.radians(ra)
    delta = math.radians(dec)
    cos_delta = math.cos(delta)
    x = cos_delta * math.cos(alpha)
    y = cos_delta * math.sin(alpha)
    z = math.sin(delta)
    return x, y, z


def tessellation_field(ra: float, dec: float) -> int:
    """Return the Roman tessellation tile id ("field") containing ``(ra, dec)``.

    Wraps :class:`RomanTessellationClosedForm`, a fresh instance per call:
    the answer is arithmetic, with no connection or file to keep open across
    calls.
    """
    return int(RomanTessellationClosedForm().get_rtid(ra, dec))


def tan_proj2(
    x: float, y: float, crpix1: float, crpix2: float,
    crval1: float, crval2: float,
    cd1_1: float, cd1_2: float, cd2_1: float, cd2_2: float,
) -> tuple[float, float]:
    """Tangent-plane pixel-to-sky projection, ignoring geometric distortion.

    ``crpix1``/``crpix2`` here are zero-based, as :func:`overlapping_fields`
    passes them.

    Returns ``(ra_deg, dec_deg)``; ``ra_deg`` is not wrapped to [0, 360).
    """
    dtr = math.pi / 180.0
    rtd = 180.0 / math.pi

    glong = crval1
    glat = crval2

    fsamp = x - crpix1
    fline = y - crpix2

    xx = -(cd1_1 * fsamp + cd1_2 * fline) * dtr
    yy = -(cd2_1 * fsamp + cd2_2 * fline) * dtr

    delta = math.atan(math.sqrt(xx * xx + yy * yy))

    if xx == 0.0 and yy == 0.0:
        yy = 1.0
    beta = math.atan2(-xx, yy)
    glatr = glat * dtr
    glongr = glong * dtr
    lat = math.asin(
        -math.sin(delta) * math.cos(beta) * math.cos(glatr)
        + math.cos(delta) * math.sin(glatr))
    xxx = math.sin(glatr) * math.sin(delta) * math.cos(beta) + math.cos(glatr) * math.cos(delta)
    yyy = math.sin(delta) * math.sin(beta)
    lon = glongr + math.atan2(yyy, xxx)

    return lon * rtd, lat * rtd


# ======================================================================
# overlapping_fields: exact great-circle edges against the tiles
# ======================================================================

import database.modules.utils.roman_tessellation as _tess  # noqa: E402


def _unit_xyz(ra_deg: float, dec_deg: float) -> np.ndarray:
    r = math.radians(ra_deg)
    d = math.radians(dec_deg)
    return np.array([math.cos(d) * math.cos(r), math.cos(d) * math.sin(r), math.sin(d)])


def _radec_of(v) -> tuple[float, float]:
    return (math.degrees(math.atan2(v[1], v[0])) % 360.0,
            math.degrees(math.asin(max(-1.0, min(1.0, v[2])))))


def _on_arc(a, b, p) -> bool:
    def ang(u, w):
        return math.acos(max(-1.0, min(1.0, float(np.dot(u, w)))))
    return ang(a, p) + ang(p, b) <= ang(a, b) + 1e-9


def _cross_parallel(a, b, dec_deg: float) -> list:
    n = np.cross(a, b)
    nn = np.linalg.norm(n)
    if nn == 0.0:
        return []
    n = n / nn
    z = math.sin(math.radians(dec_deg))
    rho2 = 1.0 - z * z
    m2 = n[0] * n[0] + n[1] * n[1]
    if rho2 <= 0.0 or m2 == 0.0:
        return []
    c = -n[2] * z
    dist2 = c * c / m2
    if dist2 > rho2:
        return []
    h = math.sqrt(max(0.0, rho2 - dist2))
    m = math.sqrt(m2)
    x0, y0 = c * n[0] / m2, c * n[1] / m2
    ux, uy = -n[1] / m, n[0] / m
    out = []
    for s in (1.0, -1.0):
        p = np.array([x0 + s * h * ux, y0 + s * h * uy, z])
        if _on_arc(a, b, p):
            out.append(p)
    return out


def _contains(vertices, p) -> bool:
    if float(np.dot(sum(vertices), p)) <= 0.0:
        return False
    signs = [
        float(np.dot(np.cross(vertices[i], vertices[(i + 1) % 4]), p))
        for i in range(4)
    ]
    return all(s > 0.0 for s in signs) or all(s < 0.0 for s in signs)


def _dec_extrema(a, b) -> list:
    n = np.cross(a, b)
    nn = np.linalg.norm(n)
    if nn == 0.0:
        return []
    n = n / nn
    w = np.array([0.0, 0.0, 1.0]) - n[2] * n
    ww = np.linalg.norm(w)
    if ww < 1e-15:
        return []
    w = w / ww
    return [p for p in (w, -w) if _on_arc(a, b, p)]


#: Default minimum overlap, in pixels: how far the image's edges are drawn in
#: before its tiles are found, so a sliver narrower than this does not count.
DEFAULT_MIN_OVERLAP_PIXELS = 25.0


def overlapping_fields(
    crval1: float, crval2: float, crpix1: float, crpix2: float,
    cd11: float, cd12: float, cd21: float, cd22: float,
    naxis1: int, naxis2: int,
    field: int | None = None,
    min_overlap_pixels: float = DEFAULT_MIN_OVERLAP_PIXELS,
) -> list[int]:
    """Ascending, deduplicated tile ids the image overlaps.

    The image's corners, drawn in by ``min_overlap_pixels``, are projected to
    the sky (:func:`tan_proj2`) and joined by great circles; in each ring of
    tiles between the polygon's extreme declinations, the tiles are those
    between its least and greatest right ascension there. ``field``, when
    given, is always among them. An image holding a pole takes every tile of
    the rings it reaches. ``crpix1``/``crpix2`` are FITS one-based, as they
    are on the ``l2files`` row; this converts them.
    """
    inset = float(min_overlap_pixels)
    lo1, hi1 = inset, naxis1 - 1.0 - inset
    lo2, hi2 = inset, naxis2 - 1.0 - inset
    if hi1 <= lo1 or hi2 <= lo2:
        raise ValueError("min_overlap_pixels exceeds half the detector")

    xs = (lo1, hi1, hi1, lo1)
    ys = (lo2, lo2, hi2, hi2)
    cra, cdec = [], []
    for x, y in zip(xs, ys):
        ra, dec = tan_proj2(x, y, crpix1 - 1.0, crpix2 - 1.0,
                             crval1, crval2, cd11, cd12, cd21, cd22)
        cra.append(ra % 360.0)
        cdec.append(dec)

    vertices = [_unit_xyz(cra[i], cdec[i]) for i in range(4)]
    edges = [(vertices[i], vertices[(i + 1) % 4]) for i in range(4)]

    ra_c = cra[0] + sum(((r - cra[0] + 180.0) % 360.0) - 180.0 for r in cra) / 4.0

    def unwrap(r):
        return ((r - ra_c + 180.0) % 360.0) - 180.0 + ra_c

    dec_lo, dec_hi = min(cdec), max(cdec)
    for a, b in edges:
        for p in _dec_extrema(a, b):
            d = _radec_of(p)[1]
            dec_lo = min(dec_lo, d)
            dec_hi = max(dec_hi, d)

    out: set[int] = set()

    if _contains(vertices, np.array([0.0, 0.0, 1.0])):
        out.add(1)
        for i in range(1, min(_tess.ring_of(dec_lo), _tess.NRINGS) + 1):
            for k in range(_tess.nrabins(i)):
                out.add(_tess._OFFSET[i] + k)
        if field is not None:
            out.add(int(field))
        return sorted(out)
    if _contains(vertices, np.array([0.0, 0.0, -1.0])):
        out.add(_tess.NROWS)
        for i in range(max(_tess.ring_of(dec_hi), 1), _tess.NRINGS + 1):
            for k in range(_tess.nrabins(i)):
                out.add(_tess._OFFSET[i] + k)
        if field is not None:
            out.add(int(field))
        return sorted(out)

    top, bot = _tess.ring_of(dec_hi), _tess.ring_of(dec_lo)
    if top < 1:
        out.add(1)
        top = 1
    if bot > _tess.NRINGS:
        out.add(_tess.NROWS)
        bot = _tess.NRINGS

    for i in range(max(top, 1), min(bot, _tess.NRINGS) + 1):
        dmax_i, dmin_i = _tess._BOUND[i - 1], _tess._BOUND[i]
        cand = [unwrap(cra[j]) for j in range(4) if dmin_i <= cdec[j] <= dmax_i]
        for a, b in edges:
            for d in (dmin_i, dmax_i):
                for p in _cross_parallel(a, b, d):
                    cand.append(unwrap(_radec_of(p)[0]))
            for p in _dec_extrema(a, b):
                rr, dd = _radec_of(p)
                if dmin_i <= dd <= dmax_i:
                    cand.append(unwrap(rr))
        if not cand:
            continue
        n = _tess.nrabins(i)
        k_lo = int(math.floor(min(cand) * n / 360.0 + 0.5))
        k_hi = int(math.floor(max(cand) * n / 360.0 + 0.5))
        for k in range(k_lo, k_hi + 1):
            out.add(_tess._OFFSET[i] + (k % n))

    if field is not None:
        out.add(int(field))
    return sorted(out)
