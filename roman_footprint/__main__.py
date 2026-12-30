"""Build a space-time coverage map from an exposure table.

    python -m roman_footprint coverage EXPOSURES.parquet OUT.fits [--types ...] [--order N] [--time-depth N]

Prints one JSON line saying what the map holds.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from . import coverage


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m roman_footprint", description=__doc__.splitlines()[0])
    verbs = parser.add_subparsers(dest="verb", required=True)
    c = verbs.add_parser("coverage", help="a space-time coverage map (ST-MOC, FITS) of the exposures in a table")
    c.add_argument("table", help="Parquet table of MAST's Roman search rows, one for each exposure and detector")
    c.add_argument("out", help="the FITS file to write")
    c.add_argument("--types", nargs="+", default=list(coverage.SKY_TYPES), help="exposure types to include (default: %(default)s)")
    c.add_argument("--order", type=int, default=12, help="HEALPix order of the map's cells (default %(default)s, 51.5 arcsec)")
    c.add_argument("--time-depth", type=int, default=38, help="time depth of the map (default %(default)s, 8.4 s)")
    a = parser.parse_args(argv)

    starts, ends, regions = coverage.from_exposure_table(a.table, a.types)
    if not regions:
        print(f"no exposure of {' '.join(a.types)} in {a.table}", file=sys.stderr)
        return 65
    made = coverage.space_time_coverage(starts, ends, regions, order=a.order, time_depth=a.time_depth)
    made.save(a.out, format="fits", overwrite=True)
    print(json.dumps({"out": a.out, "exposures": len(regions), "detectors": int(sum(len(r) for r in regions)),
                      "types": a.types, "order": a.order, "time_depth": a.time_depth,
                      "first": starts.min().utc.isot, "last": ends.max().utc.isot, "bytes": os.path.getsize(a.out)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
