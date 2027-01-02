"""The injected-copies duty: an injected copy, with its truth, of every arrival admitted at a label that names a
version of the synthetic catalogue.

What it keeps
-------------
A label names a catalogue version, or none (``processing_versions.injected``, ``rapidpipe vpo candidate
--injected``). For each arrival admitted at a label that is not retired and names one, and that has a kept copy,
the duty keeps the copy ``rapidpipe inject`` makes: the delivered file with the synthetic sources rendered in,
and its truth. At a label whose run says ``[reference.generations] injected_at_second_pass`` that is the arrivals the
``products`` duty found to have an injected side (:mod:`rapidpipe.vpo.products`, "Under the rule doubling"), and no
other. A copy belongs to the arrival and the version, not to the label: two labels of one version share it.

The copies' root is ``s3://<the bucket of the store other-kept>/injected/<version>/``, outside every label's
prefix (no label may be named ``injected``), and holds, each written once:

- ``l2/<file set>/<date>.asdf``, the copy, in the kept copies' layout and under its kept copy's own date;
- ``catalog/truth/<file set>/<date>.parquet``, its truth;
- ``catalog/sources/<file set>/<date>.parquet``, the sources drawn on that frame, which may be none.

The draw
--------
Each part of the sky is drawn on the first frame taken that covers it (:mod:`rapidpipe.science.injection.catalogue`),
in this process, a frame at a time. It reads the tree of the kept copy (its WCS and start), the outlines of the
frames recorded before it that reach the same fields and, only where some of its sky is still open, the SOC's
source catalogue of the frame, ``<file set>_cat.parquet`` at the archive's door (:func:`rapidpipe.vpo.fetch.download`).

A frame whose source catalogue is not to be had closes no sky and is not rendered, and is asked for again an hour
later: it is ``waiting`` when the archive holds none, and ``failed`` when the archive refused or did not answer twice,
the second time asked at once and from the door (:class:`Archive`). After :data:`SILENT` such frames in a row the pass
asks the archive for nothing more, and goes on with the frames that need nothing of it.

What must hold is that no copy lacks a source whose light reaches it. So one pass runs at a time
(:func:`rapidpipe.vpo.products.only_pass`), a frame's outline is recorded before its sources are written, and a
pass begins with the files a cut-off one may have written and not counted (:meth:`Record.uncounted`). A frame
drawn again after a cut-off pass draws only outside every other frame's outline, whenever that was recorded.

The render
----------
One Batch job a copy, ``rapidpipe inject``, on the production job definition's newest revision and not a label's,
since every label reads the copy. It is given the sources of every frame that reaches a field the frame reaches
and drew any. It writes the copy last and never writes one twice, so a render submitted twice, as after a pass cut
off between Batch's answer and the record, makes one copy.

One pass
--------
1. Count the sources files a cut-off pass left, and settle the renders that ended: where the copy is there, it is
   recorded (``made``), its place, its truth's and when it was written, and the row never changes again; else the
   render ``failed``, with Batch's reason.
2. The arrivals owed a copy, in order of first sight, delivery and file set: draw, submit. A render in flight, a
   waiting frame and a failure less than an hour old (:data:`RETRY_AFTER`) are passed over, and only a render
   submitted counts against the bound (:data:`RENDERS`). A frame that cannot be read or drawn on is ``failed``
   with its reason. After a submission Batch refuses the pass submits nothing more.

With no such label a pass reads the labels, does nothing and says so. The record is the table ``injected_copies``.

``did``: ``made`` (copies recorded by this pass), ``drawn`` (frames) and ``sources`` (their sources),
``submitted``, ``rendering`` and ``waiting`` (after it: the archive holds no source catalogue, or was not asked),
``failing``, ``backlog`` and ``oldest_hours``, and, when there are any, ``no injected side``: the admitted arrivals that
no label of their version owes a copy, in none of the others; and ``requests_failed``: the pass's requests to the archive
that it refused or did not answer, by reason, those whose second ask was answered included.

The backlog is the arrivals owed a copy and not recorded ``made``: failing, waiting and rendering ones are in it.
Its age is the oldest's from its admission, the first at any label of the version.
"""

from __future__ import annotations

import contextlib
import datetime
import io
import json
import os
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any

