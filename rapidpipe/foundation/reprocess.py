"""``rapidpipe reprocess``: L2 files of a run's dataset processed again, intake, difference and packet.

rapid_docs decision-reprocess-verb (2026-11-30). The loop plans an intake
only for a file no intake job of the dataset has published, and a difference
or packet only for a key with no official one, so it never processes a file
twice; this does, for one file named by its stem (:func:`reprocess`), which
must already have an official ``l2files`` row of the run's dataset read from
that stem (:func:`target`), or for every such row a loop selection admits
(:func:`reprocess_selection`, :func:`selected`). Each stage's job is recorded
and run to its end before the file's next is built, and each expects the
binding open on its key at that moment (:func:`open_bindings`), so under the
live run each replaces its predecessor's binding as it publishes. Under a run
that is not live each is published unbound and the next reads it by job; a
change group binds the chain.

Many files go stage by stage, in waves (:func:`_waves`): every file's intake,
then every difference, then every packet, each wave submitted and waited for
before the next is built with the bindings then open. Waves rather than one
chain per file side by side, because a wave needs nothing but the list of files
still going, and the loop's two ceilings apply to it as they stand: a wave
goes out in chunks of at most the run's ``[batch] max_submissions_per_pass``
(the throttling it was set for), a difference wave in chunks of at most
``[batch] max_differences_in_flight`` (the publish locks), each chunk waited
for before the next. The ceilings count this verb's jobs, as a loop counts its
own; a loop running beside it on the same run adds its own. A file whose job
fails, is refused its binding under the live run, or has not ended stops there,
and the others go on.

The jobs are the loop's (:func:`rapidpipe.foundation.loop.plan`) with two
differences: the intake expects ``l2files`` alone, so the exposure's row and
its id stay as they are, and each later job names its predecessor in this
chain, not the official set. With ``skip_intake`` the chain starts at the
difference, which reads the official L2 row.
"""

from __future__ import annotations

import collections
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


def selected(snap: loop.Snapshot, selection: loop.Selection) -> list[tuple[str, tuple[int, int, int], dict]]:
    """The official L2 rows of the run's dataset that ``selection`` admits, as the loop selects them.

    A row is admitted by :meth:`rapidpipe.foundation.loop.Selection.admits_row`, as the loop's
    later stages admit theirs. An imported row, which no intake read from a file, is left out:
    reprocessing starts from a file.

    Parameters
    ----------
    snap : rapidpipe.foundation.loop.Snapshot
        The tables as read for the run.
    selection : rapidpipe.foundation.loop.Selection
        The loop's selection.

    Returns
    -------
    list of tuple
        ``(stem, key, row)`` for each admitted row, in key order: the stem its intake read, its key
        ``(expid, sca, fid)`` and the snapshot's row.
    """
    names = selection.filters if selection.filters is not None else {"F" + n[1:] for n in snap.fids}
    fids = {loop._fid(name, snap.fids) for name in names}
    return [(row["stem"], k, row) for k, row in sorted(snap.l2.items())
            if row.get("stem") and selection.admits_row(row["stem"], k[1], k[2], fids, row["program"],
                                                        row["mjdobs"])]


def _pending_message(run: int, stem: str, pending: list[int]) -> str:
    many = len(pending) > 1
    return (f"job{'s' if many else ''} {', '.join(map(str, pending))} of run {run} "
            f"{'are' if many else 'is'} still pending on {stem}: let "
            f"{'them' if many else 'it'} end first (rapidpipe job wait)")


def open_bindings(conn, dataset: str, keys: list[tuple[int, int, int]]) -> dict[tuple, dict[str, int]]:
    """The bindings open on each of the files' L2 keys, by product.

    Parameters
    ----------
    conn : psycopg2 connection
        The database.
    dataset : str
        The run's dataset.
    keys : list of tuple of int
        The L2 keys ``(expid, sca, fid)``.

    Returns
    -------
    dict
        For each key, binding id by product, for each product of :data:`PRODUCTS` with an open binding.
    """
    products = [p for stage in STAGES for p in PRODUCTS[stage]]
    with conn.cursor() as cur:
        cur.execute("SELECT key, product, id FROM official WHERE closed_at IS NULL AND job IS NOT NULL"
                    " AND product = ANY(%s) AND key IN (SELECT jsonb_array_elements(%s::jsonb))",
                    (products, json.dumps([_key(dataset, k) for k in keys])))
        rows = cur.fetchall()
    conn.commit()
    found: dict[tuple, dict[str, int]] = {k: {} for k in keys}
    for key, product, binding in rows:
        found[int(key["expid"]), int(key["sca"]), int(key["fid"])][product] = binding
    return found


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




