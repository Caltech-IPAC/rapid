"""The operations verbs of ``rapidpipe``: arrivals, the VPO, status, the lists, logs and the report.

A first draft of the command surface (2026-12-05): every verb here is
declared with its arguments and its whole help text, parses, and exits 69
(``ExitCode.NOT_IMPLEMENTED``) saying it is not built, but ``vpo run --hold``,
the resident command with admission off (:func:`vpo_run`). The help text is the
specification the behaviour is then written to; ``rapidpipe <verb> --help``
is complete enough to need no other page.

The verbs, and the three rules they follow:

- ``arrival scan --run N [--dry-run]`` lists the run's source root and writes
  an ``arrivals`` row for every object version the table lacks: what a timer
  runs;
- ``arrival list`` and ``arrival show STEM`` read the table;
- ``vpo run --run N`` is the resident planner, one process for the live run:
  each pass admits the oldest unclaimed first versions and carries every
  ready job one stage forward, and it never exits on a drained pass;
- ``status [AREA]`` answers "how is RAPID doing?" from the newest snapshot,
  and ``status --collect`` writes one: what a second timer runs;
- ``run list`` and ``job list --run N`` are the lists ``run show`` and
  ``job show`` lacked;
- ``logs KIND [ID]`` names, or prints, the log of a job, the VPO or a
  scheduled job;
- ``report [--day D]`` is a UTC day's account, a query and never a stored
  thing.

1. The database is RAPID's record of what it has learned and what it has
   done; a wake-up (a timer, a notice, a finished job) is only a reason to
   read it again, so a duplicate, a restart and a long outage end the same
   way.
2. Deciding what science to run is the VPO's; anything on a clock is a
   scheduled job of the deployment. ``arrival scan`` and ``status --collect``
   find and record facts and never decide which jobs run; ``vpo run`` keeps
   no schedule.
3. One surface: a run, a job, an arrival and a scheduled job each have one
   identifier, the same here, in the database and in the log's name; every
   reading verb prints JSON on stdout, and what it prints names the verb
   that goes one level down.

``rapidpipe loop`` is unchanged: it is an operator's finite instruction (a
selection, listed from the source root, exit when drained) and stays the
driver of campaigns and tests. ``vpo run`` shares its planning code, not its
command.
"""

from __future__ import annotations

import argparse
import datetime
import json
import signal
import threading
import time
from typing import Any

import psycopg2

from rapidpipe import foundation
from rapidpipe.db.connection import ConnectionUnavailable, connect, maintenance_lock_holder
from rapidpipe.exitcodes import CommandExit, ExitCode
from rapidpipe.foundation.bookkeeping import stopped_message

#: The top-level commands this module declares; ``rapidpipe.cli.main`` routes them here.
COMMANDS = ("arrival", "vpo", "status", "logs", "report")
#: The verbs this module adds to nouns ``rapidpipe.cli.main`` declares.
ADDED_VERBS = (("run", "list"), ("job", "list"))

#: An arrival's states, each derived from its row and never stored.
ARRIVAL_STATES = ("unclaimed", "claimed", "later-version", "all")
#: A job's states, as ``jobs.state`` holds them.
JOB_STATES = ("launched", "running", "published", "failed")
#: The areas of a status snapshot, in the order it prints them.
STATUS_AREAS = ("arrival", "latency", "processing", "alerts", "references", "runs", "schedule",
                "scheduled-jobs", "platform")
#: What ``logs`` resolves.
LOG_KINDS = ("job", "vpo", "scheduled-job")

_SINCE_HELP = ("Only arrivals first seen at or after this UTC time, YYYY-MM-DDTHH:MM[:SS] or a date "
               "(its 00:00).")
_UNTIL_HELP = "Only arrivals first seen before this UTC time, in --since's forms."


def _utc(text: str) -> datetime.datetime:
    """A UTC time or date argument as an aware ``datetime``."""
    try:
        when = datetime.datetime.fromisoformat(text.removesuffix("Z"))
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"not a UTC time or date: {exc}") from exc
    if when.tzinfo is not None and when.utcoffset():
        raise argparse.ArgumentTypeError("give the time in UTC, with no offset")
    return when.replace(tzinfo=datetime.timezone.utc)


def _day(text: str) -> datetime.date:
    try:
        return datetime.date.fromisoformat(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"not a UTC date, YYYY-MM-DD: {exc}") from exc


