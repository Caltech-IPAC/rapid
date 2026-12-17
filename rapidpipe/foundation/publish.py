"""The publisher: load one completed attempt, then bind it if it may (Part 1 statement 6).

A stage writes its files under an immutable prefix that includes its job
id and attempt, and declares its catalog outputs in ``<prefix>/manifest.json``::

    {"outputs": [{"table": "objects", "path": "objects.parquet", "rows": 812,
                  "checksum": "sha256:<64 hex digits>"}, ...]}

``path`` is relative to the prefix; ``rows`` is the rows the stage wrote in
the Parquet file and ``checksum`` the file's SHA-256 in the ``sha256:`` form,
both of which the file must have. A row is in the database only if the
pipeline or a named query searches for it, so an output is one of three kinds,
told by ``loaded``:

- without the key, the whole file is loaded into ``table``, one of
  :data:`PRODUCT_TABLES`; its columns are the table's, without ``job``, which
  the publisher sets;
- ``{"where": {"flags": 0}, "columns": [...], "rows": 310}``, the file is loaded
  in part: those ``columns`` of the rows whose named column equals the value
  given, ``rows`` of them by the stage's count. No row is a valid answer; a
  selection of another number is not;
- ``false``, the file is the product's only record: nothing is loaded, and
  ``table`` is one of :data:`FILE_PRODUCTS`.

A file without the rows the stage made, a selection that is not the
stage's, or a statement that loads fewer rows than it was given raises
:class:`PublishError`: nothing is published. A product kept only as a file
counts no loaded rows, so none is expected of it.

Two optional manifest keys, written by a stage that reads at execution
what Part 1 statement 4 otherwise names at launch (amendment of
2026-10-24): ``reads``, a list of ``{"product", "key", "source_job"}``,
of which the ones no other row gives (:func:`recorded_reads`) become
``input`` rows of the job in ``job_inputs`` when it publishes: the packet job's
forced-photometry window and the members outside it. The list itself stays in
``manifest.json``, complete, and is left out of the manifest the job's row
stores, whose ``prefix`` names the file; and ``catalog``, ``{"dataset",
"fields", "radius"}`` on a difference job, whose founded ``objects`` and
``memberships`` (and, under ``xcatalog``, its ``xobjects`` and
``xmemberships``, recorded as ``xreconcile``) are reconciled under the locks of those fields (each
field that gained an object or a membership and its neighbours) against
the objects founded in them since its read before they load (:mod:`rapidpipe.foundation.catalog`),
the outcome recorded in the stored manifest as ``reconcile``. A catalog the job founded no
object in has nothing to reconcile: its fields are not locked and not read, and its outcome
is recorded with ``objects_between`` null, the read not made (publish-lock).

A third, ``empty_ok``, lists the tables a stage declares may validly load
zero rows (a difference's ``sources`` when nothing passes the cut). The
automatic binding is refused for a job that expects a product whose table
loaded no rows, a table its manifest does not declare included, unless
``empty_ok`` names it: the rows stay published and unbound, the refusal on
the job, as for any refused binding.

Two more let a stage shape its own binding. ``refused``, a reason: the
stage refuses its binding itself (a reference graded status 0), so its
rows load and stay unbound, and the reason is the job's ``refusal``.
``unbound``, a list of tables whose expected keys the stage did not
produce this attempt (a reference whose measured PSF fell back to a set
writes no ``psfs`` rows): the binding leaves those keys out, neither
closing nor opening them, and binds the rest.

The tables of :data:`CHILDREN` keep their rows in child tables that
inherit them (``schema.sql``): those of :data:`DATE_SCA_CHILDREN` one per
UT observation date and SCA, as `dev`'s sources and xsources do, those of
:data:`FIELD_CHILDREN` one per field, the row's object's, as `dev`'s
astroobjects and merges are split. Before the transaction that loads a set,
the publisher makes each child its rows fall in, by ``create_catalog_child``
or ``create_field_child``, in a short transaction of its own, so the lock
inheriting takes on the parent is never held while a set loads; then it
loads each child by bulk ``COPY``, as `dev`'s loaders do
(``pipeline/loadSECatIntoDBSourcesTable.py``), where every other table
takes ``INSERT``. A membership the reconcile attaches to an object in a
field whose child does not yet exist gets that child made inside the
loading transaction. The fields a job's rows went to are recorded in
``job_fields`` with them, so a reader finds a job's children without a parent.

The prefix is a URL, ``file://`` or ``s3://``; each file is read through
:func:`rapidpipe.foundation.prefix.get`.

The publisher returns its own lock and hold timings as ``metrics``, which
:func:`rapidpipe.foundation.local.run_job` adds to the job's ``manifest``
``metrics`` in its write after the commit, so ``job_metrics`` carries them
(publish-lock-metrics): ``publish_lock_fields``, the fields it locked;
``publish_lock_tries``, the lock loop's tries, 1 when the first took
them; ``publish_lock_wait_s``, the loop's start to the locks taken, its
waits between tries included and the verification before it and the
loads below not; ``publish_load_sources_s`` and ``publish_load_xsources_s``,
the ``COPY`` of the tables of :data:`DATE_SCA_CHILDREN`, which no field
lock protects and so load in the publishing transaction before the locks
are taken (publish-hold-trim: 58.0 % of run 234's hold), at the job's first
try, and likewise ``publish_load_<table>_s`` for each
table with no field children (a difference's ``diffimages`` and
``diffimmeta``), whose ``INSERT`` no field lock protects either
(publish-lock); ``publish_hold_s``, the locks taken to the commit's return, when they are
released; and that hold split by the steps run under the locks, each
``publish_hold_<step>_s``: ``between`` (reading the objects founded since
the read), ``attach`` (the reconcile's match), ``load_<table>`` (the
``COPY`` of each table of :data:`FIELD_CHILDREN`, and of every other table
when the locks were not taken at the first try), ``record`` (``job_fields``,
``job_inputs`` and the job row), ``bind`` (the automatic binding) and
``commit``, which sum to ``publish_hold_s`` but for the few statements
between them.

A job that has lost a try takes its locks before it loads (publish-retry).
The first try loads before the locks, which keeps the hold short when
nothing contends. A load before the locks is thrown away when the try then
loses one, and under contention nearly every load was: run 313's
``xsources`` loads summed to 77,006 s over its tries, an estimated 73,000
to 76,000 s of it rolled back, against 12,272 s of hold. So from the second try on a job
looks, takes its locks, and makes those loads under them, once; they are
then steps of the hold (``publish_hold_load_<table>_s``), and the
``publish_load_<table>_s`` of such a job is its first try's load, lost, or
absent when the first try found a lock held. ``job_inputs`` is under the
locks at every try, in one statement: a job's read grows with its run
where a difference image's rows do not. Seconds are wall seconds of ``time.perf_counter``. A job
found published by the loop records none.
"""

