"""``rapidpipe vpo``: the duties of regular operations (``rapidpipe.vpo``), and the older resident command.

``vpo due`` is the deployment's question, asked every minute: one line of JSON naming the duties of
the environment's groups (``--groups`` or ``RAPIDPIPE_VPO_GROUPS``, a comma list; none by default)
to start now, those needing attention (three intervals without a pass that worked) and those paused. ``vpo status`` lists every duty with its
condition, last pass, next due time, backlog (``n/a`` for a duty that keeps none) and freshness; ``vpo show DUTY`` says what one keeps
up to date and prints its recorded state; ``vpo run DUTY [--dry]`` makes one pass and prints its
line; ``vpo pause DUTY --why TEXT`` and ``vpo resume DUTY`` record or lift a pause (a group's name
stands for its duties). Their store is ``--root`` or ``RAPIDPIPE_VPO_ROOT``, a directory or an
S3 prefix. ``run`` exits 0 for a pass that is ok, paused or dry and 1 for one that failed.
``vpo candidate LABEL --why TEXT [--dry]`` makes the candidate version beside the current one, a
copy of it under a new name, which the ``products`` duty then works (``rapidpipe.vpo.products``,
"The candidate"); it prints one line of JSON and exits 65 when refused.
``vpo retry RUN [--job N ...] [--dry]`` submits again the failed jobs of a run the ``products`` duty
works, by the duty's own rule (``rapidpipe.vpo.products``, "A failed job"), or the jobs named; it prints
one line of JSON, each job with its cause and earlier tries, and exits 65 when refused.

``vpo run --hold`` with no duty is the resident planner, of which the held pass is built.

The VPO is to admit arriving L2 files and carry the live run forward with no
person in the path; its design is the ``rapid_docs`` operations page's. What
is built here is the resident command with that work off, ``vpo run --hold``,
so the deployment's service, its log and its alarms can stand before the
planner does anything: a held pass reaches the database, admits nothing,
submits nothing and prints one line. Without ``--hold`` the command exits 69
(``ExitCode.NOT_IMPLEMENTED``).
"""

from __future__ import annotations

import argparse
import datetime
import getpass
import json
import os
import signal
import threading
import time
from typing import Any

import psycopg2

from rapidpipe.db.connection import ConnectionUnavailable, connect
from rapidpipe.exitcodes import CommandExit, ExitCode
from rapidpipe.vpo import DUTIES, GROUPS, STAMP, _now, due, health, next_due, pause, resume, run_pass, state
from rapidpipe.vpo.store import Store


