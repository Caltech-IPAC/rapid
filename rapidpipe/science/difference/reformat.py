# ported-from: pipeline/differenceImageSubs.py @ d6aac515
"""Reformat the delivered science image and model its uncertainty.

`dev`: ``reformat_simdata_fits_file_and_compute_uncertainty_image_via_simple_model``
(``pipeline/differenceImageSubs.py``). Moves the image from HDU 1 to the
primary HDU, pads it from 4088x4088 to 4089x4089 with one row and one
column of the clipped mean, divides by EXPTIME (units DN/s), and writes a
simple-model uncertainty image (photon noise and read noise only), both
as float32 with FITS checksums.

Two departures from `dev` (rebuild-only): neither file carries ``GAIN`` or
``RDNOISE`` (:mod:`rapidpipe.science.effective_gain`: SExtractor would add
the Poisson noise a second time), intake's ``GAINEFF`` becoming the gain
times EXPTIME [e- per DN/s] for the DN/s image, and
:func:`reformat_err_image_as_uncertainty_image` makes the uncertainty image
from the L2 file's own ``ERR`` instead of the simple model, when intake
derived an effective gain from it.
"""

from __future__ import annotations

import numpy as np
from astropy.io import fits

from rapidpipe.science.effective_gain import remove_gain_keywords, to_dn_per_second


def reformat_simdata_fits_file_and_compute_uncertainty_image_via_simple_model(
    input_filename,
    sca_gain: float,
    sca_readout_noise: float,
    clipped_image_mean: float,
    fname_output,
    fname_output_unc,
):
    hdul = fits.open(input_filename)
    hdr = hdul[1].header
    data = hdul[1].data

    exptime = hdr["EXPTIME"]
    hdr["BUNIT"] = "DN/s"
    remove_gain_keywords(hdr)
    to_dn_per_second(hdr, exptime)

    np_data = np.array(data)
    new_row = np.full(np_data.shape[1], clipped_image_mean)
    new_arr = np.append(np_data, [new_row], axis=0)                 # Append extra row of trimmed-average background.
    new_col = np.full((new_arr.shape[0], 1), clipped_image_mean)
    new_np_data = np.append(new_arr, new_col, axis=1)               # Append extra column of trimmed-average background.

    new_np_data_norm = new_np_data / exptime

    hdu = fits.PrimaryHDU(header=hdr, data=new_np_data_norm.astype(np.float32))
    fits.HDUList([hdu]).writeto(fname_output, overwrite=True, checksum=True)

    # Ensure data are positive for uncertainty calculations. Read noise is
    # in electrons; /sca_gain**2 converts it to DN variance (inert at gain 1).

    pos_np_data = np.abs(new_np_data_norm)
    data_unc = np.sqrt(pos_np_data * exptime / sca_gain + sca_readout_noise ** 2 / sca_gain ** 2) / exptime

    hdu_unc = fits.PrimaryHDU(header=hdr, data=data_unc.astype(np.float32))
    fits.HDUList([hdu_unc]).writeto(fname_output_unc, overwrite=True, checksum=True)

    hdul.close()

    return fname_output, fname_output_unc


def reformat_err_image_as_uncertainty_image(input_filename, fname_output_unc) -> float:
    """Write intake's ``ERR`` image as the reformatted uncertainty image, in DN/s on the padded grid.

    The ``ERR`` HDU (DN) is divided by the SCI header's EXPTIME and padded
    from 4088x4088 to 4089x4089, as the science image is, with one row and
    one column of the median of its finite pixels; NaN pixels (DQ-masked)
    stay NaN. The header is the SCI HDU's, ``BUNIT`` DN/s, without ``GAIN``
    or ``RDNOISE``, its ``GAINEFF`` the gain times EXPTIME.

    Parameters
    ----------
    input_filename : str or pathlib.Path
        Intake's L2 FITS file, with ``SCI`` (HDU 1) and ``ERR`` in DN.
    fname_output_unc : str or pathlib.Path
        The uncertainty image written, float32 with FITS checksums.

    Returns
    -------
    pad_value : float
        The value of the padded row and column [DN/s].
    """
    with fits.open(input_filename) as hdul:
        hdr = hdul[1].header.copy()
        exptime = hdr["EXPTIME"]
        err = np.array(hdul["ERR"].data, dtype=np.float64) / exptime
    hdr["BUNIT"] = "DN/s"
    remove_gain_keywords(hdr)
    to_dn_per_second(hdr, exptime)

    pad_value = float(np.nanmedian(err))
    padded = np.full((err.shape[0] + 1, err.shape[1] + 1), pad_value)
    padded[:-1, :-1] = err
    fits.HDUList([fits.PrimaryHDU(header=hdr, data=padded.astype(np.float32))]).writeto(
        fname_output_unc, overwrite=True, checksum=True)
    return pad_value
