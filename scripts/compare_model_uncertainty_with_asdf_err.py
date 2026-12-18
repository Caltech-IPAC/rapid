"""Compare the pipeline's simple-model uncertainty image with the ERR array of a Roman L2 ASDF file.

Steps:

1. Compute the effective gain and readout noise of the L2 image from its own
   arrays.  The ASDF data are in DN/s and romancal writes

       var_poisson = data / (g * t)          [(DN/s)^2]
       err**2      = var_poisson + var_rnoise (+ var_flat, when present),

   so per pixel g = data / (var_poisson * t), and the read-noise variance is
   err**2 - var_poisson when the file carries no var_rnoise array.  The
   effective readout noise in electrons is R = g * t * sqrt(var_rnoise).  Both
   are medians over pixels with dq == 0 (and data > 0 for the gain).  They are
   "effective" because they fold in the flat field and the ramp-fit weighting
   of the MA table, so they are not the detector gain and CDS read noise.
2. Convert the ASDF file to multi-extension FITS with ``asdf_to_fits`` from
   the dev branch's ``pipeline/ingestL2Files.py`` (SCI and ERR in DN).
3. Compute the 3-sigma clipped mean of SCI as the dev science pipeline does,
   and run the dev branch's
   ``reformat_simdata_fits_file_and_compute_uncertainty_image_via_simple_model``
   (``pipeline/differenceImageSubs.py``) with the effective gain and readout
   noise, giving the uncertainty image in DN/s (padded to 4089 x 4089).
4. Display the model uncertainty beside the ASDF ERR array (DN/s) and plot
   their differences.

The data must be in DN/s.  romancal's flux step multiplies data and err by
meta.photometry.conversion_megajanskys (and the variances by its square),
giving MJy/sr, and the arrays carry no unit of their own, so a file whose
meta.cal_step.flux is COMPLETE is refused unless ``--allow-flux-complete``
says its data are DN/s regardless.

The dev branch code is imported from a checkout of dev (``--dev-repo``).
``ingestL2Files.py`` reads its S3 and data-source settings when it is
imported; placeholders are set for any that are unset, since only the local
conversion is used and nothing is uploaded or registered.

Usage: python compare_model_uncertainty_with_asdf_err.py ASDF_FILE
       [--dev-repo ~/git/rapid] [--outdir DIR] [--show] [--allow-flux-complete]
"""

import argparse
import os
import subprocess
import sys
import warnings

import numpy as np
from astropy.io import fits
from astropy.visualization import ZScaleInterval

N_SIGMA = 3.0          # Clipping of the science-image statistics, as in the dev science pipeline
HDU_INDEX = 1          # SCI HDU of the converted FITS file
SATURATION_LEVEL = 2500000.0   # [DN] dev cdf/awsBatchSubmitJobs_launchSingleSciencePipeline.ini [SCI_IMAGE]


