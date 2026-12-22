# ported-from: pipeline/referenceImageSubs.py, modules/utils/rapid_pipeline_subs.py @ 6458d3ca
"""Per-frame preparation of the reference inputs, as `dev` does it.

`dev`: the loop over input frames in ``generateReferenceImage``
(``pipeline/referenceImageSubs.py``). Each delivered frame is gunzipped,
its HDU 1 read, the data divided by ``EXPTIME`` (``BUNIT`` DN/s) and
scaled by ``10 ** (0.4 * (zprefimg - ZPTMAG))`` so the coadd sits on the
filter's reference zero point, and written as a PRIMARY-HDU FITS file with
HDU 1's header. The uncertainty image is `dev`'s simple model,
``sqrt(|data_norm| * exptime / gain + rn ** 2 / gain ** 2) / exptime * scale``,
written with the reformatted file's header. The arithmetic below is
`dev`'s, operation for operation, so the float32 results are the same,
but for one departure: the read noise is in electrons, so its variance is
divided by ``gain ** 2`` to DN**2, as `dev`'s difference stage does since
d5ea8844 (``differenceImageSubs.py``); `dev`'s reference stage still adds
``rn ** 2`` in electrons**2 to a DN variance (inert only at gain 1).

Rebuild-only (rapid_docs decision reference-err-uncertainty): a frame
whose file has an ``ERR`` HDU (DN) takes ``ERR / exptime * scale`` as its
uncertainty image instead of the simple model, which then serves only
frames without one.

Commissioning's ``use_nominal_zptmag`` (687c93b2, 8a4a172d) is one
addition: given the per-filter nominal zero point table, each frame is
scaled by its filter's nominal ZPTMAG in place of its header ``ZPTMAG``,
so every frame of a filter gets the same scale factor; the header value is
still what :class:`PreparedFrame` records for the ``zptmag_rms`` grade.

The other departs from `dev` (rapid_docs decision
reference-surface-brightness): every frame is scaled to one surface
brightness unit, flux in a mosaic pixel, by ``10 ** (0.4 * (zprefimg -
ZPTMAG)) * A_mosaic / A``. ``ZPTMAG`` is a point-source zero point and
carries a pixel area ``A``: the frame's own WCS pixel area for its header
``ZPTMAG``, the run's ``[reference.awaicgen] nominal_pixel_area`` for the
nominal one.
`dev`'s factor leaves the area in, and awaicgen's simple coadd averages
its inputs as intensities, so each SCA's pixel area was counted twice;
``A_mosaic``, the square of ``awaicgen_pixelscale_absolute``, puts the
mosaic pixel's area in instead, and awaicgen runs with
``awaicgen_pixelflux_scale_flag`` 0.

`dev` also accumulates the JD range and the total exposure time; the
caller does that from :class:`PreparedFrame`.

The filter-name map and :func:`rapid_filter_name` are `dev`'s
(``modules/utils/rapid_pipeline_subs.py``); the single copy lives in
:mod:`rapidpipe.products.filters` and is re-exported here
under its original name, since this module used to define it.
:func:`get_reference_image_zeropoint` is `dev`'s too, ported because that
module imports boto3 at module scope.
"""

from __future__ import annotations

import gzip
import logging
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

import numpy as np
from astropy.io import fits

from rapidpipe.products.filters import (
    RAPID_TO_ROMAN_FILTER_NAMES,
    ROMAN_TO_RAPID_FILTER_NAMES,
    filter_spellings,
    rapid_filter_name,
    same_filter,
)
from rapidpipe.science.effective_gain import remove_gain_keywords

logger = logging.getLogger(__name__)


def get_reference_image_zeropoint(awaicgen_dict: Mapping[str, Any], filter_name: str | None) -> float:
    """`dev` ``get_reference_image_zeropoint``.

    ``zprefimg_<filter>`` for the frame's filter in either spelling, else the
    scalar ``zprefimg``; :class:`KeyError` when neither is configured.
    """
    if filter_name is not None:
        name = str(filter_name).strip().upper()
        candidates = [name]
        alternate = ROMAN_TO_RAPID_FILTER_NAMES.get(name, RAPID_TO_ROMAN_FILTER_NAMES.get(name))
        if alternate is not None:
            candidates.append(alternate)
        for candidate in candidates:
            key = "zprefimg_" + candidate.lower()
            if key in awaicgen_dict:
                zprefimg = float(awaicgen_dict[key])
                logger.info("get_reference_image_zeropoint: %s = %s", key, zprefimg)
                return zprefimg

    if "zprefimg" not in awaicgen_dict:
        raise KeyError("get_reference_image_zeropoint: neither a per-filter "
                       f"zprefimg_<filter> entry for FILTER = {filter_name} nor the scalar "
                       "zprefimg is configured in the [awaicgen] table")
    zprefimg = float(awaicgen_dict["zprefimg"])
    logger.warning("no zprefimg_<filter> entry for FILTER = %s; falling back to the scalar "
                   "zprefimg = %s", filter_name, zprefimg)
    return zprefimg


