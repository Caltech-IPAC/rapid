# ported-from: none
"""The effective gain and readout noise of an L2 image, from its own ``err`` and variance arrays.

romancal writes, per pixel and in DN/s,

    var_poisson = data / (g * t)          [(DN/s)^2]
    err**2      = var_poisson + var_rnoise (+ var_flat, when present),

so ``g = data / (var_poisson * t)`` and the read-noise variance is
``err**2 - var_poisson (- var_flat)`` when the file carries no ``var_rnoise``.
The effective readout noise in electrons is ``R = g * t * sqrt(var_rnoise)``.
Both are medians over the pixels with no DQ flag (and ``data > 0`` for the
gain). They are "effective" because they fold in the flat field and the
ramp fit's weighting of the MA table: they are not the detector gain and CDS
read noise. The same arithmetic holds for intake's FITS arrays in DN and DN**2
with ``t = 1``.

The pipeline writes them as ``GAINEFF`` and ``RDNOIEFF``, never as ``GAIN``
and ``RDNOISE``: SExtractor and SWarp read ``GAIN`` (their ``GAIN_KEY`` and
``GAIN_KEYWORD``) and would add the Poisson noise a second time to weight
maps that already hold it. ``GAINEFF`` is in the units of the image it is in:
[e-/DN] in the L2 FITS file (DN), [e- per DN/s] (the gain times EXPTIME) in
the DN/s images the difference stage writes. ``RDNOIEFF`` is in electrons.
"""

from __future__ import annotations

import logging

import numpy as np
from astropy.io import fits

log = logging.getLogger(__name__)

#: Every bit of the uint32 L2 DQ array: a pixel with any flag is left out.
ALL_DQ_BITS = 0xFFFFFFFF
#: Fewest pixels the gain or the readout noise is a median of; fewer and the value is not available.
MIN_PIXELS = 100
#: The keywords the effective values are written as, and those the pipeline removes from its images.
GAIN_KEYWORD, READ_NOISE_KEYWORD = "GAINEFF", "RDNOIEFF"
REMOVED_KEYWORDS = ("GAIN", "RDNOISE")
GAIN_COMMENTS = {
    ("effective", "DN"): "[e-/DN] effective gain from L2 var_poisson",
    ("effective", "DN/s"): "[e- per DN/s] effective gain x EXPTIME",
    ("settings", "DN/s"): "[e- per DN/s] [instrument] sca_gain x EXPTIME",
}
READ_NOISE_COMMENTS = {
    "effective": "[e-] effective readout noise from L2 err",
    "settings": "[e-] [instrument] sca_readout_noise",
}


def dq_keep(dq, dq_bits):
    """Return the pixels whose DQ has none of the given bits set.

    Parameters
    ----------
    dq : numpy.ndarray
        Data-quality array (unsigned integers).
    dq_bits : int
        DQ bits that exclude a pixel.

    Returns
    -------
    keep : numpy.ndarray of bool
        True where ``dq & dq_bits == 0``.
    """
    return (np.asarray(dq).astype(np.uint64) & np.uint64(dq_bits)) == 0