def add_parser(subparsers: Any) -> None:
    """Declare ``vpo`` and its one verb, ``run``, on ``rapidpipe``'s parser."""
    vpo = subparsers.add_parser(
        "vpo", help="Regular operations: the duties, and the resident planner's held pass.",
        description="The VPO is RAPID's regular operations: a group of small duties, each of which keeps "
                    "one thing up to date. 'status' lists them, 'show' describes one, 'run DUTY' makes one "
                    "pass, and 'pause' and 'resume' stop and restart one without touching the others. "
                    "'run --hold' with no duty is the older resident planner, which the deployment's "
                    "service starts and stops.")
    vpo.set_defaults(group_parser=vpo)
    verbs = vpo.add_subparsers(dest="verb")
    run = verbs.add_parser(
        "run", help="Run planning passes until told to stop; with --hold, each admits and submits nothing.",
        description="Run planning passes until SIGTERM or SIGINT, on which the pass in hand is finished "
                    "and the command exits 0. Built so far: the held pass, under --hold. A held pass "
                    "makes one connection to the database and one statement on it that reads no table, "
                    "admits no file, submits no job, and prints one summary line of JSON on stdout: "
                    "pass (its number), at, seconds, held, admitted and submitted (both 0 while held) "
                    "and, when the database could not be reached, unreachable with the reason. Passes "
                    "are --interval seconds apart. A pass the database refuses is tried again at the "
                    "next interval; when none has reached it for --patience seconds the command exits "
                    "75, so the service that runs it restarts it and its failure is told. Without "
                    "--hold the command exits 69 before its first pass: admission is not built.")
    run.add_argument("duty", nargs="?", choices=sorted(DUTIES), help="Make one pass of this duty and print its line.")
    run.add_argument("--dry", action="store_true", help="With a duty: say what the pass would do and change nothing.")
    run.add_argument("--root", help="With a duty: the duties' store (default RAPIDPIPE_VPO_ROOT).")
    for verb, text in (("status", "List every duty: group, state, last pass, next due time, backlog, freshness and what its last pass did."),
                       ("show", "Say what a duty keeps up to date and print its recorded state as JSON."),
                       ("pause", "Record a pause: the duty's passes do no work until it is resumed."),
                       ("resume", "Lift a pause."),
                       ("due", "Name the duties to start now and those needing attention, as one line of JSON.")):
        sub = verbs.add_parser(verb, help=text, description=text)
        sub.add_argument("--root", help="The duties' store (default RAPIDPIPE_VPO_ROOT).")
        if verb == "due":
            sub.add_argument("--groups", help="The groups this environment runs, a comma list (default RAPIDPIPE_VPO_GROUPS).")
        if verb == "show":
            sub.add_argument("duty", choices=sorted(DUTIES))
        elif verb in ("pause", "resume"):
            sub.add_argument("duty", choices=sorted(DUTIES) + list(GROUPS), help="A duty, or a group for all of its duties.")
        if verb == "pause":
            sub.add_argument("--why", required=True, help="The reason, recorded with who paused it and when.")
    made = verbs.add_parser(
        "candidate", help="Make the candidate version beside the current one: its image, settings and calibration under a new label.",
        description="Make the candidate processing version: the current label's image, calibration inputs and run "
                    "(revision, settings body and layers, copied to the live run of dataset LABEL) under LABEL, "
                    "recorded in processing_versions with no current_since. The products duty's next pass works "
                    "the candidate's load case beside the current label's work. Refused while a candidate exists.")
    made.add_argument("label", help="The new label, a person's name for the version.")
    made.add_argument("--why", required=True, help="Why the candidate is made, recorded on its label and run.")
    made.add_argument("--dry", action="store_true", help="Say what would be made and change nothing.")
    made.add_argument("--root", help="The duties' store (default RAPIDPIPE_VPO_ROOT).")
    again = verbs.add_parser(
        "retry", help="Submit again the failed jobs of a run that failed for a passing cause, or those named.",
        description="Submit again the failed jobs of RUN, one the products duty works, that failed for a passing "
                    "cause (a broken read from S3, a container that died without recording why) and have had no "
                    "other try: what the duty's next pass would do. --job names jobs instead, whatever their cause "
                    "and tries. Either way a job is left alone when no unfinished image marked process waits on it, "
                    "its run is stopped, Batch has not ended it, or the ceiling on outstanding jobs is reached.")
    again.add_argument("run", type=int, metavar="RUN", help="The run's id.")
    again.add_argument("--job", type=int, action="append", dest="jobs", metavar="N", help="A job by id; repeat for more.")
    again.add_argument("--dry", action="store_true", help="Name each job it would submit, its cause and its tries, and change nothing.")
    again.add_argument("--root", help="The duties' store (default RAPIDPIPE_VPO_ROOT).")
    run.add_argument("--hold", action="store_true",
                     help="Admit and submit nothing: the command resident, reporting and reaching the "
                          "database, with its work off.")
    run.add_argument("--once", action="store_true", help="Run one pass and exit 0.")
    run.add_argument("--interval", type=float, default=60.0, help="Seconds between passes (default 60).")
    run.add_argument("--patience", type=float, default=900.0,
                     help="Seconds without a pass that reached the database before exit 75 (default 900).")


def _store(args: argparse.Namespace) -> Store:
    root = args.root or os.environ.get("RAPIDPIPE_VPO_ROOT")
    if not root:
        raise CommandExit(int(ExitCode.USAGE), "no store: give --root or set RAPIDPIPE_VPO_ROOT")
    return Store(root)


def _backlog(did: dict) -> str:
    """The last pass's backlog figure: the count and the oldest's age, ``n/a`` for a duty that keeps none."""
    if "backlog" not in did:
        return "n/a" if did else "-"
    return f"{did['backlog']}" + (f" ({did['oldest_hours']}h)" if did.get("oldest_hours") is not None else "")


def _fresh(worked: str | None, now: str) -> str:
    """Freshness: hours since the last pass that worked."""
    if not worked:
        return "-"
    return f"{(datetime.datetime.strptime(now, STAMP) - datetime.datetime.strptime(worked, STAMP)).total_seconds() / 3600:.1f}h"


def _named(name: str) -> list[str]:
    return [name] if name in DUTIES else [d.name for d in DUTIES.values() if d.group == name]


