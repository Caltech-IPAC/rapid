"""Compare the pipeline's simple-model uncertainty image with the ERR array of a Roman L2 ASDF file.

Steps:

1. Compute the effective gain and readout noise of the L2 image from its own
   arrays.  The ASDF data are in DN/s and romancal writes

       var_poisson = data / (g * t)          [(DN/s)^2]
       err**2      = var_poisson + var_rnoise (+ var_flat, when present),

   so per pixel g = data / (var_poisson * t), and the read-noise variance is
   err**2 - var_poisson when the file carries no var_rnoise array.  The
   effective readout noise in electrons is R = g * t * sqrt(var_rnoise).  Both
   are medians over the pixels kept by the DQ selection (and data > 0 for the
   gain).  They are
   "effective" because they fold in the flat field and the ramp-fit weighting
   of the MA table, so they are not the detector gain and CDS read noise.
2. Convert the ASDF file to multi-extension FITS (SCI and ERR in DN) with
   main's ``rapidpipe.science.intake.asdf_to_fits``, as the intake stage
   does, with the ``[intake]`` settings, and write the effective gain and
   readout noise into its PRIMARY and SCI headers as GAIN [electrons/DN] and
   RDNOISE [electrons].
3. Compute the 3-sigma clipped mean of SCI with
   ``rapidpipe.science.difference.statistics.fits_data_statistics_with_clipping``
   and run ``rapidpipe.science.difference.reformat.
   reformat_simdata_fits_file_and_compute_uncertainty_image_via_simple_model``
   with the effective gain and readout noise, as the difference stage does,
   giving the uncertainty image in DN/s (padded to 4089 x 4089).  Both
   reformatted images inherit the SCI header, so their GAIN is rewritten as
   the effective gain times EXPTIME [e- per DN/s], the gain for their units;
   left at [e-/DN], SExtractor (GAIN_KEY = GAIN) would read it as the gain of
   a DN/s image and overstate the photon noise by sqrt(EXPTIME).
4. Display the model uncertainty beside the ASDF ERR array (DN/s) and plot
   their differences.

Pixels whose DQ has any of the ``--dq-bits-to-exclude`` bits set are left out
of the gain, the readout noise and every comparison statistic and plot (the
image panels show all pixels).  The default, ``all``, excludes a pixel with
any flag, i.e. keeps dq == 0.  The option takes an integer (decimal or 0x
hex), roman_datamodels pixel-flag names, or both, comma separated, e.g.
``--dq-bits-to-exclude DO_NOT_USE,SATURATED,JUMP_DET`` or ``34671619`` (the
flight overlay's ``[intake] dq_mask_bits``).  The clipped mean and the
uncertainty image are computed as the pipeline computes them, with no DQ
selection beyond what the conversion's ``dq_mask_bits`` sets to NaN.

The data must be in DN/s.  romancal's flux step multiplies data and err by
meta.photometry.conversion_megajanskys (and the variances by its square),
giving MJy/sr, and the arrays carry no unit of their own, so a file whose
meta.cal_step.flux is COMPLETE is refused unless ``--allow-flux-complete``
says its data are DN/s regardless.

The settings are resolved as ``rapidpipe run create`` resolves them: the
shipped ``foundation-thin.toml`` (or ``--settings``), an optional dataset
overlay (``--overlay``, e.g. ``rapidpipe/settings/datasets/flight.toml``) and
``--set TABLE.key=value`` overrides.  The conversion uses ``[intake]``
sip_degree, sip_max_pix_error, nominal_zptmag, dq_mask_bits, jump_grow and gw_ghost;
``rederive_wcs`` is not applied (it needs the distortion reference from the
CRDS store, and changes only the WCS, not the pixels compared here).  The
statistics use ``[difference.sci_image] saturation_level`` and
``[difference.statistics] clip_correction_seed``.  ``rapidpipe`` is imported
from the checkout this script is in.

Usage: python compare_model_uncertainty_with_asdf_err.py ASDF_FILE
       [--settings TOML] [--overlay TOML] [--set TABLE.key=value ...]
       [--outdir DIR] [--show] [--allow-flux-complete]
       [--dq-bits-to-exclude all|INT|FLAG[,FLAG...]]
"""

