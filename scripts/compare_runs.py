"""Compare two runs on the epochs both have official difference images for: the scorecard's columns.

    scripts/compare_runs.py --run-a A --run-b B

Outside the pipeline, like ``inspect_run.py`` and ``completeness.py``, whose
functions compute the scorecard's columns (the only counts defined here are
the detections' and the reference table's): it reads ``job_metrics``, the
official difference images, packets and ``xsources`` and, for an injected
dataset, the truth, and writes nothing. The epochs are the
(exposure name, SCA) both runs have a row in ``diffimages_official`` for,
the name from ``exposure_ids`` of each run's dataset, since two datasets
give one exposure two ids (:func:`by_name`); an epoch in one run only is
named on the ``unshared`` line and never compared.

The null table, one row per epoch and run, then each run's median row (the
scorecard's HLWAS null columns): ``n_candidates`` (before the cap),
``n_sources`` (kept), ``n_sources_snr_gt20``, the epoch's official packets,
its detections that can trigger, positive and negative (the difference
job's rows in ``xsources``), those seen once (``--seen-once``, below),
``core_fraction``, ``ring_fraction``, the registration offset
``hypot(registration_dx_px, registration_dy_px)`` as the gate reads it, and the
difference job's ``container_seconds``; a metric the job did not record is a
dash, as ``job_metrics`` leaves it absent.

Two runs' numbers on one epoch are like for like only when its reference was
built from the same frames in both (:func:`reference_frames`: the L2 file
names ``refimimages`` lists for the reference the difference used). The
reference table follows the null table: the shared epochs whose reference
frames are the same in both runs and the others, each with its count, how many
of its epochs are equal in every column of their own (not the difference's
seconds, nor those seen once, which other epochs move), and each run's
medians. A change of code is read on the first group; the second mixes it
with the reference.

``--seen-once`` counts, per epoch, the detections with no other detection of
the same run within :data:`SEEN_ONCE_ARCSEC` in another exposure of the shared
epochs (:func:`seen_once`): a cosmic-ray hit is seen once, a star's residual
or a variable again wherever another exposure covers it. Its level depends on
how often the epochs overlap, so it is read as one run beside the other on
the same epochs. It reads every such detection's position, so it is asked
for, not the default.

Injected is a property of the dataset: ``completeness.py`` finds each run's
truth under its dataset's ``catalog/`` prefix, and when both runs have one, the
injected tables follow, computed by its ``measure`` over the shared epochs:
per epoch the truth rows, detected and false positives (packets on sources
not in the truth), each run's mean and highest false positives per epoch,
and detected per magnitude bin. Exits 2 when one run's dataset has a truth
and the other's has none, naming them.

The drift gate, ``--spread F``: F (TOML) gives each of :data:`DRIFT`'s columns
its spread, ``column = [low, high]``, the lowest and highest a sample of runs
recorded (a column equal across the sample is ``[v, v]``, compared for
equality). Each run's row is printed beside the spread, and run B's is the one
judged: a value outside its spread, or absent, is **red**, and the script
exits 1. The nightly drift run passes the previous day's run as A and its own
as B (rapid_docs, the drift page).
"""

from __future__ import annotations

import argparse
import importlib.util
import math
import statistics
import sys
from pathlib import Path


def _script(name: str):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parent / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


inspect_run = _script("inspect_run")
completeness = _script("completeness")

#: The null table's columns: heading and how a difference job's metric ``values`` give it.
NULL_COLUMNS = [
    ("candidates before the cap", lambda v: v.get("n_candidates")),
    ("kept", lambda v: v.get("n_sources")),
    ("S/N > 20", lambda v: v.get("n_sources_snr_gt20")),
    ("packets", lambda v: v.get("packets")),
    ("detections +", lambda v: v.get("detections_positive")),
    ("detections -", lambda v: v.get("detections_negative")),
    ("seen once", lambda v: v.get("seen_once")),
    ("core", lambda v: v.get("core_fraction")),
    ("ring", lambda v: v.get("ring_fraction")),
    ("registration px", lambda v: (math.hypot(v["registration_dx_px"], v["registration_dy_px"])
                                   if "registration_dx_px" in v and "registration_dy_px" in v else None)),
    ("difference s", lambda v: v.get("container_seconds")),
]
SIGNED = {"core", "ring"}
#: The columns that are not the epoch's own result: its job's seconds, and its detections seen
#: once, which other epochs' detections move. Two runs of one code on one reference differ in them.
NOT_ITS_OWN = {"difference s", "seen once"}
#: A detection with none of its run within this of it in another exposure is seen once, arcsec.
SEEN_ONCE_ARCSEC = 0.15