def effective_gain_and_readout_noise_from_arrays(data, err, var_poisson, dq, exptime,
                                                 var_rnoise=None, var_flat=None, dq_bits=ALL_DQ_BITS):
    """Compute the effective gain and readout noise from the arrays of a Roman L2 image.

    Parameters
    ----------
    data : numpy.ndarray
        Science array [DN/s], or [DN] with ``exptime`` 1.
    err : numpy.ndarray
        Total uncertainty array, in the units of ``data``.
    var_poisson : numpy.ndarray
        Poisson variance array, in the units of ``data`` squared.
    dq : numpy.ndarray or None
        Data-quality array; pixels with any of ``dq_bits`` set are not used.
        None keeps every pixel.
    exptime : float
        Exposure time [s] for DN/s arrays; 1 for DN arrays.
    var_rnoise : numpy.ndarray or None, optional
        Read-noise variance array; if None it is taken as
        err**2 - var_poisson (- var_flat).
    var_flat : numpy.ndarray or None, optional
        Flat-field variance array, subtracted when var_rnoise is None.
    dq_bits : int, optional
        DQ bits that exclude a pixel; the default, ``ALL_DQ_BITS``, keeps dq == 0.

    Returns
    -------
    result : dict
        ``gain`` [electrons/DN] (median of data / (var_poisson * exptime) over
        pixels with data > 0 and var_poisson > 0), its 16th/84th percentiles
        ``gain_p16``/``gain_p84`` and pixel count ``gain_npix``;
        ``readout_noise`` [electrons] (gain * exptime * sqrt(median read-noise
        variance)) and ``rnoise_npix``; ``var_rnoise_source``. With no pixel to
        take a median of, the values are NaN.
    """
    data = np.asarray(data, dtype=np.float64)
    err = np.asarray(err, dtype=np.float64)
    var_poisson = np.asarray(var_poisson, dtype=np.float64)

    if var_rnoise is not None:
        var_rnoise = np.asarray(var_rnoise, dtype=np.float64)
        var_rnoise_source = "var_rnoise"
    elif var_flat is not None:
        var_rnoise = err ** 2 - var_poisson - np.asarray(var_flat, dtype=np.float64)
        var_rnoise_source = "err**2 - var_poisson - var_flat"
    else:
        var_rnoise = err ** 2 - var_poisson
        var_rnoise_source = "err**2 - var_poisson"

    good = np.isfinite(data) & np.isfinite(err) & np.isfinite(var_poisson)
    if dq is not None:
        good &= dq_keep(dq, dq_bits)

    use_gain = good & (data > 0.0) & (var_poisson > 0.0)
    gain_per_pixel = data[use_gain] / (var_poisson[use_gain] * exptime)
    use_rnoise = good & np.isfinite(var_rnoise)
    if not gain_per_pixel.size or not use_rnoise.any():
        return {"gain": np.nan, "gain_p16": np.nan, "gain_p84": np.nan, "gain_npix": int(use_gain.sum()),
                "readout_noise": np.nan, "rnoise_npix": int(use_rnoise.sum()),
                "var_rnoise_source": var_rnoise_source}
    gain = float(np.median(gain_per_pixel))
    readout_noise = float(gain * exptime * np.sqrt(np.median(var_rnoise[use_rnoise])))

    return {"gain": gain,
            "gain_p16": float(np.percentile(gain_per_pixel, 16)),
            "gain_p84": float(np.percentile(gain_per_pixel, 84)),
            "gain_npix": int(use_gain.sum()),
            "readout_noise": readout_noise,
            "rnoise_npix": int(use_rnoise.sum()),
            "var_rnoise_source": var_rnoise_source}


def effective_gain_from_fits(fits_file):
    """Compute the effective gain and readout noise of intake's L2 FITS file, when it carries the arrays.

    Parameters
    ----------
    fits_file : str or pathlib.Path
        Intake's multi-extension FITS file: ``SCI`` and ``ERR`` in DN,
        ``VAR_POISSON`` (and ``VAR_RNOISE``, ``VAR_FLAT`` when present) in
        DN**2, ``DQ`` when present. Pixels the conversion set NaN are left out.

    Returns
    -------
    result : dict or None
        The keys of :func:`effective_gain_and_readout_noise_from_arrays`, the
        gain in [electrons/DN], when ``ERR`` and ``VAR_POISSON`` are present
        and each value is a finite median of at least :data:`MIN_PIXELS`
        pixels, the gain positive; a negative median read-noise variance gives
        a readout noise of 0. None otherwise.
    """
    with fits.open(fits_file, memmap=False) as hdul:
        names = {hdu.name for hdu in hdul}
        if not {"SCI", "ERR", "VAR_POISSON"} <= names:
            log.info("%s: no ERR or VAR_POISSON, so no effective gain", fits_file)
            return None

        def optional(name):
            return hdul[name].data if name in names else None

        data, err, var_poisson = hdul["SCI"].data, hdul["ERR"].data, hdul["VAR_POISSON"].data
        var_rnoise, var_flat, dq = optional("VAR_RNOISE"), optional("VAR_FLAT"), optional("DQ")
        # A negative median read-noise variance gives NaN here, and a readout noise of 0 below.
        with np.errstate(invalid="ignore"):
            result = effective_gain_and_readout_noise_from_arrays(
                data, err, var_poisson, dq, 1.0, var_rnoise=var_rnoise, var_flat=var_flat)
    if np.isnan(result["readout_noise"]) and result["rnoise_npix"] >= MIN_PIXELS and result["gain"] > 0:
        log.warning("%s: the median read-noise variance is negative; effective readout noise 0", fits_file)
        result["readout_noise"] = 0.0
    if (result["gain_npix"] < MIN_PIXELS or result["rnoise_npix"] < MIN_PIXELS
            or not np.isfinite(result["gain"]) or not result["gain"] > 0
            or not np.isfinite(result["readout_noise"])):
        log.warning("%s: no usable effective gain (%d gain pixels, %d read-noise pixels, gain %s)",
                    fits_file, result["gain_npix"], result["rnoise_npix"], result["gain"])
        return None
    return result


