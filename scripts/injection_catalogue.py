"""Draw a catalogue of step events for ``inject_dataset.py --catalog`` on the sky a set of scored frames covers.

The plan of 2026-12-19 records RAPID as lacking a catalogue generator: this is
it. Given the scored frames (an L2 source root and a stem list) and each frame's
source catalogue (the SOC's ``_cat.parquet`` beside the L2 file, or any table with
its columns ``ra``, ``dec``, ``is_extended``, ``kron_abmag``, ``fluxfrac_radius_50``
in arcseconds), it draws positions detector by detector, since detectors of one
exposure do not overlap and a set has no common footprint to draw in:

- each detector's positions are drawn on its first scored frame (in stem order)
  through that frame's own stored WCS, read from the ASDF tree alone by ranged
  requests, and judged against that frame's source catalogue;
- ``blank``: a pixel uniform inside ``--margin``, kept when no catalogued source is
  within ``--blank-clear`` arcseconds and none brighter than ``--bright-mag`` within
  ``--bright-clear``;
- ``hosted``: an extended catalogued source with ``kron_abmag`` in
  ``--host-mag-range`` and a half-light radius of at least ``--host-min-r50``
  arcseconds, offset from its centre by a uniform fraction of up to
  ``--host-offset-max`` half-light radii in a uniform direction, one event a host;
- every position is at least ``--min-sep`` arcseconds from every other, and is kept
  only where it lies at least ``--margin`` pixels inside every scored frame that
  ``inject_dataset.py`` would place it on (its own ``place``: the stored WCS's
  inverse and the round trip), so no event sits at a detector edge;
- magnitudes are uniform in ``--mag-range``; every event is a step at the bound,
  absent before it and present after: ``mag_ref`` null and ``mag_sci`` the magnitude,
  as the program 1062 catalogue writes an absent source (``change_mag`` the same,
  ``change_sign`` 1).

Each row keeps the scored frames it falls on (``scored_files``, comma-joined stems,
and ``n_scored``), its ``detector``, the distance to the nearest catalogued source,
and for a hosted event its host's position, magnitude, radius and offset. The
generator is seeded by (``--seed``, detector), so a rerun draws the same catalogue.
It prints the counts by kind and magnitude and the opportunities (source-on-frame
pairs) on every scored frame, and exits 1 when any scored frame has none.

    python scripts/injection_catalogue.py --source-root s3://bucket/prefix/ --stems SCORED.txt \\
        --source-catalogs 'DIR/{stem}_cat.parquet' --out catalogue.parquet [--per-detector blank=50,hosted=50] \\
        [--mag-range 21 27] [--seed 20261220] [--margin 100] [--min-sep 5]
"""

from __future__ import annotations

import argparse
import importlib.util
import io
import sys
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path

import numpy as np

_SPEC = importlib.util.spec_from_file_location("inject_dataset", Path(__file__).resolve().parent / "inject_dataset.py")
inject_dataset = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(inject_dataset)

from rapidpipe.foundation.loop import STEM

KINDS = ("blank", "hosted")
KIND_CODE = {"blank": 1, "hosted": 2}
#: The catalogue's columns, in order.
COLUMNS = ("src_id", "ra", "dec", "mag_ref", "mag_sci", "source_type", "change_mag", "change_sign", "detector",
           "scored_files", "n_scored", "nearest_arcsec", "host_ra", "host_dec", "host_mag", "host_r50_arcsec",
           "host_offset_arcsec", "host_offset_over_r50")
#: Attempts per wanted position before a detector is reported short.
TRIES = 200


def tangent(ra, dec, ra0: float, dec0: float) -> np.ndarray:
    """Gnomonic offsets in arcseconds about (ra0, dec0), as an (n, 2) array."""
    ra, dec, ra0, dec0 = (np.radians(np.asarray(v, float)) for v in (ra, dec, ra0, dec0))
    cosc = np.sin(dec0) * np.sin(dec) + np.cos(dec0) * np.cos(dec) * np.cos(ra - ra0)
    xi = np.cos(dec) * np.sin(ra - ra0) / cosc
    eta = (np.cos(dec0) * np.sin(dec) - np.sin(dec0) * np.cos(dec) * np.cos(ra - ra0)) / cosc
    return np.degrees(np.column_stack([np.atleast_1d(xi), np.atleast_1d(eta)])) * 3600


