#!/usr/bin/env python
"""A reference finer than the detector's pixels, and its rendering at one frame's own pixel phase.

An experiment (branch exp/dense-diff), not part of the pipeline. Roman's PSF is narrower than two
pixels, so an image on the detector's grid cannot be moved by part of a pixel. Frames dithered by
parts of a pixel sample the same sky between each other's pixels: put on a grid several times
finer they make one image that can be read at any position.

  build   the fine image of an area from many L2 frames, each placed by its own WCS
  render  the fine image read at one frame's pixel centres, as the reference of a difference

The fine image is the sky as the pixels see it (optics and pixel response included), so rendering
is interpolation alone. build spreads each frame's pixels over the fine cells round their
positions, then corrects the image by the frames' residuals against it, a few times (iterative
back-projection). A frame's position can be registered against the fine image, a shift in x and y
fitted to its residuals, for a set whose WCS is not good to a hundredth of a pixel. render can also
fit a small kernel on the fine grid (--match), the one place a change of PSF can be matched.
"""

import argparse
import json
from pathlib import Path

import asdf
import numpy as np
from astropy.io import fits
from scipy.ndimage import map_coordinates

from exp_dense_floor import (COVERAGE, DQ_MASK_BITS, REFERENCE, REFERENCE_VAR, SCIENCE, SCIENCE_VAR, read_l2)

PAD = 8  # detector pixels of the fine image kept round the area


class FitsWcs:
    """A FITS header's WCS behind the two calls used of a gWCS: pixel to sky, and sky to pixel."""

    def __init__(self, path):
        from astropy.wcs import WCS
        self.wcs = WCS(fits.Header.fromtextfile(str(path)))

    def __call__(self, x, y):
        return self.wcs.all_pix2world(x, y, 0)

    def invert(self, ra, dec):
        return self.wcs.all_world2pix(ra, dec, 0)


def load_wcs(directory, stem, suffix):
    path = directory / (stem + suffix)
    if suffix.endswith(".hdr"):
        return FitsWcs(path)
    with asdf.open(path) as f:
        wcs = f["roman"]["wcs_l2"]
        wcs.bounding_box = None
        return wcs


ORDER = 3  # of the polynomial that stands for the two WCSs over the area


def monomials(u, v):
    return np.stack([u ** i * v ** j for i in range(ORDER + 1) for j in range(ORDER + 1 - i)], axis=-1)


class ToBase:
    """This frame's pixel (x, y) as the base frame's pixel: a polynomial fitted to the two WCSs over the area.

    A frame at another roll or place on the detector sees the area through other distortion, which an
    affine does not follow to a hundredth of a pixel.
    """

    def __init__(self, wcs, base, area):
        x0, y0, size = area
        # Where the area's centre falls on this frame; the fit covers the area's circle about it.
        ra, dec = base(x0 + size / 2, y0 + size / 2)
        self.centre = np.array([float(c) for c in wcs.invert(ra, dec)])
        self.half = size * 0.75 + 32
        g = np.linspace(-1, 1, 13)
        u, v = (a.ravel() for a in np.meshgrid(g, g))
        ra, dec = wcs(self.centre[0] + u * self.half, self.centre[1] + v * self.half)
        bx, by = base.invert(ra, dec)
        design = monomials(u, v)
        self.cx, *_ = np.linalg.lstsq(design, bx, rcond=None)
        self.cy, *_ = np.linalg.lstsq(design, by, rcond=None)
        self.error = float(max(np.abs(design @ self.cx - bx).max(), np.abs(design @ self.cy - by).max()))

    def __call__(self, xs, ys):
        design = monomials((xs - self.centre[0]) / self.half, (ys - self.centre[1]) / self.half)
        return design @ self.cx, design @ self.cy


