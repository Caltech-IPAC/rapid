# ported-from: alerts/forced_phot.py @ 82bbca68
"""Forced PSF photometry at fixed sky positions, ported from `dev`'s ``alerts/forced_phot.py``.

`dev` 01f89299 (the science PSF from the psfs table per window image, a
``_normalized`` copy in the job directory, the science product skipped
on an image with no row) is carried by the packet stage, not here: each
window image's PSF is the row its difference job named
(``rapidpipe.stages.packet.science_psfs``), :func:`load_psf` normalizes
in memory, and ``measure_forced`` skips the science product. `dev`
0496532d (a per-object parquet store in S3 by field, object and month,
ETag-guarded, a pooled S3 client) and 82bbca68 (the psfs file itself as
the science PSF, staged once per distinct file) are covered the same
way: the ``forced`` table, by field and object, is the store, a packet
job copies the rows an official set holds, and each distinct PSF is
fetched once. Nothing of either is ported here.

`origin/dev`'s ``alerts/forced_phot.py`` (Emily Everetts, 09/2026), the
sections the packet stage needs, copied unchanged: the records
(``Position``, ``Measurement``), the footprint test
(:func:`contains_positions`), the job-directory names of the science
image, difference PSF and uncertainty, the photometry (:func:`open_image` to
:func:`forced_photometry`), and the table layout
(:data:`FORCED_TABLE_DTYPE`, :func:`forced_measurement_id`).

Not ported, because the packet stage replaces them (foundation plan v5,
"Forced photometry is a packet-set output with named inputs"): the Q3C
image search (``q3c_search``, ``find_prev_images``; the stage's window
images are its job's recorded inputs, tested here with
:func:`contains_positions`), the staging driver (``run_prev_images``; the
files are on this host), and the per-object month store
(``read_object_history`` to ``write_object_history``; a packet set's
``forced.parquet`` with its predecessors' as inputs replaces it).

Constants and their reasons are `dev`'s, below.
"""

import logging
from contextlib import nullcontext
from dataclasses import dataclass

import numpy as np
from astropy.io import fits
from astropy.wcs import WCS
from photutils.background import (Background2D, MADStdBackgroundRMS,
                                  MedianBackground)

from rapidpipe.science import psfmodel

logger = logging.getLogger(__name__)

FIT_SHAPE = (7, 7)
STAMP_MARGIN_PX = 12


def untimed(name):
    """The default ``timer`` of the functions below: counts nothing. The packet stage passes
    :func:`rapidpipe.foundation.steps.timed`, which adds the block's seconds to the count ``name``."""
    return nullcontext()


#: Background-subtracted science image in a difference-image job directory,
#: co-gridded with the difference image (the same product the cutouts use).
SCI_BASENAME = "bkg_subbed_science_image.fits"

#: The science image's error meshes (:func:`science_error_meshes`), published by the difference
#: stage beside :data:`SCI_BASENAME`: what :func:`error_array` needs of the whole image, made once,
#: so a reader computes the error at its positions alone (:func:`error_at`).
SCI_ERROR_BASENAME = "bkg_subbed_science_image_errmesh.fits"

#: Difference-image basename -> PSF basename in the same job directory.
#: (awsBatchSubmitJobs_runSingleSciencePipeline.py: sfft writes
#: sfftdiffpsf[_dconv].fits beside sfftdiffimage[_dconv]_masked.fits;
#: zogy writes diffpsf.fits.)
DIFF_PSF_BASENAMES = {
    "sfftdiffimage_masked.fits": "sfftdiffpsf.fits",
    "sfftdiffimage_dconv_masked.fits": "sfftdiffpsf_dconv.fits",
    "zogy_diffimage_masked.fits": "diffpsf.fits",
}

#: Difference-image basename -> its per-pixel uncertainty image in the same
#: job directory. The pipeline's own PSF photometry passes it as ``error``.
DIFF_UNCERT_BASENAMES = {
    "sfftdiffimage_masked.fits": "sfftdiffimage_uncert_masked.fits",
    "sfftdiffimage_dconv_masked.fits": "sfftdiffimage_uncert_masked.fits",
    "zogy_diffimage_masked.fits": "zogy_diffimage_uncert_masked.fits",
}


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Position:
    """A fixed sky position to measure, keyed by the caller's own id.

    ``pos_id`` is carried unchanged through every table the module builds;
    nothing downstream relies on array order.
    """
    pos_id: int
    ra: float
    dec: float

@dataclass
class Measurement:
    """One forced PSF measurement of one position on one image.

    A position that does not fall on an image gets no Measurement for it;
    a position that does but whose fit fails gets one with NaN flux and a
    non-zero ``flags``. ``x``, ``y`` are the 1-based pixel coordinates the
    fit was made at. ``product`` says which image of the epoch was measured
    (``"diff"`` -> psfFlux, ``"science"`` -> scienceFlux); ``mjdobs`` is
    stamped by the driver from the epoch.
    """
    pos_id: int
    rid: int
    x: float
    y: float
    flux: float
    fluxerr: float
    flags: int = 0
    product: str = "diff"
    mjdobs: float = float("nan")


