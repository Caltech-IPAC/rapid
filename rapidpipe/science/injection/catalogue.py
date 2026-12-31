"""The synthetic sky: a field's sources, drawn part by part, and each source's flux at a time.

A version file (``rapidpipe/settings/injection/catalogue-<version>.toml``) holds every number of the draw, and
``DRAWS`` names the versions this package draws. The files of earlier versions stay as the record of what was
rendered with them.

Frames are given one after another, in any order of exposure, and each part of the sky is drawn once, on the
first frame given that covers it. That frame then closes the part: ``outline`` is the sky it closes, all that a
source could light in its injected copy, and no later frame draws there, so a copy once rendered never lacks a
source. A frame's sources sit ``margin`` pixels inside it, since a position its source catalogue does not reach
cannot be judged blank or given a host. The strip outside the margin is closed with the rest and stays empty.
Sources of two frames are therefore at least ``margin`` and ``EDGE`` pixels apart, far more than ``min_sep``.

To draw on a frame, the caller gives the outlines of the frames before it that reach the same sky, and
afterwards keeps this frame's own. ``draw_field`` draws the sources of one tile of the sky tessellation, on one
frame. They depend on the version, the field, the frame with its source catalogue, and the earlier outlines, and
on nothing else, so a second draw is the first and the fields of a frame can be drawn in any order.

``flux`` is the one light curve: whatever renders a source or scores it calls this.
"""

from __future__ import annotations

import hashlib
import itertools
import tomllib
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import healpy as hp
import numpy as np

import database.modules.utils.roman_tessellation as tess
from rapidpipe.science.alerts.calibration import NJY_ZERO_POINT

SETTINGS = Path(__file__).resolve().parents[2] / "settings" / "injection"
#: The versions this package draws. Any other is refused by ``load_version``.
DRAWS = ("2",)
KINDS = ("steady", "new", "burst", "periodic")
PLACEMENTS = ("blank", "hosted")
#: The light-curve columns each kind uses besides ``mag``; the others are null.
USES = {"steady": (), "new": ("t0",), "burst": ("t0", "width"), "periodic": ("amplitude", "period", "phase")}
CURVE = ("t0", "width", "amplitude", "period", "phase")
HOST = ("host_ra", "host_dec", "host_mag", "host_r50_arcsec", "host_offset_arcsec")
#: A catalogue's columns, in order.
COLUMNS = ("src_id", "field", "ra", "dec", "kind", "placement", "mag", *CURVE, *HOST)
#: ``src_id`` is the HEALPix cell (NESTED) of this level a source is in. A cell is 1.6 arcseconds across, less
#: than the separation of any two sources, so an id is unique with no count kept of the sources already drawn.
ID_LEVEL = 17
#: Batches of trial positions drawn for a field's blank sources before it is left short.
BATCHES = 20
#: A position within this many pixels outside a frame is still on it: the source's light reaches the image.
EDGE = 50.0
#: A frame's outline runs this many pixels beyond ``EDGE``. Its sides are great circles and the detector's are
#: not: over the science set's 432 frames they part by up to 4.7 pixels.
SLACK = 10.0
#: A position is on a frame only where the WCS's forward transform at its pixel returns it to within this many
#: arcseconds: the inverse folds positions 0.6 to 1 degree off the image back onto it.
ROUND_TRIP_ARCSEC = 0.1


def flux(row: Any, mjd: Any) -> Any:
    """The flux in nJy, at ``mjd``, of one catalogue row, or of a table of them (a mapping of columns).

    ``mjd`` may be an array for one row. Zero when the source is absent.
    """
    def column(name: str) -> np.ndarray:
        return np.asarray(row[name], dtype=float)

    kind, mjd = np.asarray(row["kind"]), np.asarray(mjd, dtype=float)
    if unknown := set(np.unique(kind)) - set(KINDS):
        raise ValueError(f"unknown kind {', '.join(sorted(map(str, unknown)))}")
    mag = column("mag")
    since = mjd - column("t0")
    swing = column("amplitude") * np.sin(2 * np.pi * (mjd / column("period") + column("phase")))
    static = 10 ** (0.4 * (NJY_ZERO_POINT - mag))
    out = np.select(
        [kind == "steady", kind == "new", kind == "burst"],
        [static, np.where(since >= 0, static, 0.0), static * np.exp(-0.5 * (since / column("width")) ** 2)],
        static * 10 ** (-0.4 * swing))
    return float(out) if out.ndim == 0 else out


def versions() -> list[str]:
    """Every version there is a file of, drawn by this package or kept as a record."""
    return sorted(path.stem.removeprefix("catalogue-") for path in SETTINGS.glob("catalogue-*.toml"))