def add_parsers(subparsers: Any, run_subparsers: Any, job_subparsers: Any) -> None:
    """Declare the operations verbs on ``rapidpipe``'s parser.

    Parameters
    ----------
    subparsers
        The top-level subparsers: ``arrival``, ``vpo``, ``status``, ``logs`` and ``report`` join them.
    run_subparsers, job_subparsers
        The ``run`` and ``job`` nouns' subparsers: each gains ``list``.
    """
    _add_arrival(subparsers)
    _add_vpo(subparsers)
    _add_status(subparsers)
    _add_lists(run_subparsers, job_subparsers)
    _add_logs(subparsers)
    _add_report(subparsers)


def _add_arrival(subparsers: Any) -> None:
    arrival = subparsers.add_parser(
        "arrival", help="Record the files the source holds, and read that record.",
        description="An arrival is one version of one L2 file that RAPID has learned of: a row of the "
                    "arrivals table, written once and never changed but to name the intake job that "
                    "claimed it. 'scan' writes the rows; 'list' and 'show' read them; 'vpo run' admits "
                    "from them.")
    arrival.set_defaults(group_parser=arrival)
    verbs = arrival.add_subparsers(dest="verb")

    scan = verbs.add_parser(
        "scan", help="List the run's source root and record every file version not yet recorded.",
        description="List the run's [intake] source_root, every version of every file of the run's "
                    "reader, and write one arrivals row, under the run's dataset, for each version the "
                    "table lacks: its bucket, key, version id, ETag, size and the time the source wrote "
                    "it, first seen now. A version already recorded is left as it is, so a repeat "
                    "writes nothing and two scans at once write each row once. A source that keeps no "
                    "versions is recorded with a null version, one row per key and ETag. A new version "
                    "whose ETag is the recorded one's is recorded and counted under 'identical', a "
                    "rewrite of the same bytes. Nothing is admitted, submitted or deleted: deciding "
                    "what runs is 'vpo run's. Prints the counts as JSON (listed, recorded, identical, "
                    "later_versions, seconds); exit 0 when the whole root was listed, 75 when the "
                    "listing or the database failed part way (rows already written stand, and the "
                    "next scan completes them). It is what the deployment's timer runs, and it stays "
                    "when notices from the source's own topic also write arrivals: it is then how a "
                    "notice that was never sent is caught.")
    scan.add_argument("--run", required=True, type=int,
                      help="The run whose [intake] source_root, reader and dataset the scan uses.")
    scan.add_argument("--dry-run", action="store_true",
                      help="Print what would be recorded, each version named, and write nothing.")

    listing = verbs.add_parser(
        "list", help="Print arrivals as JSON, oldest first seen first.",
        description="Print the dataset's arrivals as JSON, ordered as admission takes them: by first "
                    "seen, then by stem. Each has its id, stem, bucket, key, version, etag, size, "
                    "source_written, first_seen, seen_by (scan or notice), state and, when claimed, "
                    "job, the intake job 'job show' accepts. A state is derived, never stored: "
                    "'unclaimed', a first version no intake job has taken; 'claimed', one a job has; "
                    "'later-version', a version of a file already recorded, which the VPO leaves to a "
                    "campaign.")
    listing.add_argument("--dataset", default="flight", help="The dataset (default flight).")
    listing.add_argument("--state", choices=ARRIVAL_STATES, default="unclaimed",
                         help=f"One of {', '.join(ARRIVAL_STATES)} (default unclaimed: what waits).")
    listing.add_argument("--since", type=_utc, metavar="UTC", help=_SINCE_HELP)
    listing.add_argument("--until", type=_utc, metavar="UTC", help=_UNTIL_HELP)
    listing.add_argument("--limit", type=int, default=100,
                         help="At most this many (default 100); the output's 'total' counts them all.")

    show = verbs.add_parser(
        "show", help="Print every recorded version of one file as JSON.",
        description="Print every arrivals row of one file, in first-seen order, as 'arrival list' prints "
                    "one, with the claiming intake job's state and the official l2files row it wrote, "
                    "if any. Exit 64 when the dataset has no arrival of that stem.")
    show.add_argument("stem", help="The file's stem, its name without _cal.asdf.")
    show.add_argument("--dataset", default="flight", help="The dataset (default flight).")