from rapidpipe.exitcodes import ExitCode
from rapidpipe.products import parameters, storage
from rapidpipe.science.injection import catalogue
from rapidpipe.science.injection.frame import frame_of, tree_bytes
from rapidpipe.vpo import calibration, failing, fetch, products
from rapidpipe.vpo.store import Store

WHO = "rapidpipe-vpo-injected-copies"
#: Renders a pass submits at most.
RENDERS = 500
#: Seconds from a failure, or from a source catalogue found missing, to the next try.
RETRY_AFTER = fetch.RETRY_AFTER
#: Frames in a row the archive refused or did not answer, each asked for twice, after which a pass asks for no more.
SILENT = 3
#: What a render asks for: it uses about 2 GiB (measured 2026-12-30).
MEMORY_MIB = 4096
#: Under the copies' root: the copies, their truth (as ``rapidpipe inject`` writes both) and the drawn sources.
COPIES, TRUTH, SOURCES = "l2", "catalog/truth", "catalog/sources"


class Waits(Exception):
    """The frame's source catalogue is not to be had. ``state`` is what the frame is recorded as: ``waiting`` when the
    archive holds none, ``failed`` when it refused or did not answer, None (nothing is recorded) when it was not asked."""

    def __init__(self, why: str, state: str | None):
        super().__init__(f"no source catalogue: {failing.cut(why, 300)}")
        self.state = state


class Record:
    """The labels, their admissions and the table ``injected_copies``, on ``conn``. Each call commits."""

    def __init__(self, conn: Any):
        self.conn = conn

    def _rows(self, sql: str, params: tuple = ()) -> list[dict]:
        with self.conn.cursor() as cur:
            cur.execute(sql, params)
            names = [d[0] for d in cur.description]
            found = [dict(zip(names, r)) for r in cur.fetchall()]
        self.conn.commit()
        return found

    def versions(self) -> list[str]:
        """The catalogue versions the labels not retired name."""
        return [r["injected"] for r in self._rows("SELECT DISTINCT injected FROM processing_versions"
                                                  " WHERE retired_at IS NULL AND injected IS NOT NULL ORDER BY 1")]

    def owed(self) -> list[dict]:
        """The arrivals owed a copy, in the order they are taken, each with what is recorded of it."""
        return self._rows(
            "SELECT v.injected AS version, a.file_set, a.delivered, coalesce(c.kept_url, a.kept_url) AS kept_url,"
            " min(m.admitted_at) AS admitted_at, c.state, c.reason, c.changed_at, c.fields, c.sources, c.batch_job_id,"
            " coalesce(c.renders, 0) AS renders"
            " FROM processing_versions v JOIN runs r ON r.id = v.run JOIN admissions m ON m.label = v.label"
            " JOIN arrivals a ON a.file_set = m.file_set AND a.delivered = m.delivered"
            " LEFT JOIN injected_copies c ON c.version = v.injected AND c.file_set = a.file_set AND c.delivered = a.delivered"
            " WHERE v.retired_at IS NULL AND v.injected IS NOT NULL AND a.kept_url IS NOT NULL AND c.state IS DISTINCT FROM 'made'"
            f" AND {products.has_side('m', 'r')}"
            " GROUP BY v.injected, a.file_set, a.delivered, c.version, c.file_set, c.delivered"
            " ORDER BY a.first_seen, a.delivered, a.file_set, v.injected")

    def sideless(self) -> int:
        """How many admitted arrivals no label of their version owes a copy (:data:`rapidpipe.vpo.products.NO_SIDE`)."""
        return self._rows("SELECT count(*) AS n FROM (SELECT FROM processing_versions v JOIN runs r ON r.id = v.run"
                          " JOIN admissions m ON m.label = v.label WHERE v.retired_at IS NULL AND v.injected IS NOT NULL"
                          " GROUP BY v.injected, m.file_set, m.delivered"
                          f" HAVING NOT bool_or({products.has_side('m', 'r')})) none")[0]["n"]

    def uncounted(self) -> list[dict]:
        """The frames with an outline whose sources file is not known to be written."""
        return self._rows("SELECT version, file_set, delivered, kept_url FROM injected_copies"
                          " WHERE outline IS NOT NULL AND sources IS NULL AND state <> 'made'")

    def near(self, row: dict, fields: list[int]) -> list[dict]:
        """The other frames recorded at the row's version that reach any of ``fields``."""
        return self._rows("SELECT file_set, delivered, kept_url, outline, sources FROM injected_copies WHERE version = %s"
                          " AND fields && %s::integer[] AND (file_set, delivered) <> (%s, %s) ORDER BY file_set, delivered",
                          (row["version"], fields, row["file_set"], row["delivered"]))

    def write(self, row: dict, **values: Any) -> None:
        """Set ``values`` on the row's record, made if it is new; one that is ``made`` never changes. With a
        ``state``, its ``reason`` (none unless given) and time are set too."""
        if "state" in values:
            values = {"reason": None, "changed_at": datetime.datetime.now(datetime.timezone.utc), **values}
        key = {k: row[k] for k in ("version", "file_set", "delivered")}
        whole = {**key, **values}
        with self.conn.cursor() as cur:
            if "state" in values:
                cur.execute(f"INSERT INTO injected_copies ({', '.join(whole)}) VALUES ({', '.join(['%s'] * len(whole))})"
                            " ON CONFLICT (version, file_set, delivered) DO UPDATE SET "
                            + ", ".join(f"{c} = EXCLUDED.{c}" for c in values) + " WHERE injected_copies.state <> 'made'",
                            tuple(whole.values()))
            else:
                cur.execute(f"UPDATE injected_copies SET {', '.join(f'{c} = %s' for c in values)} WHERE version = %s"
                            " AND file_set = %s AND delivered = %s AND state <> 'made'", (*values.values(), *key.values()))
        self.conn.commit()
        row.update(values)


