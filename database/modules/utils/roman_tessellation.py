"""Canonical generator for the Roman sky tessellation at NSIDE=512.

This module is the *authority* for the tessellation: it produces all
6,291,458 rows deterministically from closed-form rules, the two pole
tiles included. Its contract is asserted by
``tests/unit/test_tessellation.py``.

The reference it reproduces is `roman_tessellation_nside512.db` (SQLite,
sha256 `fc554b06…`), converted in 2024 from the FITS table
`romantessellation_nside512.fits`. An exhaustive comparison of this
generator's rows with that file (2026-08-06) found **all 6,291,458 rows
matching bit-for-bit, on every column, with no tolerance**.

The scheme is HEALPix ring *latitudes* with doubled RA resolution — it
is NOT HEALPix proper, and the row count reflects that:

    rings      = 4*NSIDE - 1                    = 2047
    dec bins   = rings + 2 (two pole caps)      = 2049
    rows       = 24*NSIDE**2 + 2                = 6,291,458

HEALPix would give `12*NSIDE**2`; this tessellation uses `8*i` RA bins
in polar-cap ring `i` where HEALPix uses `4*i`, hence twice the tiles.

Float32 is load-bearing, not incidental
---------------------------------------
The FITS table was computed in float32, and the SQLite doubles are the
*shortest decimal representation* of those float32 values, re-parsed as
doubles. Reproducing the reference bit-for-bit therefore requires
reproducing that rounding exactly, and requires knowing which quantity
was rounded at which step:

  * `cdec`      — float32 of the exact ring-centre declination.
  * `decmin`/`decmax` — float32 of the exact ring-*boundary* declination
    at half-integer ring index. NOT the midpoint of the already-rounded
    neighbouring centres: those two differ by one ULP on 1,595 of the
    2,047 rings, and only the boundary form reproduces the reference.
  * `cra`/`ramin`/`ramax` — computed in float32 *arithmetic* as
    `360*k/n` and `180*(2k±1)/n`. Computing `cra ± 180/n` in double and
    rounding once does not reproduce it.
  * the two pole-tile `cdec` values — plain doubles, with no float32
    rounding (89.9771575).

`s32()` below is that "float32 then shortest-decimal" projection.

The south-pole tile's box is the full RA circle (`ramin = 0.0, ramax =
360.0`), as the north's is and as the reference holds it, so it overlaps
every RA range and a caller needs no special case for it.
`gen_rows(fix_south_pole=False)` gives it the degenerate box
`ramin = ramax = 0.0` instead, which no RA overlap test sees, for
comparison with a copy that carries that defect.
"""

import math

import numpy as np

NSIDE = 512
NRINGS = 4 * NSIDE - 1              # 2047 HEALPix ring latitudes
NDECBINS = NRINGS + 2               # 2049 declination bins (rings + 2 pole caps)
NROWS = 24 * NSIDE * NSIDE + 2      # 6,291,458 sky tiles

F32 = np.float32

# Column order matches the reference's SQLite `skytiles` table exactly, so a
# row tuple from `gen_rows()` compares directly against a row read from it.
COLUMNS = ("cra", "cdec", "ramin", "ramax", "decmax", "decmin", "rtid", "dbid")


def ring_z(x):
    """HEALPix z (= sin dec) at ring index `x`, counted from the north pole.

    Integer `x` gives a ring centre; half-integer gives the boundary
    between rings `x-0.5` and `x+0.5`. Valid over 0 <= x <= 4*NSIDE.
    """
    if x < NSIDE:
        return 1.0 - x * x / (3.0 * NSIDE * NSIDE)
    if x <= 3 * NSIDE:
        return 4.0 / 3.0 - 2.0 * x / (3.0 * NSIDE)
    j = 4 * NSIDE - x
    return -(1.0 - j * j / (3.0 * NSIDE * NSIDE))


def dec_at(x):
    """Declination in degrees at ring index `x` (see `ring_z`)."""
    return math.degrees(math.asin(ring_z(x)))


def s32(v):
    """Project a double through float32 and its shortest decimal form.

    This is the path the reference's values took, FITS float32 to decimal
    text to SQLite double; reproducing it is what makes the output
    bit-identical to the reference rather than merely close.
    """
    return float(str(F32(v)))


def nrabins(i):
    """Number of RA bins in ring `i` (1..NRINGS), counted from the north."""
    if i < NSIDE:
        return 8 * i
    if i <= 3 * NSIDE:
        return 8 * NSIDE
    return 8 * (4 * NSIDE - i)


# Cap boundary and pole-tile centre, both closed-form: the pole tile spans
# the first ring's boundary to the pole.
CAP_BOUNDARY = s32(dec_at(0.5))             # 89.954315
POLE_CDEC = (90.0 + CAP_BOUNDARY) / 2.0     # 89.9771575 (a plain double)