def convert_mjd_to_jd(mjd: float) -> float:
    """`dev` ``convert_mjd_to_jd``."""
    jd = mjd + 2400000.5
    return jd


def gunzip(path: Path) -> Path:
    """`dev`'s ``gunzip -f``: ``x.fits.gz`` -> ``x.fits`` beside it; the ``.gz`` removed.

    A name not ending ``.gz`` is returned unchanged.
    """
    if path.suffix != ".gz":
        return path
    target = path.with_suffix("")
    with gzip.open(path, "rb") as src, target.open("wb") as dst:
        shutil.copyfileobj(src, dst)
    path.unlink()
    return target


def pixel_area_deg2(hdr: fits.Header) -> float:
    """A frame's pixel solid angle at its reference pixel [deg^2]: ``|det CD|`` of its celestial WCS.

    ``CD`` is the header's ``CDi_j``, or ``PCi_j`` times ``CDELTi`` (``PC`` the identity when
    absent). On Roman L2 files this equals ``meta.photometry.pixel_area`` to 0.02% (the area in
    the file's ``ZPTMAG``). :class:`ValueError` when ``CTYPE1``/``CTYPE2`` name no celestial axes
    or the determinant is not positive.
    """
    ctypes = (str(hdr.get("CTYPE1", "")), str(hdr.get("CTYPE2", "")))
    if not (ctypes[0].startswith(("RA", "GLON", "ELON")) and ctypes[1].startswith(("DEC", "GLAT", "ELAT"))):
        raise ValueError(f"no celestial WCS: CTYPE1, CTYPE2 = {ctypes}")
    if "CD1_1" in hdr or "CD2_2" in hdr:
        cd11, cd12 = float(hdr.get("CD1_1", 0.0)), float(hdr.get("CD1_2", 0.0))
        cd21, cd22 = float(hdr.get("CD2_1", 0.0)), float(hdr.get("CD2_2", 0.0))
    else:
        c1, c2 = float(hdr.get("CDELT1", 1.0)), float(hdr.get("CDELT2", 1.0))
        cd11, cd12 = c1 * float(hdr.get("PC1_1", 1.0)), c1 * float(hdr.get("PC1_2", 0.0))
        cd21, cd22 = c2 * float(hdr.get("PC2_1", 0.0)), c2 * float(hdr.get("PC2_2", 1.0))
    area = abs(cd11 * cd22 - cd12 * cd21)
    if not area > 0.0:
        raise ValueError(f"WCS pixel area {area} deg^2 is not positive")
    return area


def mosaic_pixel_area_deg2(awaicgen_dict: Mapping[str, Any]) -> float:
    """The mosaic pixel's solid angle [deg^2]: ``awaicgen_pixelscale_absolute`` [arcsec] squared."""
    scale = float(awaicgen_dict["awaicgen_pixelscale_absolute"]) / 3600.0
    return scale * scale


@dataclass(frozen=True)
class FrameHeader:
    """The HDU 1 keywords `dev` reads from each input frame, and its WCS pixel area."""

    exptime: float
    zptmag: float
    mjdobs: float
    filter: str | None
    pixel_area: float         # [deg^2], :func:`pixel_area_deg2`


def read_frame_header(path: Path) -> FrameHeader:
    """HDU 1's ``EXPTIME``, ``ZPTMAG``, ``MJD-OBS``, ``FILTER`` and WCS pixel area (gzipped or not).

    Raises :class:`KeyError` for a missing keyword, :class:`ValueError` for a header with no
    celestial WCS, and ``OSError``/``IndexError`` for a file that is not a two-HDU FITS file;
    the stage maps these to input rejection.
    """
    with fits.open(path) as hdul:
        hdr = hdul[1].header
        return FrameHeader(
            exptime=float(hdr["EXPTIME"]),
            zptmag=float(hdr["ZPTMAG"]),
            mjdobs=float(hdr["MJD-OBS"]),
            filter=hdr.get("FILTER"),
            pixel_area=pixel_area_deg2(hdr),
        )


