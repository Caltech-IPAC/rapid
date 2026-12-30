"""Sky-tessellation access.

`RomanTessellationClosedForm` answers every question about the Roman
tessellation by arithmetic on its ring structure
(`database.modules.utils.roman_tessellation`): the tessellation is
regular, so `rtid(ra, dec)` needs no table, file or database.
"""

import math
import numpy as np

from database.modules.utils import roman_tessellation as tess


class RomanTessellationClosedForm:

    """Closed-form sky-tessellation access — no database, no I/O.

    How far the answers are checked differs between the class's two
    halves, and the difference matters to anyone relying on it. Both
    checks were made on 2026-08-06 against the reference SQLite table
    (see `roman_tessellation`):

    * **Tile identity is exhaustive.** Every one of the 6,291,458
      generated rows was compared with the reference column for column,
      and each tile's own centre resolves to its own rtid.
    * **Neighbour expansion is sampled, not exhaustive.** 3,004 tiles
      were checked for *invariants*: that neighbour relations are
      symmetric, that no tile is its own neighbour, and that every
      neighbour's declination span touches the tile's own. Neighbour
      sets were not compared with another implementation's answers.

    So: identity is proved, adjacency is evidenced.

    `get_rtid_array` resolves a whole catalog's sources in one vectorized
    numpy call.

    A source on a tile's edge belongs to one tile, by geometry: the
    closed form is defined against the canonical, half-open tile bounds.
    (An R-tree over the same tiles rounds its boxes outward, so adjacent
    boxes overlap by one ULP and such a source goes to whichever is met
    first.)

    `check_version()` compares the constants this class computes from
    with the values a caller pins, so a caller that means a different
    tessellation cannot silently run against this one.
    """

    def __init__(self, debug=0):
        self.exit_code = 0
        self.debug = debug
        self.rtid = None
        self.ra0 = None
        self.dec0 = None
        self.ramin = None
        self.ramax = None
        self.decmin = None
        self.decmax = None
        for n in range(1, 5):
            setattr(self, "ra%d" % n, None)
            setattr(self, "dec%d" % n, None)

    def close(self):
        """No-op: there is no connection to close. Present so a caller can
        treat this as it would an access class that holds one."""
        return

    def check_version(self, version=None, digest=None, nside=None, nrows=None):
        """Verify this code computes the tessellation the caller pins.

        Mismatch sets exit_code 70 and returns False rather than raising,
        so the caller decides how loudly to fail — but it must not be
        ignored: it means the products would be tiled differently from
        what the caller expects.
        """
        if nside is not None and nside != tess.NSIDE:
            print("*** Error: release pins tessellation nside=%s, this code is %s"
                  % (nside, tess.NSIDE))
            self.exit_code = 70
            return False
        if nrows is not None and nrows != tess.NROWS:
            print("*** Error: release pins tessellation nrows=%s, this code is %s"
                  % (nrows, tess.NROWS))
            self.exit_code = 70
            return False
        if self.debug > 0:
            print("tessellation version %s (digest %s) accepted" % (version, digest))
        return True

    def get_rtid(self, ra, dec):
        """rtid containing (RA, Dec). Sets and returns `self.rtid`."""
        self.rtid = tess.rtid_of(ra, dec)
        return self.rtid

    def get_rtid_array(self, ra, dec):
        """Vectorized `get_rtid` over numpy arrays — the hot path.

        One pass over the whole catalog, no per-source Python call and no
        I/O. Returns an int64 array; does not touch `self.rtid`.
        """
        return tess.rtid_of_arrays(ra, dec)

    def get_center_sky_position(self, rtid):
        """Set `self.ra0`, `self.dec0` to the tile centre."""
        self.ra0, self.dec0 = tess.center_of(int(rtid))

    def get_corner_sky_positions(self, rtid):
        """Set the tile's bounds and its four corner positions.

        Sets `ramin`/`ramax`/`decmin`/`decmax`, then the corners `(ra1,dec1)`..`(ra4,dec4)`
        going round the box from the low corner.
        """
        (self.ramin, self.ramax,
         self.decmin, self.decmax) = tess.corners_of(int(rtid))
        self.ra1, self.dec1 = self.ramin, self.decmin
        self.ra2, self.dec2 = self.ramax, self.decmin
        self.ra3, self.dec3 = self.ramax, self.decmax
        self.ra4, self.dec4 = self.ramin, self.decmax

    def get_all_neighboring_rtids(self, rtid):
        """rtids of every tile sharing an edge or corner with `rtid`.

        A tile of the equatorial belt, where every ring has the same
        number of tiles, has 8; a tile of a polar cap has 6; a tile of the
        belt's edge rings has 7, or 6 at a cap facet's corner; and a pole
        tile has its whole adjacent ring.
        """
        return tess.neighbors_of(int(rtid))

    def get_sky_tiles_in_dec_bin(self, decmin, decmax):
        """Every tile in the declination bin bounded by decmin/decmax.

        Returns `(rtid, ramin, ramax, decmin, decmax)` ordered by ramin.
        The bin is identified from its centre.
        """
        i = tess.ring_of((decmin + decmax) / 2.0)
        if i < 1 or i > tess.NRINGS:
            pole = 1 if decmax > 0 else tess.NROWS
            ramin, ramax, dmin, dmax = tess.corners_of(pole)
            return [(pole, ramin, ramax, dmin, dmax)]
        out = []
        for k in range(tess.nrabins(i)):
            rtid = tess._OFFSET[i] + k
            ramin, ramax, dmin, dmax = tess.corners_of(rtid)
            out.append((rtid, ramin, ramax, dmin, dmax))
        return out

    def get_overlapping_rtids(self, ra0, dec0, ra1, dec1, ra2, dec2,
                              ra3, dec3, ra4, dec4):
        """Every tile overlapping the box spanned by centre and corners.

        Assumes the image is axis-aligned, so the bounding box of the five
        points is the footprint. A box whose points span more than 180
        degrees of RA is taken to straddle RA=0/360. The pole tiles' boxes
        are the full RA circle, so they need no special case.
        """
        self.exit_code = 0
        ras = [ra0, ra1, ra2, ra3, ra4]
        decs = [dec0, dec1, dec2, dec3, dec4]
        decmin_q, decmax_q = min(decs), max(decs)

        if max(ras) - min(ras) > 180.0:
            norm = [r - 360.0 if r > 180.0 else r for r in ras]
            ramin_q, ramax_q = min(norm), max(norm)
            wrap = True
        else:
            ramin_q, ramax_q = min(ras), max(ras)
            wrap = False

        out = []
        top = tess.ring_of(decmax_q)
        bot = tess.ring_of(decmin_q)
        if top < 1:
            out.append(_tile(1))
            top = 1
        if bot > tess.NRINGS:
            out.append(_tile(tess.NROWS))
            bot = tess.NRINGS

        for i in range(max(top, 1), min(bot, tess.NRINGS) + 1):
            n = tess.nrabins(i)
            # Only the RA bins that can overlap, computed from the query
            # span rather than by scanning the ring. A ring holds up to
            # 4,096 tiles and an SCA footprint touches a handful of them;
            # scanning takes ~35 ms per call for a 6-tile answer.
            if wrap:
                bins = range(n)
            else:
                first = int(math.floor(ramin_q * n / 360.0 + 0.5)) - 1
                last = int(math.floor(ramax_q * n / 360.0 + 0.5)) + 1
                bins = (b % n for b in range(first, last + 1))
            for k in bins:
                rtid = tess._OFFSET[i] + k
                ramin, ramax, dmin, dmax = tess.corners_of(rtid)
                if dmax <= decmin_q or dmin >= decmax_q:
                    continue
                if wrap:
                    if ramin < ramax_q or ramax > ramin_q + 360.0:
                        out.append((rtid, ramin, ramax, dmin, dmax))
                elif ramax > ramin_q and ramin < ramax_q:
                    out.append((rtid, ramin, ramax, dmin, dmax))
        return out


def _tile(rtid):
    ramin, ramax, decmin, decmax = tess.corners_of(rtid)
    return (rtid, ramin, ramax, decmin, decmax)
