"""Score an injected run against its truth: ``rapidpipe.science.injection.score``, given the run's rows.

Outside the pipeline, like ``validate_run.py``: it reads the database, the truth and the run's files, and writes
nothing but its own two tables. What an opportunity, a control and an outcome are, and what the columns hold, is
the package's to say; this script reads.

The truth is every Parquet under the dataset's ``catalog/`` prefix (the run's ``[intake] source_root`` with its
last component, ``l2/``, replaced), or ``--truth``. Among those files the one without a time (``mjd``) is the
catalogue, from which every flux is evaluated; ``--catalogue`` names it instead. A truth of constant sources
drawn without a catalogue (``socsims_truth.py``, the injected HLWAS footprint) is scored from its own
magnitudes, its sources' ``kind`` ``unstated``. A truth row names its epoch by the exposure's name, matched to
the run's ``expid`` through ``exposure_ids`` of the run's dataset, or by a packed id (:func:`legacy_ids`).

An image's noise is its L2 file's limiting magnitude over ``[intake] limmag_nsigma``. An image without a
difference is given the official reference of its field and filter. A set is held when the quality gate says so
(``rapidpipe.foundation.gate``), whether or not the run sends. For an opportunity without a source, the
difference's published SExtractor catalogs say whether it was listed before the cuts, and the difference image
whether its pixel is masked; where a file is gone the outcome is ``unknown``.

The truth is moved by ``[intake] crpix_shift`` ``(sx, sy)``, which intake adds to CRPIX: the pipeline's position
of the pixel ``(x, y)`` a source was rendered at is the stored WCS at ``(x - sx, y - sy)``, that WCS fitted to
the epoch's truth rows (:func:`corrected_positions`).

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


def _terms(x, y):
    return np.column_stack([np.ones_like(x), x, y, x * x, x * y, y * y])


def corrected_positions(truth: pd.DataFrame, shift: tuple[float, float]) -> pd.DataFrame:
    """The truth with each row's ``ra`` and ``dec`` through the shifted WCS, per epoch."""
    truth = truth.copy()
    sx, sy = shift
    if not (sx or sy):
        return truth
    ra_c = np.empty(len(truth))
    dec_c = np.empty(len(truth))
    for idx in truth.groupby(["exposure", "sca"]).indices.values():
        t = truth.iloc[idx]
        x, y = t["x"].to_numpy(), t["y"].to_numpy()
        terms = 6 if len(t) >= 12 else 3          # quadratic where the rows determine it, else affine
        design = _terms(x, y)[:, :terms]
        moved = _terms(x - sx, y - sy)[:, :terms]
        ra0 = t["ra"].to_numpy()[0]
        dra = (t["ra"].to_numpy() - ra0 + 180.0) % 360.0 - 180.0
        ra_c[idx] = ra0 + moved @ np.linalg.lstsq(design, dra, rcond=None)[0]
        dec_c[idx] = moved @ np.linalg.lstsq(design, t["dec"].to_numpy(), rcond=None)[0]
    truth["ra"], truth["dec"] = ra_c % 360.0, dec_c
    return truth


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


#: Sets' files read at once.
FILE_READS = 16

#: The columns of :func:`detections` and of :func:`alerts`.
DETECTIONS = ["job", "sid", "expid", "sca", "ra", "dec", "fluxfit", "flags", "rb", "in_field", "isdiffpos"]
ALERTS = ["job", "source_job", "sid", "object_job", "aid", "expid", "sca", "trigger_mjd", "filename",
          "byte_offset", "byte_length", "sent"]


def _files(rows: list[dict], read, columns: list[str]) -> pd.DataFrame:
    """``read(row)``'s frame for each of ``rows``, :data:`FILE_READS` at a time, as one frame of ``columns``."""
    with ThreadPoolExecutor(FILE_READS) as pool:
        parts = [f for f in pool.map(read, rows) if len(f)]
    return pd.concat(parts, ignore_index=True)[columns] if parts else pd.DataFrame(columns=columns)


def _client(urls):
    """One S3 client for every read thread; none when no URL is on S3."""
    from rapidpipe.products import storage

    return storage.s3_client() if any(u.startswith("s3://") for u in urls) else None


