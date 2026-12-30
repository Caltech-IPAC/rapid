"""The in-memory matcher: each source joins the objects near it, or founds one in its own field.

Outputs go to Parquet, so the objects one exposure founds are not in the
database for the next to match; the match runs in memory instead (rapid_docs
``system/measurements.md``, association), exposure by exposure in ascending
MJD (:func:`~rapidpipe.science.crossmatch.catalog.expid_order`): a source
matches **every** object within ``match_radius``, not the nearest, so a
source may join several objects; a source that matches none founds a new
object whose id is ``radec_index`` of its position
(:func:`~rapidpipe.science.crossmatch.catalog.new_object_id`) in the
source's own field, and two such sources at one packed position share
that one object. Objects founded by an exposure are visible to the next
exposure, not to the rest of their own.

The field rule (rapid_docs decision-association-by-source-field): a source
is matched against the objects of its own field and its neighbouring fields
and founds in its own field, whichever image detected it. If a source
outside its image's own field could only join an object already there, a
field no image is centred on would found nothing: on the injected footprint
(r00342, F146, SCA 8, 162 epochs) that rule alerted 0.40 of the injected
sources of AB 21 to 24 while 0.96 were detected. The catalog handed in holds the objects of
every field the sources fall in and those fields' neighbours; a radius far
below a field's width means an object within it of a source is in the
source's field or a neighbour, so matching against the whole catalog is
matching against those.

"Within the radius" is q3c's ``q3c_join`` test, a strict inequality on
the haversine of the separation,
``sin²(Δdec/2) + cos dec1 cos dec2 sin²(Δra/2) < sin²(r/2)``, evaluated in
the same order so a pair on the boundary falls the same side. Candidates
come from a grid of unit vectors whose cell is the radius's chord, so the
27 cells about a source hold every object it can match.

It runs inside the difference job, one epoch against the objects as the job
read them (:func:`associate_epoch`); the publisher reconciles founders that
two jobs in flight at once both made (``rapidpipe.foundation.catalog``).
Agreement with a q3c SQL matcher on one field is
``tests/db/test_associate_parity.py``.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field as dataclass_field
from typing import Iterable

from rapidpipe.products.spatial import ra_offset, within
from rapidpipe.science.crossmatch.catalog import expid_order, new_object_id

__all__ = ["Association", "Catalog", "EpochAssociation", "Source", "associate", "associate_epoch", "within"]


@dataclass(frozen=True)
class Source:
    """One accepted source: its identity ``(source_job, sid)`` and what matching reads."""

    source_job: int
    sid: int
    expid: int
    mjdobs: float
    field: int
    ra: float
    dec: float


def _unit(ra: float, dec: float) -> tuple[float, float, float]:
    r, d = math.radians(ra), math.radians(dec)
    return math.cos(d) * math.cos(r), math.cos(d) * math.sin(r), math.sin(d)


@dataclass
class Catalog:
    """The field's objects by id with their founding positions, indexed for radius queries."""

    radius: float
    positions: dict[int, tuple[float, float]] = dataclass_field(default_factory=dict)
    _cells: dict[tuple[int, int, int], list[int]] = dataclass_field(
        default_factory=lambda: defaultdict(list))

    def __post_init__(self) -> None:
        self._cell = 2 * math.sin(math.radians(self.radius) / 2)
        given, self.positions = self.positions, {}
        for aid, (ra, dec) in given.items():
            self.add(aid, ra, dec)

    def _key(self, ra: float, dec: float) -> tuple[int, int, int]:
        return tuple(math.floor(c / self._cell) for c in _unit(ra, dec))

    def add(self, aid: int, ra: float, dec: float) -> None:
        if aid in self.positions:
            return
        self.positions[aid] = (ra, dec)
        self._cells[self._key(ra, dec)].append(aid)

    def matches(self, ra: float, dec: float) -> list[int]:
        """Every object within the radius of ``(ra, dec)``, in ascending id."""
        i, j, k = self._key(ra, dec)
        found = []
        for di in (-1, 0, 1):
            for dj in (-1, 0, 1):
                for dk in (-1, 0, 1):
                    for aid in self._cells.get((i + di, j + dj, k + dk), ()):
                        ra0, dec0 = self.positions[aid]
                        if within(ra, dec, ra0, dec0, self.radius):
                            found.append(aid)
        return sorted(found)


@dataclass
class Association:
    """What one epoch's matching added: new objects and this epoch's memberships."""

    new_objects: dict[int, tuple[float, float, int]]  # aid -> (ra0, dec0, field)
    memberships: list[tuple[int, int, int]]  # (aid, source_job, sid)
    exposures: int
    founders: dict[int, tuple[int, int]] = dataclass_field(default_factory=dict)  # aid -> (source_job, sid)


