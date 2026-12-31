"""Draw the synthetic sources of the fields a set of L2 files covers: a caller of ``rapidpipe.science.injection.catalogue``.

``--files`` lists the L2 files, one a line, ``s3://`` or local, as ``<file set>/<date>.asdf`` (the kept copies'
layout) or ``<file set>_cal.asdf``. Each file's WCS and start time are read from its ASDF tree alone. The frames
are drawn on in the order listed, each on the sky no frame before it closed, against its own source catalogue:
``--source-catalogs`` with ``{stem}`` the frame's file set, a table with the columns of the SOC's
``_cat.parquet``, read only for a frame with sky to draw on. ``--fields`` draws those fields alone, as a draw of
all of them does.

Prints, for each frame and field with sky to draw on, the share of the field that is and the sources drawn, then
the counts by kind and placement.

    python scripts/injection_catalogue.py --files FILES.txt --source-catalogs 'DIR/{stem}_cat.parquet' \\
        --version 2 --out catalogue.parquet [--fields 869811 866078]
"""

from __future__ import annotations

import argparse
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from rapidpipe.science.injection import catalogue
from rapidpipe.science.injection.frame import frame_of, tree_bytes

def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--files", type=Path, required=True, help="the L2 files, one a line, in the order to draw on them")
    p.add_argument("--source-catalogs", required=True, help="a frame's source catalogue, a path with {stem}")
    p.add_argument("--version", required=True, help="the catalogue version")
    p.add_argument("--out", type=Path, required=True, help="the catalogue, Parquet")
    p.add_argument("--fields", type=int, nargs="+", help="these fields alone")
    a = p.parse_args(argv)

    import boto3
    import pandas as pd

    numbers = catalogue.load_version(a.version)
    margin = numbers["positions"]["margin"]
    urls = a.files.read_text().split()
    client = boto3.client("s3") if any(u.startswith("s3://") for u in urls) else None
    with ThreadPoolExecutor(16) as pool:
        frames = [frame_of(u, t) for u, t in zip(urls, pool.map(lambda u: tree_bytes(u, client), urls))]
    earlier: list[list] = []
    rows: list[dict] = []
    for frame in frames:
        shares = {f: catalogue.coverage(f, frame, margin, earlier) for f in catalogue.fields_of(frame, margin)
                  if not a.fields or f in a.fields}
        shares = {f: share for f, share in shares.items() if share > 0}
        sources = pd.read_parquet(a.source_catalogs.format(stem=frame["stem"])) if shares else None
        for field, share in shares.items():
            drawn = catalogue.draw_field(field, frame, earlier, sources, numbers)
            print(f"{frame['stem']} field {field}: {len(drawn)} sources on {share:.3f} of it")
            rows += drawn
        earlier.append(catalogue.outline(frame))
    catalogue.write_catalogue(rows, a.version, a.out)
    print(f"version {a.version}: {len(rows)} sources in {len({r['field'] for r in rows})} fields")
    if rows:
        d = pd.DataFrame(rows)
        print(pd.crosstab(d["kind"], d["placement"], margins=True).to_string())
    return 0


if __name__ == "__main__":
    sys.exit(main())
