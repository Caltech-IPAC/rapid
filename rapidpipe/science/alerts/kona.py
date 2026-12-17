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
  from JPL (:func:`fetch_orbit_table`: one identified request, the only one
  of ours to JPL) and propagated to the day's noon, saved as kete's states
  parquet with the H and G parameters beside it and a record, under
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

kete fetches nothing here. kete 3.3.0 downloads, at import, every kernel
its cache lacks (from JPL and GitHub), so :func:`_kete`, the one place it
is imported, first puts a kernel set on local disk: the files the set's
``SHA256SUMS`` lists, read from the pipeline's own store, each checked
against its sum, laid out as kete looks for them, ``KETE_CACHE_DIR`` set.
The caller names the set with :func:`use_kernels`; a set with a file
absent or altered raises :class:`KernelSetError` naming the file, and kete
is not imported. ``requirements.txt`` pins kete 3.3.0, and the port also
runs on the 1.x line: :func:`_table_to_states` is the one call that moved
(``mpc.table_to_states`` became ``conversion.table_to_states`` in 2.0.0).
A day's states parquet is read by the kete that wrote it.

NOTE (Emily, 2026-12-04): "the MPC orbit catalog" is `dev`'s name, but the
orbits are not the Minor Planet Center's. The table :func:`ingest_day`
reads is the one ``kete.horizons.fetch_known_orbit_data()`` asks for, as
`dev`'s ``rapid_kona.py`` does: JPL's Small-Body Database (SBDB), JPL's own
orbit fits for the objects the MPC designates, close to the MPC's for
well-observed asteroids but a different catalog. kete's
``mpc.fetch_known_orbit_data`` would fetch the MPC's own; switching is a
science decision, not made here. The designations are the MPC's.
"""

from __future__ import annotations

import atexit
import gzip
import hashlib
import json
import logging
import math
import os
import re
import shutil
import tempfile
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

import pyarrow as pa
import pyarrow.parquet as pq
from astropy.io import fits
from astropy.time import Time

from rapidpipe import __version__
from rapidpipe.products import storage
from rapidpipe.science.catalogs.store import Store

#: IAU HG model default slope parameter, used when the orbit table has no G (`dev`).
DEFAULT_G_PARAM = 0.15

#: `dev`'s cone radius about the chip, degrees: one SCA is ~0.125 degrees across.
CONE_RADIUS_DEG = 0.15

#: The Julian dates kete's core planetary kernels (de440s) cover, 1849-12-26 to 2150-01-22. An
#: orbit whose epoch falls outside (a few hundred ancient comets in JPL's SBDB table, "-146 P1"
#: and the like) cannot be propagated ("SPK files are missing information ... at JD ...",
#: observed on kete 3.3.0 at JD 2390520.5) and is left out of a day's states, counted in
#: its record.
KERNEL_JD_RANGE = (2396758.5, 2506352.5)

#: A day's files under ``ss/<yyyymmdd>/``: kete's propagated states, the H and G parameters and
#: the along-track timing sigma ``sigma_t`` (days; absent from days written before 2026-12-16) by
#: designation, and the record.
STATES_NAME = "states.parquet"
HG_NAME = "hg.parquet"
SS_INFO = "ss.json"
SS_RELEASE = "rolling"      # the ``catalogs`` row's version: one registration, every day under it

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


#: A kernel set's list: ``sha256sum`` lines, each path relative to the set's prefix.
KERNEL_SUMS = "SHA256SUMS"

#: The orbit table kete's ``horizons.fetch_known_orbit_data`` asks JPL for (kete 3.3.0
#: ``horizons.py``), and the file under its cache directory it reads in place of asking.
#: Beyond kete's fields: ``soln_date``, and ``sigma_ma`` (the mean anomaly's 1-sigma, deg) and
#: ``n`` (the mean motion, deg/d), whose ratio is the orbit's along-track timing uncertainty
#: (:func:`ingest_day`). kete builds its table from the fields the answer lists, so extra
#: fields pass through as columns.
ORBITS_URL = ("https://ssd-api.jpl.nasa.gov/sbdb_query.api?fields="
              "pdes,name,spkid,orbit_id,rms,H,G,diameter,spec_T,spec_B,epoch,"
              "e,i,q,w,tp,om,A1,A2,A3,DT,M1,M2,K1,K2,PC,rot_per,H_sigma,soln_date,sigma_ma,n"
              "&full-prec=1&sb-xfrag=1")
ORBITS_CACHE = "horizons_orbits.json.gz"

_kernels: "tuple[Callable[[], str], Callable[[str], Path] | None] | None" = None   # use_kernels
_kete_cache: Path | None = None                                                    # the staged set


class KernelSetError(RuntimeError):
    """kete's kernel set is not whole on local disk, so kete is not imported; the message names the file."""