def detector_of(stem: str) -> int:
    return int(STEM.match(stem)["sca"])


def inside(frame: dict, ra, dec, margin: float) -> tuple[np.ndarray, np.ndarray]:
    """Where ``inject_dataset`` places each position on ``frame``, and where it is also ``margin`` pixels inside."""
    x, y, on = inject_dataset.place(frame, ra, dec)
    ny, nx = frame["shape"]
    clear = on & (x >= margin) & (x <= nx - 1 - margin) & (y >= margin) & (y <= ny - 1 - margin)
    return on, clear


def draw_detector(frames: list[dict], catalog, wanted: dict[str, int], rng: np.random.Generator, *,
                  mag_range=(21.0, 27.0), margin=100.0, min_sep=5.0, blank_clear=2.0, bright_mag=16.0,
                  bright_clear=10.0, host_mag_range=(19.0, 24.0), host_min_r50=0.22,
                  host_offset_max=2.0) -> list[dict]:
    """The events of one detector: ``frames`` its scored frames (``stem``, ``shape``, ``to_sky``, ``to_pixel``),
    the first the one drawn on; ``catalog`` that frame's source catalogue (a DataFrame)."""
    from scipy.spatial import cKDTree

    first = frames[0]
    ny, nx = first["shape"]
    ra0, dec0 = (float(np.asarray(v)) for v in first["to_sky"]((nx - 1) / 2, (ny - 1) / 2))
    cat = catalog[np.isfinite(catalog["ra"]) & np.isfinite(catalog["dec"])]
    pos = tangent(cat["ra"], cat["dec"], ra0, dec0)
    every = cKDTree(pos)
    mag = np.asarray(cat["kron_abmag"], float)
    bright = cKDTree(pos[np.isfinite(mag) & (mag < bright_mag)]) if (np.isfinite(mag) & (mag < bright_mag)).any() else None
    taken: list[np.ndarray] = []
    out: list[dict] = []

    def accept(ra: float, dec: float) -> tuple[bool, list[str]]:
        p = tangent(ra, dec, ra0, dec0)[0]
        if taken and np.min(np.hypot(*(np.asarray(taken) - p).T)) < min_sep:
            return False, []
        on_files = []
        for f in frames:
            on, clear = inside(f, [ra], [dec], margin)
            if on[0] and not clear[0]:
                return False, []
            if clear[0]:
                on_files.append(f["stem"])
        if first["stem"] not in on_files:
            return False, []
        taken.append(p)
        return True, on_files

    def row(kind: str, i: int, ra: float, dec: float, on_files: list[str], **extra) -> dict:
        m = float(rng.uniform(*mag_range))
        near = float(every.query(tangent(ra, dec, ra0, dec0)[0])[0]) if len(pos) else float("inf")
        return {"src_id": int(f"{detector_of(first['stem']):02d}{KIND_CODE[kind]}{i:05d}"), "ra": ra, "dec": dec,
                "mag_ref": None, "mag_sci": m, "source_type": kind, "change_mag": m, "change_sign": 1,
                "detector": detector_of(first["stem"]), "scored_files": ",".join(on_files),
                "n_scored": len(on_files), "nearest_arcsec": near,
                **{k: None for k in ("host_ra", "host_dec", "host_mag", "host_r50_arcsec", "host_offset_arcsec",
                                     "host_offset_over_r50")}, **extra}

    n = 0
    for _ in range(TRIES * wanted.get("blank", 0)):
        if n >= wanted.get("blank", 0):
            break
        x, y = rng.uniform(margin, nx - 1 - margin), rng.uniform(margin, ny - 1 - margin)
        ra, dec = (float(np.asarray(v)) for v in first["to_sky"](x, y))
        p = tangent(ra, dec, ra0, dec0)[0]
        if len(pos) and every.query(p)[0] < blank_clear:
            continue
        if bright is not None and bright.query(p)[0] < bright_clear:
            continue
        ok, on_files = accept(ra, dec)
        if ok:
            out.append(row("blank", n, ra, dec, on_files))
            n += 1

    r50 = np.asarray(cat["fluxfrac_radius_50"], float)
    hosts = np.flatnonzero(np.asarray(cat["is_extended"], bool) & (mag >= host_mag_range[0])
                           & (mag <= host_mag_range[1]) & (r50 >= host_min_r50))
    n = 0
    for h in rng.permutation(hosts):
        if n >= wanted.get("hosted", 0):
            break
        frac, angle = rng.uniform(0, host_offset_max), rng.uniform(0, 2 * np.pi)
        off = frac * r50[h]
        hra, hdec = float(cat["ra"].iloc[h]), float(cat["dec"].iloc[h])
        dec = hdec + off * np.sin(angle) / 3600
        ra = hra + off * np.cos(angle) / 3600 / np.cos(np.radians(hdec))
        ok, on_files = accept(ra, dec)
        if ok:
            out.append(row("hosted", n, ra, dec, on_files, host_ra=hra, host_dec=hdec, host_mag=float(mag[h]),
                           host_r50_arcsec=float(r50[h]), host_offset_arcsec=float(off),
                           host_offset_over_r50=float(frac)))
            n += 1
    return out