def remove_gain_keywords(header, keywords=REMOVED_KEYWORDS) -> list[str]:
    """Remove every ``GAIN`` and ``RDNOISE`` card (or the given keywords' cards) from a header.

    Parameters
    ----------
    header : astropy.io.fits.Header
        Header, changed in place.
    keywords : sequence of str, optional
        The keywords to remove; the default, ``GAIN`` and ``RDNOISE``.

    Returns
    -------
    removed : list of str
        The keywords removed, once per card.
    """
    removed = []
    for keyword in keywords:
        while keyword in header:
            del header[keyword]
            removed.append(keyword)
    return removed


def set_effective_gain_keywords(header, gain, readout_noise, *, units: str, source: str) -> None:
    """Write ``GAINEFF`` and ``RDNOIEFF`` into a header, with their units in the comments.

    Parameters
    ----------
    header : astropy.io.fits.Header
        Header, changed in place.
    gain : float
        Gain in the units of the image: [electrons/DN] for ``units`` "DN",
        the gain times EXPTIME [electrons per DN/s] for "DN/s".
    readout_noise : float
        Readout noise [electrons].
    units : {"DN", "DN/s"}
        The image's units.
    source : {"effective", "settings"}
        Whether the values were derived from the L2 arrays or are the run's
        ``[instrument]`` ``sca_gain`` and ``sca_readout_noise``.

    Returns
    -------
    None
    """
    header[GAIN_KEYWORD] = (float(gain), GAIN_COMMENTS[(source, units)])
    header[READ_NOISE_KEYWORD] = (float(readout_noise), READ_NOISE_COMMENTS[source])


def update_fits_keywords(fits_file, *, extnames=None, gain=None, readout_noise=None,
                         units: str = "DN/s", source: str = "effective") -> None:
    """Remove ``GAIN`` and ``RDNOISE`` from a FITS file's headers and, given a gain, write ``GAINEFF`` and ``RDNOIEFF``.

    Parameters
    ----------
    fits_file : str or pathlib.Path
        FITS file, updated in place; each changed HDU's checksum is
        recomputed when it had one.
    extnames : sequence of str or None, optional
        HDUs to write ``GAINEFF`` and ``RDNOIEFF`` in, by EXTNAME (PRIMARY
        for HDU 0); None, the primary HDU only. ``GAIN`` and ``RDNOISE`` are
        removed from every HDU.
    gain, readout_noise : float or None, optional
        The values, as :func:`set_effective_gain_keywords` takes them; None
        writes neither keyword.
    units, source : str, optional
        As :func:`set_effective_gain_keywords` takes them.

    Returns
    -------
    None
    """
    targets = set(extnames or ("PRIMARY",))
    with fits.open(fits_file, mode="update") as hdul:
        for index, hdu in enumerate(hdul):
            name = "PRIMARY" if index == 0 else hdu.name
            changed = bool(remove_gain_keywords(hdu.header))
            if gain is not None and name in targets:
                set_effective_gain_keywords(hdu.header, gain, readout_noise, units=units, source=source)
                changed = True
            if changed and "CHECKSUM" in hdu.header:
                hdu.add_checksum()


def effective_gain_keywords(header):
    """Read ``GAINEFF`` and ``RDNOIEFF`` from a header.

    Parameters
    ----------
    header : astropy.io.fits.Header
        Header to read.

    Returns
    -------
    values : tuple of float or None
        ``(GAINEFF, RDNOIEFF)`` when both are present, finite and the gain
        positive; None otherwise.
    """
    gain, readout_noise = header.get(GAIN_KEYWORD), header.get(READ_NOISE_KEYWORD)
    if gain is None or readout_noise is None:
        return None
    gain, readout_noise = float(gain), float(readout_noise)
    if not (np.isfinite(gain) and gain > 0 and np.isfinite(readout_noise)):
        return None
    return gain, readout_noise


def to_dn_per_second(header, exptime) -> None:
    """Rewrite a DN image's ``GAINEFF`` [e-/DN] for the same image in DN/s, the gain times EXPTIME.

    Used where a DN/s image takes the header of its DN original; a header
    without ``GAINEFF`` and ``RDNOIEFF`` is left as it is.

    Parameters
    ----------
    header : astropy.io.fits.Header
        Header, changed in place.
    exptime : float
        Exposure time [s].

    Returns
    -------
    None
    """
    values = effective_gain_keywords(header)
    if values is not None:
        set_effective_gain_keywords(header, values[0] * float(exptime), values[1], units="DN/s",
                                    source="effective")
