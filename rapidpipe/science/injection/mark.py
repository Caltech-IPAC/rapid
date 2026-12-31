"""The mark of an image made from injected sources: the version of the catalogue that was injected.

In an injected copy of an L2 file it is ``rapid: {injected: <version>}`` at the top of the ASDF tree, beside
the SOC's ``roman`` and outside it. In a FITS image it is the header keyword ``INJECTED``, in every HDU. A file
made from delivered data alone has neither.

The mark is carried from an input to what is made from it. One stage acts on it, once: the intake refuses a file
whose mark is not its dataset's (``datasets.injected``). No stage does anything else differently for a marked input.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

import asdf
from astropy.io import fits

#: The mark's place in an ASDF tree: RAPID's own top-level entry, and the key in it.
ASDF_ENTRY, ASDF_KEY = "rapid", "injected"
#: The mark's FITS header keyword.
KEYWORD = "INJECTED"


def read(paths: Iterable[str | Path]) -> str | None:
    """The catalogue version the files ``paths`` (``.asdf``, else FITS) carry, ``None`` when none is marked.

    Inputs of more than one version give every version, sorted and comma-separated.
    """
    found = {_read_one(Path(path)) for path in paths} - {None}
    return ",".join(sorted(found)) or None


def _read_one(path: Path) -> str | None:
    if path.suffix == ".asdf":
        with asdf.open(path, lazy_load=True, memmap=False) as af:
            version = af.tree.get(ASDF_ENTRY, {}).get(ASDF_KEY)
    else:
        version = fits.getheader(path, 0).get(KEYWORD)
    return None if version is None else str(version)


def write(paths: Iterable[str | Path], version: str | None) -> None:
    """Write ``INJECTED`` in every HDU of each FITS file, in place, its checksums kept true; nothing when
    ``version`` is ``None``."""
    if version is None:
        return
    for path in paths:
        with fits.open(path, mode="update") as hdul:
            for hdu in hdul:
                hdu.header[KEYWORD] = (version, "injected sources: the catalogue's version")
                if "CHECKSUM" in hdu.header:
                    hdu.add_checksum()
