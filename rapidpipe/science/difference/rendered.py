"""A reference rendered for one science frame, in place of the resampled coadd.

Under ``[difference] rendered_reference_root`` the difference stage takes its
reference on the science grid from ``<root>/<science stem>_rendered.fits``: a
model of the sky on the science frame's own pixels (its primary HDU, the
frame's shape before the reformat step pads it), in DN/s at the frame's own
zero point, sky included, NaN where there is no model.
:func:`hand_on` writes it as the resampled reference the later steps read:

- grid: one row and one column are added at the high end, as the reformatted
  science image has them (:mod:`rapidpipe.science.difference.reformat`); they
  hold no model, so they are uncovered. No pixel is moved.
- units: DN/s at the science zero point become DN/s at the reference's,
  ``10 ** (0.4 * (zero_point_reference - zero_point_science))``, the scale the
  coadd was built on. Flux per science pixel is already what the resampled
  coadd holds, so no pixel area enters.
- sky: left in, as SWarp leaves the coadd's (``swarp_subtract_back = "N"``);
  ``[bkgest] subtract_from_reference`` then takes it out. An uncovered pixel
  is 0.0, as SWarp writes one.

The coverage map stays the resampled coadd's, 0 where the render has no
model. The stage leaves those pixels out of SFFT's kernel fit
(``--zeromargin 0``, unless the run sets a margin): they are the frame's
masked star cores, 0 in the reference and bright in the frame. The uncertainty image stays the coadd's too, and is not the render's:
the render's own noise differs, and which way that errs has not been
measured.
"""

from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
from astropy.io import fits

from rapidpipe.science.difference.background import uncovered_pixels

logger = logging.getLogger(__name__)


def file_name(science_image: str) -> str:
    """The render's file name for an L2 science image's: its stem, up to ``_cal``, and ``_rendered.fits``."""
    return science_image.split("_cal", 1)[0] + "_rendered.fits"


def hand_on(render: Path, reference_image: Path, coverage_map: Path, *, zero_point_science: float,
            zero_point_reference: float) -> dict[str, float]:
    """Write ``render`` over the resampled ``reference_image`` and blank ``coverage_map`` where it has no model.

    Parameters
    ----------
    render : Path
        The rendered reference, as the module's docstring describes it.
    reference_image, coverage_map : Path
        The resampled coadd and its coverage on the padded science grid, rewritten in place; each
        keeps its header.
    zero_point_science, zero_point_reference : float
        The science image's zero point and the one gain matching takes the reference to be on.

    Returns
    -------
    dict
        ``unit_factor`` and ``covered_fraction`` (of the padded grid), for the manifest.

    Raises
    ------
    ValueError
        When the render is not one row and one column smaller than the padded grid.
    """
    with fits.open(coverage_map, memmap=False) as hdul:
        coverage, coverage_header = np.array(hdul[0].data), hdul[0].header.copy()
    model = fits.getdata(render, 0)
    frame = (coverage.shape[0] - 1, coverage.shape[1] - 1)
    if np.shape(model) != frame:
        raise ValueError(f"its primary HDU has shape {np.shape(model)}, not the science frame's {frame}")
    padded = np.full(coverage.shape, np.nan)
    padded[:-1, :-1] = model
    coverage[~np.isfinite(padded)] = 0.0
    fits.writeto(coverage_map, coverage, coverage_header, overwrite=True)

    uncovered = uncovered_pixels(coverage_map)
    factor = 10 ** (0.4 * (zero_point_reference - zero_point_science))
    image = np.where(uncovered, 0.0, padded * factor).astype(np.float32)
    fits.writeto(reference_image, image, fits.getheader(reference_image, 0), overwrite=True)
    record = {"unit_factor": float(factor), "covered_fraction": float(1.0 - uncovered.mean())}
    logger.info("reference on the science grid is the render %s: %s", render.name, record)
    return record