def detections(q, run: int, expids: list[int] | None = None) -> pd.DataFrame:
    """Every detection of the run's official source sets, of ``expids`` when given (:data:`DETECTIONS`).

    From each set's ``xsources.parquet``, since the database holds only those that can trigger or be
    matched. ``q`` is a query callable returning dicts. ``sid`` is the ``xsid``, so a packet's
    ``(source_job, sid)`` joins its trigger; ``fluxfit`` is the fit's, else the 3 px aperture's;
    ``flags`` are SExtractor's and ``rb`` the RuBR-AT score."""
    from rapidpipe.foundation.published import read_file

    sets = q("SELECT d.job, d.field, j.manifest ->> 'prefix' AS prefix, x.value ->> 'path' AS path"
             " FROM official o JOIN jobs j ON j.id = o.job JOIN diffimages d ON d.job = o.job"
             " CROSS JOIN LATERAL jsonb_array_elements(j.manifest -> 'outputs') x"
             " WHERE o.closed_at IS NULL AND o.product = 'sources' AND j.run = %s"
             " AND x.value ->> 'table' = 'xsources'"
             + (" AND d.expid = ANY(%s)" if expids is not None else "") + " ORDER BY d.job",
             (run, expids) if expids is not None else (run,))
    client = _client(s["prefix"] for s in sets)

    def read(s: dict) -> pd.DataFrame:
        f = read_file(s["prefix"].rstrip("/") + "/" + s["path"],
                      ("xsid", "expid", "sca", "ra", "dec", "fluxfit", "snrfit", "fluxap1", "flags", "rb", "field",
                       "isdiffpos"), client).to_pandas()
        fit, snr = f["fluxfit"].astype(float), f["snrfit"].astype(float)
        return f.assign(job=s["job"], sid=f["xsid"], in_field=f["field"] == s["field"], rb=f["rb"].astype(float),
                        fluxfit=fit.where(fit.notna() & snr.notna() & (snr != 0), f["fluxap1"]))[DETECTIONS]

    return _files(sets, read, DETECTIONS)


def alerts(q, run: int, expids: list[int] | None = None) -> pd.DataFrame:
    """Every alert of the run's official packet sets, of ``expids`` when given (:data:`ALERTS`), from each set's
    index file; ``sent``: its set was sent."""
    from rapidpipe.foundation.published import read_file

    sets = q("SELECT p.job, p.index_filename, j.kafka_published_at IS NOT NULL AS sent"
             " FROM packets_official p JOIN jobs j ON j.id = p.job WHERE p.run = %s AND p.npackets > 0"
             + (" AND p.expid = ANY(%s)" if expids is not None else "") + " ORDER BY p.job",
             (run, expids) if expids is not None else (run,))
    client = _client(s["index_filename"] for s in sets)
    return _files(sets, lambda s: read_file(s["index_filename"], [c for c in ALERTS if c not in ("job", "sent")], client)
                  .to_pandas().assign(job=s["job"], sent=s["sent"]), ALERTS)


#: An L2 row's corners, in order around the frame.
CORNERS = ", ".join(f"l.ra{i}, l.dec{i}" for i in range(1, 5))


def load(conn, run_id: int, expids: set[int] | None = None) -> dict:
    """A run's rows, as :func:`rapidpipe.science.injection.score.score` reads them, with its ``dataset``,
    ``settings``, ``names`` (the dataset's ``exposure_ids``, name to id) and each difference's published
    ``files``. ``expids`` keeps to those exposures."""
    import psycopg2.extras

    from rapidpipe.foundation.gate import decide_all

    def q(sql, params=()):
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql, params)
            rows = [dict(r) for r in cur.fetchall()]
        conn.commit()
        return rows

    def table(sql, params, columns):
        return pd.DataFrame(q(sql, params), columns=columns)

    (run,) = q("SELECT dataset, revision, settings FROM runs WHERE id = %s", (run_id,))
    body = run["settings"].get("settings", run["settings"])
    dataset, intake = run["dataset"], body["intake"]
    names = {r["name"]: r["expid"] for r in q("SELECT name, expid FROM exposure_ids WHERE dataset = %s", (dataset,))}
    sample = sorted(int(e) for e in (expids if expids is not None else names.values()))
    l2 = table("SELECT expid, sca, fid, field, limmag, zptmag FROM l2files_official WHERE dataset = %s"
               " AND expid = ANY(%s)", (dataset, sample), ["expid", "sca", "fid", "field", "limmag", "zptmag"])
    diffs = q("SELECT d.expid, d.sca, d.job, d.rfid, j.image_digest, j.manifest ->> 'prefix' AS prefix,"
              " j.manifest #> '{difference,published,files}' AS files FROM diffimages_official d"
              " JOIN jobs j ON j.id = d.job WHERE d.run = %s AND d.expid = ANY(%s)", (run_id, sample))
    made = pd.DataFrame(diffs, columns=["expid", "sca", "job", "rfid", "image_digest"])
    sets = table("SELECT expid, sca, job AS packet_job FROM packets_official WHERE run = %s AND expid = ANY(%s)",
                 (run_id, sample), ["expid", "sca", "packet_job"])
    answers = decide_all(conn, [int(j) for j in sets["packet_job"]], body.get("gate"))
    sets["held"] = [not answers[j]["send"] if j in answers else False for j in sets["packet_job"]]
    official = table("SELECT field, fid, rfid AS official_rfid FROM refimages_official WHERE dataset = %s", (dataset,),
                     ["field", "fid", "official_rfid"])
    images = l2.merge(made, on=["expid", "sca"], how="outer").merge(sets, on=["expid", "sca"], how="left")
    images = images.merge(official, on=["field", "fid"], how="left")
    images["rfid"] = images["rfid"].fillna(images["official_rfid"])
    images["exposure"] = images["expid"].map({e: n for n, e in names.items()})
    noise = 10 ** (0.4 * (score.NJY_ZERO_POINT - images["limmag"].astype(float)))
    images["noise_njy"] = noise / float(intake.get("limmag_nsigma", 5.0))
    members = table("SELECT rfid, rid FROM refimimages WHERE rfid = ANY(%s)",
                    ([int(r) for r in images["rfid"].dropna().unique()],), ["rfid", "rid"])
    frames = pd.DataFrame(q(f"SELECT l.rid, x.name AS exposure, l.sca, l.mjdobs AS mjd, {CORNERS} FROM l2files l"
                            " JOIN exposure_ids x ON x.dataset = l.dataset AND x.expid = l.expid WHERE l.rid = ANY(%s)",
                            ([int(r) for r in members["rid"].unique()],)),
                          columns=["rid", "exposure", "sca", "mjd", *re.findall(r"l\.(\w+)", CORNERS)])
    only = sample if expids is not None else None
    return {"id": run_id, "revision": run["revision"], "dataset": dataset, "settings": body, "names": names,
            "trigger_flags": body.get("associate", {}).get("xsource_flags", 0), "images": images, "members": members,
            "frames": frames, "sources": detections(q, run_id, only), "alerts": alerts(q, run_id, only),
            "files": {d["job"]: [d["prefix"].rstrip("/") + "/" + body["difference"]["paths"]["work_subdirectory"]
                                 + "/" + f for f in d["files"] or []] for d in diffs}}