from __future__ import annotations

import csv
import hashlib
import io
import itertools
import json
import logging
import math
import random
import time
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any, Iterator

import psycopg2
import pyarrow.parquet as pq
from psycopg2 import sql
from psycopg2.extras import Json, execute_values

from rapidpipe.foundation import catalog as object_catalog
from rapidpipe.foundation.official import NotFound, Refused, apply
from rapidpipe.foundation.prefix import get

#: The tables a manifest may declare outputs for.
PRODUCT_TABLES = frozenset({
    "exposures", "l2files", "refimages", "refimimages", "refimcatalogs", "refimmeta", "diffimages",
    "diffimmeta", "psfs", "sources", "xsources", "objects", "memberships", "xobjects", "xmemberships", "packets",
    "forced", "catalogs",
})

#: The products a stage may keep only as a file (``"loaded": false``): a packet set's catalog
#: matches, the index of its alerts and, under ``[packet] forced_in_database = false``, its
#: forced photometry.
FILE_PRODUCTS = frozenset({"external", "packet_index", "forced"})

#: The products whose reads ``job_inputs`` does not keep, since a kept row gives each: the
#: founding jobs of the objects a difference matched are its memberships' ``object_job`` (those it
#: saw and did not match gave it nothing); a window image's L2 file is its ``diffimages.rid``; the
#: references and exposures of the detections read are those of their own difference images
#: (that job's launch input, and the official ``exposures`` row of the image's exposure).
DERIVED_READS = frozenset({"objects", "xobjects", "l2files", "refimages", "exposures"})