def duties(args: argparse.Namespace) -> int:
    """The duty verbs: status, show, pause, resume, and one pass of ``run DUTY``."""
    store = _store(args)
    if args.verb == "due":
        groups = [g for g in (args.groups if args.groups is not None else os.environ.get("RAPIDPIPE_VPO_GROUPS", "")).split(",") if g]
        unknown = sorted(set(groups) - set(GROUPS))
        if unknown:
            raise CommandExit(int(ExitCode.USAGE), f"no such group: {' '.join(unknown)} (the groups are {', '.join(GROUPS)})")
        print(json.dumps(due(store, groups), sort_keys=True), flush=True)
        return int(ExitCode.SUCCESS)
    if args.verb == "status":
        now = _now()
        print(f"{'duty':<13} {'group':<7} {'state':<8} {'last pass':<20} {'next due':<20} {'backlog':<12} {'fresh':<7} did")
        for duty in DUTIES.values():
            recorded = state(store, duty.name)
            last = recorded["last"] or {}
            condition = health(store, duty, now)[0]
            did = last.get("did") or {}
            print(f"{duty.name:<13} {duty.group:<7} {condition:<8} {last.get('at', '-'):<20} "
                  f"{'-' if recorded['pause'] else next_due(store, duty, now):<20} {_backlog(did):<12} "
                  f"{_fresh(recorded.get('worked'), now):<7} "
                  + (" ".join(f"{k}={v}" for k, v in did.items() if k not in ('backlog', 'oldest_hours')) or last.get("error", "")))
            if recorded["pause"]:
                print(f"{'':<13} paused by {recorded['pause']['who']} at {recorded['pause']['at']}: {recorded['pause']['why']}")
        return int(ExitCode.SUCCESS)
    if args.verb == "show":
        duty = DUTIES[args.duty]
        print(json.dumps({"duty": duty.name, "group": duty.group, "keeps": duty.keeps, "backlog": duty.backlog,
                          "every": duty.every, "at": duty.at, "next_due": next_due(store, duty),
                          "store": store.root, **state(store, duty.name)}, indent=1))
        return int(ExitCode.SUCCESS)
    if args.verb in ("pause", "resume"):
        for name in _named(args.duty):
            pause(store, name, getpass.getuser(), args.why) if args.verb == "pause" else resume(store, name)
            print(f"{name}: {'paused' if args.verb == 'pause' else 'resumed'}")
        return int(ExitCode.SUCCESS)
    line = run_pass(store, DUTIES[args.duty], dry=args.dry)
    print(json.dumps(line, sort_keys=True), flush=True)
    return int(ExitCode.FAILURE if line["state"] == "failed" else ExitCode.SUCCESS)


def on_products(args: argparse.Namespace) -> int:
    """``vpo candidate`` and ``vpo retry``: one line of JSON, what was done (or would be, with ``--dry``)."""
    from rapidpipe.vpo import products
    try:
        made = (products.retry(_store(args), args.run, args.jobs, args.dry) if args.verb == "retry" else
                products.candidate(_store(args), args.label, args.why, getpass.getuser(), args.dry))
    except ValueError as refused:
        raise CommandExit(int(ExitCode.INPUT_REJECTED), str(refused)) from refused
    print(json.dumps(made, sort_keys=True), flush=True)
    return int(ExitCode.SUCCESS)


def command(args: argparse.Namespace) -> int:
    verb = getattr(args, "verb", None)
    if verb in ("candidate", "retry"):
        return on_products(args)
    if verb in ("status", "show", "pause", "resume", "due") or (verb == "run" and args.duty):
        return duties(args)
    if verb != "run":
        args.group_parser.print_help()
        return int(ExitCode.USAGE)
    if not args.hold:
        raise CommandExit(int(ExitCode.NOT_IMPLEMENTED),
                          "admission is not built: 'vpo run' runs only with --hold, which admits and "
                          "submits nothing")
    return run_held(args)


def run_held(args: argparse.Namespace, stop: threading.Event | None = None) -> int:
    """Held passes until SIGTERM or SIGINT (or ``stop``, a test's), or one with ``--once``."""
    stop = stop or threading.Event()
    if threading.current_thread() is threading.main_thread():
        for number in (signal.SIGTERM, signal.SIGINT):
            signal.signal(number, lambda *_: stop.set())
    count, reached = 0, time.monotonic()
    while True:
        started, count = time.monotonic(), count + 1
        summary: dict[str, Any] = {"pass": count, "held": "--hold", "admitted": 0, "submitted": 0}
        try:
            with connect(application_name="rapidpipe-vpo") as conn, conn.cursor() as cur:
                cur.execute("SELECT 1")
            reached = time.monotonic()
        except (ConnectionUnavailable, psycopg2.OperationalError) as exc:
            if time.monotonic() - reached > args.patience:
                raise
            summary["unreachable"] = (str(exc).strip() or type(exc).__name__).splitlines()[0]
        summary["seconds"] = round(time.monotonic() - started, 1)
        summary["at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        print(json.dumps(summary, sort_keys=True), flush=True)
        if args.once or stop.wait(max(0.0, args.interval - (time.monotonic() - started))):
            return int(ExitCode.SUCCESS)
