"""Write an injected dataset: constant sources in every epoch after a bound (and, from a catalog, before it).

One-time, outside the pipeline (plan Part 6 rows 13 and 14, Ben 2026-10-22:
injection outside the pipeline as a dataset): the pipeline never sees this
script, only a source root whose files carry sources a truth table names.
For a selection of an L2 source root (``--filter``, ``--scas``,
``--pointings``, ``--programs``, the loop's grammar; the SOC's public ``l2/`` or a flat
private prefix such as flight program 1049's, read with the caller's
credentials either way), every file whose exposure starts after
``--bound-mjd`` (``meta.exposure.start_time``, read from the file's own
ASDF header by ranged requests, not the whole file) gets constant
sources by dev's ``inject_variable_stars_into_l2`` as it stands
(``scripts/rapid_l2_injections.py``, its CLI's ``fix_wcs=False``); every
file before the bound is copied byte for byte. Each goes to
``<dest>l2/<stem>_cal.asdf``, the name and the file's ``meta`` unchanged, so
the intake reads it as it reads the source root; nothing else goes under
``l2/`` (the loop lists the whole prefix).

The catalog, per pointing and SCA (visit, exposure, SCA): ``--per-image``
positions uniform in pixels with a 100-pixel margin, through the earliest
injected file's own stored WCS to RA/Dec, and AB magnitudes uniform in
``--mag-range``, drawn from a generator seeded by (``--seed``, visit,
exposure, SCA), so a rerun draws the same catalog and the same source sits
at the same sky position in every later epoch of its pointing (each file
places it through its own stored WCS, as dev's function does). The catalog
is dev's JSON shape, ``sinusoidal`` with ``amplitude`` 0 (dev has no
constant type; a zero-amplitude sinusoid is one).

``--catalog`` replaces the drawn catalog with a local Parquet of sources
(``src_id``, ``ra``, ``dec``, ``mag_ref``, ``mag_sci``; any other column,
such as a source's ``source_type`` or its host's, is carried to the truth as it
is), and the epochs before the bound, the reference's, are injected too:
a file before the bound gets each source with a ``mag_ref``, a file after
it each source with a ``mag_sci``, a null magnitude meaning none in that
epoch, placed through the file's own stored WCS. A variable star is a row
with both (a fade when ``mag_sci`` is the fainter), a transient a row with
``mag_sci`` alone and a source gone by the science epochs a row with
``mag_ref`` alone. A file none of the catalog's sources falls on is copied
byte for byte. A position is placed only where the stored WCS's forward
transform at its pixel returns it to within ``ROUND_TRIP_ARCSEC``: the
inverse folds positions 0.6 to 1 degree off the image back onto it, and
datasets injected before this check (``flight-1062-inj2``) carry such
rows. The catalog is refused when a required column is missing, a
``src_id`` repeats or a row has neither magnitude; ``--per-image`` and
``--mag-range`` are not used.

The truth table, one row per source per injected epoch (``src_id, ra, dec,
x, y, mag_ab, dnps, zp, exposure, sca, fid, mjd, dataset``; ``exposure`` the
exposure's name, the stem without its detector and ``_cal``, which
``completeness.py`` maps to the run's ``expid`` through ``exposure_ids``;
``x``, ``y`` the zero-based pixel the file's stored WCS gives, where the
source was rendered; ``dnps`` the injected DN/s from the file's own
photometric zero point ``zp``), is written to ``--truth`` and uploaded once
to ``<dest>catalog/<its file name>``, never rewritten; ``completeness.py``
reads every file there. Each file's injection noise is seeded from
``--seed``, the SHA-256 digest of the exposure's name and the SCA, so a new
injection differs from one made under the packed id of the time before the
serial (the footprint already written, ``r00342-inj1``, is not rewritten
and its truth still carries packed ids, which ``completeness.py`` reads
through its legacy mapping).

Writes are one ``put-object`` per object with ``If-None-Match: *`` (the
inputs bucket's policy refuses anything else): an object already there is
skipped and reported, never overwritten. ``--dry-run`` lists what would be
injected, copied and skipped and writes nothing. Prints one line per file
(stem, injected|copied|skipped, seconds) and a summary.

    python scripts/inject_dataset.py --source-root s3://.../l2/ --filter F146 --scas 8 \\
        --pointings 001_0001 [--programs 342] --bound-mjd 61591.4056 --dest s3://bucket/prefix/r00342-inj0/ \\
        --dataset r00342-inj0 --truth DIR/truth-sca8.parquet [--seed 20261024] [--per-image 200] \\
        [--mag-range 21 27] [--workers 8] [--epsf-library TEMPLATE] [--catalog SOURCES.parquet] [--dry-run]

The sources are drawn with the file's own CRDS ePSF unless ``--epsf-library``
names an empirical ePSF library: a filename template, a local path or an
``s3://`` URI, whose ``FILTER`` becomes the file's filter in lower case
(``f146``) and ``SCAID`` its zero-padded SCA, one oversampled stamp per filter
and SCA, constant across the SCA (dev's ``modules/fake_src/library_epsf.py``,
``scripts/library_epsf.py`` here). A missing library file is an error, never a
fall back to CRDS. The truth table's ``psf`` column records which: ``crds`` or
the template.

The CRDS server and cache come from ``CRDS_SERVER_URL`` (default the public
Roman server) and ``CRDS_PATH`` (default ``$TMPDIR/inject-dataset/crds``);
``CRDS_CONTEXT`` is pinned per file to the file's own
``meta.ref_file.crds.context``, so the ePSF and gain are the file's own
references; the first two are set before any import, since crds reads them
when it is first imported. Working files go under ``--work`` (default ``$TMPDIR``), one
file's input and output at a time per worker, removed after the upload.
"""