# ---------------------------------------------------------------------------
# Geometry
# ---------------------------------------------------------------------------

def _unit_vectors(ra, dec):
    """(..., 3) unit vectors for RA/Dec in degrees."""
    ra = np.radians(np.asarray(ra, dtype=float))
    dec = np.radians(np.asarray(dec, dtype=float))
    cos_dec = np.cos(dec)
    return np.stack([cos_dec * np.cos(ra), cos_dec * np.sin(ra), np.sin(dec)], axis=-1)


def contains_positions(corners, ra, dec):
    """Which footprints contain which sky positions.

    Parameters
    ----------
    corners : array_like, shape (n_images, 8)
        Footprint corners per image in database order
        ``ra1, dec1, ra2, dec2, ra3, dec3, ra4, dec4`` (perimeter order).
    ra, dec : array_like, shape (n_positions,)
        Positions to test, degrees.

    Returns
    -------
    numpy.ndarray of bool, shape (n_images, n_positions)
        ``[i, j]`` is True when position ``j`` is strictly inside footprint
        ``i``.

    Notes
    -----
    Exact on the sphere: a point is inside a convex spherical quadrilateral
    when it lies on the same side of all four edge great-circle planes and
    in the footprint's own hemisphere. Works in unit vectors throughout, so
    it is safe across the RA wrap and at the poles, where RA arithmetic is
    not. The hemisphere test is required: the same-side test alone also
    admits the antipode of every interior point.

    Edges are the great circles through adjacent corners. The true chip
    edge bows away from that by up to ~3 px (SIP distortion, measured on
    a real header), so a point within a few pixels of an edge may be
    misclassified here; the pixel-space margin applied after WCS
    projection makes the final call for those.

    A point exactly on an edge is not "inside".
    """
    corners = np.asarray(corners, dtype=float)
    if corners.ndim != 2 or corners.shape[1] != 8:
        raise ValueError(f"corners must have shape (n_images, 8), got {corners.shape}")
    n_images = corners.shape[0]
    points = np.atleast_1d(_unit_vectors(ra, dec)).reshape(-1, 3)
    if n_images == 0 or len(points) == 0:
        return np.zeros((n_images, len(points)), dtype=bool)

    vertices = _unit_vectors(corners[:, 0::2], corners[:, 1::2])          # (n, 4, 3)
    edge_normals = np.cross(vertices, np.roll(vertices, -1, axis=1))      # (n, 4, 3)
    # footprint "center" = mean of the corner vectors; only its hemisphere
    # matters, so it need not be normalized
    centers = vertices.sum(axis=1)                                         # (n, 3)

    sides = np.einsum("nkj,mj->nmk", edge_normals, points)                # (n, m, 4)
    same_side = np.all(sides > 0.0, axis=2) | np.all(sides < 0.0, axis=2)
    same_hemisphere = (centers @ points.T) > 0.0                           # (n, m)
    return same_side & same_hemisphere


# ---------------------------------------------------------------------------
# Photometry
# ---------------------------------------------------------------------------

#: Box size (pixels) for the background / rms map in error_array().
ERROR_BOX_PX = 64


@dataclass
class ChipImage:
    """One staged image, opened: pixels, header, WCS, and (optionally) its
    per-pixel uncertainty.

    ``mask`` is True where a pixel cannot be used (non-finite data, or
    non-finite / non-positive uncertainty when one was supplied). ``error``
    is None when no uncertainty file was given; see :func:`error_array`.
    """
    path: str
    data: np.ndarray
    header: fits.Header
    wcs: WCS
    mask: np.ndarray
    error: np.ndarray | None = None

    @property
    def shape(self):
        return self.data.shape


def _first_image_hdu(path, label="image", timer=untimed):
    """(data, header) of the first HDU with 2-D pixel data. Primary for the
    pipeline products; Roman L2 cal files keep pixels in a SCI extension.

    ``timer`` counts the read (open and pixels) as ``forced_read_<label>_s``
    and the conversion to float64 as ``forced_convert_<label>_s``. ``path`` may be pixels already
    read and converted, ``(data, header)`` (a read in part), returned as they are."""
    if isinstance(path, tuple):
        return path
    with fits.open(path, memmap=False) as hdus:
        for hdu in hdus:
            with timer(f"forced_read_{label}_s"):
                pixels = hdu.data
            if pixels is not None and pixels.ndim == 2:
                with timer(f"forced_convert_{label}_s"):
                    data = np.asarray(pixels, dtype=np.float64)
                return data, hdu.header.copy()
    raise ValueError(f"no 2-D image HDU in {path}")


