"""What a published job's row leads to: the files of the attempt it published.

The database holds the rows a stage or a named query searches for; the rest
of what a job made and read is in its attempt's files. The row's
``manifest`` names the attempt's ``prefix`` and its ``outputs``
(:mod:`rapidpipe.foundation.publish`); ``<prefix>/manifest.json`` holds the
job's complete ``reads`` besides. ``query`` is a callable of
an SQL string and its parameters that returns rows as dicts, so a caller
keeps its own connection, and ``client``, the S3 client ``prefix.get`` is
given (none: its own).
"""

from __future__ import annotations

import json
from typing import Any, Callable, Iterable

import pyarrow as pa
import pyarrow.parquet as pq

from rapidpipe.foundation.prefix import discard, get

Query = Callable[[str, tuple], list[dict]]


def manifest_row(query: Query, job: int) -> dict:
    """The manifest as ``job``'s row stores it: the attempt's ``prefix``, ``outputs`` and summaries, no ``reads``."""
    return query("SELECT manifest FROM jobs WHERE id = %s", (job,))[0]["manifest"]


def read_file(url: str, columns: Iterable[str] | None = None, client: Any = None) -> pa.Table:
    """The Parquet file at ``url``, a download of it removed once read."""
    path = get(url, client=client)
    try:
        return pq.read_table(path, columns=list(columns) if columns is not None else None)
    finally:
        discard(path)


def output(query: Query, job: int, name: str, columns: Iterable[str] | None = None,
           client: Any = None) -> pa.Table:
    """The whole file ``job`` declared as output ``name``, whatever part of it the database loaded."""
    manifest = manifest_row(query, job)
    (path,) = [o["path"] for o in manifest["outputs"] if o["table"] == name]
    return read_file(manifest["prefix"].rstrip("/") + "/" + path, columns, client)


def reads(prefix: str, client: Any = None) -> list[dict]:
    """Everything the job whose attempt is under ``prefix`` recorded reading while it ran: ``product``, ``key``,
    ``source_job`` each.

    From the attempt's own ``manifest.json``, the complete list, of which ``job_inputs``
    keeps a part (:func:`rapidpipe.foundation.publish.recorded_reads`). The
    inputs chosen at launch are ``job_inputs``' alone.
    """
    path = get(prefix.rstrip("/") + "/manifest.json", client=client)
    try:
        return json.loads(path.read_text()).get("reads", [])
    finally:
        discard(path)


def alert_index(query: Query, job: int, columns: Iterable[str] | None = None,
                client: Any = None) -> list[dict]:
    """Packet set ``job``'s alerts, one dict each, by ``sid``: the index file its ``packets`` row names.

    The columns are ``rapidpipe.stages.packet.INDEX_SCHEMA``'s; ``columns``
    narrows them (``sid`` among them). A job with no ``packets`` row has none.
    """
    rows = query("SELECT index_filename FROM packets WHERE job = %s", (job,))
    if not rows:
        return []
    return sorted(read_file(rows[0]["index_filename"], columns, client).to_pylist(), key=lambda r: r["sid"])