from __future__ import annotations

import argparse
import functools
import io
import json
import os
import sys
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any, Callable

CRDS_SERVER = "https://roman-crds.stsci.edu"
os.environ.setdefault("CRDS_SERVER_URL", CRDS_SERVER)
os.environ.setdefault("CRDS_PATH", str(Path(os.environ.get("TMPDIR", ".")) / "inject-dataset" / "crds"))

import hashlib  # noqa: E402 - after the CRDS environment
import numpy as np  # noqa: E402

from rapidpipe.foundation.loop import STEM, Selection, list_stems, stem_ids  # noqa: E402
from rapidpipe.stages.intake import FIDS  # noqa: E402
from rapidpipe.products import storage  # noqa: E402

#: Pixels kept clear of the edge when drawing positions (the packet stamp is 129 px).
MARGIN = 100
#: Dev's on-image test keeps a source within this many pixels outside the image.
DEV_EDGE = 50.0
#: A position is placed only where the stored WCS's forward transform at its pixel returns it to within this
#: many arcseconds (about a pixel): the inverse folds positions 0.6 to 1 degree off the image back onto it.
ROUND_TRIP_ARCSEC = 0.1
#: The intake's filter names by the stem's ``fNNN``.
FILTER_NAMES = {"f062": "R062", "f087": "Z087", "f106": "Y106", "f129": "J129", "f146": "W146",
                "f158": "H158", "f184": "F184", "f213": "K213"}
TRUTH_COLUMNS = ("src_id", "ra", "dec", "x", "y", "mag_ab", "dnps", "zp", "exposure", "sca", "fid",
                 "mjd", "dataset", "psf")
#: A ``--catalog``'s magnitude columns: before the bound (the reference's epochs) and after it.
CATALOG_MAGS = ("mag_ref", "mag_sci")
#: A ``--catalog``'s required columns; any other column is carried to the truth as it is.
CATALOG_COLUMNS = ("src_id", "ra", "dec") + CATALOG_MAGS


def split(url: str) -> tuple[str, str]:
    bucket, _, prefix = url.removeprefix("s3://").partition("/")
    return bucket, prefix


def pointing_key(stem: str) -> tuple[int, int, int]:
    """(visit, exposure, SCA): the catalog's unit."""
    m = STEM.match(stem)
    return int(m["visit"]), int(m["exposure"]), int(m["sca"])