def open_image(path, uncert_path=None, label="image", timer=untimed):
    """Open a staged image for photometry.

    Parameters
    ----------
    path : str
        Local FITS file (difference or science image).
    uncert_path : str, optional
        Local FITS file holding the matching per-pixel uncertainty, same
        shape. When omitted ``error`` is None and the caller falls back on
        :func:`error_array`. This is the seam for the pipeline's own
        uncertainty products once they exist: pass the file, nothing else
        changes.
    label, timer
        ``timer`` counts the image's read and conversion under ``label``
        (:func:`_first_image_hdu`), the uncertainty's under ``uncert``, the
        mask as ``forced_mask_s`` and the WCS as ``forced_wcs_s``.

    Returns
    -------
    ChipImage
    """
    data, header = _first_image_hdu(path, label, timer)
    with timer("forced_mask_s"):
        mask = ~np.isfinite(data)
    error = None
    if uncert_path is not None:
        error, _ = _first_image_hdu(uncert_path, "uncert", timer)
        if error.shape != data.shape:
            raise ValueError(f"uncertainty {uncert_path} has shape {error.shape}, "
                             f"image {path} has {data.shape}")
        with timer("forced_mask_s"):
            mask |= ~np.isfinite(error) | (error <= 0.0)
    with timer("forced_wcs_s"):
        wcs = WCS(header)
    logger.debug("open_image: %s %s, %d masked px, error %s",
                 path, data.shape, int(mask.sum()), "file" if error is not None else "none")
    return ChipImage(path=str(path), data=data, header=header, wcs=wcs, mask=mask, error=error)


def _windows(shape, x, y, half):
    """``(y0, y1, x0, x1)`` boxes of side ``2 half + 1`` about each 1-based pixel position, on the image."""
    ny, nx = shape
    xi = np.rint(np.asarray(x, dtype=float) - 1.0).astype(int)
    yi = np.rint(np.asarray(y, dtype=float) - 1.0).astype(int)
    return [(max(0, j - half), min(ny, j + half + 1), max(0, i - half), min(nx, i + half + 1))
            for i, j in zip(xi, yi)]


def _mesh_at(mesh, box_size, windows, dtype):
    """Background2D's full-size image of ``mesh`` (``background`` or ``background_rms``), evaluated
    on ``windows`` only: ``{window: array}``.

    The same values, bit for bit, as photutils' own ``scipy.ndimage.zoom`` of the mesh
    (``grid_mode=True``, cubic, ``reflect``) cropped and clipped to the mesh's range: the spline
    prefilter once on the mesh, then ``affine_transform`` over each window with zoom's coordinate
    mapping, which is how photutils evaluates the zoom in row bands when given threads (its
    ``_BkgZoomInterpolator._threaded_zoom``). A constant mesh is that constant, as photutils
    returns it. Each full-size zoom is about 0.55 s on a 4089 px image; a window, about 30 us.
    """
    from scipy.ndimage import affine_transform, spline_filter

    mesh = np.asarray(mesh)
    lo, hi = np.min(mesh), np.max(mesh)
    if lo == hi:
        return {w: np.full((w[1] - w[0], w[3] - w[2]), lo, dtype=dtype) for w in windows}
    ratio = 1.0 / np.array([box_size, box_size], dtype=float)
    offset = 0.5 * ratio - 0.5
    filtered = spline_filter(mesh, 3, output=np.float64, mode="reflect")
    out = {}
    for w in windows:
        if w in out:
            continue
        values = np.empty((w[1] - w[0], w[3] - w[2]), dtype=mesh.dtype)
        affine_transform(filtered, ratio, offset=(w[0] * ratio[0] + offset[0], w[2] * ratio[1] + offset[1]),
                         output_shape=values.shape, output=values, order=3, mode="reflect",
                         prefilter=False)
        out[w] = np.clip(values, lo, hi, out=values)
    return out


def error_array(data, product, gain=None, mask=None, box_size=ERROR_BOX_PX, at=None):
    """Fallback per-pixel uncertainty for an image whose pipeline
    uncertainty product (PrevImage.diff_uncert / sci_uncert) is missing.

    The normal path is ``open_image(..., uncert_path=...)`` with that
    product, as the pipeline's own PSF photometry does; nothing else
    depends on how the error was obtained.

    Parameters
    ----------
    data : numpy.ndarray
        Image pixels.
    product : {"diff", "science"}
        ``"diff"``: the local background rms alone. The subtraction noise
        from both inputs is already in the residuals; what is missed is the
        extra Poisson noise under bright stars.
        ``"science"``: background rms plus the Poisson term of the
        background-subtracted signal, which needs ``gain``.
    gain : float, optional
        Electrons per data unit, for the Poisson term: [e- per DN/s] for a
        DN/s image (the gain times EXPTIME). When None for a science image
        the term is skipped and a warning logged.
    mask : numpy.ndarray of bool, optional
        Pixels to leave out of the background estimate (non-finite pixels
        are always left out). Masked pixels get NaN error.
    box_size : int
        Side of the boxes the background and rms are estimated in.
    at : tuple of array_like, optional
        ``(x, y)``, 1-based pixel positions: the error is computed only
        within :data:`STAMP_MARGIN_PX` of each (every pixel a fit there
        reads) and is NaN elsewhere. The values are the whole image's, bit
        for bit (:func:`_mesh_at`): the box statistics still cover the whole
        image; only their interpolation back to pixels is skipped.

    Returns
    -------
    numpy.ndarray of float32, same shape as ``data``
        Positive error per pixel, NaN where masked (and, with ``at``,
        outside its windows).

    Notes
    -----
    Background and rms come from a sigma-clipped median and MAD per box
    (robust in crowded fields), median-filtered over 3x3 boxes and
    interpolated back to the pixel grid, i.e. photutils ``Background2D``.
    """
    if product not in ("diff", "science"):
        raise ValueError(f"product must be 'diff' or 'science', got {product!r}")
    if at is not None:
        return error_at(data, product, error_meshes(data, mask=mask, box_size=box_size),
                        gain=gain, mask=mask, at=at)
    data, bad = _bad_pixels(data, mask)
    poisson = _poisson(product, gain)
    background = _background(data, bad, box_size)
    if isinstance(background, tuple):
        level, rms = background
        background = np.full(data.shape, level)
        variance = np.full(data.shape, rms ** 2)
    else:
        bkg = background
        background = bkg.background.astype(np.float64) if poisson else None
        variance = bkg.background_rms.astype(np.float64) ** 2
    if poisson:
        variance += np.clip(data - background, 0.0, None) / float(gain)
    error = np.sqrt(variance).astype(np.float32)
    error[bad] = np.nan
    return error


