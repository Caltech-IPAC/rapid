"""Join a run's official sources and packets to an injected dataset's truth: completeness and purity.

Outside the pipeline, like ``validate_run.py``: it reads the database, the
truth tables ``inject_dataset.py`` wrote and the packet files, and writes
nothing but its own tables. A truth row names its epoch by the exposure's
name (``exposure``, ``inject_dataset.py`` and ``socsims_truth.py`` since the
serial id) and is matched to the run's ``expid`` through ``exposure_ids`` of
the run's dataset (:func:`truth_ids`); a truth written before the change
carries the packed id of that time (``expid``) and is matched through the
legacy packing of the dataset's exposure names (:func:`legacy_ids`), refused
when one of its packed ids names two exposures. The denominator is every
truth row (an injected source in an injected epoch) of an (expid, SCA) the
run has an official difference image for; truth epochs without one, or whose
exposure the dataset has no id for, are reported as unprocessed, never
counted as missed. For each truth row, the nearest official source of the
same (expid, SCA) within ``--radius`` arcsec is its detection, of every row of the set's ``xsources.parquet``
(the database holds only those that can trigger); it is **alerted** when an official packet set's index
file has a row for it (a left join, so a detection without a packet stays detected),
and **sent** when its packet set carries the topic's acknowledgement
(``jobs.kafka_published_at``); an alerted set not sent is the quality
gate's hold (or a send still owed), reported as held. ``in_field`` marks a
detection in its difference image's own field, a reader of `dev`'s rule's
effect: under it only those founded objects (a neighbouring field's source
joined only an object already within the radius), so run 72 alerted 0.40
of what it detected; under the field rule (runbook part 12 step 1) every
accepted source founds or joins in its own field, and the column says only
where on the image a detection fell.

The truth positions are compared through the corrected intake WCS: the
intake adds ``[intake] crpix_shift`` ``(sx, sy)`` to CRPIX, so the
pipeline's RA/Dec of the pixel ``(x, y)`` where a source was rendered is
the stored WCS at ``(x - sx, y - sy)``. Each epoch's stored WCS is fitted
from its own truth rows (RA and Dec quadratic in ``x``, ``y``; affine under
twelve rows) and evaluated
there; with ``crpix_shift`` ``[0, 0]`` the truth's own RA/Dec is used.

A difference image sees a source's change against the reference, not its
light: the bins are of ``mag_diff``, the AB magnitude of ``|f - f_ref|``,
``f_ref`` the mean flux of the same source over its truth rows before the
run's ``[reference.selection] before_mjd`` (the epochs the reference is
stacked from, equal weights assumed), zero for a source with none. An
``inject_dataset.py`` truth has no rows in the reference epochs, so its
``mag_diff`` is its ``mag_ab``; `dev`'s socsims fake sources are in every
epoch, the reference's too, so theirs is the change (``inf`` where none).
``flux_ratio`` is a detection's flux, negative from the negative catalog
(``isdiffpos`` false), over ``dnps_diff``, the signed change in DN/s.

Purity, per magnitude bin of the packets' own magnitudes (``zp - 2.5
log10(fluxfit)``, ``zp`` the epoch's truth zero point): packets on injected
sources, on sources carrying the bright-footprint flag (``flags & 16384``,
informational) and on anything else; the last two are false positives
relative to this catalog. Per epoch the same three counts, beside the
difference job's own counts from ``job_metrics``.

History, over every alerted injected source: for each of its packets after
its first alerted epoch, the earlier alerted epochs of that source are
expected in ``prvDiaSources`` (by source id); a missing one whose source set
the packet job recorded reading is **missing**, one it did not read was
published after the packet's read (**late**, the best-information
contract); earlier injected epochs never detected are counted apart. The
packet records are decoded from their files by their index locators, as
``read_packets.py`` does. The topic itself is tied to these rows by
``check_run.sh``'s consumer check (every stamped set's messages read
back), so this script does not read the topic.

A cut on the alert's own score, ``rb`` (RuBR-AT, which the packet carries
as its reliability), is made in the analysis only, never in the pipeline:
``--rate-target R`` prints, for each ``R``, the loosest cut ``t`` at which the
run's alerts with ``rb > t`` number at most ``R`` an official difference image
(:func:`loosest_cut`; run on an uninjected twin, this is the cut at a false
rate), and ``--rb-cut t`` prints the alerted completeness and the run's alerts
an image at each ``t``. An alert with a null ``rb`` fails every finite cut.
Without either option nothing printed or written changes.

Usage::

    python scripts/completeness.py --run N [--truth F.parquet ...] [--radius 0.3] [--out DIR]
        [--expids E,E,...] [--rate-target R ...] [--rb-cut T ...]

``--expids``, the run's own ids, restricts every count to those epochs
(truth, sources, packets and the per-epoch metrics), so a sample is compared
with the same epochs of a larger run, never with its whole footprint; the
sources and packets are restricted in the query itself, so a sample of a
60 M-row run costs the sample's memory, not the run's.

Without ``--truth`` it reads every Parquet under the dataset's
``catalog/`` prefix, the run's ``[intake] source_root`` with its last
component (``l2/``) replaced. Writes ``truth.parquet`` (one row per truth
row, its match), ``bins.parquet``, ``epochs.parquet``, ``purity.parquet``
and ``history.parquet`` under ``--out`` (default ``$TMPDIR/completeness-<run>``)
and prints the tables.
"""