class Supply:
    """What the duty reads and starts outside the database: the copies' root, a kept copy's frame, the archive's
    source catalogues, and Batch."""

    def __init__(self, batch: Any = None):
        self._batch, self._s3, self._bucket = batch, None, None

    @property
    def batch(self) -> Any:
        if self._batch is None:
            from rapidpipe import launch
            self._batch = launch.batch_client()
        return self._batch

    def root(self, version: str) -> str:
        """The copies' root of a catalogue version."""
        if self._bucket is None:
            import boto3
            name = parameters.full_name("pipeline/s3/other-kept-bucket")
            self._bucket = boto3.client("ssm").get_parameter(Name=name)["Parameter"]["Value"]
        return f"s3://{self._bucket}/injected/{version}"

    def frame(self, url: str) -> dict:
        """The frame of the kept copy ``url``."""
        if not url.endswith(".asdf"):
            raise ValueError("its kept copy is not the SOC's ASDF, which is what a copy is made from")
        self._s3 = self._s3 or storage.s3_client()
        return frame_of(url, tree_bytes(url, self._s3))

    def source_catalogue(self, file_set: str) -> Any:
        """The SOC's source catalogue of a file set; :class:`rapidpipe.vpo.fetch.Absent` when there is none."""
        import pandas as pd

        with tempfile.TemporaryDirectory(prefix="vpo-injected-copies-") as scratch:
            path = Path(scratch) / "cat.parquet"
            if not fetch.download(file_set, path, "_cat.parquet")["md5_ok"]:
                raise RuntimeError("the download's MD5 differs from the object's content-md5")
            return pd.read_parquet(path, columns=["ra", "dec", "is_extended", "kron_abmag", "fluxfrac_radius_50"])

    def submit(self, row: dict, catalogues: list[str]) -> str:
        """The row's render submitted; its Batch job's id."""
        settings, env, root = products.load_settings(), parameters.environment(), self.root(row["version"])
        prefix = os.environ.get("RAPIDPIPE_BATCH_JOB_NAME_PREFIX") or "rapid"
        return self.batch.submit_job(
            jobName=f"{prefix}-inject-{row['version']}-{row['file_set']}",
            jobQueue=settings["queue"].format(env=env), jobDefinition=settings["production_definition"].format(env=env),
            containerOverrides={
                "command": ["inject", "--source", row["kept_url"], *(a for c in catalogues for a in ("--catalogue", f"{root}/{c}")),
                            "--version", row["version"], "--calibration", calibration.destination(), "--destination", root],
                "resourceRequirements": [{"type": "MEMORY", "value": str(MEMORY_MIB)}]})["jobId"]

    def ended(self, ids: list[str]) -> dict[str, str]:
        """Of the Batch jobs ``ids`` those that ended, each with how; one Batch no longer describes has ended."""
        from rapidpipe.foundation.loop import BATCH_ACTIVE

        held = {j["jobId"]: j for i in range(0, len(ids), 100) for j in self.batch.describe_jobs(jobs=ids[i:i + 100])["jobs"]}
        return {i: _how(held.get(i)) for i in ids if i not in held or held[i]["status"] not in BATCH_ACTIVE}