class Frame:
    """One frame's pixels that fall on the area: values, variances and positions on the base grid."""

    def __init__(self, cal, wcs, base, area, dq_mask_bits, reach=12, exact=False):
        x0, y0, size = area
        data, var = read_l2(cal, dq_mask_bits)
        to_base = ToBase(wcs, base, area)
        self.map_error = to_base.error
        centre = to_base.centre
        half = size // 2 if exact else size // 2 + PAD + reach
        ny, nx = data.shape
        self.xa, self.ya = int(round(centre[0])) - half, int(round(centre[1])) - half
        xa, xb = max(0, self.xa), min(nx, self.xa + 2 * half)
        ya, yb = max(0, self.ya), min(ny, self.ya + 2 * half)
        ys, xs = np.mgrid[ya:yb, xa:xb]
        self.bx, self.by = to_base(xs.astype(np.float64), ys.astype(np.float64))
        self.data, self.var = data[ya:yb, xa:xb], var[ya:yb, xa:xb]
        self.ok = np.isfinite(self.data) & np.isfinite(self.var) & (self.var > 0)
        self.nudge = np.zeros(2)

    def offset(self, area):
        """Where the area's centre pixel of this frame falls on the base grid, less its own pixel."""
        x0, y0, size = area
        i = np.unravel_index(np.argmin((self.bx - (x0 + size / 2)) ** 2 + (self.by - (y0 + size / 2)) ** 2), self.bx.shape)
        return float(self.bx[i] - (max(0, self.xa) + i[1])), float(self.by[i] - (max(0, self.ya) + i[0]))

    def move(self, dx, dy):
        self.bx, self.by = self.bx + dx, self.by + dy
        self.nudge += (dx, dy)


class Fine:
    """The fine grid of an area: cell (m, n) is centred on base pixel (x0 - PAD - 0.5 + (m + 0.5) / s, ...)."""

    def __init__(self, area, oversample):
        self.x0, self.y0, self.size = area
        self.s = oversample
        self.n = (self.size + 2 * PAD) * oversample

    def coordinates(self, bx, by):
        """Fractional fine-grid indices of base positions."""
        return ((by - (self.y0 - PAD - 0.5)) * self.s - 0.5, (bx - (self.x0 - PAD - 0.5)) * self.s - 0.5)

    def cells(self, bx, by, splat):
        """The fine cells each position feeds and their weights: its nearest cell, or the four round it."""
        fy, fx = self.coordinates(bx, by)
        if splat == "nearest":
            corners = [(np.rint(fy).astype(np.int64), np.rint(fx).astype(np.int64), np.ones(fy.shape))]
        else:
            y0, x0 = np.floor(fy).astype(np.int64), np.floor(fx).astype(np.int64)
            wy, wx = fy - y0, fx - x0
            corners = [(y0, x0, (1 - wy) * (1 - wx)), (y0, x0 + 1, (1 - wy) * wx),
                       (y0 + 1, x0, wy * (1 - wx)), (y0 + 1, x0 + 1, wy * wx)]
        for iy, ix, w in corners:
            inside = (iy >= 0) & (iy < self.n) & (ix >= 0) & (ix < self.n)
            yield np.where(inside, iy * self.n + ix, 0), np.where(inside, w, 0.0)

    def read(self, image, bx, by, order=3):
        fy, fx = self.coordinates(bx, by)
        return map_coordinates(image, [fy, fx], order=order, mode="constant", cval=np.nan, prefilter=order > 1)


def stack(fine, frames, splat, min_weight, iterations, gain):
    """The fine image of the frames as they are placed now, its variance and weight, and the fit by iteration."""
    size = fine.n * fine.n
    weight, total, var_total = np.zeros(size), np.zeros(size), np.zeros(size)
    for f in frames:
        for c, w in fine.cells(f.bx[f.ok], f.by[f.ok], splat):
            weight += np.bincount(c, weights=w, minlength=size)
            total += np.bincount(c, weights=w * f.data[f.ok], minlength=size)
            var_total += np.bincount(c, weights=w ** 2 * f.var[f.ok], minlength=size)
    filled = weight > min_weight
    safe = np.where(filled, weight, 1.0)
    shape = (fine.n, fine.n)
    image = np.where(filled, total / safe, np.nan).reshape(shape)
    variance = np.where(filled, var_total / safe ** 2, np.nan).reshape(shape)
    history = []
    for _ in range(iterations):
        # Cells no frame fed, and holes, are read as 0 so the spline stays finite; they stay marked in `filled`.
        solid = np.nan_to_num(image)
        correction, sq, n = np.zeros(size), 0.0, 0
        for f in frames:
            residual = f.data[f.ok] - fine.read(solid, f.bx[f.ok], f.by[f.ok])
            good = np.isfinite(residual)
            for c, w in fine.cells(f.bx[f.ok], f.by[f.ok], splat):
                correction += np.bincount(c[good], weights=(w * residual)[good], minlength=size)
            sq += float(np.sum(residual[good] ** 2 / f.var[f.ok][good]))
            n += int(good.sum())
        history.append(float(np.sqrt(sq / n)))
        image = np.where(filled.reshape(shape), solid + gain * (correction / safe).reshape(shape), np.nan)
    return image, variance, weight.reshape(shape), history