#: The product tables whose rows live in child tables, one per UT observation date
#: (``mjdobs``) and SCA, loaded by ``COPY``.
DATE_SCA_CHILDREN = frozenset({"sources", "xsources"})

#: The product tables whose rows live in child tables, one per field (the row's
#: object's), loaded by ``COPY``.
FIELD_CHILDREN = frozenset({"objects", "memberships", "xobjects", "xmemberships", "forced"})

#: The refusal of a job published under a run that is not live: its rows published unbound, as such a
#: run's are meant to be (``rapidpipe.foundation.account`` tells it from a failure by this text).
NOT_LIVE = "run {run} is not live for its survey and dataset"

#: Every product table whose rows live in child tables.
CHILDREN = DATE_SCA_CHILDREN | FIELD_CHILDREN

#: The longest and the first wait, seconds, before a publisher that found a field's lock held
#: tries again (full jitter, doubling): it waits with no pool connection, so the cap bounds
#: only how late it sees the lock free.
LOCK_RETRY_CAP_S = 10.0
LOCK_RETRY_INITIAL_S = 0.5


def lock_wait(tries: int) -> float:
    """Seconds to wait before try ``tries + 1`` of a field's lock: full jitter under a doubling
    capped at :data:`LOCK_RETRY_CAP_S`. The doubling stops at the cap, so a publisher that has
    tried a thousand times still waits (run 229: ``0.5 * 2 ** 1024`` overflowed a float and
    failed 945 finished differences after about 85 minutes of tries)."""
    doublings = min(tries, math.ceil(math.log2(LOCK_RETRY_CAP_S / LOCK_RETRY_INITIAL_S)))
    return random.uniform(0, min(LOCK_RETRY_CAP_S, LOCK_RETRY_INITIAL_S * 2 ** doublings))


class PublishError(Exception):
    """An attempt whose manifest or declared outputs could not be verified; nothing was published."""


def _rollback(conn) -> None:
    """Roll back after a failure, keeping that failure the one raised.

    A connection dropped mid-statement raises ``OperationalError`` (exit 75,
    so Batch repeats the job); its rollback then raises ``InterfaceError:
    connection already closed``, which replaced it and exited 70 (run 313's
    packet job 315887, mid-COPY). A closed connection has nothing to roll back.
    """
    with suppress(psycopg2.InterfaceError, psycopg2.OperationalError):
        conn.rollback()


