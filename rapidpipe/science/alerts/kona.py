# ported-from: modules/solarsystem/rapid_kona.py @ 0e7113b7
"""Known Object Name Association (KONA): known solar-system objects predicted on a chip.

`dev`'s ``modules/solarsystem/rapid_kona.py`` (Joseph Masiero, from Manaswi
Kondapally's prototype; Emily Everetts' fixes of 2026-09-29, 0e7113b7)
runs kete over an L2 ASDF file: the MPC orbit catalog propagated by n-body
to the exposure's mid-time, the observatory placed from the file's
``meta.ephemeris`` (barycentric position and velocity, re-centred on the
Sun because kete's fields of view want a heliocentric observer), a cone
field of view, and the objects in it with a predicted V magnitude from the
IAU HG model. The port splits that into the two steps the rebuild runs
(Emily, 2026-11-12):

- :func:`ingest_day`, once a day, anywhere with network: the orbits fetched
  from the MPC (see the note below) and propagated to the day's noon, saved
  as the day file (:data:`DAY_COLUMNS`) with the H and G parameters beside it and a record, under
  ``<catalogs prefix>/ss/<yyyymmdd>/``. The ``ss`` catalog is registered
  once per dataset at the ``ss/`` root (an import job with the ``ss``
  scope); every later day is found by date.
- :class:`SsReader` and :func:`predict`, in the packet job: the newest day
  at or before the trigger's observation, or the oldest day when every day
  is later (an exposure taken before the first ingest), the states moved
  from the day's noon to the mid-time, the cone check on the trigger chip. The observer
  comes from the L2 file's primary header, where the intake writes the
  whole ASDF ``meta`` tree as ``HIERARCH`` cards (:func:`l2_primary_header`
  reads only the header, so a gzipped L2 in S3 costs its first blocks).

Departures from `dev`, on the packet page: the cone is centred on the
difference image's footprint centre (`dev`: ``meta.wcsinfo.ra_ref``, the
SCA's reference point, which the rebuild does not keep) with `dev`'s 0.15
degree radius; the H and G table is read from the day's copy, never
fetched in the packet job; nothing is written back to the ASDF (`dev`
disabled that too). kete is imported on first use, so the alerts package
loads without it.

NOTE (Emily, 2026-12-04): "the MPC orbits" is `dev`'s name, kept here and
in the names below (``mpc``, "MPC orbit catalog"), but the orbits are not
the Minor Planet Center's. :func:`ingest_day` calls
``kete.horizons.fetch_known_orbit_data()``, as `dev`'s ``rapid_kona.py``
does, which queries JPL's Small-Body Database (SBDB): JPL's own orbit fits
for the objects the MPC designates, close to the MPC's for well-observed
asteroids but a different catalog. kete's ``mpc.fetch_known_orbit_data``
would fetch the MPC's own; switching is a science decision, not made here.

kete is IPAC's 1.x line (Caltech-IPAC/kete, the line `dev` runs), 1.1.5 in
the pipeline image with its SPICE kernels under ``KETE_CACHE_DIR``
(rapid_docs ``decision-kete-1x``, Emily, 2026-12-03). kete 3.3.0, pinned
before it, downloaded any missing kernel from JPL whenever it was imported
and hid a failed download, so every Batch packet job queried JPL; 1.x
downloads only from ``kernel_reload()``, which nothing here calls, and
raises when a kernel is missing. The port still runs on either line:
:func:`_table_to_states` is the one call that moved (``mpc.table_to_states``
became ``conversion.table_to_states`` in 2.0.0), and the day file is RAPID's
own (:data:`DAY_COLUMNS`), converted to whatever layout the installed kete
reads (:func:`states_to_day_table`, :func:`day_table_to_states`), so a kete
upgrade reads every earlier day, including those kete 3.3.0 wrote.
"""

from __future__ import annotations

import gzip
import json
import logging
import math
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from importlib import metadata
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
from astropy.io import fits
from astropy.time import Time

from rapidpipe.science.catalogs.store import Store

#: IAU HG model default slope parameter, used when the orbit table has no G (`dev`).
DEFAULT_G_PARAM = 0.15

#: `dev`'s cone radius about the chip, degrees: one SCA is ~0.125 degrees across.
CONE_RADIUS_DEG = 0.15