#: The file names of the L2 rows each difference job's reference was built from, as one digest.
REFERENCE_FRAMES = ("SELECT d.job, md5(string_agg(i.scope ->> 'file', ',' ORDER BY i.scope ->> 'file'))"
                    " FROM diffimages d JOIN refimages rf ON rf.rfid = d.rfid"
                    " JOIN refimimages ri ON ri.job = rf.job AND ri.rfid = rf.rfid"
                    " JOIN l2files l ON l.rid = ri.rid JOIN jobs i ON i.id = l.job"
                    " WHERE d.job = ANY(%s) GROUP BY d.job")

#: The drift gate's columns: over the shared epochs, the median packets, core, ring and difference
#: seconds per epoch (the null table's), the injected sources detected by a source scoring at least
#: ``[packet] rb_threshold``, and the mean false positives per epoch (``completeness.false_positives``).
DRIFT = ["packets", "core", "ring", "detected at the threshold", "false positives", "difference s"]


def by_name(rows: list[tuple]) -> tuple[dict, dict]:
    """One run's official difference images keyed by (exposure name, SCA): its ``(name, sca, job, expid)``
    rows as ``jobs`` (epoch to job) and ``ids`` (epoch to the run's own expid)."""
    return {(n, s): j for n, s, j, _ in rows}, {(n, s): e for n, s, _, e in rows}


def shared(a: dict, b: dict) -> tuple[list, list, list]:
    """The epochs of both, of ``a`` only and of ``b`` only, sorted; ``a`` and ``b`` keyed by (name, SCA)."""
    return sorted(a.keys() & b.keys()), sorted(a.keys() - b.keys()), sorted(b.keys() - a.keys())


def null_row(values: dict) -> list:
    """One epoch's null columns from its difference job's metric ``values`` and its ``packets`` count."""
    return [column(values) for _, column in NULL_COLUMNS]


def _cell(heading: str, value) -> str:
    return "—" if value is None else inspect_run._fmt(value, signed=heading in SIGNED)


def medians(rows: dict, epochs: list) -> list:
    """One run's median of each null column over ``epochs``; ``None`` where no epoch recorded it."""
    out = []
    for i in range(len(NULL_COLUMNS)):
        got = [rows[e][i] for e in epochs if rows[e][i] is not None]
        out.append(statistics.median(got) if got else None)
    return out


def null_table(runs: dict, epochs: list) -> str:
    """The null table: a row per epoch and run, then each run's median over the epochs."""
    heads = [h for h, _ in NULL_COLUMNS]
    lines = ["| epoch | run | " + " | ".join(heads) + " |", "|---|---|" + "---|" * len(heads)]
    for e in epochs:
        for run, rows in runs.items():
            lines.append(f"| {e[0]} sca {e[1]} | {run} | "
                         + " | ".join(_cell(h, v) for h, v in zip(heads, rows[e])) + " |")
    for run, rows in runs.items():
        lines.append(f"| median | {run} | "
                     + " | ".join(_cell(h, v) for h, v in zip(heads, medians(rows, epochs))) + " |")
    return "\n".join(lines)


def by_reference(epochs: list, frames_a: dict, frames_b: dict) -> dict:
    """The shared epochs in two groups: ``same``, those whose reference was built from the same
    frames in both runs, and ``other``, the rest, an epoch whose frames one run does not record
    among them. ``frames_a`` and ``frames_b`` give an epoch its :func:`reference_frames` digest."""
    same = [e for e in epochs if frames_a.get(e) is not None and frames_a.get(e) == frames_b.get(e)]
    return {"same": same, "other": [e for e in epochs if e not in set(same)]}


def equal_epochs(runs: dict, epochs: list) -> int:
    """How many of ``epochs`` have every null column but :data:`NOT_ITS_OWN` equal in every run."""
    keep = [i for i, (h, _) in enumerate(NULL_COLUMNS) if h not in NOT_ITS_OWN]
    rows = list(runs.values())
    return sum(all([r[e][i] for i in keep] == [rows[0][e][i] for i in keep] for r in rows[1:]) for e in epochs)