def publish(conn, job_id: int, attempt: int, prefix: str) -> dict[str, Any]:
    """Publish ``attempt`` of job ``job_id`` from ``prefix`` in one transaction.

    In order: if the job is already published, stop (a retry never
    touches a file); verify every declared output and make the child
    tables its rows need, and commit that; lock the job row and stop if
    it was published meanwhile; when no lock of the fields its catalogs
    name is held, load its ``sources`` and ``xsources`` into their
    children by ``COPY`` and each output with no children into its
    table, and take those locks, all or none; when any is
    held roll back, those loads with it, and try again after a jittered
    wait (never waiting on a lock while holding a connection), from then
    on taking the locks first and making those loads under them; reconcile
    its catalogs; load each output with field children into them
    by ``COPY``, with ``job`` set; record the attempt, manifest,
    state and ``ended`` (the commit's moment, which the caller moves to
    its own end); then, inside a savepoint, bind the job's ``expects``
    keys if its run is live for its survey and dataset, recording a
    refusal on the job instead when the binding is refused.

    It runs no ``ANALYZE``: autovacuum keeps the tables' statistics. Each
    ``ANALYZE`` takes its table's self-conflicting lock until its
    transaction ends, so a post-commit ``ANALYZE`` serialised every
    publisher behind the first table they shared (run 215: 794 sessions
    queued, 376 published differences held on their hosts to the attempt
    timeout); the stages' reads of a child plan the same with or without
    its statistics (publish-analyze's plan check).

    Returns ``{"job", "attempt", "published", "group", "refusal", "live"}``:
    ``published`` is whether this call published, ``group`` the automatic
    binding's change group or ``None``, ``live`` whether the job's run was
    live when it bound (``None`` when the job expects nothing, or was
    already published); a call that published adds ``metrics``, its lock
    and hold timings (the module's docstring), seconds to 3 decimals.
    """
    root = prefix.rstrip("/") + "/"
    manifest = rows = None
    children: dict[str, dict[Any, str]] = {}
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT state FROM jobs WHERE id = %s", (job_id,))
            row = cur.fetchone()
            if row is None:
                raise NotFound(f"job {job_id} does not exist")
            if row[0] != "published":
                manifest = _verified_manifest(root)
                rows = {output["table"]: _rows(get(root + output["path"]), output)
                        for output in manifest["outputs"] if output.get("loaded") is not False}
                children = _children(cur, rows)
        conn.commit()
    except BaseException:
        _rollback(conn)
        raise
    # The locks are of the catalogs the job founded an object in: one it founded nothing in is
    # not reconciled (``_reconcile``), and its memberships go onto objects already published.
    founding = [key for key, table, _ in RECONCILED if key in (manifest or {}) and rows.get(table)]
    locked = sorted({f for key in founding for f in object_catalog.fields(manifest[key])})
    # Both catalogs of a job are its dataset's; the locks are the dataset's, not the run's.
    dataset = next((manifest[key]["dataset"] for key in founding), None)
    hold: dict[str, float] = {}
    unlocked: dict[str, float] = {}
    try:
        started = time.perf_counter()
        for tries in itertools.count():
            with conn.cursor() as cur:
                cur.execute("SELECT state, run, published_attempt, refusal FROM jobs"
                            " WHERE id = %s FOR UPDATE", (job_id,))
                state, run, published_attempt, refusal = cur.fetchone()
                if state == "published":
                    conn.commit()
                    return {"job": job_id, "attempt": published_attempt, "published": False,
                            "group": None, "refusal": refusal, "live": None}
                if not object_catalog.held(cur, dataset, locked):
                    # What no field lock protects and the reconcile does not change loads here
                    # at the first try, which a lost lock below rolls back; a job that has lost
                    # a try takes its locks first and makes these loads under them, once.
                    if not tries:
                        _load_unprotected(cur, rows, children, job_id, unlocked)
                    if object_catalog.try_lock(cur, dataset, locked):
                        break
            conn.rollback()
            time.sleep(lock_wait(tries))
        taken = time.perf_counter()
        if tries:
            logging.getLogger(__name__).info("job %d: the locks of its %d fields taken at try %d",
                                             job_id, len(locked), tries + 1)
        with conn.cursor() as cur:
            if tries:
                _load_unprotected(cur, rows, children, job_id, hold)
            reads = manifest.get("reads", [])
            if "catalog" in manifest or "xcatalog" in manifest:
                _reconcile(cur, job_id, manifest, reads, rows, hold)
            tables = []
            for table in rows:                       # in the manifest's order
                tables.append(table)
                if table not in FIELD_CHILDREN:
                    continue
                with _held(hold, f"load_{table}"):
                    _copy(cur, table, children.setdefault(table, {}), rows[table], job_id)
            recording = time.perf_counter()
            filed = sorted({(table, int(r["field"])) for table in FIELD_CHILDREN & set(tables)
                            for r in rows[table]})
            if filed:
                execute_values(cur, "INSERT INTO job_fields (job, parent, field) VALUES %s",
                               [(job_id, table, field) for table, field in filed])
            recorded = recorded_reads(reads)
            if recorded:
                # One statement whatever the read's length: execute_values' pages of 100 were
                # 115 round trips under the locks for a read of 11,507 entries (run 313).
                execute_values(cur, "INSERT INTO job_inputs (job, kind, product, key, source_job)"
                               " VALUES %s", [(job_id, "input", r["product"], Json(r["key"]),
                                               r["source_job"]) for r in recorded],
                               page_size=len(recorded))
            # ended with the state, so a host lost before the caller's own write (a Spot reclaim)
            # still leaves the published row an end; the caller's later write moves it to its own.
            cur.execute("UPDATE jobs SET state = 'published', published_attempt = %s,"
                        " manifest = %s, ended = clock_timestamp() WHERE id = %s",
                        (attempt, Json({"prefix": prefix, **{k: v for k, v in manifest.items()
                                                             if k != "reads"}}), job_id))
            loaded = {table: len(r) for table, r in rows.items()}
            hold["record"] = time.perf_counter() - recording
            with _held(hold, "bind"):
                group, refusal, live = _bind(cur, job_id, run, loaded,
                                             set(manifest.get("empty_ok", [])),
                                             manifest.get("refused"), set(manifest.get("unbound", [])))
        with _held(hold, "commit"):
            conn.commit()
    except BaseException:
        _rollback(conn)
        raise
    released = time.perf_counter()
    metrics = {"publish_lock_fields": len(locked), "publish_lock_tries": tries + 1,
               "publish_lock_wait_s": taken - started - sum(unlocked.values()),
               "publish_hold_s": released - taken,
               **{f"publish_{name}_s": seconds for name, seconds in unlocked.items()},
               **{f"publish_hold_{name}_s": seconds for name, seconds in hold.items()}}
    return {"job": job_id, "attempt": attempt, "published": True, "group": group,
            "refusal": refusal, "live": live,
            "metrics": {k: round(v, 3) if k.endswith("_s") else v for k, v in metrics.items()}}