#: The Julian dates kete's core planetary kernels (de440s) cover, 1849-12-26 to 2150-01-22. An
#: orbit whose epoch falls outside (a few hundred ancient comets in the MPC table, `dev`'s name
#: for JPL's SBDB table, see the module's note; "-146 P1"
#: and the like) cannot be propagated ("SPK files are missing information ... at JD ...",
#: observed on kete 3.3.0 at JD 2390520.5) and is left out of a day's states, counted in
#: its record.
KERNEL_JD_RANGE = (2396758.5, 2506352.5)

#: A day's files under ``ss/<yyyymmdd>/``: the propagated states (the day file, :data:`DAY_COLUMNS`),
#: the H and G parameters by designation, and the record.
STATES_NAME = "states.parquet"
HG_NAME = "hg.parquet"
SS_INFO = "ss.json"
SS_RELEASE = "rolling"      # the ``catalogs`` row's version: one registration, every day under it

#: The day file's columns, RAPID's own (rapid_docs ``decision-kete-1x``): the designation, the
#: epoch (JD, TDB), the position (AU) and velocity (AU per day) about ``center`` (a NAIF id),
#: always equatorial, and ``frame``, written "Equatorial" so the file says so. kete's own states
#: parquet differs between its lines (1.x has an integer ``frame`` and reads ``center`` as int64;
#: 3.x has no ``frame`` and reads ``center`` as int32), so neither is stored.
DAY_COLUMNS = ("desig", "jd", "x", "y", "z", "vx", "vy", "vz", "frame", "center")
DAY_FORMAT = "rapid-ss-states-1"   # the record's ``format``; days kete 3.3.0 wrote have none
EQUATORIAL = "Equatorial"
#: kete 1.x's integer frames (kete_core ``frames/definitions.rs``); 2.x and 3.x write no ``frame``.
KETE_FRAME_NAMES = {1: "Equatorial", 2: "Ecliptic"}
#: kete's J2000 obliquity, radians (kete_core ``frames/definitions.rs``, ``OBLIQUITY``): a vector
#: goes from ecliptic to equatorial by a rotation of this angle about x.
OBLIQUITY_J2000 = 0.40909280422232897

#: The ``HIERARCH`` cards the intake writes from the ASDF ``meta`` tree, as this module reads them.
MID_TIME_CARD = "meta exposure mid_time"
#: Flight L2 files carry no mid_time; the mid-point is then the mean of these two.
START_TIME_CARD = "meta exposure start_time"
END_TIME_CARD = "meta exposure end_time"
EPHEMERIS_CARDS = {"time": "meta ephemeris time", "frame": "meta ephemeris ephemeris_reference_frame",
                   "x": "meta ephemeris spatial_x", "y": "meta ephemeris spatial_y",
                   "z": "meta ephemeris spatial_z", "vx": "meta ephemeris velocity_x",
                   "vy": "meta ephemeris velocity_y", "vz": "meta ephemeris velocity_z"}

_DAY = re.compile(r"^\d{8}$")

logger = logging.getLogger(__name__)


def _kete():
    """kete, imported on first use, with its kernels on disk and its log records routed.

    Raises ``ValueError`` when the kernels are missing (:func:`require_kernels`): kete 1.x
    downloads none here, and without them it fails in ways that do not name the cause.
    """
    import kete
    _route_kete_logging()
    require_kernels()
    return kete


def kernels_dir() -> Path:
    """Where kete reads its kernels: ``KETE_CACHE_DIR``, else ``~/.kete`` (kete_core ``cache.rs``)."""
    return Path(os.environ.get("KETE_CACHE_DIR") or Path.home() / ".kete")


def require_kernels() -> None:
    """Raise ``ValueError`` unless kete's planetary kernel, de440s, is on disk.

    Without it kete 1.x cannot place the observer ("does not have an SPK record") and its
    ``propagate_n_body`` returns NaN without raising. The pipeline image carries the kernels
    under ``KETE_CACHE_DIR`` (rapid_docs ``decision-kete-1x``); nothing here downloads them.
    """
    de440 = kernels_dir() / "kernels" / "core" / "de440s.bsp"
    if not de440.is_file():
        raise ValueError(f"no SPICE kernels at {de440}: KETE_CACHE_DIR must name the kernels the "
                         "pipeline image carries; the solar-system match never downloads them")