def reference_table(runs: dict, groups: dict) -> str:
    """The reference table: for the epochs on the same reference frames and for the others, their
    count, how many are equal in every column of their own (:func:`equal_epochs`), and each run's medians."""
    heads = [h for h, _ in NULL_COLUMNS]
    lines = ["| reference frames | epochs | equal | run | " + " | ".join(heads) + " |",
             "|---|---|---|---|" + "---|" * len(heads)]
    for name, epochs in groups.items():
        equal = equal_epochs(runs, epochs)
        for run, rows in runs.items():
            lines.append(f"| {name} | {len(epochs)} | {equal} | {run} | "
                         + " | ".join(_cell(h, v) for h, v in zip(heads, medians(rows, epochs))) + " |")
    return "\n".join(lines)


def seen_once(exposure, ra, dec, radius_arcsec: float = SEEN_ONCE_ARCSEC):
    """Which detections have none within ``radius_arcsec`` in another exposure.

    Parameters
    ----------
    exposure : array_like
        Each detection's exposure, any labels that compare equal for one exposure.
    ra, dec : array_like of float
        Each detection's position [deg].
    radius_arcsec : float
        The match radius [arcsec].

    Returns
    -------
    numpy.ndarray of bool
        True where no detection of another exposure lies within the radius; a
        neighbour in the detection's own exposure does not count.
    """
    import numpy as np
    from scipy.spatial import cKDTree

    exposure = np.asarray(exposure)
    if len(exposure) < 2:
        return np.ones(len(exposure), dtype=bool)
    a, d = np.radians(np.asarray(ra, dtype=float)), np.radians(np.asarray(dec, dtype=float))
    xyz = np.column_stack([np.cos(d) * np.cos(a), np.cos(d) * np.sin(a), np.sin(d)])
    chord = 2.0 * np.sin(np.radians(radius_arcsec / 3600.0) / 2.0)
    # neighbours in every exposure less those in its own, itself in both: no list of pairs is held
    others = cKDTree(xyz).query_ball_point(xyz, chord, return_length=True, workers=-1)
    for name in np.unique(exposure):
        own = exposure == name
        others[own] -= cKDTree(xyz[own]).query_ball_point(xyz[own], chord, return_length=True)
    return others == 0


def detection_counts(cur, jobs: dict, with_seen_once: bool) -> dict:
    """Each epoch's detections that can trigger, from its difference job's rows in ``xsources``.

    Parameters
    ----------
    cur : cursor
        On the pipeline's database.
    jobs : dict
        Epoch, (exposure name, SCA), to its difference job, the run's shared epochs.
    with_seen_once : bool
        Also read each detection's position and count those :func:`seen_once`.

    Returns
    -------
    dict
        Epoch to ``{"detections_positive", "detections_negative"}``, and ``"seen_once"``
        when asked; an epoch with no row has zeros.
    """
    epoch = {job: e for e, job in jobs.items()}
    out = {e: {"detections_positive": 0, "detections_negative": 0, **({"seen_once": 0} if with_seen_once else {})}
           for e in jobs}
    if not with_seen_once:
        cur.execute("SELECT job, isdiffpos, count(*) FROM xsources WHERE job = ANY(%s) GROUP BY 1, 2",
                    (list(epoch),))
        for job, positive, n in cur.fetchall():
            out[epoch[job]]["detections_positive" if positive else "detections_negative"] = n
        return out
    import numpy as np

    cur.execute("SELECT job, array_agg(isdiffpos), array_agg(ra), array_agg(dec) FROM xsources"
                " WHERE job = ANY(%s) GROUP BY job", (list(epoch),))
    got = cur.fetchall()
    if not got:
        return out
    sizes = [len(r[1]) for r in got]
    positive, ra, dec = (np.concatenate([np.asarray(r[i]) for r in got]) for i in (1, 2, 3))
    once = seen_once(np.repeat([epoch[r[0]][0] for r in got], sizes), ra, dec)
    start = 0
    for (job, *_), n in zip(got, sizes):
        mine = slice(start, start + n)
        out[epoch[job]] = {"detections_positive": int(positive[mine].sum()),
                           "detections_negative": int(n - positive[mine].sum()), "seen_once": int(once[mine].sum())}
        start += n
    return out


