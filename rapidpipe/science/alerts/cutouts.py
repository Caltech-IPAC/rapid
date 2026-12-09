# ported-from: alerts/providers.py @ 82bbca68
"""Cutout stamps, ported from `dev`'s ``alerts/providers.py`` onto ``astropy.io.fits``.

`dev`'s ``extract_stamp`` (providers.py L676-745) and ``load_fits_image``
(L644-673), with ``fitsio`` replaced by ``astropy.io.fits`` (the rebuild reads
and writes FITS through astropy only). The geometry is `dev`'s, unchanged:

- the stamp is ``2 * half_width + 1`` pixels square (`dev`: 64, so 129x129),
  centred on the 1-based FITS position ``(xfit + 1, yfit + 1)`` -- the caller
  adds the one, as `dev`'s ``get_cutouts`` does (L2866-2871), because
  ``sources.xfit/yfit`` are 0-based photutils positions;
- pixels beyond the chip edge are :data:`STAMP_FILL_VALUE` (0.0);
- a stamp that would not overlap the chip at all is ``None``;
- the stamp carries the parent's WCS cards (:data:`WCS_CARD_PREFIXES`) with
  CRPIX shifted to the stamp frame;
- pixels are float32, stored RICE-compressed (not `dev`'s: schema 00.09).

The bytes are a complete FITS file in ``fpack``'s layout, an empty primary
HDU and the image as a tile-compressed extension, which astropy, cfitsio
and ``funpack`` read as an image; ``rapid_alert_packet.read_cutout`` gives
it back. The
compression is lossy: the pixels are quantized to a quarter of the stamp's
measured background noise (``fpack``'s default level, 4), which adds 0.07
sigma rms to a pixel and at most 0.14 sigma (measured on 609 stamps of the
alert topic, 2026-12-04), for a stamp about a fifth the size. The whole
stamp is one tile, so one noise estimate sets the step everywhere (row
tiles, the format's default, gave steps of up to 3.7 sigma on rows crossing
a bright source). The dither is the method that keeps exact zeros
(``SUBTRACTIVE_DITHER_2``: off-chip fill stays :data:`STAMP_FILL_VALUE`) and
its seed is the data's checksum, so the same pixels give the same bytes.
NaN pixels stay NaN. `dev` round-trips each stamp through a temporary file
because cfitsio only writes to paths; astropy writes to a buffer.

No database; files only through the path the caller gives.
"""

from __future__ import annotations

import io
import logging
from pathlib import Path

import numpy as np
from astropy.io import fits
from astropy.io.fits.hdu.compressed import DITHER_SEED_CHECKSUM, SUBTRACTIVE_DITHER_2

logger = logging.getLogger(__name__)

STAMP_HALF_WIDTH = 64  # stamps are 2*64+1 = 129x129 pixels

# Value for stamp pixels that fall outside the chip (edge clips).
STAMP_FILL_VALUE = 0.0

#: The stamp's compression (module docstring): the noise is divided into this many steps.
STAMP_QUANTIZE_LEVEL = 4

#: A stamp's unit when its parent's header has no BUNIT. The three parents are all in DN/s: the
#: science image is divided by EXPTIME at reformat, the reference is gain-matched onto it, and the
#: difference is their subtraction. The alert schema tells readers the unit is the stamp's BUNIT.
STAMP_DEFAULT_BUNIT = "DN/s"

# The three cutout images all come from the difference image's pipeline job
# directory and share one pixel grid (the template is the mosaic already
# resampled and gain-matched onto the science grid), so a source's fitted
# pixel position is valid in all of them. (`dev`, providers.py, as of 54fd7ea8.)
DIFF_FLAVORS = {
    "sfft": "sfftdiffimage_masked.fits",
    "zogy": "zogy_diffimage_masked.fits",
}
CUTOUT_FILES = {
    "sci": "bkg_subbed_science_image.fits",
    "ref": "awaicgen_output_mosaic_image_resampled_gainmatched.fits",
}

# Header cards copied from the parent image into each cutout, so every clip
# is a self-describing FITS image with a valid WCS. CRPIX1/2 are shifted by
# the stamp's corner offset; everything else copies unchanged. (`dev`,
# providers.py L635-641.)
WCS_CARD_PREFIXES = (
    "CTYPE", "CUNIT", "CRVAL", "CRPIX", "CDELT", "CD1_", "CD2_",
    "PC1_", "PC2_", "PV1_", "PV2_",
    "A_", "B_", "AP_", "BP_",           # SIP polynomials and their ORDERs
    "RADESYS", "EQUINOX", "LONPOLE", "LATPOLE",
    "MJD-OBS", "BUNIT", "FILTER",
)


def load_fits_image(path: str | Path | None) -> tuple[np.ndarray | None, fits.Header | None]:
    """The pixels and header of the first HDU with image data, as `dev` reads them.

    ``(None, None)`` when the path is None, unreadable, or has no image HDU.
    """
    if path is None:
        return None, None
    try:
        with fits.open(path, memmap=False) as hdus:
            for hdu in hdus:
                if isinstance(hdu, (fits.PrimaryHDU, fits.ImageHDU)) and hdu.data is not None:
                    return np.asarray(hdu.data), hdu.header.copy()
        logger.warning("No image HDU in %s", path)
    except Exception:  # noqa: BLE001 - dev's rule: an unreadable image is a missing one
        logger.warning("Could not load image %s", path, exc_info=True)
    return None, None


def extract_stamp(image_data: np.ndarray | None, x: float | None, y: float | None,
                  header: fits.Header | None = None,
                  half_width: int = STAMP_HALF_WIDTH) -> bytes | None:
    """Cut a square stamp around a 1-based FITS pixel position, as RICE-compressed FITS-file bytes."""
    if image_data is None or x is None or y is None:
        return None
    # FITS pixel coordinates are 1-based; numpy indexing is 0-based
    col = int(round(x)) - 1
    row = int(round(y)) - 1
    nrows, ncols = image_data.shape
    top, bottom = row - half_width, row + half_width + 1
    left, right = col - half_width, col + half_width + 1
    # the part of the stamp window that actually lies on the chip
    ontop, onbottom = max(top, 0), min(bottom, nrows)
    onleft, onright = max(left, 0), min(right, ncols)
    if ontop >= onbottom or onleft >= onright:
        return None
    side = 2 * half_width + 1
    stamp = np.full((side, side), STAMP_FILL_VALUE, dtype=np.float32)
    stamp[ontop - top:onbottom - top, onleft - left:onright - left] = \
        image_data[ontop:onbottom, onleft:onright]

    stamp_header = fits.Header()
    if header is not None:
        for card in header.cards:
            name = str(card.keyword)
            if not name.startswith(WCS_CARD_PREFIXES):
                continue
            value = card.value
            # 1-based parent pixel p lands at p - left (p - top) in the clip
            if name == "CRPIX1":
                value = value - left
            elif name == "CRPIX2":
                value = value - top
            stamp_header[name] = (value, card.comment)
    if "BUNIT" not in stamp_header:
        stamp_header["BUNIT"] = (STAMP_DEFAULT_BUNIT, "units of this array")

    buffer = io.BytesIO()
    fits.HDUList([fits.PrimaryHDU(), fits.CompImageHDU(
        data=stamp, header=stamp_header, compression_type="RICE_1", tile_shape=stamp.shape,
        quantize_level=STAMP_QUANTIZE_LEVEL, quantize_method=SUBTRACTIVE_DITHER_2,
        dither_seed=DITHER_SEED_CHECKSUM)]).writeto(buffer)
    return buffer.getvalue()