def recorded_reads(reads: list[dict]) -> list[dict]:
    """The entries of a manifest's ``reads`` that ``job_inputs`` keeps: those no other kept row gives.

    Not the products of :data:`DERIVED_READS`, and not a source set whose difference image is
    read too: the two are one job's, which the ``diffimages`` row names.
    """
    images = {r["source_job"] for r in reads if r["product"] == "diffimages"}
    return [r for r in reads if r["product"] not in DERIVED_READS
            and not (r["product"] == "sources" and r["source_job"] in images)]


def _load_unprotected(cur, rows: dict[str, list[dict]],
                      children: dict[str, dict[Any, str]], job_id: int,
                      seconds: dict[str, float]) -> None:
    """Load the outputs no field lock protects, in the manifest's order (``rows``').

    Those are every table but :data:`FIELD_CHILDREN`: ``sources`` and
    ``xsources`` by ``COPY`` into their children, the rest by ``INSERT``. Each
    load's wall seconds are added to ``seconds`` as ``load_<table>``: the
    publish's unlocked seconds at a first try, its hold's after a lost one.
    """
    for table in rows:
        if table in FIELD_CHILDREN:
            continue
        with _held(seconds, f"load_{table}"):
            if table in DATE_SCA_CHILDREN:
                _copy(cur, table, children.setdefault(table, {}), rows[table], job_id)
            else:
                _insert(cur, table, rows[table], job_id)


@contextmanager
def _held(hold: dict[str, float], name: str) -> Iterator[None]:
    """Add the block's wall seconds to ``hold[name]``."""
    start = time.perf_counter()
    try:
        yield
    finally:
        hold[name] = hold.get(name, 0.0) + time.perf_counter() - start


def _verified_manifest(root: str) -> dict:
    try:
        manifest = json.loads(get(root + "manifest.json").read_text())
    except FileNotFoundError:
        raise PublishError(f"{root}manifest.json does not exist") from None
    for output in manifest["outputs"]:
        if output.get("loaded") is False:
            if output["table"] not in FILE_PRODUCTS:
                raise PublishError(f"{output['table']!r} is not a product kept only as a file")
        elif output["table"] not in PRODUCT_TABLES:
            raise PublishError(f"{output['table']!r} is not a product table")
        try:
            path = get(root + output["path"])
        except FileNotFoundError:
            path = None
        if path is None or not path.is_file():
            raise PublishError(f"declared output {root}{output['path']} does not exist")
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1 << 20), b""):
                digest.update(block)
        if output["checksum"] != f"sha256:{digest.hexdigest()}":
            raise PublishError(f"declared output {path} does not match its checksum")
        held = pq.read_metadata(path).num_rows
        if held != output["rows"]:
            raise PublishError(f"declared output {path} holds {held} rows, its stage made {output['rows']}")
    return manifest


def _rows(path: Path, output: dict) -> list[dict]:
    """The rows of a declared output the database takes: all of them, or its ``loaded`` selection."""
    part = output.get("loaded")
    data = (pq.read_table(path) if part is None else
            pq.read_table(path, columns=part["columns"],
                          filters=[(column, "=", value) for column, value in part["where"].items()]))
    if "job" in data.column_names:
        raise PublishError(f"{path} carries a job column; the publisher sets it")
    if part is not None and data.num_rows != part["rows"]:
        raise PublishError(f"{path}: {data.num_rows} rows where {part['where']}, its stage selected {part['rows']}")
    return data.to_pylist()