def _ended(conn_factory: Callable[[], Any], jobs: list[int]) -> dict[int, dict]:
    with conn_factory() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id, state, refusal FROM jobs WHERE id = ANY(%s)", (jobs,))
            rows = cur.fetchall()
            cur.execute("SELECT job, min(opened_group) FROM official WHERE job = ANY(%s) AND closed_at IS NULL"
                        " GROUP BY job", (jobs,))
            groups = dict(cur.fetchall())
        conn.commit()
    return {job: {"job": job, "state": state, "refusal": refusal, "group": groups.get(job)}
            for job, state, refusal in rows}


def _l2_fields(conn_factory: Callable[[], Any], jobs: list[int]) -> dict[int, int]:
    with conn_factory() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT job, field FROM l2files WHERE job = ANY(%s)", (jobs,))
            rows = cur.fetchall()
        conn.commit()
    counts = collections.Counter(job for job, _ in rows)
    for job in jobs:
        if counts[job] != 1:
            raise NotFound(f"intake job {job} published {counts[job]} l2files rows, not one")
    return dict(rows)


def chunk_size(settings: dict, stage: str) -> int | None:
    """How many of one stage's jobs go out together: the run's ``[batch] max_submissions_per_pass``,
    and for a difference no more than its ``max_differences_in_flight`` (the loop's default when
    unset); ``None`` for no limit. A ceiling under 1 is a ``ValueError``, as the loop's is."""
    batch = settings.get("batch", {})
    sizes = [batch.get("max_submissions_per_pass")]
    if stage == "difference":
        sizes.append(batch.get("max_differences_in_flight", loop.DIFFERENCES_IN_FLIGHT))
    sizes = [s for s in sizes if s is not None]
    if any(s < 1 for s in sizes):
        raise ValueError(f"[batch] ceilings {sizes} for {stage}: one is under 1, so no job would go out")
    return min(sizes) if sizes else None


def _waves(conn_factory: Callable[[], Any], snap: loop.Snapshot, live: bool,
           files: list[tuple[str, tuple[int, int, int], dict]], submit: Callable[[dict], int],
           wait: Callable[[list[int]], Any] | None, skip_intake: bool) -> dict[str, dict]:
    """Every file's chain, stage by stage: each stage's jobs submitted in chunks (:func:`chunk_size`),
    each chunk waited for and read back before the next; a file whose job did not publish, or was
    refused its binding under the live run, or had not ended, goes no further.

    Returns each file's ``stem``, ``key``, ``jobs`` (each ``stage``, ``job``, ``state``, ``refusal``,
    ``group``), ``complete``, ``incomplete`` and ``stopped_at``, by stem.
    """
    keys = {stem: key for stem, key, _ in files}
    field = {stem: row["field"] for stem, _, row in files}
    l2_job = {stem: (row["job"] if skip_intake else None) for stem, _, row in files}
    sources_job: dict[str, int] = {}
    out = {stem: {"stem": stem, "key": _key(snap.dataset, key), "jobs": [], "complete": False,
                  "incomplete": False, "stopped_at": None} for stem, key, _ in files}
    going = list(keys)
    for stage in (STAGES[1:] if skip_intake else STAGES):
        size = chunk_size(snap.settings, stage) or max(len(going), 1)
        survivors = []
        for start in range(0, len(going), size):
            chunk = going[start:start + size]
            with conn_factory() as conn:
                bindings = open_bindings(conn, snap.dataset, [keys[s] for s in chunk])
            ids = {}
            for s in chunk:
                if stage == "intake":
                    item = intake_item(snap, keys[s], s, bindings[keys[s]])
                elif stage == "difference":
                    item = difference_item(snap, keys[s], l2_job[s], field[s], bindings[keys[s]])
                else:
                    item = packet_item(snap, keys[s], field[s], sources_job.get(s), bindings[keys[s]])
                ids[s] = submit(item)
            if wait is not None:
                wait(list(ids.values()))
            ended = _ended(conn_factory, list(ids.values()))
            fields = (_l2_fields(conn_factory, [j for j in ids.values() if ended[j]["state"] == "published"])
                      if stage == "intake" else {})
            for s in chunk:
                done = {"stage": stage, **ended[ids[s]]}
                out[s]["jobs"].append(done)
                incomplete = done["state"] not in loop.ENDED
                if incomplete or done["state"] != "published" or (live and done["refusal"]):
                    out[s].update(incomplete=incomplete, stopped_at=stage)
                    continue
                survivors.append(s)
                if stage == "intake":
                    l2_job[s], field[s] = done["job"], fields[done["job"]]
                elif stage == "difference":
                    sources_job[s] = done["job"]
        going = survivors
    for s in going:
        out[s]["complete"] = True
    return out


def _planned(snap: loop.Snapshot, key: tuple[int, int, int], stem: str, row: dict, skip_intake: bool,
             bindings: dict[str, int]) -> list[dict]:
    """The file's chain as it would be recorded now, a job naming one not yet recorded with
    ``source_job`` null; ``NotFound`` when its PSF, reference or a packet catalog is missing."""
    return ([] if skip_intake else [intake_item(snap, key, stem, bindings)]) + [
        difference_item(snap, key, row["job"] if skip_intake else None, row["field"], bindings),
        packet_item(snap, key, row["field"], None, bindings)]