@dataclass(frozen=True)
class PreparedFrame:
    """One reformatted input: its two files and what `dev` accumulates from it."""

    reformatted: str          # file name in the work directory
    reformatted_unc: str
    exptime: float
    jd: float
    mjdobs: float
    zprefimg: float
    zptmag: float             # the header ZPTMAG, whatever scaled the frame
    flux_scale_factor: float
    zptmag_source: str = "header"
    pixel_area: float = float("nan")   # [deg^2], the A in the scale factor
    uncertainty_source: str = "model"  # "err": the file's ERR; "model": the simple model


def nominal_zptmag_for(nominal_zptmag: Mapping[str, float], filter_name: str | None) -> float:
    """The nominal zero point of a frame's filter, its ``FILTER`` in either spelling.

    Parameters
    ----------
    nominal_zptmag : Mapping[str, float]
        The per-filter nominal ZPTMAG [mag], keyed by Roman filter name (``F146``).
    filter_name : str or None
        The frame's ``FILTER``, Roman (``F146``) or RAPID (``W146``) spelling.

    Returns
    -------
    float
        The filter's nominal ZPTMAG; :class:`KeyError` when the table has no entry.
    """
    name = str(filter_name).strip().upper()
    roman = RAPID_TO_ROMAN_FILTER_NAMES.get(name, name)
    if roman not in nominal_zptmag:
        raise KeyError(f"no nominal ZPTMAG for FILTER = {filter_name}: the [intake.nominal_zptmag] "
                       f"table has {sorted(nominal_zptmag)}")
    return float(nominal_zptmag[roman])