def _all_loaded(cur, table: str, given: int) -> None:
    """Refuse a load whose statement took fewer rows than it was given."""
    if cur.rowcount != given:
        raise PublishError(f"{table}: {cur.rowcount} of {given} rows loaded")


def _children(cur, rows: dict[str, list[dict]]) -> dict[str, dict[Any, str]]:
    """Make the child tables the rows of :data:`CHILDREN` fall in.

    Parameters
    ----------
    cur : psycopg2 cursor
        A cursor in the transaction that makes them, committed by the caller.
    rows : dict of str to list of dict
        The rows the database takes of each declared output, by table.

    Returns
    -------
    dict of str to dict
        For each such table with rows, its child key (:func:`_child_key`) to the child's name.
    """
    children: dict[str, dict[Any, str]] = {}
    for table in sorted(CHILDREN & rows.keys()):
        for key in sorted({_child_key(table, r) for r in rows[table]}):
            children.setdefault(table, {})[key] = _make_child(cur, table, key)
    return children


def _child_key(table: str, row: dict) -> Any:
    """``(floor(mjdobs), sca)`` for :data:`DATE_SCA_CHILDREN`, the field for :data:`FIELD_CHILDREN`."""
    if table in FIELD_CHILDREN:
        if row.get("field") is None:
            raise PublishError(f"a {table} row carries no field; its child cannot be named")
        return int(row["field"])
    return math.floor(row["mjdobs"]), int(row["sca"])


def _make_child(cur, table: str, key: Any) -> str:
    """Make (or find) the child of ``table`` for ``key`` and return its name."""
    if table in FIELD_CHILDREN:
        cur.execute("SELECT create_field_child(%s, %s)", (table, key))
    else:
        cur.execute("SELECT create_catalog_child(%s, %s, %s)", (table, float(key[0]), key[1]))
    return cur.fetchone()[0]


def _copy(cur, table: str, children: dict[Any, str], rows: list[dict], job_id: int) -> None:
    """Load rows into their child tables by ``COPY``, one statement per child.

    Parameters
    ----------
    cur : psycopg2 cursor
        A cursor in the publishing transaction.
    table : str
        One of :data:`CHILDREN`.
    children : dict
        Child key to the child's name, as made by ``_children``; a child a row
        needs that is not there (a membership the reconcile attached to an
        object in another field) is made in this transaction and added.
    rows : list of dict
        The table's rows, every one with the same columns, ``job`` not among them.
    job_id : int
        The publishing job, set on every row.

    Returns
    -------
    None
    """
    if not rows:
        return
    columns = list(rows[0])
    by_child: dict[str, list[dict]] = {}
    for r in rows:
        key = _child_key(table, r)
        if key not in children:
            children[key] = _make_child(cur, table, key)
        by_child.setdefault(children[key], []).append(r)
    for child, child_rows in sorted(by_child.items()):
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        for r in child_rows:
            # \N is NULL, so an empty string stays one; a float keeps every digit repr gives it.
            writer.writerow([*("\\N" if r[c] is None else repr(r[c]) if isinstance(r[c], float)
                               else r[c] for c in columns), job_id])
        buffer.seek(0)
        statement = sql.SQL("COPY {} ({}) FROM STDIN WITH (FORMAT csv, NULL '\\N')").format(
            sql.Identifier(child), sql.SQL(", ").join(map(sql.Identifier, [*columns, "job"])))
        cur.copy_expert(statement, buffer)
        _all_loaded(cur, child, len(child_rows))


def _insert(cur, table: str, rows: list[dict], job_id: int) -> None:
    if not rows:
        return
    columns = list(rows[0])
    statement = sql.SQL("INSERT INTO {} ({}) VALUES %s").format(
        sql.Identifier(table), sql.SQL(", ").join(map(sql.Identifier, [*columns, "job"])))
    execute_values(cur, statement, [(*(r[c] for c in columns), job_id) for r in rows],
                   page_size=len(rows))     # one statement, so its row count is the load's
    _all_loaded(cur, table, len(rows))