def reference_frames(cur, jobs: dict) -> dict:
    """Each epoch's reference as a digest of the L2 file names it was built from (:data:`REFERENCE_FRAMES`);
    an epoch whose reference records no frames has none. ``jobs`` is epoch to difference job."""
    epoch = {job: e for e, job in jobs.items()}
    cur.execute(REFERENCE_FRAMES, (list(epoch),))
    return {epoch[job]: digest for job, digest in cur.fetchall()}


def drift_row(rows: dict, epochs: list, measured: dict | None, threshold: float | None) -> dict:
    """One run's :data:`DRIFT` row from its null rows over ``epochs`` and, for an injected run, its
    ``completeness.measure``; a column the run cannot give is ``None``."""
    heads = [h for h, _ in NULL_COLUMNS]

    def median(heading):
        got = [rows[e][heads.index(heading)] for e in epochs if rows[e][heads.index(heading)] is not None]
        return statistics.median(got) if got else None

    row = {c: median(c) for c in ("packets", "core", "ring", "difference s")}
    row["detected at the threshold"] = row["false positives"] = None
    if measured is not None:
        r = measured["rows"]
        if threshold is not None:
            row["detected at the threshold"] = int((r["detected"] & (r["rb"].astype(float) >= threshold)).sum())
        row["false positives"] = float(completeness.false_positives(measured["ep"]).mean())
    return row


def red(row: dict, spread: dict) -> list[str]:
    """The columns of ``row`` outside ``spread`` (``{column: [low, high]}``, inclusive) or absent."""
    return [c for c, (low, high) in spread.items() if row.get(c) is None or not low <= row[c] <= high]


def gate_table(drift: dict, spread: dict, judged: int) -> str:
    """Each run's drift row beside the spread, the judged run's verdict per column."""
    runs = list(drift)
    lines = ["| column | " + " | ".join(f"run {r}" for r in runs) + " | spread | run " + str(judged) + " |",
             "|---|" + "---|" * (len(runs) + 2)]
    bad = red(drift[judged], spread)
    for c, (low, high) in spread.items():
        lines.append(f"| {c} | " + " | ".join(_cell(c, drift[r].get(c)) for r in runs)
                     + f" | {_cell(c, low)} to {_cell(c, high)} | {'RED' if c in bad else 'green'} |")
    return "\n".join(lines)