def draw_catalog(seed: int, key: tuple[int, int, int], n: int, mag_range: tuple[float, float],
                 shape: tuple[int, int], to_sky: Callable) -> list[dict]:
    """``n`` sources for one pointing and SCA: pixels uniform inside the margin, through ``to_sky``
    (the earliest injected file's stored WCS, zero-based) to RA/Dec, magnitudes uniform in the range."""
    visit, exposure, sca = key
    rng = np.random.default_rng([seed, visit, exposure, sca])
    ny, nx = shape
    x = rng.uniform(MARGIN, nx - 1 - MARGIN, n)
    y = rng.uniform(MARGIN, ny - 1 - MARGIN, n)
    mag = rng.uniform(mag_range[0], mag_range[1], n)
    ra, dec = to_sky(x, y)
    return [{"src_id": int(f"{visit:03d}{exposure:04d}{sca:02d}{i:04d}"), "ra": float(r), "dec": float(d),
             "mag": float(m)} for i, (r, d, m) in enumerate(zip(np.atleast_1d(ra), np.atleast_1d(dec), mag))]


def catalog_json(sources: list[dict]) -> dict:
    """Dev's injection catalog JSON for constant sources (a sinusoid of amplitude 0)."""
    return {str(s["src_id"]): {"type": "sinusoidal", "ra": s["ra"], "dec": s["dec"],
                               "parameters": {"period": 10.0, "amplitude": 0.0, "magnitude": s["mag"],
                                              "phase": 0.0}}
            for s in sources}


def place(image: dict, ra, dec) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The zero-based pixels ``image``'s ``to_pixel`` gives RA/Dec and which of them are placed: within
    ``DEV_EDGE`` of the image and returned by its ``to_sky`` to within ``ROUND_TRIP_ARCSEC`` of the position.
    The round trip drops the positions far off the image that the inverse folds back onto it."""
    ra, dec = np.atleast_1d(np.asarray(ra, float)), np.atleast_1d(np.asarray(dec, float))
    x, y = (np.atleast_1d(np.asarray(v, float)) for v in image["to_pixel"](ra, dec))
    ny, nx = image["shape"]
    on = (np.isfinite(x) & np.isfinite(y) & (x >= -DEV_EDGE) & (x < nx + DEV_EDGE)
          & (y >= -DEV_EDGE) & (y < ny + DEV_EDGE))
    if on.any():
        ra2, dec2 = (np.radians(np.atleast_1d(np.asarray(v, float))) for v in image["to_sky"](x[on], y[on]))
        ra1, dec1 = np.radians(ra[on]), np.radians(dec[on])
        hav = np.sin((dec2 - dec1) / 2) ** 2 + np.cos(dec1) * np.cos(dec2) * np.sin((ra2 - ra1) / 2) ** 2
        sep = np.degrees(2 * np.arcsin(np.sqrt(np.clip(hav, 0, 1)))) * 3600
        on[np.flatnonzero(on)[~(sep <= ROUND_TRIP_ARCSEC)]] = False
    return x, y, on


def truth_rows(sources: list[dict], image: dict, dataset: str, psf: str = "crds",
               extras: tuple[str, ...] = ()) -> list[dict]:
    """One row per source dev's function places on ``image`` (its ``to_pixel``, ``shape``, ``mjd``,
    ``zp``, ``exposure``, ``sca``, ``fid``); ``psf`` the ePSF it was drawn with, ``crds`` or the library's
    template; ``extras`` the source's own columns carried through (a ``--catalog``'s ``source_type`` and the
    like)."""
    x, y, on = place(image, [s["ra"] for s in sources], [s["dec"] for s in sources])
    rows = []
    for s, xi, yi, keep in zip(sources, x, y, on):
        if not keep:
            continue
        rows.append({"src_id": s["src_id"], "ra": s["ra"], "dec": s["dec"], "x": float(xi), "y": float(yi),
                     "mag_ab": s["mag"], "dnps": float(10 ** (-0.4 * (s["mag"] - image["zp"]))),
                     "zp": image["zp"], "exposure": image["exposure"], "sca": image["sca"], "fid": image["fid"],
                     "mjd": image["mjd"], "dataset": dataset, "psf": psf,
                     **{k: s[k] for k in extras}})
    return rows


def catalog_sources(catalog: list[dict], epoch: str, image: dict) -> list[dict]:
    """The rows of a ``--catalog`` with a magnitude in ``epoch`` (``mag_ref`` or ``mag_sci``) that dev's
    function places on ``image``, as ``draw_catalog``'s sources (``mag`` the epoch's) with the rest of
    each row's columns."""
    rows = [c for c in catalog if c[epoch] is not None and np.isfinite(c[epoch])]
    if not rows:
        return []
    _, _, on = place(image, [c["ra"] for c in rows], [c["dec"] for c in rows])
    return [{**{k: v for k, v in c.items() if k not in CATALOG_MAGS}, "mag": float(c[epoch])}
            for c, keep in zip(rows, on) if keep]