class _DownloadIsAWarning(logging.Filter):
    """kete logs a download at INFO; here every kernel is on disk, so a download is a fault to see."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno < logging.WARNING and "download" in record.getMessage().lower():
            record.levelno, record.levelname = logging.WARNING, "WARNING"
        return True


def _route_kete_logging() -> None:
    """kete's log records through ``rapidpipe.log``'s handlers, its downloads as warnings.

    kete's ``set_logging()`` runs at import and gives the ``kete`` logger a stream handler of
    its own, whose lines bypass the pipeline's log format; it is removed so the records
    propagate. A filter on a logger sees only that logger's records, so it goes on ``kete``
    and on ``kete.cache``, which logs the downloads.
    """
    logging.getLogger("kete").handlers.clear()
    logging.getLogger("kete").propagate = True
    for name in ("kete", "kete.cache"):
        log = logging.getLogger(name)
        if not any(isinstance(f, _DownloadIsAWarning) for f in log.filters):
            log.addFilter(_DownloadIsAWarning())


def _table_to_states(k, orbits):
    """kete's orbit table to states: ``conversion.table_to_states`` (2.x, 3.x) or ``mpc.table_to_states`` (1.x)."""
    conversion = getattr(k, "conversion", None)
    if conversion is not None and hasattr(conversion, "table_to_states"):
        return conversion.table_to_states(orbits)
    return k.mpc.table_to_states(orbits)


# ---------------------------------------------------------------------------
# The day file: RAPID's states table, and kete's on either line
# ---------------------------------------------------------------------------

def normalize_day_table(table: pa.Table) -> pa.Table:
    """A states table in the day file's layout (:data:`DAY_COLUMNS`), from the day file or kete's.

    ``frame`` is a name (the day file), kete 1.x's integer (1 equatorial, 2 ecliptic) or absent
    (kete 2.x and 3.x, which write equatorial); ecliptic rows are rotated to equatorial with
    kete's obliquity, so every position and velocity comes back equatorial. ``ValueError``
    names a missing column or a frame the day file does not convert.
    """
    missing = [c for c in DAY_COLUMNS if c != "frame" and c not in table.column_names]
    if missing:
        raise ValueError(f"a states table without {', '.join(missing)}")
    n = table.num_rows
    if "frame" not in table.column_names:
        frames = np.full(n, EQUATORIAL, dtype=object)
    elif pa.types.is_integer(table.column("frame").type):
        codes = table.column("frame").to_numpy()
        unknown = sorted(set(codes.tolist()) - set(KETE_FRAME_NAMES))
        if unknown:
            raise ValueError(f"states in kete frames {unknown}, which the day file does not convert")
        frames = np.array([KETE_FRAME_NAMES[int(c)] for c in codes], dtype=object)
    else:
        frames = np.array(table.column("frame").to_pylist(), dtype=object)
    unknown = sorted(set(frames.tolist()) - {EQUATORIAL, "Ecliptic"})
    if unknown:
        raise ValueError(f"states in frames {unknown}, which the day file does not convert")
    cols = {c: table.column(c).to_numpy().astype(np.float64) for c in DAY_COLUMNS[1:8]}
    ecliptic = frames == "Ecliptic"
    if ecliptic.any():
        cos, sin = math.cos(OBLIQUITY_J2000), math.sin(OBLIQUITY_J2000)
        for y, z in (("y", "z"), ("vy", "vz")):
            ya, za = cols[y][ecliptic], cols[z][ecliptic]
            cols[y][ecliptic], cols[z][ecliptic] = cos * ya - sin * za, sin * ya + cos * za
    return pa.table({"desig": table.column("desig").cast(pa.string()),
                     **{c: pa.array(v, pa.float64()) for c, v in cols.items()},
                     "frame": pa.array([EQUATORIAL] * n, pa.string()),
                     "center": table.column("center").cast(pa.int64())})


def states_to_day_table(k, states: list) -> pa.Table:
    """kete states as the day file's table, through kete's own parquet writer (:func:`normalize_day_table`)."""
    if not states:
        return normalize_day_table(pa.table({c: pa.array([], pa.string() if c == "desig" else
                                                         pa.int64() if c == "center" else pa.float64())
                                             for c in DAY_COLUMNS if c != "frame"}))
    with tempfile.TemporaryDirectory(prefix="kona-") as tmp:
        path = Path(tmp) / "kete-states.parquet"
        k.SimultaneousStates(states).save_parquet(str(path))
        return normalize_day_table(pq.read_table(path))


