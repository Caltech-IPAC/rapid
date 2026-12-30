"""Draw the synthetic sources of the fields a set of L2 files covers: a caller of ``rapidpipe.science.injection.catalogue``.

``--files`` lists the L2 files, one a line, ``s3://`` or local, as ``<file set>/<date>.asdf`` (the kept copies'
layout) or ``<file set>_cal.asdf``. Each file's WCS and start time are read from its ASDF tree alone. Each field
is drawn on its earliest frame, against that frame's source catalogue: ``--source-catalogs`` with ``{stem}`` the
frame's file set, a table with the columns of the SOC's ``_cat.parquet``. ``--fields`` draws those fields alone,
on the same frames as a draw of all of them.

Prints, for each field, the frame it was drawn on, the share of the field that frame covers and the sources
drawn, then the counts by kind and placement.

    python scripts/injection_catalogue.py --files FILES.txt --source-catalogs 'DIR/{stem}_cat.parquet' \\
        --version 1 --out catalogue.parquet [--fields 869811 866078]
"""

from __future__ import annotations

import argparse
import functools
import io
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from rapidpipe.science.injection import catalogue

#: The YAML tree's end-of-document marker; the binary blocks follow it.
TREE_END = b"\n...\n"


def stem_of(url: str) -> str:
    path = Path(url)
    return path.stem.removesuffix("_cal") if path.stem.endswith("_cal") else path.parent.name


def tree_bytes(url: str, client) -> bytes:
    """An ASDF file up to the end of its tree."""
    data, chunk = b"", 1 << 19
    while (end := data.find(TREE_END)) < 0:
        if url.startswith("s3://"):
            bucket, _, key = url.removeprefix("s3://").partition("/")
            part = client.get_object(Bucket=bucket, Key=key,
                                     Range=f"bytes={len(data)}-{len(data) + chunk - 1}")["Body"].read()
        else:
            with open(url, "rb") as f:
                f.seek(len(data))
                part = f.read(chunk)
        if not part:
            raise ValueError(f"{url}: no end of the ASDF tree in {len(data)} bytes")
        data += part
        chunk *= 2
    return data[: end + len(TREE_END)]


def frame_of(url: str, tree: bytes) -> dict:
    """The frame ``catalogue`` draws on: its file set, start, shape and stored WCS."""
    import asdf
    import romanisim.wcs

    with asdf.open(io.BytesIO(tree), lazy_load=True, memmap=False) as af:
        meta = af.tree["roman"]["meta"]
        wcs, mjd = meta["wcs"], float(meta["exposure"]["start_time"].mjd)
        (x0, x1), (y0, y1) = wcs.bounding_box.bounding_box(order="F")
    inverse = romanisim.wcs.GWCS(wcs)
    return {"stem": stem_of(url), "mjd": mjd, "shape": (round(y1 - y0), round(x1 - x0)),
            "to_sky": lambda x, y: wcs(x, y, with_bounding_box=False),
            "to_pixel": lambda ra, dec: inverse.toImage(ra, dec, units="deg")}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--files", type=Path, required=True, help="the L2 files, one a line")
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
    on = defaultdict(list)
    for frame in frames:
        for field in catalogue.fields_of(frame, margin):
            on[field].append(frame)

    sources = functools.lru_cache(maxsize=None)(lambda stem: pd.read_parquet(a.source_catalogs.format(stem=stem)))
    rows: list[dict] = []
    for field in sorted(a.fields or on):
        frame = catalogue.earliest_frame(field, on[field], margin)
        drawn = catalogue.draw_field(field, frame, sources(frame["stem"]), numbers) if frame else []
        share = catalogue.coverage(field, frame, margin) if frame else 0.0
        print(f"field {field}: {len(drawn)} sources on {share:.3f} of it, {frame['stem'] if frame else 'no frame'}")
        rows += drawn
    catalogue.write_catalogue(rows, a.version, a.out)
    print(f"version {a.version}: {len(rows)} sources in {len(a.fields or on)} fields")
    if rows:
        d = pd.DataFrame(rows)
        print(pd.crosstab(d["kind"], d["placement"], margins=True).to_string())
    return 0


if __name__ == "__main__":
    sys.exit(main())
