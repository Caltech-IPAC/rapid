"""``rapidpipe reprocess``: one L2 file of a run's dataset processed again, intake, difference and packet.

rapid_docs decision-reprocess-verb (2026-11-30). The loop plans an intake
only for a file no intake job of the dataset has published, and a difference
or packet only for a key with no official one, so it never processes a file
twice; this does, for one file named by its stem, which must already have an
official ``l2files`` row of the run's dataset read from that stem
(:func:`target`). Each stage's job is recorded and run to its end before the
next is built (:func:`reprocess`, through the caller's ``execute``), and each
expects the binding open on its key at that moment (:func:`open_bindings`), so
under the live run each replaces its predecessor's binding as it publishes.
Under a run that is not live each is published unbound and the next reads it
by job; a change group binds the chain.

The jobs are the loop's (:func:`rapidpipe.foundation.loop.plan`) with two
differences: the intake expects ``l2files`` alone, so the exposure's row and
its id stay as they are, and each later job names its predecessor in this
chain, not the official set. With ``skip_intake`` the chain starts at the
difference, which reads the official L2 row.
"""

from __future__ import annotations

import json
from typing import Any, Callable

from rapidpipe.foundation import loop
from rapidpipe.foundation.bookkeeping import Stopped, run_show, stopped_message
from rapidpipe.foundation.official import NotFound, Refused

#: The chain's stages, in order.
STAGES = ("intake", "difference", "packet")
#: The products whose bindings each stage's job expects to replace.
PRODUCTS = {"intake": ("l2files",), "difference": ("diffimages", "sources"), "packet": ("packets",)}


def _key(dataset: str, key: tuple[int, int, int]) -> dict:
    expid, sca, fid = key
    return {"dataset": dataset, "expid": expid, "sca": sca, "fid": fid}


def target(snap: loop.Snapshot, stem: str) -> tuple[tuple[int, int, int], dict]:
    """The official L2 row of the run's dataset whose intake job read ``stem``.

    Parameters
    ----------
    snap : rapidpipe.foundation.loop.Snapshot
        The tables as read for the run.
    stem : str
        The L2 file's stem, as an intake job's scope names it (``file``).

    Returns
    -------
    tuple of (tuple, dict)
        The row's key ``(expid, sca, fid)`` and the snapshot's row (``field``, ``job`` and the
        rest); ``NotFound`` when no official row was read from ``stem``.
    """
    found = sorted((k, row) for k, row in snap.l2.items() if row.get("stem") == stem)
    if not found:
        raise NotFound(f"no official l2files row of dataset {snap.dataset} was read from {stem}: "
                       "a file not yet taken in is the loop's (rapidpipe loop --stems)")
    if len(found) > 1:
        raise Refused(f"{stem} was read into {len(found)} official l2files keys of dataset {snap.dataset}: "
                      + ", ".join(json.dumps(_key(snap.dataset, k)) for k, _ in found))
    return found[0]


def pending_on(snap: loop.Snapshot, stem: str, key: tuple[int, int, int]) -> list[int]:
    """The run's jobs still ``launched`` or ``running`` on the file or its key.

    Parameters
    ----------
    snap : rapidpipe.foundation.loop.Snapshot
        The tables as read for the run.
    stem : str
        The L2 file's stem: an intake job's scope ``file``.
    key : tuple of int
        The file's L2 key ``(expid, sca, fid)``: a difference or packet job's scope.

    Returns
    -------
    list of int
        The job ids, in order.
    """
    pending = []
    for job in snap.jobs:
        scope = job["scope"] or {}
        if job["state"] not in loop.PENDING:
            continue
        if job["stage"] == "intake" and scope.get("file") == stem:
            pending.append(job["id"])
        elif job["stage"] in ("difference", "packet"):
            try:
                if (int(scope["expid"]), int(scope["sca"]), int(scope["fid"])) == key:
                    pending.append(job["id"])
            except (KeyError, TypeError, ValueError):
                continue
    return pending


def open_bindings(conn, dataset: str, key: tuple[int, int, int]) -> dict[str, int]:
    """The bindings open on the file's L2 key, by product.

    Parameters
    ----------
    conn : psycopg2 connection
        The database.
    dataset : str
        The run's dataset.
    key : tuple of int
        The L2 key ``(expid, sca, fid)``.

    Returns
    -------
    dict
        Binding id by product, for each product of :data:`PRODUCTS` with an open binding.
    """
    products = [p for stage in STAGES for p in PRODUCTS[stage]]
    with conn.cursor() as cur:
        cur.execute("SELECT product, id FROM official WHERE closed_at IS NULL AND job IS NOT NULL"
                    " AND product = ANY(%s) AND key = %s::jsonb", (products, json.dumps(_key(dataset, key))))
        rows = dict(cur.fetchall())
    conn.commit()
    return rows


