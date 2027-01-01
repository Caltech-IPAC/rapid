"""Score an injected run against its truth: ``rapidpipe.science.injection.score``, given the run's rows.

Outside the pipeline, like ``validate_run.py``: it reads the database, the truth and the run's files, and writes
nothing but its own two tables. What an opportunity, a control and an outcome are, and what the columns hold, is
the package's to say, and how a run's rows are read is ``rapidpipe.vpo.run_rows``'s; this script gives it a whole run,
where the duty ``injected-score`` scores a label's pairs of images one at a time.

The truth is every Parquet under the dataset's ``catalog/`` prefix (the run's ``[intake] source_root`` with its
last component, ``l2/``, replaced), or ``--truth``. Among those files the one without a time (``mjd``) is the
catalogue, from which every flux is evaluated; ``--catalogue`` names it instead. A truth of constant sources
drawn without a catalogue (``socsims_truth.py``, the injected HLWAS footprint) is scored from its own
magnitudes, its sources' ``kind`` ``unstated``. A truth row names its epoch by the exposure's name, matched to
the run's ``expid`` through ``exposure_ids`` of the run's dataset, or by a packed id (:func:`legacy_ids`).

For an opportunity without a source, the
difference's published SExtractor catalogs say whether it was listed before the cuts, and the difference image
whether its pixel is masked; where a file is gone the outcome is ``unknown``.

The truth is moved by ``[intake] crpix_shift`` ``(sx, sy)``, which intake adds to CRPIX: the pipeline's position
of the pixel ``(x, y)`` a source was rendered at is the stored WCS at ``(x - sx, y - sy)``, that WCS fitted to
the epoch's truth rows (``score.corrected_positions``).

Usage::

    python scripts/completeness.py --run N [--twin M] [--truth F.parquet ...] [--catalogue F.parquet]
        [--radius 0.3] [--expids E,E,...] [--out DIR]

``--twin`` is the run of the same images as delivered: it gives each image's false alerts and the cuts on the
real-bogus score that leave it 10 and 100 alerts an image. ``--expids``, the run's own ids, keeps to those
exposures, the twin's of the same names with them. Writes ``opportunities.parquet`` and ``images.parquet`` under
``--out`` (default ``$TMPDIR/completeness-<run>``) and prints the summary by kind and expected change.
"""

from __future__ import annotations

import argparse
import re
import sys
import tempfile
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

from rapidpipe.science.injection import score
from rapidpipe.science.injection.score import corrected_positions
from rapidpipe.vpo.run_rows import FILE_READS, _client, alerts, detections, inspector, load  # noqa: F401 (the sibling scripts read through this one)

#: A SOC exposure name, with the digits a packed id is made of (pass, observation, visit, exposure);
#: program, plan and segment are the ``\d`` runs it skips.
SOC_NAME = re.compile(r"r\d{5}\d{2}(?P<pass>\d{3})\d{3}(?P<observation>\d{3})(?P<visit>\d{3})_(?P<exposure>\d{4})$")


def legacy_ids(names: dict[str, int], packed: set[int]) -> dict[int, int]:
    """Each packed id of a truth with no exposure names, mapped to the run's id of the one exposure
    it names: the packing, ``pass * 10**6 + observation * 10**4 + visit * 10**2 + exposure``, of
    every SOC exposure name of the dataset (``names``, name to id), used only to read such a truth.

    A packed id that two of the dataset's exposures pack to (two execution plans, two programs) names
    the one stored under that very id, as a database brought forward by
    ``database/2026-11-20-exposure-ids.sql`` stores some. When none or
    more than one is, it names neither: ``ValueError``, naming them, and nothing is mapped by guess. One
    that no exposure packs to is absent, and its truth rows are unprocessed.
    """
    by: dict[int, list[str]] = defaultdict(list)
    for name in names:
        if (m := SOC_NAME.match(name)) is not None:
            by[int(m["pass"]) * 10**6 + int(m["observation"]) * 10**4 + int(m["visit"]) * 10**2
               + int(m["exposure"])].append(name)
    for packed_id in sorted(packed):
        kept = [n for n in by.get(packed_id, ()) if names[n] == packed_id]
        if len(by.get(packed_id, ())) > 1 and len(kept) == 1:
            by[packed_id] = kept
        if len(by.get(packed_id, ())) > 1:
            raise ValueError(f"packed expid {packed_id} of the truth names {len(by[packed_id])} exposures of the"
                             f" dataset, {', '.join(sorted(by[packed_id]))}: a truth written with packed ids"
                             " cannot say which it meant; write it with exposure names")
    return {packed_id: names[found[0]] for packed_id, found in by.items() if packed_id in packed}