def _read(conn, run: int) -> tuple[dict, loop.Snapshot]:
    shown = run_show(conn, run)
    if shown.get("stopped") is not None:
        raise Stopped(stopped_message(run, shown["stopped"], shown["stopped_by"], shown["stopped_why"]))
    return shown, loop.snapshot(conn, run)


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
        shown, snap = _read(conn, run)
        key, row = target(snap, stem)
        bindings = open_bindings(conn, snap.dataset, [key])[key]
    pending = pending_on(snap, stem, key)
    if pending:
        raise Refused(_pending_message(run, stem, pending))
    live = shown["live"] is not None
    summary = {"run": run, "stem": stem, "key": _key(snap.dataset, key), "live": live, "skip_intake": skip_intake}
    planned = _planned(snap, key, stem, row, skip_intake, bindings)
    if dry_run:
        return {**summary, "submissions": planned}
    chain = _waves(conn_factory, snap, live, [(stem, key, row)], execute, None, skip_intake)[stem]
    return {**summary, **{k: chain[k] for k in ("jobs", "complete", "incomplete", "stopped_at")}}


def _outcome(chain: dict) -> str:
    if chain["complete"]:
        return "complete"
    if chain["incomplete"]:
        return "incomplete"
    return "failed" if chain["jobs"][-1]["state"] == "failed" else "binding refused"


def reprocess_selection(conn_factory: Callable[[], Any], run: int, selection: loop.Selection,
                        submit: Callable[[dict], int] | None, wait: Callable[[list[int]], Any] | None,
                        skip_intake: bool = False, dry_run: bool = False) -> dict:
    """Process again every official L2 file of run ``run``'s dataset that ``selection`` admits, in waves.

    The files are :func:`selected`'s. A file is not started when a job of the run is pending on it
    or its key, when its stem was read into more than one key, or when its chain cannot be built
    (its PSF, reference or a packet catalog is not official); the others go stage by stage
    (the module's waves), each file's chain the one :func:`reprocess` records.

    Parameters
    ----------
    conn_factory : callable
        Returns a context manager yielding a connection.
    run : int
        The run the jobs are recorded under.
    selection : rapidpipe.foundation.loop.Selection
        The loop's selection.
    submit : callable or None
        ``submit(item)`` records the job of ``item`` and starts it, returning its id; it may run it
        to its end. Not called on a dry run.
    wait : callable or None
        ``wait(jobs)`` returns once the jobs have ended or its own timeout passed; ``None`` when
        ``submit`` runs each job to its end.
    skip_intake : bool
        Start at the difference, which reads the official L2 row.
    dry_run : bool
        Return the files and record nothing.

    Returns
    -------
    dict
        ``run``, ``live``, ``skip_intake``, ``selection`` (its summary), ``count`` (the files to
        start), ``not_started`` (each ``stem``, ``key`` and ``reason``); then for a dry run
        ``files`` (each ``stem`` and ``key``), else ``files`` (each file's chain, as
        :func:`reprocess` reports one, with its ``outcome``: ``complete``, ``failed``, ``binding
        refused`` or ``incomplete``) and ``complete`` (every selected file's chain complete).

    Raises
    ------
    NotFound
        The run is missing, or the selection admits no official L2 row read from a file.
    Stopped
        The run is stopped.
    """
    with conn_factory() as conn:
        shown, snap = _read(conn, run)
    files = selected(snap, selection)
    if not files:
        raise NotFound(f"the selection {json.dumps(selection.summary(), sort_keys=True)} admits no official "
                       f"l2files row of dataset {snap.dataset} read from a file")
    stems = collections.Counter(stem for stem, _, _ in files)
    ready, not_started = [], []
    for stem, key, row in files:
        try:
            if stems[stem] > 1:
                raise Refused(f"{stem} was read into {stems[stem]} official l2files keys of dataset {snap.dataset}")
            pending = pending_on(snap, stem, key)
            if pending:
                raise Refused(_pending_message(run, stem, pending))
            _planned(snap, key, stem, row, skip_intake, {})
        except (NotFound, Refused) as exc:
            not_started.append({"stem": stem, "key": _key(snap.dataset, key), "reason": str(exc)})
            continue
        ready.append((stem, key, row))
    live = shown["live"] is not None
    summary = {"run": run, "live": live, "skip_intake": skip_intake, "selection": selection.summary(),
               "count": len(ready), "not_started": not_started}
    if dry_run:
        return {**summary, "files": [{"stem": stem, "key": _key(snap.dataset, key)} for stem, key, _ in ready]}
    chains = _waves(conn_factory, snap, live, ready, submit, wait, skip_intake)
    done = [{**chains[stem], "outcome": _outcome(chains[stem])} for stem, _, _ in ready]
    return {**summary, "files": done, "complete": not not_started and all(c["complete"] for c in done)}
