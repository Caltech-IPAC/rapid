"""``rapidpipe vpo``: the duties of regular operations (``rapidpipe.vpo``).

``vpo due`` is the deployment's question, asked every minute: one line of JSON naming the duties of
the environment's groups (``--groups`` or ``RAPIDPIPE_VPO_GROUPS``, a comma list; none by default)
to start now, those needing attention (three intervals, or the time the duty's row gives, without a pass that worked) and those paused. ``vpo status`` lists every duty with its
condition, last pass, next due time, backlog (``n/a`` for a duty that keeps none), what it is failing on (how many things and the commonest reason) and freshness; ``vpo show DUTY`` says what one keeps
up to date and prints its recorded state; ``vpo run DUTY [--dry]`` makes one pass and prints its
line (``vpo run catalogue --full`` asks the archive for every row, as one pass a day does by itself); ``vpo pause DUTY --why TEXT`` and ``vpo resume DUTY`` record or lift a pause (a group's name
stands for its duties). Their store is ``--root`` or ``RAPIDPIPE_VPO_ROOT``, a directory or an
S3 prefix. What an environment keeps, marks and labels is its settings file, or the one
``RAPIDPIPE_VPO_SETTINGS`` names (``rapidpipe.vpo.settings``); ``show`` prints which. ``run`` exits 0 for a pass that is ok, paused or dry and 1 for one that failed.
A new version of the processing goes one route (``rapidpipe.vpo.products``, "The candidate"), each
step with ``--why TEXT`` and ``[--dry]``, one line of JSON, and exit 65 when refused:
``vpo candidate LABEL --store STORE [--image production|DIGEST] [--set TABLE.key=value ...] [--injected VERSION|none]`` makes the candidate
beside the current version, a copy of it but for what is named; ``vpo approve LABEL [--rule NAME ...]
[--program N ...] [--file-set NAME ...]`` gives it arrivals, which the ``products`` duty
then works; ``vpo current LABEL`` makes it the current version and closes the old one; ``vpo retire
LABEL`` closes it instead.
``vpo score LABEL [--json]`` prints what the scores of a label with an injected side say (``rapidpipe.vpo.injected_score``), and
``vpo current LABEL`` prints the same after its line of JSON, for LABEL and for the label it replaces, each where it has such a side.
``vpo image LABEL --image production|DIGEST``, of the same form, replaces the image of the current label or the
candidate in place, on the operator's declaration, its ``--why``, that the new image performs the same calculation.
``vpo retry RUN [--job N ...] [--dry]`` submits again the failed jobs of a run the ``products`` duty
works, by the duty's own rule (``rapidpipe.vpo.products``, "A failed job"), or the jobs named; it prints
one line of JSON, each job with its cause and earlier tries, and exits 65 when refused.
Which delivered L2 the environment fetches and processes is its scope record (``rapidpipe.vpo.scope``):
``vpo scope add NAME --mark process|hold [conditions] --why TEXT [--before ENTRY] [--dry]`` adds a named
entry and says what it would govern and fetch, ``vpo scope end NAME --why TEXT [--dry]`` ends one, each
one line of JSON and exit 65 when refused, and ``vpo scope show [--all]`` prints the entries in force,
in the order the marks are decided, each with the arrivals it governs now, or every entry ever added. A change takes effect at each duty's next pass.
The fetch and arrivals duties work from the record once it has had an entry and from the settings file until then; their lines, and so
``vpo status``, say which (``scope=record`` or ``scope=file``). ``vpo scope seed --why TEXT [--dry] [--root ROOT]`` writes the settings
file into the record, once, and says every difference between the two readers on what the environment holds; it is refused where they differ.
"""

from __future__ import annotations

import argparse
import datetime
import getpass
import json
import os
from typing import Any

from rapidpipe.exitcodes import CommandExit, ExitCode
from rapidpipe.vpo import DUTIES, GROUPS, STAMP, _now, due, health, next_due, pause, resume, run_pass, state
from rapidpipe.vpo.failing import cut
from rapidpipe.vpo.settings import chosen
from rapidpipe.vpo.store import Store