def associate(catalog: Catalog, sources: Iterable[Source]) -> Association:
    """Match ``sources`` exposure by exposure against ``catalog``, founding the unmatched in their fields.

    Sources are taken in ``(source_job, sid)`` order within an exposure,
    so which of two coincident founders gives the object its position is
    reproducible.
    """
    by_expid: dict[int, list[Source]] = defaultdict(list)
    pairs = []
    for source in sorted(sources, key=lambda s: (s.source_job, s.sid)):
        by_expid[source.expid].append(source)
        pairs.append((source.expid, source.mjdobs))
    new_objects: dict[int, tuple[float, float, int]] = {}
    founders: dict[int, tuple[int, int]] = {}
    memberships: list[tuple[int, int, int]] = []
    order = expid_order(pairs)
    for expid in order:
        founded: dict[int, tuple[float, float, int]] = {}
        for source in by_expid[expid]:
            aids = catalog.matches(source.ra, source.dec)
            if not aids:
                aid = new_object_id(source.ra, source.dec)
                if aid not in founded:
                    founded[aid] = (source.ra, source.dec, source.field)
                    founders[aid] = (source.source_job, source.sid)
                aids = [aid]
            memberships.extend((aid, source.source_job, source.sid) for aid in aids)
        for aid, (ra, dec, _) in founded.items():
            catalog.add(aid, ra, dec)
        new_objects.update(founded)
    return Association(new_objects=new_objects, memberships=memberships, exposures=len(order),
                       founders=founders)


@dataclass
class EpochAssociation:
    """One difference job's association: the objects it founded and its memberships.

    ``founded`` rows are ``aid, field, ra0, dec0``; ``memberships`` rows are
    ``object_job, aid, source_job, sid, dra, ddec, flux``: the object (its
    founding job and id), the source, and the source's offsets from the
    object's founding position (RA wrapped, degrees) and its ``fluxfit``,
    the membership's share of the object's sufficient sums
    (:mod:`rapidpipe.science.statistics.sums`).
    """

    founded: list[dict]
    memberships: list[dict]
    counts: dict
    founders: dict[int, int] = dataclass_field(default_factory=dict)  # aid -> its founding source's sid


def associate_epoch(objects: dict[int, tuple[int, float, float]], sources: Iterable[dict], *,
                    job: int, radius: float, flux: str = "fluxfit") -> EpochAssociation:
    """Match one epoch's accepted ``sources`` against ``objects`` as read; found in each source's field.

    ``objects`` maps ``aid`` to ``(founding job, ra0, dec0)``: the objects
    of the dataset, of every run, in every field the sources fall in and
    those fields' neighbours, when the job read them. ``sources`` are dicts
    with ``sid, expid, mjdobs, field, ra, dec, fluxfit``, the job's own (its id ``job``
    is their source set); a founded object's job is ``job`` and its field
    the founding source's. ``flux`` names the column a membership's flux is
    taken from (``fluxap`` for the xsources).
    """
    sources = list(sources)
    catalog = Catalog(radius, {aid: (ra0, dec0) for aid, (_, ra0, dec0) in objects.items()})
    result = associate(catalog, [Source(job, s["sid"], s["expid"], s["mjdobs"], s["field"], s["ra"],
                                        s["dec"]) for s in sources])
    origin = {aid: (owner, ra0, dec0) for aid, (owner, ra0, dec0) in objects.items()}
    origin.update({aid: (job, ra, dec) for aid, (ra, dec, _) in result.new_objects.items()})
    by_sid = {s["sid"]: s for s in sources}
    memberships = []
    for aid, source_job, sid in sorted(result.memberships):
        owner, ra0, dec0 = origin[aid]
        source = by_sid[sid]
        memberships.append({"object_job": owner, "aid": aid, "source_job": source_job, "sid": sid,
                            "dra": ra_offset(source["ra"], ra0), "ddec": source["dec"] - dec0,
                            "flux": float(source[flux])})
    founded = [{"aid": aid, "field": field, "ra0": ra, "dec0": dec}
               for aid, (ra, dec, field) in sorted(result.new_objects.items())]
    return EpochAssociation(founded=founded, memberships=memberships, counts={
        "sources": len(sources), "objects_read": len(objects), "founded": len(founded),
        "memberships": len(memberships)},
        founders={aid: sid for aid, (_, sid) in result.founders.items()})