#: The manifest keys of the catalogs a difference job reconciles, the objects table each names,
#: and the key its outcome is recorded under.
RECONCILED = (("catalog", "objects", "reconcile"), ("xcatalog", "xobjects", "xreconcile"))


def _reconcile(cur, job_id: int, manifest: dict, reads: list[dict],
               rows: dict[str, list[dict]], hold: dict[str, float]) -> None:
    """Attach the job's founded objects and xobjects to those founded since its read.

    Called holding the locks of every field named by a catalog the job
    founded an object in (:func:`publish` takes them all at once); each catalog's outcome is
    recorded on the manifest (``reconcile``, ``xreconcile``), and the
    seconds of its read and its match added to ``hold`` (``between``, ``attach``).
    A catalog the job founded nothing in is left as it is, unread and
    unlocked: :func:`rapidpipe.foundation.catalog.attach` with no founded
    object returns the memberships unchanged. Its outcome records the read as
    not made (``objects_between`` null).
    """
    present = [(key, table, out) for key, table, out in RECONCILED if key in manifest]
    for key, table, out in present:
        objects_table, memberships_table, ident, sid = object_catalog.CATALOGS[table]
        if not rows.get(objects_table):
            manifest[out] = {"objects_between": None, "reconciled": 0, "attached_memberships": 0}
            continue
        read_jobs = [r["source_job"] for r in reads if r["product"] == table]
        with _held(hold, "between"):
            others = object_catalog.between(cur, job_id, manifest[key], read_jobs, table)
        with _held(hold, "attach"):
            rows[objects_table], rows[memberships_table], manifest[out] = object_catalog.attach(
                job_id, rows.get(objects_table, []), rows.get(memberships_table, []), others,
                float(manifest[key]["radius"]), ident, sid)


def _bind(cur, job_id: int, run: int, loaded: dict[str, int], empty_ok: set[str],
          refused: str | None = None,
          unbound: set[str] = frozenset()) -> tuple[int | None, str | None, bool | None]:
    """The automatic binding, inside a savepoint; returns (group id, refusal, run live).

    Parameters
    ----------
    cur : psycopg2 cursor
        A cursor in the publishing transaction.
    job_id, run : int
        The job and its run.
    loaded : dict of str to int
        The rows each table loaded; an expected product with none, not in ``empty_ok``,
        refuses the binding.
    empty_ok : set of str
        The manifest's ``empty_ok``.
    refused : str or None
        The manifest's ``refused``: the stage's own reason to refuse the whole binding.
    unbound : set of str
        The manifest's ``unbound``: tables whose expected keys the binding leaves out.

    Returns
    -------
    tuple
        The change group's id or ``None``, the refusal or ``None``, and whether the run was live
        (``None`` when nothing was expected).
    """
    cur.execute("SELECT product, key, binding FROM job_inputs"
                " WHERE job = %s AND kind = 'expects' ORDER BY product", (job_id,))
    expects = [e for e in cur.fetchall() if e[0] not in unbound]
    if not expects:
        return None, None, None
    cur.execute("SAVEPOINT automatic_binding")
    cur.execute("SELECT 1 FROM official o JOIN runs r ON r.id = o.run"
                " AND r.survey = o.survey AND r.dataset = o.dataset"
                " WHERE o.run = %s AND o.closed_at IS NULL", (run,))
    live = cur.fetchone() is not None
    try:
        if refused:
            raise Refused(refused)
        empty = sorted({product for product, _, _ in expects
                        if not loaded.get(product) and product not in empty_ok})
        if empty:
            raise Refused(f"job {job_id} loaded no {', '.join(empty)} rows and its stage"
                          " did not declare them empty_ok")
        if not live:
            raise Refused(NOT_LIVE.format(run=run))
        group = [{"close": binding, "open": {"product": product, "key": key, "job": job_id}}
                 for product, key, binding in expects]
        group_id = apply(cur, group, "publisher", f"automatic binding of job {job_id}")
    except Refused as refused:
        cur.execute("ROLLBACK TO SAVEPOINT automatic_binding")
        cur.execute("UPDATE jobs SET refusal = %s WHERE id = %s", (str(refused), job_id))
        return None, str(refused), live
    cur.execute("RELEASE SAVEPOINT automatic_binding")
    return group_id, None, live
