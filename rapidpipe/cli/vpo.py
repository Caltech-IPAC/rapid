"""``rapidpipe vpo``: the duties of regular operations (``rapidpipe.vpo``), and the older resident command.

``vpo due`` is the deployment's question, asked every minute: one line of JSON naming the duties of
the environment's groups (``--groups`` or ``RAPIDPIPE_VPO_GROUPS``, a comma list; none by default)
to start now, those needing attention (three intervals without a pass that worked) and those paused. ``vpo status`` lists every duty with its
condition, last pass, next due time, backlog (``n/a`` for a duty that keeps none) and freshness; ``vpo show DUTY`` says what one keeps
up to date and prints its recorded state; ``vpo run DUTY [--dry]`` makes one pass and prints its
line (``vpo run catalogue --full`` asks the archive for every row, as one pass a day does by itself); ``vpo pause DUTY --why TEXT`` and ``vpo resume DUTY`` record or lift a pause (a group's name
stands for its duties). Their store is ``--root`` or ``RAPIDPIPE_VPO_ROOT``, a directory or an
S3 prefix. What an environment keeps, marks and labels is its settings file, or the one
``RAPIDPIPE_VPO_SETTINGS`` names (``rapidpipe.vpo.settings``); ``show`` prints which. ``run`` exits 0 for a pass that is ok, paused or dry and 1 for one that failed.
A new version of the processing goes one route (``rapidpipe.vpo.products``, "The candidate"), each
step with ``--why TEXT`` and ``[--dry]``, one line of JSON, and exit 65 when refused:
``vpo candidate LABEL --store STORE [--image production|DIGEST] [--set TABLE.key=value ...]`` makes the candidate
beside the current version, a copy of it but for what is named; ``vpo approve LABEL [--rule NAME ...]
[--program N ...] [--file-set NAME ...] [--load-case]`` gives it arrivals, which the ``products`` duty
then works; ``vpo current LABEL`` makes it the current version and closes the old one; ``vpo retire
LABEL`` closes it instead.
``vpo retry RUN [--job N ...] [--dry]`` submits again the failed jobs of a run the ``products`` duty
works, by the duty's own rule (``rapidpipe.vpo.products``, "A failed job"), or the jobs named; it prints
one line of JSON, each job with its cause and earlier tries, and exits 65 when refused.
``vpo fill`` writes the store's two Parquet tables of before 2026-12-24 into the database's
``catalogue_l2`` and ``fetches``, once, for an environment that has them (``rapidpipe.vpo.fill``).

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
from rapidpipe.vpo.settings import chosen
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
    run.add_argument("--full", action="store_true",
                     help="With catalogue: ask the archive for every row, not the last days' alone, as one pass a day does by itself.")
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
        "candidate", help="Make the candidate version beside the current one: a copy of it but for the image and settings named.",
        description="Make the candidate processing version: the current label's image, calibration inputs and run "
                    "(revision, settings body and layers, copied to the live run of dataset LABEL) under LABEL, "
                    "but for --image and --set, what differs recorded with it. Another calibration input is named "
                    "by --set (calibration.area_index, calibration.psf_set.name and .prefix, calibration.gaia.version "
                    "and .prefix; an empty area_index takes the newest); one that is not there, or a copied one whose "
                    "contents changed, is refused. It is given no work: 'vpo approve' "
                    "does that. Refused while a candidate exists.")
    made.add_argument("label", help="The new label, a person's name for the version.")
    made.add_argument("--store", required=True, metavar="STORE",
                      help="Where its products go, for good: flight-kept for a version meant to become current, "
                           "flight-expiring for a trial, other-kept or other-expiring over injected or simulated inputs.")
    made.add_argument("--image", metavar="IMAGE", help="Another image: 'production', the production definition's, or a digest (sha256:...).")
    made.add_argument("--set", action="append", default=[], dest="sets", metavar="TABLE.key=value",
                      help="A setting that differs, its value as TOML writes it; repeat for more.")
    given = verbs.add_parser(
        "approve", help="Approve arrivals for the candidate, or ask for its load case.",
        description="Approve for the candidate LABEL the arrivals of any --rule, any --program and any --file-set given "
                    "(all three kinds must hold): those marked process, and with --rule first-version later deliveries "
                    "whose copy is kept, the newest of each file set. The products duty then works them at the "
                    "candidate's own run, after the current label's work. Refused for the current label, and when a "
                    "file set has another delivery approved or admitted at the candidate.")
    given.add_argument("label", help="The candidate's label.")
    given.add_argument("--rule", action="append", default=[], dest="rules", metavar="NAME", help="Arrivals marked by this rule; repeat for more.")
    given.add_argument("--program", action="append", default=[], type=int, dest="programs", metavar="N", help="Arrivals of this program; repeat for more.")
    given.add_argument("--file-set", action="append", default=[], dest="file_sets", metavar="NAME", help="This file set's arrival; repeat for more.")
    given.add_argument("--load-case", action="store_true", help="Ask for the load case at the candidate, at a run of its own.")
    moved = verbs.add_parser(
        "current", help="Make the candidate the current version and close the old one.",
        description="Move the current marker to the candidate LABEL and close the old label, in one transaction; arrivals "
                    "then go to LABEL. Refused while a job of the old label is launched or running. --dry says how many "
                    "images LABEL has not finished, which the next passes work, and the topic its alerts would go to. "
                    "For the label that is current already, --topic alone changes where its alerts go.")
    moved.add_argument("label", help="The candidate's label, or the current one with --topic.")
    moved.add_argument("--topic", metavar="TOPIC",
                       help="The Kafka topic LABEL's alerts go to, or 'none' for no topic. Default: the topic of the label "
                            "it replaces. An image already sent to a topic is not sent there again.")
    closed = verbs.add_parser(
        "retire", help="Close the candidate: it is worked no more, its products and rows kept.",
        description="Close the candidate LABEL in the record. Refused while a job of it is launched or running.")
    closed.add_argument("label", help="The candidate's label.")
    for sub in (made, given, moved, closed):
        sub.add_argument("--why", required=True, help="The reason, recorded on the label with who and when.")
        sub.add_argument("--dry", action="store_true", help="Say what would be done and change nothing.")
        sub.add_argument("--root", help="The duties' store (default RAPIDPIPE_VPO_ROOT).")
    filled = verbs.add_parser(
        "fill", help="Fill the database's catalogue_l2 and fetches once from the store's Parquet tables.",
        description="Write every L2 version of the store's tables/exposures.parquet into catalogue_l2 and every row "
                    "of its tables/fetch.parquet into fetches, in the pipeline database: once, with the supply and "
                    "plan duties paused, for an environment whose duties kept those tables before their records "
                    "moved to the database. An environment that starts empty needs none of it. One line of JSON.")
    filled.add_argument("--root", help="The duties' store (default RAPIDPIPE_VPO_ROOT).")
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
                          "store": store.root, "settings": path.stem if (path := chosen()) else None, **state(store, duty.name)}, indent=1))
        return int(ExitCode.SUCCESS)
    if args.verb in ("pause", "resume"):
        for name in _named(args.duty):
            pause(store, name, getpass.getuser(), args.why) if args.verb == "pause" else resume(store, name)
            print(f"{name}: {'paused' if args.verb == 'pause' else 'resumed'}")
        return int(ExitCode.SUCCESS)
    line = run_pass(store, DUTIES[args.duty], dry=args.dry, **({"full": True} if args.full else {}))
    print(json.dumps(line, sort_keys=True), flush=True)
    return int(ExitCode.FAILURE if line["state"] == "failed" else ExitCode.SUCCESS)


def on_products(args: argparse.Namespace) -> int:
    """The verbs on the ``products`` duty's record: one line of JSON, what was done (or would be, with ``--dry``)."""
    from rapidpipe.vpo import products
    who = getpass.getuser()
    act = {
        "candidate": lambda r, p, s: products.make_candidate(r, p, args.label, args.store, args.why, who, args.dry, args.image, args.sets),
        "approve": lambda r, p, s: products.approve_arrivals(r, p, s, args.label, args.why, who, args.dry, args.rules,
                                                             args.programs, args.file_sets, args.load_case),
        "current": lambda r, p, s: products.move_current(r, p, s, args.label, args.why, who, args.dry, args.topic),
        "retire": lambda r, p, s: products.retire_candidate(r, p, s, args.label, args.why, who, args.dry),
        "retry": lambda r, p, s: products.retry_run(r, p, s, args.run, args.jobs, args.dry)}[args.verb]
    try:
        made = products.command(_store(args), args.dry, act)
    except ValueError as refused:
        raise CommandExit(int(ExitCode.INPUT_REJECTED), str(refused)) from refused
    print(json.dumps(made, sort_keys=True), flush=True)
    return int(ExitCode.SUCCESS)


def command(args: argparse.Namespace) -> int:
    verb = getattr(args, "verb", None)
    if verb == "fill":
        from rapidpipe.vpo import fill
        with connect(application_name="rapidpipe-vpo-fill") as conn:
            print(json.dumps(fill.fill(_store(args), conn), sort_keys=True), flush=True)
        return int(ExitCode.SUCCESS)
    if verb in ("candidate", "approve", "current", "retire", "retry"):
        return on_products(args)
    if verb == "run" and args.full and args.duty != "catalogue":
        raise CommandExit(int(ExitCode.USAGE), "--full is the catalogue duty's: rapidpipe vpo run catalogue --full")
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