def add_parser(subparsers: Any) -> None:
    """Declare ``vpo`` and its verbs on ``rapidpipe``'s parser."""
    vpo = subparsers.add_parser(
        "vpo", help="Regular operations: the duties.",
        description="The VPO is RAPID's regular operations: a group of small duties, each of which keeps "
                    "one thing up to date. 'status' lists them, 'show' describes one, 'run DUTY' makes one "
                    "pass, and 'pause' and 'resume' stop and restart one without touching the others.")
    vpo.set_defaults(group_parser=vpo)
    verbs = vpo.add_subparsers(dest="verb")
    run = verbs.add_parser(
        "run", help="Make one pass of a duty and print its line.", description="Make one pass of a duty and print its line.")
    run.add_argument("duty", choices=sorted(DUTIES), help="The duty.")
    run.add_argument("--dry", action="store_true", help="Say what the pass would do and change nothing.")
    run.add_argument("--full", action="store_true",
                     help="With catalogue: ask the archive for every row, not the last days' alone, as one pass a day does by itself.")
    run.add_argument("--root", help="The duties' store (default RAPIDPIPE_VPO_ROOT).")
    for verb, text in (("status", "List every duty: group, state, last pass, next due time, backlog, what it is failing on, freshness and what its last pass did."),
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
                    "but for --image, --set and --injected, what differs recorded with it. Another calibration input is named "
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
    made.add_argument("--injected", metavar="VERSION",
                      help="The version of the synthetic catalogue its arrivals get injected copies of (the injected-copies "
                           "duty), or 'none'. The label is made with an injected side for them: a second run, on a dataset "
                           "marked with the version, its products in the 'other' store that goes with --store, which must then "
                           "be a 'flight' one. Default: the current label's. One the package does not draw is refused.")
    given = verbs.add_parser(
        "approve", help="Approve arrivals for the candidate.",
        description="Approve for the candidate LABEL the arrivals of any --rule, any --program and any --file-set given "
                    "(all three kinds must hold): those marked process, and with --rule first-version later deliveries "
                    "whose copy is kept, the newest of each file set. The products duty then works them at the "
                    "candidate's own run, after the current label's work. Refused for the current label, and when a "
                    "file set has another delivery approved or admitted at the candidate.")
    given.add_argument("label", help="The candidate's label.")
    given.add_argument("--rule", action="append", default=[], dest="rules", metavar="NAME", help="Arrivals marked by this rule; repeat for more.")
    given.add_argument("--program", action="append", default=[], type=int, dest="programs", metavar="N", help="Arrivals of this program; repeat for more.")
    given.add_argument("--file-set", action="append", default=[], dest="file_sets", metavar="NAME", help="This file set's arrival; repeat for more.")
    moved = verbs.add_parser(
        "current", help="Make the candidate the current version and close the old one.",
        description="Move the current marker to the candidate LABEL and close the old label, in one transaction; arrivals "
                    "then go to LABEL. Refused while a job of the old label is launched or running. --dry says how many "
                    "images LABEL has not finished, which the next passes work, the topic its alerts would go to and "
                    "whether that topic would be made. After its line it prints the score of LABEL and of the old label, as 'vpo score' does, each where it has an injected side; nothing is decided by it. For the label that is current already, --topic alone changes "
                    "where its alerts go.")
    moved.add_argument("label", help="The candidate's label, or the current one with --topic.")
    moved.add_argument("--topic", metavar="TOPIC",
                       help="The Kafka topic LABEL's alerts go to, or 'none' for no topic. Default: a topic of the label's "
                            "own, <environment>.internal.LABEL (the duty's [topic] settings). The topic is made where the "
                            "cluster lacks it. An image already sent to a topic is not sent there again.")
    closed = verbs.add_parser(
        "retire", help="Close the candidate: it is worked no more, its products and rows kept.",
        description="Close the candidate LABEL in the record. Refused while a job of it is launched or running.")
    closed.add_argument("label", help="The candidate's label.")
    replaced = verbs.add_parser(
        "image", help="Replace a label's image by one declared to perform the same calculation.",
        description="Replace the image of LABEL, the current label or the candidate: jobs submitted afterwards run on the "
                    "new image, and the label's run, store, topic, settings and calibration inputs, and all it has made, "
                    "stay. --why is the operator's declaration that the new image performs the same calculation, and says "
                    "what that rests on; nothing checks it, and a change that cannot be declared so is a new candidate. "
                    "Refused when the image is not known to read the kept copies the label notes, or its second root.")
    replaced.add_argument("label", help="The current label or the candidate's.")
    replaced.add_argument("--image", required=True, metavar="IMAGE",
                          help="The new image: 'production', the production definition's, or a digest (sha256:...).")
    for sub in (made, given, moved, closed, replaced):
        sub.add_argument("--why", required=True, help="The declaration, recorded on the label with who, when and the image replaced."
                         if sub is replaced else "The reason, recorded on the label with who and when.")
        sub.add_argument("--dry", action="store_true", help="Say what would be done and change nothing.")
        sub.add_argument("--root", help="The duties' store (default RAPIDPIPE_VPO_ROOT).")
    score = verbs.add_parser(
        "score", help="Print the score of a label that has an injected side.",
        description="Print what the scores the injected-score duty keeps say of LABEL, over the pairs of images scored on both "
                    "sides: the synthetic sources recovered by kind, by placement and by half magnitude of expected change, with "
                    "no cut and at the real-bogus cuts that leave the delivered side 100 and 10 alerts an image over the same "
                    "images; the brightness at which half are recovered; measured over expected flux; the steady sources that "
                    "alerted; the delivered side's alerts an image; and the pairs not searched, unpaired or unscored. It reads the database alone.")
    score.add_argument("label", help="The label.")
    score.add_argument("--json", action="store_true", help="Print the same figures as one line of JSON.")
    again = verbs.add_parser(
        "retry", help="Submit again the failed jobs of a run that failed for a passing cause, or those named.",
        description="Submit again the failed jobs of RUN, one the products duty works, that failed for a passing "
                    "cause (a broken read from S3, a container that died without recording why) and have had no "
                    "other try: what the duty's next pass would do. --job names jobs instead, whatever their cause "
                    "and tries. Either way a job is left alone when no admitted, unfinished image waits on it, "
                    "its run is stopped, Batch has not ended it, or the ceiling on outstanding jobs is reached.")
    again.add_argument("run", type=int, metavar="RUN", help="The run's id: of either side of a label that has an injected one.")
    again.add_argument("--job", type=int, action="append", dest="jobs", metavar="N", help="A job by id; repeat for more.")
    again.add_argument("--dry", action="store_true", help="Name each job it would submit, its cause and its tries, and change nothing.")
    again.add_argument("--root", help="The duties' store (default RAPIDPIPE_VPO_ROOT).")
    scope = verbs.add_parser(
        "scope", help="Which delivered L2 this environment fetches and processes: add an entry, end one, show those in force.",
        description="The scope record: named entries, each one set of conditions and a mark. The fetch duty keeps every "
                    "version the conditions of an entry marking process match; the arrivals duty marks by the first "
                    "entry, in order, whose conditions match. An entry is never edited: it is ended and another added. "
                    "A change takes effect at each duty's next pass.")
    scope.set_defaults(scope_parser=scope)
    acts = scope.add_subparsers(dest="act")
    add = acts.add_parser(
        "add", help="Add an entry, and say what it would govern and fetch.",
        description="Add the entry NAME: the arrivals its conditions match are marked --mark under its name, and for "
                    "process the fetch duty keeps the versions they match. An entry marks process only a file set's "
                    "first version with a kept copy. It says the arrivals already delivered that it would govern, by "
                    "their present mark, the versions to fetch and their size where known, and whether it has no end. "
                    "Where arrivals are already delivered, the runbook's procedure pauses the products duty first.")
    add.add_argument("name", help="The entry's name, which its marks carry.")
    add.add_argument("--mark", required=True, choices=("process", "hold"), help="What it marks the arrivals it governs.")
    add.add_argument("--program", action="append", type=int, dest="program", metavar="N", help="Of this program; repeat for more.")
    add.add_argument("--filter", action="append", dest="filter", metavar="NAME", help="In this filter, as F158; repeat for more.")
    add.add_argument("--detector", action="append", type=int, dest="detector", metavar="N", help="On this detector, 1 to 18; repeat for more.")
    add.add_argument("--exposure-type", action="append", dest="exposure_type", metavar="TYPE", help="Of this exposure type, as WFI_IMAGE; repeat for more.")
    add.add_argument("--exposure-start-after", metavar="TIME", help="Exposures that start after TIME (UTC, as 2026-11-28T18:55:00).")
    add.add_argument("--exposure-start-before", metavar="TIME", help="Exposures that start before TIME (UTC).")
    add.add_argument("--exposure-start-at-or-before", metavar="TIME", help="Exposures that start at or before TIME (UTC).")
    add.add_argument("--before", metavar="ENTRY", help="Read it just ahead of this entry in the order the marks are "
                                                       "decided; default: last. A hold over part of a process entry goes before it.")
    end = acts.add_parser(
        "end", help="End an entry: it stays in the record as it was.",
        description="End the entry NAME. Its kept copies stay; its arrivals are marked again by what is then in force.")
    end.add_argument("name", help="The entry's name.")
    for sub in (add, end):
        sub.add_argument("--why", required=True, help="The reason, recorded on the entry with who and when.")
        sub.add_argument("--dry", action="store_true", help="Say what would be done and change nothing.")
    show = acts.add_parser("show", help="Print the entries in force, in the order the marks are decided.",
                           description="Print the entries in force, in the order the marks are decided, as JSON, each with "
                                       "governs_now: the arrivals that carry its name now, by mark; and scope, what the "
                                       "duties' next pass works from: record, or file while the record has never had an entry.")
    show.add_argument("--all", action="store_true", dest="ended", help="Every entry ever added, the ended ones too.")
    seed = acts.add_parser(
        "seed", help="Write the environment's settings file into the record, once, and say what would differ.",
        description="Write the selections and rules of the environment's settings file into the record as entries, once, "
                    "on a record that has never had an entry; from then the fetch and arrivals duties work from the "
                    "record. It compares the two readers on the catalogue, the kept copies and the stored marks, and "
                    "prints one line of JSON: the versions the record alone would take or would leave, and each arrival "
                    "it would mark otherwise. The arrivals of a selection that had no rule take their entry's name, its "
                    "date and a new marking time, their mark unchanged; any other difference refuses the seed.")
    seed.add_argument("--why", required=True, help="The reason, recorded on each entry with who and when.")
    seed.add_argument("--dry", action="store_true", help="Say what would be written and what would differ, and change nothing.")
    seed.add_argument("--root", help="The duties' store (default RAPIDPIPE_VPO_ROOT).")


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


def _failing(did: dict) -> str:
    """What the last pass said the duty is failing on: how many things and the commonest reason, 0 for none."""
    if "failing" not in did:
        return "-"
    said = did["failing"]
    return cut(f"{said['count']} ({said['reasons'][0]['reason']}", 59) + ")" if said else "0"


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
        print(f"{'duty':<16} {'group':<7} {'state':<8} {'last pass':<20} {'next due':<20} {'backlog':<12} {'failing':<60} {'fresh':<7} did")
        for duty in DUTIES.values():
            recorded = state(store, duty.name)
            last = recorded["last"] or {}
            condition = health(store, duty, now)[0]
            did = last.get("did") or {}
            print(f"{duty.name:<16} {duty.group:<7} {condition:<8} {last.get('at', '-'):<20} "
                  f"{'-' if recorded['pause'] else next_due(store, duty, now):<20} {_backlog(did):<12} {_failing(did):<60} "
                  f"{_fresh(recorded.get('worked'), now):<7} "
                  + (" ".join(f"{k}={v}" for k, v in did.items() if k not in ('backlog', 'oldest_hours', 'failing')) or last.get("error", "")))
            if recorded["pause"]:
                print(f"{'':<16} paused by {recorded['pause']['who']} at {recorded['pause']['at']}: {recorded['pause']['why']}")
        return int(ExitCode.SUCCESS)
    if args.verb == "show":
        duty = DUTIES[args.duty]
        print(json.dumps({"duty": duty.name, "group": duty.group, "keeps": duty.keeps, "backlog": duty.backlog,
                          "every": duty.every, "attention": duty.patience, "at": duty.at, "next_due": next_due(store, duty),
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
        "candidate": lambda r, p, s: products.make_candidate(r, p, args.label, args.store, args.why, who, args.dry, args.image, args.sets,
                                                             args.injected),
        "approve": lambda r, p, s: products.approve_arrivals(r, args.label, args.why, who, args.dry, args.rules,
                                                             args.programs, args.file_sets),
        "current": lambda r, p, s: products.move_current(r, p, s, args.label, args.why, who, args.dry, args.topic),
        "image": lambda r, p, s: products.replace_image(r, p, args.label, args.image, args.why, who, args.dry),
        "retire": lambda r, p, s: products.retire_candidate(r, p, args.label, args.why, who, args.dry),
        "retry": lambda r, p, s: products.retry_run(r, p, s, args.run, args.jobs, args.dry)}[args.verb]
    try:
        made = products.command(_store(args), args.dry, act)
    except ValueError as refused:
        raise CommandExit(int(ExitCode.INPUT_REJECTED), str(refused)) from refused
    print(json.dumps(made, sort_keys=True), flush=True)
    if args.verb == "current":
        _print_scores([made["current"], made.get("retired")])
    return int(ExitCode.SUCCESS)


def _print_scores(labels: list[str | None]) -> None:
    """The score of each of ``labels`` that has an injected side. The marker's move is made or refused by now, so a
    score that cannot be read is said and changes nothing."""
    from rapidpipe.db.connection import connect
    from rapidpipe.vpo import injected_score
    for label in filter(None, labels):
        try:
            with connect(application_name="rapidpipe-vpo-score") as conn:
                said = injected_score.report(conn, label)
        except Exception as exc:  # noqa: BLE001
            print(f"\nscore of {label}: not read ({type(exc).__name__}: {cut(str(exc), 200)})", flush=True)
            continue
        if said is not None:
            print("\n" + injected_score.text(said), flush=True)


def on_score(args: argparse.Namespace) -> int:
    """``vpo score LABEL``."""
    from rapidpipe.db.connection import connect
    from rapidpipe.vpo import injected_score
    try:
        with connect(application_name="rapidpipe-vpo-score") as conn:
            said = injected_score.report(conn, args.label)
        if said is None:
            raise ValueError(f"{args.label} has no injected side, so it has no score")
    except ValueError as refused:
        raise CommandExit(int(ExitCode.INPUT_REJECTED), str(refused)) from refused
    print(json.dumps(said, sort_keys=True) if args.json else injected_score.text(said), flush=True)
    return int(ExitCode.SUCCESS)


def on_scope(args: argparse.Namespace) -> int:
    """The verbs on the scope record: add and end print one line of JSON, show the entries."""
    from rapidpipe.db.connection import connect
    from rapidpipe.vpo import scope
    if args.act is None:
        args.scope_parser.print_help()
        return int(ExitCode.USAGE)
    with connect(application_name="rapidpipe-vpo-scope") as conn:
        record = scope.Record(conn)
        try:
            if args.act == "show":
                print(json.dumps({"scope": scope.chosen(record)[0], "entries": scope.in_force(record, args.ended)},
                                 indent=1, default=str), flush=True)
                return int(ExitCode.SUCCESS)
            if args.act == "seed":
                from rapidpipe.vpo import arrivals
                said = scope.seed(record, arrivals.Record(conn), _store(args), args.why, getpass.getuser(), args.dry)
            elif args.act == "add":
                conditions = {key: value for key in (*scope.LISTED, *scope.TIMES) if (value := getattr(args, key)) is not None}
                said = scope.add_entry(record, args.name, args.mark, conditions, args.why, getpass.getuser(), args.dry, args.before)
            else:
                said = scope.end_entry(record, args.name, args.why, getpass.getuser(), args.dry)
        except ValueError as refused:
            conn.rollback()
            raise CommandExit(int(ExitCode.INPUT_REJECTED), str(refused)) from refused
        conn.commit()
    print(json.dumps(said, sort_keys=True, default=str), flush=True)
    return int(ExitCode.SUCCESS)


def command(args: argparse.Namespace) -> int:
    verb = getattr(args, "verb", None)
    if verb == "scope":
        return on_scope(args)
    if verb == "score":
        return on_score(args)
    if verb in ("candidate", "approve", "current", "image", "retire", "retry"):
        return on_products(args)
    if verb == "run" and args.full and args.duty != "catalogue":
        raise CommandExit(int(ExitCode.USAGE), "--full is the catalogue duty's: rapidpipe vpo run catalogue --full")
    if verb is not None:
        return duties(args)
    args.group_parser.print_help()
    return int(ExitCode.USAGE)
