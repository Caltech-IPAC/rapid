"""SFFT: the command line.

SFFT itself is ``modules/sfft/sfft_rapid_crowded.py``, run by subprocess.
It is the published differencer, so a non-zero exit fails the job; the one it
gives when its masks leave no pixel to fit is raised as :class:`NoFitPixels`.

By default it runs with no activation step under the stage's own
interpreter, whose conda environment the pipeline image installs sfft
into, as ``[paths] python`` runs ZOGY. ``[sfft] python_cmd`` and
``activate_cmd`` name another interpreter and environment
(``rapidpipe/settings/base.toml``, ``[difference.sfft]``).
"""

from __future__ import annotations

import logging
from pathlib import Path

from rapidpipe.science.difference.tools import ToolFailed, ToolRunner

logger = logging.getLogger(__name__)

#: The script's exit code (its ``NO_FIT_PIXELS_EXIT``) when its masks leave no pixel to fit.
NO_FIT_PIXELS_EXIT = 4


class NoFitPixels(RuntimeError):
    """The masks cover the whole frame, as a very crowded field's bright stars do, so SFFT has nothing to fit."""


def run_sfft(runner: ToolRunner, command: str, *, cwd: Path) -> None:
    """Run SFFT's shell command; a nonzero exit raises, as :class:`NoFitPixels` when that is why."""
    try:
        runner.run_shell(command, cwd=cwd)
    except ToolFailed as exc:
        if exc.returncode != NO_FIT_PIXELS_EXIT:
            raise
        raise NoFitPixels("SFFT's masks cover the whole frame, so no pixel is left for the kernel fit") from exc


def build_sfft_command_args(python_cmd,
                            sfft_code,
                            filename_scifile,
                            filename_reffile,
                            filename_scicat,
                            filename_refcat,
                            filename_scipsf,
                            filename_refpsf,
                            filename_scisegm,
                            filename_refsegm,
                            science_image_filename,
                            crossconv_flag,
                            sfft_bsmask_value: str,
                            sfft_bsmask_radius: str,
                            sfft_use_gainmatch_catalogs: bool,
                            sfft_use_segmentation: bool | None,
                            sfft_zero_margin: str = "",
                            sfft_bsmask_isoarea: str = "",
                            sfft_bsmask_isofactor: str = "") -> list[str]:
    """The SFFT argument list.

    An empty ``sfft_bsmask_value`` takes the bright-source mask and the
    gain-match catalogs' use from the science file name: one set of values
    for a name that begins with ``r``, another for any other.
    ``sfft_use_segmentation`` of ``None`` is ``crossconv_flag``.
    ``sfft_zero_margin``, ``sfft_bsmask_isoarea`` and
    ``sfft_bsmask_isofactor`` are the kernel-fit masking: each empty one is
    left off the command; ``--bsmaskisofactor`` is passed
    only with ``--bsmaskisoarea``.
    """
    if sfft_bsmask_value == "":
        logger.warning("*** Warning: [sfft] sfft_bsmask_value is empty; falling back to the "
                       "science-image-filename test.")
        if "r" == science_image_filename[0]:
            sfft_bsmask_value = "20000.0"
            sfft_bsmask_radius = "30.0"
            sfft_use_gainmatch_catalogs = False
        else:
            sfft_bsmask_value = "50.0"
            sfft_bsmask_radius = "100.0"
            sfft_use_gainmatch_catalogs = True

    # A quirk in the SFFT software requires "./" before the positional inputs.
    sfft_cmd = [python_cmd,
                sfft_code,
                "./" + filename_scifile,
                "./" + filename_reffile]

    if sfft_use_gainmatch_catalogs:
        sfft_cmd += ["--scicat", filename_scicat, "--refcat", filename_refcat]

    sfft_cmd += ["--bsmaskvalue", str(sfft_bsmask_value),
                 "--bsmaskradius", str(sfft_bsmask_radius)]

    if sfft_bsmask_isoarea != "":
        sfft_cmd += ["--bsmaskisoarea", str(sfft_bsmask_isoarea)]
        if sfft_bsmask_isofactor != "":
            sfft_cmd += ["--bsmaskisofactor", str(sfft_bsmask_isofactor)]

    if sfft_zero_margin != "":
        sfft_cmd += ["--zeromargin", str(sfft_zero_margin)]

    # Without cross-convolution the SFFT difference PSF is the science PSF.
    sfft_cmd += ["--scipsf", filename_scipsf]

    if crossconv_flag:
        sfft_cmd += ["--crossconv", "--refpsf", filename_refpsf]

    if sfft_use_segmentation is None:
        sfft_use_segmentation = crossconv_flag

    if sfft_use_segmentation:
        sfft_cmd += ["--scisegm", filename_scisegm, "--refsegm", filename_refsegm]

    return sfft_cmd


def sfft_file_names(crossconv_flag: bool) -> dict[str, str]:
    """SFFT's fixed output names."""
    if crossconv_flag:
        names = {"diffimage": "sfftdiffimage_dconv_masked.fits",
                 "soln": "sfftsoln_cconv.fits",
                 "diffpsf": "sfftdiffpsf_dconv.fits"}
    else:
        names = {"diffimage": "sfftdiffimage_masked.fits",
                 "soln": "sfftsoln.fits",
                 "diffpsf": "sfftdiffpsf.fits"}
    names["cconvdiff"] = "sfftdiffimage_cconv_masked.fits"   # only made with crossconv_flag
    names["scisegm"] = "sfftscisegm.fits"
    names["refsegm"] = "sfftrefsegm.fits"
    names["diffimage_unc"] = "sfftdiffimage_uncert_masked.fits"
    return names


def shell_command(activate_cmd: str, sfft_cmd: list[str], deactivate_cmd: str = "deactivate") -> str:
    """The command `run_shell` executes.

    An empty ``activate_cmd`` means no activation and no deactivation: the
    command runs directly, as it does in the stage's own environment. A
    non-empty ``activate_cmd`` gives one shell command that activates, runs,
    then deactivates, joined by ``&&``.
    """
    if not activate_cmd:
        return " ".join(sfft_cmd)
    return activate_cmd + " && " + " ".join(sfft_cmd) + " && " + deactivate_cmd