def opportunities(rows: list[dict], stems: list[str]) -> dict[str, int]:
    """Source-on-frame pairs on every scored frame, zero where none falls."""
    count = dict.fromkeys(stems, 0)
    for r in rows:
        for s in r["scored_files"].split(","):
            if s:
                count[s] += 1
    return count


def summary(rows: list[dict], stems: list[str], wanted: dict[str, int]) -> tuple[str, int]:
    """The counts by kind and magnitude, short detectors and the opportunities per frame, and the exit status."""
    import pandas as pd

    d = pd.DataFrame(rows)
    lines = [f"{len(d)} events on {d['detector'].nunique() if len(d) else 0} detectors"]
    if len(d):
        bins = np.arange(np.floor(d["mag_sci"].min()), np.ceil(d["mag_sci"].max()) + 1)
        table = pd.crosstab(pd.cut(d["mag_sci"], bins, right=False), d["source_type"], margins=True)
        lines.append(table.to_string())
        got = d.groupby(["detector", "source_type"]).size()
        short = [f"{det} {k} {got.get((det, k), 0)}/{n}" for det in sorted(d["detector"].unique())
                 for k, n in wanted.items() if got.get((det, k), 0) < n]
        lines.append("short: " + (", ".join(short) if short else "none"))
    opp = opportunities(rows, stems)
    lines.append(f"opportunities: {sum(opp.values())} on {len(opp)} scored frames, "
                 f"min {min(opp.values()) if opp else 0}, max {max(opp.values()) if opp else 0}")
    lines += [f"  {s} {n}" for s, n in opp.items()]
    zero = [s for s, n in opp.items() if n == 0]
    if zero:
        lines.append(f"FAIL: {len(zero)} scored frames have no opportunity: {', '.join(zero)}")
    return "\n".join(lines), 1 if zero else 0


def read_frame(client, source: str, stem: str) -> dict:
    """One frame's stored WCS and shape from its ASDF tree alone (ranged reads; a local directory or ``s3://``)."""
    import asdf
    import romanisim.wcs

    name = stem + "_cal.asdf"
    if source.startswith("s3://"):
        bucket, prefix = inject_dataset.split(source)
        data, chunk = b"", 1 << 18
        while (end := data.find(inject_dataset.TREE_END)) < 0:
            part = client.get_object(Bucket=bucket, Key=prefix + name,
                                     Range=f"bytes={len(data)}-{len(data) + chunk - 1}")["Body"].read()
            if not part:
                raise ValueError(f"{stem}: no end of the ASDF tree in {len(data)} bytes")
            data += part
            chunk *= 2
    else:
        data = (Path(source) / name).read_bytes()
        end = data.find(inject_dataset.TREE_END)
    with asdf.open(io.BytesIO(data[: end + len(inject_dataset.TREE_END)]), lazy_load=True, memmap=False) as af:
        meta = af.tree["roman"]["meta"]
        wcs = meta["wcs"]
        (x0, x1), (y0, y1) = wcs.bounding_box.bounding_box(order="F")
    shape = (round(y1 - y0), round(x1 - x0))
    gw = romanisim.wcs.GWCS(wcs)
    return {"stem": stem, "shape": shape, "to_sky": lambda x, y: wcs(x, y, with_bounding_box=False),
            "to_pixel": lambda ra, dec: gw.toImage(ra, dec, units="deg")}


