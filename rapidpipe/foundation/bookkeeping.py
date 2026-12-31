"""Runs and jobs: creating them, and showing them as dicts.

A run is a recipe someone launched for a reason; a
job is one execution of one stage under a run, with the inputs chosen for
it at launch recorded in ``job_inputs`` in two kinds:

``inputs``
    the sets the job reads: dicts with ``product``, ``key`` and
    ``source_job`` (the set's job), optionally ``binding`` (the binding it
    was read through). What a stage reads at execution instead (the
    packet job's members and window) the publisher records as more
    ``input`` rows, from the manifest's ``reads``, where no other row gives
    it (:func:`rapidpipe.foundation.publish.recorded_reads`).
``expects``
    per output key, the open binding the job expects to replace: dicts
    with ``product``, ``key`` and ``binding`` (``None`` for none). The
    publisher binds exactly these keys.

Keys are dicts whose names are the product table's column names
(``schema.sql``'s header).

A stopped run (``runs.stopped``, set by :func:`rapidpipe.foundation.stop.stop`)
takes no further job. :func:`admit` is the one gate: every path that records a
job, submits one or starts one calls it inside the transaction that does so, and
it holds a share lock on the run's row until that transaction ends, which the
stop's own update waits for. So a job is either recorded, submitted or started
before the stop, where the stop sees it, or refused (:class:`Stopped`).
"""

from __future__ import annotations

from typing import Any, Iterable

from psycopg2.extras import Json, RealDictCursor

from rapidpipe.foundation.official import NotFound, Refused


class Stopped(Refused):
    """Work refused because its run was stopped: exit 1 at the CLI, the message saying who, when and why."""


def admit(cur, run_id: int) -> None:
    """Raise :class:`Stopped` if run ``run_id`` is stopped; otherwise hold a share lock on its row.

    On the caller's transaction: the lock lasts until it commits or rolls back, and a stop of the
    run waits for it. ``NotFound`` when the run does not exist.
    """
    cur.execute("SELECT stopped, stopped_by, stopped_why FROM runs WHERE id = %s FOR SHARE", (run_id,))
    row = cur.fetchone()
    if row is None:
        raise NotFound(f"run {run_id} does not exist")
    if row[0] is not None:
        raise Stopped(stopped_message(run_id, *row))


def stopped_message(run_id: int, stopped: Any, by: str, why: str) -> str:
    """What every refusal under a stopped run says."""
    return (f"run {run_id} was stopped by {by} at {stopped:%Y-%m-%dT%H:%M:%SZ} ({why}) and takes no "
            "further job; a new run takes the work on (rapidpipe run create)")


#: The end of the name of the dataset of a version label's injected side (``rapidpipe.vpo.products``). A label
#: holds no ``+``, and no other dataset is given a name that ends so.
INJECTED_SIDE = "+injected"


def create_dataset(conn, name: str, description: str, injected: str | None = None, side: bool = False) -> str:
    """Register a dataset in ``datasets``, so runs may name it; one transaction.

    Parameters
    ----------
    conn : psycopg2 connection
        The foundation database.
    name : str
        The dataset's name, the one every scientific key carries.
    description : str
        What the dataset is.
    injected : str, optional
        The version of the synthetic catalogue its images are injected copies of: the dataset's mark,
        given when it is made. ``None`` for delivered data.
    side : bool
        Whether this is the dataset of a label's injected side, the only kind whose name ends in
        :data:`INJECTED_SIDE`.

    Returns
    -------
    str
        ``name``.

    Raises
    ------
    Refused
        When ``name`` is already registered, or is kept for a label's injected side; nothing is changed.
    """
    if name.endswith(INJECTED_SIDE) and not side:
        raise Refused(f"dataset {name!r}: a name that ends in {INJECTED_SIDE} is a version label's injected side's"
                      " (rapidpipe vpo candidate --injected)")
    try:
        with conn.cursor() as cur:
            cur.execute("INSERT INTO datasets (name, description, injected) VALUES (%s, %s, %s)"
                        " ON CONFLICT (name) DO NOTHING RETURNING name", (name, description, injected))
            if cur.fetchone() is None:
                raise Refused(f"dataset {name!r} is already registered (rapidpipe dataset list)")
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return name