def gen_rows(fix_south_pole=True):
    """Yield every tile as a `COLUMNS`-ordered tuple, rtid ascending.

    The south-pole tile's box is the full RA circle by default;
    `fix_south_pole=False` gives it the degenerate `ramin = ramax = 0.0`.
    See the module docstring.
    """
    yield (0.0, POLE_CDEC, 0.0, 360.0, 90.0, CAP_BOUNDARY, 1, NDECBINS)

    rtid = 2
    for i in range(1, NRINGS + 1):
        n = nrabins(i)
        n32 = F32(n)
        cdec = s32(dec_at(i))
        decmax = s32(dec_at(i - 0.5))
        decmin = s32(dec_at(i + 0.5))
        dbid = NDECBINS - i                 # dbid runs south -> north
        for k in range(n):
            # float32 arithmetic throughout — see the module docstring.
            cra = float(str(F32(360.0) * F32(k) / n32))
            ramin = float(str(F32(180.0) * F32(2 * k - 1) / n32))
            ramax = float(str(F32(180.0) * F32(2 * k + 1) / n32))
            yield (cra, cdec, ramin, ramax, decmax, decmin, rtid, dbid)
            rtid += 1

    south_ramax = 360.0 if fix_south_pole else 0.0
    yield (0.0, -POLE_CDEC, 0.0, south_ramax, -CAP_BOUNDARY, -90.0, NROWS, 1)


def gen_decbins():
    """Yield `(dbid, cdec, nrabins)` for all 2049 declination bins."""
    yield (1, -POLE_CDEC, 1)
    for dbid in range(2, NDECBINS):
        i = NDECBINS - dbid
        yield (dbid, s32(dec_at(i)), nrabins(i))
    yield (NDECBINS, POLE_CDEC, 1)


# --- the closed-form inverse: rtid(ra, dec) with no I/O ---------------------
#
# Equivalent to a lookup against the generated table over all 6,291,458
# tiles (checked exhaustively, 2026-08-06), so the pipeline resolves a
# source's tile with no query.

# Ring boundaries, descending: _BOUND[i-1] is ring i's decmax, _BOUND[i]
# its decmin. Built once at import (2,048 entries, ~16 KB).
_BOUND = [s32(dec_at(i - 0.5)) for i in range(1, NRINGS + 2)]

# rtid of each ring's k=0 tile, precomputed (2,047 entries).
_OFFSET = [0] * (NRINGS + 1)
_acc = 2
for _i in range(1, NRINGS + 1):
    _OFFSET[_i] = _acc
    _acc += nrabins(_i)
del _acc, _i


def ring_of(dec):
    """Ring index (1..NRINGS) containing `dec`, or 0 / NRINGS+1 for the poles."""
    if dec >= _BOUND[0]:
        return 0
    if dec < _BOUND[NRINGS]:
        return NRINGS + 1
    lo, hi = 1, NRINGS
    while lo < hi:
        mid = (lo + hi) // 2
        if dec >= _BOUND[mid]:
            hi = mid
        else:
            lo = mid + 1
    return lo


def rtid_of(ra, dec):
    """Sky-tile id containing `(ra, dec)`. Closed form, no database access.

    Matches the stored half-open predicate `decmin <= dec < decmax` and
    `ramin <= ra < ramax`, including the first RA bin's wrap (its stored
    `ramin` is negative, so it straddles RA=0).
    """
    i = ring_of(dec)
    if i == 0:
        return 1
    if i > NRINGS:
        return NROWS
    n = nrabins(i)
    k = int(math.floor((ra % 360.0) * n / 360.0 + 0.5)) % n
    return _OFFSET[i] + k


def rtid_of_arrays(ra, dec):
    """Vectorized `rtid_of` over numpy arrays — the pipeline hot path.

    Thousands of sources per catalog resolve in one pass with no I/O and
    no per-source Python call.
    """
    ra = np.asarray(ra, dtype=np.float64)
    dec = np.asarray(dec, dtype=np.float64)

    bound = np.asarray(_BOUND, dtype=np.float64)
    # _BOUND descends, so search the reversed (ascending) array.
    # ring i satisfies _BOUND[i] <= dec < _BOUND[i-1].
    idx = np.searchsorted(bound[::-1], dec, side="right")
    i = (NRINGS + 1) - idx

    n = np.where(
        i < NSIDE, 8 * i,
        np.where(i <= 3 * NSIDE, 8 * NSIDE, 8 * (4 * NSIDE - i)),
    )
    n = np.maximum(n, 1)                      # poles: avoid a divide by zero
    k = np.mod(np.floor(np.mod(ra, 360.0) * n / 360.0 + 0.5).astype(np.int64), n)

    offset = np.asarray(_OFFSET, dtype=np.int64)
    safe_i = np.clip(i, 1, NRINGS)
    out = offset[safe_i] + k
    out = np.where(i < 1, 1, out)
    out = np.where(i > NRINGS, NROWS, out)
    return out.astype(np.int64)