from __future__ import annotations

import argparse
import io
import re
import sys
import tempfile
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

BRIGHT_FOOTPRINT = 16384
BIN = 0.5
#: A SOC exposure name, the digits the packing of the time before the serial read (pass, observation,
#: visit, exposure); program, plan and segment are the ``\d`` runs it skips.
SOC_NAME = re.compile(r"r\d{5}\d{2}(?P<pass>\d{3})\d{3}(?P<observation>\d{3})(?P<visit>\d{3})_(?P<exposure>\d{4})$")


def legacy_ids(names: dict[str, int], packed: set[int]) -> dict[int, int]:
    """Each packed id of a truth written before the serial, mapped to the run's id of the one exposure
    it names: the old packing, ``pass * 10**6 + observation * 10**4 + visit * 10**2 + exposure``, of
    every SOC exposure name of the dataset (``names``, name to id), kept only to read such a truth.

    A packed id that two of the dataset's exposures pack to (two execution plans, two programs) names
    the one stored under that very id, an exposure the dataset took in before the serial, which kept its
    packed id (``database/2026-11-20-exposure-ids.sql``): the one the truth read before. When none or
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
    exposure's name, or the packed id of a truth written before the serial), and ``expid``, the run's id
    for it through ``names`` (``exposure_ids`` of the run's dataset, name to id) or the legacy packing,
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


def read_truth(files, names: dict[str, int]) -> pd.DataFrame:
    """The truth files as one frame keyed by the run's ids (:func:`truth_ids`), each file keyed on its
    own before they are joined, so a file written with packed ids keeps them beside one written with
    exposure names."""
    return pd.concat([truth_ids(pd.read_parquet(f), names) for f in files], ignore_index=True)


def _terms(x, y):
    return np.column_stack([np.ones_like(x), x, y, x * x, x * y, y * y])


def corrected_positions(truth: pd.DataFrame, shift: tuple[float, float]) -> pd.DataFrame:
    """``ra_c``, ``dec_c``: each truth row's position through the shifted WCS, per epoch."""
    truth = truth.copy()
    sx, sy = shift
    if not (sx or sy):
        truth["ra_c"], truth["dec_c"] = truth["ra"], truth["dec"]
        return truth
    ra_c = np.empty(len(truth))
    dec_c = np.empty(len(truth))
    for _, idx in truth.groupby(["expid", "sca"]).indices.items():
        t = truth.iloc[idx]
        x, y = t["x"].to_numpy(), t["y"].to_numpy()
        terms = 6 if len(t) >= 12 else 3          # quadratic where the rows determine it, else affine
        design = _terms(x, y)[:, :terms]
        moved = _terms(x - sx, y - sy)[:, :terms]
        ra0 = t["ra"].to_numpy()[0]
        dra = (t["ra"].to_numpy() - ra0 + 180.0) % 360.0 - 180.0
        ra_c[idx] = ra0 + moved @ np.linalg.lstsq(design, dra, rcond=None)[0]
        dec_c[idx] = moved @ np.linalg.lstsq(design, t["dec"].to_numpy(), rcond=None)[0]
    truth["ra_c"], truth["dec_c"] = ra_c % 360.0, dec_c
    return truth