class Archive:
    """The archive in one pass: a frame's source catalogue, asked for once more when it is refused or not answered,
    until :data:`SILENT` frames in a row failed both asks. ``failed`` has the reason of every request that failed."""

    def __init__(self, supply: Any):
        self.supply, self.silent, self.failed = supply, 0, []

    def source_catalogue(self, file_set: str) -> Any:
        """The source catalogue of a file set, or :class:`Waits`."""
        if self.silent == SILENT:
            raise Waits("the archive did not answer earlier in the pass", None)
        for _ in range(2):
            try:
                known = self.supply.source_catalogue(file_set)
            except fetch.Absent as exc:                         # an answer
                self.silent = 0
                raise Waits(str(exc), "waiting") from exc
            except Exception as exc:  # noqa: BLE001 - whatever kept the file from being had
                why = str(exc) or type(exc).__name__
                self.failed.append(why)
            else:
                self.silent = 0
                return known
        self.silent += 1
        raise Waits(why, "failed")


def _how(job: dict | None) -> str:
    """How a Batch job ended, in a line."""
    if job is None:
        return "Batch no longer describes its render, and there is no copy"
    code = job.get("container", {}).get("exitCode")
    named = f", exit {code}" + (f" ({ExitCode(code).name})" if code in set(ExitCode) else "") if code is not None else ""
    return f"its render ended {job['status']}{named}: {job.get('statusReason') or 'no reason given'}"


def _key(kind: str, row: dict, suffix: str) -> str:
    """Where, under the copies' root, the row's file of ``kind`` is, named as its kept copy is."""
    return f"{kind}/{row['file_set']}/{PurePosixPath(row['kept_url']).stem}{suffix}"


def _count(body: bytes) -> int:
    """How many sources a sources file holds."""
    import pyarrow.parquet as pq
    return pq.read_metadata(io.BytesIO(body)).num_rows


def _sources(row: dict, frame: dict, near: list[dict], archive: Archive) -> list[dict]:
    """The sources the row's frame adds to those of the frames ``near`` it. :class:`Waits` without its source
    catalogue, which is asked for only where some of its sky is open."""
    numbers = catalogue.load_version(row["version"])
    margin, earlier = numbers["positions"]["margin"], [n["outline"] for n in near]
    fields = [f for f in catalogue.fields_of(frame, margin) if catalogue.coverage(f, frame, margin, earlier) > 0]
    if not fields:
        return []
    known = archive.source_catalogue(row["file_set"])
    return [s for f in fields for s in catalogue.draw_field(f, frame, earlier, known, numbers)]


def _draw(record: Any, supply: Any, store: Store, row: dict, archive: Archive) -> tuple[bytes, dict]:
    """What the row's frame adds, as its sources file, and what is recorded of the frame. Nothing is written."""
    frame = supply.frame(row["kept_url"])
    fields = catalogue.fields_of(frame, -(catalogue.EDGE + catalogue.SLACK))
    seen = {"kept_url": row["kept_url"], "outline": json.dumps(catalogue.outline(frame)), "fields": fields}
    if there := store.get(_key(SOURCES, row, ".parquet")):      # another arrival has the same kept copy
        return there, seen
    rows = _sources(row, frame, record.near(row, fields), archive)
    with tempfile.TemporaryDirectory(prefix="vpo-injected-copies-") as scratch:
        path = Path(scratch) / "sources.parquet"
        catalogue.write_catalogue(rows, row["version"], path)
        return path.read_bytes(), seen


def _resting(row: dict, now: datetime.datetime) -> bool:
    return row["state"] in ("waiting", "failed") and (now - row["changed_at"]).total_seconds() < RETRY_AFTER


def figure(rows: list[dict], now: datetime.datetime, sideless: int, unasked: int = 0) -> dict:
    """What a line says of the arrivals ``rows`` owed a copy, and of the ``sideless`` ones, owed none; ``unasked`` more
    wait because the pass had stopped asking the archive."""
    states = [r["state"] for r in rows]
    return {"rendering": states.count("rendering"), "waiting": states.count("waiting") + unasked,
            "failing": failing.summary(r["reason"] for r in rows if r["state"] == "failed"),
            **({products.NO_SIDE: sideless} if sideless else {}), "backlog": len(rows),
            "oldest_hours": round(max((now - r["admitted_at"]).total_seconds() for r in rows) / 3600, 1) if rows else None}


