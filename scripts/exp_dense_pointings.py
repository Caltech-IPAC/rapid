#!/usr/bin/env python
"""Where each exposure of a set put one detector, in pixels of the first exposure's grid.

An experiment (branch exp/dense-diff). Reads the `_wcs.asdf` sidecars of one detector in a
directory and writes a table, a row an exposure: start time, visit, roll, and the pixel of the
first exposure at which this exposure's detector centre and a corner fall.
"""

import argparse
import sys
from pathlib import Path

import asdf
import numpy as np
import pandas as pd

CENTRE = (2043.5, 2043.5)
CORNER = (3587.5, 3587.5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--stems", default="*", help="glob of the stems to read; the first is the grid")
    parser.add_argument("--wcs", default="wcs_l2", choices=["wcs_l2", "wcs_l1"],
                        help="wcs_l1 is the commanded pointing, for a set whose fitted WCS is not trusted")
    args = parser.parse_args()
    rows, first = [], None
    for path in sorted(args.directory.glob(args.stems + "_wcs.asdf")):
        with asdf.open(path) as f:
            meta, wcs = f["roman"]["meta"], f["roman"][args.wcs]
            if first is None:
                first = wcs
                first.bounding_box = None  # a dithered centre can fall outside the first's detector
            sky_c, sky_k = wcs(*CENTRE), wcs(*CORNER)
            xc, yc = first.invert(*sky_c)
            xk, yk = first.invert(*sky_k)
            fit = meta.get("wcs_fit_results", {})
            rows.append({
                "stem": path.name.replace("_wcs.asdf", ""),
                "start": str(meta["exposure"]["start_time"].isot),
                "visit_id": meta["observation"]["visit_id"],
                "exposure": int(meta["observation"]["exposure"]),
                "roll_ref": float(meta["wcsinfo"]["roll_ref"]),
                "ra_c": float(sky_c[0]), "dec_c": float(sky_c[1]),
                "dx": float(xc) - CENTRE[0], "dy": float(yc) - CENTRE[1],
                "dx_corner": float(xk) - CORNER[0], "dy_corner": float(yk) - CORNER[1],
                "fit_status": str(fit.get("status", "")), "fit_rmse": float(fit.get("rmse", np.nan)),
                "fit_nmatches": int(fit.get("nmatches", 0)),
            })
    table = pd.DataFrame(rows)
    table.to_parquet(args.out)
    print(len(table), "exposures", file=sys.stderr)


if __name__ == "__main__":
    main()
