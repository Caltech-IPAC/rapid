"""Which of a job's files are kept, when its root is given an expiring one beside it.

A job writes under one root, ``RAPIDPIPE_OUTPUTS_ROOT``. Given a second, ``RAPIDPIPE_EXPIRING_ROOT``
(:data:`EXPIRING_ROOT`), it uploads there, under the same path below the root, every file
:func:`kept` does not name, and the rest to its own prefix (``rapidpipe.foundation.local``).
This module is the one list (label-stores, 2026-12-30).

The list is exhaustive: a file it does not name expires. So a file someone adds later that a
job reads fails that job at once, for a reader finds a file beside its anchor under the
writer's own prefix and never looks in the expiring root. A file joins the list when a job
reads it or it is a product to be kept without limit.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from fnmatch import fnmatchcase

#: The environment variable that names the second root.
EXPIRING_ROOT = "RAPIDPIPE_EXPIRING_ROOT"

#: The two stores a manifest's ``files`` name: the job's own prefix, and its twin below the expiring root.
OWN, EXPIRING = "own", "expiring"

#: The stages whose every file is kept.
KEPT_WHOLE = frozenset({"intake", "psf", "packet", "import"})

#: Of the other stages, the file names kept beside the manifest and the files it declares.
KEPT_FILES = {
    "reference": (
        # Read by the differences made against it, and by their packets.
        "awaicgen_output_mosaic_image.fits",
        "awaicgen_output_mosaic_uncert_image.fits",
        "awaicgen_output_mosaic_cov_map.fits",
        "awaicgen_output_mosaic_refimsexcat.txt",
        "refimage_psf.fits",
        # Read by no job; a reference's PSF-fit catalog is kept without limit (Ben, 2026-12-29), and
        # its refimcatalogs row names the text file under the job's own prefix.
        "refimage_psfcat.txt",
        "refimage_psfcat.parquet",
    ),
    "difference": (
        # Read for later images, by forced photometry: the plain names, then those [difference.sfft]
        # crossconv_flag gives.
        "sfftdiffimage_masked.fits",
        "sfftdiffimage_dconv_masked.fits",
        "sfftdiffimage_uncert_masked.fits",
        "bkg_subbed_science_image.fits",
        "bkg_subbed_science_image_errmesh.fits",
        "sfftdiffpsf.fits.gz",
        "sfftdiffpsf_dconv.fits.gz",
        # Read by the same image's packet job alone.
        "awaicgen_output_mosaic_image_resampled_gainmatched.fits.gz",
        "awaicgen_output_mosaic_uncert_image_resampled_gainmatched.fits.gz",
        "refimage_psf.fits.gz",
        "*_reformatted_unc.fits.gz",        # named after the L2 file
    ),
}


def kept(stage: str, path: str, declared: Collection[str]) -> bool:
    """Whether the file ``path`` (relative to the attempt) of a ``stage`` job is kept; ``declared`` is
    the paths of its manifest's ``outputs``, which the publisher reads under the job's own prefix."""
    return (path == "manifest.json" or path in declared or stage in KEPT_WHOLE
            or any(fnmatchcase(path.rsplit("/", 1)[-1], name) for name in KEPT_FILES.get(stage, ())))


def expiring_root(environ: Mapping[str, str], root: str) -> str | None:
    """The expiring root ``environ`` gives beside the outputs root ``root``, ``None`` without one.

    Raises ``ValueError`` when either is not ``s3://`` (a ``file://`` job writes in place and uploads
    nothing, so nothing would be split) or the two are one.
    """
    expiring = environ.get(EXPIRING_ROOT)
    if not expiring:
        return None
    if not (expiring.startswith("s3://") and root.startswith("s3://")):
        raise ValueError(f"{EXPIRING_ROOT} {expiring!r} beside the outputs root {root!r}: both must be s3:// URLs")
    if expiring.rstrip("/") == root.rstrip("/"):
        raise ValueError(f"{EXPIRING_ROOT} is the outputs root itself, {root!r}")
    return expiring