def run(record: Any, supply: Any, dry: bool, now: datetime.datetime | None = None, renders: int = RENDERS) -> dict:
    """One pass against ``record`` and ``supply`` (:class:`Record` and :class:`Supply`, or a test's): see the
    module's text."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    if not record.versions():
        return {"nothing_done": "no label names a catalogue version", "failing": {}, "backlog": 0, "oldest_hours": None}
    if dry:
        rows = record.owed()
        ready = sum(r["state"] != "rendering" and not _resting(r, now) for r in rows)
        return {"would_submit": min(ready, renders), **figure(rows, now, record.sideless())}
    did = {"made": 0, "drawn": 0, "sources": 0, "submitted": 0}
    for row in record.uncounted():
        if body := Store(supply.root(row["version"])).get(_key(SOURCES, row, ".parquet")):
            record.write(row, sources=_count(body))
    rows = record.owed()
    did["made"] = _settle(record, supply, [r for r in rows if r["state"] == "rendering"])
    archive, unasked = Archive(supply), 0
    for row in rows:
        if did["submitted"] == renders:
            break
        if row["state"] in ("rendering", "made") or _resting(row, now):
            continue
        store = Store(supply.root(row["version"]))
        if row["sources"] is None:
            try:
                body, seen = _draw(record, supply, store, row, archive)
            except Waits as why:
                if why.state:
                    record.write(row, state=why.state, reason=str(why))
                elif row["state"] not in ("waiting", "failed"):   # else it is counted as its last try left it
                    unasked += 1
                continue
            except Exception as exc:  # noqa: BLE001 - one frame's failure holds no other
                record.write(row, state="failed", reason=failing.cut(f"{type(exc).__name__}: {exc}", 300))
                continue
            # A failure here ends the pass: whether the file was written is then not known, and the next
            # pass finds out before it draws anything.
            record.write(row, state="drawn", **seen)
            store.put_new(_key(SOURCES, row, ".parquet"), body)
            record.write(row, sources=_count(body))
            did["drawn"] += 1
            did["sources"] += row["sources"]
        near = [n for n in record.near(row, row["fields"]) if n["sources"]]
        catalogues = sorted({_key(SOURCES, n, ".parquet") for n in [*near, row]})
        try:
            batch_id = supply.submit(row, catalogues)
        except Exception as exc:  # noqa: BLE001 - Batch's refusal: the rest wait for the next pass
            record.write(row, state="failed", reason=failing.cut(f"its render was not submitted: {type(exc).__name__}: {exc}", 300))
            break
        record.write(row, state="rendering", batch_job_id=batch_id, renders=row["renders"] + 1)
        did["submitted"] += 1
    return {**did, **figure(record.owed(), now, record.sideless(), unasked),
            **({"requests_failed": failing.summary(archive.failed)} if archive.failed else {})}


def _settle(record: Any, supply: Any, rows: list[dict]) -> int:
    """The renders of ``rows`` that ended, each recorded ``made`` or ``failed``; how many were made."""
    made, ended = 0, supply.ended([r["batch_job_id"] for r in rows]) if rows else {}
    for row in rows:
        if row["batch_job_id"] not in ended:
            continue
        root = supply.root(row["version"])
        copy = _key(COPIES, row, ".asdf")
        if there := Store(root).head(copy):
            record.write(row, state="made", copy_url=f"{root}/{copy}", truth_url=f"{root}/{_key(TRUTH, row, '.parquet')}",
                         made_at=there["modified"])
            made += 1
        else:
            record.write(row, state="failed", reason=ended[row["batch_job_id"]])
    return made


def work(store: Store, dry: bool) -> dict:
    """One pass of the duty (the VPO's ``work``): see the module's text. Beside another pass it does nothing,
    and says what is outstanding."""
    from rapidpipe.db.connection import connect

    def connection() -> Any:
        return connect(application_name=WHO)
    with contextlib.nullcontext(True) if dry else products.only_pass(connection, WHO) as mine, connection() as conn:
        record = Record(conn)
        if not mine:
            return {"nothing_done": "another pass is running",
                    **figure(record.owed(), datetime.datetime.now(datetime.timezone.utc), record.sideless())}
        return run(record, Supply(), dry)