def register(fine, image, frame, clip=5.0):
    """The shift in x and y [detector pixels] that best lays the frame on the fine image, by one linear step."""
    solid = np.nan_to_num(image)
    hole = (~np.isfinite(image)).astype(np.float64)
    gy, gx = np.gradient(solid)
    bx, by = frame.bx[frame.ok], frame.by[frame.ok]
    residual = frame.data[frame.ok] - fine.read(solid, bx, by)
    # Slopes per detector pixel; a position near a hole of the fine image is left out.
    sx, sy = fine.read(gx, bx, by, order=1) * fine.s, fine.read(gy, bx, by, order=1) * fine.s
    w = 1.0 / frame.var[frame.ok]
    use = np.isfinite(residual) & np.isfinite(sx) & np.isfinite(sy) & (fine.read(hole, bx, by, order=1) < 0.01)
    use &= np.abs(residual) * np.sqrt(w) < clip * max(1.0, float(np.nanmedian(np.abs(residual[use]) * np.sqrt(w[use]))) * 1.4826)
    a = np.array([[np.sum(w[use] * sx[use] ** 2), np.sum(w[use] * sx[use] * sy[use])],
                  [np.sum(w[use] * sx[use] * sy[use]), np.sum(w[use] * sy[use] ** 2)]])
    b = np.array([np.sum(w[use] * sx[use] * residual[use]), np.sum(w[use] * sy[use] * residual[use])])
    # residual = data(x) - F(x); moving the frame's positions by d changes the prediction by slope . d
    return np.linalg.solve(a, b)


