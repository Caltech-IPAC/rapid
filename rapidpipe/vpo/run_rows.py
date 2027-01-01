"""A run's rows and files, as the score of injected sources reads them (``rapidpipe.science.injection.score``).

:func:`load` gives a run's images, references, detections and alerts, of the whole run, of some exposures or of one
image, and :func:`inspector` what its published files say of a source that was not detected. The
``injected-score`` duty reads a pair of images through this module, and ``scripts/completeness.py`` a run.

Under ``[reference.generations] rule = "doubling"`` an image's difference, source rows and packet set are its
search's (:func:`searches`), whatever difference is official since: a history difference takes the search's bindings
and makes no alert. Its reference is the one its search was given, and an image the rule does not search is
``not_searched`` and has none. A label's injected run is asked with its delivered side handed over, as its planner
was (:func:`_rule`). Under ``"once"`` they are the run's official ones.

An image's noise is its L2 file's limiting magnitude over ``[intake] limmag_nsigma``. Under ``"once"`` an image without a
difference is given the official reference of its field and filter. A set is held when the quality gate says so
(``rapidpipe.foundation.gate``), whether or not the run sends. A published file is read where its manifest says it
was put, the job's own prefix or the expiring one beside it.
"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

from rapidpipe.products import stores
from rapidpipe.science.injection import score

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


def _only(table: str, expids: list[int] | None, sca: int | None) -> tuple[str, tuple]:
    """The condition that keeps ``table``'s rows to ``expids`` and to the detector ``sca``, each when given."""
    kept = [(f" AND {table}.expid = ANY(%s)", expids), (f" AND {table}.sca = %s", sca)]
    return "".join(c for c, v in kept if v is not None), tuple(v for _, v in kept if v is not None)


def searches(q, run: int) -> list[int] | None:
    """Under the rule ``doubling``, the run's search of each image, by job: the last one published and bound, whether
    or not a history difference has replaced it since. ``None`` under ``once``. ``q`` as :func:`detections`'s."""
    from rapidpipe.foundation import generations

    (row,) = q("SELECT settings FROM runs WHERE id = %s", (run,))
    if generations.rule_of(_body(row["settings"])) != generations.DOUBLING:
        return None
    return [r["job"] for r in q(
        "SELECT max(id) AS job FROM jobs WHERE run = %s AND stage = 'difference' AND state = 'published'"
        " AND refusal IS NULL AND scope ->> 'purpose' = %s"
        " GROUP BY scope ->> 'expid', scope ->> 'sca', scope ->> 'fid' ORDER BY 1", (run, generations.SEARCH))]


def _body(settings: dict) -> dict:
    """A run's settings body, from its row's ``settings``."""
    return settings.get("settings", settings)


def _rule(conn, q, run: int) -> dict:
    """What the planner of a run under ``doubling`` has each image searched against, by ``(expid, sca)``: an injected
    side's follows the delivered run of its label."""
    from rapidpipe.foundation import loop

    side = q("SELECT run FROM processing_versions WHERE injected_run = %s", (run,))
    handed = loop.hand_over(loop.snapshot(conn, side[0]["run"])) if side else None
    return {k[:2]: s for k, s in loop.image_searches(loop.snapshot(conn, run), handed).items()}


def detections(q, run: int, expids: list[int] | None = None, sca: int | None = None) -> pd.DataFrame:
    """Every detection of the run's official source sets, or of its :func:`searches`, of ``expids`` and ``sca`` when given (:data:`DETECTIONS`).

    From each set's ``xsources.parquet``, since the database holds only those that can trigger or be
    matched. ``q`` is a query callable returning dicts. ``sid`` is the ``xsid``, so a packet's
    ``(source_job, sid)`` joins its trigger; ``fluxfit`` is the fit's, else the 3 px aperture's;
    ``flags`` are SExtractor's and ``rb`` the RuBR-AT score."""
    from rapidpipe.foundation.published import read_file

    only, values = _only("d", expids, sca)
    of = searches(q, run)
    joined, kept = (("official o JOIN jobs j ON j.id = o.job", "o.closed_at IS NULL AND o.product = 'sources' AND j.run = %s")
                    if of is None else ("jobs j", "j.id = ANY(%s)"))
    sets = q("SELECT d.job, d.field, j.manifest ->> 'prefix' AS prefix, x.value ->> 'path' AS path"
             f" FROM {joined} JOIN diffimages d ON d.job = j.id"
             " CROSS JOIN LATERAL jsonb_array_elements(j.manifest -> 'outputs') x"
             f" WHERE {kept} AND x.value ->> 'table' = 'xsources'"
             + only + " ORDER BY d.job", (run if of is None else of, *values))
    client = _client(s["prefix"] for s in sets)

    def read(s: dict) -> pd.DataFrame:
        f = read_file(s["prefix"].rstrip("/") + "/" + s["path"],
                      ("xsid", "expid", "sca", "ra", "dec", "fluxfit", "snrfit", "fluxap1", "flags", "rb", "field",
                       "isdiffpos"), client).to_pandas()
        fit, snr = f["fluxfit"].astype(float), f["snrfit"].astype(float)
        return f.assign(job=s["job"], sid=f["xsid"], in_field=f["field"] == s["field"], rb=f["rb"].astype(float),
                        fluxfit=fit.where(fit.notna() & snr.notna() & (snr != 0), f["fluxap1"]))[DETECTIONS]

    return _files(sets, read, DETECTIONS)