#: The installed kete's states parquet schema, learned once per kete module (:func:`_kete_schema`).
_KETE_SCHEMAS: dict[int, pa.Schema] = {}


def _kete_schema(k) -> pa.Schema:
    """The columns and types the installed kete writes and reads, learned by writing one state."""
    if id(k) not in _KETE_SCHEMAS:
        frame = k.Frames.Equatorial
        probe = k.State("probe", k.Time.from_mjd(61000.0), k.Vector([1.0, 0.0, 0.0], frame=frame),
                        k.Vector([0.0, 0.01, 0.0], frame=frame), center_id=10)
        with tempfile.TemporaryDirectory(prefix="kona-") as tmp:
            path = Path(tmp) / "probe.parquet"
            k.SimultaneousStates([probe]).save_parquet(str(path))
            _KETE_SCHEMAS[id(k)] = pq.read_schema(path).remove_metadata()
    return _KETE_SCHEMAS[id(k)]


def day_table_to_states(k, table: pa.Table) -> list:
    """The day file's table (or either kete line's) as the installed kete's states.

    The table is normalized to equatorial (:func:`normalize_day_table`), cast to the installed
    kete's own columns and types (:func:`_kete_schema`; a 1.x ``frame`` is written 1,
    equatorial), and read by kete's parquet reader, the fast path for a day's 1.5 million rows.
    """
    day = normalize_day_table(table)
    columns = {}
    for field in _kete_schema(k):
        if field.name == "frame":
            columns["frame"] = pa.array(np.ones(day.num_rows, dtype=np.int64)).cast(field.type)
        elif field.name in day.column_names:
            columns[field.name] = day.column(field.name).cast(field.type)
        else:
            raise ValueError(f"the installed kete's states parquet has a column {field.name!r} the day file lacks")
    with tempfile.TemporaryDirectory(prefix="kona-") as tmp:
        path = Path(tmp) / "kete-states.parquet"
        pq.write_table(pa.table(columns), path)
        return k.SimultaneousStates.load_parquet(str(path)).states


# ---------------------------------------------------------------------------
# The observer: the L2 file's ephemeris
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Ephemeris:
    """The observatory's state as the L2 file carries it, and the exposure mid-time.

    ``position`` in km and ``velocity`` in km/s at ``time`` (MJD, UTC) in
    ``frame`` (``Ecliptic`` or anything else, read as equatorial, as
    `dev`); ``mid_time`` the exposure mid-point as an ISO string.
    """

    mid_time: str
    time: float
    frame: str
    position: tuple[float, float, float]
    velocity: tuple[float, float, float]


def ephemeris_from_header(header: fits.Header) -> Ephemeris:
    """The :class:`Ephemeris` of an L2 primary header; ``ValueError`` names a missing card.

    The mid-time is the header's ``mid_time`` (the simulations write it),
    else the mean of ``start_time`` and ``end_time`` (flight files carry
    only those two).
    """
    flight = MID_TIME_CARD not in header and START_TIME_CARD in header and END_TIME_CARD in header
    missing = [c for c in (*(() if flight else (MID_TIME_CARD,)), *EPHEMERIS_CARDS.values()) if c not in header]
    if missing:
        raise ValueError(f"the L2 header has no {', '.join(missing)}: no observatory ephemeris")
    if flight:
        start, end = (Time(str(header[c]).rstrip("Z"), format="isot", scale="utc") for c in (START_TIME_CARD, END_TIME_CARD))
        mid_time = (start + (end - start) / 2).isot
    else:
        mid_time = str(header[MID_TIME_CARD])
    get = {k: header[c] for k, c in EPHEMERIS_CARDS.items()}
    return Ephemeris(mid_time=mid_time, time=float(get["time"]), frame=str(get["frame"]),
                     position=(float(get["x"]), float(get["y"]), float(get["z"])),
                     velocity=(float(get["vx"]), float(get["vy"]), float(get["vz"])))


def _open_url(url: str):
    """A binary stream over a ``file://`` or ``s3://`` URL, read from its start."""
    parsed = urlparse(url)
    if parsed.scheme == "file":
        return open(unquote(parsed.path), "rb")
    if parsed.scheme == "s3" and parsed.netloc:
        from rapidpipe.products import storage
        return storage.s3_client().get_object(Bucket=parsed.netloc, Key=parsed.path.lstrip("/"))["Body"]
    raise ValueError(f"{url!r} is neither a file:// nor an s3://bucket/ URL")


