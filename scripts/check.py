"""Run any named check of a run, or all of them, on a sample or in full, and say what each examined.

The on-request toolbox (Ben, 2026-12-09): a person asks a closer
question of one run, typically a test run, at the depth they choose;
nothing schedules it. The after-every-run account is ``rapidpipe run
account``, not this. It reads the database, the job prefixes and the topic
and never writes.

Usage::

    python scripts/check.py --list
    python scripts/check.py --run N [--only NAME[,NAME...]] [--sample K | --full]
                            [--budget SECONDS] [--json] [--settings FILE]

``--only`` chooses checks (default: every one below). The checks that can
be sampled examine their own default sample (``--list`` gives it), ``--sample
K`` items each instead, or every item with ``--full``. ``--budget`` bounds
each check's seconds: a check is stopped between items (a job or a packet
set already started finishes first), a whole-run database check has its
query cancelled, and either is reported ``not completed`` with what it had
examined by then.

Every check reports the same shape (:class:`Result`): its name, its state,
how many items it examined and their unit, of how many in scope, its first
counter-example, what stopped it, and its seconds. The states are distinct
(:func:`state`): ``passed`` (every item in scope examined, none failed),
``sample passed`` (a sample examined, none failed: never ``passed``),
``failed`` (a counter-example found, sampled or not, stopped or not), ``not
completed`` (the budget or an error stopped it first), ``not applicable``
(nothing in scope: a check that examined nothing never reads as passed).
One line per check goes to stdout, or with ``--json`` the list as JSON.
There is no overall verdict word; the exit status is 1 when any check
failed, else 2 when any did not complete, else 0.

A sample is chosen deterministically, so two people asking the same
question examine the same items (:func:`quantile_pick`): packet sets at
evenly spaced quantiles of their forced rows, the smallest and the largest
included (the cost and the history a set's checks meet grow with them);
published jobs at evenly spaced places in job order within each stage, the
stages in proportion (:func:`stratified`); sent sets at evenly spaced places
in job order.

The checks are the scripts' own functions, called unchanged:
``validate_run.py``'s ``lineage``, ``counts``, ``tables``
(:func:`validate_run.job_table_failures` per job), ``packets``
(:func:`validate_run.packet_set_failures` per set) and ``forced``
(:func:`validate_run.reuse_failures` per set); ``read_packets.py``'s
:func:`read_packets.read_set` per set as ``reader``; ``consume_packets.py``'s
:func:`consume_packets.check` as ``delivery`` (every set counted) and
``bytes`` (sampled sets compared with the outbox). Their costs are the
2026-12-04 measurements on runs 288, 289 and 298.

``forced`` holds the forced rows it compares in memory, about 600 bytes a
row: by default it examines one set, the median by forced rows, with its
recorded predecessors, and ``--full`` is refused above
:data:`FORCED_FULL_ROWS` rows in the run's packet sets. Not here:
``validate_run.py --twice A,B``, which needs two executions of one key made
for it and is not a read-only check of a run; ``inspect_run.py``, a report
for eyes with no failure; and any check of the object catalog. The
``catalog`` check of ``sources``, ``objects`` and ``memberships`` was cut
because under ``alert_catalog = "xsources"`` it examined nothing, and
nothing yet checks the contract of the ``xobjects`` and ``xmemberships``
catalog.

The database is named as for every rapidpipe command
(``rapidpipe.db.connection``); the topic as ``rapidpipe publish`` names it,
the ``[kafka]`` table of ``--settings`` (the shipped settings by default).
"""

from __future__ import annotations

import json
import sys
import threading
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from dataclasses import asdict, dataclass
from itertools import groupby
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import consume_packets as cp  # noqa: E402 - sibling scripts, not a package
import read_packets as rpk  # noqa: E402
import validate_run as vr  # noqa: E402

from rapidpipe.exitcodes import ArgumentParser, ExitCode  # noqa: E402
from rapidpipe.products import storage  # noqa: E402

#: ``forced --full`` is refused above this many forced rows in the run's packet sets: at about 600
#: bytes a row held (measured 2026-12-04) about 12 GB; run 288's 9.7 million fit, run 298's 2.58
#: billion would need 1.5 TB.
FORCED_FULL_ROWS = 20_000_000

