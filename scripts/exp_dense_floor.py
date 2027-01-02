#!/usr/bin/env python
"""The floor of image differencing on a dense field: one frame against one other frame.

An experiment (branch exp/dense-diff), not part of the pipeline. It makes the inputs that
scripts/exp_lmc_sfft.py solves, and scores any difference against the noise its two images carry.

  pair    two L2 files (or a stored science image and an L2 file) as one difference's inputs
  direct  the difference with no kernel: science minus a scaled reference, for frames at one pointing
  score   per star and per pixel, the difference over the noise expected of it

The noise of a difference is the science frame's variance plus the reference's carried through the
matching kernel, read from SFFT's own solution; for the image SFFT convolved the variance is
convolved with the kernel squared.
"""

import argparse
import json
from pathlib import Path

import numpy as np
from astropy.io import fits
from scipy.ndimage import distance_transform_edt, maximum_filter, minimum_filter, uniform_filter
from scipy.signal import fftconvolve

SCIENCE = "bkg_subbed_science_image.fits"
REFERENCE = "awaicgen_output_mosaic_image_resampled_gainmatched.fits.gz"
COVERAGE = "awaicgen_output_mosaic_cov_map_resampled.fits.gz"
SCIENCE_VAR = "science_var.fits"
REFERENCE_VAR = "reference_var.fits"
# The flight recipe's mask, as run 19's science image records it (DQMASK).
DQ_MASK_BITS = 1108417543


def read_l2(path, dq_mask_bits):
    """Rate image [DN/s] with its masked pixels NaN, and its variance."""
    import asdf
    with asdf.open(path) as f:
        roman = f["roman"]
        data = np.array(roman["data"], dtype=np.float64)
        var = np.array(roman["err"], dtype=np.float64) ** 2
        bad = (np.array(roman["dq"]).astype(np.uint32) & np.uint32(dq_mask_bits)) != 0
    data[bad | ~np.isfinite(data)] = np.nan
    return data, var


def read(path):
    return fits.getdata(path, 0).astype(np.float64)


def roll(image, ix, iy):
    """The image moved by whole pixels, what was at (x, y) now at (x + ix, y + iy), NaN where nothing arrives."""
    out = np.full_like(image, np.nan)
    ny, nx = image.shape
    out[max(0, iy):ny + min(0, iy), max(0, ix):nx + min(0, ix)] = \
        image[max(0, -iy):ny + min(0, -iy), max(0, -ix):nx + min(0, -ix)]
    return out


def pair(args):
    """Write the harness's input directory: the science frame, the other frame as its reference."""
    args.out.mkdir(parents=True, exist_ok=True)
    reference, reference_var = read_l2(args.reference, args.dq_mask_bits)
    if args.roll != [0, 0]:
        reference, reference_var = roll(reference, *args.roll), roll(reference_var, *args.roll)
    science, science_var = read_l2(args.science, args.dq_mask_bits)
    header = fits.Header()
    if args.science_image:
        # A stored science image, with its own sky removed, on the L2 frame's pixels plus a row and column.
        stored = read(args.science_image)
        header = fits.getheader(args.science_image, 0)
        ny, nx = science.shape
        sky = np.nanmedian(science - stored[:ny, :nx])
        science = stored[:ny, :nx]
        reference = reference - sky
    else:
        science = science - np.nanpercentile(science, 5)
        reference = reference - np.nanpercentile(reference, 5)
    header["FLOORSCI"] = Path(args.science).name[:60]
    header["FLOORREF"] = Path(args.reference).name[:60]
    fits.writeto(args.out / SCIENCE, science.astype(np.float32), header, overwrite=True)
    fits.writeto(args.out / REFERENCE, reference.astype(np.float32), header, overwrite=True)
    fits.writeto(args.out / COVERAGE, np.ones(science.shape, np.float32), overwrite=True)
    fits.writeto(args.out / SCIENCE_VAR, science_var.astype(np.float32), overwrite=True)
    fits.writeto(args.out / REFERENCE_VAR, reference_var.astype(np.float32), overwrite=True)
    print(json.dumps({"out": str(args.out), "shape": science.shape,
                      "science_nan": float(np.mean(~np.isfinite(science))),
                      "reference_nan": float(np.mean(~np.isfinite(reference)))}))


def direct(args):
    """Science minus a scaled reference plus a constant, the two fitted on the unmasked pixels."""
    science, reference = read(args.inputs / SCIENCE), read(args.inputs / REFERENCE)
    good = np.isfinite(science) & np.isfinite(reference)
    # Fitted on the brighter pixels, clipped once, so the scale is the stars' and not the sky's.
    use = good & (reference > np.nanpercentile(reference, 90))
    scale, offset = np.polyfit(reference[use], science[use], 1)
    residual = science - scale * reference - offset
    keep = use & (np.abs(residual) < 5 * 1.4826 * np.median(np.abs(residual[use])))
    scale, offset = np.polyfit(reference[keep], science[keep], 1)
    fits.writeto(args.out, (science - scale * reference - offset).astype(np.float32),
                 fits.getheader(args.inputs / SCIENCE, 0), overwrite=True)
    with open(str(args.out) + ".json", "w") as f:
        json.dump({"scale": float(scale), "offset": float(offset)}, f)
    print(json.dumps({"out": str(args.out), "scale": float(scale), "offset": float(offset)}))