def difference_flux(truth: pd.DataFrame, before_mjd: float | None) -> pd.DataFrame:
    """``mag_diff``, ``dnps_diff``: each truth row's change against its source's mean flux over the
    truth rows before ``before_mjd`` (none, or no bound: the row's own magnitude and ``dnps``)."""
    truth = truth.copy()
    f = 10 ** (-0.4 * truth["mag_ab"])
    early = truth["mjd"] < before_mjd if before_mjd is not None else pd.Series(False, index=truth.index)
    ref = f[early].groupby(truth.loc[early, "src_id"]).mean()
    df = f - truth["src_id"].map(ref).fillna(0.0)
    with np.errstate(divide="ignore"):
        truth["mag_diff"] = -2.5 * np.log10(df.abs())
    truth["dnps_diff"] = df * 10 ** (0.4 * truth["zp"])
    return truth


def match(truth: pd.DataFrame, sources: pd.DataFrame, radius_arcsec: float) -> pd.DataFrame:
    """Each truth row's nearest source of its (expid, sca) within the radius: ``job``, ``sid``,
    ``offset_arcsec`` (NaN columns when none)."""
    out = truth.copy()
    out["job"] = pd.array([pd.NA] * len(out), dtype="Int64")
    out["sid"] = pd.array([pd.NA] * len(out), dtype="Int64")
    out["offset_arcsec"] = np.nan
    by_epoch = sources.groupby(["expid", "sca"]).indices
    for key, idx in out.groupby(["expid", "sca"]).indices.items():
        if key not in by_epoch:
            continue
        s = sources.iloc[by_epoch[key]]
        t = out.iloc[idx]
        cosd = np.cos(np.radians(t["dec_c"].to_numpy()))[:, None]
        dx = ((s["ra"].to_numpy()[None, :] - t["ra_c"].to_numpy()[:, None] + 180.0) % 360.0 - 180.0) * cosd
        dy = s["dec"].to_numpy()[None, :] - t["dec_c"].to_numpy()[:, None]
        d = np.hypot(dx, dy) * 3600.0
        best = np.argmin(d, axis=1)
        dist = d[np.arange(len(t)), best]
        hit = dist <= radius_arcsec
        rows = out.index[idx]
        out.loc[rows[hit], "job"] = s["job"].to_numpy()[best[hit]]
        out.loc[rows[hit], "sid"] = s["sid"].to_numpy()[best[hit]]
        out.loc[rows[hit], "offset_arcsec"] = dist[hit]
    return out


def join(matched: pd.DataFrame, sources: pd.DataFrame, packets: pd.DataFrame) -> pd.DataFrame:
    """Left joins: a truth row's detection, then its packet; ``detected``, ``alerted``, ``sent``,
    ``flux_ratio``, ``flags``, ``rb``."""
    src = sources.rename(columns={"ra": "src_ra", "dec": "src_dec"})[
        ["job", "sid", "fluxfit", "flags", "rb", "in_field", "src_ra", "src_dec"]]
    pk = packets.rename(columns={"job": "packet_job", "source_job": "job"})[
        ["job", "sid", "packet_job", "object_job", "aid", "sent", "trigger_mjd"]]
    out = matched.merge(src, on=["job", "sid"], how="left").merge(pk, on=["job", "sid"], how="left")
    out["detected"] = out["job"].notna()
    out["in_field"] = out["in_field"].fillna(False).astype(bool) & out["detected"]
    out["alerted"] = out["packet_job"].notna()
    out["sent"] = out["sent"].fillna(False).astype(bool) & out["alerted"]
    out["flux_ratio"] = out["fluxfit"] / out["dnps"]
    return out


