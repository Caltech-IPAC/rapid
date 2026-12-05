"""``rapidpipe vpo run``: the resident planner, of which the held pass is built.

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
import json
import signal
import threading
import time
from typing import Any

import psycopg2

from rapidpipe.db.connection import ConnectionUnavailable, connect
from rapidpipe.exitcodes import CommandExit, ExitCode


def add_parser(subparsers: Any) -> None:
    """Declare ``vpo`` and its one verb, ``run``, on ``rapidpipe``'s parser."""
    vpo = subparsers.add_parser(
        "vpo", help="The resident planner; its held pass is built.",
        description="The VPO is the resident planner of the live run. One verb, 'run': the deployment's "
                    "service starts and stops it, and this command holds no start, stop or status of its "
                    "own.")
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
    run.add_argument("--hold", action="store_true",
                     help="Admit and submit nothing: the command resident, reporting and reaching the "
                          "database, with its work off.")
    run.add_argument("--once", action="store_true", help="Run one pass and exit 0.")
    run.add_argument("--interval", type=float, default=60.0, help="Seconds between passes (default 60).")
    run.add_argument("--patience", type=float, default=900.0,
                     help="Seconds without a pass that reached the database before exit 75 (default 900).")


def command(args: argparse.Namespace) -> int:
    if getattr(args, "verb", None) != "run":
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