def load_version(version: str) -> dict:
    """The version file of ``version``, refused when it is not one of ``DRAWS``, or names another version or an
    unknown kind or placement."""
    if version not in DRAWS:
        raise ValueError(f"catalogue version {version} is not drawn; this package draws {', '.join(DRAWS)}")
    with open(SETTINGS / f"catalogue-{version}.toml", "rb") as f:
        numbers = tomllib.load(f)
    if numbers["version"] != version:
        raise ValueError(f"catalogue-{version}.toml says it is version {numbers['version']}")
    if not set(numbers["kinds"]) <= set(KINDS) or not set(numbers["placements"]) <= set(PLACEMENTS):
        raise ValueError(f"catalogue-{version}.toml: a kind or placement not of {KINDS}, {PLACEMENTS}")
    return numbers


def tangent(ra: Any, dec: Any, ra0: float, dec0: float) -> np.ndarray:
    """Gnomonic offsets in arcseconds about (ra0, dec0), as an (n, 2) array."""
    ra, dec, ra0, dec0 = (np.radians(np.asarray(v, float)) for v in (ra, dec, ra0, dec0))
    cosc = np.sin(dec0) * np.sin(dec) + np.cos(dec0) * np.cos(dec) * np.cos(ra - ra0)
    xi = np.cos(dec) * np.sin(ra - ra0) / cosc
    eta = (np.cos(dec0) * np.sin(dec) - np.sin(dec0) * np.cos(dec) * np.cos(ra - ra0)) / cosc
    return np.degrees(np.column_stack([np.atleast_1d(xi), np.atleast_1d(eta)])) * 3600


def place(frame: dict, ra: Any, dec: Any) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The zero-based pixels of each position on ``frame``, and which positions are on it.

    ``frame`` has ``shape`` (rows, columns), ``to_sky`` (pixels to degrees) and ``to_pixel`` (the inverse). On it
    is within ``EDGE`` pixels of the image, and returned by ``to_sky`` to within ``ROUND_TRIP_ARCSEC``.
    """
    ra, dec = np.atleast_1d(np.asarray(ra, float)), np.atleast_1d(np.asarray(dec, float))
    x, y = (np.atleast_1d(np.asarray(v, float)) for v in frame["to_pixel"](ra, dec))
    ny, nx = frame["shape"]
    on = np.isfinite(x) & np.isfinite(y) & (x >= -EDGE) & (x < nx + EDGE) & (y >= -EDGE) & (y < ny + EDGE)
    if on.any():
        ra2, dec2 = (np.radians(np.atleast_1d(np.asarray(v, float))) for v in frame["to_sky"](x[on], y[on]))
        ra1, dec1 = np.radians(ra[on]), np.radians(dec[on])
        hav = np.sin((dec2 - dec1) / 2) ** 2 + np.cos(dec1) * np.cos(dec2) * np.sin((ra2 - ra1) / 2) ** 2
        sep = np.degrees(2 * np.arcsin(np.sqrt(np.clip(hav, 0, 1)))) * 3600
        on[np.flatnonzero(on)[~(sep <= ROUND_TRIP_ARCSEC)]] = False
    return x, y, on


def covers(frame: dict, ra: Any, dec: Any, margin: float) -> np.ndarray:
    """Which positions are at least ``margin`` pixels inside ``frame``."""
    x, y, on = place(frame, ra, dec)
    ny, nx = frame["shape"]
    return on & (x >= margin) & (x <= nx - 1 - margin) & (y >= margin) & (y <= ny - 1 - margin)


def _tile(field: int) -> tuple[float, float, float, float]:
    """A field's least and greatest right ascension, and the sines of its least and greatest declination."""
    ra0, ra1, dec0, dec1 = tess.corners_of(field, widened=True)
    return ra0, ra1, np.sin(np.radians(dec0)), np.sin(np.radians(dec1))


def _tile_area(field: int) -> float:
    """A field's area in square degrees."""
    ra0, ra1, z0, z1 = _tile(field)
    return float((ra1 - ra0) * np.degrees(z1 - z0))


def _vectors(ra: Any, dec: Any) -> np.ndarray:
    """Unit vectors of positions in degrees, one a row."""
    ra, dec = (np.radians(np.atleast_1d(np.asarray(v, float))) for v in (ra, dec))
    return np.column_stack([np.cos(dec) * np.cos(ra), np.cos(dec) * np.sin(ra), np.sin(dec)])