def bins(rows: pd.DataFrame, by: list[str] | None = None, mag: str = "mag_ab") -> pd.DataFrame:
    """Per bin of ``mag`` (and ``by``): injected, detected, alerted, sent, the fractions, the median
    offset and flux ratio of the detections."""
    rows = rows.assign(mag_bin=np.floor(rows[mag] / BIN) * BIN)
    keys = (by or []) + ["mag_bin"]
    g = rows.groupby(keys)
    table = pd.DataFrame({
        "injected": g.size(), "detected": g["detected"].sum(), "alerted": g["alerted"].sum(),
        "sent": g["sent"].sum(), "in_field": g["in_field"].sum(),
        "median_offset_arcsec": g["offset_arcsec"].median(),
        "median_flux_ratio": g["flux_ratio"].median()}).reset_index()
    for c in ("detected", "alerted", "sent"):
        table[f"f_{c}"] = table[c] / table["injected"]
    table["f_alerted_in_field"] = g.apply(lambda t: t.loc[t["in_field"], "alerted"].mean(),
                                          include_groups=False).to_numpy()
    return table


def purity(packets: pd.DataFrame, injected_keys: set[tuple[int, int]], zp: dict) -> pd.DataFrame:
    """Each packet classed ``injected`` (its source matched a truth row), ``bright`` (the bright-footprint
    flag) or ``other``, with its magnitude."""
    p = packets.copy()
    key = list(zip(p["source_job"], p["sid"]))
    p["class"] = np.where([k in injected_keys for k in key], "injected",
                          np.where((p["flags"] & BRIGHT_FOOTPRINT) != 0, "bright", "other"))
    z = np.array([zp.get((e, s), np.nan) for e, s in zip(p["expid"], p["sca"])])
    with np.errstate(invalid="ignore", divide="ignore"):
        p["mag"] = z - 2.5 * np.log10(p["fluxfit"].where(p["fluxfit"] > 0))
    return p


def purity_bins(p: pd.DataFrame) -> pd.DataFrame:
    p = p.assign(mag_bin=np.floor(p["mag"] / BIN) * BIN)
    t = p.pivot_table(index="mag_bin", columns="class", values="sid", aggfunc="count", fill_value=0)
    for c in ("injected", "bright", "other"):
        if c not in t:
            t[c] = 0
    t = t[["injected", "bright", "other"]].reset_index()
    t["packets"] = t["injected"] + t["bright"] + t["other"]
    t["purity"] = t["injected"] / t["packets"]
    return t


def history(rows: pd.DataFrame, records: dict, read_sets: dict) -> pd.DataFrame:
    """One row per alerted injected source's later packet: ``expected``, ``present``, ``missing``,
    ``late`` earlier alerted epochs, and ``undetected`` earlier injected epochs.

    ``records`` maps ``(packet_job, sid)`` to the set of ``prvDiaSources`` (source job, sid) pairs,
    their ``diaSourceId`` decoded; ``read_sets``
    maps a packet job to the source-set jobs it recorded reading.
    """
    out = []
    for src_id, g in rows.groupby("src_id"):
        g = g.sort_values("mjd")
        alerted = g[g["alerted"]]
        for i, (_, r) in enumerate(alerted.iterrows()):
            if i == 0:
                continue
            earlier = alerted.iloc[:i]
            prv = records.get((int(r["packet_job"]), int(r["sid"])), set())
            read = read_sets.get(int(r["packet_job"]), set())
            present = sum((int(e["job"]), int(e["sid"])) in prv for _, e in earlier.iterrows())
            absent = [e for _, e in earlier.iterrows() if (int(e["job"]), int(e["sid"])) not in prv]
            missing = sum(int(e["job"]) in read for e in absent)
            out.append({"src_id": src_id, "packet_job": int(r["packet_job"]), "sid": int(r["sid"]),
                        "expid": int(r["expid"]), "expected": len(earlier), "present": present,
                        "missing": missing, "late": len(absent) - missing,
                        "undetected": int((~g["detected"] & (g["mjd"] < r["mjd"])).sum()),
                        "objects": int(alerted.iloc[: i + 1]["aid"].nunique())})
    return pd.DataFrame(out, columns=["src_id", "packet_job", "sid", "expid", "expected", "present",
                                      "missing", "late", "undetected", "objects"])