def _add_vpo(subparsers: Any) -> None:
    vpo = subparsers.add_parser(
        "vpo", help="The resident planner of the live run.",
        description="The VPO admits arrivals and carries the live run forward with no person in the "
                    "path. One verb, 'run': the deployment's service starts and stops it, and this "
                    "command holds no start, stop or status of its own ('rapidpipe status platform' "
                    "says whether the service is up).")
    vpo.set_defaults(group_parser=vpo)
    verbs = vpo.add_subparsers(dest="verb")

    run = verbs.add_parser(
        "run", help="Admit the oldest arrivals and carry every ready job forward, pass after pass.",
        description="Run planning passes for the run until told to stop. Each pass: (1) when "
                    "RAPIDPIPE_ARRIVAL_QUEUE names a queue, write its waiting notices to the arrivals "
                    "table as 'arrival scan' writes a version, and only then delete them from the "
                    "queue; (2) admit the oldest unclaimed first versions of the run's dataset, by "
                    "first seen then stem, up to --max-intake, each claimed by the intake job recorded "
                    "for it in one transaction, so a file has at most one intake under the run and a "
                    "kill between the two leaves nothing half done; (3) submit every ready reference, "
                    "difference and packet job one stage forward on Batch, as a 'rapidpipe loop' pass "
                    "does, under the same [batch] limits, never waiting on a job; (4) print one "
                    "summary line of JSON. Intake reads its file at the version its arrival names. A "
                    "later version of a file already recorded is never admitted here. A pass that "
                    "admitted or submitted anything is followed at once by another; one that found "
                    "nothing waits --interval seconds, or until a notice arrives. A drained pass is "
                    "not an exit: the command runs until SIGTERM or SIGINT, on which it finishes the "
                    "pass in hand, submits nothing more and exits 0. A failed job holds only the work "
                    "that depends on it and is named in every summary's 'failed' until a person "
                    "reruns it; the VPO carries on and does not exit for it. While the deployment's "
                    "maintenance lock is held (the parameter under RAPID_MAINTENANCE_SSM_ROOT), or "
                    "under --hold, a pass writes notices to the table, admits and submits nothing and "
                    "says why in its summary's 'held'; the first pass after a hold starts from the "
                    "oldest arrival. A lock that cannot be read holds too. The run must be its survey "
                    "and dataset's live run. One process per run: the deployment's service is the one "
                    "thing that starts it. Exit 64 when the run does not exist or is not live, 1 when "
                    "it is stopped, 75 when the database stays unreachable past --patience, so the "
                    "service restarts it. Built so far: the held pass. Without --hold, and with the "
                    "lock free, the command exits 69 before its first pass, since admission is not "
                    "built.")
    run.add_argument("--run", required=True, type=int, help="The live run to carry forward.")
    mode = run.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true",
                      help="Run one pass and exit: 0, or 1 when a job of the run has failed or was "
                           "refused its binding. A replay of recorded arrivals in a test is this, "
                           "repeated.")
    mode.add_argument("--dry-run", action="store_true",
                      help="Print one pass's plan (the arrivals it would admit, in order, and its "
                           "submissions) as JSON and exit 0; nothing is recorded, claimed, submitted or "
                           "taken from the queue.")
    run.add_argument("--hold", action="store_true",
                     help="Admit and submit nothing, as under the maintenance lock, until the command "
                          "is started again without it: the service running, reporting and reaching "
                          "the database, with intake off. Needs no --job-definition.")
    run.add_argument("--job-definition",
                     help="The Batch job definition the run's revision is registered as: name, "
                          "name:revision or ARN (required without --dry-run or --hold).")
    run.add_argument("--job-queue",
                     help="The prompt Batch job queue (default RAPIDPIPE_BATCH_JOB_QUEUE).")
    run.add_argument("--max-intake", type=int, default=100,
                     help="At most this many arrivals admitted per pass (default 100); the rest wait "
                          "for the next pass, oldest first.")
    run.add_argument("--interval", type=float, default=60.0,
                     help="Seconds an idle pass waits before the next (default 60).")
    run.add_argument("--patience", type=float, default=900.0,
                     help="Seconds of the database or Batch unreachable before exit 75 (default 900); "
                          "until then each pass is tried again after --interval.")