def use_kernels(locate: Callable[[], str], get: Callable[[str], Path] | None = None) -> None:
    """Name the kernel set kete is imported with: nothing is read until kete is first needed.

    ``locate`` gives the set's prefix (``file://`` or ``s3://``;
    :func:`rapidpipe.science.references.kernel_set`). ``get`` gives a local
    path for a file URL and raises ``FileNotFoundError`` for an absent one
    (a job's :func:`rapidpipe.foundation.prefix.get`); without it the files
    are read through :func:`_open_url`.
    """
    global _kernels
    _kernels = (locate, get)


def _download(url: str, into: Path) -> Path:
    """``url``'s file copied under ``into``; ``FileNotFoundError`` when there is none."""
    path = into / url.rsplit("/", 1)[1]
    into.mkdir(parents=True, exist_ok=True)
    try:
        stream = _open_url(url)
    except Exception as exc:  # noqa: BLE001 - ClientError-shaped
        if isinstance(exc, FileNotFoundError) or storage.is_not_found(exc):
            raise FileNotFoundError(url) from exc
        raise
    with stream, open(path, "wb") as out:
        shutil.copyfileobj(stream, out)
    return path


def stage_kernels(location: str, get: Callable[[str], Path] | None = None) -> Path:
    """The kernel set at ``location`` on local disk as kete looks for it: the directory for ``KETE_CACHE_DIR``.

    Every file ``SHA256SUMS`` lists is fetched and its SHA-256 compared;
    the directory is new and this process's own (kete writes its orbit
    table beside the kernels), each file a link to what ``get`` returned,
    and it is removed when the process exits. :class:`KernelSetError`
    names the first file absent or altered.
    """
    cache = Path(tempfile.mkdtemp(prefix="kete-"))
    atexit.register(shutil.rmtree, cache, ignore_errors=True)
    fetch = get or (lambda url: _download(url, cache / "fetched"))

    def have(rel: str) -> Path:
        try:
            path = fetch(f"{location}/{rel}")
        except FileNotFoundError:
            path = None
        if path is None or not path.is_file():      # a file:// set gives its own path unread
            raise KernelSetError(f"{rel} is not in the kernel set {location}")
        return path

    listed = [line.split(maxsplit=1) for line in have(KERNEL_SUMS).read_text().splitlines() if line.strip()]
    if not listed:
        raise KernelSetError(f"{KERNEL_SUMS} of the kernel set {location} lists no file")
    for digest, name in listed:
        rel = name.strip().lstrip("*")
        path = have(rel)
        with open(path, "rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                raise KernelSetError(f"{rel} of the kernel set {location} does not have its recorded SHA-256")
        (cache / rel).parent.mkdir(parents=True, exist_ok=True)
        (cache / rel).symlink_to(path.resolve())
    return cache


def _kete():
    """kete, imported on first use, its kernel set staged first (:func:`stage_kernels`).

    The one place kete is imported, and where its log records are routed
    (:func:`_route_kete_logging`). Without a set named
    (:func:`use_kernels`), or with one that is not whole, this raises and
    kete is not imported: its import would fetch what is missing.
    """
    global _kete_cache
    if _kete_cache is None:
        if _kernels is None:
            raise KernelSetError("no kernel set is named (kona.use_kernels): kete is not imported without one")
        locate, get = _kernels
        _kete_cache = stage_kernels(locate().rstrip("/"), get)
    os.environ["KETE_CACHE_DIR"] = str(_kete_cache)
    import kete
    _route_kete_logging()
    return kete


def _route_kete_logging() -> None:
    """kete's log records through the pipeline's handlers (Emily, 2026-12-04).

    kete's ``set_logging()`` runs at import and gives the ``kete`` logger a
    stream handler of its own, whose lines bypass the pipeline's log
    format; it is removed so the records propagate to the root's handlers
    (:func:`rapidpipe.log.configure_root`).
    """
    kete_log = logging.getLogger("kete")
    kete_log.handlers.clear()
    kete_log.propagate = True


def _table_to_states(k, orbits):
    """kete's orbit table to states: ``conversion.table_to_states`` (2.x, 3.x) or ``mpc.table_to_states`` (1.x)."""
    conversion = getattr(k, "conversion", None)
    if conversion is not None and hasattr(conversion, "table_to_states"):
        return conversion.table_to_states(orbits)
    return k.mpc.table_to_states(orbits)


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


def ephemeris_from_header(header: fits.Header, mid_mjd: float | None = None) -> Ephemeris:
    """The :class:`Ephemeris` of an L2 primary header; ``ValueError`` names a missing card.

    The mid-time is ``mid_mjd`` (UTC) when given: the packet stage passes
    the trigger image's midpoint, the alert's ``midpointMjd``, so the
    objects are predicted at the time the alert reports (00.10, Emily,
    2026-12-08; not `dev`'s). Without it, the header's ``mid_time`` (the
    simulations write it), else the mean of ``start_time`` and
    ``end_time`` (flight files carry only those two), the rule intake's
    ``exposure_mid_mjd`` also follows.
    """
    given = mid_mjd is not None
    flight = not given and MID_TIME_CARD not in header and START_TIME_CARD in header and END_TIME_CARD in header
    time_cards = () if given or flight else (MID_TIME_CARD,)
    missing = [c for c in (*time_cards, *EPHEMERIS_CARDS.values()) if c not in header]
    if missing:
        raise ValueError(f"the L2 header has no {', '.join(missing)}: no observatory ephemeris")
    if given:
        mid_time = Time(float(mid_mjd), format="mjd", scale="utc").isot
    elif flight:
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


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is an error answer, not a second request."""

    def redirect_request(self, *args, **kwargs):
        return None


def fetch_orbit_table(contact: str, url: str = ORBITS_URL) -> tuple[bytes, dict]:
    """JPL's orbit table by one identified request: its bytes and the request's record.

    JPL's API policy asks an automated client for one request at a time and
    a User-Agent naming the application, its version and a contact; kete
    sends none, so the ingest asks itself. Exactly one request: a redirect
    or an error answer raises (``urllib.error.HTTPError``) and nothing is
    retried. ``contact`` has no default: an empty one raises ``ValueError``
    before any request.
    """
    if not contact.strip():
        raise ValueError("the orbit-table request needs a contact for its User-Agent (ingest-ss --contact): "
                         "JPL's API policy asks for one and none is built in")
    agent = f"rapid-pipeline/{__version__} ingest-ss ({contact.strip()})"
    requested_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    request = urllib.request.Request(url, headers={"User-Agent": agent})
    with urllib.request.build_opener(_NoRedirect).open(request, timeout=240) as response:
        body = response.read()
    return body, {"fetched_at": requested_at, "user_agent": agent, "table_bytes": len(body),
                  "table_sha256": hashlib.sha256(body).hexdigest()}


def sigma_t_days(sigma_ma: Any, n: Any) -> float:
    """The orbit's 1-sigma along-track timing uncertainty, days: ``sigma_ma`` (deg) over ``n`` (deg/d).

    NaN when either is missing or not finite, or ``n`` is not positive (an
    open orbit): the match then falls back to its fixed circle.
    """
    try:
        s, m = float(sigma_ma), float(n)
    except (TypeError, ValueError):
        return math.nan
    if not (math.isfinite(s) and math.isfinite(m) and m > 0 and s >= 0):
        return math.nan
    return s / m


def ingest_day(dest: str, day: str, kernels: str, contact: str, url: str = ORBITS_URL) -> dict:
    """Write ``<dest>/<day>/``: JPL's orbits propagated to the day's noon, their H, G and ``sigma_t``, the record.

    `dev`'s ``kona(mpc_save=..., median_jd=...)``. ``dest`` is the ``ss``
    root (``s3://bucket/ss`` or a directory). A day already written is
    left as it is and its record returned, and its files are written by
    conditional creates: a packet's read of a day must stay
    reconstructible (the catalogs bucket denies deletes and keeps every
    version of an overwritten key). ``kernels`` is the prefix of the kernel
    set kete is imported with. The table is fetched new for every day
    written (:func:`fetch_orbit_table`, with ``contact``) and handed to kete
    as the cache file it reads in place of asking JPL, so kete makes no
    request; the record carries the request's time, its User-Agent and the
    answer's size and SHA-256. Returns the record.
    """
    if not _DAY.match(day):
        raise ValueError(f"day {day!r} is not yyyymmdd")
    if not contact.strip():
        raise ValueError("ingest-ss needs --contact, the address its User-Agent gives JPL: none is built in")
    store = Store(_root(dest))
    if store.exists(f"{day}/{SS_INFO}"):
        return json.loads(store.read_text(f"{day}/{SS_INFO}"))
    use_kernels(lambda: kernels)
    k = _kete()                      # before the request: a set that is not whole costs JPL nothing
    table, request = fetch_orbit_table(contact, url)
    with gzip.open(Path(os.environ["KETE_CACHE_DIR"]) / ORBITS_CACHE, "wb") as out:
        out.write(table)
    fetch = k.horizons.fetch_known_orbit_data
    getattr(fetch, "cache_clear", lambda: None)()    # kete memoises the table for the process
    orbits = fetch()
    states = _table_to_states(k, orbits)
    lo, hi = KERNEL_JD_RANGE
    placeable = [s for s in states if lo <= float(s.jd) <= hi]
    epoch = noon_jd(day)
    moved = k.propagate_n_body(placeable, epoch)
    with tempfile.TemporaryDirectory(prefix="kona-") as tmp:
        local = Path(tmp) / STATES_NAME
        k.SimultaneousStates(moved).save_parquet(str(local))
        # Conditional creates: a day is written once by design. The catalogs bucket does not
        # enforce it (it denies deletes and keeps every version), so the write asks for it.
        store.put_bytes(f"{day}/{STATES_NAME}", local.read_bytes(), create_once=True)
        hg = pa.table({"desig": pa.array([str(d) for d in orbits.desig]),
                       "h": pa.array([float(h) for h in orbits.H], pa.float64()),
                       "g": pa.array([float(g) for g in orbits.G], pa.float64()),
                       "sigma_t": pa.array([sigma_t_days(s, n) for s, n in zip(orbits.sigma_ma, orbits.n)],
                                           pa.float64())})
        pq.write_table(hg, Path(tmp) / HG_NAME)
        store.put_bytes(f"{day}/{HG_NAME}", (Path(tmp) / HG_NAME).read_bytes(), create_once=True)
    record = {"release": day, "epoch_jd": epoch, "n_objects": len(moved),
              "n_dropped_epoch": len(states) - len(placeable), **request,
              "kernels": kernels.rstrip("/").rsplit("/", 1)[-1],
              "tool": "rapidpipe.science.alerts.kona", "complete": True}
    store.write_text(f"{day}/{SS_INFO}", json.dumps(record, indent=1), create_once=True)
    return record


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

#: Radians to arcseconds.
_RAD_TO_ARCSEC = 180.0 / math.pi * 3600.0


def sky_motion(ra: float, dec: float, delta: float, v_obj: Any, v_rel: Any,
               sigma_t: float) -> tuple[float | None, float | None]:
    """An object's direction of motion on the sky and its along-track position sigma.

    ``ra``, ``dec`` (deg) and ``delta`` (au) place the object as the
    observer sees it; ``v_obj`` is its heliocentric velocity and ``v_rel``
    its velocity relative to the observer, both equatorial (au/d, three
    components). Returns the position angle of the motion, East of North
    (deg, None when the object does not move across the line of sight), and
    ``sigmaAlong`` (arcsec): the object's velocity across the line of sight
    times ``sigma_t`` (days), over ``delta``. None when ``sigma_t`` is not
    finite (:func:`sigma_t_days`) or ``delta`` is not positive.
    """
    a, d = math.radians(ra), math.radians(dec)
    los = (math.cos(d) * math.cos(a), math.cos(d) * math.sin(a), math.sin(d))
    east = (-math.sin(a), math.cos(a), 0.0)
    north = (-math.sin(d) * math.cos(a), -math.sin(d) * math.sin(a), math.cos(d))

    def dot(u: Any, v: Any) -> float:
        return sum(float(x) * float(y) for x, y in zip(u, v))

    me, mn = dot(v_rel, east), dot(v_rel, north)
    motion_pa = math.degrees(math.atan2(me, mn)) % 360.0 if (me or mn) else None
    if not (math.isfinite(sigma_t) and delta > 0):
        return motion_pa, None
    radial = dot(v_obj, los)
    v_perp = math.sqrt(max(dot(v_obj, v_obj) - radial * radial, 0.0))
    return motion_pa, v_perp * sigma_t / delta * _RAD_TO_ARCSEC


def predict(states: list, hg: dict[str, tuple[float, float, float]], eph: Ephemeris, ra: float, dec: float,
            radius_deg: float = CONE_RADIUS_DEG) -> dict[str, tuple]:
    """`dev`'s per-image loop: ``{designation: (ra, dec, vmag, motion_pa, sigma_along)}`` in the cone.

    ``states`` are a day's propagated states, moved by n-body to the
    exposure mid-time; the cone of ``radius_deg`` about ``(ra, dec)`` is
    checked from the observer :func:`observer_state` places. ``vmag`` is
    the HG model's apparent V, None without an H or beyond the model's
    phase range. ``motion_pa`` and ``sigma_along`` are :func:`sky_motion`'s,
    from the object's ``sigma_t`` in ``hg`` (not in `dev`, rapid_docs
    decision-ss-match-uncertainty).
    """
    k = _kete()
    observer, image_time = observer_state(eph)
    fov = k.fov.ConeFOV(k.Vector.from_ra_dec(float(ra), float(dec)), float(radius_deg), observer)
    current = k.propagate_n_body(states, image_time.jd)
    visible = k.fov_state_check(current, [fov])
    found: dict[str, tuple] = {}
    for seen in visible:
        for state in seen.states:
            vec = (state.pos - seen.fov.observer.pos).as_equatorial
            h_mag, g_param, sigma_t = hg.get(str(state.desig), (math.nan, math.nan, math.nan))
            motion_pa, sigma_along = sky_motion(
                float(vec.ra), float(vec.dec), float(vec.r), list(state.vel.as_equatorial),
                list((state.vel - seen.fov.observer.vel).as_equatorial), float(sigma_t))
            if math.isnan(g_param):
                g_param = DEFAULT_G_PARAM
            vmag = None
            if not math.isnan(h_mag):
                vmag = k.flux.hg_apparent_mag(sun2obj=state.pos, sun2obs=seen.fov.observer.pos,
                                              h_mag=h_mag, g_param=g_param)
                if not math.isfinite(vmag):
                    vmag = None
            found[str(state.desig)] = (float(vec.ra), float(vec.dec), vmag, motion_pa, sigma_along)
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

    def load(self, day: str) -> tuple[list, dict[str, tuple[float, float, float]], dict]:
        """A day's states, its H, G and along-track timing sigma (days) by designation, and its record.

        A day written before ``sigma_t`` was kept has it NaN for every object.
        """
        k = _kete()
        record = json.loads(self.store.read_text(f"{day}/{SS_INFO}"))
        with tempfile.TemporaryDirectory(prefix="kona-") as tmp:
            local = Path(tmp) / STATES_NAME
            local.write_bytes(self._read_bytes(f"{day}/{STATES_NAME}"))
            states = k.SimultaneousStates.load_parquet(str(local)).states
            hg_local = Path(tmp) / HG_NAME
            hg_local.write_bytes(self._read_bytes(f"{day}/{HG_NAME}"))
            table = pq.read_table(hg_local).to_pydict()
        sigma_t = table.get("sigma_t") or [math.nan] * len(table["desig"])
        hg = {d: (h, g, s) for d, h, g, s in zip(table["desig"], table["h"], table["g"], sigma_t)}
        self.n_reads += 1
        return states, hg, record

    def _read_bytes(self, rel: str) -> bytes:
        with self.store.fs.open_input_file(self.store.fs_path(rel)) as stream:
            return stream.read()


def read_days(location: str) -> list[str]:
    """The days an ``ss`` root holds (the import stage's check of a copy)."""
    return days_of(Store(_root(location)))


__all__ = ["CONE_RADIUS_DEG", "DEFAULT_G_PARAM", "Ephemeris", "HG_NAME", "KernelSetError", "ORBITS_URL",
           "SS_INFO", "SS_RELEASE", "STATES_NAME", "SsReader", "day_of", "day_to_read", "days_of",
           "ephemeris_from_header", "fetch_orbit_table", "ingest_day", "l2_primary_header", "noon_jd",
           "observer_state", "predict", "read_days", "sigma_t_days", "sky_motion", "stage_kernels", "use_kernels"]