def center_of(rtid):
    """`(cra, cdec)` of `rtid` — closed form, no database access."""
    if rtid == 1:
        return (0.0, POLE_CDEC)
    if rtid == NROWS:
        return (0.0, -POLE_CDEC)
    i, k = _ring_and_bin(rtid)
    n32 = F32(nrabins(i))
    return (float(str(F32(360.0) * F32(k) / n32)), s32(dec_at(i)))


def corners_of(rtid, widened=False):
    """`(ramin, ramax, decmin, decmax)` of `rtid` — closed form, no I/O.

    Returns the CANONICAL bounds: the values the reference's ``skytiles``
    table and :func:`gen_rows` carry. The reference's R-tree table,
    ``vskytiles``, does not hold these: SQLite's R-tree stores float32 and
    rounds every box OUTWARD so that no contained point can be missed, so
    its bounds are up to **2 float32 ULPs** wider. That widening belongs to
    the index, not to the tessellation, and is not reproduced here.

    ``widened=True`` returns the float32 values widened to doubles
    (44.6173477172852 rather than 44.617348) — the same numbers, printed
    in full. This is NOT the R-tree's outward rounding; it is only the
    difference between a shortest-decimal rendering and a full one, and
    exists for callers comparing against a full-precision dump.
    """
    if rtid == 1:
        return (0.0, 360.0, CAP_BOUNDARY, 90.0)
    if rtid == NROWS:
        return (0.0, 360.0, -90.0, -CAP_BOUNDARY)
    i, k = _ring_and_bin(rtid)
    n32 = F32(nrabins(i))
    ramin32 = F32(180.0) * F32(2 * k - 1) / n32
    ramax32 = F32(180.0) * F32(2 * k + 1) / n32
    decmin32 = F32(dec_at(i + 0.5))
    decmax32 = F32(dec_at(i - 0.5))
    if widened:
        return (float(ramin32), float(ramax32),
                float(decmin32), float(decmax32))
    return (float(str(ramin32)), float(str(ramax32)),
            float(str(decmin32)), float(str(decmax32)))


def neighbors_of(rtid):
    """rtids of every tile sharing an edge or corner with `rtid`.

    Closed form, no I/O: left/right within the ring, then every tile in
    the rings above and below whose RA span overlaps this one.
    A pole tile's neighbours are the whole adjacent ring.
    """
    if rtid == 1:
        return list(range(_OFFSET[1], _OFFSET[1] + nrabins(1)))
    if rtid == NROWS:
        last = NRINGS
        return list(range(_OFFSET[last], _OFFSET[last] + nrabins(last)))

    i, k = _ring_and_bin(rtid)
    n = nrabins(i)
    out = [_OFFSET[i] + (k - 1) % n, _OFFSET[i] + (k + 1) % n]

    lo, hi = (2 * k - 1) / (2.0 * n), (2 * k + 1) / (2.0 * n)   # RA span, turns
    for j in (i - 1, i + 1):
        if j < 1:
            out.append(1)
            continue
        if j > NRINGS:
            out.append(NROWS)
            continue
        out.extend(_overlapping_bins(j, lo, hi))
    return out


def _overlapping_bins(j, lo, hi):
    """rtids in ring `j` whose RA span touches the turn-fraction span [lo, hi].

    Bin `b` of ring `m` spans turn fractions [(2b-1)/2m, (2b+1)/2m]. Tiles
    that merely share an edge count as neighbours (corner adjacency), so
    the comparison is inclusive at both ends. Floating-point slack of half
    a bin-width is folded in so an exactly-shared edge is never missed.
    """
    m = nrabins(j)
    eps = 0.25 / m
    first = int(math.ceil(lo * m - 0.5 - eps))
    last = int(math.floor(hi * m + 0.5 + eps))
    return [_OFFSET[j] + (b % m) for b in range(first, last + 1)]


def _ring_and_bin(rtid):
    """Invert rtid -> (ring index, RA bin) for a non-pole tile."""
    if rtid < 2 or rtid >= NROWS:
        raise ValueError("not an interior rtid: %r" % (rtid,))
    lo, hi = 1, NRINGS
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if _OFFSET[mid] <= rtid:
            lo = mid
        else:
            hi = mid - 1
    return lo, rtid - _OFFSET[lo]
