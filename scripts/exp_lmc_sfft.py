#!/usr/bin/env python
"""SFFT alone on one difference's stored inputs, and the one ruler that scores every result.

An experiment (branch exp/lmc-sfft), not part of the pipeline. Three verbs:

  area   the square holding the most reference-catalog stars, on a coarse grid of corners
  solve  run modules/sfft/sfft_rapid_crowded.py on the inputs, whole or in tiles
  score  core residual and strong peaks of a difference image on the area

The input directory holds a difference job's files by the names the job stored them under.
"""

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
from astropy.io import fits
from astropy.wcs import WCS

SCIENCE = "bkg_subbed_science_image.fits"
REFERENCE = "awaicgen_output_mosaic_image_resampled_gainmatched.fits.gz"
COVERAGE = "awaicgen_output_mosaic_cov_map_resampled.fits.gz"
CATALOG = "refimage_psfcat.parquet"
MODULE = Path(__file__).resolve().parents[1] / "modules" / "sfft" / "sfft_rapid_crowded.py"
# What the scored run gave the module (its [difference.sfft] settings), beside the ladder's arguments.
MASKING = ["--bsmaskvalue", "20000.0", "--bsmaskradius", "30.0"]
ZERO_MARGIN = 2.0
COVERAGE_THRESHOLD = 0.5
# Sky kept round a tile or a cut-out, so the transform's wrap-around stays out of the pixels that are used.
PAD = 16
GRID = 128


def read(path):
    return fits.getdata(path, 0).astype(np.float64)


def fit_mask(science, reference):
    """The pixels the module leaves out of the fit: NaN or 0 in either image, and those within the margin."""
    from scipy.ndimage import distance_transform_edt
    holes = ~np.isfinite(science) | ~np.isfinite(reference) | (science == 0) | (reference == 0)
    return distance_transform_edt(~holes) <= ZERO_MARGIN if holes.any() else holes


def stars_on_grid(indir):
    """x, y (0-based science pixels) and finder flux of the reference's PSF catalog."""
    import pyarrow.parquet as pq
    t = pq.read_table(indir / CATALOG, columns=["ra", "dec", "flux"]).to_pandas()
    x, y = WCS(fits.getheader(indir / SCIENCE, 0)).all_world2pix(t["ra"].values, t["dec"].values, 0)
    return x, y, t["flux"].values


def choose_area(x, y, shape, size):
    """x0, y0 and star count of the densest square, corners on multiples of GRID."""
    ny, nx = shape
    best = max((int(((x >= x0) & (x < x0 + size) & (y >= y0) & (y < y0 + size)).sum()), -y0, -x0)
               for y0 in range(0, ny - size + 1, GRID) for x0 in range(0, nx - size + 1, GRID))
    return -best[2], -best[1], best[0]


def solve_box(science, reference, header, box, workdir, args):
    """The module's difference of one box (x0, y0, x1, y1), solved with PAD pixels round it."""
    x0, y0, x1, y1 = box
    ny, nx = science.shape
    px0, py0, px1, py1 = max(0, x0 - PAD), max(0, y0 - PAD), min(nx, x1 + PAD), min(ny, y1 + PAD)
    workdir.mkdir(parents=True, exist_ok=True)
    for name, image in (("sci.fits", science), ("ref.fits", reference)):
        fits.writeto(workdir / name, np.nan_to_num(image[py0:py1, px0:px1], nan=0.0).astype(np.float32),
                     header, overwrite=True)
    subprocess.run([sys.executable, str(MODULE), "./sci.fits", "./ref.fits", *MASKING,
                    "--zeromargin", str(args.zero_margin),
                    "--forceconv", args.convolve, "--gkerhw", str(args.half_width),
                    "--bgpolyorder", str(args.background_order)], cwd=workdir, check=True)
    return read(workdir / "sfftdiffimage_masked.fits")[y0 - py0:y1 - py0, x0 - px0:x1 - px0]


def solve(args):
    science, reference = read(args.inputs / SCIENCE), read(args.inputs / REFERENCE)
    header = fits.getheader(args.inputs / SCIENCE, 0)
    ny, nx = science.shape
    x0, y0, size_x, size_y = (0, 0, nx, ny) if args.area is None else (args.area[0], args.area[1], 1024, 1024)
    step_x, step_y = (args.tile, args.tile) if args.tile else (size_x, size_y)
    difference = np.full(science.shape, np.nan)
    start = time.time()
    for ty in range(y0, y0 + size_y, step_y):
        for tx in range(x0, x0 + size_x, step_x):
            box = (tx, ty, min(tx + step_x, x0 + size_x), min(ty + step_y, y0 + size_y))
            difference[box[1]:box[3], box[0]:box[2]] = solve_box(
                science, reference, header, box, args.workdir / f"x{tx}y{ty}", args)
    seconds = time.time() - start
    # The stage's own masking of SFFT's image.
    difference[~(read(args.inputs / COVERAGE) >= COVERAGE_THRESHOLD)
               | ~np.isfinite(science) | ~np.isfinite(reference)] = np.nan
    fits.writeto(args.out, difference.astype(np.float32), header, overwrite=True)
    print(json.dumps({"out": str(args.out), "wall_s": round(seconds, 1), "convolve": args.convolve,
                      "half_width": args.half_width, "background_order": args.background_order,
                      "tile": args.tile, "area": args.area}))