def truth_ids(truth: pd.DataFrame, names: dict[str, int]) -> pd.DataFrame:
    """The truth with its epochs keyed by the run's ids: ``exposure``, the row's own key as text (the
    exposure's name, or the packed id of a truth without names), and ``expid``, the run's id
    for it through ``names`` (``exposure_ids`` of the run's dataset, name to id) or the packing,
    ``NA`` where the dataset has no exposure for it."""
    truth = truth.copy()
    if "exposure" in truth.columns:
        mapping = {str(name): expid for name, expid in names.items()}
        truth["exposure"] = truth["exposure"].astype(str)
    else:
        packed = truth["expid"].astype(int)
        mapping = {str(k): v for k, v in legacy_ids(names, set(packed)).items()}
        truth["exposure"] = packed.astype(str)
    truth["expid"] = truth["exposure"].map(mapping).astype("Int64")
    return truth


def read_truth(files: list[str], names: dict[str, int]) -> tuple[pd.DataFrame, pd.DataFrame | None]:
    """The truth of ``files``, keyed by the run's ids (:func:`truth_ids`, each file on its own, so that one with
    packed ids may stand beside one with names), and the catalogue among them, the file with no ``mjd``."""
    from rapidpipe.foundation.published import read_file

    files = [str(f) if "://" in str(f) else Path(f).resolve().as_uri() for f in files]
    client = _client(files)
    with ThreadPoolExecutor(FILE_READS) as pool:
        tables = list(pool.map(lambda f: read_file(f, client=client).to_pandas(), files))
    catalogues = [t for t in tables if "mjd" not in t]
    if len(catalogues) > 1 or len(catalogues) == len(tables):
        raise ValueError(f"{len(files)} files hold {len(catalogues)} catalogues: name the truth and its catalogue")
    truth = pd.concat([truth_ids(t, names) for t in tables if "mjd" in t and len(t)], ignore_index=True)
    return truth, catalogues[0] if catalogues else None


def truth_files(intake: dict, truth: list | None = None) -> list[str]:
    """The Parquet files of the truth: ``truth`` when given, else every one under the dataset's ``catalog/``
    prefix (the run's ``[intake] source_root`` with its last component, ``l2/``, replaced, or beside the files of
    a flat root); none for a dataset that was not injected."""
    if truth:
        return [str(f) for f in truth]
    from rapidpipe.products import storage

    root = intake["source_root"].rstrip("/")
    catalog = (root.rsplit("/", 1)[0] if root.endswith("/l2") else root) + "/catalog/"
    bucket, _, prefix = catalog.removeprefix("s3://").partition("/")
    pages = storage.s3_client().get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix)
    return [f"s3://{bucket}/{o['Key']}" for page in pages for o in page.get("Contents", [])
            if o["Key"].endswith(".parquet")]