def outline(frame: dict) -> list[list[float]]:
    """The sky ``frame`` closes to later draws, as the ``[ra, dec]`` of its four corners in degrees, in order.

    It holds every position ``place`` finds on the frame. Refused if the detector's sides bend out of it.
    """
    ny, nx = frame["shape"]
    corners = np.array([(0, 0), (1, 0), (1, 1), (0, 1)])

    def sky(at: np.ndarray, beyond: float) -> tuple:
        return frame["to_sky"](*(at * [nx - 1 + 2 * beyond, ny - 1 + 2 * beyond] - beyond).T)

    out = [[float(ra) % 360, float(dec)] for ra, dec in zip(*sky(corners, EDGE + SLACK))]
    along = np.linspace(0, 1, 33)[:, None]
    sides = np.concatenate([a + along * (b - a) for a, b in zip(corners, np.roll(corners, -1, axis=0))])
    if not closed([out], *sky(sides, EDGE)).all():
        raise ValueError(f"{frame['stem']}: a side of the image bends more than {SLACK:g} pixels from its outline")
    return out


def closed(outlines: Iterable[list], ra: Any, dec: Any) -> np.ndarray:
    """Which positions are inside any of ``outlines``."""
    points = _vectors(ra, dec)
    out = np.zeros(len(points), dtype=bool)
    for corners in outlines:
        if out.all():
            break
        v = _vectors(*np.transpose(corners))
        sides = np.cross(v, np.roll(v, -1, axis=0))
        sides *= np.sign(sides @ v.sum(axis=0))[:, None]        # inward, whichever way round the corners run
        still = np.flatnonzero(~out)
        out[still] = (points[still] @ sides.T >= 0).all(axis=1)
    return out


def coverage(field: int, frame: dict, margin: float, earlier: Iterable[list] = ()) -> float:
    """The share of a field at least ``margin`` pixels inside ``frame`` and outside every outline of ``earlier``,
    on a grid of 64 by 64 equal areas."""
    ra0, ra1, z0, z1 = _tile(field)
    step = (np.arange(64) + 0.5) / 64
    ra, z = (v.ravel() for v in np.meshgrid(ra0 + (ra1 - ra0) * step, z0 + (z1 - z0) * step))
    ra, dec = ra % 360, np.degrees(np.arcsin(z))
    on = covers(frame, ra, dec, margin)
    on[on] = ~closed(earlier, ra[on], dec[on])
    return float(on.mean())