def core_residuals(difference, science, mask, x, y):
    """Per star, the difference's absolute sum over the 3 by 3 pixels at it, over the science flux there."""
    ix, iy = np.rint(x).astype(int), np.rint(y).astype(int)
    dy, dx = np.mgrid[-1:2, -1:2]
    rows, cols = iy[:, None] + dy.ravel(), ix[:, None] + dx.ravel()
    clear = ~mask[rows, cols].any(axis=1)
    flux = science[rows, cols].sum(axis=1)
    return np.abs(difference[rows, cols]).sum(axis=1)[clear] / flux[clear]


def strong_peaks(difference, mask, nsigma=5.0):
    """Robust scatter of the unmasked pixels, and the local maxima above and minima below nsigma of it."""
    from scipy.ndimage import maximum_filter, minimum_filter
    good = ~mask & np.isfinite(difference)
    values = difference[good]
    scatter = 1.4826 * np.median(np.abs(values - np.median(values)))
    high, low = np.where(good, difference, -np.inf), np.where(good, difference, np.inf)
    return (float(scatter), int((good & (high == maximum_filter(high, 3)) & (high > nsigma * scatter)).sum()),
            int((good & (low == minimum_filter(low, 3)) & (low < -nsigma * scatter)).sum()))


def score(args):
    science, reference = read(args.inputs / SCIENCE), read(args.inputs / REFERENCE)
    mask = fit_mask(science, reference) | ~(read(args.inputs / COVERAGE) >= COVERAGE_THRESHOLD)
    x0, y0 = args.area
    window = np.s_[y0:y0 + 1024, x0:x0 + 1024]
    x, y, flux = stars_on_grid(args.inputs)
    use = (flux > args.flux) & (x >= x0 + 1) & (x < x0 + 1022) & (y >= y0 + 1) & (y < y0 + 1022)
    x, y = x[use] - x0, y[use] - y0
    science, mask = science[window], mask[window]
    mark = read(args.mark)[window] if args.mark else None
    for path in args.differences:
        difference = read(path)[window]
        cores = core_residuals(difference, science, mask, x, y)
        scatter, positive, negative = strong_peaks(difference, mask)
        row = {"difference": str(path), "stars": len(cores), "core_median": round(float(np.median(cores)), 5),
               "core_p90": round(float(np.percentile(cores, 90)), 5), "scatter": round(scatter, 5),
               "peaks_positive": positive, "peaks_negative": negative,
               "unscorable_pixels": int((~mask & ~np.isfinite(difference)).sum())}
        if mark is not None:
            row["median_abs_diff_over_mark_scatter"] = float(
                np.nanmedian(np.abs(difference - mark)[~mask]) / strong_peaks(mark, mask)[0])
        print(json.dumps(row))


def area(args):
    x, y, _ = stars_on_grid(args.inputs)
    x0, y0, count = choose_area(x, y, fits.getdata(args.inputs / SCIENCE, 0).shape, 1024)
    print(json.dumps({"x0": x0, "y0": y0, "x1": x0 + 1024, "y1": y0 + 1024, "stars": count}))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--inputs", type=Path, required=True)
    verbs = parser.add_subparsers(dest="verb", required=True)
    verbs.add_parser("area").set_defaults(run=area)
    p = verbs.add_parser("solve")
    p.add_argument("--convolve", choices=["REF", "SCI"], default="REF")
    p.add_argument("--half-width", type=int, default=9)
    p.add_argument("--background-order", type=int, default=0)
    p.add_argument("--zero-margin", type=float, default=ZERO_MARGIN,
                   help="pixels round a hole in either image left out of the fit")
    p.add_argument("--tile", type=int, default=0, help="tile side in pixels; 0 is one solve")
    p.add_argument("--area", type=int, nargs=2, metavar=("X0", "Y0"), help="solve this 1,024 px square alone")
    p.add_argument("--workdir", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.set_defaults(run=solve)
    p = verbs.add_parser("score")
    p.add_argument("--area", type=int, nargs=2, metavar=("X0", "Y0"), required=True)
    p.add_argument("--flux", type=float, required=True, help="the faintest star's finder flux, reference catalog")
    p.add_argument("--mark", type=Path, help="also report each difference's agreement with this one")
    p.add_argument("differences", type=Path, nargs="+")
    p.set_defaults(run=score)
    args = parser.parse_args()
    args.run(args)


if __name__ == "__main__":
    main()