def file_seed(seed: int, stem: str) -> int:
    """The injection's noise seed for one file, from ``--seed``, the SHA-256 digest of the exposure's name and
    the SCA."""
    digest = int.from_bytes(hashlib.sha256(stem_ids(stem)["name"].encode()).digest(), "big")
    return int(np.random.SeedSequence([seed, digest, pointing_key(stem)[2]]).generate_state(1)[0])


def put_once(client, url: str, body: Any) -> bool:
    """One ``put-object`` with ``If-None-Match: *``; False when the object already exists."""
    bucket, key = split(url)
    try:
        client.put_object(Bucket=bucket, Key=key, Body=body, IfNoneMatch="*", ChecksumAlgorithm="SHA256")
    except Exception as exc:  # noqa: BLE001 - ClientError-shaped
        if storage.client_error_code(exc) in ("PreconditionFailed", "412"):
            return False
        raise
    return True


def open_image(path: Path, stem: str) -> dict:
    """The stored WCS, shape, start MJD, zero point and keys of one L2 file (the real reader)."""
    import roman_datamodels as rdm
    import romanisim.wcs

    dm = rdm.open(path)
    wcs = romanisim.wcs.GWCS(dm.meta.wcs)
    phot = dm.meta.photometry
    zp = -2.5 * np.log10(float(phot.conversion_megajanskys) * 1e6 * float(phot.pixel_area) / 3631.0)
    image = {"shape": tuple(dm.data.shape), "mjd": float(dm.meta.exposure.start_time.mjd), "zp": float(zp),
             "context": str(dm.meta.ref_file.crds.context),
             "to_sky": lambda x, y: dm.meta.wcs(x, y, with_bounding_box=False),
             "to_pixel": lambda ra, dec: wcs.toImage(ra, dec, units="deg")}
    return keyed(image, stem)


def keyed(image: dict, stem: str) -> dict:
    """``image`` with the stem's keys: the exposure's name, the SCA and the fid."""
    m = STEM.match(stem)
    return {**image, "exposure": stem_ids(stem)["name"], "sca": int(m["sca"]), "fid": FIDS[FILTER_NAMES[m["filter"]]]}


def inject_file(path: Path, list_file: Path, out: Path, seed: int, context: str,
                epsf_library: str | None = None) -> None:
    """Dev's injection, its CRDS context pinned to the file's own; the CRDS ePSF unless ``epsf_library``
    names a library template."""
    os.environ["CRDS_CONTEXT"] = context
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import rapid_l2_injections  # noqa: E402 - the copy of dev's module beside this script

    rapid_l2_injections.inject_variable_stars_into_l2(str(path), str(list_file), str(out), fix_wcs=False,
                                                      seed=seed, epsf_library=epsf_library)