import argparse
import logging
import os
import sys
import warnings
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from astropy.io import fits
from astropy.visualization import ZScaleInterval

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

SHIPPED_SETTINGS = REPO_ROOT / "rapidpipe" / "settings" / "foundation-thin.toml"
N_SIGMA = 3.0          # Clipping of the science-image statistics, as in the difference stage
HDU_INDEX = 1          # SCI HDU of the converted FITS file
GAIN_DN_PER_SEC_COMMENT = "[e- per DN/s] effective gain x EXPTIME"
ALL_DQ_BITS = 0xFFFFFFFF   # Every bit of the uint32 L2 DQ array: exclude a pixel with any flag


def parse_dq_bits(text):
    """Parse a DQ bit selection: ``all``, an integer, pixel-flag names, or a comma-separated mix.

    Parameters
    ----------
    text : str
        ``all`` (every bit), an integer in decimal or ``0x`` hex, or
        ``roman_datamodels.dqflags.pixel`` names (case-insensitive), comma
        separated; the result is the OR of every item.

    Returns
    -------
    bits : int
        The DQ bits, 0 to ``ALL_DQ_BITS``.

    Raises
    ------
    ValueError
        If an item is neither an integer nor a pixel-flag name, or the
        result does not fit the 32-bit DQ array.
    """
    bits = 0
    for item in (part.strip() for part in str(text).split(",")):
        if not item:
            continue
        if item.lower() == "all":
            bits |= ALL_DQ_BITS
            continue
        try:
            bits |= int(item, 0)
            continue
        except ValueError:
            pass
        from roman_datamodels.dqflags import pixel
        try:
            bits |= int(pixel[item.upper()].value)
        except KeyError:
            raise ValueError(f"{item!r} is neither an integer nor a roman_datamodels pixel-flag name") from None
    if not 0 <= bits <= ALL_DQ_BITS:
        raise ValueError(f"DQ bits {bits} do not fit the 32-bit DQ array")
    return bits


def dq_selection_label(dq_bits):
    """Describe a DQ selection for printed output and plot labels.

    Parameters
    ----------
    dq_bits : int
        DQ bits that exclude a pixel.

    Returns
    -------
    label : str
        ``dq = 0`` for ``ALL_DQ_BITS``, ``all pixels`` for 0, otherwise
        ``dq & <bits> = 0``.
    """
    if dq_bits == ALL_DQ_BITS:
        return "dq = 0"
    if dq_bits == 0:
        return "all pixels"
    return f"dq & {dq_bits} = 0"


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
        Science array [DN/s].
    err : numpy.ndarray
        Total uncertainty array [DN/s].
    var_poisson : numpy.ndarray
        Poisson variance array [(DN/s)^2].
    dq : numpy.ndarray
        Data-quality array; pixels with any of ``dq_bits`` set are not used.
    exptime : float
        Exposure time [s].
    var_rnoise : numpy.ndarray or None, optional
        Read-noise variance array [(DN/s)^2]; if None it is taken as
        err**2 - var_poisson (- var_flat).
    var_flat : numpy.ndarray or None, optional
        Flat-field variance array [(DN/s)^2], subtracted when var_rnoise is None.
    dq_bits : int, optional
        DQ bits that exclude a pixel; the default, ``ALL_DQ_BITS``, keeps dq == 0.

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

    good = dq_keep(dq, dq_bits) & np.isfinite(data) & np.isfinite(err) & np.isfinite(var_poisson)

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