def intake_item(snap: loop.Snapshot, key: tuple[int, int, int], stem: str, bindings: dict[str, int]) -> dict:
    """The intake job of the file: the loop's, expecting the open ``l2files`` binding alone.

    Parameters
    ----------
    snap : rapidpipe.foundation.loop.Snapshot
        The tables as read for the run.
    key : tuple of int
        The file's L2 key ``(expid, sca, fid)``; its ``expid`` is the scope's.
    stem : str
        The file's stem.
    bindings : dict
        :func:`open_bindings` of the key.

    Returns
    -------
    dict
        ``{"stage", "scope", "inputs", "expects"}``, as ``job submit`` takes them.
    """
    expid, sca, fid = key
    inputs = [loop.psf_input(snap, fid, sca)]
    if "gaia" in snap.catalogs:            # the intake measures the WCS against it
        inputs.append({"product": "catalogs", "key": snap.catalogs["gaia"]["key"],
                       "source_job": snap.catalogs["gaia"]["job"]})
    return {"stage": "intake", "scope": {"dataset": snap.dataset, "file": stem, "expid": expid},
            "inputs": inputs,
            "expects": [{"product": "l2files", "key": _key(snap.dataset, key), "binding": bindings.get("l2files")}]}


def difference_item(snap: loop.Snapshot, key: tuple[int, int, int], l2_job: int | None, field: int,
                    bindings: dict[str, int]) -> dict:
    """The difference job of the file's L2 row against its field's official reference.

    Parameters
    ----------
    snap : rapidpipe.foundation.loop.Snapshot
        The tables as read for the run.
    key : tuple of int
        The L2 key ``(expid, sca, fid)``, the scope.
    l2_job : int or None
        The job whose ``l2files`` row is differenced; ``None`` for one not yet recorded (a dry run).
    field : int
        The row's field, whose reference is named.
    bindings : dict
        :func:`open_bindings` of the key.

    Returns
    -------
    dict
        ``{"stage", "scope", "inputs", "expects"}``; ``NotFound`` when the field and filter have no
        official reference.
    """
    expid, sca, fid = key
    ref = snap.refs.get((field, fid))
    if ref is None:
        raise NotFound(f"no official refimages row for field {field} fid {fid} in {snap.dataset}")
    k = _key(snap.dataset, key)
    return {"stage": "difference", "scope": {"expid": expid, "sca": sca, "fid": fid},
            "inputs": [{"product": "l2files", "key": k, "source_job": l2_job},
                       loop.psf_input(snap, fid, sca), *loop.reference_psf_inputs(snap, fid, sca),
                       {"product": "refimages", "key": {"dataset": snap.dataset, "field": field, "fid": fid},
                        "source_job": ref}],
            "expects": [{"product": p, "key": k, "binding": bindings.get(p)} for p in PRODUCTS["difference"]]}


def packet_item(snap: loop.Snapshot, key: tuple[int, int, int], field: int, sources_job: int | None,
                bindings: dict[str, int]) -> dict:
    """The packet job of the file's source set: the loop's, naming the given set.

    Parameters
    ----------
    snap : rapidpipe.foundation.loop.Snapshot
        The tables as read for the run.
    key : tuple of int
        The L2 key ``(expid, sca, fid)``, the scope.
    field : int
        The row's field, whose reference is named.
    sources_job : int or None
        The difference job whose source set triggers; ``None`` for one not yet recorded.
    bindings : dict
        :func:`open_bindings` of the key.

    Returns
    -------
    dict
        ``{"stage", "scope", "inputs", "expects"}``; ``NotFound`` when the reference or a catalog
        the run's ``[packet]`` matches against has no official row.
    """
    expid, sca, fid = key
    ref = snap.refs.get((field, fid))
    if ref is None:
        raise NotFound(f"no official refimages row for field {field} fid {fid} in {snap.dataset}")
    return {"stage": "packet", "scope": {"expid": expid, "sca": sca, "fid": fid},
            "inputs": [{"product": "refimages", "key": {"dataset": snap.dataset, "field": field, "fid": fid},
                        "source_job": ref},
                       *[{"product": "catalogs", "key": snap.catalogs[n]["key"],
                          "source_job": snap.catalogs[n]["job"]} for n in loop.packet_catalogs(snap)],
                       loop.psf_input(snap, fid, sca),
                       {"product": "sources", "key": _key(snap.dataset, key), "source_job": sources_job}],
            "expects": [{"product": "packets", "key": _key(snap.dataset, key),
                         "binding": bindings.get("packets")}]}


def _ended(conn_factory: Callable[[], Any], job: int) -> dict:
    with conn_factory() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT state, refusal FROM jobs WHERE id = %s", (job,))
            state, refusal = cur.fetchone()
            cur.execute("SELECT min(opened_group) FROM official WHERE job = %s AND closed_at IS NULL", (job,))
            group = cur.fetchone()[0]
        conn.commit()
    return {"job": job, "state": state, "refusal": refusal, "group": group}