def l2_primary_header(url: str) -> fits.Header:
    """The primary header of the FITS file ``url`` names, reading only the blocks that hold it.

    A ``.gz`` is decompressed as it streams, so a gzipped L2 in S3 is read
    up to its END card and no further.
    """
    raw = _open_url(url)
    stream = gzip.GzipFile(fileobj=raw) if url.endswith(".gz") else raw
    blocks = []
    try:
        while True:
            block = stream.read(2880)
            if len(block) < 2880:
                raise ValueError(f"{url}: no END card in the primary header")
            blocks.append(block)
            if any(block[i:i + 80].rstrip() == b"END" for i in range(0, 2880, 80)):
                break
    finally:
        stream.close()
        raw.close()
    return fits.Header.fromstring(b"".join(blocks).decode("ascii"))


def observer_state(eph: Ephemeris) -> tuple[Any, Any]:
    """`dev`'s observer: the kete ``State`` of the observatory at the exposure mid-time, heliocentric, and the time.

    The barycentric km and km/s become AU and AU/day, the position slides
    along the velocity from the ephemeris time to the mid-time (the
    instant the objects are propagated to), the state is built on the
    barycentre (NAIF 0) and re-centred on the Sun (NAIF 10).
    """
    k = _kete()
    au = k.constants.AU_KM
    mid = eph.mid_time if eph.mid_time.endswith("Z") else eph.mid_time + "Z"   # trailing Z: UTC
    image_time = k.Time.from_iso(mid)
    eph_time = k.Time.from_mjd(eph.time, scaling="utc")
    dt_days = image_time.jd - eph_time.jd
    vel = [v / au * 86400.0 for v in eph.velocity]
    pos = [p / au + v * dt_days for p, v in zip(eph.position, vel)]
    frame = k.Frames.Ecliptic if eph.frame == "Ecliptic" else k.Frames.Equatorial
    state = k.State("Roman", image_time, k.Vector(pos, frame=frame), k.Vector(vel, frame=frame), center_id=0)
    return state.change_center(10), image_time


# ---------------------------------------------------------------------------
# A day's copy: the propagated orbits
# ---------------------------------------------------------------------------

def day_of(mjd: float) -> str:
    """The UT date of an MJD as ``yyyymmdd``."""
    return (datetime(1858, 11, 17, tzinfo=timezone.utc) + timedelta(days=float(mjd))).strftime("%Y%m%d")


def noon_jd(day: str) -> float:
    """The Julian date of ``yyyymmdd`` at 12:00 UTC, the epoch a day's states are propagated to."""
    date = datetime.strptime(day, "%Y%m%d").replace(tzinfo=timezone.utc)
    return 2400000.5 + (date - datetime(1858, 11, 17, tzinfo=timezone.utc)).days + 0.5