STATES = ("passed", "sample passed", "failed", "not completed", "not applicable")


@dataclass
class Result:
    """One check's account of one run."""

    name: str
    state: str
    examined: int
    unit: str
    of: int | None             # the items in scope, when known
    first_failure: str | None
    stopped: str | None        # "budget" or "error: ...", when something stopped it
    seconds: float

    def line(self) -> str:
        scope = f"{self.examined} of {self.of}" if self.of is not None else f"{self.examined}"
        out = f"{self.name}: {self.state}, {scope} {self.unit}, {self.seconds:.1f} s"
        if self.stopped:
            out += f" (stopped: {self.stopped})"
        return out + (f": {self.first_failure}" if self.first_failure else "")


def state(examined: int, of: int | None, failed: bool, stopped: bool) -> str:
    """A check's state from what it examined of how many in scope, whether it failed and was stopped.

    A counter-example is a failure however the check ended; nothing in scope
    is not applicable; a stopped check is not completed; a check that
    examined nothing is not applicable; fewer than every item in scope, or
    an unknown scope, is a sample.
    """
    if failed:
        return "failed"
    if of == 0:
        return "not applicable"
    if stopped:
        return "not completed"
    if examined == 0:
        return "not applicable"
    return "passed" if of is not None and examined >= of else "sample passed"


