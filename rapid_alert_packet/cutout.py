"""An alert's cutouts: ``cutoutDifference``, ``cutoutScience`` and ``cutoutReference``.

Each is the bytes of a FITS file holding one image, 129 pixels square,
centred on the detection: the difference image, the science image and the
reference image it was subtracted from, all on the science image's pixel
grid. The header carries the parent image's WCS, shifted to the cutout, so
sky coordinates work as on the parent. A pixel off the detector is 0.0,
and a pixel with no valid value is NaN.

Since schema 00.09 the image is RICE-compressed, the way ``fpack``
compresses a float image: the file's primary HDU is empty and the image is
a tile-compressed extension (HDU 1). astropy, CFITSIO, ``funpack`` and DS9
all read that as an ordinary image. The compression is lossy: the pixels
are quantized to a quarter of the cutout's background noise, which adds
0.07 of that noise (rms) to each pixel, and 0.14 of it at the worst pixel
of 4,860 cutouts measured.
Before 00.09 the image was plain float32 in the primary HDU.

:func:`read_cutout` reads either, so code that uses it need not know which
it has. To look at one in DS9, write the bytes to a ``.fits`` file.
"""

from __future__ import annotations

import io

import numpy as np
from astropy.io import fits

__all__ = ["read_cutout"]


def read_cutout(blob: bytes) -> tuple[np.ndarray, fits.Header]:
    """Open one cutout of an alert.

    Parameters
    ----------
    blob : bytes
        A cutout field's value, for example ``alert["cutoutDifference"]``.
        A cutout field may be null (``None``) when the pipeline could not
        make it; check before calling.

    Returns
    -------
    pixels : numpy.ndarray
        The image, float32, 129 by 129, indexed ``[row, column]``; the
        detection is at the centre, ``[64, 64]``.
    header : astropy.io.fits.Header
        The image's header, with its WCS; ``astropy.wcs.WCS(header)``
        gives sky coordinates.

    Raises
    ------
    ValueError
        If the bytes are a FITS file that holds no image.
    """
    with fits.open(io.BytesIO(blob), memmap=False) as hdus:
        for hdu in hdus:
            if hdu.data is not None:
                return np.asarray(hdu.data), hdu.header.copy()
    raise ValueError("no image in the cutout")