def ingest_day(dest: str, day: str, cache_dir: str | None = None) -> dict:
    """Write ``<dest>/<day>/``: the MPC orbits propagated to the day's noon, their H and G, the record.

    `dev`'s ``kona(mpc_save=..., median_jd=...)``. ``dest`` is the ``ss``
    root (``s3://bucket/ss`` or a directory). A day already written is
    left as it is and its record returned, and its files are written by
    conditional creates: a packet's read of a day must stay
    reconstructible (the catalogs bucket denies deletes and keeps every
    version of an overwritten key). ``cache_dir`` points kete's cache
    (SPICE kernels, the orbit table) somewhere other than ``~/.kete``; the
    kernels must already be in it (:func:`require_kernels`). The states are
    written as the day file (:data:`DAY_COLUMNS`), and the record names its
    ``format`` and the ``kete`` that propagated them. Returns the record.
    """
    if not _DAY.match(day):
        raise ValueError(f"day {day!r} is not yyyymmdd")
    store = Store(_root(dest))
    if store.exists(f"{day}/{SS_INFO}"):
        return json.loads(store.read_text(f"{day}/{SS_INFO}"))
    if cache_dir:                    # before the import: kete reads its kernels and caches there
        os.makedirs(cache_dir, exist_ok=True)
        os.environ["KETE_CACHE_DIR"] = cache_dir
    k = _kete()
    fetched_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    # NOTE (Emily, 2026-12-04): `dev` calls this table the MPC's, and the names here keep that,
    # but horizons.fetch_known_orbit_data queries JPL's SBDB (see the module's note).
    orbits = k.horizons.fetch_known_orbit_data()
    states = _table_to_states(k, orbits)
    lo, hi = KERNEL_JD_RANGE
    placeable = [s for s in states if lo <= float(s.jd) <= hi]
    epoch = noon_jd(day)
    moved = k.propagate_n_body(placeable, epoch)
    with tempfile.TemporaryDirectory(prefix="kona-") as tmp:
        local = Path(tmp) / STATES_NAME
        pq.write_table(states_to_day_table(k, moved), local)
        # Conditional creates: a day is written once by design. The catalogs bucket does not
        # enforce it (it denies deletes and keeps every version), so the write asks for it.
        store.put_bytes(f"{day}/{STATES_NAME}", local.read_bytes(), create_once=True)
        hg = pa.table({"desig": pa.array([str(d) for d in orbits.desig]),
                       "h": pa.array([float(h) for h in orbits.H], pa.float64()),
                       "g": pa.array([float(g) for g in orbits.G], pa.float64())})
        pq.write_table(hg, Path(tmp) / HG_NAME)
        store.put_bytes(f"{day}/{HG_NAME}", (Path(tmp) / HG_NAME).read_bytes(), create_once=True)
    record = {"release": day, "epoch_jd": epoch, "n_objects": len(moved),
              "n_dropped_epoch": len(states) - len(placeable), "fetched_at": fetched_at,
              "format": DAY_FORMAT, "kete": _kete_version(k),
              "tool": "rapidpipe.science.alerts.kona", "complete": True}
    store.write_text(f"{day}/{SS_INFO}", json.dumps(record, indent=1), create_once=True)
    return record


def _kete_version(k) -> str | None:
    """The installed kete's version, for a day's record; None for a stand-in module (the tests')."""
    if getattr(k, "__name__", "") != "kete":
        return None
    try:
        return metadata.version("kete")
    except metadata.PackageNotFoundError:
        return None


def _root(location: str) -> str:
    """The store root a location names (``file://`` as its directory)."""
    if location.startswith("file://"):
        return unquote(urlparse(location).path)
    return location


def days_of(store: Store) -> list[str]:
    """The days under the root with a record, oldest first."""
    days = {p.split("/", 1)[0] for p in store.list_files("")
            if p.count("/") == 1 and p.endswith("/" + SS_INFO) and _DAY.match(p.split("/", 1)[0])}
    return sorted(days)


def day_to_read(days: list[str], mjd: float) -> str:
    """The newest of ``days`` at or before the UT date of ``mjd``, else the oldest.

    A day is the orbit table as fetched that day, propagated to its noon;
    :func:`predict` moves it to the exposure by n-body, backwards as well
    as forwards. A day at or before the exposure holds what was known when
    it was taken, so a rerun reads what the first run read. When every day
    is later, the oldest is the nearest to that, and moving it back gives
    the positions a day ingested for the exposure's date would (measured
    2026-11-14 on the days 20261113 and 20261114, 1.58 million objects:
    the same to 1e-7 arcsec at 30 days, 5 s of 4 cores up to 10 days, 8 s
    at 30, 31 s at a year), so no day is ever ingested for the past.
    """
    wanted = day_of(mjd)
    before = [d for d in days if d <= wanted]
    return before[-1] if before else days[0]


# ---------------------------------------------------------------------------
# The per-exposure step
# ---------------------------------------------------------------------------

#: How many propagated states :func:`predict` checks are finite before the cone check.
N_FINITE_CHECKED = 16


def _finite(vec) -> bool:
    """Whether a kete vector's three components are finite."""
    return all(math.isfinite(float(vec[i])) for i in range(3))