def _bad_pixels(data, mask):
    """``data`` as float64 and the pixels :func:`error_array` leaves out: non-finite, or in ``mask``."""
    data = np.asarray(data, dtype=np.float64)
    bad = ~np.isfinite(data)
    if mask is not None:
        bad |= np.asarray(mask, dtype=bool)
    return data, bad


def _poisson(product, gain):
    """Whether the science image's Poisson term is added (the background is read only for it)."""
    if product == "science" and gain is None:
        logger.warning("error_array: science image without gain; Poisson term skipped")
    return product == "science" and gain is not None


def _background(data, bad, box_size):
    """photutils ``Background2D`` of ``data`` with ``bad`` left out, or where it fails one global
    robust ``(level, rms)``."""
    try:
        # No sigma clipping: photutils counts clipped pixels towards a box's
        # exclusion, and a difference image's heavy tails clip >10% of every
        # box (16% measured on a real sfft image, 2026-10-05), which at the
        # default exclude_percentile rejects every box. The median/MAD
        # estimators are robust without the clip, and keeping the default
        # exclusion means a box is still dropped when it is mostly masked.
        return Background2D(data, box_size, mask=bad, filter_size=(3, 3),
                            sigma_clip=None,
                            bkg_estimator=MedianBackground(),
                            bkg_rms_estimator=MADStdBackgroundRMS())
    except ValueError as exc:
        # e.g. an image too small or too masked for any box: one global
        # robust level and rms, which still gives sane fit weights. With no
        # good pixel there is no level, and an all-NaN error would leave
        # every forced row without a value: it raises (err-edges-sci).
        from astropy.stats import mad_std
        good = data[~bad]
        if good.size == 0:
            raise ValueError(f"error_array: no good pixel for a background in a "
                             f"{data.shape} image") from exc
        level, rms = float(np.median(good)), float(mad_std(good))
        logger.warning("error_array: Background2D failed (%s); using a global level %.3g, rms %.3g",
                       str(exc).split("(")[0].strip(), level, rms)
        return level, rms


def error_meshes(data, mask=None, box_size=ERROR_BOX_PX):
    """What :func:`error_array` needs of the whole image ``data`` (``mask`` as its): Background2D's
    background and rms meshes and their box, ``{"box", "bkg_mesh", "rms_mesh"}``, or where it fails
    the global ``{"level", "rms"}``. Small (a 64 px box gives a 64 by 64 mesh on a 4089 px image)."""
    data, bad = _bad_pixels(data, mask)
    background = _background(data, bad, box_size)
    if isinstance(background, tuple):
        return {"level": background[0], "rms": background[1]}
    return {"box": int(np.atleast_1d(background.box_size)[0]),
            "bkg_mesh": np.asarray(background.background_mesh),
            "rms_mesh": np.asarray(background.background_rms_mesh)}


def error_at(data, product, meshes, gain=None, mask=None, at=None):
    """:func:`error_array` with ``at``, from its :func:`error_meshes` ``meshes``: the same values,
    bit for bit, within :data:`STAMP_MARGIN_PX` of each position and NaN elsewhere."""
    data, bad = _bad_pixels(data, mask)
    poisson = _poisson(product, gain)
    windows = _windows(data.shape, at[0], at[1], STAMP_MARGIN_PX)
    if "level" in meshes:
        background = np.full(data.shape, meshes["level"])
        variance = np.full(data.shape, meshes["rms"] ** 2)
    else:
        box = meshes["box"]
        rms_at = _mesh_at(meshes["rms_mesh"], box, windows, data.dtype)
        bkg_at = _mesh_at(meshes["bkg_mesh"], box, windows, data.dtype) if poisson else {}
        variance = np.full(data.shape, np.nan)
        background = np.full(data.shape, np.nan) if poisson else None
        for w, values in rms_at.items():
            variance[w[0]:w[1], w[2]:w[3]] = values.astype(np.float64) ** 2
            if poisson:
                background[w[0]:w[1], w[2]:w[3]] = bkg_at[w].astype(np.float64)
    if poisson:
        variance += np.clip(data - background, 0.0, None) / float(gain)
    error = np.sqrt(variance).astype(np.float32)
    error[bad] = np.nan
    return error