def _l2_field(conn_factory: Callable[[], Any], job: int) -> int:
    with conn_factory() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT field FROM l2files WHERE job = %s", (job,))
            rows = cur.fetchall()
        conn.commit()
    if len(rows) != 1:
        raise NotFound(f"intake job {job} published {len(rows)} l2files rows, not one")
    return rows[0][0]


def reprocess(conn_factory: Callable[[], Any], run: int, stem: str, execute: Callable[[dict], int] | None,
              skip_intake: bool = False, dry_run: bool = False) -> dict:
    """Process one L2 file of run ``run``'s dataset again: intake, difference and packet in turn.

    Every job is built and checked first (the PSF, the reference and the packet's catalogs must be
    official), so a chain that cannot finish records nothing. Then each is recorded and run by
    ``execute`` and read back; the next is built with the bindings open on the key at that moment.

    Parameters
    ----------
    conn_factory : callable
        Returns a context manager yielding a connection.
    run : int
        The run the jobs are recorded under.
    stem : str
        The L2 file's stem; it must have an official ``l2files`` row of the run's dataset.
    execute : callable or None
        ``execute(item)`` records the job of ``item`` (``{"stage", "scope", "inputs", "expects"}``),
        runs it, waits for it to end and returns its id. A job not ended when it returns stops the
        chain as ``incomplete``. Not called on a dry run, which may pass ``None``.
    skip_intake : bool
        Start at the difference, which reads the official L2 row.
    dry_run : bool
        Return the jobs under ``submissions`` and record nothing; a job naming one this chain would
        record has ``source_job`` null.

    Returns
    -------
    dict
        ``run``, ``stem``, ``key``, ``live`` (whether the run is live, so its jobs bind) and
        ``skip_intake``; then ``submissions`` for a dry run, else ``jobs`` (each ``stage``, ``job``,
        ``state``, ``refusal`` and ``group``, the change group that bound it or null), ``complete``
        (every stage published, and bound when the run is live), ``incomplete`` (a job had not
        ended) and ``stopped_at`` (the stage that stopped the chain, or null).

    Raises
    ------
    NotFound
        The run, the file's official row, its PSF, reference or a packet catalog is missing.
    Stopped
        The run is stopped.
    Refused
        A job of the run is still pending on the file or its key.
    """
    with conn_factory() as conn:
        shown = run_show(conn, run)
        if shown.get("stopped") is not None:
            raise Stopped(stopped_message(run, shown["stopped"], shown["stopped_by"], shown["stopped_why"]))
        snap = loop.snapshot(conn, run)
        key, row = target(snap, stem)
        bindings = open_bindings(conn, snap.dataset, key)
    pending = pending_on(snap, stem, key)
    if pending:
        raise Refused(f"job{'s' if len(pending) > 1 else ''} {', '.join(map(str, pending))} of run {run} "
                      f"{'are' if len(pending) > 1 else 'is'} still pending on {stem}: let "
                      f"{'them' if len(pending) > 1 else 'it'} end first (rapidpipe job wait)")
    live = shown["live"] is not None
    summary = {"run": run, "stem": stem, "key": _key(snap.dataset, key), "live": live, "skip_intake": skip_intake}
    stages = STAGES[1:] if skip_intake else STAGES
    first_l2 = row["job"] if skip_intake else None
    planned = ([] if skip_intake else [intake_item(snap, key, stem, bindings)]) + [
        difference_item(snap, key, first_l2, row["field"], bindings),
        packet_item(snap, key, row["field"], None, bindings)]
    if dry_run:
        return {**summary, "submissions": planned}

    jobs: list[dict] = []
    l2_job, field, sources_job = first_l2, row["field"], None
    for stage in stages:
        with conn_factory() as conn:
            bindings = open_bindings(conn, snap.dataset, key)
        if stage == "intake":
            item = intake_item(snap, key, stem, bindings)
        elif stage == "difference":
            item = difference_item(snap, key, l2_job, field, bindings)
        else:
            item = packet_item(snap, key, field, sources_job, bindings)
        ended = {"stage": stage, **_ended(conn_factory, execute(item))}
        jobs.append(ended)
        incomplete = ended["state"] not in loop.ENDED
        if incomplete or ended["state"] != "published" or (live and ended["refusal"]):
            return {**summary, "jobs": jobs, "complete": False, "incomplete": incomplete, "stopped_at": stage}
        if stage == "intake":
            l2_job, field = ended["job"], _l2_field(conn_factory, ended["job"])
        elif stage == "difference":
            sources_job = ended["job"]
    return {**summary, "jobs": jobs, "complete": True, "incomplete": False, "stopped_at": None}