def effective_gain_and_readout_noise(asdf_file, allow_flux_complete=False, dq_bits=ALL_DQ_BITS):
    """Compute the effective gain and readout noise of a Roman L2 ASDF file from its own arrays.

    Parameters
    ----------
    asdf_file : str
        Path of the L2 ``_cal.asdf`` file, with data in DN/s.
    allow_flux_complete : bool, optional
        Passed to ``check_flux_step``.
    dq_bits : int, optional
        DQ bits that exclude a pixel, passed to
        ``effective_gain_and_readout_noise_from_arrays``.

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
            var_flat=None if var_flat is None else np.asarray(var_flat), dq_bits=dq_bits)
    finally:
        dm.close()

    result.update({"flux_status": flux_status, "exptime": exptime, "data": data, "err": err, "dq": dq})
    return result


def pipeline_parameters(body):
    """Return the conversion and statistics parameters the intake and difference stages read.

    Parameters
    ----------
    body : dict
        Resolved settings body (``rapidpipe.foundation.layers.resolve``).

    Returns
    -------
    conversion : dict
        Keyword arguments of ``rapidpipe.science.intake.asdf_to_fits``
        other than the software name, version and creation time.
    saturation_level : float
        ``[difference.sci_image] saturation_level`` [DN].
    seed : int or None
        ``[difference.statistics] clip_correction_seed``, None when negative.
    rederive_wcs : bool
        ``[intake] rederive_wcs``, reported but not applied.
    """
    intake = body["intake"]
    difference = body["difference"]
    conversion = {"sip_degree": int(intake["sip_degree"]),
                  "sip_max_pix_error": float(intake["sip_max_pix_error"]),
                  "nominal_zptmag": intake["nominal_zptmag"],
                  "dq_mask_bits": int(intake["dq_mask_bits"]),
                  "jump_grow": int(intake["jump_grow"])}
    if intake["gw_ghost"]:
        conversion["gw_ghost"] = list(intake["gw_ghost"])
    seed = int(difference["statistics"]["clip_correction_seed"])
    return (conversion, float(difference["sci_image"]["saturation_level"]),
            seed if seed >= 0 else None, bool(intake["rederive_wcs"]))


def add_gain_keywords(fits_file, gain, readout_noise, extnames=("PRIMARY", "SCI"),
                      gain_comment="[e-/DN] effective gain from L2 var_poisson"):
    """Write the effective gain and readout noise as GAIN and RDNOISE into headers of a FITS file.

    Parameters
    ----------
    fits_file : str
        FITS file, updated in place; each updated HDU's checksum is recomputed.
    gain : float
        Gain in the units of the image: [electrons/DN] for a DN image, the
        effective gain times EXPTIME [electrons per DN/s] for a DN/s image.
    readout_noise : float
        Effective readout noise [electrons].
    extnames : sequence of str, optional
        HDUs to update, by EXTNAME (PRIMARY for HDU 0).
    gain_comment : str, optional
        Comment of the GAIN card, stating its units.

    Returns
    -------
    None
    """
    with fits.open(fits_file, mode="update") as hdul:
        for extname in extnames:
            hdu = hdul[0] if extname == "PRIMARY" else hdul[extname]
            hdu.header["GAIN"] = (float(gain), gain_comment)
            hdu.header["RDNOISE"] = (float(readout_noise), "[e-] effective readout noise from L2 err")
            hdu.add_checksum()


def datascale(values):
    """Compute the robust scale 0.5 * (p84 - p16) of an array, the 1-sigma width for Gaussian data.

    Parameters
    ----------
    values : numpy.ndarray
        Values, all finite.

    Returns
    -------
    scale : float
        Half the difference between the 84th and 16th percentiles.
    """
    p16, p84 = np.percentile(values, [16, 84])
    return float(0.5 * (p84 - p16))


def plot_comparison(model_unc, err, data, dq, title, png_images, png_differences, dq_bits=ALL_DQ_BITS):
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
        ASDF data-quality array; statistics leave out pixels with any of ``dq_bits`` set.
    title : str
        Figure title.
    png_images : str
        Output PNG of the two images and their difference image.
    png_differences : str
        Output PNG of the difference histogram and difference vs signal.
    dq_bits : int, optional
        DQ bits that exclude a pixel; the default, ``ALL_DQ_BITS``, keeps dq == 0.

    Returns
    -------
    stats : dict
        Median, 16th/84th percentiles and datascale = 0.5 * (p84 - p16) of
        model - err [DN/s], and median and 16th/84th percentiles of
        model / err, over the pixels the DQ selection keeps with finite values.
    """
    import matplotlib.pyplot as plt

    diff = model_unc - err
    good = dq_keep(dq, dq_bits) & np.isfinite(diff) & (err > 0)
    ratio = model_unc[good] / err[good]

    stats = {"diff_median": float(np.median(diff[good])),
             "diff_p16": float(np.percentile(diff[good], 16)),
             "diff_p84": float(np.percentile(diff[good], 84)),
             "diff_datascale": datascale(diff[good]),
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
    ax.axvspan(stats["diff_p16"], stats["diff_p84"], color="#d9d9d9", zorder=0,
               label=f"datascale = 0.5 (p84 - p16) = {stats['diff_datascale']:.2e} DN/s")
    ax.hist(diff[good], bins=400, range=(lo, hi), color="#3a6ea5", histtype="stepfilled", alpha=0.85)
    ax.axvline(0.0, color="#888888", lw=1)
    ax.axvline(stats["diff_median"], color="#222222", lw=1.5, ls="--",
               label=f"median = {stats['diff_median']:.2e} DN/s")
    ax.set_yscale("log")
    ax.set_xlabel("Model - ERR [DN/s]")
    ax.set_ylabel(f"Pixels ({dq_selection_label(dq_bits)})")
    bottom, top = ax.get_ylim()
    ax.set_ylim(bottom, top * 30)   # headroom on the log scale, so the legend clears the peak
    ax.legend(loc="upper right", fontsize=9, framealpha=1.0, edgecolor="#cccccc")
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
    parser.add_argument("--settings", default=str(SHIPPED_SETTINGS),
                        help="base settings body (default: the shipped foundation-thin.toml)")
    parser.add_argument("--overlay", default=None, help="dataset overlay, e.g. datasets/flight.toml")
    parser.add_argument("--set", dest="sets", action="append", default=[], metavar="TABLE.key=value",
                        help="settings override, as rapidpipe run create --set; repeatable")
    parser.add_argument("--outdir", default=None,
                        help="output directory (default: the ASDF file's directory)")
    parser.add_argument("--show", action="store_true", help="also show the figures on screen")
    parser.add_argument("--dq-bits-to-exclude", default="all", metavar="all|INT|FLAG[,FLAG...]",
                        help="DQ bits that leave a pixel out of the gain, readout noise and comparison: "
                             "'all' (default, keep dq == 0), an integer, or pixel-flag names")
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

    try:
        dq_bits = parse_dq_bits(args.dq_bits_to_exclude)
    except ValueError as e:
        sys.exit(f"*** Error: --dq-bits-to-exclude: {e}")
    dq_label = dq_selection_label(dq_bits)
    print(f"DQ bits to exclude = {dq_bits} (0x{dq_bits:08x}); statistics use {dq_label}")

    # 1. Effective gain and readout noise.
    try:
        eff = effective_gain_and_readout_noise(asdf_file, args.allow_flux_complete, dq_bits)
    except ValueError as e:
        sys.exit(f"*** Error: {asdf_file}: {e}")
    print(f"meta.cal_step.flux = {eff['flux_status']}")
    print(f"EXPTIME = {eff['exptime']} s")
    print(f"Effective gain = {eff['gain']:.4f} electrons/DN "
          f"(per-pixel 16-84%: {eff['gain_p16']:.4f}-{eff['gain_p84']:.4f}, {eff['gain_npix']} pixels)")
    print(f"Effective readout noise = {eff['readout_noise']:.4f} electrons "
          f"(from {eff['var_rnoise_source']}, {eff['rnoise_npix']} pixels)")

    # 2. ASDF -> FITS with main's intake conversion.
    from rapidpipe.foundation.layers import resolve
    from rapidpipe.science.difference import reformat, statistics
    from rapidpipe.science.intake import ConversionError, asdf_to_fits

    overlay = None if args.overlay is None else Path(os.path.expanduser(args.overlay))
    body, record = resolve(Path(os.path.expanduser(args.settings)), overlay, args.sets)
    conversion, saturation_level, seed, rederive_wcs = pipeline_parameters(body)
    print("Settings layers: " + ", ".join(layer.get("name", "--set") for layer in record["layers"]))
    print(f"Conversion settings: { {k: v for k, v in conversion.items() if k != 'nominal_zptmag'} }")
    print(f"Saturation level = {saturation_level} DN, clip_correction_seed = {seed}")
    if rederive_wcs:
        print("[intake] rederive_wcs is set but not applied: the file's own gWCS is used")

    logging.basicConfig(level=logging.INFO, format="%(name)s: %(message)s")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            result = asdf_to_fits(asdf_file, fits_file, swname="compare_model_uncertainty_with_asdf_err.py",
                                  swvers="1.0",
                                  created=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                                  **conversion)
    except ConversionError as e:
        sys.exit(f"*** Error: rapidpipe.science.intake.asdf_to_fits could not convert {asdf_file}: {e}")
    print(f"Wrote {fits_file} with {len(result['hdus'])} HDUs; DQ-masked pixels = {result['dq_masked']}")
    add_gain_keywords(fits_file, eff["gain"], eff["readout_noise"])
    print(f"Added GAIN = {eff['gain']:.4f} e-/DN and RDNOISE = {eff['readout_noise']:.4f} e- "
          f"to the PRIMARY and SCI headers of {fits_file}")

    # 3. Clipped mean and the simple-model uncertainty image, as the difference stage does.
    stats_sci = statistics.fits_data_statistics_with_clipping(fits_file, N_SIGMA, HDU_INDEX,
                                                              saturation_level, seed=seed)
    clipped_mean = float(stats_sci["clippedavg"])
    print(f"Clipped mean of SCI = {clipped_mean} DN")

    reformat.reformat_simdata_fits_file_and_compute_uncertainty_image_via_simple_model(
        fits_file, eff["gain"], eff["readout_noise"], clipped_mean, reformatted_file, unc_file)
    gain_dn_per_sec = eff["gain"] * eff["exptime"]
    for path in (reformatted_file, unc_file):
        add_gain_keywords(path, gain_dn_per_sec, eff["readout_noise"], extnames=("PRIMARY",),
                          gain_comment=GAIN_DN_PER_SEC_COMMENT)
    print(f"Wrote {reformatted_file}")
    print(f"Wrote {unc_file}")
    print(f"Set GAIN = {gain_dn_per_sec:.4f} e- per DN/s (effective gain x EXPTIME) and "
          f"RDNOISE = {eff['readout_noise']:.4f} e- in both")

    # 4. Compare with the ASDF ERR array, dropping the padded row and column.
    ny, nx = eff["err"].shape
    model_unc = fits.getdata(unc_file).astype(np.float64)[:ny, :nx]

    title = (f"{stem}: g_eff = {eff['gain']:.3f} e-/DN, "
             f"RN_eff = {eff['readout_noise']:.2f} e-, EXPTIME = {eff['exptime']:.2f} s")
    stats = plot_comparison(model_unc, eff["err"], eff["data"], eff["dq"], title,
                            png_images, png_differences, dq_bits)

    print(f"Model - ERR [DN/s], {dq_label} ({stats['npix']} pixels): median {stats['diff_median']:.4e}, "
          f"16-84% {stats['diff_p16']:.4e} to {stats['diff_p84']:.4e}")
    print(f"Model - ERR datascale = 0.5 * (p84 - p16) = {stats['diff_datascale']:.4e} DN/s")
    print(f"Model / ERR, {dq_label}: median {stats['ratio_median']:.4f}, "
          f"16-84% {stats['ratio_p16']:.4f} to {stats['ratio_p84']:.4f}")
    print(f"Wrote {png_images}")
    print(f"Wrote {png_differences}")

    if args.show:
        import matplotlib.pyplot as plt
        plt.show()


if __name__ == "__main__":
    main()