def _records(conn_rows: list[dict]) -> dict:
    """``prvDiaSources`` (source job, sid) pairs per (packet job, sid), decoded from the packet files by
    their locators."""
    import fastavro

    from rapidpipe.foundation.prefix import discard, get
    from rapidpipe.science.alerts.param_registry import dia_source_pair

    by_file = defaultdict(list)
    for r in conn_rows:
        by_file[r["filename"]].append(r)

    def decode(item):
        filename, rows = item
        path = get(filename)
        data = path.read_bytes()
        discard(path)
        header_end = next(fastavro.block_reader(io.BytesIO(data))).offset
        got = {}
        for r in rows:
            chunk = data[:header_end] + data[r["byte_offset"]:r["byte_offset"] + r["byte_length"]]
            (rec,) = list(fastavro.reader(io.BytesIO(chunk)))
            got[(r["job"], r["sid"])] = {dia_source_pair(p["diaSourceId"]) for p in rec["prvDiaSources"] or []}
        return got

    out = {}
    with ThreadPoolExecutor(8) as pool:
        for got in pool.map(decode, by_file.items()):
            out.update(got)
    return out


def truth_files(intake: dict, truth: list | None = None) -> list[str]:
    """The truth Parquet files: ``truth`` when given, else every Parquet under the dataset's
    ``catalog/`` prefix (the run's ``[intake] source_root`` with its last component, ``l2/``,
    replaced, or beside the files of a flat root, ``socsims_truth.py``'s); an empty list when that
    prefix holds none, a dataset neither ``inject_dataset.py`` nor ``socsims_truth.py`` wrote."""
    if truth:
        return [str(f) for f in truth]
    from rapidpipe.products import storage

    root = intake["source_root"].rstrip("/")
    catalog = (root.rsplit("/", 1)[0] if root.endswith("/l2") else root) + "/catalog/"
    bucket, _, prefix = catalog.removeprefix("s3://").partition("/")
    client = storage.s3_client()
    return [f"s3://{bucket}/{o['Key']}" for o in client.list_objects_v2(
        Bucket=bucket, Prefix=prefix).get("Contents", []) if o["Key"].endswith(".parquet")]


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


def sets_read(q, jobs) -> dict[int, set[int]]:
    """The source sets each of the packet jobs ``jobs`` recorded reading, from its attempt's manifest."""
    from rapidpipe.foundation.published import reads

    rows = q("SELECT id, manifest ->> 'prefix' AS prefix FROM jobs WHERE id = ANY(%s)",
             (sorted({int(j) for j in jobs}),))
    client = _client(r["prefix"] for r in rows)
    with ThreadPoolExecutor(FILE_READS) as pool:
        listed = pool.map(lambda r: {e["source_job"] for e in reads(r["prefix"], client)
                                     if e["product"] == "sources"}, rows)
        return {r["id"]: s for r, s in zip(rows, listed)}


def load(conn, run_id: int, expids: set[int] | None = None) -> dict:
    """A run's rows this script reads: ``run`` (dataset, settings), ``shift``, ``names`` (the dataset's
    ``exposure_ids``, name to id), ``sources`` (:func:`detections`), ``packets`` (:func:`alerts`), ``diffs``
    (the (expid, SCA) with an official difference image), the difference jobs' ``metrics`` and the packet
    jobs' ``read_sets`` (:func:`sets_read`). ``expids`` restricts which sets' files are read."""
    import psycopg2.extras

    def q(sql, params=()):
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql, params)
            rows = [dict(r) for r in cur.fetchall()]
        conn.commit()
        return rows

    sample = sorted(int(e) for e in expids) if expids is not None else None
    (run,) = q("SELECT dataset, settings FROM runs WHERE id = %s", (run_id,))
    names = {r["name"]: r["expid"] for r in q("SELECT name, expid FROM exposure_ids WHERE dataset = %s",
                                              (run["dataset"],))}
    intake = run["settings"]["settings"]["intake"] if "settings" in run["settings"] else run["settings"]["intake"]
    shift = tuple(float(v) for v in intake.get("crpix_shift", [0.0, 0.0]))
    body = run["settings"]["settings"] if "settings" in run["settings"] else run["settings"]
    sources, packets = detections(q, run_id, sample), alerts(q, run_id, sample)
    diffs = {(r["expid"], r["sca"]) for r in q(
        "SELECT expid, sca FROM diffimages_official WHERE run = %s", (run_id,))}
    metrics = pd.DataFrame(q(
        "SELECT expid, sca, metric, value FROM job_metrics WHERE run = %s AND stage = 'difference'"
        " AND state = 'published' AND metric IN ('n_candidates', 'n_sources_snr_gt20',"
        " 'n_sources_near_bright_px', 'n_sources_ring_snr_gt20', 'container_seconds')", (run_id,)))
    read_sets = sets_read(q, packets["job"])
    before_mjd = body.get("reference", {}).get("selection", {}).get("before_mjd")
    return {"run": run, "intake": intake, "shift": shift, "before_mjd": before_mjd, "names": names,
            "sources": sources, "packets": packets, "diffs": diffs, "metrics": metrics, "read_sets": read_sets}