def write_error_meshes(path, meshes):
    """Write :func:`error_meshes`' ``meshes`` to the FITS file ``path``: the box or the global level
    and rms in the primary header, each mesh an extension in its own dtype (read back bit for bit)."""
    header = fits.Header()
    hdus = []
    if "level" in meshes:
        header["ERRLEVEL"] = (float(meshes["level"]), "global background level (Background2D failed)")
        header["ERRRMS"] = (float(meshes["rms"]), "global background rms (Background2D failed)")
    else:
        header["ERRBOX"] = (int(meshes["box"]), "Background2D box size, px")
        hdus += [fits.ImageHDU(np.asarray(meshes["bkg_mesh"]), name="BKGMESH"),
                 fits.ImageHDU(np.asarray(meshes["rms_mesh"]), name="RMSMESH")]
    fits.HDUList([fits.PrimaryHDU(header=header), *hdus]).writeto(path, overwrite=True)


def science_error_meshes(path):
    """:func:`error_meshes` of the science image file ``path`` on exactly the pixels and mask
    :func:`forced_photometry` measures it on (:func:`open_image`, no uncertainty file)."""
    image = open_image(path)
    return error_meshes(image.data, mask=image.mask)


def read_error_meshes(path):
    """:func:`write_error_meshes`' file as :func:`error_meshes` returned it."""
    with fits.open(path, memmap=False) as hdus:
        header = hdus[0].header
        if "ERRLEVEL" in header:
            return {"level": float(header["ERRLEVEL"]), "rms": float(header["ERRRMS"])}
        native = {n: hdus[n].data.astype(hdus[n].data.dtype.newbyteorder("="))
                  for n in ("BKGMESH", "RMSMESH")}
        return {"box": int(header["ERRBOX"]), "bkg_mesh": native["BKGMESH"], "rms_mesh": native["RMSMESH"]}


#: Measurement.flags bit set by this module: the fit returned a non-finite
#: flux or uncertainty. photutils 3.0 uses bits up to 1 << 11 (see the
#: bit list in param_registry.py), so ours start at 1 << 16.
FLAG_NONFINITE = 1 << 16

#: Measurement.flags bit set by this module: the unmasked pixels of the fit box hold too little of
#: the PSF's light (:func:`unmasked_light`) for the fit to give the source's flux; flux and
#: uncertainty are NaN, so ``FLAG_NONFINITE`` is set with it.
FLAG_LOW_LIGHT = 1 << 17


def project_positions(wcs, shape, positions, margin=STAMP_MARGIN_PX):
    """Sky positions to 1-based pixel coordinates, and which are usable.

    Parameters
    ----------
    wcs : astropy.wcs.WCS
    shape : tuple of int
        Image shape ``(ny, nx)``.
    positions : sequence of Position
    margin : int
        A position within ``margin`` pixels of any edge is off-chip: its
        fit region would run off the image.

    Returns
    -------
    x, y : numpy.ndarray of float
        1-based pixel coordinates (FITS convention), distortion included.
    on_chip : numpy.ndarray of bool
        Finite and inside ``[1 + margin, n - margin]`` on both axes.

    Notes
    -----
    The inverse of a distorted WCS is iterative; positions far outside
    the chip may not converge and come back non-finite, which counts as
    off-chip. Positions reaching here have passed the footprint test, so
    that is rare and only ever at the edges.
    """
    ra = np.array([p.ra for p in positions], dtype=float)
    dec = np.array([p.dec for p in positions], dtype=float)
    if len(ra) == 0:
        empty = np.zeros(0, dtype=float)
        return empty, empty.copy(), np.zeros(0, dtype=bool)
    x, y = wcs.all_world2pix(ra, dec, 1, quiet=True)
    x = np.asarray(x, dtype=float); y = np.asarray(y, dtype=float)
    ny, nx = shape
    on_chip = (np.isfinite(x) & np.isfinite(y)
               & (x >= 1 + margin) & (x <= nx - margin)
               & (y >= 1 + margin) & (y <= ny - margin))
    return x, y, on_chip


def load_psf(path, oversampling=None, timer=untimed):
    """The photutils PSF model for forced fitting: an ImagePSF built from
    a PSF image at unit flux, with its position fixed so only the flux is
    fit.

    Parameters
    ----------
    path : str
        Local FITS file holding the PSF image.
    oversampling : int, optional
        The image's oversampling; by default its ``OVERSAMP`` card, 1 when
        absent (the detector-sampled PSF products). An oversampled stamp is
        scaled to sum to ``oversampling ** 2``, which is unit flux for
        ``ImagePSF`` (:func:`rapidpipe.science.psfmodel.unit_flux`); unit sum
        would fit ``oversampling ** 2`` times the flux.
    """
    from photutils.psf import ImagePSF

    psf_data, header = _first_image_hdu(path, "psf", timer)
    if oversampling is None:
        oversampling = psfmodel.oversampling(header)
    try:
        data = psfmodel.unit_flux(psf_data, oversampling)
    except ValueError as exc:
        raise ValueError(f"PSF {path}: {exc}") from exc
    psf = ImagePSF(data, flux=1.0, x_0=0.0, y_0=0.0, oversampling=oversampling)
    psf.x_0.fixed = True
    psf.y_0.fixed = True
    return psf


