"""SExtractor on the reference mosaic and the catalog's FWHM statistics.

The catalog is made from the mosaic with its uncertainty image as the
weight, and is named after the mosaic, ``image.fits`` replaced by
``refimsexcat.txt``. Its parameters, filter and star/galaxy files are under
the ``[paths] cfg_path`` setting (default ``/code/cdf``), as the
difference stage's catalogs' are.

The FWHM statistics are of the catalog's ``FWHM_IMAGE``: ``nanmin`` and
``nanmax``, the mode over point sources as ``fwhmmedpix``
(:mod:`rapidpipe.science.difference.fwhm`), ``fwhm_ref`` that mode in
arcseconds, and the percentile of the same sample that the quality bits
read (:mod:`.infobits`). The source count is the row count.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

import numpy as np

from rapidpipe.science.difference.fwhm import (
    POINT_SOURCE_CATALOG_PARAMS,
    ROMAN_WFI_PLATESCALE,
    catalog_fwhm_stats,
    fwhm_percentile,
)
from rapidpipe.science.difference.sextractor import (
    build_sextractor_command_line_args,
    parse_ascii_text_sextractor_catalog,
)

logger = logging.getLogger(__name__)

PARAMS_FILE = "rapidSexParamsRefImage.inp"
FILTER_FILE = "rapidSexRefImageFilter.conv"
STARNNW_FILE = "rapidSexRefImageStarGalaxyClassifier.nnw"


def catalog_name_for(filename_refimage_image: str) -> str:
    """The catalog's name: the mosaic's, ``image.fits`` replaced by ``refimsexcat.txt``."""
    return filename_refimage_image.replace("image.fits", "refimsexcat.txt")


def sextractor_refimage_command(sextractor_refimage_dict: Mapping[str, Any], cfg_path: str,
                                filename_refimage_image: str, filename_refimage_uncert: str,
                                executable: str = "sex") -> tuple[list[str], str]:
    """SExtractor's command on the mosaic and the catalog it names; ``(args, catalog)``."""
    filename_refimage_catalog = catalog_name_for(filename_refimage_image)
    d = {k: str(v) for k, v in sextractor_refimage_dict.items()}
    d["sextractor_detection_image"] = "None"
    d["sextractor_input_image"] = filename_refimage_image
    d["sextractor_weight_image"] = filename_refimage_uncert
    d["sextractor_parameters_name"] = cfg_path + "/" + PARAMS_FILE
    d["sextractor_filter_name"] = cfg_path + "/" + FILTER_FILE
    d["sextractor_starnnw_name"] = cfg_path + "/" + STARNNW_FILE
    d["sextractor_catalog_name"] = filename_refimage_catalog
    return build_sextractor_command_line_args(d, executable), filename_refimage_catalog


def generate_reference_image_catalog(runner, work_dir: Path,
                                     sextractor_refimage_dict: Mapping[str, Any], cfg_path: str,
                                     filename_refimage_image: str, filename_refimage_uncert: str,
                                     executable: str = "sex") -> tuple[str, int]:
    """Run SExtractor on the mosaic; ``(catalog name, exit code)``."""
    args, catalog = sextractor_refimage_command(
        sextractor_refimage_dict, cfg_path, filename_refimage_image, filename_refimage_uncert,
        executable)
    exit_code = runner.run(args, cwd=work_dir)
    return catalog, int(exit_code)


@dataclass(frozen=True)
class FwhmStatistics:
    """The catalog measurements refimmeta records."""

    fwhmmedpix: float         # the mode over point sources, pixels, despite the name
    fwhmminpix: float
    fwhmmaxpix: float
    nsexcatsources: int
    fwhm_ref: float           # fwhmmedpix in arcsec, 2 px when it is NaN or negative; logged, not recorded
    fwhmpctlpix: float        # the percentile of fwhmmedpix's sample, pixels (the quality bits')


def fwhm_statistics(catalog_path: Path, params_path: str | Path,
                    percentile: float = 90.0) -> FwhmStatistics:
    """The FWHM statistics and source count of the reference catalog.

    An empty catalog raises :class:`ValueError`; the stage reports that as
    its own error.
    """
    vals_refimage = parse_ascii_text_sextractor_catalog(
        catalog_path, params_path, POINT_SOURCE_CATALOG_PARAMS)
    nsexcatsources_refimage = len(vals_refimage)
    if nsexcatsources_refimage == 0:
        raise ValueError("zero-size array: the reference catalog has no sources")

    # The median FWHM is taken over point sources; over all sources galaxies pull it up.
    fwhm_ref_minpix, fwhm_ref_maxpix, fwhm_ref_medpix = catalog_fwhm_stats(
        vals_refimage, label="reference-image")
    logger.info("fwhm_ref_medpix,fwhm_ref_minpix,fwhm_ref_maxpix = %s %s %s",
                fwhm_ref_medpix, fwhm_ref_minpix, fwhm_ref_maxpix)

    fwhm_ref = fwhm_ref_medpix * ROMAN_WFI_PLATESCALE
    if np.isnan(fwhm_ref) or fwhm_ref < 0.0:
        fwhm_ref = 2.0 * ROMAN_WFI_PLATESCALE
    logger.info("fwhm_ref = %s", fwhm_ref)

    return FwhmStatistics(
        fwhmmedpix=float(fwhm_ref_medpix), fwhmminpix=float(fwhm_ref_minpix),
        fwhmmaxpix=float(fwhm_ref_maxpix), nsexcatsources=int(nsexcatsources_refimage),
        fwhm_ref=float(fwhm_ref), fwhmpctlpix=fwhm_percentile(vals_refimage, percentile))
