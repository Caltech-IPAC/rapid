"""Helpers for the tests of rapidpipe.foundation (test_publish, test_change).

Not a test module. Writes an attempt's declared outputs as Parquet plus a
manifest under a ``file://`` prefix, registers datasets, records live runs,
and watches for a second connection to block on the first one's row lock.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
from psycopg2.extras import RealDictCursor

from rapidpipe.foundation import change, create_job, create_run, published
from rapidpipe.science.difference.xsources import database_rows

SURVEY, DATASET = "S", "D"
#: The files of a packet set whose name is not its table's.
FILE_NAMES = {"packets": "packet_set.parquet", "packet_index": "packets.parquet"}
FIELD_KEY = {"dataset": DATASET, "field": 1}


def register_datasets(target, *names: str) -> None:
    """Register each of ``names`` in ``datasets`` where it is not, so runs may name it.

    Parameters
    ----------
    target : psycopg2 connection or cursor
        A connection is committed; a cursor's transaction is left to its caller
        (a rolled-back ``conn`` test).
    *names : str
        The dataset names.
    """
    def insert(cur):
        for name in names:
            cur.execute("INSERT INTO datasets (name, description) VALUES (%s, 'a test dataset')"
                        " ON CONFLICT (name) DO NOTHING", (name,))
    if hasattr(target, "cursor"):
        with target, target.cursor() as cur:
            insert(cur)
    else:
        insert(target)


def write_attempt(root: Path, tables: dict[str, list[dict]]) -> str:
    """Write each table's rows as ``<table>.parquet`` and a manifest under ``root``; return its URL.

    As the stages declare them: of ``xsources`` the database takes the rows with flags 0, in its own
    columns; ``packet_index`` and ``external`` are kept only as files. A packet set's files have the
    packet stage's names.
    """
    root.mkdir(parents=True)
    outputs = []
    for table, rows in tables.items():
        path = root / FILE_NAMES.get(table, f"{table}.parquet")
        data = pa.Table.from_pylist(rows)
        pq.write_table(data, path)
        loaded = {}
        if table in ("packet_index", "external"):
            loaded = {"loaded": False}
        elif table == "xsources" and rows:
            part = database_rows(data, 0)
            loaded = {"loaded": {**part, "columns": [c for c in part["columns"] if c in data.column_names]}}
        outputs.append({"table": table, "path": path.name, "rows": len(rows), **loaded,
                        "checksum": "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()})
    (root / "manifest.json").write_text(json.dumps({"outputs": outputs}))
    return root.as_uri()


def alert_index(conn, job: int) -> list[dict]:
    """A packet set's alerts, from the index file its row names."""
    def query(sql, params):
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(sql, params)
            rows = cur.fetchall()
        conn.commit()
        return rows
    return published.alert_index(query, job)


def objects_rows(n: int = 3) -> list[dict]:
    return [{"aid": aid, "dataset": DATASET, "field": 1,
             "ra0": 10.0 + aid, "dec0": -5.0} for aid in range(1, n + 1)]


def memberships_rows(source_job: int, n: int = 3) -> list[dict]:
    return [{"object_job": source_job, "aid": aid, "field": 1, "source_job": source_job, "sid": aid,
             "dra": 0.0, "ddec": 0.0, "flux": 100.0} for aid in range(1, n + 1)]


def new_run(conn, live: bool = False, why: str = "test") -> int:
    register_datasets(conn, DATASET)
    run = create_run(conn, "tester", why, "abc123", {"associate": {"radius": 1.0}}, SURVEY, DATASET)
    if live:
        change(conn, [{"open": {"survey": SURVEY, "dataset": DATASET, "run": run}}], "tester", "live")
    return run


def new_job(conn, run: int, expects=(), **inputs) -> int:
    return create_job(conn, run, "difference", {"field": 1}, expects=expects, **inputs)


def open_bindings(conn, **where) -> list[tuple]:
    """The open bindings as (id, product, key, job, run), optionally narrowed by product."""
    with conn.cursor() as cur:
        cur.execute("SELECT id, product, key, job, run FROM official WHERE closed_at IS NULL"
                    " AND (%(product)s IS NULL OR product = %(product)s) ORDER BY id",
                    {"product": where.get("product")})
        rows = cur.fetchall()
    conn.commit()
    return rows


def wait_until_blocked(observer, pid: int, timeout: float = 10.0) -> None:
    """Return once backend ``pid`` is waiting on another backend's lock."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with observer.cursor() as cur:
            cur.execute("SELECT cardinality(pg_blocking_pids(%s))", (pid,))
            blocked = cur.fetchone()[0] > 0
        observer.commit()
        if blocked:
            return
        time.sleep(0.05)
    raise AssertionError(f"backend {pid} never blocked")