def _add_status(subparsers: Any) -> None:
    status = subparsers.add_parser(
        "status", help="How is RAPID doing? The newest snapshot, by area.",
        description="Print the newest status snapshot as JSON: its time 'taken', its 'age_seconds', an "
                    "overall 'state', and one entry per area with a state (ok, warn or fail), 'why' in "
                    "one line, 'since', and 'next', the command that shows the cause. The areas: "
                    "arrival (arrivals waiting, the oldest's age); latency (for each image alerted in "
                    "the last day, source write to alert, and the oldest image admitted and not yet "
                    "alerted; images the quality gate holds counted apart); processing (jobs in flight "
                    "by stage, failures waiting for a person); alerts (packet sets sent, held, "
                    "unsent); references (built, waiting, fields with none); runs (each unstopped "
                    "run's progress); schedule (loaded through what date, or unknown); scheduled-jobs "
                    "(each one's newest run, and any missed); platform (alarms in alarm, the "
                    "maintenance lock, the VPO's service). With AREA, print that area whole, down to "
                    "the identifiers 'run show', 'job show', 'arrival show' and 'logs' accept. A "
                    "snapshot older than three of its intervals reads 'stale', and a database that "
                    "cannot be reached 'unavailable': neither is ever 'ok'. Exit 0 when the overall "
                    "state is ok, 1 on warn, fail or stale, 75 when unavailable. Reading changes "
                    "nothing.")
    status.set_defaults(group_parser=status, verb=None)
    status.add_argument("area", nargs="?", choices=STATUS_AREAS, metavar="AREA",
                        help=f"One area, whole: one of {', '.join(STATUS_AREAS)}.")
    status.add_argument("--at", type=_utc, metavar="UTC",
                        help="The snapshot in force at this UTC time, instead of the newest.")
    collecting = status.add_argument_group(
        "collecting",
        "What the deployment's timer runs. It is separate from the VPO so that status reports while "
        "the VPO is down, and its own missed run is the deployment's to alarm on, from outside the "
        "snapshot.")
    collecting.add_argument("--collect", action="store_true",
                            help="Take one snapshot and store it, instead of reading one: query the "
                                 "database for every area, read the platform's facts (the alarms in "
                                 "alarm, the maintenance lock, the newest run of each scheduled job and "
                                 "the VPO's service) from the sources the RAPIDPIPE_STATUS_* environment "
                                 "names, and store the snapshot stamped with the time it was taken. An "
                                 "area whose source cannot be read is stored as 'unavailable' with the "
                                 "error, and the rest stand. Prints the snapshot; exit 0 when it was "
                                 "stored, whatever it says. Not with AREA or --at.")
    collecting.add_argument("--interval", type=float, default=300.0,
                            help="With --collect, the seconds between collections, recorded in the "
                                 "snapshot so a reader knows when it is stale (default 300).")


def _add_lists(run_subparsers: Any, job_subparsers: Any) -> None:
    run_list = run_subparsers.add_parser(
        "list", help="Print the runs as JSON, newest first.",
        description="Print runs as JSON, newest first: each with its id, who, created, why, survey, "
                    "dataset, revision, live (whether it holds its survey and dataset's live "
                    "binding), stopped, and its jobs counted by state. 'run show ID' prints one "
                    "whole.")
    run_list.add_argument("--dataset", help="Only this dataset's runs.")
    run_list.add_argument("--live", action="store_true", help="Only runs holding a live binding.")
    run_list.add_argument("--limit", type=int, default=20, help="At most this many (default 20).")

    job_list = job_subparsers.add_parser(
        "list", help="Print a run's jobs as JSON.",
        description="Print a run's jobs as JSON, newest first: each with its id, stage, state, scope, "
                    "launched, ended, exit_code, refusal and batch_job_id. 'job show ID' prints one "
                    "whole, and 'logs job ID' its log.")
    job_list.add_argument("--run", required=True, type=int)
    job_list.add_argument("--stage", help="Only this stage's jobs.")
    job_list.add_argument("--state", choices=JOB_STATES, help=f"One of {', '.join(JOB_STATES)}.")
    job_list.add_argument("--limit", type=int, default=100,
                          help="At most this many (default 100); the output's 'total' counts them all.")


def _add_logs(subparsers: Any) -> None:
    logs = subparsers.add_parser(
        "logs", help="Name, or print, the log of a job, the VPO or a scheduled job.",
        description="Resolve one thing to its log and print where it is, as JSON: the log group, the "
                    "stream and the time window. With --print, print the log's lines instead, oldest "
                    "first. 'logs job ID' is the job's latest Batch attempt (--attempt for an earlier "
                    "one); 'logs vpo' the resident planner's; 'logs scheduled-job NAME' the newest run "
                    "of that job (arrival-scan, status-collect, or any the deployment schedules). Exit "
                    "64 when the thing does not exist, 1 when it exists and has no log (a job that "
                    "never started, a log past its retention).")
    logs.set_defaults(group_parser=logs, verb=None)
    logs.add_argument("kind", choices=LOG_KINDS, metavar="KIND", help=f"One of {', '.join(LOG_KINDS)}.")
    logs.add_argument("id", nargs="?", metavar="ID",
                      help="The job's id, or the scheduled job's name; none for vpo.")
    logs.add_argument("--attempt", type=int, help="A job's attempt by number (default: its latest).")
    logs.add_argument("--print", action="store_true", dest="print_lines",
                      help="Print the log's lines on stdout instead of where it is.")
    logs.add_argument("--since", type=_utc, metavar="UTC",
                      help="With --print, only lines at or after this UTC time.")
    logs.add_argument("--tail", type=int, metavar="N", help="With --print, only the last N lines.")