def measure(data: dict, files: list[str], radius: float = 0.3, expids: set[int] | None = None,
            epochs: set[tuple[int, int]] | None = None, with_history: bool = True) -> dict:
    """The truth joined to ``load``'s rows: ``rows`` (one per truth row), ``table`` (per magnitude
    bin), ``per_sca``, ``pur``, ``ep`` (per epoch), ``held_sets``, ``hist``, ``processed`` and
    ``unprocessed`` (both by the truth's own epoch key, (exposure, SCA)); every count restricted to
    ``expids`` and to the (expid, SCA) ``epochs`` when given."""
    from rapidpipe.foundation.prefix import get

    def keep(df):
        k = pd.Series(True, index=df.index)
        if expids is not None:
            k &= df["expid"].isin(expids)
        if epochs is not None:
            k &= pd.Series([e in epochs for e in zip(df["expid"], df["sca"])], index=df.index, dtype=bool)
        return df[k]

    truth = read_truth([get(f) if f.startswith("s3://") else f for f in files], data["names"])
    truth = difference_flux(truth, data.get("before_mjd"))
    sources, packets, metrics = data["sources"], data["packets"], data["metrics"]
    diffs = {k for k in data["diffs"] if (expids is None or k[0] in expids) and (epochs is None or k in epochs)}
    truth, sources, packets = keep(truth), keep(sources), keep(packets)
    if len(metrics):
        metrics = keep(metrics)
    # Epochs by the truth's own key: one whose exposure the dataset has no id for is unprocessed too.
    epochs_in_truth = set(zip(truth["exposure"], truth["sca"]))
    processed = {(x, s) for x, e, s in zip(truth["exposure"], truth["expid"], truth["sca"])
                 if pd.notna(e) and (int(e), s) in diffs}
    unprocessed = sorted(epochs_in_truth - processed)
    truth = truth[[k in processed for k in zip(truth["exposure"], truth["sca"])]].reset_index(drop=True)
    truth["expid"] = truth["expid"].astype(int)
    rows = join(match(corrected_positions(truth, data["shift"]), sources, radius), sources, packets)
    rows = rows.merge(sources[["job", "sid", "isdiffpos"]], on=["job", "sid"], how="left")
    signed = rows["fluxfit"].where(rows["isdiffpos"].fillna(True).astype(bool), -rows["fluxfit"])
    rows["flux_ratio"] = signed / rows["dnps_diff"]
    packets = packets.merge(sources[["job", "sid", "fluxfit", "flags"]].rename(columns={"job": "source_job"}),
                            on=["source_job", "sid"], how="left")
    zp = truth.groupby(["expid", "sca"])["zp"].median().to_dict()
    injected_keys = {(int(j), int(s)) for j, s in zip(rows.loc[rows["detected"], "job"],
                                                      rows.loc[rows["detected"], "sid"])}
    classed = purity(packets, injected_keys, zp)
    ep = classed.groupby(["expid", "sca", "class"]).size().unstack(fill_value=0)
    for c in ("injected", "bright", "other"):
        if c not in ep:
            ep[c] = 0
    ep = ep[["injected", "bright", "other"]].reset_index()
    det = rows.groupby(["expid", "sca"]).agg(truth=("src_id", "size"), detected=("detected", "sum"),
                                             alerted=("alerted", "sum"), sent=("sent", "sum")).reset_index()
    ep = det.merge(ep, on=["expid", "sca"], how="outer")
    if len(metrics):
        ep = ep.merge(metrics.pivot_table(index=["expid", "sca"], columns="metric", values="value")
                      .reset_index(), on=["expid", "sca"], how="left")
    held_sets = sorted({int(j) for j, s in zip(packets["job"], packets["sent"]) if not s})
    hist = pd.DataFrame()
    if with_history and rows["alerted"].any():
        want = packets[[(int(j), int(s)) in injected_keys for j, s in zip(packets["source_job"], packets["sid"])]]
        hist = history(rows, _records(want.to_dict("records")), data["read_sets"])
    return {"truth": truth, "rows": rows, "table": bins(rows, mag="mag_diff"),
            "per_sca": bins(rows, ["sca"], mag="mag_diff"),
            "pur": purity_bins(classed), "ep": ep, "packets": packets, "held_sets": held_sets,
            "hist": hist, "processed": processed, "unprocessed": unprocessed, "diffs": diffs}


