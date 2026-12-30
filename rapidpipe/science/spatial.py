"""Spatial helpers over the Roman tessellation, for the stages and the crossmatch.

The pure derivations ``rapidpipe.db`` needs too (``healpix_indexes``,
``unit_vector``, ``tessellation_field``, ``overlapping_fields`` and its
``tan_proj2``, ``sky_cell``) live in ``rapidpipe.products.spatial``, so
``rapidpipe.db`` can use them without importing this package
(stage-contract.md §The package); they are re-exported here.

Defined here are the object id's packing (``radec_index`` and its inverse
``index_to_radec``), a tile's neighbours and centre
(``field_neighbours``, ``field_center``) and an image's centre and corners
(``image_centre_and_corners``). The two tile functions, like
``tessellation_field``, go through ``RomanTessellationClosedForm``, which
computes its answers and so needs no tessellation database.
"""

from __future__ import annotations


import numpy as np

from database.modules.utils.roman_tessellation_db import RomanTessellationClosedForm
from rapidpipe.products.spatial import (  # noqa: F401 -- re-exported
    DEFAULT_MIN_OVERLAP_PIXELS,
    healpix_indexes,
    overlapping_fields,
    sky_cell,
    sky_cells,
    tan_proj2,
    tessellation_field,
    unit_vector,
)


_closed_form_tessellation: RomanTessellationClosedForm | None = None


def _closed_form() -> RomanTessellationClosedForm:
    """The module's lazily-created, shared `RomanTessellationClosedForm`.

    Created on first use and reused after: the class holds no connection
    or open file, and the method below that writes
    its answer onto instance attributes (`get_center_sky_position`) is
    read back before this module makes another call through the same
    instance, so sharing it across calls to
    :func:`field_neighbours`/:func:`field_center` costs nothing.
    """
    global _closed_form_tessellation
    if _closed_form_tessellation is None:
        _closed_form_tessellation = RomanTessellationClosedForm()
    return _closed_form_tessellation


def field_neighbours(rtid: int) -> list[int]:
    """rtids of every tile sharing an edge or corner with ``rtid``.

    Thin wrapper over ``RomanTessellationClosedForm.get_all_neighboring_rtids``;
    that class's docstring says what its certification covers. The difference
    and packet stages read a field's neighbours beside it, since an object or
    a source near a tile's edge may be filed under the next tile.
    """
    return [int(n) for n in _closed_form().get_all_neighboring_rtids(int(rtid))]


def field_center(rtid: int) -> tuple[float, float]:
    """``(ra, dec)`` in degrees of tile ``rtid``'s centre.

    Thin wrapper over ``RomanTessellationClosedForm.get_center_sky_position``,
    which sets ``self.ra0``/``self.dec0`` rather than returning them; this
    reads them back into a plain tuple. It is the centre of a field's
    reference mosaic unless the settings name another.
    """
    tessellation = _closed_form()
    tessellation.get_center_sky_position(int(rtid))
    return tessellation.ra0, tessellation.dec0


#: Packing constants for `radec_index`/`index_to_radec`. `_RADEC_UNITS_PER_DEG
#: = 11_880_000 = 3300 * 3600` packs each axis at 1/3300 arcsecond
#: (~0.33 mas) precision. `_DEC_MODULUS = 2_138_400_001 = 180 *
#: _RADEC_UNITS_PER_DEG + 1` is the dec-axis modulus used to pack the two
#: axes into one int64: `dec_units` ranges over `[0, 180 *
#: _RADEC_UNITS_PER_DEG]` (dec spans 180 degrees, -90 to +90), so this
#: modulus is exactly one more than its largest possible value, and
#: `radec_index` round-trips through `index_to_radec` losslessly for any
#: (ra in [0, 360), dec in [-90, 90]) pair at that precision.
_RADEC_UNITS_PER_DEG = 11_880_000
_DEC_MODULUS = 180 * _RADEC_UNITS_PER_DEG + 1


def radec_index(ra_deg, dec_deg):
    """Pack ``(ra_deg, dec_deg)`` into a single object id (``aid``).

    Works on scalars, lists, and numpy arrays.
    """
    ra_units = np.rint(np.asarray(ra_deg) * _RADEC_UNITS_PER_DEG).astype(np.int64)
    dec_units = np.rint((np.asarray(dec_deg) + 90.0) * _RADEC_UNITS_PER_DEG).astype(np.int64)
    return ra_units * _DEC_MODULUS + dec_units


def index_to_radec(idx):
    """Inverse of :func:`radec_index`: return ``(ra_deg, dec_deg)``.

    Works on scalars, lists, and numpy arrays.
    """
    idx = np.asarray(idx, dtype=np.int64)
    dec_units = idx % _DEC_MODULUS
    ra_units = idx // _DEC_MODULUS
    return ra_units / _RADEC_UNITS_PER_DEG, dec_units / _RADEC_UNITS_PER_DEG - 90.0


def image_centre_and_corners(wcs, naxis1: int, naxis2: int) -> tuple[dict[str, float], list[list[float]]]:
    """An image's sky centre and four corners from its WCS.

    The pixel positions are 1-based FITS coordinates shifted to the 0-based
    convention astropy's ``pixel_to_world`` expects (``x = 0.5 * naxis + 0.5 - 1.0`` for the
    centre; ``x = 0.5 - 1.0`` and ``x = naxis + 0.5 - 1.0`` for the outer
    edges), i.e. ``origin=0``. Corner order is (bottom-left, bottom-right,
    top-right, top-left) in that (x, y) pixel sense.
    """
    cx = 0.5 * naxis1 + 0.5 - 1.0
    cy = 0.5 * naxis2 + 0.5 - 1.0
    center = wcs.pixel_to_world(cx, cy)
    corner_pixels = [
        (0.5 - 1.0, 0.5 - 1.0),
        (naxis1 + 0.5 - 1.0, 0.5 - 1.0),
        (naxis1 + 0.5 - 1.0, naxis2 + 0.5 - 1.0),
        (0.5 - 1.0, naxis2 + 0.5 - 1.0),
    ]
    corners = []
    for x, y in corner_pixels:
        sky = wcs.pixel_to_world(x, y)
        corners.append([float(sky.ra.degree % 360.0), float(sky.dec.degree)])
    return (
        {"ra": float(center.ra.degree % 360.0), "dec": float(center.dec.degree)},
        corners,
    )