def _add_report(subparsers: Any) -> None:
    report = subparsers.add_parser(
        "report", help="One UTC day's account, as JSON.",
        description="Print one UTC day's account as JSON. The day's cohort is the files first seen in "
                    "it, wherever they have got to since: arrivals, admitted, intake published, "
                    "differenced, packet sets sent, held by the quality gate, failed and still in "
                    "flight, with the latency from source write to alert as a median and a "
                    "ninety-fifth percentile, and the share alerted within the hour. A file seen on "
                    "the day and finished later is counted once, under the day it was first seen. "
                    "'state' is the status snapshot in force when the report was asked. Any past day "
                    "can be asked again and gives the same cohort. Nothing is stored and nothing is "
                    "mailed: a mailed report is a rendering of this output.")
    report.set_defaults(group_parser=report, verb=None)
    report.add_argument("--day", type=_day, metavar="YYYY-MM-DD",
                        help="The UTC day (default: the last complete one).")
    report.add_argument("--dataset", default="flight", help="The dataset (default flight).")


def command(args: argparse.Namespace) -> int:
    """Run one operations verb: ``vpo run --hold`` is built, and every other is declared and exits 69."""
    verb = getattr(args, "verb", None)
    name = " ".join(filter(None, (args.command, verb)))
    if args.command in ("arrival", "vpo") and verb is None:
        args.group_parser.print_help()
        return int(ExitCode.USAGE)
    if args.command == "logs" and (args.id is None) != (args.kind == "vpo"):
        raise CommandExit(int(ExitCode.USAGE), "give an ID for a job or a scheduled-job, and none for vpo")
    if args.command == "status" and args.collect and (args.area or args.at):
        raise CommandExit(int(ExitCode.USAGE), "--collect takes a new snapshot: not with AREA or --at")
    if args.command == "status" and args.collect:
        name = "status --collect"
    if args.command == "vpo" and args.hold and not args.dry_run:
        return vpo_run(args)
    if args.command == "vpo" and not args.dry_run and not args.job_definition:
        raise CommandExit(int(ExitCode.USAGE), "--job-definition is required without --dry-run or --hold")
    raise CommandExit(int(ExitCode.NOT_IMPLEMENTED),
                      f"'{name}' is declared and not built yet: its --help is its specification")


def vpo_run(args: argparse.Namespace, stop: threading.Event | None = None) -> int:
    """``vpo run --hold``: held passes until SIGTERM or SIGINT (or ``stop``, a test's), or one with ``--once``.

    A pass reads the run (so it proves the database is reached, and sees a stop of the run), reads
    the maintenance lock, and prints one summary line of JSON: ``pass``, ``run``, ``at``,
    ``seconds``, ``held`` (``--hold`` here, with the lock's phrase beside it as ``maintenance``),
    ``admitted`` and ``submitted``, both 0 while held. A pass the database refuses is printed with
    ``unreachable`` and tried again after ``--interval``, until ``--patience`` seconds have passed
    since the last pass that reached it: exit 75 then.
    """
    stop = stop or threading.Event()
    if threading.current_thread() is threading.main_thread():
        for number in (signal.SIGTERM, signal.SIGINT):
            signal.signal(number, lambda *_: stop.set())
    count, reached = 0, time.monotonic()
    while True:
        started, count = time.monotonic(), count + 1
        summary: dict[str, Any] = {"pass": count, "run": args.run, "held": "--hold", "admitted": 0, "submitted": 0}
        try:
            with connect(application_name="rapidpipe-vpo") as conn:
                run = foundation.run_show(conn, args.run)
            if run.get("stopped") is not None:
                raise foundation.Stopped(stopped_message(args.run, run["stopped"], run["stopped_by"],
                                                         run["stopped_why"]))
            if run["live"] is None:
                raise CommandExit(int(ExitCode.USAGE),
                                  f"run {args.run} is not the live run of {run['survey']} and {run['dataset']}: "
                                  "the VPO carries the live run only ('rapidpipe run list --live')")
            reached = time.monotonic()
            summary["maintenance"] = maintenance_lock_holder()
        except (ConnectionUnavailable, psycopg2.OperationalError) as exc:
            summary["unreachable"] = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
            if time.monotonic() - reached > args.patience:
                raise
        summary["seconds"] = round(time.monotonic() - started, 1)
        summary["at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        print(json.dumps(summary, sort_keys=True), flush=True)
        if args.once or stop.wait(max(0.0, args.interval - (time.monotonic() - started))):
            return int(ExitCode.SUCCESS)