def effective_gain_and_readout_noise_from_arrays(data, err, var_poisson, dq, exptime,
                                                 var_rnoise=None, var_flat=None):
    """Compute the effective gain and readout noise from the arrays of a Roman L2 image.

    Parameters
    ----------
    data : numpy.ndarray
        Science array [DN/s].
    err : numpy.ndarray
        Total uncertainty array [DN/s].
    var_poisson : numpy.ndarray
        Poisson variance array [(DN/s)^2].
    dq : numpy.ndarray
        Data-quality array; only pixels with dq == 0 are used.
    exptime : float
        Exposure time [s].
    var_rnoise : numpy.ndarray or None, optional
        Read-noise variance array [(DN/s)^2]; if None it is taken as
        err**2 - var_poisson (- var_flat).
    var_flat : numpy.ndarray or None, optional
        Flat-field variance array [(DN/s)^2], subtracted when var_rnoise is None.

    Returns
    -------
    result : dict
        ``gain`` [electrons/DN] (median of data / (var_poisson * exptime) over
        pixels with data > 0 and var_poisson > 0), its 16th/84th percentiles
        ``gain_p16``/``gain_p84`` and pixel count ``gain_npix``;
        ``readout_noise`` [electrons] (gain * exptime * sqrt(median read-noise
        variance)) and ``rnoise_npix``; ``var_rnoise_source``.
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

    good = (np.asarray(dq) == 0) & np.isfinite(data) & np.isfinite(err) & np.isfinite(var_poisson)

    use_gain = good & (data > 0.0) & (var_poisson > 0.0)
    gain_per_pixel = data[use_gain] / (var_poisson[use_gain] * exptime)
    gain = float(np.median(gain_per_pixel))

    use_rnoise = good & np.isfinite(var_rnoise)
    readout_noise = float(gain * exptime * np.sqrt(np.median(var_rnoise[use_rnoise])))

    return {"gain": gain,
            "gain_p16": float(np.percentile(gain_per_pixel, 16)),
            "gain_p84": float(np.percentile(gain_per_pixel, 84)),
            "gain_npix": int(use_gain.sum()),
            "readout_noise": readout_noise,
            "rnoise_npix": int(use_rnoise.sum()),
            "var_rnoise_source": var_rnoise_source}


def check_flux_step(flux_status, allow_flux_complete=False):
    """Refuse an L2 file whose flux step has run, since its data may be in MJy/sr rather than DN/s.

    Parameters
    ----------
    flux_status : str or None
        ``meta.cal_step.flux`` of the file (COMPLETE, INCOMPLETE, SKIPPED, ...).
    allow_flux_complete : bool, optional
        Accept a COMPLETE flux step, for a file known to be in DN/s regardless.

    Returns
    -------
    None

    Raises
    ------
    ValueError
        If ``flux_status`` is COMPLETE and ``allow_flux_complete`` is False.
    """
    if str(flux_status).strip().upper() == "COMPLETE" and not allow_flux_complete:
        raise ValueError("meta.cal_step.flux = COMPLETE: romancal's flux step converts DN/s to MJy/sr, "
                         "and this script needs DN/s; pass --allow-flux-complete if the data are DN/s")


def effective_gain_and_readout_noise(asdf_file, allow_flux_complete=False):
    """Compute the effective gain and readout noise of a Roman L2 ASDF file from its own arrays.

    Parameters
    ----------
    asdf_file : str
        Path of the L2 ``_cal.asdf`` file, with data in DN/s.
    allow_flux_complete : bool, optional
        Passed to ``check_flux_step``.

    Returns
    -------
    result : dict
        ``flux_status`` (``meta.cal_step.flux``) and the keys of ``effective_gain_and_readout_noise_from_arrays``, plus
        ``exptime`` [s] and the ``data``, ``err`` (DN/s) and ``dq`` arrays.
    """
    import roman_datamodels as rdm

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        dm = rdm.open(asdf_file)

    try:
        flux_status = getattr(dm.meta.cal_step, "flux", None)
        check_flux_step(flux_status, allow_flux_complete)

        exptime = float(dm.meta.exposure.exposure_time)
        data = np.asarray(dm.data, dtype=np.float64)
        err = np.asarray(dm.err, dtype=np.float64)
        dq = np.asarray(dm.dq)
        var_rnoise = getattr(dm, "var_rnoise", None)
        var_flat = getattr(dm, "var_flat", None)
        result = effective_gain_and_readout_noise_from_arrays(
            data, err, dm.var_poisson, dq, exptime,
            var_rnoise=None if var_rnoise is None else np.asarray(var_rnoise),
            var_flat=None if var_flat is None else np.asarray(var_flat))
    finally:
        dm.close()

    result.update({"flux_status": flux_status, "exptime": exptime, "data": data, "err": err, "dq": dq})
    return result


def import_dev_modules(dev_repo):
    """Import the dev branch's ingestL2Files, differenceImageSubs and rapid_pipeline_subs.

    Parameters
    ----------
    dev_repo : str
        Root of a checkout of the rapid repository's dev branch.

    Returns
    -------
    ingest, dfis, util : module
        ``pipeline/ingestL2Files.py``, ``pipeline/differenceImageSubs.py`` and
        ``modules/utils/rapid_pipeline_subs.py`` of that checkout.
    """
    try:
        branch = subprocess.run(["git", "-C", dev_repo, "rev-parse", "--abbrev-ref", "HEAD"],
                                capture_output=True, text=True, check=True).stdout.strip()
        commit = subprocess.run(["git", "-C", dev_repo, "rev-parse", "--short", "HEAD"],
                                capture_output=True, text=True, check=True).stdout.strip()
        print(f"dev code from {dev_repo} at {branch} {commit}")
        if branch != "dev":
            print(f"*** Warning: {dev_repo} is on {branch}, not dev")
    except (OSError, subprocess.CalledProcessError):
        print(f"*** Warning: could not read the git branch of {dev_repo}")

    # Only the local conversion is used, so the S3 and data-source settings
    # ingestL2Files.py insists on at import time are given placeholders.
    os.environ.setdefault("RAPIDL2INPUTBUCKET", "unused-local-conversion")
    os.environ.setdefault("RAPIDL2OUTPUTBUCKET", "unused-local-conversion")
    os.environ.setdefault("RAPIDDATASOURCE", "OnOrbit")

    for path in (os.path.join(dev_repo, "pipeline"), dev_repo):
        if path not in sys.path:
            sys.path.insert(0, path)

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        import ingestL2Files as ingest
        import differenceImageSubs as dfis
        import modules.utils.rapid_pipeline_subs as util

    return ingest, dfis, util


def plot_comparison(model_unc, err, data, dq, title, png_images, png_differences):
    """Plot the model uncertainty beside the ASDF ERR array, and their differences.

    Parameters
    ----------
    model_unc : numpy.ndarray
        Simple-model uncertainty image [DN/s], cropped to the ASDF shape.
    err : numpy.ndarray
        ASDF ERR array [DN/s].
    data : numpy.ndarray
        ASDF science array [DN/s], the x axis of the difference-vs-signal plot.
    dq : numpy.ndarray
        ASDF data-quality array; statistics use dq == 0 only.
    title : str
        Figure title.
    png_images : str
        Output PNG of the two images and their difference image.
    png_differences : str
        Output PNG of the difference histogram and difference vs signal.

    Returns
    -------
    stats : dict
        Median and 16th/84th percentiles of model - err [DN/s] and of
        model / err over pixels with dq == 0 and finite values.
    """
    import matplotlib.pyplot as plt

    diff = model_unc - err
    good = (dq == 0) & np.isfinite(diff) & (err > 0)
    ratio = model_unc[good] / err[good]

    stats = {"diff_median": float(np.median(diff[good])),
             "diff_p16": float(np.percentile(diff[good], 16)),
             "diff_p84": float(np.percentile(diff[good], 84)),
             "ratio_median": float(np.median(ratio)),
             "ratio_p16": float(np.percentile(ratio, 16)),
             "ratio_p84": float(np.percentile(ratio, 84)),
             "npix": int(good.sum())}

    # Same display range for both uncertainty images, so they can be compared by eye.
    vmin, vmax = ZScaleInterval().get_limits(err[good])
    dlim = float(np.percentile(np.abs(diff[good]), 99.5))

    fig, axes = plt.subplots(1, 3, figsize=(18, 6.4), constrained_layout=True)
    panels = [(model_unc, "Simple-model uncertainty [DN/s]", "gray", vmin, vmax),
              (err, "ASDF ERR [DN/s]", "gray", vmin, vmax),
              (diff, "Model - ERR [DN/s]", "RdBu_r", -dlim, dlim)]
    for ax, (image, label, cmap, lo, hi) in zip(axes, panels):
        shown = ax.imshow(image, origin="lower", cmap=cmap, vmin=lo, vmax=hi, interpolation="nearest")
        ax.set_title(label)
        ax.set_xlabel("x [pixel]")
        ax.set_ylabel("y [pixel]")
        fig.colorbar(shown, ax=ax, shrink=0.8)
    fig.suptitle(title)
    fig.savefig(png_images, dpi=110)

    fig, axes = plt.subplots(1, 2, figsize=(14, 5.6), constrained_layout=True)

    ax = axes[0]
    lo, hi = np.percentile(diff[good], [0.1, 99.9])
    ax.hist(diff[good], bins=400, range=(lo, hi), color="#3a6ea5", histtype="stepfilled")
    ax.axvline(0.0, color="#888888", lw=1)
    ax.axvline(stats["diff_median"], color="#222222", lw=1.5, ls="--",
               label=f"median {stats['diff_median']:.2e}")
    ax.set_yscale("log")
    ax.set_xlabel("Model - ERR [DN/s]")
    ax.set_ylabel("Pixels (dq = 0)")
    ax.legend(frameon=False)
    ax.set_title("Distribution of the differences")

    ax = axes[1]
    signal = data[good]
    keep = signal > 0
    hb = ax.hexbin(signal[keep], diff[good][keep], xscale="log", bins="log", gridsize=150,
                   cmap="Blues", mincnt=1,
                   extent=(np.log10(np.percentile(signal[keep], 0.1)), np.log10(signal[keep].max()),
                           lo, hi))
    ax.axhline(0.0, color="#888888", lw=1)
    ax.set_xlabel("ASDF data [DN/s]")
    ax.set_ylabel("Model - ERR [DN/s]")
    ax.set_title("Difference vs signal (data > 0)")
    fig.colorbar(hb, ax=ax, label="Pixels")
    fig.suptitle(title)
    fig.savefig(png_differences, dpi=110)

    return stats


def main():
    """Run the comparison for one ASDF file and print the results."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("asdf_file", help="Roman L2 _cal.asdf file (DN/s)")
    parser.add_argument("--dev-repo", default=os.path.expanduser("~/git/rapid"),
                        help="checkout of the rapid dev branch (default ~/git/rapid)")
    parser.add_argument("--outdir", default=None,
                        help="output directory (default: the ASDF file's directory)")
    parser.add_argument("--show", action="store_true", help="also show the figures on screen")
    parser.add_argument("--allow-flux-complete", action="store_true",
                        help="accept a file whose meta.cal_step.flux is COMPLETE, as DN/s")
    args = parser.parse_args()

    # matplotlib is imported here, not at module level, so the unit tests need not install it.
    import matplotlib

    if not args.show:
        matplotlib.use("Agg")

    asdf_file = os.path.abspath(os.path.expanduser(args.asdf_file))
    outdir = os.path.abspath(os.path.expanduser(args.outdir or os.path.dirname(asdf_file)))
    os.makedirs(outdir, exist_ok=True)
    stem = os.path.basename(asdf_file).replace(".asdf", "")

    fits_file = os.path.join(outdir, stem + ".fits")
    reformatted_file = os.path.join(outdir, stem + "_reformatted.fits")
    unc_file = os.path.join(outdir, stem + "_reformatted_unc.fits")
    png_images = os.path.join(outdir, stem + "_unc_vs_err.png")
    png_differences = os.path.join(outdir, stem + "_unc_minus_err.png")

    # 1. Effective gain and readout noise.
    try:
        eff = effective_gain_and_readout_noise(asdf_file, args.allow_flux_complete)
    except ValueError as e:
        sys.exit(f"*** Error: {asdf_file}: {e}")
    print(f"meta.cal_step.flux = {eff['flux_status']}")
    print(f"EXPTIME = {eff['exptime']} s")
    print(f"Effective gain = {eff['gain']:.4f} electrons/DN "
          f"(per-pixel 16-84%: {eff['gain_p16']:.4f}-{eff['gain_p84']:.4f}, {eff['gain_npix']} pixels)")
    print(f"Effective readout noise = {eff['readout_noise']:.4f} electrons "
          f"(from {eff['var_rnoise_source']}, {eff['rnoise_npix']} pixels)")

    # 2. ASDF -> FITS with the dev branch ingest code.
    ingest, dfis, util = import_dev_modules(os.path.abspath(os.path.expanduser(args.dev_repo)))
    if not ingest.asdf_to_fits(asdf_file, fits_file):
        sys.exit(f"*** Error: dev ingestL2Files.asdf_to_fits could not convert {asdf_file}")

    # 3. Clipped mean and the simple-model uncertainty image, as the dev science pipeline does.
    stats_sci = util.fits_data_statistics_with_clipping(fits_file, N_SIGMA, HDU_INDEX, SATURATION_LEVEL)
    clipped_mean = float(stats_sci["clippedavg"])
    print(f"Clipped mean of SCI = {clipped_mean} DN")

    dfis.reformat_simdata_fits_file_and_compute_uncertainty_image_via_simple_model(
        fits_file, eff["gain"], eff["readout_noise"], clipped_mean, reformatted_file, unc_file)
    print(f"Wrote {reformatted_file}")
    print(f"Wrote {unc_file}")

    # 4. Compare with the ASDF ERR array, dropping the padded row and column.
    ny, nx = eff["err"].shape
    model_unc = fits.getdata(unc_file).astype(np.float64)[:ny, :nx]

    title = (f"{stem}: g_eff = {eff['gain']:.3f} e-/DN, "
             f"RN_eff = {eff['readout_noise']:.2f} e-, EXPTIME = {eff['exptime']:.2f} s")
    stats = plot_comparison(model_unc, eff["err"], eff["data"], eff["dq"], title,
                            png_images, png_differences)

    print(f"Model - ERR [DN/s], dq = 0 ({stats['npix']} pixels): median {stats['diff_median']:.4e}, "
          f"16-84% {stats['diff_p16']:.4e} to {stats['diff_p84']:.4e}")
    print(f"Model / ERR, dq = 0: median {stats['ratio_median']:.4f}, "
          f"16-84% {stats['ratio_p16']:.4f} to {stats['ratio_p84']:.4f}")
    print(f"Wrote {png_images}")
    print(f"Wrote {png_differences}")

    if args.show:
        import matplotlib.pyplot as plt
        plt.show()


if __name__ == "__main__":
    main()