def alerts(q, run: int, expids: list[int] | None = None, sca: int | None = None) -> pd.DataFrame:
    """Every alert of the run's official packet sets, of ``expids`` and ``sca`` when given (:data:`ALERTS`), from each set's
    index file; ``sent``: its set was sent."""
    from rapidpipe.foundation.published import read_file

    only, values = _only("p", expids, sca)
    sets = q("SELECT p.job, p.index_filename, j.kafka_published_at IS NOT NULL AS sent"
             " FROM packets_official p JOIN jobs j ON j.id = p.job WHERE p.run = %s AND p.npackets > 0"
             + only + " ORDER BY p.job", (run, *values))
    client = _client(s["index_filename"] for s in sets)
    return _files(sets, lambda s: read_file(s["index_filename"], [c for c in ALERTS if c not in ("job", "sent")], client)
                  .to_pandas().assign(job=s["job"], sent=s["sent"]), ALERTS)


#: An L2 row's corners, in order around the frame.
CORNERS = ", ".join(f"l.ra{i}, l.dec{i}" for i in range(1, 5))


def load(conn, run_id: int, expids: set[int] | None = None, sca: int | None = None) -> dict:
    """A run's rows, as :func:`rapidpipe.science.injection.score.score` reads them, with its ``dataset``,
    ``settings``, ``names`` (the dataset's ``exposure_ids``, name to id) and each difference's published
    ``files``. ``expids`` keeps to those exposures and ``sca`` to that detector."""
    import psycopg2.extras

    from rapidpipe.foundation import generations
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
    body = _body(run["settings"])
    dataset, intake = run["dataset"], body["intake"]
    names = {r["name"]: r["expid"] for r in q("SELECT name, expid FROM exposure_ids WHERE dataset = %s", (dataset,))}
    sample = sorted(int(e) for e in (expids if expids is not None else names.values()))
    one, of = _only("l", sample, sca)
    l2 = table("SELECT expid, sca, fid, field, limmag, zptmag FROM l2files_official l WHERE dataset = %s" + one, (dataset, *of),
               ["expid", "sca", "fid", "field", "limmag", "zptmag"])
    searched = searches(q, run_id)
    made_by = ("diffimages_official d", "d.run = %s", run_id) if searched is None else (
        "diffimages d", "d.job = ANY(%s)", searched)
    one, of = _only("d", sample, sca)
    diffs = q("SELECT d.expid, d.sca, d.job, d.rfid, j.image_digest, j.manifest ->> 'prefix' AS prefix,"
              " j.manifest #> '{difference,published,files}' AS files, j.manifest -> 'files' AS stored,"
              f" j.manifest ->> 'expiring_prefix' AS expiring FROM {made_by[0]}"
              f" JOIN jobs j ON j.id = d.job WHERE {made_by[1]}" + one, (made_by[2], *of))
    made = pd.DataFrame(diffs, columns=["expid", "sca", "job", "rfid", "image_digest"])
    one, of = _only("p", sample, sca)
    its, by = ("", ()) if searched is None else (" AND p.source_job = ANY(%s)", (searched,))
    sets = table("SELECT expid, sca, job AS packet_job FROM packets_official p WHERE run = %s" + one + its,
                 (run_id, *of, *by), ["expid", "sca", "packet_job"])
    answers = decide_all(conn, [int(j) for j in sets["packet_job"]], body.get("gate"))
    sets["held"] = [not answers[j]["send"] if j in answers else False for j in sets["packet_job"]]
    images = l2.merge(made, on=["expid", "sca"], how="outer").merge(sets, on=["expid", "sca"], how="left")
    if searched is None:
        other = table("SELECT field, fid, rfid AS other_rfid FROM refimages_official WHERE dataset = %s", (dataset,),
                      ["field", "fid", "other_rfid"])
        images = images.merge(other, on=["field", "fid"], how="left")
    else:
        # The image whose search failed, or is still to run, has the reference it was given. The planner reads the whole
        # run to say so, and is asked only when one of these images has no search.
        rule = _rule(conn, q, run_id) if images["job"].isna().any() else {}
        given = {r["job"]: r["rfid"] for r in q("SELECT job, rfid FROM refimages WHERE job = ANY(%s)", (
            sorted({s.job for s in rule.values() if s.job is not None}),))}
        its_own = [rule.get(k) for k in zip(images["expid"], images["sca"])]
        images["other_rfid"] = pd.Series([given.get(s.job) if s else None for s in its_own], index=images.index, dtype=float)
        images["not_searched"] = [s is not None and s.state == generations.NOT_SEARCHED for s in its_own]
    images["rfid"] = images["rfid"].fillna(images["other_rfid"])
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
            "frames": frames, "sources": detections(q, run_id, only, sca), "alerts": alerts(q, run_id, only, sca),
            "files": {d["job"]: _published(d, body) for d in diffs}}


def _published(difference: dict, body: dict) -> list[str]:
    """Where each file the difference published is, under its run's settings ``body``."""
    if not difference["files"]:
        return []
    aside = {f["path"] for f in difference["stored"] or [] if f["store"] == stores.EXPIRING}
    paths = [f"{body['difference']['paths']['work_subdirectory']}/{name}" for name in difference["files"]]
    return [(difference["expiring"] if p in aside else difference["prefix"]).rstrip("/") + "/" + p for p in paths]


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
        image = next((u for u in files[job] if u.endswith("/sfftdiffimage_masked.fits")), None)
        if image is None:
            return pd.array([pd.NA] * len(rows), dtype="boolean")
        path = get(image, client=client)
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