def predict(states: list, hg: dict[str, tuple[float, float]], eph: Ephemeris, ra: float, dec: float,
            radius_deg: float = CONE_RADIUS_DEG) -> dict[str, tuple[float, float, float | None]]:
    """`dev`'s per-image loop: ``{designation: (ra, dec, vmag)}`` of the objects in the cone.

    ``states`` are a day's propagated states, moved by n-body to the
    exposure mid-time; the cone of ``radius_deg`` about ``(ra, dec)`` is
    checked from the observer :func:`observer_state` places. ``vmag`` is
    the HG model's apparent V, None without an H or beyond the model's
    phase range.

    Raises ``ValueError`` when the observer or the first of the propagated
    states is not finite: kete 1.x returns NaN without raising when a
    kernel it needs is missing (rapid_docs ``decision-kete-1x``), and the
    packet stage records the match as not run rather than ship an empty one.
    """
    k = _kete()
    observer, image_time = observer_state(eph)
    if not _finite(observer.pos):
        raise ValueError("kete placed the observer at a non-finite position: a kernel is missing")
    fov = k.fov.ConeFOV(k.Vector.from_ra_dec(float(ra), float(dec)), float(radius_deg), observer)
    current = k.propagate_n_body(states, image_time.jd)
    sample = current[:N_FINITE_CHECKED]
    bad = sum(1 for s in sample if not _finite(s.pos))
    if bad:
        raise ValueError(f"kete propagated {bad} of the first {len(sample)} states to non-finite "
                         "positions: a kernel is missing")
    visible = k.fov_state_check(current, [fov])
    found: dict[str, tuple[float, float, float | None]] = {}
    for seen in visible:
        for state in seen.states:
            vec = (state.pos - seen.fov.observer.pos).as_equatorial
            h_mag, g_param = hg.get(str(state.desig), (math.nan, math.nan))
            if math.isnan(g_param):
                g_param = DEFAULT_G_PARAM
            vmag = None
            if not math.isnan(h_mag):
                vmag = k.flux.hg_apparent_mag(sun2obj=state.pos, sun2obs=seen.fov.observer.pos,
                                              h_mag=h_mag, g_param=g_param)
                if not math.isfinite(vmag):
                    vmag = None
            found[str(state.desig)] = (float(vec.ra), float(vec.dec), vmag)
    return found


class SsReader:
    """The ``ss`` catalog at its root: the days it holds and one day's states on request.

    ``release`` is :data:`SS_RELEASE`; the day read is the packet
    manifest's record. A root with no day raises at open, so the match
    is recorded as not run.
    """

    def __init__(self, location: str) -> None:
        self.root = _root(location)
        self.store = Store(self.root)
        self.days = days_of(self.store)
        if not self.days:
            raise ValueError(f"{location}: no day with {SS_INFO} under the ss root")
        self.release = SS_RELEASE
        self.n_reads = 0

    def day_for(self, mjd: float) -> str:
        """The day to read for an observation at ``mjd`` (:func:`day_to_read`)."""
        return day_to_read(self.days, mjd)

    def load(self, day: str) -> tuple[list, dict[str, tuple[float, float]], dict]:
        """A day's states, its H and G by designation, and its record.

        The states file is the day file or, for a day kete 3.3.0 wrote, kete's own
        parquet; either becomes the installed kete's states (:func:`day_table_to_states`).
        """
        k = _kete()
        record = json.loads(self.store.read_text(f"{day}/{SS_INFO}"))
        with tempfile.TemporaryDirectory(prefix="kona-") as tmp:
            local = Path(tmp) / STATES_NAME
            local.write_bytes(self._read_bytes(f"{day}/{STATES_NAME}"))
            states = day_table_to_states(k, pq.read_table(local))
            hg_local = Path(tmp) / HG_NAME
            hg_local.write_bytes(self._read_bytes(f"{day}/{HG_NAME}"))
            table = pq.read_table(hg_local).to_pydict()
        hg = {d: (h, g) for d, h, g in zip(table["desig"], table["h"], table["g"])}
        self.n_reads += 1
        return states, hg, record

    def _read_bytes(self, rel: str) -> bytes:
        with self.store.fs.open_input_file(self.store.fs_path(rel)) as stream:
            return stream.read()


def read_days(location: str) -> list[str]:
    """The days an ``ss`` root holds (the import stage's check of a copy)."""
    return days_of(Store(_root(location)))


__all__ = ["CONE_RADIUS_DEG", "DAY_COLUMNS", "DAY_FORMAT", "DEFAULT_G_PARAM", "Ephemeris", "HG_NAME",
           "SS_INFO", "SS_RELEASE", "STATES_NAME", "SsReader", "day_of", "day_table_to_states", "day_to_read",
           "days_of", "ephemeris_from_header", "ingest_day", "kernels_dir", "l2_primary_header",
           "noon_jd", "normalize_day_table", "observer_state", "predict", "read_days", "require_kernels",
           "states_to_day_table"]
