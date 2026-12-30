"""Where and when Roman observed, as a space-time coverage map (an IVOA ST-MOC, MOC 2.0).

A map answers one question for any position and time: was this point inside a detector while an exposure
was open? :func:`space_time_coverage` builds one from exposures' times and detector corners, and
:func:`from_exposure_table` reads those from a table of MAST's Roman search rows, one row for each exposure
and detector, such as the catalogue duty's ``exposures.parquet``. mocpy, astropy and pyarrow are imported
when a map is built, so the rest of the package needs none of them.

A map's cells are HEALPix cells of ``order`` (order 12 is 51.5 arcsec across, order 13 half that) and a
cell is covered when a detector's polygon touches it, so a map never misses observed sky and overstates
each detector by up to a cell at its edges. Times are held to ``time_depth``: depth 38 is 8.4 s. mocpy
writes them in TCB, as the standard asks, from whatever scale the times given are in.
"""

from __future__ import annotations

from typing import Any, Iterable, Sequence

import numpy as np

from .geometry import parse_s_region

#: The exposure types that image the sky. Darks, flats and wavefront-sensing frames have polygons too,
#: since the telescope was pointing somewhere, and are not sky coverage.
SKY_TYPES = ("WFI_IMAGE", "WFI_SPECTRAL")
#: The columns :func:`from_exposure_table` reads.
COLUMNS = ("fileSetName", "exposure_type", "exposure_start_time", "exposure_end_time", "s_region")


def space_time_coverage(starts: Any, ends: Any, regions: Sequence[np.ndarray], order: int = 12, time_depth: int = 38) -> Any:
    """The coverage of exposures as a ``mocpy.STMOC``.

    ``starts`` and ``ends`` are ``astropy.time.Time`` arrays, one entry an exposure. ``regions`` holds for
    each exposure its detectors' corners, an array of shape (detectors, corners, 2) in ICRS degrees
    (:func:`roman_footprint.detector_corners` gives one, as does a stack of :func:`parse_s_region`).
    """
    import astropy.units as u
    from astropy.coordinates import SkyCoord
    from mocpy import MOC, STMOC

    if not (len(starts) == len(ends) == len(regions)):
        raise ValueError("starts, ends and regions must hold one entry for each exposure")
    polygons = [SkyCoord(p[:, 0] * u.deg, p[:, 1] * u.deg) for region in regions for p in np.asarray(region)]
    detectors = MOC.from_polygons(polygons, max_depth=order)
    exposures, at = [], 0
    for region in regions:
        n = len(region)
        exposures.append(detectors[at].union(*detectors[at + 1:at + n]) if n > 1 else detectors[at])
        at += n
    return STMOC.from_spatial_coverages(starts, ends, exposures, time_depth=time_depth)


def from_exposure_table(path: str, types: Iterable[str] = SKY_TYPES) -> tuple[Any, Any, list[np.ndarray]]:
    """The ``starts``, ``ends`` and ``regions`` of the exposures in a Parquet table of MAST's Roman search
    rows (:data:`COLUMNS`), for :func:`space_time_coverage`.

    An exposure is the rows that share a file set name up to its detector (``r…_0001`` of
    ``r…_0001_wfi07_f158``); it runs from its earliest start to its latest end and holds the polygon of each
    of its rows. Only rows of ``types`` are read, and where the table marks versions (``current``), only the
    current one of each.
    """
    import pyarrow.compute as pc
    import pyarrow.parquet as pq
    from astropy.time import Time

    names = pq.read_schema(path).names
    table = pq.read_table(path, columns=[*COLUMNS, *(["current"] if "current" in names else [])])
    keep = pc.is_in(table["exposure_type"], value_set=_array(list(types)))
    if "current" in names:
        keep = pc.and_(keep, table["current"])
    table = table.filter(keep)
    exposure = np.array([name.split("_wfi")[0] for name in table["fileSetName"].to_pylist()])
    start = [_iso(t) for t in table["exposure_start_time"].to_pylist()]
    end = [_iso(t) for t in table["exposure_end_time"].to_pylist()]
    polygon = table["s_region"].to_pylist()
    by = np.argsort(exposure, kind="stable")
    _, first = np.unique(exposure[by], return_index=True)
    groups = np.split(by, first[1:]) if len(by) else []
    starts = Time([min(start[i] for i in g) for g in groups], scale="utc")
    ends = Time([max(end[i] for i in g) for g in groups], scale="utc")
    return starts, ends, [np.stack([parse_s_region(polygon[i]) for i in g]) for g in groups]


def _array(values: list) -> Any:
    import pyarrow as pa

    return pa.array(values)


def _iso(value: Any) -> str:
    """A time as the table holds it, a timestamp or MAST's text with seven decimals, as ISO text astropy reads."""
    return value.isoformat() if hasattr(value, "isoformat") else str(value)[:26]