def unmasked_light(mask, psf, x, y, fit_shape=FIT_SHAPE):
    """The fraction of the PSF's light in the fit box that falls on usable pixels, per position.

    The PSF is placed at the position and summed over the box's pixels that
    are on the image and not in ``mask``, over its sum on the whole box. The
    light and not the pixel count, because a masked core leaves the flux to
    the wings and a masked corner costs nothing.

    Parameters
    ----------
    mask, psf, x, y, fit_shape
        As :func:`psfphot` takes them, ``x`` and ``y`` 1-based.

    Returns
    -------
    numpy.ndarray of float
        From 0 (nothing left) to 1, in the order of ``x``.
    """
    x = np.asarray(x, dtype=float)[:, None, None] - 1.0
    y = np.asarray(y, dtype=float)[:, None, None] - 1.0
    ny, nx = fit_shape
    # the pixels photutils fits: astropy's overlap_slices takes the box from ceil(position - size / 2)
    col = (np.ceil(x - nx / 2.0) + np.arange(nx)[None, None, :]).astype(int)
    row = (np.ceil(y - ny / 2.0) + np.arange(ny)[None, :, None]).astype(int)
    light = np.clip(psf.evaluate(*np.broadcast_arrays(col - x, row - y), 1.0, 0.0, 0.0), 0.0, None)
    mask = np.asarray(mask, dtype=bool)
    on_image = (col >= 0) & (col < mask.shape[1]) & (row >= 0) & (row < mask.shape[0])
    usable = on_image & ~mask[np.clip(row, 0, mask.shape[0] - 1), np.clip(col, 0, mask.shape[1] - 1)]
    return (light * usable).sum(axis=(1, 2)) / light.sum(axis=(1, 2))


def psfphot(data, error, mask, psf, x, y, fit_shape=FIT_SHAPE, min_light=0.0):
    """Forced PSF fluxes at fixed pixel positions: one vectorized
    PSFPhotometry call over every position.

    Parameters
    ----------
    data, error, mask : numpy.ndarray
        Image, its per-pixel uncertainty, and the unusable-pixel mask.
    psf : ImagePSF
        From :func:`load_psf`, positions fixed.
    x, y : array_like
        1-based pixel positions to fit.
    fit_shape : tuple of int
        Fit region around each position.
    min_light : float
        The least fraction of the PSF's light in the fit region its unmasked
        pixels may hold (:func:`unmasked_light`); a position with less is not
        measured. 0 measures every position.

    Returns
    -------
    flux, fluxerr : numpy.ndarray of float
        In the order of ``x``; NaN where the fit failed or ``min_light``
        is not met.
    flags : numpy.ndarray of int
        photutils' flags for the fit, plus ``FLAG_NONFINITE`` when the
        flux or its error is not finite and ``FLAG_LOW_LIGHT`` when
        ``min_light`` is not met.
    """
    from astropy.table import QTable
    from photutils.psf import PSFPhotometry

    x = np.asarray(x, dtype=float); y = np.asarray(y, dtype=float)
    if len(x) == 0:
        empty = np.zeros(0, dtype=float)
        return empty, empty.copy(), np.zeros(0, dtype=int)
    # photutils works in 0-based array coordinates
    init = QTable({"x_init": x - 1.0, "y_init": y - 1.0})
    phot = PSFPhotometry(psf_model=psf, fit_shape=fit_shape,
                         aperture_radius=max(fit_shape) / 2.0 + 0.5)
    table = phot(data, error=error, mask=mask, init_params=init)
    flux = np.asarray(table["flux_fit"], dtype=float)
    fluxerr = np.asarray(table["flux_err"], dtype=float)
    flags = np.asarray(table["flags"], dtype=int)
    low = unmasked_light(mask, psf, x, y, fit_shape) < min_light
    flux[low] = fluxerr[low] = np.nan
    flags[low] |= FLAG_LOW_LIGHT
    bad = ~np.isfinite(flux) | ~np.isfinite(fluxerr)
    flags[bad] |= FLAG_NONFINITE
    return flux, fluxerr, flags