def match(fine, image, frame, half, clip=5.0):
    """A kernel on the fine grid that turns the fine image, read at the frame's pixels, into the frame.

    The frame is modelled as the sum over kernel taps of the fine image read one fine cell further
    along, plus a constant: convolution done where the image is sampled finely enough for it, then
    sampling. It takes up a change of PSF, of flux scale and of position together. Returns the
    model at the frame's pixels and the kernel (rows y, columns x, in fine cells).
    """
    solid = np.nan_to_num(image)
    taps = [(v, u) for v in range(-half, half + 1) for u in range(-half, half + 1)]
    basis = np.empty((len(taps) + 1,) + frame.data.shape)
    for k, (v, u) in enumerate(taps):
        basis[k] = fine.read(solid, frame.bx - u / fine.s, frame.by - v / fine.s)
    basis[-1] = 1.0
    hole = fine.read((~np.isfinite(image)).astype(np.float64), frame.bx, frame.by, order=1)
    from scipy.ndimage import maximum_filter
    outside = ~np.isfinite(basis).all(axis=0)
    # Pixels whose taps reach off the fine image, or near a hole of it, take no part and get no model.
    use = frame.ok & ~outside & (maximum_filter(np.nan_to_num(hole, nan=1.0), 2 * (half // fine.s + 2) + 1) < 0.01)
    basis = np.nan_to_num(basis)
    w = np.where(use, 1.0 / np.where(frame.var > 0, frame.var, 1.0), 0.0)
    for _ in range(2):
        a = np.einsum("kij,lij->kl", basis * w, basis, optimize=True)
        b = np.einsum("kij,ij->k", basis * w, np.nan_to_num(frame.data))
        coefficients = np.linalg.solve(a, b)
        model = np.tensordot(coefficients, basis, axes=1)
        z = (frame.data - model) * np.sqrt(w)
        w = np.where(np.abs(z) < clip * max(1.0, 1.4826 * float(np.nanmedian(np.abs(z[use])))), w, 0.0)
    model[outside | ~(np.nan_to_num(hole, nan=1.0) < 0.01)] = np.nan
    return model, coefficients[:-1].reshape(2 * half + 1, 2 * half + 1), float(coefficients[-1])


def build(args):
    import pandas as pd
    stems = [line.strip() for line in open(args.stems) if line.strip()]
    base = load_wcs(args.wcs_dir, args.base, args.wcs_suffix)
    fine = Fine(args.area, args.oversample)
    frames = []
    for stem in stems:
        frame = Frame(args.cal_dir / f"{stem}_cal.asdf", load_wcs(args.wcs_dir, stem, args.wcs_suffix),
                      base, args.area, args.dq_mask_bits)
        frame.stem = stem
        frame.wcs_offset = frame.offset(args.area)
        frames.append(frame)
    moves = []
    for _ in range(args.register):
        # Placed by the WCS first; then each frame against the image of them all, and the image made again.
        image, _, _, _ = stack(fine, frames, args.splat, args.min_weight, 1, args.gain)
        steps = [register(fine, image, f) for f in frames]
        # The mean step moves the image, not a frame against the rest: leave it out.
        mean = np.mean(steps, axis=0)
        for f, step in zip(frames, steps):
            f.move(*(step - mean))
        moves.append(float(np.sqrt(np.mean(np.sum((np.array(steps) - mean) ** 2, axis=1)))))
    image, variance, weight, history = stack(fine, frames, args.splat, args.min_weight, args.iterations, args.gain)
    header = fits.Header()
    header["X0"], header["Y0"], header["SIZE"], header["OVERSAMP"], header["PAD"] = *args.area, args.oversample, PAD
    header["BASE"] = args.base
    header["NFRAMES"] = len(frames)
    fits.HDUList([fits.PrimaryHDU(image.astype(np.float32), header), fits.ImageHDU(variance.astype(np.float32), name="VAR"),
                  fits.ImageHDU(weight.astype(np.float32), name="WEIGHT")]).writeto(args.out, overwrite=True)
    pd.DataFrame([{"stem": f.stem, "dx": f.wcs_offset[0], "dy": f.wcs_offset[1], "nudge_x": f.nudge[0], "nudge_y": f.nudge[1],
                   "map_error": f.map_error} for f in frames]).to_parquet(str(args.out).replace(".fits", "-frames.parquet"))
    filled = np.isfinite(image)
    print(json.dumps({"out": str(args.out), "frames": len(frames), "oversample": args.oversample, "splat": args.splat,
                      "iterations": args.iterations, "empty_fraction": float(1 - filled.mean()),
                      "weight_median": float(np.median(weight[filled])), "weight_p5": float(np.percentile(weight[filled], 5)),
                      "registration_rms_step_by_round": moves,
                      "residual_chi_by_iteration": history or [float("nan")]}))


def render(args):
    """The fine image at one frame's pixels, written with that frame as the harness's inputs."""
    with fits.open(args.fine) as h:
        image, variance = h[0].data.astype(np.float64), h["VAR"].data.astype(np.float64)
        area = [h[0].header["X0"], h[0].header["Y0"], h[0].header["SIZE"]]
        fine = Fine(area, h[0].header["OVERSAMP"])
        base_stem = h[0].header["BASE"]
    base = load_wcs(args.wcs_dir, base_stem, args.wcs_suffix)
    size = area[2]
    frame = Frame(args.cal_dir / f"{args.stem}_cal.asdf", load_wcs(args.wcs_dir, args.stem, args.wcs_suffix),
                  base, area, args.dq_mask_bits, exact=True)
    wcs_offset = frame.offset(area)
    frame.move(*args.nudge)
    for _ in range(args.register):
        frame.move(*register(fine, image, frame))
    hole = ~np.isfinite(image)
    facts = {}
    if args.match:
        prediction, kernel, constant = match(fine, image, frame, args.match)
        yy, xx = np.mgrid[-args.match:args.match + 1, -args.match:args.match + 1] / fine.s
        total = kernel.sum()
        cx, cy = float((kernel * xx).sum() / total), float((kernel * yy).sum() / total)
        facts = {"match_half": args.match, "match_sum": float(total), "match_constant": constant,
                 "match_shift_x": cx, "match_shift_y": cy,
                 # second moment about the centroid [detector pixels squared]: above 0 the frame is the wider
                 "match_added_variance": float((kernel * ((xx - cx) ** 2 + (yy - cy) ** 2)).sum() / total / 2),
                 "match_sum_of_squares": float((kernel ** 2).sum() / total ** 2)}
    else:
        prediction = fine.read(np.nan_to_num(image), frame.bx, frame.by)
    # A hole of the fine image spoils what is read within the spline's reach of it.
    prediction[fine.read(hole.astype(np.float64), frame.bx, frame.by, order=1) > 0.01] = np.nan
    predicted_var = fine.read(np.nan_to_num(variance), frame.bx, frame.by, order=1)
    sky = np.nanpercentile(frame.data, 5)
    args.out.mkdir(parents=True, exist_ok=True)
    header = fits.Header()
    header["FLOORSCI"] = args.stem[:60]
    header["FLOORREF"] = Path(args.fine).name[:60]
    header["XA"], header["YA"] = frame.xa, frame.ya
    if frame.data.shape != (size, size):
        raise SystemExit(f"the area falls off the frame's detector: {frame.data.shape}")
    fits.writeto(args.out / SCIENCE, (frame.data - sky).astype(np.float32), header, overwrite=True)
    fits.writeto(args.out / REFERENCE, (prediction - sky).astype(np.float32), header, overwrite=True)
    fits.writeto(args.out / COVERAGE, np.ones(frame.data.shape, np.float32), overwrite=True)
    fits.writeto(args.out / SCIENCE_VAR, frame.var.astype(np.float32), overwrite=True)
    fits.writeto(args.out / REFERENCE_VAR, predicted_var.astype(np.float32), overwrite=True)
    print(json.dumps({"out": str(args.out), "stem": args.stem, "xa": frame.xa, "ya": frame.ya,
                      "dx": wcs_offset[0], "dy": wcs_offset[1], "nudge_x": float(frame.nudge[0]), "nudge_y": float(frame.nudge[1]),
                      "prediction_nan": float(np.mean(~np.isfinite(prediction))), **facts}))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    verbs = parser.add_subparsers(dest="verb", required=True)
    for name, run in (("build", build), ("render", render)):
        p = verbs.add_parser(name)
        p.add_argument("--cal-dir", type=Path, required=True)
        p.add_argument("--wcs-dir", type=Path, required=True)
        p.add_argument("--wcs-suffix", default="_wcs.asdf", help="_wcs.asdf (the L2 sidecar) or .hdr (a FITS header as text)")
        p.add_argument("--dq-mask-bits", type=int, default=DQ_MASK_BITS)
        p.add_argument("--register", type=int, default=0, help="rounds of fitting each frame's shift against the fine image")
        p.add_argument("--out", type=Path, required=True)
        p.set_defaults(run=run)
        if name == "build":
            p.add_argument("--stems", type=Path, required=True, help="file of the stems to build from, one a line")
            p.add_argument("--base", required=True, help="the stem whose pixel grid the fine image is laid on")
            p.add_argument("--area", type=int, nargs=3, metavar=("X0", "Y0", "SIZE"), required=True)
            p.add_argument("--oversample", type=int, default=3)
            p.add_argument("--iterations", type=int, default=3)
            p.add_argument("--gain", type=float, default=1.0, help="fraction of each correction applied")
            p.add_argument("--splat", choices=["nearest", "bilinear"], default="bilinear",
                           help="each pixel feeds its nearest fine cell, or the four round its position")
            p.add_argument("--min-weight", type=float, default=0.25, help="a fine cell fed less than this is a hole")
        else:
            p.add_argument("--fine", type=Path, required=True)
            p.add_argument("--stem", required=True)
            p.add_argument("--nudge", type=float, nargs=2, default=[0.0, 0.0], help="added to the frame's offset [pixels]")
            p.add_argument("--match", type=int, default=0, metavar="HALF",
                           help="fit a kernel of this half-width [fine cells] on the fine grid; 0 reads the image as it is")
    args = parser.parse_args()
    args.run(args)


if __name__ == "__main__":
    main()