def measure(run: dict, files: list[str], radius: float = 0.3, twin: dict | None = None, with_files: bool = True,
            epochs: set[tuple[str, int]] | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The package's two tables of ``run`` (:func:`load`) against the truth of ``files``; without
    ``with_files``, a source not found is ``unknown`` and no image is read. ``epochs`` keeps to those
    (exposure name, SCA)."""
    truth, catalogue = read_truth(files, run["names"])
    truth = corrected_positions(truth, tuple(run["settings"]["intake"].get("crpix_shift", (0.0, 0.0))))
    names = {e: n for n, e in run["names"].items()}
    truth["exposure"] = truth["expid"].map(names).fillna(truth["exposure"])
    if epochs is not None:
        def kept(t):
            return t[[k in epochs for k in zip(t["exposure"], t["sca"])]]

        run = {**run, "images": kept(run["images"])}
        ids = set(zip(run["images"]["expid"], run["images"]["sca"]))
        run |= {k: run[k][[i in ids for i in zip(run[k]["expid"], run[k]["sca"])]] for k in ("sources", "alerts")}
        truth = kept(truth)
    return score.score(truth.drop(columns="expid"), run, catalogue, twin, radius,
                       inspector(run["files"], radius) if with_files else None)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--run", type=int, required=True)
    p.add_argument("--twin", type=int, help="the run of the same images as delivered")
    p.add_argument("--truth", nargs="*", help="truth Parquet files (default: the dataset's catalog/)")
    p.add_argument("--catalogue", help="the catalogue the truth was rendered from")
    p.add_argument("--radius", type=float, default=0.3, help="match radius, arcsec")
    p.add_argument("--expids", help="comma-separated expids of the run: score only these exposures")
    p.add_argument("--out", type=Path)
    a = p.parse_args(argv)
    out_dir = a.out or Path(tempfile.gettempdir()) / f"completeness-{a.run}"
    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()

    from rapidpipe.db.connection import connect

    expids = {int(e) for e in a.expids.split(",")} if a.expids else None
    with connect(application_name="completeness") as conn:
        run, twin = load(conn, a.run, expids), None
        if a.twin is not None:
            with conn.cursor() as cur:
                cur.execute("SELECT t.expid FROM exposure_ids t JOIN runs r ON r.dataset = t.dataset WHERE r.id = %s"
                            " AND t.name = ANY(%s)", (a.twin, [n for n, e in run["names"].items()
                                                               if expids is None or e in expids]))
                twin = load(conn, a.twin, {e for e, in cur.fetchall()})
    files = truth_files(run["settings"]["intake"], a.truth) + ([a.catalogue] if a.catalogue else [])
    epochs = {(n, s) for n, e in run["names"].items() if e in expids for s in range(1, 19)} if expids else None
    rows, images = measure(run, files, a.radius, twin, epochs=epochs)
    rows.to_parquet(out_dir / "opportunities.parquet")
    images.to_parquet(out_dir / "images.parquet")

    pd.set_option("display.width", 250, "display.max_rows", 500, "display.max_columns", 50)
    unsearched = images["outcome_not_searched"] > 0
    print(f"run {a.run} ({run['dataset']}), revision {run['revision']}: {len(rows)} opportunities on {len(images)}"
          f" images, {int((images['difference_job'].isna() & ~unsearched).sum())} without a difference; {int(rows['control'].sum())}"
          f" controls; {images['alerts'].mean():.1f} alerts an image, {images['alerts_elsewhere'].mean():.1f} of them"
          " on no truth position")
    if unsearched.any():
        print(f"{int(unsearched.sum())} images with {int((rows['outcome'] == 'not_searched').sum())} opportunities were not"
              " searched, by the run's reference rule: they are in no rate")
    if twin:
        print(f"twin {a.twin}: {images['twin_alerts'].mean():.1f} alerts an image; {int(images['paired'].sum())} images"
              " with the same reference frames; cuts "
              + ", ".join(f"{images[f'cut_{r}'].iloc[0]:.4f} at {r}" for r in score.RATES))
    for by in (("kind",), ("kind", "placement"), ("change_bin",)):
        print("\n" + score.summary(rows, by).to_string(index=False, float_format=lambda v: f"{v:.3f}"))
    print(f"\nwritten to {out_dir} in {time.perf_counter() - t0:.0f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