def reformat_frame(work_dir: Path, input_filename: str, awaicgen_dict: Mapping[str, Any],
                   sca_gain: float, sca_readout_noise: float, *,
                   nominal_zptmag: Mapping[str, float] | None = None,
                   reference_pixel_area: float | None = None,
                   surface_brightness: bool = True) -> PreparedFrame:
    """`dev`'s per-frame block: reformat, normalise, scale, and the uncertainty image.

    ``input_filename`` is the delivered ``.fits.gz`` (or ``.fits``) in
    ``work_dir``; it is gunzipped and the unzipped file removed afterwards,
    as `dev` removes it "to save disk space". Output names are `dev`'s:
    ``<name>_reformatted.fits`` and ``<name>_reformatted_unc.fits``.
    Given ``nominal_zptmag`` (commissioning's ``use_nominal_zptmag``), the
    frame is scaled by its filter's nominal ZPTMAG, not its header's, and
    ``reference_pixel_area`` [deg^2], the area in that nominal ZPTMAG (the
    run's ``nominal_pixel_area``), is the ``A`` in the factor; otherwise
    ``A`` is the frame's own WCS pixel area. The factor is ``10 ** (0.4 *
    (zprefimg - ZPTMAG)) * A_mosaic / A`` (module docstring).
    The uncertainty image is the file's ``ERR`` in DN/s times the factor
    when the file has an ``ERR`` HDU, else the simple model.
    ``surface_brightness`` false drops ``A_mosaic / A`` and gives `dev`'s
    factor, for a run body stored before ``nominal_pixel_area`` existed
    (whose awaicgen still runs with ``-sf 1``).
    """
    refimage_input_filename = input_filename
    fname_input = str(gunzip(work_dir / refimage_input_filename))

    stem = refimage_input_filename
    for suffix in (".fits.gz", ".fits"):
        if stem.endswith(suffix):
            stem = stem[: -len(suffix)]
            break
    fname_output = stem + "_reformatted.fits"
    fname_output_unc = stem + "_reformatted_unc.fits"

    hdul = fits.open(fname_input)
    hdr = hdul[1].header
    data = hdul[1].data
    err = np.array(hdul["ERR"].data) if "ERR" in hdul else None

    exptime = hdr["EXPTIME"]

    hdr["BUNIT"] = "DN/s"
    # Rebuild-only: no GAIN or RDNOISE in a reformatted file, nor intake's GAINEFF and RDNOIEFF,
    # which no longer describe a frame scaled to the reference zero point.
    remove_gain_keywords(hdr, ("GAIN", "RDNOISE", "GAINEFF", "RDNOIEFF"))

    data_norm = np.array(data) / exptime

    zprefimg = get_reference_image_zeropoint(awaicgen_dict, hdr.get("FILTER"))

    zptmag = hdr["ZPTMAG"]
    if nominal_zptmag is None:
        zptmag_source, scale_zptmag = "header", zptmag
        pixel_area = pixel_area_deg2(hdr)
    else:
        zptmag_source, scale_zptmag = "nominal", nominal_zptmag_for(nominal_zptmag, hdr.get("FILTER"))
        if not surface_brightness:
            reference_pixel_area = mosaic_pixel_area_deg2(awaicgen_dict)  # unused below: factor 1
        if reference_pixel_area is None or not reference_pixel_area > 0.0:
            raise ValueError(f"the nominal ZPTMAG needs one positive reference_pixel_area for the coadd, "
                             f"got {reference_pixel_area!r}")
        pixel_area = float(reference_pixel_area)
    # Surface brightness per mosaic pixel: ZPTMAG's pixel area out, the mosaic pixel's in.
    area_factor = mosaic_pixel_area_deg2(awaicgen_dict) / pixel_area if surface_brightness else 1.0
    flux_scale_factor = 10 ** (0.4 * (zprefimg - scale_zptmag)) * area_factor
    logger.info("For zptmag = %s (%s; header ZPTMAG %s), pixel area %.6e deg^2 (A_mosaic / A = %s): "
                "flux_scale_factor = %s; ZPREFIMG = %s",
                scale_zptmag, zptmag_source, zptmag, pixel_area, area_factor, flux_scale_factor, zprefimg)

    data_scaled = data_norm * flux_scale_factor

    mjdobs = float(hdr["MJD-OBS"])
    jd = convert_mjd_to_jd(mjdobs)

    hdu = fits.PrimaryHDU(header=hdr, data=data_scaled)
    hdu_list = [hdu]
    hdu = fits.HDUList(hdu_list)
    hdu.writeto(work_dir / fname_output, overwrite=True, checksum=True)

    hdul.close()

    hdul = fits.open(work_dir / fname_output)
    hdr = hdul[0].header
    data = hdul[0].data

    if err is not None:
        # Rebuild-only: the L2 file's own ERR (DN), in DN/s and scaled as the frame is.
        uncertainty_source = "err"
        data_unc = (err / exptime) * flux_scale_factor
    else:
        # Ensure data are positive. Read noise is in electrons; /sca_gain**2 converts it to DN variance.
        uncertainty_source = "model"
        pos_data = np.abs(data_norm)
        data_unc = (np.sqrt(pos_data * exptime / sca_gain + sca_readout_noise ** 2 / sca_gain ** 2) / exptime) \
            * flux_scale_factor
    logger.info("Uncertainty image of %s: %s", refimage_input_filename,
                "the file's ERR" if err is not None else "the simple model")

    hdu_unc = fits.PrimaryHDU(header=hdr, data=data_unc)
    hdu_list_unc = [hdu_unc]
    hdu_unc = fits.HDUList(hdu_list_unc)
    hdu_unc.writeto(work_dir / fname_output_unc, overwrite=True, checksum=True)

    hdul.close()

    Path(fname_input).unlink(missing_ok=True)

    return PreparedFrame(
        reformatted=fname_output, reformatted_unc=fname_output_unc,
        exptime=float(exptime), jd=float(jd), mjdobs=mjdobs, zprefimg=float(zprefimg),
        zptmag=float(zptmag), flux_scale_factor=float(flux_scale_factor),
        zptmag_source=zptmag_source, pixel_area=float(pixel_area),
        uncertainty_source=uncertainty_source)


def write_list_files(work_dir: Path, awaicgen_dict: Mapping[str, Any],
                     frames: list[PreparedFrame], max_n_images_to_coadd: int) -> None:
    """`dev`'s two awaicgen list files, one reformatted file name per line."""
    for key, attr in (("awaicgen_input_images_list_file", "reformatted"),
                      ("awaicgen_input_uncert_list_file", "reformatted_unc")):
        with (work_dir / awaicgen_dict[key]).open("w") as f:
            n = 0
            for frame in frames:
                f.write(getattr(frame, attr) + "\n")
                n += 1
                if n >= max_n_images_to_coadd:
                    break