def quantile_pick(items: list, k: int) -> list:
    """``k`` of ``items``, in the order given, at evenly spaced places, both ends included.

    One item is the middle one; ``k`` at or above ``len(items)`` is every item.
    """
    n = len(items)
    if k >= n:
        return list(items)
    if k == 1:
        return [items[(n - 1) // 2]]
    return [items[round(i * (n - 1) / (k - 1))] for i in range(k)]


def stratified(items: list, k: int, stratum: Callable) -> list:
    """About ``k`` of ``items`` (grouped by ``stratum``, as given), each stratum's share in proportion
    to its size and at least one, picked by :func:`quantile_pick`."""
    picked, n = [], len(items)
    for _, group in groupby(items, key=stratum):
        group = list(group)
        picked += quantile_pick(group, max(1, k * len(group) // n))
    return picked


def remaining(deadline: float | None) -> float | None:
    return None if deadline is None else max(0.0, deadline - time.monotonic())


def over(items: list, examine: Callable, deadline: float | None,
         workers: int = 1) -> tuple[int, list[str], str | None]:
    """``examine`` (an item -> its failures) over ``items``, ``workers`` at a time, until ``deadline``.

    Returns how many were examined, their failures in item order, and what
    stopped it (``None``, ``"budget"`` or the error). Items started before the
    deadline finish and count; those not started are cancelled.
    """
    examined, failures, stopped = 0, [], None
    pool = ThreadPoolExecutor(workers)
    futures = [pool.submit(examine, item) for item in items]
    try:
        for future in futures:
            failures += future.result(timeout=remaining(deadline))
            examined += 1
    except FutureTimeout:
        stopped = "budget"
    except Exception as error:  # noqa: BLE001 - an error stops the check and is reported as its cause
        stopped = f"error: {error}"
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
    if stopped:
        for future in futures[examined:]:
            if future.done() and not future.cancelled() and future.exception() is None:
                failures += future.result()
                examined += 1
    return examined, failures, stopped


def conn():
    """This thread's database connection, validate_run's, opened on first use."""
    vr.q("SELECT 1")
    return vr._local.conn


def whole(check_fn: Callable[[], bool], deadline: float | None) -> tuple[list[str], str | None]:
    """A whole-run ``validate_run`` check's failures, its query cancelled at ``deadline``.

    It runs on a thread of its own connection; ``validate_run.report`` is
    replaced for the call so the failures come back instead of a printed line.
    A check that finishes in spite of the cancel (it was between queries)
    keeps its result.
    """
    box: dict = {}

    def keep(name, failures, detail, t0):
        box["failures"] = failures
        return not failures

    def work():
        try:
            box["conn"] = conn()
            check_fn()
        except Exception as error:  # noqa: BLE001 - reported as what stopped the check
            box["error"] = error

    real, vr.report = vr.report, keep
    try:
        worker = threading.Thread(target=work, daemon=True)
        worker.start()
        worker.join(remaining(deadline))
        cancelled = worker.is_alive()
        if cancelled:
            if "conn" in box:
                box["conn"].cancel()
            worker.join()
    finally:
        vr.report = real
    if cancelled and "error" in box:
        return [], "budget"
    if "error" in box:
        return [], f"error: {box['error']}"
    return box["failures"], None


def count(sql: str, params) -> int:
    return int(vr.q(sql, params)[0]["n"])     # a SQL sum of bigints arrives as a Decimal, which JSON refuses


#: A check's function: (run, sample size or None for every item, deadline, options) ->
#: (examined, of, failures, stopped).
Outcome = tuple[int, int | None, list[str], str | None]

PACKET_SETS = ("SELECT j.id, coalesce((j.manifest -> 'packet' ->> 'forced_rows')::bigint, 0) AS forced_rows"
               " FROM jobs j WHERE j.run = %s AND j.stage = 'packet' AND j.state = 'published'")
BOUND = (" AND EXISTS (SELECT 1 FROM official o JOIN job_fields f ON f.job = o.job AND f.parent = 'packets'"
         " WHERE o.job = j.id AND o.closed_at IS NULL AND o.product = 'packets')")


def packet_sets(run: int, bound: bool = False) -> list[int]:
    """The run's published packet sets (``bound``: those with an open binding and packets), by forced
    rows, then job."""
    rows = vr.q(PACKET_SETS + (BOUND if bound else "") + " ORDER BY 2, 1", (run,))
    return [r["id"] for r in rows]


def run_lineage(run, k, deadline, opts) -> Outcome:
    n = count("SELECT count(*) n FROM jobs WHERE run = %s", (run,))
    if not n:
        return 0, 0, [], None
    failures, stopped = whole(lambda: vr.check_lineage(run), deadline)
    return (0 if stopped else n), n, failures, stopped


def run_counts(run, k, deadline, opts) -> Outcome:
    n = count("SELECT count(*) n FROM jobs WHERE run = %s", (run,))
    if not n:
        return 0, 0, [], None
    failures, stopped = whole(lambda: vr.check_counts(run), deadline)
    return (0 if stopped else n), n, failures, stopped


def run_tables(run, k, deadline, opts) -> Outcome:
    jobs = vr.q("SELECT id, stage FROM jobs WHERE run = %s AND state = 'published' ORDER BY stage, id", (run,))
    chosen = jobs if k is None else stratified(jobs, k, lambda j: j["stage"])

    def examine(j):
        (row,) = vr.q("SELECT id, manifest FROM jobs WHERE id = %s", (j["id"],))
        return vr.job_table_failures(row)[0]

    return _with_of(over(chosen, examine, deadline, vr.WORKERS), len(jobs))


def run_packets(run, k, deadline, opts) -> Outcome:
    sets = packet_sets(run)
    chosen = sets if k is None else quantile_pick(sets, k)
    return _with_of(over(chosen, lambda job: vr.packet_set_failures(job)[0], deadline, vr.WORKERS), len(sets))


def run_reader(run, k, deadline, opts) -> Outcome:
    sets = packet_sets(run, bound=True)
    chosen = sets if k is None else quantile_pick(sets, k)
    return _with_of(over(chosen, lambda job: rpk.read_set(conn(), job)[1], deadline), len(sets))


def run_forced(run, k, deadline, opts) -> Outcome:
    sets = packet_sets(run)
    chosen = sets if k is None else quantile_pick(sets, k)
    held: dict | None = {} if k is None else None      # in full, every set read once and kept

    def pairs(job):
        if held is None:
            return vr.forced_pairs(job)
        if job not in held:
            held[job] = vr.forced_pairs(job)
        return held[job]

    return _with_of(over(chosen, lambda job: vr.reuse_failures(job, pairs(job), pairs)[0], deadline),
                    len(sets))


def _with_of(done: tuple[int, list[str], str | None], of: int) -> Outcome:
    examined, failures, stopped = done
    return examined, of, failures, stopped


def _until(messages, deadline, stopped: list):
    """``messages`` until ``deadline``; ``stopped`` gets ``"budget"`` when it cut them short."""
    for message in messages:
        if deadline is not None and time.monotonic() > deadline:
            stopped.append("budget")
            return
        yield message


def _topic(run, k, deadline, opts, compare: bool) -> Outcome:
    c = conn()
    stamped = cp.stamped_sets(c, run)
    located = [s for s in stamped if s["partition"] is not None and s["first"] is not None]
    failures = [f"packet set {s['job']}: stamped without acknowledgement offsets"
                for s in stamped if s not in located]
    chosen = located if not compare or k is None else quantile_pick(located, k)
    sids = cp.index_sids(c, [s["job"] for s in chosen])
    sets = {s["job"]: {"sids": sids[s["job"]], "sampled": compare} for s in chosen}
    of = sum(len(s) for s in sids.values()) if not compare or k is None else count(
        "SELECT coalesce(sum((manifest -> 'metrics' ->> 'n_packets')::bigint), 0) n FROM jobs"
        " WHERE id = ANY(%s)", ([s["job"] for s in located],))
    if not chosen:
        return 0, of, failures, None
    stopped: list = []
    messages = cp.read_ranges(opts["kafka"], cp.merged_ranges(chosen))
    try:
        counts, more = cp.check(_until(messages, deadline, stopped), sets, lambda job: cp.outbox(c, job))
    finally:
        messages.close()
    if stopped:                     # what the budget left unread is not a failure
        more = [f for f in more if not f.endswith(": never read")]
    return counts["kept"] if compare else counts["seen"], of, failures + more, (stopped or [None])[0]


@dataclass(frozen=True)
class Check:
    name: str
    contract: str
    scales_with: str
    unit: str
    sample: int | None          # the default sample size; None: always every item
    run: Callable[..., Outcome]


CHECKS = (
    Check("lineage", "every row, input row and binding of the run resolves to a published job's row of its"
          " key, except those declared empty", "the run's rows and input rows, one database pass (more than"
          " an hour at run 298's size)", "jobs", None, run_lineage),
    Check("counts", "the run has jobs and none is failed, launched or running", "the run's rows in every"
          " table, counted (about an hour at run 298's size)", "jobs", None, run_counts),
    Check("tables", "every published job's Parquet outputs equal its table rows in count and its manifest's"
          " checksums, and no table holds rows the job did not declare", "the jobs' Parquet bytes, the"
          " packet sets' forced.parquet most of it (100 jobs: about 2 minutes at run 298's size)",
          "published jobs", 100, run_tables),
    Check("packets", "every packet's locator decodes to its record, of its recorded source set, its trigger"
          " a member of its object with nDiaSources its members at or before it, its history before it,"
          " its cutouts at the stamp size and every forced entry its forced.parquet row",
          "about 6 s a set and 30 us a forced row (20 sets: about 6 minutes at run 298's size)",
          "packet sets", 20, run_packets),
    Check("reader", "read_packets.py's contracts: every record valid against its schema version, the"
          " container exactly the index's records, cutouts open at the stamp size with off-chip pixels 0.0,"
          " forced entries the forced rows calibrated to nJy, history before the trigger, the index"
          " decoding to its record, of a recorded source and an object the trigger belongs to",
          "about 5 s a set and 38 us a forced row (20 sets: about 7 minutes at run 298's size)",
          "bound packet sets", 20, run_reader),
    Check("forced", "a forced row a recorded predecessor set also holds is a predecessor's measurement, value"
          " for value: reused, never measured again", "the chosen sets' and their predecessors' forced"
          f" rows, held at about 600 bytes a row (one median set: about 3 minutes at run 298's size;"
          f" --full refused above {FORCED_FULL_ROWS:,} rows)", "packet sets", 1, run_forced),
    Check("delivery", "every packet of every stamped set is read back from the topic at its recorded"
          " partition and offsets, none missing and none unknown, and every stamped set carries its"
          " offsets", "the messages in the run's offset ranges, about 1,100 a second (about 20 minutes"
          " at run 298's size)", "packets", None, lambda *a: _topic(*a, compare=False)),
    Check("bytes", "each sampled set's messages decode to one record valid against its schema version and"
          " equal the outbox's bytes", "the sampled sets' messages, about 37 ms each (3 sets: about"
          " 4 minutes at run 298's size)", "packets", 3, lambda *a: _topic(*a, compare=True)),
)
BY_NAME = {c.name: c for c in CHECKS}


def perform(check: Check, run: int, k: int | None, budget: float | None, opts: dict) -> Result:
    """One check of ``run``: every item with ``k`` None, else ``k`` (or its default) items; its
    :class:`Result`."""
    t0 = time.monotonic()
    size = None if check.sample is None else k
    try:
        examined, of, failures, stopped = check.run(run, size, None if budget is None else t0 + budget, opts)
    except Exception as error:  # noqa: BLE001 - an error stops the check and is reported as its cause
        examined, of, failures, stopped = 0, None, [], f"error: {error}"
    return Result(check.name, state(examined, of, bool(failures), bool(stopped)), examined, check.unit, of,
                  failures[0] if failures else None, stopped, round(time.monotonic() - t0, 1))


def exit_status(results: list[Result]) -> int:
    """1 when any check failed, else 2 when any did not complete, else 0."""
    states = {r.state for r in results}
    if "failed" in states:
        return int(ExitCode.FAILURE)
    if "not completed" in states:
        return int(ExitCode.INCOMPLETE)
    return int(ExitCode.SUCCESS)


def main(argv: list[str] | None = None) -> int:
    parser = ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run", type=int)
    parser.add_argument("--list", action="store_true", help="each check's contract and cost, then exit")
    parser.add_argument("--only", help=f"comma-separated checks; default all: {','.join(BY_NAME)}")
    size = parser.add_mutually_exclusive_group()
    size.add_argument("--sample", type=int, metavar="K", help="K items for every check that can be sampled")
    size.add_argument("--full", action="store_true", help="every item, for every check")
    parser.add_argument("--budget", type=float, metavar="SECONDS", help="each check's seconds at most")
    parser.add_argument("--json", action="store_true", help="the results as one JSON list")
    parser.add_argument("--settings", type=Path, default=cp.SHIPPED,
                        help="a TOML file whose [kafka] table names the topic's parameters")
    args = parser.parse_args(argv)
    if args.list:
        for c in CHECKS:
            size = "not sampled" if c.sample is None else f"sampled by default ({c.sample})"
            print(f"{c.name}: {c.contract}.\n    examines {c.unit}, {size}; cost: {c.scales_with}")
        return int(ExitCode.SUCCESS)
    if args.run is None:
        parser.error("--run is required")
    names = args.only.split(",") if args.only else list(BY_NAME)
    unknown = [n for n in names if n not in BY_NAME]
    if unknown:
        parser.error(f"unknown checks {unknown}; --list names them")
    if args.sample is not None and args.sample < 1:
        parser.error("--sample must be at least 1")
    opts = {"kafka": tomllib.loads(args.settings.read_text())["kafka"]}
    results = []
    with vr._opened:
        if args.full and "forced" in names:
            rows = sum(r["forced_rows"] for r in vr.q(
                "SELECT coalesce((manifest -> 'packet' ->> 'forced_rows')::bigint, 0) AS forced_rows FROM jobs"
                " WHERE run = %s AND stage = 'packet' AND state = 'published'", (args.run,)))
            if rows > FORCED_FULL_ROWS:
                parser.error(f"forced --full refused: run {args.run}'s packet sets hold {rows:,} forced rows,"
                             f" more than {FORCED_FULL_ROWS:,}; the check holds every one in memory at about"
                             " 600 bytes a row. Leave forced out of --only, or sample it with --sample K")
        vr._s3 = storage.s3_client()
        for name in names:
            check = BY_NAME[name]
            k = None if args.full else (args.sample or check.sample)
            result = perform(check, args.run, k, args.budget, opts)
            results.append(result)
            if not args.json:
                print(result.line(), flush=True)
    if args.json:
        print(json.dumps([asdict(r) for r in results], indent=1))
    return exit_status(results)


if __name__ == "__main__":
    sys.exit(main())
