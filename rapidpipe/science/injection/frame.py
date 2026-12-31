"""The frame the synthetic sky is drawn on (``rapidpipe.science.injection.catalogue``), read from one delivered L2
file's ASDF tree alone: its name, start, shape and stored WCS, about 66 KiB of a file of some 200 MiB.

An injected copy's WCS cannot be read so; the delivered file it was made from is the one to draw on.
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

#: The YAML tree's end-of-document marker; the binary blocks follow it.
TREE_END = b"\n...\n"


def stem_of(url: str) -> str:
    """The file set of ``<file set>/<date>.asdf`` (the kept copies' layout) or ``<file set>_cal.asdf``."""
    path = Path(url)
    return path.stem.removesuffix("_cal") if path.stem.endswith("_cal") else path.parent.name


def tree_bytes(url: str, client: Any = None) -> bytes:
    """An ASDF file up to the end of its tree, by ranged requests of ``client`` for an ``s3://`` URL."""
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
    """The frame ``catalogue`` draws on, from the file's ``tree``: its file set, start, shape and stored WCS."""
    import asdf
    from romanisim.models.wcs import GWCS

    with asdf.open(io.BytesIO(tree), lazy_load=True, memmap=False) as af:
        meta = af.tree["roman"]["meta"]
        wcs, mjd = meta["wcs"], float(meta["exposure"]["start_time"].mjd)
        (x0, x1), (y0, y1) = wcs.bounding_box.bounding_box(order="F")
    inverse = GWCS(wcs)
    return {"stem": stem_of(url), "mjd": mjd, "shape": (round(y1 - y0), round(x1 - x0)),
            "to_sky": lambda x, y: wcs(x, y, with_bounding_box=False),
            "to_pixel": lambda ra, dec: inverse.toImage(ra, dec, units="deg")}