def forced_photometry(image_path, psf_path, positions, rid, product, uncert_path=None,
                      gain=None, fit_shape=FIT_SHAPE, margin=STAMP_MARGIN_PX, timer=untimed,
                      error_meshes_path=None, min_light=0.0):
    """Forced PSF photometry of one staged image at a set of sky positions.

    Parameters
    ----------
    image_path, psf_path : str
        Local FITS files: the image and its PSF.
    positions : sequence of Position
        Sky positions to measure; only those landing on the chip get a row.
    rid : int
        Identifier stamped on every row (the image's ``rid``).
    product : {"diff", "science"}
        Passed to :func:`error_array` when no uncertainty file is given.
    uncert_path : str, optional
        Per-pixel uncertainty file; see :func:`open_image`.
    gain : float, optional
        For the science-image Poisson term when the error is estimated, in
        electrons per data unit: [e- per DN/s] for the DN/s science image.
        Defaults to the header's ``GAINEFF`` when present (the difference
        stage writes it as the gain times EXPTIME, [e- per DN/s]); never
        ``GAIN``, which the pipeline keeps out of its images.
    fit_shape, margin, min_light
        See :func:`psfphot` and :func:`project_positions`.
    error_meshes_path : str, optional
        With no uncertainty file, the image's :func:`write_error_meshes` file (the difference
        stage publishes the science image's, :data:`SCI_ERROR_BASENAME`): the error is computed
        from it at the positions (:func:`error_at`), and no ``Background2D`` runs here. Without
        it the meshes are computed from the whole image (:func:`error_meshes`); the values are
        the same, bit for bit.
    timer : callable
        A context manager by count name (:func:`untimed`, the default, counts
        nothing): the reads and conversions (:func:`open_image`), the
        projection ``forced_project_s``, the error ``forced_error_<product>_s``
        (inside it the meshes file's read ``forced_read_errmesh_s``, or the whole image's
        ``Background2D`` ``forced_error_background2d_s``),
        the PSF load ``forced_psf_s`` (its own read inside it, as
        ``forced_read_psf_s``) and the fit ``forced_fit_s``.

    Returns
    -------
    list of Measurement
        One per position that lands on the chip, in input order. A
        position off the chip has no row; a position on the chip whose
        fit fails has a row with NaN flux and non-zero flags.
    """
    positions = list(positions)
    image = open_image(image_path, uncert_path=uncert_path, label=product, timer=timer)
    with timer("forced_project_s"):
        x, y, on_chip = project_positions(image.wcs, image.shape, positions, margin=margin)
    idx = np.flatnonzero(on_chip)
    if len(idx) == 0:
        logger.info("forced_photometry: rid=%s none of %d positions on %s", rid, len(positions), image_path)
        return []
    error = image.error
    if error is None:            # computed only about the positions, all a fit reads (error_array)
        if gain is None:
            gain = image.header.get("GAINEFF")
        with timer(f"forced_error_{product}_s"):
            if error_meshes_path is not None:
                with timer("forced_read_errmesh_s"):
                    meshes = read_error_meshes(error_meshes_path)
            else:
                with timer("forced_error_background2d_s"):   # over the whole image
                    meshes = error_meshes(image.data, mask=image.mask)
            error = error_at(image.data, product, meshes, gain=gain, mask=image.mask, at=(x[idx], y[idx]))
    with timer("forced_psf_s"):
        psf = load_psf(psf_path, timer=timer)
    with timer("forced_fit_s"):
        flux, fluxerr, flags = psfphot(image.data, error, image.mask, psf, x[idx], y[idx], fit_shape=fit_shape,
                                       min_light=min_light)
    rows = [Measurement(pos_id=positions[i].pos_id, rid=int(rid), x=float(x[i]), y=float(y[i]),
                        flux=float(f), fluxerr=float(e), flags=int(g))
            for i, f, e, g in zip(idx, flux, fluxerr, flags)]
    logger.info("forced_photometry: rid=%s %d of %d positions on chip, %d flagged",
                rid, len(rows), len(positions), int((flags != 0).sum()))
    return rows


# ---------------------------------------------------------------------------
# Forced aperture photometry (new, not dev's: rapid_docs decision-trigger-forced-photometry)
# ---------------------------------------------------------------------------

#: Aperture flag: the aperture reaches beyond the image's outer pixel edges; the flux is
#: the sum over the part on the image.
FLAG_AP_EDGE = 1

#: Aperture flag: a masked pixel (non-finite data, or an unusable uncertainty) overlaps
#: the aperture; the flux is the sum over the rest. Non-finite results take FLAG_NONFINITE.
FLAG_AP_MASKED = 2


