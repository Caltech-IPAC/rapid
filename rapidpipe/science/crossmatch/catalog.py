"""Pure helpers for the cross-match: the exposure order and a new object's id.

- :func:`expid_order`: the exposures in ascending ``mjdobs``.
- :func:`new_object_id`: ``radec_index`` of a founding position, as a
  Python ``int``.

No database access: the stage reads the rows and hands them here.
"""

from __future__ import annotations

from typing import Any, Iterable

from rapidpipe.science.spatial import radec_index


def expid_order(pairs: Iterable[tuple[Any, Any]]) -> list[Any]:
    """Exposure ids in ascending ``mjdobs`` order.

    ``pairs`` is one ``(expid, mjdobs)`` per source, or any iterable of
    them; a later pair for the same ``expid`` overwrites an earlier one.
    Exposures with equal ``mjdobs`` keep the order they were first seen in.
    """
    expids_dict: dict[Any, Any] = {}
    for expid, mjdobs in pairs:
        expids_dict[expid] = mjdobs
    sorted_expids_dict = dict(sorted(expids_dict.items(), key=lambda item: item[1]))
    return list(sorted_expids_dict.keys())


def new_object_id(ra: float, dec: float) -> int:
    """The id of an object founded at a position: ``radec_index(ra, dec)``."""
    return int(radec_index(ra, dec))