def inspector(files: dict[int, list[str]], radius: float):
    """The ``inspect`` of :func:`rapidpipe.science.injection.score.score` over each difference's published files:
    SFFT's SExtractor catalogs, every source before the cuts, and its difference image."""
    from astropy.io import fits

    from rapidpipe.foundation.prefix import discard, get
    from rapidpipe.foundation.published import read_file

    client = _client(u for of in files.values() for u in of)

    def listed(job: int, rows: pd.DataFrame):
        parts = []
        for url in files[job]:
            name = url.rsplit("/", 1)[-1]
            if name.startswith("sfft") and name.endswith(".parquet") and "psfcat" not in name:
                t = read_file(url, ("ALPHAWIN_J2000", "DELTAWIN_J2000"), client).to_pandas()
                parts.append(t.set_axis(["ra", "dec"], axis=1).assign(isdiffpos="negative" not in name))
        if len(parts) < 2:
            return pd.array([pd.NA] * len(rows), dtype="boolean")
        found = pd.concat(parts, ignore_index=True).assign(expid=rows["expid"].iloc[0], sca=rows["sca"].iloc[0], job=job)
        return score.match(rows, found.assign(sid=range(len(found))), radius)["offset_arcsec"].notna().to_numpy()

    def masked(job: int, rows: pd.DataFrame):
        path = get(next(u for u in files[job] if u.endswith("/sfftdiffimage_masked.fits")), client=client)
        data = fits.getdata(path)
        x, y = (np.floor(rows[c].to_numpy(float) + 0.5).astype(int) for c in ("x", "y"))
        on = (x >= 0) & (y >= 0) & (x < data.shape[1] - 1) & (y < data.shape[0] - 1)   # the last row and column pad it
        out = np.ones(len(rows), dtype=bool)
        out[on] = ~np.isfinite(data[y[on], x[on]])
        discard(path)
        return out

    def missing(read, job, rows):
        try:
            return read(job, rows)
        except FileNotFoundError:
            return pd.array([pd.NA] * len(rows), dtype="boolean")

    def inspect(rows: pd.DataFrame):
        places = list(rows.groupby("difference_job").indices.items())
        answers = [pd.array([pd.NA] * len(rows), dtype="boolean") for _ in range(2)]
        with ThreadPoolExecutor(FILE_READS) as pool:
            for (_, idx), found in zip(places, pool.map(lambda place: [missing(read, int(place[0]), rows.iloc[place[1]])
                                                                       for read in (listed, masked)], places)):
                for answer, value in zip(answers, found):
                    answer[idx] = value
        return answers

    return inspect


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
    print(f"run {a.run} ({run['dataset']}), revision {run['revision']}: {len(rows)} opportunities on {len(images)}"
          f" images, {int((images['difference_job'].isna()).sum())} without a difference; {int(rows['control'].sum())}"
          f" controls; {images['alerts'].mean():.1f} alerts an image, {images['alerts_elsewhere'].mean():.1f} of them"
          " on no truth position")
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