def matching_kernel(solution, shape):
    """SFFT's kernel at the image centre, as an array to convolve a (y, x) image with."""
    from sfft.utils.SFFTSolutionReader import Realize_MatchingKernel
    centre = np.array([[shape[1] / 2.0 + 0.5, shape[0] / 2.0 + 0.5]])
    return np.asarray(Realize_MatchingKernel(centre).FromFITS(FITS_Solution=str(solution))[0], dtype=np.float64)


def orient(kernel, convolved, model, window):
    """The transpose or flip of the kernel that best turns the convolved image into SFFT's model of it."""
    best = None
    source = np.nan_to_num(convolved[window])
    target = model[window]
    ok = np.isfinite(target)
    for name, k in (("k", kernel), ("kT", kernel.T), ("k_flip", kernel[::-1, ::-1]), ("kT_flip", kernel.T[::-1, ::-1])):
        trial = fftconvolve(source, k, mode="same")
        inner = np.zeros_like(ok)
        inner[32:-32, 32:-32] = True
        use = ok & inner
        misfit = float(np.median(np.abs(trial[use] - target[use] - np.median(trial[use] - target[use]))))
        if best is None or misfit < best[0]:
            best = (misfit, name, k)
    return best


def noise_variance(args, science, reference, difference):
    """Variance expected of the difference, and what was learned of the kernel."""
    science_var, reference_var = read(args.inputs / SCIENCE_VAR), read(args.inputs / REFERENCE_VAR)
    # A pixel with no usable variance is left out of the score, and carries nothing through the kernel.
    for var in (science_var, reference_var):
        var[~np.isfinite(var) | (var <= 0)] = np.nan
    if getattr(args, "no_reference_variance", False):
        # For a reference whose own noise is not known: the score then counts the science frame's alone.
        reference_var = np.zeros_like(reference_var)
    ny, nx = science_var.shape
    science, reference, difference = science[:ny, :nx], reference[:ny, :nx], difference[:ny, :nx]
    if args.kind == "direct":
        with open(str(args.difference) + ".json") as f:
            scale = json.load(f)["scale"]
        return science_var + scale ** 2 * reference_var, {"scale": scale}
    kernel = matching_kernel(args.solution, science.shape)
    half = 600
    cy, cx = ny // 2, nx // 2
    window = np.s_[cy - half:cy + half, cx - half:cx + half]
    if args.kind == "REF":
        convolved, model, plain_var, conv_var = reference, science - difference, science_var, reference_var
    else:
        # With the science frame convolved the difference is (science * kernel) - reference.
        convolved, model, plain_var, conv_var = science, difference + reference, reference_var, science_var
    misfit, name, kernel = orient(kernel, convolved, model, window)
    yy, xx = np.mgrid[:kernel.shape[0], :kernel.shape[1]]
    total = kernel.sum()
    facts = {"kernel_sum": float(total), "kernel_sum_of_squares": float((kernel ** 2).sum()),
             "kernel_orientation": name, "kernel_model_misfit": misfit,
             # convolution moves light by the kernel's centroid offset from its centre
             "kernel_shift_x": float((kernel * xx).sum() / total - kernel.shape[1] // 2),
             "kernel_shift_y": float((kernel * yy).sum() / total - kernel.shape[0] // 2)}
    carried = fftconvolve(np.nan_to_num(conv_var), kernel ** 2, mode="same")
    return plain_var + np.where(np.isfinite(conv_var), np.clip(carried, 0, None), np.nan), facts


def find_stars(science, mask, low, high, box=3):
    """Local maxima of the science frame with a peak between low and high and a clear box round them."""
    peak = (science == maximum_filter(np.nan_to_num(science, nan=-np.inf), 2 * box + 1)) & (science >= low) & (science < high)
    clear = uniform_filter(mask.astype(np.float32), 2 * box + 1) < 1e-6
    peak &= clear
    peak[:box + 1], peak[-box - 1:], peak[:, :box + 1], peak[:, -box - 1:] = False, False, False, False
    return np.nonzero(peak)


def box_sums(image, iy, ix, half):
    d = np.arange(-half, half + 1)
    rows = (iy[:, None, None] + d[None, :, None])
    cols = (ix[:, None, None] + d[None, None, :])
    return image[rows, cols].reshape(len(iy), -1)


def star_rows(difference, science, variance, iy, ix):
    """Per star: residual sums over the core (3 by 3) and a box holding the PSF (9 by 9), and chi in the core."""
    core_d, core_s, core_v = (box_sums(a, iy, ix, 1) for a in (difference, science, variance))
    wide_d, wide_s, wide_v = (box_sums(a, iy, ix, 4) for a in (difference, science, variance))
    return {
        "core_abs": np.abs(core_d).sum(1) / core_s.sum(1),
        "core_net": core_d.sum(1) / core_s.sum(1),
        "core_chi": np.sqrt((core_d ** 2 / core_v).mean(1)),
        "core_noise": np.sqrt(core_v).sum(1) * np.sqrt(2 / np.pi) / core_s.sum(1),
        "wide_abs": np.abs(wide_d).sum(1) / wide_s.sum(1),
        "wide_net": wide_d.sum(1) / wide_s.sum(1),
        "wide_chi": np.sqrt((wide_d ** 2 / wide_v).mean(1)),
        "wide_noise": np.sqrt(wide_v).sum(1) * np.sqrt(2 / np.pi) / wide_s.sum(1),
    }


def score(args):
    science, reference = read(args.inputs / SCIENCE), read(args.inputs / REFERENCE)
    difference = read(args.difference)
    variance, facts = noise_variance(args, science, reference, difference)
    ny, nx = variance.shape
    science, reference, difference = science[:ny, :nx], reference[:ny, :nx], difference[:ny, :nx]
    mask = (~np.isfinite(science) | ~np.isfinite(reference) | ~np.isfinite(difference) | (science == 0) | (reference == 0)
            | ~np.isfinite(variance))
    if args.hole_margin:
        # A hole in the convolved image spoils the difference as far as the kernel reaches.
        mask = distance_transform_edt(~mask) <= args.hole_margin
    x0, y0, size = args.area
    window = np.s_[y0:y0 + size, x0:x0 + size]
    science, difference, variance, mask = science[window], difference[window], variance[window], mask[window]
    z = np.where(mask, np.nan, difference / np.sqrt(variance))
    good = ~mask
    zs = z[good]
    centre = np.median(zs)
    row = {"label": args.label, "kind": args.kind, "hole_margin": args.hole_margin,
           "reference_variance_counted": not args.no_reference_variance, "difference": str(args.difference), "area": args.area,
           "dx": args.offset[0], "dy": args.offset[1], **facts,
           "good_pixels": int(good.sum()),
           "z_scatter": float(1.4826 * np.median(np.abs(zs - centre))), "z_rms": float(np.sqrt(np.mean((zs - centre) ** 2))),
           "z_beyond_5": float(np.mean(np.abs(zs - centre) > 5))}
    high, low = np.where(good, z, -np.inf), np.where(good, z, np.inf)
    row["peaks_positive_5sigma"] = int((good & (high == maximum_filter(high, 3)) & (high > 5)).sum())
    row["peaks_negative_5sigma"] = int((good & (low == minimum_filter(low, 3)) & (low < -5)).sum())
    edges = args.peaks
    row["bins"] = []
    for low_edge, high_edge in zip(edges[:-1], edges[1:]):
        iy, ix = find_stars(science, mask, low_edge, high_edge, box=4)
        if len(iy) == 0:
            continue
        r = star_rows(difference, science, variance, iy, ix)
        row["bins"].append({"peak_low": low_edge, "peak_high": high_edge, "stars": int(len(iy)),
                            **{k: float(np.median(v)) for k, v in r.items()},
                            "core_abs_p90": float(np.percentile(r["core_abs"], 90)),
                            "core_chi_p90": float(np.percentile(r["core_chi"], 90))})
    print(json.dumps(row))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    verbs = parser.add_subparsers(dest="verb", required=True)
    p = verbs.add_parser("pair")
    p.add_argument("--science", type=Path, required=True, help="L2 file of the science frame")
    p.add_argument("--reference", type=Path, required=True, help="L2 file of the frame used as reference")
    p.add_argument("--science-image", type=Path, help="a stored science image to use in place of the L2 data")
    p.add_argument("--dq-mask-bits", type=int, default=DQ_MASK_BITS)
    p.add_argument("--roll", type=int, nargs=2, default=[0, 0], metavar=("IX", "IY"),
                   help="move the reference by whole pixels first, no interpolation")
    p.add_argument("--out", type=Path, required=True)
    p.set_defaults(run=pair)
    p = verbs.add_parser("direct")
    p.add_argument("--inputs", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.set_defaults(run=direct)
    p = verbs.add_parser("score")
    p.add_argument("--inputs", type=Path, required=True)
    p.add_argument("--kind", choices=["REF", "SCI", "direct"], required=True, help="the image the difference convolved")
    p.add_argument("--solution", type=Path, help="SFFT's solution file of this difference")
    p.add_argument("--area", type=int, nargs=3, metavar=("X0", "Y0", "SIZE"), required=True)
    p.add_argument("--peaks", type=float, nargs="+", default=[30, 100, 300, 1000, 3000],
                   help="edges of the star bins, by the science frame's peak pixel [DN/s]")
    p.add_argument("--offset", type=float, nargs=2, default=[np.nan, np.nan], help="the pair's pointing offset, for the row")
    p.add_argument("--hole-margin", type=float, default=3.0, help="pixels round a hole left out of the score")
    p.add_argument("--no-reference-variance", action="store_true",
                   help="count the science frame's noise alone (for a reference with no variance of its own)")
    p.add_argument("--label", default="")
    p.add_argument("difference", type=Path)
    p.set_defaults(run=score)
    args = parser.parse_args()
    args.run(args)


if __name__ == "__main__":
    main()