def process_pointing(stems: list[str], actions: dict[str, str], ctx: dict) -> tuple[list[str], list[dict]]:
    """Copy and inject one pointing and SCA's files; its report lines and truth rows.

    ``ctx``: ``source``/``dest`` (``s3://`` prefixes), ``source_client``, ``dest_client``,
    ``existing`` (names already under ``dest``'s ``l2/``), ``work``, ``seed``, ``per_image``,
    ``mag_range``, ``dataset``, ``epsf_library`` (optional; None draws with CRDS), and the readers
    ``open_image`` and ``inject``.
    """
    lines, rows = [], []
    src_bucket, src_prefix = split(ctx["source"])
    work = Path(ctx["work"])
    work.mkdir(parents=True, exist_ok=True)

    def fetch(stem: str) -> Path:
        path = work / f"{stem}_cal.asdf"
        body = ctx["source_client"].get_object(Bucket=src_bucket, Key=src_prefix + stem + "_cal.asdf")["Body"]
        path.write_bytes(body.read())
        return path

    for stem in [s for s in stems if actions[s] == "copy"]:
        t0 = time.perf_counter()
        name = stem + "_cal.asdf"
        if name in ctx["existing"]:
            lines.append(f"{stem} skipped 0.0")
            continue
        body = ctx["source_client"].get_object(Bucket=src_bucket, Key=src_prefix + name)["Body"].read()
        done = put_once(ctx["dest_client"], ctx["dest"] + "l2/" + name, body)
        lines.append(f"{stem} {'copied' if done else 'skipped'} {time.perf_counter() - t0:.1f}")

    if ctx.get("catalog") is not None:
        return _process_catalog(stems, actions, ctx, fetch, lines)
    inject = [s for s in stems if actions[s] == "inject"]
    todo = [s for s in inject if s + "_cal.asdf" not in ctx["existing"]]
    lines += [f"{s} skipped 0.0" for s in inject if s not in todo]
    if not todo:
        return lines, rows
    first = inject[0]
    t0 = time.perf_counter()
    path = fetch(first)
    image = ctx["open_image"](path, first)
    sources = draw_catalog(ctx["seed"], pointing_key(first), ctx["per_image"], ctx["mag_range"],
                           image["shape"], image["to_sky"])
    list_file = work / f"{first}.list"
    catalog_file = work / f"{first}.json"
    catalog_file.write_text(json.dumps(catalog_json(sources)))
    list_file.write_text(str(catalog_file) + "\n")
    for stem in todo:
        if stem != first:
            t0 = time.perf_counter()
            path.unlink()
            path = fetch(stem)
            image = ctx["open_image"](path, stem)
        out = work / f"{stem}_injected_cal.asdf"
        ctx["inject"](path, list_file, out, file_seed(ctx["seed"], stem), image["context"])
        with out.open("rb") as body:
            done = put_once(ctx["dest_client"], ctx["dest"] + "l2/" + stem + "_cal.asdf", body)
        out.unlink()
        if done:
            rows += truth_rows(sources, image, ctx["dataset"], ctx.get("epsf_library") or "crds")
        lines.append(f"{stem} {'injected' if done else 'skipped'} {time.perf_counter() - t0:.1f}")
    path.unlink()
    for f in (list_file, catalog_file):
        f.unlink()
    return lines, rows


def _process_catalog(stems: list[str], actions: dict[str, str], ctx: dict, fetch: Callable,
                     lines: list[str]) -> tuple[list[str], list[dict]]:
    """``process_pointing`` under a ``--catalog`` (``ctx['catalog']``, its rows; ``ctx['extras']``,
    the columns carried to the truth): each file gets the rows its epoch has a magnitude for,
    ``mag_ref`` before the bound and ``mag_sci`` after it, placed through the file's own stored WCS;
    a file none of them falls on is copied byte for byte."""
    rows = []
    work = Path(ctx["work"])
    for stem in [s for s in stems if actions[s] in ("reference", "inject")]:
        t0 = time.perf_counter()
        name = stem + "_cal.asdf"
        if name in ctx["existing"]:
            lines.append(f"{stem} skipped 0.0")
            continue
        path = fetch(stem)
        image = ctx["open_image"](path, stem)
        epoch = "mag_ref" if actions[stem] == "reference" else "mag_sci"
        sources = catalog_sources(ctx["catalog"], epoch, image)
        if not sources:
            done = put_once(ctx["dest_client"], ctx["dest"] + "l2/" + name, path.read_bytes())
            path.unlink()
            lines.append(f"{stem} {'copied' if done else 'skipped'} {time.perf_counter() - t0:.1f}")
            continue
        list_file, catalog_file = work / f"{stem}.list", work / f"{stem}.json"
        catalog_file.write_text(json.dumps(catalog_json(sources)))
        list_file.write_text(str(catalog_file) + "\n")
        out = work / f"{stem}_injected_cal.asdf"
        ctx["inject"](path, list_file, out, file_seed(ctx["seed"], stem), image["context"])
        with out.open("rb") as body:
            done = put_once(ctx["dest_client"], ctx["dest"] + "l2/" + name, body)
        if done:
            rows += truth_rows(sources, image, ctx["dataset"], ctx.get("epsf_library") or "crds",
                               ctx.get("extras", ()))
        for f in (path, out, list_file, catalog_file):
            f.unlink()
        lines.append(f"{stem} {'injected' if done else 'skipped'} {time.perf_counter() - t0:.1f}")
    return lines, rows