def fields_of(frame: dict, margin: float) -> list[int]:
    """The fields with sky at least ``margin`` pixels inside ``frame``, on a grid of 16 pixels.

    With the version's margin these are the fields to draw on the frame; with ``-EDGE``, the fields whose sources
    its copy needs.
    """
    ny, nx = frame["shape"]
    x, y = np.meshgrid(*(np.linspace(margin, n - 1 - margin, int((n - 1 - 2 * margin) // 16) + 2) for n in (nx, ny)))
    ra, dec = frame["to_sky"](x.ravel(), y.ravel())
    return [int(f) for f in np.unique(tess.rtid_of_arrays(ra, dec))]


def draw_field(field: int, frame: dict, earlier: Iterable[list], sources: Any, numbers: dict) -> list[dict]:
    """The synthetic sources of ``field`` that ``frame`` adds, one dictionary of ``COLUMNS`` each.

    ``frame`` has what ``place`` reads, its start (``mjd``) and its name (``stem``, which seeds the draw).
    ``earlier`` is the outlines (:func:`outline`) of the frames given before it; those that do not reach the
    field change nothing. ``sources`` is the frame's source catalogue: a table with the columns of the SOC's
    (``ra``, ``dec``, ``is_extended``, ``kron_abmag`` and ``fluxfrac_radius_50`` in arcseconds). ``numbers`` is
    the version (:func:`load_version`). Sky without hosts or blank positions enough has fewer sources than its
    density asks. Where :func:`coverage` with the same ``earlier`` is zero there is nothing to draw, and
    ``sources`` need not be had.
    """
    from scipy.spatial import cKDTree

    at, curves = numbers["positions"], numbers["light_curves"]
    earlier = list(earlier)
    named = int.from_bytes(hashlib.sha256(frame["stem"].encode()).digest()[:8], "big")
    # A stream each, so that a source's light curve does not hang on how many positions were tried.
    rng, for_blank, for_hosted = np.random.default_rng([numbers["seed"], field, named]).spawn(3)
    ra0, dec0 = tess.center_of(field)
    ra_lo, ra_hi, z_lo, z_hi = _tile(field)
    wanted = numbers["per_detector"] * _tile_area(field) / numbers["detector_area_deg2"]
    n = int(wanted * coverage(field, frame, at["margin"], earlier) + rng.uniform())

    # Every pair of kind and placement comes once in each run of eight, in an order of the run's own.
    pairs = list(itertools.product(numbers["kinds"], numbers["placements"]))
    labels = [pairs[i] for _ in range(n // len(pairs) + 1) for i in rng.permutation(len(pairs))][:n]

    known = sources[np.isfinite(sources["ra"]) & np.isfinite(sources["dec"])]
    offsets = tangent(known["ra"], known["dec"], ra0, dec0)
    mag = np.asarray(known["kron_abmag"], float)
    every, bright = cKDTree(offsets), cKDTree(offsets[mag < at["bright_mag"]])

    def usable(ra: np.ndarray, dec: np.ndarray) -> np.ndarray:
        """In the field by half the separation, so that sources of two fields keep it too, on the frame, and on
        sky no earlier frame closed."""
        turn = np.arange(8) * np.pi / 4
        reach = at["min_sep"] / 2 / 3600 / np.cos(np.pi / 8)     # the octagon's sides, not its corners, that far
        ring_dec = dec[:, None] + reach * np.sin(turn)
        ring_ra = ra[:, None] + reach * np.cos(turn) / np.cos(np.radians(dec))[:, None]
        ok = (tess.rtid_of_arrays(ring_ra % 360, ring_dec) == field).all(axis=1)
        ok[ok] = covers(frame, ra[ok], dec[ok], at["margin"])
        ok[ok] = ~closed(earlier, ra[ok], dec[ok])
        return ok

    taken: list[np.ndarray] = []

    def take(ra: float, dec: float) -> bool:
        p = tangent(ra, dec, ra0, dec0)[0]
        if taken and np.hypot(*(np.asarray(taken) - p).T).min() < at["min_sep"]:
            return False
        taken.append(p)
        return True

    def blank():
        for _ in range(BATCHES):
            ra = for_blank.uniform(ra_lo, ra_hi, 1000) % 360
            dec = np.degrees(np.arcsin(for_blank.uniform(z_lo, z_hi, 1000)))
            p = tangent(ra, dec, ra0, dec0)
            ok = (every.query(p)[0] >= at["blank_clear"]) & (bright.query(p)[0] >= at["bright_clear"])
            ok[ok] = usable(ra[ok], dec[ok])
            yield from ((r, d, {}) for r, d in zip(ra[ok], dec[ok]) if take(r, d))

    def hosted():
        r50 = np.asarray(known["fluxfrac_radius_50"], float)
        lo, hi = at["host_mag"]
        hosts = for_hosted.permutation(np.flatnonzero(
            np.asarray(known["is_extended"], bool) & (mag >= lo) & (mag <= hi) & (r50 >= at["host_min_r50"])))
        off = for_hosted.uniform(0, at["host_offset_max"], len(hosts)) * r50[hosts]
        angle = for_hosted.uniform(0, 2 * np.pi, len(hosts))
        host_ra, host_dec = (np.asarray(known[c], float)[hosts] for c in ("ra", "dec"))
        dec = host_dec + off * np.sin(angle) / 3600
        ra = (host_ra + off * np.cos(angle) / 3600 / np.cos(np.radians(host_dec))) % 360
        for i in np.flatnonzero(usable(ra, dec)):
            if take(ra[i], dec[i]):
                yield ra[i], dec[i], dict(zip(HOST, map(float, (host_ra[i], host_dec[i], mag[hosts[i]],
                                                                r50[hosts[i]], off[i]))))

    places = {"blank": blank(), "hosted": hosted()}
    rows = []
    for kind, placement in labels:
        curve = {"t0": frame["mjd"] + rng.uniform(0, curves["event_days"]),
                 "width": np.exp(rng.uniform(*np.log(curves["width"]))),
                 "amplitude": rng.uniform(*curves["amplitude"]),
                 "period": np.exp(rng.uniform(*np.log(curves["period"]))), "phase": rng.uniform()}
        brightness = float(rng.uniform(*curves["mag"]))
        found = next(places[placement], None)
        if found is None:
            continue
        ra, dec, host = found
        rows.append({"src_id": int(hp.ang2pix(2**ID_LEVEL, ra, dec, nest=True, lonlat=True)), "field": field,
                     "ra": float(ra), "dec": float(dec), "kind": kind, "placement": placement, "mag": brightness,
                     **{c: float(curve[c]) if c in USES[kind] else None for c in CURVE},
                     **{c: host.get(c) for c in HOST}})
    return rows


def write_catalogue(rows: list[dict], version: str, path: Path) -> None:
    """A catalogue as Parquet, its version in the file's metadata as ``catalogue_version``."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    types = {"src_id": pa.int64(), "field": pa.int64(), "kind": pa.string(), "placement": pa.string()}
    schema = pa.schema([(c, types.get(c, pa.float64())) for c in COLUMNS],
                       metadata={"catalogue_version": version})
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist(rows, schema=schema), path)


def read_catalogue(path: Path) -> tuple[list[dict], str]:
    """A catalogue's rows and its version."""
    import pyarrow.parquet as pq

    table = pq.read_table(path)
    return table.to_pylist(), table.schema.metadata[b"catalogue_version"].decode()