def generate(frames: list[dict], catalogs: Callable, wanted: dict[str, int], seed: int, **opts) -> list[dict]:
    """Every detector's events; ``catalogs(stem)`` the source catalogue of the frame drawn on."""
    by_det: dict[int, list[dict]] = defaultdict(list)
    for f in sorted(frames, key=lambda f: f["stem"]):
        by_det[detector_of(f["stem"])].append(f)
    rows = []
    for det, fs in sorted(by_det.items()):
        rows += draw_detector(fs, catalogs(fs[0]["stem"]), wanted, np.random.default_rng([seed, det]), **opts)
    return rows


def write_catalogue(rows: list[dict], path: Path) -> None:
    """The catalogue as Parquet, typed so that an empty host column is still a float."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    floats = ("ra", "dec", "mag_ref", "mag_sci", "change_mag", "nearest_arcsec", "host_ra", "host_dec", "host_mag",
              "host_r50_arcsec", "host_offset_arcsec", "host_offset_over_r50")
    schema = pa.schema([(c, pa.float64() if c in floats else pa.string() if c in ("source_type", "scored_files")
                         else pa.int64()) for c in COLUMNS])
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist(rows, schema=schema), path)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--source-root", required=True, help="the scored frames' L2 prefix, s3:// or a local directory")
    p.add_argument("--stems", type=Path, required=True, help="the scored frames, one stem a line")
    p.add_argument("--source-catalogs", required=True, help="each frame's source catalogue, a path with {stem}")
    p.add_argument("--out", type=Path, required=True, help="the catalogue, Parquet")
    p.add_argument("--per-detector", default="blank=50,hosted=50")
    p.add_argument("--mag-range", type=float, nargs=2, default=(21.0, 27.0))
    p.add_argument("--seed", type=int, default=20261220)
    p.add_argument("--margin", type=float, default=float(inject_dataset.MARGIN))
    p.add_argument("--min-sep", type=float, default=5.0, help="arcsec between events")
    p.add_argument("--blank-clear", type=float, default=2.0, help="arcsec from any catalogued source")
    p.add_argument("--bright-mag", type=float, default=16.0)
    p.add_argument("--bright-clear", type=float, default=10.0, help="arcsec from a source brighter than --bright-mag")
    p.add_argument("--host-mag-range", type=float, nargs=2, default=(19.0, 24.0))
    p.add_argument("--host-min-r50", type=float, default=0.22, help="arcsec")
    p.add_argument("--host-offset-max", type=float, default=2.0, help="in half-light radii")
    a = p.parse_args(argv)

    import boto3
    import pandas as pd

    wanted = {k: int(v) for k, v in (kv.split("=") for kv in a.per_detector.split(","))}
    unknown = set(wanted) - set(KINDS)
    if unknown:
        p.error(f"unknown kind {', '.join(sorted(unknown))}")
    stems = [s.strip() for s in a.stems.read_text().split() if s.strip()]
    source = a.source_root if not a.source_root.startswith("s3://") else a.source_root.rstrip("/") + "/"
    client = boto3.client("s3") if source.startswith("s3://") else None
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(8) as pool:
        frames = list(pool.map(lambda s: read_frame(client, source, s), stems))
    rows = generate(frames, lambda stem: pd.read_parquet(a.source_catalogs.format(stem=stem)), wanted, a.seed,
                    mag_range=tuple(a.mag_range), margin=a.margin, min_sep=a.min_sep, blank_clear=a.blank_clear,
                    bright_mag=a.bright_mag, bright_clear=a.bright_clear, host_mag_range=tuple(a.host_mag_range),
                    host_min_r50=a.host_min_r50, host_offset_max=a.host_offset_max)
    write_catalogue(rows, a.out)
    text, status = summary(rows, stems, wanted)
    print(f"seed {a.seed}, per detector {wanted}, mags {a.mag_range}, margin {a.margin} px, min sep {a.min_sep}\"")
    print(text)
    return status


if __name__ == "__main__":
    sys.exit(main())