def apphot(data, error, mask, x, y, diameter):
    """Forced circular-aperture fluxes at fixed pixel positions: one
    ``aperture_photometry`` call over every position.

    The aperture's overlap with each pixel is exact; masked pixels are
    left out of the sum and set :data:`FLAG_AP_MASKED`, and the part of an
    aperture beyond the image adds nothing and sets :data:`FLAG_AP_EDGE`.
    No background is subtracted: the images measured are background-
    subtracted already. No aperture correction is applied here
    (:func:`aperture_correction`).

    Parameters
    ----------
    data, error, mask : numpy.ndarray
        Image, its per-pixel uncertainty, and the unusable-pixel mask.
    x, y : array_like
        1-based pixel positions, as :func:`psfphot` takes them.
    diameter : float
        The aperture's diameter [pixels].

    Returns
    -------
    flux, fluxerr : numpy.ndarray of float
        In the order of ``x``; the error is photutils' ``aperture_sum_err``,
        ``sqrt(sum(w**2 * error**2))`` over the unmasked pixels from
        photutils 3.1, ``w`` each pixel's overlap (3.0 weights by ``w``).
    flags : numpy.ndarray of int
        :data:`FLAG_AP_EDGE`, :data:`FLAG_AP_MASKED` and
        :data:`FLAG_NONFINITE`, ORed.
    """
    from photutils.aperture import CircularAperture, aperture_photometry

    x = np.asarray(x, dtype=float); y = np.asarray(y, dtype=float)
    if len(x) == 0:
        empty = np.zeros(0, dtype=float)
        return empty, empty.copy(), np.zeros(0, dtype=int)
    radius = float(diameter) / 2.0
    # photutils works in 0-based array coordinates
    apertures = CircularAperture(np.column_stack([x - 1.0, y - 1.0]), r=radius)
    mask = np.asarray(mask, dtype=bool)
    table = aperture_photometry(data, apertures, error=error, mask=mask, method="exact")
    flux = np.asarray(table["aperture_sum"], dtype=float)
    fluxerr = np.asarray(table["aperture_sum_err"], dtype=float)
    flags = np.zeros(len(x), dtype=int)
    ny, nx = np.shape(data)
    # the image's outer pixel edges are at -0.5 and n - 0.5 in 0-based coordinates
    off = ((x - 1.0 - radius < -0.5) | (x - 1.0 + radius > nx - 0.5)
           | (y - 1.0 - radius < -0.5) | (y - 1.0 + radius > ny - 0.5))
    flags[off] |= FLAG_AP_EDGE
    for i, aperture_mask in enumerate(apertures.to_mask(method="exact")):
        overlap = aperture_mask.get_values(mask.astype(float))
        weights = aperture_mask.get_values(np.ones(mask.shape))
        if np.any((overlap > 0) & (weights > 0)):
            flags[i] |= FLAG_AP_MASKED
    bad = ~np.isfinite(flux) | ~np.isfinite(fluxerr)
    flags[bad] |= FLAG_NONFINITE
    return flux, fluxerr, flags


def psf_stamp(path):
    """A PSF file's stamp and its oversampling (``OVERSAMP``, 1 when absent), for
    :func:`aperture_correction`."""
    data, header = _first_image_hdu(path)
    return data, psfmodel.oversampling(header)


def aperture_correction(psf_data, oversampling, diameter):
    """The factor an aperture flux is multiplied by to estimate the PSF stamp's total.

    ``1 / f``, ``f`` the fraction of the stamp's light (summed to 1) inside
    a circular aperture of ``diameter`` detector pixels centered on the
    stamp, its radius scaled by ``oversampling`` to the stamp's samples.
    This is the PSF fit's convention: both estimate the light within the
    stamp, not beyond it.

    TODO (alerts-v01.00 to-do item 6): an encircled-energy correction for the
    light beyond the stamp; change this and the PSF fit's normalization
    together, so the aperture and PSF fluxes keep estimating the same total.

    Parameters
    ----------
    psf_data : numpy.ndarray
        The PSF stamp, centered at ``((n - 1) / 2, (m - 1) / 2)``.
    oversampling : int
        Samples per detector pixel on each axis.
    diameter : float
        The aperture's diameter [detector pixels].

    Returns
    -------
    float
        The correction, at least 1.

    Raises
    ------
    ValueError
        When the stamp has no positive total, or no light inside the aperture.
    """
    from photutils.aperture import CircularAperture, aperture_photometry

    stamp = np.nan_to_num(np.asarray(psf_data, dtype=np.float64))
    total = float(np.sum(stamp))
    if not np.isfinite(total) or total <= 0.0:
        raise ValueError(f"PSF stamp has non-positive total {total}")
    ny, nx = stamp.shape
    aperture = CircularAperture(((nx - 1) / 2.0, (ny - 1) / 2.0),
                                r=float(diameter) / 2.0 * int(oversampling))
    inside = float(aperture_photometry(stamp / total, aperture, method="exact")["aperture_sum"][0])
    if not np.isfinite(inside) or inside <= 0.0:
        raise ValueError(f"PSF stamp has no light inside a {diameter} px aperture")
    return 1.0 / min(inside, 1.0)


# ---------------------------------------------------------------------------
# Table: one row per object and epoch, both products merged
# ---------------------------------------------------------------------------

#: Columns of the forced-photometry table.
FORCED_TABLE_DTYPE = np.dtype([
    ("forced_id", "i8"), ("aid", "i8"), ("rid", "i8"), ("pid", "i8"),
    ("expid", "i8"), ("sca", "i2"), ("fid", "i2"), ("band", "U8"),
    ("mjdobs", "f8"), ("ra", "f8"), ("dec", "f8"), ("x", "f4"), ("y", "f4"),
    ("psf_flux", "f8"), ("psf_fluxerr", "f8"),
    ("science_flux", "f8"), ("science_fluxerr", "f8"),
    ("flags", "i4"), ("time_proc", "f8"),
])


def forced_measurement_id(rid, aid, ra, dec):
    """63-bit id of one forced measurement: a hash of the epoch, the object
    and the position actually used (to 0.1 mas).

    Deterministic, so re-reading a parquet file or loading it into a table
    is idempotent; position-dependent, so a re-run at an updated object
    position is a new measurement with a new id.
    """
    import hashlib

    key = f"{int(rid)}:{int(aid)}:{float(ra):.7f}:{float(dec):.7f}".encode()
    return int.from_bytes(hashlib.blake2b(key, digest_size=8).digest(), "big") & (2**63 - 1)