def read_catalog(path: Path) -> tuple[list[dict], tuple[str, ...], Any]:
    """A ``--catalog`` Parquet: its rows, its columns beyond ``CATALOG_COLUMNS`` (carried to the truth)
    and its schema. Refuses a missing required column, a column the truth writes itself (``x``, ``mjd``
    and the rest of ``TRUTH_COLUMNS``), a repeated ``src_id`` and a row with neither magnitude."""
    import pyarrow.parquet as pq

    table = pq.read_table(path)
    missing = [c for c in CATALOG_COLUMNS if c not in table.column_names]
    if missing:
        raise ValueError(f"{path}: no column {', '.join(missing)}")
    clash = [c for c in table.column_names if c in TRUTH_COLUMNS and c not in CATALOG_COLUMNS]
    if clash:
        raise ValueError(f"{path}: column {', '.join(clash)} is the truth's own")
    rows = table.to_pylist()
    ids = [r["src_id"] for r in rows]
    if len(set(ids)) != len(ids):
        raise ValueError(f"{path}: src_id repeated")
    empty = [r["src_id"] for r in rows if not any(r[m] is not None and np.isfinite(r[m]) for m in CATALOG_MAGS)]
    if empty:
        raise ValueError(f"{path}: {len(empty)} rows with neither mag_ref nor mag_sci, first src_id {empty[0]}")
    extras = tuple(c for c in table.column_names if c not in CATALOG_COLUMNS)
    return rows, extras, table.schema


#: The YAML tree's end-of-document marker; the binary blocks follow it.
TREE_END = b"\n...\n"


def header_mjd(client, source: str, stem: str, chunk: int = 1 << 20) -> float:
    """The exposure's start MJD from the file's own ASDF tree, read by ranged requests until the
    tree ends (the SOC's 54 KB, flight 1049's 1.99 MB, not the 200 MB file; flight files have no
    ``_wcs.asdf`` sidecar). The tree is read raw (its arrays' blocks are not there); the start time
    is the ``time`` tag's ISO string, UTC."""
    import asdf
    from astropy.time import Time

    bucket, prefix = split(source)
    data = b""
    while (end := data.find(TREE_END)) < 0:
        part = client.get_object(Bucket=bucket, Key=prefix + stem + "_cal.asdf",
                                 Range=f"bytes={len(data)}-{len(data) + chunk - 1}")["Body"].read()
        if not part:
            raise ValueError(f"{stem}: no end of the ASDF tree in {len(data)} bytes")
        data += part
        chunk *= 2
    with asdf.open(io.BytesIO(data[: end + len(TREE_END)]), lazy_load=True, memmap=False,
                   _force_raw_types=True) as af:
        return float(Time(str(af.tree["roman"]["meta"]["exposure"]["start_time"])).mjd)


def plan(stems: list[str], mjds: dict[str, float], bound: float,
         reference: bool = False) -> tuple[dict, dict]:
    """Each stem's action (``inject`` after the bound; before it ``reference`` under a catalog, which
    injects the reference's epochs too, else ``copy``) and the stems per pointing and SCA, in start order."""
    actions = {s: ("inject" if mjds[s] > bound else "reference" if reference else "copy") for s in stems}
    groups: dict[tuple, list[str]] = defaultdict(list)
    for s in sorted(stems, key=lambda s: mjds[s]):
        groups[pointing_key(s)].append(s)
    return actions, dict(groups)