def injected_tables(measured: dict, names: dict) -> str:
    """Per epoch truth, detected and false positives; each run's mean and highest; detected per bin.
    ``names`` gives each run's (expid, SCA) its (name, SCA), so the two runs' epochs line up."""
    lines = ["| epoch | run | truth | detected | false positives |", "|---|---|---|---|---|"]
    eps = {}
    for run, m in measured.items():
        ep = m["ep"].assign(fp=completeness.false_positives(m["ep"]))
        ep["name"] = [names[run][(e, s)][0] for e, s in zip(ep["expid"], ep["sca"])]
        eps[run] = ep.set_index(["name", "sca"])
    for e in sorted(set().union(*(ep.index for ep in eps.values()))):
        for run, ep in eps.items():
            if e in ep.index:
                r = ep.loc[e]
                lines.append(f"| {e[0]} sca {e[1]} | {run} | "
                             + " | ".join(_cell("", r[c] if r[c] == r[c] else None)
                                          for c in ("truth", "detected", "fp")) + " |")
    for run, m in measured.items():
        rows, fp = m["rows"], eps[run]["fp"]
        lines.append(f"| all | {run} | {len(rows)} | {int(rows['detected'].sum())} |"
                     f" mean {fp.mean():.1f}, highest {fp.max():.0f} |")
    tables = {run: m["table"].set_index("mag_bin") for run, m in measured.items()}
    names = list(tables)
    bins = sorted(set().union(*(t.index for t in tables.values())))
    lines += ["", "| AB bin | " + " | ".join(f"run {n} detected of injected" for n in names) + " |",
              "|---|" + "---|" * len(names)]
    for b in bins:
        cells = [f"{t.loc[b, 'detected']:.0f} of {t.loc[b, 'injected']:.0f}" if b in t.index else "—"
                 for t in tables.values()]
        lines.append(f"| {b:.1f} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    p.add_argument("--run-a", type=int, required=True)
    p.add_argument("--run-b", type=int, required=True)
    p.add_argument("--spread", type=Path, help="the drift gate's spread (TOML): judge run B, exit 1 on red")
    p.add_argument("--seen-once", action="store_true",
                   help=f"count each epoch's detections with none within {SEEN_ONCE_ARCSEC} arcsec in another exposure")
    a = p.parse_args(argv)
    spread = None
    if a.spread:
        import tomllib

        spread = tomllib.loads(a.spread.read_text())
        unknown = set(spread) - set(DRIFT)
        if unknown:
            p.error(f"{a.spread}: not a drift column: {sorted(unknown)}")
    from rapidpipe.db.connection import connect

    jobs, ids, data, rows, counts, frames = {}, {}, {}, {}, {}, {}
    with connect(application_name="compare_runs") as conn:
        for run in (a.run_a, a.run_b):
            with conn.cursor() as cur:
                cur.execute("SELECT x.name, d.sca, d.job, d.expid FROM diffimages_official d"
                            " JOIN exposure_ids x ON x.dataset = d.dataset AND x.expid = d.expid WHERE d.run = %s", (run,))
                jobs[run], ids[run] = by_name(cur.fetchall())
                cur.execute(inspect_run.QUERY, (run,))
                names = [d[0] for d in cur.description]
                rows[run] = [dict(zip(names, r)) for r in cur.fetchall()]
            conn.commit()
            data[run] = completeness.load(conn, run)
        epochs, only_a, only_b = shared(jobs[a.run_a], jobs[a.run_b])
        for run in (a.run_a, a.run_b):
            with conn.cursor() as cur:
                mine = {e: jobs[run][e] for e in epochs}
                counts[run] = detection_counts(cur, mine, a.seen_once)
                frames[run] = reference_frames(cur, mine)
            conn.commit()
    print(f"runs {a.run_a} ({data[a.run_a]['run']['dataset']}) and {a.run_b} ({data[a.run_b]['run']['dataset']}):"
          f" {len(epochs)} shared epochs")
    print(f"unshared: run {a.run_a} only {only_a or 'none'}; run {a.run_b} only {only_b or 'none'}")
    if not epochs:
        return 1 if spread else 0
    table = {}
    for run in (a.run_a, a.run_b):
        diff = inspect_run.by_stage(rows[run]).get("difference", {})
        packets = data[run]["packets"].groupby(["expid", "sca"]).size().to_dict()
        table[run] = {e: null_row({**diff.get(jobs[run][e], {}).get("values", {}), **counts[run][e],
                                   "packets": packets.get((ids[run][e], e[1]), 0)}) for e in epochs}
    print("\n" + null_table(table, epochs))
    print("\n" + reference_table(table, by_reference(epochs, frames[a.run_a], frames[a.run_b])))
    files = {run: completeness.truth_files(data[run]["intake"]) for run in (a.run_a, a.run_b)}
    measured = {run: None for run in files}
    if not all(files.values()) and any(files.values()):
        have = [r for r, f in files.items() if f]
        lack = [r for r, f in files.items() if not f]
        print(f"run {have[0]}'s dataset has a truth and run {lack[0]}'s has none: not an injected pair",
              file=sys.stderr)
        return 2
    if all(files.values()):
        measured = {run: completeness.measure(data[run], files[run], epochs={(ids[run][e], e[1]) for e in epochs},
                                              with_history=False) for run in (a.run_a, a.run_b)}
        print("\n" + injected_tables(measured, {run: {(e, s): (n, s) for (n, s), e in ids[run].items()}
                                                 for run in ids}))
    if spread is None:
        return 0
    drift = {}
    for run in (a.run_a, a.run_b):
        body = data[run]["run"]["settings"].get("settings", data[run]["run"]["settings"])
        drift[run] = drift_row(table[run], epochs, measured[run], body.get("packet", {}).get("rb_threshold"))
    print("\n" + gate_table(drift, spread, a.run_b))
    bad = red(drift[a.run_b], spread)
    print(f"\nDrift gate run {a.run_b} against run {a.run_a}: {'RED ' + ', '.join(bad) if bad else 'GREEN'}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