def list_datasets(conn) -> list[dict[str, Any]]:
    """The registered datasets, ordered by name.

    Parameters
    ----------
    conn : psycopg2 connection
        The foundation database.

    Returns
    -------
    list of dict
        One ``datasets`` row each: ``name``, ``description``, ``created`` and ``injected``, the
        catalogue version of the injected copies it is made from, ``None`` for delivered data.
    """
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT name, description, created, injected FROM datasets ORDER BY name")
        return [dict(r) for r in cur.fetchall()]


def create_run(conn, who: str, why: str, revision: str, settings: dict,
               survey: str, dataset: str, layers: dict | None = None) -> int:
    """Record a run and return its id.

    ``layers`` is how ``settings`` was resolved (``rapidpipe.foundation.layers``),
    stored beside it; ``None`` for a body given whole. ``dataset`` must be
    registered (:func:`create_dataset`): :class:`NotFound`, naming the
    registered datasets, when it is not, and nothing is recorded.
    """
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT name FROM datasets ORDER BY name")
            registered = [row[0] for row in cur.fetchall()]
            if dataset not in registered:
                raise NotFound(f"dataset {dataset!r} is not registered (rapidpipe dataset create); "
                               f"the registered datasets: {', '.join(registered) or 'none'}")
            cur.execute(
                "INSERT INTO runs (who, why, revision, settings, layers, survey, dataset)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
                (who, why, revision, Json(settings), None if layers is None else Json(layers),
                 survey, dataset))
            run_id = cur.fetchone()[0]
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return run_id


def create_job(conn, run_id: int, stage: str, scope: dict,
               inputs: Iterable[dict] = (), expects: Iterable[dict] = ()) -> int:
    """Record a job in state ``launched`` with its inputs; return its id. A stopped run takes none
    (:func:`admit`)."""
    rows = (
        [("input", i["product"], i["key"], i.get("source_job"), i.get("binding")) for i in inputs]
        + [("expects", e["product"], e["key"], None, e["binding"]) for e in expects])
    try:
        with conn.cursor() as cur:
            admit(cur, run_id)
            cur.execute("INSERT INTO jobs (run, stage, scope) VALUES (%s, %s, %s) RETURNING id",
                        (run_id, stage, Json(scope)))
            job_id = cur.fetchone()[0]
            for kind, product, key, source_job, binding in rows:
                cur.execute(
                    "INSERT INTO job_inputs (job, kind, product, key, source_job, binding)"
                    " VALUES (%s, %s, %s, %s, %s, %s)",
                    (job_id, kind, product, Json(key), source_job, binding))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return job_id


def run_show(conn, run_id: int) -> dict[str, Any]:
    """The run's row, its open live binding (``live``, or ``None``) and its jobs."""
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT * FROM runs WHERE id = %s", (run_id,))
        run = cur.fetchone()
        if run is None:
            raise NotFound(f"run {run_id} does not exist")
        cur.execute("SELECT id FROM official WHERE run = %s AND closed_at IS NULL", (run_id,))
        live = cur.fetchone()
        cur.execute("SELECT id, stage, state, published_attempt, refusal FROM jobs"
                    " WHERE run = %s ORDER BY id", (run_id,))
        jobs = [dict(r) for r in cur.fetchall()]
    return {**run, "live": live["id"] if live else None, "jobs": jobs}


def job_show(conn, job_id: int) -> dict[str, Any]:
    """The job's row, its recorded inputs and every binding of its rows, open or closed."""
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT * FROM jobs WHERE id = %s", (job_id,))
        job = cur.fetchone()
        if job is None:
            raise NotFound(f"job {job_id} does not exist")
        cur.execute("SELECT kind, product, key, source_job, binding FROM job_inputs"
                    " WHERE job = %s ORDER BY kind, product", (job_id,))
        inputs = [dict(r) for r in cur.fetchall()]
        cur.execute("SELECT * FROM official WHERE job = %s ORDER BY id", (job_id,))
        bindings = [dict(r) for r in cur.fetchall()]
    return {**job, "inputs": inputs, "bindings": bindings}