def _worker(args: tuple) -> tuple[list[str], list[dict]]:
    stems, actions, ctx = args
    import boto3

    client = boto3.client("s3")
    ctx = {**ctx, "source_client": client, "dest_client": client, "open_image": open_image,
           "inject": functools.partial(inject_file, epsf_library=ctx.get("epsf_library"))}
    return process_pointing(stems, actions, ctx)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--source-root", required=True, help="the L2 prefix, s3://bucket/prefix/")
    p.add_argument("--filter", required=True)
    p.add_argument("--scas", required=True, help="comma-separated")
    p.add_argument("--pointings", required=True, help="VVV_EEEE,... or all")
    p.add_argument("--programs", default="all",
                   help="program numbers, comma-separated, or all; a root holding several programs' files "
                        "(flight's) otherwise copies the others' files into the dataset")
    p.add_argument("--bound-mjd", type=float, required=True)
    p.add_argument("--dest", required=True, help="the dataset's prefix, s3://bucket/prefix/; l2/ and catalog/ under it")
    p.add_argument("--dataset", required=True)
    p.add_argument("--truth", type=Path, required=True, help="local Parquet; uploaded as <dest>catalog/<its name>")
    p.add_argument("--seed", type=int, default=20261024)
    p.add_argument("--per-image", type=int, default=200)
    p.add_argument("--mag-range", type=float, nargs=2, default=(21.0, 27.0))
    p.add_argument("--workers", type=int, default=8)
    p.add_argument("--epsf-library", default=None,
                   help="empirical ePSF library template (FILTER, SCAID); default the file's CRDS ePSF")
    p.add_argument("--catalog", type=Path, default=None,
                   help="local Parquet of the sources (src_id, ra, dec, mag_ref, mag_sci, any other columns); "
                        "replaces the drawn catalog, --per-image and --mag-range unused")
    p.add_argument("--work", type=Path, default=Path(os.environ.get("TMPDIR", ".")) / "inject-dataset")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args(argv)
    source = a.source_root.rstrip("/") + "/"
    dest = a.dest.rstrip("/") + "/"

    import boto3
    import pyarrow as pa
    import pyarrow.parquet as pq

    catalog, extras, catalog_schema = read_catalog(a.catalog) if a.catalog else (None, (), None)
    t_start = time.perf_counter()
    signed = boto3.client("s3")
    selection = Selection.parse(a.filter, a.scas, a.pointings, programs=a.programs)
    stems = sorted(s for s in list_stems(signed, source, selection) if selection.admits_stem(s))
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(16) as pool:
        mjds = dict(zip(stems, pool.map(lambda s: header_mjd(signed, source, s), stems)))
    actions, groups = plan(stems, mjds, a.bound_mjd, reference=catalog is not None)
    bucket, prefix = split(dest + "l2/")
    existing = {item["Key"].rsplit("/", 1)[-1]
                for page in signed.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix)
                for item in page.get("Contents", [])}
    n_inject = sum(1 for s in stems if actions[s] == "inject")
    n_reference = sum(1 for s in stems if actions[s] == "reference")
    print(f"selection {selection.summary()}: {len(stems)} files, {n_inject} to inject, "
          f"{n_reference} reference epochs to inject, {len(stems) - n_inject - n_reference} to copy, "
          f"{sum(1 for s in stems if s + '_cal.asdf' in existing)} already under {dest}l2/, "
          f"{len(groups)} pointings x SCAs, ePSF {a.epsf_library or 'crds'}, "
          f"catalog {f'{a.catalog} ({len(catalog)} sources)' if catalog else 'drawn'}", flush=True)
    if a.dry_run:
        for s in stems:
            state = "skip" if s + "_cal.asdf" in existing else actions[s]
            print(f"{s} {state} mjd {mjds[s]:.5f}")
        return 0

    ctx = {"source": source, "dest": dest, "existing": existing, "seed": a.seed, "per_image": a.per_image,
           "mag_range": tuple(a.mag_range), "dataset": a.dataset, "epsf_library": a.epsf_library,
           "catalog": catalog, "extras": extras}
    jobs = [(g, {s: actions[s] for s in g}, {**ctx, "work": str(a.work / f"{k[0]:03d}_{k[1]:04d}_{k[2]:02d}")})
            for k, g in sorted(groups.items())]
    counts, rows = defaultdict(int), []
    with ProcessPoolExecutor(a.workers) as pool:
        for lines, got in pool.map(_worker, jobs):
            for line in lines:
                print(line, flush=True)
                counts[line.split()[1]] += 1
            rows += got
    a.truth.parent.mkdir(parents=True, exist_ok=True)
    table = pa.Table.from_pylist(rows, schema=pa.schema(
        [(c, pa.string() if c in ("dataset", "exposure", "psf") else pa.int64() if c in ("src_id", "sca", "fid")
          else pa.float64()) for c in TRUTH_COLUMNS]
        + [catalog_schema.field(c) for c in extras]))
    pq.write_table(table, a.truth)
    with a.truth.open("rb") as body:
        uploaded = bool(rows) and put_once(signed, dest + "catalog/" + a.truth.name, body)
    print(f"summary: {dict(counts)}, {len(rows)} truth rows to {a.truth}"
          f" ({'uploaded to ' + dest + 'catalog/' + a.truth.name if uploaded else 'not uploaded'}),"
          f" {time.perf_counter() - t_start:.0f} s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