def loosest_cut(scores, n_images: int, target: float) -> tuple[float, float]:
    """The lowest cut ``t`` (``-inf`` for none, else one of the finite ``scores``) at which the alerts with
    a score above ``t`` number at most ``target`` an image, and that rate; when no cut reaches the target,
    the cut of the lowest rate any reaches. A null score fails every finite cut."""
    s = np.asarray(scores, dtype=float)
    finite = np.sort(s[np.isfinite(s)])
    cands = np.concatenate([[-np.inf], np.unique(finite)])
    kept = np.concatenate([[len(s)], len(finite) - np.searchsorted(finite, cands[1:], side="right")])
    rates = kept / n_images
    ok = np.flatnonzero(rates <= target)
    i = ok[0] if len(ok) else int(np.argmin(rates))
    return float(cands[i]), float(rates[i])


def above(scores, cut: float) -> np.ndarray:
    """True where a score passes the cut ``t`` (``score > t``; every score, null included, when ``t`` is ``-inf``)."""
    s = np.asarray(scores, dtype=float)
    return np.ones(len(s), dtype=bool) if np.isneginf(cut) else np.isfinite(s) & (s > cut)


def false_positives(ep: pd.DataFrame) -> pd.Series:
    """Per epoch, the packets on sources not in the truth (bright-flagged and other)."""
    return ep["bright"].fillna(0) + ep["other"].fillna(0)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--run", type=int, required=True)
    p.add_argument("--truth", type=Path, nargs="*", help="truth Parquet files (default: the dataset's catalog/)")
    p.add_argument("--radius", type=float, default=0.3, help="match radius, arcsec")
    p.add_argument("--out", type=Path)
    p.add_argument("--no-history", action="store_true", help="skip decoding the packets")
    p.add_argument("--expids", help="comma-separated expids: count only these epochs")
    p.add_argument("--rate-target", type=float, nargs="*", default=[],
                   help="alerts an image: print the loosest rb cut holding the run's alerts to it")
    p.add_argument("--rb-cut", type=float, nargs="*", default=[],
                   help="rb cuts: print completeness and alerts an image with rb above each")
    a = p.parse_args(argv)
    out_dir = a.out or Path(tempfile.gettempdir()) / f"completeness-{a.run}"
    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()

    from rapidpipe.db.connection import connect

    expids = {int(e) for e in a.expids.split(",")} if a.expids else None
    with connect(application_name="completeness") as conn:
        data = load(conn, a.run, expids)
    files = truth_files(data["intake"], a.truth)
    m = measure(data, files, a.radius, expids, with_history=not a.no_history)
    run, shift, truth, rows, packets = data["run"], data["shift"], m["truth"], m["rows"], m["packets"]
    table, per_sca, pur, ep, hist = m["table"], m["per_sca"], m["pur"], m["ep"], m["hist"]
    processed, unprocessed, held_sets = m["processed"], m["unprocessed"], m["held_sets"]

    rows.drop(columns=["filename"], errors="ignore").to_parquet(out_dir / "truth.parquet")
    table.to_parquet(out_dir / "bins.parquet")
    per_sca.to_parquet(out_dir / "bins_sca.parquet")
    pur.to_parquet(out_dir / "purity.parquet")
    ep.to_parquet(out_dir / "epochs.parquet")
    hist.to_parquet(out_dir / "history.parquet")

    pd.set_option("display.width", 200)
    pd.set_option("display.max_rows", 500)
    print(f"run {a.run} ({run['dataset']}): truth {len(files)} files, {len(truth)} rows in {len(processed)}"
          f" published epochs; {len(unprocessed)} truth epochs without a difference image"
          f"{' ' + str(unprocessed[:5]) if unprocessed else ''}; crpix_shift {list(shift)};"
          f" radius {a.radius} arcsec")
    print(f"binned by the change against the reference (before_mjd {data['before_mjd']}):"
          f" {int((rows['mag_diff'] != rows['mag_ab']).sum())} of {len(rows)} rows differ from their mag_ab,"
          f" {int(np.isinf(rows['mag_diff']).sum())} unchanged (mag_diff inf)")
    print(f"packet sets {packets['job'].nunique()}, {len(held_sets)} not sent (held or owed)"
          f"{' ' + str(held_sets[:10]) if held_sets else ''}")
    print("\ncompleteness per magnitude bin")
    print(table.to_string(index=False, float_format=lambda v: f"{v:.3f}"))
    tot = rows[["detected", "alerted", "sent", "in_field"]].sum()
    clean = rows["in_field"] & (rows["flags"] == 0)
    print(f"\nall: injected {len(rows)}, detected {tot['detected']}, alerted {tot['alerted']}, sent {tot['sent']};"
          f" detected in their image's own field {tot['in_field']}, of them unflagged {int(clean.sum())},"
          f" alerted {int(rows.loc[clean, 'alerted'].sum())};"
          f" offset median {rows['offset_arcsec'].median():.3f} arcsec,"
          f" flux ratio median {rows['flux_ratio'].median():.3f}")
    if per_sca["sca"].nunique() > 1:
        s = rows.groupby("sca").agg(injected=("src_id", "size"), detected=("detected", "mean"),
                                    alerted=("alerted", "mean"), sent=("sent", "mean"))
        print("\nper SCA (fractions over all magnitudes)")
        print(s.to_string(float_format=lambda v: f"{v:.3f}"))
    print("\npurity per packet magnitude bin (injected / bright-flagged / other)")
    print(pur.to_string(index=False, float_format=lambda v: f"{v:.3f}"))
    print("\nper epoch: false positives (bright + other) relative to this catalog")
    fp = false_positives(ep)
    print(f"  median {fp.median():.0f}, min {fp.min():.0f}, max {fp.max():.0f} over {len(ep)} epochs;"
          f" median bright {ep['bright'].median():.0f}, other {ep['other'].median():.0f}")
    if len(hist):
        h = hist[["expected", "present", "missing", "late", "undetected"]].sum()
        print(f"\nhistory over {hist['src_id'].nunique()} alerted injected sources, {len(hist)} later packets:"
              f" earlier alerted epochs expected {h['expected']}, present {h['present']}, missing (read but"
              f" absent) {h['missing']}, late (published after the packet's read) {h['late']};"
              f" earlier injected epochs never detected {h['undetected']};"
              f" sources split over more than one object {int((hist['objects'] > 1).sum())} packets")
    if a.rate_target or a.rb_cut:
        n_images = len(m["diffs"])
        rb = packets.merge(data["sources"][["job", "sid", "rb"]].rename(columns={"job": "source_job"}),
                           on=["source_job", "sid"], how="left")["rb"]
        print(f"\ncuts on rb (rb > t), over {n_images} official difference images, {len(packets)} alerts,"
              f" {int(rb.isna().sum())} with null rb")
        for target in a.rate_target:
            cut, rate = loosest_cut(rb, n_images, target)
            print(f"  rate target {target:g}: loosest cut {cut:.6f}, alerts an image {rate:.2f}")
        for cut in a.rb_cut:
            hit = rows["alerted"].to_numpy() & above(rows["rb"], cut)
            print(f"  cut {cut:.6f}: alerted {int(hit.sum())} of {len(rows)} ({hit.mean():.3f}),"
                  f" alerts an image {above(rb, cut).sum() / n_images:.2f}")
    print(f"\nwritten to {out_dir} in {time.perf_counter() - t0:.0f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
