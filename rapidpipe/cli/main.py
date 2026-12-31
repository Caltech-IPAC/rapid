"""The ``rapidpipe`` command-line tool.

The foundation verbs wrap ``rapidpipe.foundation``:

- ``run create [--who] --why [--revision] [--settings FILE] [--overlay FILE]
  [--set TABLE.key=value ...] --survey --dataset`` records a run and prints
  its id; ``--who`` is the login name when left out (here, on ``run stop``
  and on ``official change`` and ``official undo``; never ``root``, which names
  nobody), and ``--revision`` is ``RAPID_SOURCE_REVISION``, the commit of
  the code this process runs, where the environment sets it (the image
  does, to the commit it was built from; ``scripts/dev.sh`` does when its
  checkout and its image leave one answer); the body it stores is resolved
  from three layers
  (``rapidpipe.foundation.layers``): ``FILE``, the shipped
  ``base.toml`` by default (TOML, or JSON when its name ends in
  ``.json``), the dataset's overlay, then each ``--set`` in order; the run
  also stores the body's hash and each layer's name and SHA-256, which
  ``run show`` prints as ``layers``;
- ``official change --group FILE --who --why`` applies one change group
  and prints its id; ``FILE`` is a JSON list of items, each with
  ``close`` (a binding id) and/or ``open`` (``{"product", "key", "job"}``
  or ``{"survey", "dataset", "run"}``), as ``rapidpipe.foundation.change``
  takes them;
- ``official undo <group-id> --who --why`` applies the inverse of a group
  and prints the new group's id;
- ``run show <id>`` and ``job show <id>`` print the run or job as JSON;
  ``run show <id> --toml FILE`` writes the run's stored settings body to
  ``FILE`` as TOML instead (``rapidpipe.foundation.layers.to_toml``): a
  base ``run create --settings FILE`` takes, giving a run of the same
  ``settings_hash``;
- ``run diff RUN [OTHER] [--settings FILE] [--overlay FILE] [--set ...]``
  prints one line per settings key on which run RUN's stored body differs
  from run OTHER's, or from the body ``run create`` would resolve from the
  layers given (a recipe, ``rapidpipe/settings/recipes/<name>.toml``, is an
  overlay), without creating a run (``rapidpipe.foundation.layers.differences``);
  exit 1 when they differ, 0 when not;
- ``run stop --run N [--who] --why`` records the run as stopped and ends what
  it has on Batch (``rapidpipe.foundation.stop``): from then on no job of the
  run is recorded, submitted or started, on any path (``loop``, ``job local``,
  ``job submit``, ``job run``; each is refused, exit 1, saying who stopped it,
  when and why), its jobs recorded and not yet submitted are ``failed`` with
  the stop as their ``refusal``, and Batch is asked to cancel or terminate
  every job of it that has not ended; it prints what it did as JSON and may be
  repeated;
- ``run cleanup --run N [--delete]`` is for a stopped run whose every job is
  shown to have ended, and refuses, naming the job and what would end it,
  otherwise: it prints the attempt directories under
  ``RAPIDPIPE_OUTPUTS_ROOT`` that belong to the run's jobs and hold no
  published product, with their file counts, as JSON, and removes nothing;
  with ``--delete`` it removes exactly those files, checking each attempt
  again as it comes to it and keeping, and naming, any that no longer
  qualifies (exit 1 then);
- ``run account --run N`` prints the run's account as JSON
  (``rapidpipe.foundation.account``), from the database alone: its jobs by
  stage and state with their failures grouped, what each L2 file it took in
  became and what each of its differences' packet set became, its packet
  sets sent, held by the gate, inside their send window and unsent past it,
  its quality medians beside its dataset's earlier runs', and the input
  versions it saw; exit 1 when its ``attention`` names a reason a person
  should look (failed jobs, bindings refused under the live run, sets
  unsent past their window, unaccounted keys, sets issued without a
  catalog match; a run that is not live publishing unbound is not one), else 2 while work is ``outstanding`` (jobs launched or
  running, sets inside their window), so a caller asks again, else 0;
- ``job local --run --stage --scope JSON [--inputs JSON] [--expects JSON]``
  records a job and runs it; ``job run --job <id>``
  runs an existing job's next attempt. Both run the stage's ``run(job)``
  in this process under ``RAPIDPIPE_OUTPUTS_ROOT`` and publish it
  (``rapidpipe.foundation.run_job``), printing the publisher's result; with
  ``RAPIDPIPE_EXPIRING_ROOT`` set beside it, the files
  ``rapidpipe.products.stores`` does not keep go under that root (every verb
  that runs or submits a job passes both on);
- ``job submit`` takes ``job local``'s arguments (or ``--job <id>`` in their
  place, a new attempt of an existing job) and ``--job-definition``, always,
  records the job and submits one Batch job running ``job run --job <id>``
  in the image (``rapidpipe.launch.submit``) asking for the run's
  ``[batch.memory_mib]`` memory and ``[batch.vcpus]`` vCPUs for the stage, recording the Batch job id
  on the row (``job show`` prints it) and printing both ids;
- ``job wait --job N [N ...] [--timeout S] [--interval S]`` blocks until
  every named job is ``published`` or ``failed``, reconciling their runs
  with Batch each check (``rapidpipe.foundation.loop.wait``), and prints the
  states; exit 0 when every job published, 1 when one failed or was published
  with its binding refused, those named on stderr, 2 when the timeout passes
  first; a job published unbound only because its run is not live is no
  failure, as in ``run account`` (``rapidpipe.foundation.account.failed``):
  one blocking waiter for hand-submitted jobs;
- ``loop --run [--filters] [--scas] [--pointings] [--passes] [--exposures] [--programs] [--stems]
  [--mjd LO-HI | --dates LO..HI] (--job-definition D [--job-queue Q] | --local | --dry-run)
  [--stage NAME] [--once] [--max-intake N] [--interval S]``
  carries the selection (every term ``all`` when left out, each term's
  help saying whether it bounds the files taken in, the official L2 rows,
  or both) one stage forward per pass on Batch
  (``rapidpipe.foundation.loop``), printing one
  summary line per pass, until a pass finds the selection drained: exit 0
  (64 when the first pass finds no stem of the selection under the source
  root, a selection that matches nothing: the refusal names the term that
  admits no file there, :func:`_nothing_admitted`); ``--local`` runs each planned
  job here through ``job local``'s path instead, with no Batch,
  passes repeating at once; ``--dry-run`` prints one pass's plan and does
  nothing; ``--stage`` keeps one stage's submissions and implies ``--once``,
  or 1 when a job of the run has failed or was published with its binding
  refused, those jobs named in the pass's ``failed`` with their ``refusal``
  (such a job holds only the work that depends on it, and the rest drains
  first); a job whose
  container Batch ended without ``job run`` recording it is resubmitted
  once (its Batch name ending ``-rerun``) and fails the loop only if the
  rerun's container dies too, and a pass submits at most the run's
  ``[batch] max_submissions_per_pass``, and a difference only while the
  run's differences in Batch number fewer than its ``[batch]
  max_differences_in_flight`` (the rest ``deferred_differences``, planned
  again next pass); a pass sends nothing to the topic: a packet job sends
  its own set and ``publish --run`` beside the loop sends what a job could
  not; sent SIGUSR1, a loop that repeats passes (``--local`` included) drains
  on request: it submits no further psf, intake, reference or difference job
  and reruns none of theirs, keeps submitting the packet job of every
  difference that publishes and rerunning a dead difference or packet job,
  reports ``"draining": true`` and the work ``left`` by stage in every pass
  from then, and once a pass finds nothing pending and no packet job to
  submit exits 2 (1 with a failed or refused job), its last stderr line
  saying it drained on request with the counts left; ``--once``, ``--stage``
  and ``--dry-run`` do not take the signal as a drain; a loop whose pass
  drains prints, as its last stdout line, ``{"account": ...}``, the run's
  account as ``run account`` gives it, and exits with its own code (an
  account that cannot be read is one stderr line, and the same code);
  a ``--local`` pass reports ``held_sets``,
  the run's unsent official packet sets the quality gate holds
  (``rapidpipe.foundation.gate``), with the metric and value; ``--job-queue``
  names the prompt queue, and a run whose ``[batch.spot]`` names a Spot queue
  sends a backlog there, one attempt each, with the next attempt and any
  hedged straggler on the prompt queue (``rapidpipe.foundation.loop``), each
  pass reporting ``queues`` and ``attempts``; ``job submit --job-queue`` names
  one submission's queue;
- ``publish --run [--settings FILE]`` produces the run's official packet
  sets whose image was not yet sent there to the run's topic, its version
  label's or, for a run with no label, the one the ``[kafka]`` table's SSM
  parameters name (``rapidpipe.foundation.publish_kafka``), printing the
  counts, the sets still in their job's send window (``waiting``) and the
  sets the quality gate holds (``held``); a producer error exits non-zero
  with the set unstamped; one pass, repeated beside a Batch loop by
  whatever starts the loop, since the loop does not send;
  ``publish --dataset NAME --topic TOPIC`` instead copies every official
  packet set of the dataset, of whichever run, to the named topic on the
  same cluster, stamping nothing; either way an image's alerts go to a
  topic once, by the record ``alert_sends``;
- ``reprocess --run N --stem STEM [--skip-intake] (--job-definition D
  [--job-queue Q] | --local | --dry-run) [--timeout S] [--interval S]``
  processes one L2 file of the run's dataset again
  (``rapidpipe.foundation.reprocess``): an intake, a difference and a packet
  job, or the last two with ``--skip-intake``, each recorded once the one
  before it is published and expecting the binding open on its key then, on
  Batch (waiting for each, as ``job wait`` does) or here; it prints the jobs
  as JSON, exit 0 when every one published (and bound, under the live run),
  1 when one failed or was refused its binding under the live run, or a job
  of the run is already pending on the file or its key, 2 when a Batch job
  has not ended within ``--timeout``, and 64 when the file has no official
  ``l2files`` row of the dataset; with the loop's selection terms in place
  of ``--stem`` it processes again every official L2 file of the dataset
  the selection admits (``reprocess.reprocess_selection``), stage by stage
  in chunks under the run's ``[batch]`` ceilings, a file that fails stopping
  alone; it prints each file's outcome, exit 0 when every file completed, 1
  when one failed, was refused or was not started, 2 when the rest
  completed but one had a job not ended, 64 when the selection admits no
  official row;
- ``exposure id --dataset D --name N`` prints the ``expid`` the database
  holds for the exposure name ``N`` in dataset ``D``, assigning one when it
  has none (``rapidpipe.foundation.loop.exposure_ids``, the loop's own
  resolution): a hand-run ``intake``, or an ``import`` of an epoch, takes
  its scope's ``expid`` from it;
- ``dataset create --name --description [--injected VERSION]`` registers a
  dataset, marked with the synthetic catalogue's version when it is to be
  made from injected copies, and prints its name, which ``run create --dataset`` then accepts
  (a name not registered exits 64, naming the registered ones; a name
  registered twice exits 1); ``dataset list`` prints the registered
  datasets as JSON;
- ``inject --source --catalogue --version --calibration --destination`` renders a synthetic catalogue's
  sources into a copy of one L2 file and writes the copy and its truth, once (``rapidpipe.cli.inject``);
  no run and no database;
- ``vpo status``, ``vpo show DUTY``, ``vpo run DUTY [--dry]``, ``vpo pause DUTY --why TEXT`` and
  ``vpo resume DUTY`` are the duties of regular operations (``rapidpipe.vpo``): small
  same-shaped passes, each of which keeps one thing up to date and can be paused alone;
  ``vpo due [--groups LIST]`` is what the deployment asks every minute, the duties to start
  now and those needing attention as one line of JSON;
- ``vpo scope add NAME --mark process|hold [conditions] --why TEXT [--before ENTRY] [--dry]``,
  ``vpo scope end NAME --why TEXT [--dry]`` and ``vpo scope show [--all]`` are the scope record
  (``rapidpipe.vpo.scope``): which delivered L2 the environment fetches and processes, as named
  entries added and ended by command;

A refused change group, or a job published but refused its automatic
binding, exits 1 (``ExitCode.FAILURE``) with the binding named on stderr;
a job published unbound only because its run is not live exits 0 with the
refusal on stderr and on its row, by the rule ``job wait`` and ``run account``
read (``rapidpipe.foundation.account.failed``). A run, job,
group or dataset that does not exist, or an unreadable file, exits 64. A transient
failure (the database unavailable or failing mid-query, a storage or AWS
call throttled, timed out or unreachable) exits 75, so Batch repeats the
job; a failed job's row records the same code (:func:`exit_code`). Data
goes to stdout, everything else to stderr.

Stage modules are resolved by ``importlib.import_module`` at call time, so
``rapidpipe.cli`` stays the only place that decides which stage code loads.
Plain argparse; no third-party CLI library.
"""

from __future__ import annotations

import argparse
import collections
import contextlib
import dataclasses
import datetime
import getpass
import importlib
import json
import logging
import os
import signal
import sys
import threading
import time
import tomllib
from pathlib import Path
from typing import Any, Sequence

import psycopg2

from rapidpipe import __version__
from rapidpipe import foundation, launch
from rapidpipe import log as rapidpipe_log
from rapidpipe.cli import inject, vpo
from rapidpipe.db.connection import ConnectionConfigError, ConnectionUnavailable, connect
from rapidpipe.foundation import gate, layers, loop, publish_kafka, reprocess
from rapidpipe.foundation import account as run_account
from rapidpipe.foundation import stop as run_stop
from rapidpipe.foundation.bookkeeping import stopped_message
from rapidpipe.foundation.local import failure_reason
from rapidpipe.products import storage, stores
from rapidpipe.exitcodes import ArgumentParser, CommandExit, ExitCode


#: The shipped settings body; ``publish`` reads its ``[kafka]`` table by default.
_SHIPPED_SETTINGS = Path(__file__).resolve().parents[1] / "settings" / "base.toml"
_WHO_HELP = "Who is doing this (default: the login name)."


def _build_parser() -> argparse.ArgumentParser:
    parser = ArgumentParser(
        prog="rapidpipe", description="The RAPID pipeline command-line tool.")
    parser.add_argument(
        "--version", action="version", version=f"rapidpipe {__version__}")

    subparsers = parser.add_subparsers(dest="command")

    run_parser = subparsers.add_parser("run", help="Create, show, stop or clean up a run.",
                                       description="Create or show a run, stop one, or clean up after a "
                                                   "stopped one.")
    run_parser.set_defaults(group_parser=run_parser)
    run_subparsers = run_parser.add_subparsers(dest="verb")
    create = run_subparsers.add_parser(
        "create", help="Record a run and print its id.",
        description="Record a run (a recipe someone launched for a reason) and print its id.")
    create.add_argument("--who", help=_WHO_HELP)
    create.add_argument("--why", required=True)
    create.add_argument("--revision",
                        help="The code revision the run is for (default: RAPID_SOURCE_REVISION, the commit "
                             "of the code running here, where the environment sets it; required otherwise).")
    create.add_argument("--settings", type=Path, metavar="FILE", default=_SHIPPED_SETTINGS,
                        help="The base settings body: TOML, or JSON when FILE ends in .json "
                             "(default: the shipped base.toml).")
    create.add_argument("--overlay", type=Path, metavar="FILE",
                        help="The dataset's overlay: a TOML holding only the keys that differ.")
    create.add_argument("--set", action="append", default=[], dest="sets", metavar="TABLE.key=VALUE",
                        help="One run's override, a TOML value (strings quoted); repeatable, "
                             "applied in order after the overlay.")
    create.add_argument("--survey", required=True)
    create.add_argument("--dataset", required=True)
    run_show = run_subparsers.add_parser("show", help="Print one run as JSON.",
                                         description="Print one run, its live binding and its jobs as JSON.")
    run_show.add_argument("id", type=int)
    run_show.add_argument("--toml", type=Path, metavar="FILE",
                          help="Write the run's stored settings body to FILE as TOML and print nothing: "
                               "'run create --settings FILE' then stores the same body, with the same "
                               "settings_hash.")
    run_diff = run_subparsers.add_parser(
        "diff", help="Print the settings keys on which a run differs from another run or a recipe.",
        description="Print one line per settings key on which run RUN's stored body differs from run OTHER's, "
                    "or, without OTHER, from the body 'run create' would resolve from --settings, --overlay "
                    "and --set (a recipe under rapidpipe/settings/recipes/ is an --overlay), without creating "
                    "a run: 'key: RUN's value -> the other's', values as JSON, '(absent)' where a body lacks "
                    "the key. Exit 1 when they differ, 0 when not.")
    run_diff.add_argument("run", type=int, metavar="RUN")
    run_diff.add_argument("other", type=int, nargs="?", metavar="OTHER")
    run_diff.add_argument("--settings", type=Path, metavar="FILE",
                          help="The base, as 'run create' takes it (default: the shipped base.toml).")
    run_diff.add_argument("--overlay", type=Path, metavar="FILE", help="The overlay or recipe, as 'run create'.")
    run_diff.add_argument("--set", action="append", default=[], dest="sets", metavar="TABLE.key=VALUE",
                          help="One override, as 'run create'; repeatable, applied in order after the overlay.")
    run_stop = run_subparsers.add_parser(
        "stop", help="Stop a run: no further job of it, and its Batch jobs ended.",
        description="Record the run as stopped and ask Batch to cancel or terminate every job of it that "
                    "has not ended. From then on 'loop', 'job local', 'job submit' and 'job run' refuse "
                    "the run, saying who stopped it and why; a stopped run is not started again (a new "
                    "run takes the work on). Prints what it did as JSON; repeat it to ask Batch again.")
    run_stop.add_argument("--run", required=True, type=int)
    run_stop.add_argument("--who", help=_WHO_HELP)
    run_stop.add_argument("--why", required=True)
    run_cleanup = run_subparsers.add_parser(
        "cleanup", help="List what a stopped run left behind, or remove it with --delete.",
        description="For a stopped run whose every job has ended: print the attempt directories under "
                    "RAPIDPIPE_OUTPUTS_ROOT that belong to the run's jobs and hold no published product, "
                    "with their file counts, as JSON. Nothing is removed without --delete. Refuses, naming "
                    "the job and what would end it, while a job is not shown to have ended.")
    run_cleanup.add_argument("--run", required=True, type=int)
    account_parser = run_subparsers.add_parser(
        "account", help="Print what a run's inputs became and what was delivered, as JSON.",
        description="Print, from the database alone, the run's jobs by stage and state with their failures "
                    "grouped, what each L2 file it took in became, what each of its differences' packet set "
                    "became, its packet sets sent, held, inside their send window and unsent past it, those issued "
                    "without a catalog match, its "
                    "quality medians beside the dataset's earlier runs', and the input versions it saw "
                    "(rapidpipe.foundation.account). Exit 1 when 'attention' names a reason a person should "
                    "look, else 2 while work is outstanding (ask again later), else 0.")
    account_parser.add_argument("--run", required=True, type=int)
    run_cleanup.add_argument("--delete", action="store_true",
                             help="Remove the listed files, checking each attempt again as it comes to it; "
                                  "one that no longer qualifies (published meanwhile) is kept and named, "
                                  "exit 1.")

    job_parser = subparsers.add_parser("job", help="Show, launch or run a job.",
                                       description="Show a job, or run one here and publish it.")
    job_parser.set_defaults(group_parser=job_parser)
    job_subparsers = job_parser.add_subparsers(dest="verb")
    job_show = job_subparsers.add_parser(
        "show", help="Print one job as JSON.",
        description="Print one job, its recorded inputs and its bindings as JSON.")
    job_show.add_argument("id", type=int)
    job_local = job_subparsers.add_parser(
        "local", help="Record a job, run its stage here and publish it.",
        description="Record a job under a run with its inputs, run its stage in this "
                    "process under RAPIDPIPE_OUTPUTS_ROOT, publish it and print the result.")
    job_submit = job_subparsers.add_parser(
        "submit", help="Record a job and submit it to Batch as 'job run'.",
        description="Record a job under a run with its inputs and submit one Batch job "
                    "running 'job run --job <id>' under RAPIDPIPE_BATCH_JOB_QUEUE, "
                    "writing under RAPIDPIPE_OUTPUTS_ROOT; print the job and Batch job ids.")
    job_submit.add_argument("--job-definition", required=True,
                            help="The Batch job definition: name, name:revision or ARN.")
    job_submit.add_argument("--job", type=int,
                            help="Submit a new attempt of this existing job instead of recording one.")
    job_submit.add_argument("--job-queue",
                            help="The Batch job queue (default RAPIDPIPE_BATCH_JOB_QUEUE); the run's "
                                 "[batch.spot] queue gets one attempt.")
    for verb in (job_local, job_submit):
        new_only = verb is job_local       # job submit --job names an existing job instead
        verb.add_argument("--run", required=new_only, type=int)
        verb.add_argument("--stage", choices=STAGE_NAMES, metavar="NAME",      # checked in _run_job, naming them
                          help=f"The stage: one of {', '.join(STAGE_NAMES)}.")
        for name, meaning in (("scope", "the job's scope, a JSON object"),
                              ("inputs", "a JSON list of {product, key, source_job}"),
                              ("expects", "a JSON list of {product, key, binding}")):
            verb.add_argument(f"--{name}", required=new_only and name == "scope", type=_json_argument,
                              default=None if name == "scope" else [], metavar="JSON", help=meaning)
    job_run = job_subparsers.add_parser(
        "run", help="Run an existing job's next attempt here and publish it.",
        description="Run an existing job's next attempt in this process and publish it; "
                    "a published job stops before touching a file.")
    job_run.add_argument("--job", required=True, type=int)
    job_wait = job_subparsers.add_parser(
        "wait", help="Wait until every named job is published or failed.",
        description="Block until every named job is published or failed (a container Batch ended "
                    "without the row recording it counts as failed, Batch's own retry as not "
                    "ended); print the states; exit 0 when all published, 1 when one failed or "
                    "was published with its binding refused (not when only because its run is "
                    "not live), 2 when --timeout passes first.")
    job_wait.add_argument("--job", required=True, type=int, nargs="+", dest="jobs", metavar="N")
    job_wait.add_argument("--timeout", type=float, default=7000.0,
                          help="Seconds before giving up with exit 2 (default 7000).")
    job_wait.add_argument("--interval", type=float, default=30.0,
                          help="Seconds between checks (default 30).")

    official_parser = subparsers.add_parser(
        "official", help="Change official bindings, or undo a change.",
        description="Change official bindings in one recorded group, or undo a group.")
    official_parser.set_defaults(group_parser=official_parser)
    official_subparsers = official_parser.add_subparsers(dest="verb")
    change = official_subparsers.add_parser(
        "change", help="Apply one change group and print its id.",
        description="Apply one change group in one transaction and print its id.")
    change.add_argument("--group", required=True, type=Path, metavar="FILE",
                        help="A JSON list of items, each with 'close' and/or 'open'.")
    change.add_argument("--who", help=_WHO_HELP)
    change.add_argument("--why", required=True)
    undo = official_subparsers.add_parser(
        "undo", help="Apply the inverse of a change group and print the new group's id.",
        description="Apply the inverse of a change group and print the new group's id.")
    undo.add_argument("group_id", type=int, metavar="group-id")
    undo.add_argument("--who", help=_WHO_HELP)
    undo.add_argument("--why", required=True)

    publish_parser = subparsers.add_parser(
        "publish", help="Produce a run's official packet sets to the Kafka topic.",
        description="Produce every official packet set of a run whose image the record of sends "
                    "(alert_sends) does not hold as sent to the run's topic, waiting for every "
                    "acknowledgement before recording and stamping the set; print the counts. The "
                    "topic is the run's version label's, or the [kafka] table's for a run with no "
                    "label; an image goes to a topic once, whichever set carries it.")
    publish_target = publish_parser.add_mutually_exclusive_group(required=True)
    publish_target.add_argument("--run", type=int)
    publish_target.add_argument(
        "--dataset", metavar="NAME",
        help="Copy every official packet set of this dataset, of whichever run, to --topic; no "
             "set is stamped, each send is recorded, and an image that topic was sent already is "
             "not sent again. Refused for a dataset marked injected and for a run whose [kafka] send is false.")
    publish_parser.add_argument(
        "--topic", metavar="TOPIC",
        help="With --dataset: the topic the copy goes to, on the cluster the [kafka] table names.")
    publish_parser.add_argument(
        "--settings", type=Path, metavar="FILE", default=_SHIPPED_SETTINGS,
        help="A TOML file whose [kafka] table names the SSM parameters "
             "(default: the shipped base.toml).")

    loop_parser = subparsers.add_parser(
        "loop", help="Carry a selection one stage forward per pass.",
        description="Admit what is new under the run's [intake] source_root for the selection "
                    "and submit every ready job one stage forward on Batch, never waiting. "
                    "Repeat every --interval seconds until a pass finds nothing new, pending or "
                    "to submit: exit 0, or 1 when a job of the run has failed or was published "
                    "with its binding refused; the work that does not depend on it drains first. "
                    "A pass submits a difference only while the run's differences in Batch number "
                    "fewer than its [batch] max_differences_in_flight (default 500), a guard against "
                    "the publish queue feeding itself on overlapping sky: the ceiling is the publish "
                    "step, not this number, and a run on sky that does not overlap raises it by "
                    "--set at 'run create'. "
                    "A pass sends nothing to the Kafka topic: each packet job sends its own set, "
                    "and 'rapidpipe publish --run' beside the loop sends a set its job could not. "
                    "Exit 64 when the first pass admits nothing, naming the term that admits no "
                    "file. With --local each planned job runs here instead, as 'job local' "
                    "runs one, passes repeating at once until one drains; with --dry-run one pass's "
                    "plan is printed and nothing is done. "
                    "Sent SIGUSR1, the loop drains on request: from that moment it submits no psf, intake, "
                    "reference or difference job (the rest of a pass under way included) and does not "
                    "rerun one whose container died, while every difference already submitted still gets "
                    "its packet job when it publishes and a difference or packet job whose container died "
                    "is still rerun once; each pass from then reports \"draining\": true and, under "
                    "\"left\", the work left out by stage; once a pass finds nothing pending and no packet "
                    "job to submit it exits 2, or 1 when a job of the run failed or was refused, its last "
                    "line on stderr saying it drained on request with the counts left unsubmitted. Started "
                    "again on the run, the loop takes up what was left. A second SIGUSR1 changes nothing; "
                    "SIGTERM and SIGINT end the loop at once, and 'run stop' ends the run's work on Batch. "
                    "Under systemd send it to the loop's process alone: systemctl kill --kill-whom=main "
                    "--signal=USR1 UNIT. With --once, --stage or --dry-run the loop makes one pass and "
                    "SIGUSR1 is not taken as a drain.")
    loop_parser.add_argument("--run", required=True, type=int)
    _selection_terms(loop_parser, _LOOP_TERMS)
    mode = loop_parser.add_mutually_exclusive_group()
    mode.add_argument("--local", action="store_true",
                      help="Run each planned job here under RAPIDPIPE_OUTPUTS_ROOT, one at a time in "
                           "stage order, instead of submitting it; no job definition, no Batch.")
    mode.add_argument("--dry-run", action="store_true",
                      help="Print one pass's plan (its submissions and counts) as JSON and exit 0; "
                           "nothing is recorded or submitted, and an exposure the database holds no id "
                           "for is planned with expid null and named under 'unassigned'.")
    loop_parser.add_argument("--stage", choices=loop.STAGES, metavar="NAME",
                             help=f"Keep one stage's submissions, one of {', '.join(loop.STAGES)}; "
                                  "implies --once.")
    loop_parser.add_argument("--job-definition",
                             help="The Batch job definition the run's revision is registered as: name, "
                                  "name:revision or ARN (required without --local or --dry-run; Batch "
                                  "names a definition's image by digest and one image is registered "
                                  "under several, so the tool cannot choose it from the run).")
    loop_parser.add_argument("--job-queue",
                             help="The prompt (on-demand) Batch job queue (default "
                                  "RAPIDPIPE_BATCH_JOB_QUEUE); the run's [batch.spot] names the Spot one.")
    loop_parser.add_argument("--max-intake", type=int, default=125,
                             help="At most this many intake jobs per pass (default 125, half of a pass's "
                                  "[batch] max_submissions_per_pass as shipped).")
    loop_parser.add_argument("--interval", type=float, default=30.0,
                             help="Seconds between passes (default 30: a stage's jobs are planned on the "
                                  "pass after their input publishes, so the interval is the wait at each "
                                  "hand-off between stages).")
    loop_parser.add_argument("--once", action="store_true",
                             help="Run one pass and exit: 0, or 1 when a job of the run failed or was "
                                  "refused its binding; 64 when the first pass admits nothing.")

    reprocess_parser = subparsers.add_parser(
        "reprocess", help="Process L2 files of the run's dataset again: intake, difference, packet.",
        description="Process one L2 file of the run's dataset again (--stem), or every one a selection "
                    "admits, one job per stage in order, each recorded once the file's one before it is "
                    "published and expecting the binding open on its key then: intake, difference and "
                    "packet, or difference and packet with --skip-intake. "
                    "The file must have an official l2files row read from --stem (exit 64 otherwise). "
                    "Under the live run each job replaces its predecessor's binding; under a run that is "
                    "not live each is an unbound candidate for a change group. Prints the jobs as JSON; "
                    "exit 1 when a job fails or is refused its binding under the live run, or a job of "
                    "the run is already pending on the file or its key, and 2 when a Batch job has not "
                    "ended within --timeout. "
                    "With a selection instead of --stem, the files go stage by stage: every intake, "
                    "then every difference, then every packet, each stage in chunks of at most the run's "
                    "[batch] max_submissions_per_pass, and differences of at most its "
                    "max_differences_in_flight, each chunk waited for before the next; a file that "
                    "fails stops there and the rest go on. Exit 64 when the selection admits no "
                    "official row, 1 when a file failed, was refused or was not started, 2 when one "
                    "had a job not ended within --timeout.")
    reprocess_parser.add_argument("--run", required=True, type=int)
    reprocess_parser.add_argument("--stem",
                                  help="The L2 file's stem, as its intake job read it (without _cal.asdf); "
                                       "not with a selection.")
    _selection_terms(reprocess_parser,
                     "In place of --stem, at least one term other than 'all'; terms combine as the "
                     "loop's do. Every term bounds the official L2 rows of the run's dataset, by the file "
                     "each row's intake read; an imported row is never selected.")
    reprocess_parser.add_argument("--skip-intake", action="store_true",
                                  help="Start at the difference, which reads the file's official l2files row.")
    mode = reprocess_parser.add_mutually_exclusive_group()
    mode.add_argument("--local", action="store_true",
                      help="Run each job here under RAPIDPIPE_OUTPUTS_ROOT instead of on Batch.")
    mode.add_argument("--dry-run", action="store_true",
                      help="Print the jobs as JSON and record none; a job naming one the chain would "
                           "record has source_job null. With a selection, print the count and the files' "
                           "stems and keys, and those that would not be started, with why.")
    reprocess_parser.add_argument("--job-definition",
                                  help="The Batch job definition, by a numbered revision (required without "
                                       "--local or --dry-run).")
    reprocess_parser.add_argument("--job-queue",
                                  help="The Batch job queue (default RAPIDPIPE_BATCH_JOB_QUEUE).")
    reprocess_parser.add_argument("--timeout", type=float, default=7000.0,
                                  help="Seconds to wait for each Batch job, or with a selection each "
                                       "chunk of jobs, before giving it up as not ended (default 7000).")
    reprocess_parser.add_argument("--interval", type=float, default=30.0,
                                  help="Seconds between checks on a Batch job (default 30).")

    exposure_parser = subparsers.add_parser("exposure", help="Resolve an exposure's id.",
                                            description="Resolve an exposure's id within its dataset.")
    exposure_parser.set_defaults(group_parser=exposure_parser)
    exposure_subparsers = exposure_parser.add_subparsers(dest="verb")
    exposure_id = exposure_subparsers.add_parser(
        "id", help="Print the expid the dataset holds for an exposure's name, assigning one if none.",
        description="Print the expid exposure_ids holds for the exposure's name in the dataset, assigning "
                    "one when it has none: what the loop does for every stem it takes in, for a hand-run "
                    "intake or an import of an epoch.")
    exposure_id.add_argument("--dataset", required=True)
    exposure_id.add_argument("--name", required=True,
                             help="The producer's name for the exposure: the stem without its detector and "
                                  "file-kind suffix, e.g. r0034201001001004001_0001 (SOC), "
                                  "roman_tds_H158_1012 (OpenUniverse), rimtimsim_WFI_F213_000000411.")

    dataset_parser = subparsers.add_parser("dataset", help="Register or list datasets.",
                                           description="Register a dataset, which runs may then name, or list "
                                                       "the registered datasets.")
    dataset_parser.set_defaults(group_parser=dataset_parser)
    dataset_subparsers = dataset_parser.add_subparsers(dest="verb")
    dataset_create = dataset_subparsers.add_parser(
        "create", help="Register a dataset and print its name.",
        description="Register a dataset in the datasets table and print its name: 'run create --dataset' "
                    "refuses a name not registered. A name already registered exits 1 and changes nothing.")
    dataset_create.add_argument("--name", required=True,
                                help="The dataset's name, e.g. flight-trial-3; its objects are shared by its "
                                     "runs and no other dataset's.")
    dataset_create.add_argument("--description", required=True, help="What the dataset is.")
    dataset_create.add_argument("--injected", metavar="VERSION",
                                help="For a dataset made from injected copies: the version of the synthetic catalogue "
                                     "they carry. It is given here or never, and nothing of a dataset so marked is sent "
                                     "to a topic.")
    dataset_subparsers.add_parser("list", help="Print the registered datasets as JSON.",
                                  description="Print every registered dataset as JSON, ordered by name.")

    inject.add_parser(subparsers)
    vpo.add_parser(subparsers)

    return parser


def _who(args: argparse.Namespace) -> str:
    """``--who``, or the login name without it; ``root`` is refused as a default, since it names nobody."""
    if args.who:
        return args.who
    try:
        name = getpass.getuser()
    except (KeyError, OSError):         # no login name here (a container's bare uid)
        name = ""
    if name in ("", "root"):
        raise CommandExit(int(ExitCode.USAGE), "--who is required: the login name here is "
                                               f"{name or 'not set'}, which names nobody")
    return name


def _revision(args: argparse.Namespace) -> str:
    """``--revision``, or ``RAPID_SOURCE_REVISION`` without it: the commit of the code this process runs."""
    revision = args.revision or os.environ.get("RAPID_SOURCE_REVISION")
    if not revision:
        raise CommandExit(int(ExitCode.USAGE),
                          "--revision is required: RAPID_SOURCE_REVISION is not set here (the image sets it "
                          "to the commit it was built from, and scripts/dev.sh when its checkout and its "
                          "image leave one answer); pass the commit the run's jobs will run")
    return revision


def _read(path: Path, what: str) -> Any:
    try:
        text = path.read_text()
        if what == "settings" and path.suffix != ".json":
            return tomllib.loads(text)
        return json.loads(text)
    except (OSError, ValueError) as exc:
        raise CommandExit(int(ExitCode.USAGE), f"cannot read the {what} file {path}: {exc}") from exc


def _json_argument(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"not JSON: {exc}") from exc


#: Stage names whose module name differs (``import`` is a Python keyword).
_STAGE_MODULES = {"import": "import_products"}
#: The stages ``job local`` and ``job submit`` take: the loop's, and ``import`` before it.
STAGE_NAMES = ("import", *loop.STAGES)
#: MJD 0 is 1858-11-17 UTC; a date's MJD is its days since.
_MJD_EPOCH = datetime.date(1858, 11, 17)


def _dates_window(text: str) -> str:
    """``--dates LO..HI`` (UTC dates, both days included) as the ``--mjd`` window ``LO-HI`` whose
    high end is the day after ``HI`` at 0h, to be excluded (:class:`~rapidpipe.foundation.loop.Selection`)."""
    lo, sep, hi = text.partition("..")
    try:
        if not sep:
            raise ValueError("expected LO..HI")
        first, last = datetime.date.fromisoformat(lo.strip()), datetime.date.fromisoformat(hi.strip())
    except ValueError as exc:
        raise CommandExit(int(ExitCode.USAGE), f"--dates {text}: {exc}") from exc
    if first > last:
        raise CommandExit(int(ExitCode.USAGE), f"--dates {text}: the first date is after the last")
    return f"{(first - _MJD_EPOCH).days}-{(last - _MJD_EPOCH).days + 1}"


#: The loop's selection terms that bound the files taken in, as :class:`~rapidpipe.foundation.loop.Selection`
#: names them; ``--mjd`` and ``--dates`` bound official rows only and never empty a listing.
_FILE_TERMS = ("filters", "scas", "pointings", "passes", "exposures", "programs", "stems")


def _stems_argument(text: str) -> str | list[str]:
    """``--stems``: ``all``, a comma-separated list, or ``@FILE`` with one stem per line."""
    if not text.startswith("@"):
        return text
    try:
        return [line.strip() for line in Path(text[1:]).read_text().splitlines() if line.strip()]
    except OSError as exc:
        raise CommandExit(int(ExitCode.USAGE), f"cannot read the stems file {text[1:]}: {exc}") from exc


#: The loop's description of its selection terms.
_LOOP_TERMS = ("Every term is 'all' when left out, and terms combine: a file or row is selected when every "
               "term admits it. Each says what it bounds: the files taken in from the source root, the "
               "official L2 rows the later stages work from, or both. A term that reads a file's name "
               "bounds a row through the file its intake read, so it selects no imported row, which has none.")


def _selection_terms(parser: argparse.ArgumentParser, description: str) -> None:
    """The loop's selection terms on ``parser`` (``loop`` and ``reprocess``), under ``description``."""
    terms = parser.add_argument_group("selection", description)
    terms.add_argument("--filters", default="all",
                       help="Filter names, comma-separated (F146,F158), or 'all' (default). "
                            "Bounds files and rows.")
    terms.add_argument("--scas", default="all",
                       help="SCA numbers, comma-separated (1,8), or 'all' (default). Bounds files and rows.")
    terms.add_argument("--pointings", default="all",
                       help="Visit and exposure as VVV_EEEE, comma-separated (001_0001), or the observing "
                            "sequence's rows for an OpenUniverse run, or 'all' (default). Bounds files "
                            "and rows, by the file's name.")
    terms.add_argument("--passes", default="all",
                       help="Survey pass numbers, comma-separated (1,2,3,4), or 'all' (default). "
                            "Bounds files and rows, by the file's name.")
    terms.add_argument("--exposures", default="all",
                       help="Prefixes of the exposure's name, the stem without its detector and file-kind "
                            "suffix, comma-separated (r0034201002 is pass 2 of r00342 whole, "
                            "r0034201005001003061 one visit), or 'all' (default). Bounds files and rows, "
                            "by the file's name.")
    terms.add_argument("--programs", default="all",
                       help="Program numbers, comma-separated (1049,1018 or -2), or 'all' (default). "
                            "Bounds files, by the program intake writes for them, and rows, by their "
                            "exposure's official program_id.")
    terms.add_argument("--stems", default="all",
                       help="L2 file stems, the name without _cal.asdf, comma-separated, or @FILE with one "
                            "per line, or 'all' (default). Bounds files and rows, by the file's name.")
    window = terms.add_mutually_exclusive_group()
    window.add_argument("--mjd", default="all", metavar="LO-HI",
                        help="A window of mjdobs, both ends included (61352-61354), or 'all' (default). "
                             "Bounds rows only: a file not yet taken in carries no date.")
    window.add_argument("--dates", default="all", metavar="YYYY-MM-DD..YYYY-MM-DD",
                        help="The same window as UTC dates, both days included (2026-11-08..2026-11-09), "
                             "or 'all' (default). Bounds rows only, as --mjd.")


def _selection(args: argparse.Namespace, intake: dict) -> loop.Selection:
    """The selection the terms name, for the run's ``[intake]`` table; a malformed term exits 64."""
    dated = args.dates != "all"
    try:
        return loop.Selection.parse(args.filters, args.scas, args.pointings, args.passes,
                                    intake.get("reader", "soc-l2"), args.exposures, args.programs,
                                    intake.get("program_id", ""), _stems_argument(args.stems),
                                    _dates_window(args.dates) if dated else args.mjd, mjd_hi_exclusive=dated)
    except ValueError as exc:
        raise CommandExit(int(ExitCode.USAGE), str(exc)) from exc


def _stage_run(stage: str):
    """The stage's ``run(job)``, from ``rapidpipe.stages.<module>``."""
    module_name = f"rapidpipe.stages.{_STAGE_MODULES.get(stage, stage.replace('-', '_'))}"
    try:
        stage_run = getattr(importlib.import_module(module_name), "run", None)
    except ModuleNotFoundError as exc:
        if exc.name != module_name:     # a dependency of the stage is missing, not the stage
            raise
        stage_run = None
    if stage_run is None:
        raise CommandExit(int(ExitCode.USAGE), f"stage {stage!r} has no run(job) in {module_name}")
    return stage_run


def _expiring_root(root: str) -> str | None:
    """``RAPIDPIPE_EXPIRING_ROOT`` beside the outputs root ``root``; one that cannot be used exits 64."""
    try:
        return stores.expiring_root(os.environ, root)
    except ValueError as exc:
        raise CommandExit(int(ExitCode.USAGE), str(exc)) from exc


def _run_job(args: argparse.Namespace) -> int:
    root = os.environ.get("RAPIDPIPE_OUTPUTS_ROOT")
    if not root:
        raise CommandExit(int(ExitCode.USAGE), "RAPIDPIPE_OUTPUTS_ROOT is not set")
    expiring = _expiring_root(root)

    def connect_job():
        return connect(application_name=f"rapidpipe-job-{args.verb}")

    if args.verb == "submit" and args.job is not None:      # a new attempt of an existing job
        job_id = args.job
        with connect_job() as conn:
            stage = foundation.job_show(conn, job_id)["stage"]
    elif args.verb in ("local", "submit"):
        if args.stage is None:
            raise CommandExit(int(ExitCode.USAGE), f"--stage is required: one of {', '.join(STAGE_NAMES)}")
        if args.run is None or args.scope is None:
            raise CommandExit(int(ExitCode.USAGE), "--run, --stage and --scope are required without --job")
        stage, stage_run = args.stage, _stage_run(args.stage)
        run = args.run
        with connect_job() as conn:
            job_id = foundation.create_job(conn, run, stage, args.scope, args.inputs,
                                           args.expects)
    else:
        job_id = args.job
        with connect_job() as conn:
            job = foundation.job_show(conn, job_id)
        run, stage = job["run"], job["stage"]
        stage_run = _stage_run(stage)
    if args.verb == "submit":
        try:
            with connect_job() as conn:
                settings = foundation.run_show(conn, foundation.job_show(conn, job_id)["run"])["settings"]
                spot = launch.spot(settings)
                batch_job = launch.submit(job_id, stage, job_definition=args.job_definition, conn=conn,
                                          memory_mib=launch.memory_mib(settings, stage),
                                          vcpus=launch.vcpus(settings, stage),
                                          environment_extra=launch.job_environment(settings),
                                          queue=args.job_queue,
                                          one_attempt=bool(spot) and args.job_queue == spot["queue"])
        except launch.LaunchError as exc:
            raise CommandExit(int(ExitCode.USAGE), f"job {job_id} recorded, not submitted: {exc}")
        _print_json({"job": job_id, "batch_job": batch_job})
        return int(ExitCode.SUCCESS)
    result = foundation.run_job(connect_job, job_id, root, stage_run, exit_code=exit_code, expiring_root=expiring)
    if stage == "packet" and result["published"] and result["group"] is not None:
        result["kafka"] = _send_own_set(connect_job, job_id)
    _print_json(result)
    if result["published"] and result["refusal"]:
        sys.stderr.write(f"rapidpipe job {args.verb}: job {job_id} published, binding refused: "
                         f"{result['refusal']}\n")
        if run_account.publication_failed(run, result):
            return int(ExitCode.FAILURE)
    return int(ExitCode.SUCCESS)


def _send_own_set(connect_job, job_id: int) -> dict:
    """A packet job's last act: its own official set to where its run's sets go
    (:func:`~rapidpipe.foundation.publish_kafka.route`: its version label's topic, or its run's
    ``[kafka]`` table's when it has no label).

    Returns :func:`~rapidpipe.foundation.publish_kafka.deliver`'s result (``silent`` for a run
    that sends nowhere, a candidate's, for which no producer is made; ``held``
    when the quality gate holds the set; ``already_sent`` or ``claimed`` when its image is
    another set's on that topic: nothing sent), or ``{"error": ...}``: a set this could not send stays unstamped for
    ``rapidpipe publish``, and the job, published and bound, still exits 0. In an
    environment without a cluster (``publish_kafka.NO_CLUSTER``) nothing is tried: a
    producer would spend 30 s of every packet job failing to reach one.
    """
    logger = logging.getLogger("rapidpipe.cli")
    logger.info("packet set %d published and bound; producing it to the topic", job_id)
    try:
        with connect_job() as conn:
            run = foundation.job_show(conn, job_id)["run"]
            where = publish_kafka.route(conn, run, None)       # before any endpoint is read: such a job is given none
            if where["why"]:
                logger.info("packet set %d: not sent (%s)", job_id, where["why"])
                return {"job": job_id, "silent": where["why"]}
            settings = foundation.run_show(conn, run)["settings"]
            endpoint = publish_kafka.endpoint(settings["kafka"])
            if endpoint["bootstrap_servers"] == publish_kafka.NO_CLUSTER:
                logger.info("packet set %d: this environment has no Kafka cluster; not sent", job_id)
                return {"no_cluster": True}
            producer = publish_kafka.producer(endpoint["bootstrap_servers"], endpoint["max_request_bytes"])
            try:
                return publish_kafka.deliver(conn, job_id, producer, endpoint["topic"])
            finally:
                producer.close(timeout=publish_kafka.ACK_TIMEOUT_S)
    except Exception as error:  # noqa: BLE001 - the sweep sends what this could not
        logger.exception("packet set %d: not produced (%s: %s); left unstamped for 'rapidpipe publish'",
                         job_id, type(error).__name__, error)
        return {"error": str(error)}


def _submit_item(connect_fn, run: int, settings: dict, item: dict, job_definition: str,
                 job_queue: str | None, client: Any = None) -> int:
    """Record a planned job and submit it to Batch as ``job run``, not waiting for it.

    Parameters
    ----------
    connect_fn : callable
        Returns a context manager yielding a connection.
    run : int
        The run the job is recorded under.
    settings : dict
        The run's settings body: the stage's memory, vCPUs and environment.
    item : dict
        ``{"stage", "scope", "inputs", "expects"}``, with ``queue`` when the loop sent it to Spot.
    job_definition : str
        The Batch job definition.
    job_queue : str or None
        The prompt queue, ``RAPIDPIPE_BATCH_JOB_QUEUE`` when ``None``.
    client : Batch client, optional
        The caller's, reused; a new one per submission when ``None``.

    Returns
    -------
    int
        The job's id.
    """
    with connect_fn() as conn:
        job_id = foundation.create_job(conn, run, item["stage"], item["scope"], item["inputs"], item["expects"])
        launch.submit(job_id, item["stage"], job_definition=job_definition, conn=conn,
                      memory_mib=launch.memory_mib(settings, item["stage"]),
                      vcpus=launch.vcpus(settings, item["stage"]),
                      environment_extra=launch.job_environment(settings),
                      queue=item.get("queue") or job_queue, one_attempt="queue" in item, client=client)
    return job_id


def _run_item_here(connect_fn, run: int, root: str, item: dict, expiring: str | None = None) -> int:
    """Record a planned job and run it in this process, as ``job local`` does; a failure is logged, not raised.

    Parameters
    ----------
    connect_fn : callable
        Returns a context manager yielding a connection.
    run : int
        The run the job is recorded under.
    root : str
        ``RAPIDPIPE_OUTPUTS_ROOT``.
    item : dict
        ``{"stage", "scope", "inputs", "expects"}``.
    expiring : str, optional
        ``RAPIDPIPE_EXPIRING_ROOT``.

    Returns
    -------
    int
        The job's id; its row says whether it published (a packet job, published and bound,
        has sent its own set) or failed.
    """
    logger = logging.getLogger("rapidpipe.cli")
    stage, stage_run = item["stage"], _stage_run(item["stage"])
    with connect_fn() as conn:
        job_id = foundation.create_job(conn, run, stage, item["scope"], item["inputs"], item["expects"])
    logger.info("job %d (%s %s): running here", job_id, stage, json.dumps(item["scope"], sort_keys=True))
    try:
        result = foundation.run_job(connect_fn, job_id, root, stage_run, exit_code=exit_code, expiring_root=expiring)
    except Exception as exc:  # noqa: BLE001 - the row is failed (run_job); the caller reads it
        logger.error("job %d (%s) failed, exit %d: %s; its key is held", job_id, stage, exit_code(exc),
                     failure_reason(exc))
        return job_id
    if stage == "packet" and result["published"] and result["group"] is not None:
        result["kafka"] = _send_own_set(connect_fn, job_id)
    if result["published"] and result["refusal"]:
        logger.error("job %d (%s) published, binding refused: %s", job_id, stage, result["refusal"])
    else:
        logger.info("job %d (%s) published, group %s", job_id, stage, result["group"])
    return job_id


def _reprocess(args: argparse.Namespace) -> int:
    def connect_reprocess():
        return connect(application_name="rapidpipe-reprocess")

    here = args.local or args.dry_run
    if not here and not args.job_definition:
        raise CommandExit(int(ExitCode.USAGE), "--job-definition is required without --local or --dry-run")
    if here and args.job_queue:
        raise CommandExit(int(ExitCode.USAGE), "--job-queue names a Batch queue: not with --local or --dry-run")
    terms = [f"--{term}" for term in (*_FILE_TERMS, "mjd", "dates") if getattr(args, term) != "all"]
    if (args.stem is None) == (not terms):
        raise CommandExit(int(ExitCode.USAGE), f"--stem and {', '.join(terms)} name the files two ways: give one"
                          if terms else "name the file with --stem or the files with a selection term")
    root = os.environ.get("RAPIDPIPE_OUTPUTS_ROOT")
    if args.local and not root:
        raise CommandExit(int(ExitCode.USAGE), "RAPIDPIPE_OUTPUTS_ROOT is not set")
    expiring = _expiring_root(root) if args.local else None
    logger = logging.getLogger("rapidpipe.cli")
    with connect_reprocess() as conn:
        settings = foundation.run_show(conn, args.run)["settings"]
    submit = wait = None                # a dry run records nothing; --local runs each job to its end
    if args.local:
        def submit(item: dict) -> int:
            return _run_item_here(connect_reprocess, args.run, root, item, expiring)
    elif not args.dry_run:
        batch = launch.batch_client()

        def submit(item: dict) -> int:
            job_id = _submit_item(connect_reprocess, args.run, settings, item, args.job_definition, args.job_queue)
            logger.info("job %d (%s): submitted", job_id, item["stage"])
            return job_id

        def wait(jobs: list[int]) -> None:
            loop.wait(connect_reprocess, jobs, batch, args.timeout, args.interval)
    if terms:
        return _reprocess_selection(args, connect_reprocess, _selection(args, settings.get("intake", {})), submit, wait)
    execute = None
    if submit is not None:
        def execute(item: dict) -> int:
            job_id = submit(item)
            if wait is not None:
                wait([job_id])
            return job_id
    result = reprocess.reprocess(connect_reprocess, args.run, args.stem, execute,
                                 skip_intake=args.skip_intake, dry_run=args.dry_run)
    _print_json(result)
    if args.dry_run or result["complete"]:
        return int(ExitCode.SUCCESS)
    last = result["jobs"][-1]
    if result["incomplete"]:
        sys.stderr.write(f"rapidpipe reprocess: {last['stage']} job {last['job']} had not ended after "
                         f"{args.timeout:g} s; it is left {last['state']} and nothing after it was recorded\n")
        return int(ExitCode.INCOMPLETE)
    why = f"binding refused: {last['refusal']}" if last["state"] == "published" else last["state"]
    sys.stderr.write(f"rapidpipe reprocess: {last['stage']} job {last['job']} {why}; "
                     "nothing after it was recorded\n")
    return int(ExitCode.FAILURE)


def _reprocess_selection(args: argparse.Namespace, connect_fn, selection: loop.Selection, submit, wait) -> int:
    """``reprocess`` with a selection: print the result, exit 1 when a file failed, was refused or not
    started, 2 when none did but one had a job not ended (``rapidpipe.foundation.reprocess.reprocess_selection``)."""
    result = reprocess.reprocess_selection(connect_fn, args.run, selection, submit, wait,
                                           skip_intake=args.skip_intake, dry_run=args.dry_run)
    _print_json(result)
    if args.dry_run or result["complete"]:
        return int(ExitCode.SUCCESS)
    outcomes = collections.Counter(f["outcome"] for f in result["files"])
    outcomes["not started"] = len(result["not_started"])
    sys.stderr.write("rapidpipe reprocess: " + ", ".join(f"{n} {o}" for o, n in sorted(outcomes.items()) if n)
                     + f" of {len(result['files']) + len(result['not_started'])} files\n")
    stopped = outcomes["failed"] + outcomes["binding refused"] + outcomes["not started"]
    return int(ExitCode.FAILURE if stopped else ExitCode.INCOMPLETE)


def _print_json(value: Any) -> None:
    print(json.dumps(value, indent=2, sort_keys=True, default=str))


def _publish(args: argparse.Namespace) -> int:
    settings = _read(args.settings, "settings").get("kafka")
    if not isinstance(settings, dict):
        raise CommandExit(int(ExitCode.USAGE), f"the settings file {args.settings} has no [kafka] table")
    if (args.dataset is None) != (args.topic is None):
        raise CommandExit(int(ExitCode.USAGE), "--dataset and --topic go together: a run's sets go to the "
                                               "topic its settings name, a dataset's copy to the one named here")
    endpoint = publish_kafka.endpoint(settings)
    if endpoint["bootstrap_servers"] == publish_kafka.NO_CLUSTER:
        raise CommandExit(int(ExitCode.USAGE), "this environment has no Kafka cluster: nothing to publish to")
    producer = publish_kafka.producer(endpoint["bootstrap_servers"], endpoint["max_request_bytes"])

    def connection():
        return connect(application_name="rapidpipe-publish")
    try:
        if args.dataset is not None:
            result = publish_kafka.copy(connection, args.dataset, producer, args.topic)
        else:
            result = publish_kafka.publish(connection, args.run, producer, endpoint["topic"],
                                           batch_client=launch.batch_client)
    finally:
        producer.close(timeout=publish_kafka.ACK_TIMEOUT_S)
    _print_json({**result, "max_request_bytes": endpoint["max_request_bytes"]})
    return int(ExitCode.SUCCESS)


def _loop(args: argparse.Namespace) -> int:
    def connect_loop():
        return connect(application_name="rapidpipe-loop")

    here = args.local or args.dry_run
    if not here and not args.job_definition:
        raise CommandExit(int(ExitCode.USAGE), "--job-definition is required without --local or --dry-run")
    if here and args.job_queue:
        raise CommandExit(int(ExitCode.USAGE), "--job-queue names a Batch queue: not with --local or --dry-run")
    root = os.environ.get("RAPIDPIPE_OUTPUTS_ROOT")
    if args.local and not root:
        raise CommandExit(int(ExitCode.USAGE), "RAPIDPIPE_OUTPUTS_ROOT is not set")
    expiring = _expiring_root(root) if args.local else None
    once = args.once or args.dry_run or args.stage is not None
    with connect_loop() as conn:
        run = foundation.run_show(conn, args.run)
    if run.get("stopped") is not None:  # before anything is listed, planned or submitted
        raise foundation.Stopped(stopped_message(args.run, run["stopped"], run["stopped_by"], run["stopped_why"]))
    settings = run["settings"]
    intake = settings["intake"]
    selection = _selection(args, intake)
    s3 = storage.s3_client(unsigned=bool(intake.get("unsigned")))
    if args.dry_run:
        stems = loop.list_stems(s3, intake["source_root"], selection)
        plan = loop.dry_run(connect_loop, args.run, selection, stems, args.max_intake, args.stage)
        _print_json(plan)
        if plan["admitted"] == 0:
            raise CommandExit(int(ExitCode.USAGE), _nothing_admitted(args, intake, selection, s3))
        return int(ExitCode.SUCCESS)
    batch = None if args.local else launch.batch_client()
    spot = None if args.local else launch.spot(settings)

    def submit(item: dict) -> int:
        return _submit_item(connect_submit, args.run, settings, item, args.job_definition, args.job_queue, batch)

    held = []

    def connect_submit():   # a pass's submissions share one connection: opened at its first, closed with the pass
        if not held:
            held.append(passing.enter_context(connect_loop()))
        return contextlib.nullcontext(held[0])

    def submit_local(item: dict) -> int:      # job local's path: record, run here, publish
        return _run_item_here(connect_loop, args.run, root, item, expiring)

    def rerun(job_id: int, stage: str) -> None:          # always the prompt queue
        with connect_loop() as conn:
            launch.submit(job_id, stage, job_definition=args.job_definition, conn=conn,
                          memory_mib=launch.memory_mib(settings, stage), vcpus=launch.vcpus(settings, stage),
                          name_suffix=loop.RERUN_SUFFIX,
                          environment_extra=launch.job_environment(settings), queue=args.job_queue)

    def unsent_sets() -> list[dict]:      # --local only: on Batch the gate is asked off the submission path
        with connect_loop() as conn:
            due = publish_kafka.unpublished_sets(conn, args.run)
            found = gate.decide_all(conn, due, settings.get("gate"))
            answers = [{"job": job, **found[job]} if job in found
                       else {"job": job, **gate.decide(conn, job, settings.get("gate"))} for job in due]
        return [{k: a[k] for k in ("job", "difference_job", "metric", "value", "bound", "reason", "send")}
                for a in answers]

    asked = threading.Event()               # SIGUSR1: drain on request (rapidpipe.foundation.loop)
    if not once:
        signal.signal(signal.SIGUSR1, lambda signum, frame: asked.set())
    first = True
    while True:
        started = time.monotonic()
        stems = loop.list_stems(s3, intake["source_root"], selection)
        if args.local:                  # no Batch, no rerun
            summary = loop.run_pass(connect_loop, args.run, selection, stems, submit_local,
                                    args.max_intake, unsent_sets=unsent_sets, stage=args.stage, queue="local",
                                    draining=asked.is_set)
        else:
            with contextlib.ExitStack() as passing:
                held.clear()
                summary = loop.run_pass(connect_loop, args.run, selection, stems, submit,
                                        args.max_intake, batch, rerun, spot=spot, stage=args.stage,
                                        draining=asked.is_set)
        summary["seconds"] = round(time.monotonic() - started, 1)
        summary["at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        print(json.dumps(summary, sort_keys=True), flush=True)
        if first and summary["admitted"] == 0:      # a later pass admitting nothing new is the drain
            raise CommandExit(int(ExitCode.USAGE), _nothing_admitted(args, intake, selection, s3))
        first = False
        if once or summary["drained"]:
            if summary["failed"]:
                sys.stderr.write(f"rapidpipe loop: failed or refused jobs of run {args.run}: "
                                 f"{', '.join(str(f['job']) for f in summary['failed'])}\n")
            code = int(ExitCode.FAILURE if summary["failed"] else ExitCode.SUCCESS)
            if summary.get("draining"):
                left = summary["left"]
                sys.stderr.write(f"rapidpipe loop: run {args.run} drained on request; left unsubmitted: "
                                 f"{left['intake']} stems not taken in, {left['psf']} psf, "
                                 f"{left['reference']} reference and {left['difference']} difference jobs\n")
                code = int(ExitCode.FAILURE if summary["failed"] else ExitCode.INCOMPLETE)
            if summary["drained"]:          # the loop's exit code stays its own
                _print_account(connect_loop, args.run)
            return code
        if not args.local:              # locally nothing is pending between passes: the next starts at once
            time.sleep(max(0.0, args.interval - (time.monotonic() - started)))


def _print_account(connect_fn, run: int) -> None:
    """A drained loop's last stdout line: ``{"account": ...}``, the run's account as ``run account`` gives it.

    The account never changes the loop: if it cannot be read, for any reason, one stderr line says
    so and why, and the loop exits with its own code.
    """
    try:
        with connect_fn() as conn:
            report = run_account.account(conn, run)
    except Exception as error:  # noqa: BLE001 - the loop's outcome is its own, whatever the account met
        sys.stderr.write(f"rapidpipe loop: run {run}'s account could not be read ({type(error).__name__}: "
                         f"{error}); 'rapidpipe run account --run {run}' asks again\n")
        return
    print(json.dumps({"account": report}, sort_keys=True, default=str), flush=True)


def _nothing_admitted(args: argparse.Namespace, intake: dict, selection: loop.Selection, s3: Any) -> str:
    """Why the first pass admitted no file: the term, or terms, that admit none under the source root.

    The root is listed once more, for every filter, and each term that is not ``all`` is counted
    alone (:meth:`~rapidpipe.foundation.loop.Selection.admitted_by_term`). A term that admits no
    file by itself is named; when each admits some and no file passes them all, the terms are
    named together with their counts; a root holding no file of the run's reader is named itself.
    """
    root = intake["source_root"]
    everything = loop.list_stems(s3, root, dataclasses.replace(selection, filters=None))
    readable, counts = selection.admitted_by_term(everything)
    if readable == 0:
        return f"the first pass found no {selection.reader} file under {root}"
    given = {term: f"--{term} {getattr(args, term)}" for term in _FILE_TERMS if term in counts}
    empty = [given[term] for term in given if counts[term] == 0]
    if empty:
        return (f"{' and '.join(empty)} admit{'s' if len(empty) == 1 else ''} none of the "
                f"{readable} files under {root}")
    return (f"no file under {root} is admitted by every term: "
            + ", ".join(f"{given[term]} admits {counts[term]}" for term in given) + f", of {readable} files")


def _foundation_command(args: argparse.Namespace) -> int:
    command = (args.command, getattr(args, "verb", None))
    if command == ("run", "create"):
        who, revision = _who(args), _revision(args)
        try:
            settings, record = layers.resolve(args.settings, args.overlay, args.sets)
        except layers.LayerError as exc:
            raise CommandExit(int(ExitCode.USAGE), str(exc)) from exc
        with connect(application_name="rapidpipe-run-create") as conn:
            print(foundation.create_run(conn, who, args.why, revision, settings,
                                        args.survey, args.dataset, layers=record))
    elif command == ("run", "show"):
        with connect(application_name="rapidpipe-run-show") as conn:
            run = foundation.run_show(conn, args.id)
        if args.toml is None:
            _print_json(run)
        else:
            try:
                args.toml.write_text(layers.to_toml(run["settings"]))
            except (OSError, layers.LayerError) as exc:
                raise CommandExit(int(ExitCode.USAGE),
                                  f"run {args.id}'s settings not written to {args.toml}: {exc}") from exc
    elif command == ("run", "diff"):
        layered = args.settings is not None or args.overlay is not None or args.sets
        if args.other is not None and layered:
            raise CommandExit(int(ExitCode.USAGE), "give OTHER or the layers (--settings, --overlay, --set), not both")
        if args.other is None:
            try:
                right, _ = layers.resolve(args.settings or _SHIPPED_SETTINGS, args.overlay, args.sets)
            except layers.LayerError as exc:
                raise CommandExit(int(ExitCode.USAGE), str(exc)) from exc
        with connect(application_name="rapidpipe-run-diff") as conn:
            left = foundation.run_show(conn, args.run)["settings"]
            if args.other is not None:
                right = foundation.run_show(conn, args.other)["settings"]
        lines = layers.differences(left, right)
        for line in lines:
            print(line)
        return int(ExitCode.FAILURE) if lines else int(ExitCode.SUCCESS)
    elif command == ("run", "stop"):
        who = _who(args)
        with connect(application_name="rapidpipe-run-stop") as conn:
            _print_json(run_stop.stop(conn, args.run, who, args.why, launch.batch_client))
    elif command == ("run", "account"):
        with connect(application_name="rapidpipe-run-account") as conn:
            report = run_account.account(conn, args.run)
        _print_json(report)
        return run_account.exit_status(report)
    elif command == ("run", "cleanup"):
        root = os.environ.get("RAPIDPIPE_OUTPUTS_ROOT")
        if not root:
            raise CommandExit(int(ExitCode.USAGE), "RAPIDPIPE_OUTPUTS_ROOT is not set")
        result = run_stop.cleanup(lambda: connect(application_name="rapidpipe-run-cleanup"), args.run, root,
                                  launch.batch_client, delete=args.delete)
        _print_json(result)
        if result.get("kept") or result.get("failed"):
            sys.stderr.write(f"rapidpipe run cleanup: run {args.run}: {len(result['kept'])} attempts kept and "
                             f"{len(result['failed'])} files not removed, named above\n")
            return int(ExitCode.FAILURE)
    elif command in (("job", "local"), ("job", "run"), ("job", "submit")):
        return _run_job(args)
    elif command == ("job", "wait"):
        result = loop.wait(lambda: connect(application_name="rapidpipe-job-wait"), args.jobs,
                           launch.batch_client(), args.timeout, args.interval)
        _print_json(result)
        if not result["ended"]:
            return int(ExitCode.INCOMPLETE)
        with connect(application_name="rapidpipe-job-wait") as conn:
            failures = run_account.failures(conn, result["states"])
        for job_id, refusal in failures.items():
            why = "published, binding refused" if result["states"][job_id] == "published" else "failed"
            sys.stderr.write(f"rapidpipe job wait: job {job_id} {why}: {refusal or 'no reason recorded'}\n")
        return int(ExitCode.FAILURE if failures else ExitCode.SUCCESS)
    elif command == ("job", "show"):
        with connect(application_name="rapidpipe-job-show") as conn:
            _print_json(foundation.job_show(conn, args.id))
    elif args.command == "publish":
        return _publish(args)
    elif args.command == "loop":
        return _loop(args)
    elif args.command == "reprocess":
        return _reprocess(args)
    elif command == ("exposure", "id"):
        with connect(application_name="rapidpipe-exposure-id") as conn:
            print(loop.exposure_ids(conn, args.dataset, [args.name])[args.name])
    elif command == ("dataset", "create"):
        if args.injected is not None:
            from rapidpipe.science.injection.catalogue import versions
            if args.injected not in versions():
                raise CommandExit(int(ExitCode.USAGE), f"there is no catalogue version {args.injected!r}: --injected takes"
                                                       f" {', '.join(versions())}")
        with connect(application_name="rapidpipe-dataset-create") as conn:
            print(foundation.create_dataset(conn, args.name, args.description, args.injected))
    elif command == ("dataset", "list"):
        with connect(application_name="rapidpipe-dataset-list") as conn:
            _print_json(foundation.list_datasets(conn))
    elif command == ("official", "change"):
        group = _read(args.group, "group")
        if not isinstance(group, list) or not all(isinstance(item, dict) for item in group):
            raise CommandExit(int(ExitCode.USAGE), f"the group file {args.group} is not a list of items")
        who = _who(args)
        with connect(application_name="rapidpipe-official-change") as conn:
            print(foundation.change(conn, group, who, args.why))
    elif command == ("official", "undo"):
        who = _who(args)
        with connect(application_name="rapidpipe-official-undo") as conn:
            print(foundation.undo(conn, args.group_id, who, args.why))
    else:
        args.group_parser.print_help(sys.stderr)
        return int(ExitCode.USAGE)
    return int(ExitCode.SUCCESS)


def exit_code(exc: BaseException) -> int:
    """The exit code of a failure, the one classification: the process's and a failed job row's.

    A :class:`CommandExit`'s own code; a refused change 1; a missing run, job
    or group (the foundation's :class:`~rapidpipe.foundation.NotFound`) and a
    database configuration error 64, while any other ``KeyError`` or
    ``IndexError`` is a bug and takes the 70 path with its traceback; a
    transient failure 75, so Batch repeats the job: the database unavailable,
    ``psycopg2.OperationalError`` mid-query, or a storage or AWS error
    :func:`rapidpipe.products.storage.is_transient` names (a connection
    error, a timeout, throttling, HTTP 503); anything else 70.
    """
    if isinstance(exc, CommandExit):
        return exc.code
    if isinstance(exc, foundation.Refused):
        return int(ExitCode.FAILURE)
    if isinstance(exc, (foundation.NotFound, ConnectionConfigError)):
        return int(ExitCode.USAGE)
    if isinstance(exc, (ConnectionUnavailable, psycopg2.OperationalError)) or storage.is_transient(exc):
        return int(ExitCode.TRANSIENT_FAILURE)
    return int(ExitCode.STAGE_ERROR)


def main(argv: Sequence[str] | None = None) -> int:
    # Configures Python's root logger with the same UTC line shape a stage
    # invocation uses, before argparse sees argv, so an invalid
    # RAPIDPIPE_LOG_LEVEL is a usage error (exit 64).
    try:
        rapidpipe_log.configure_root()
    except ValueError as exc:
        sys.stderr.write(
            f"rapidpipe: invalid {rapidpipe_log.LEVEL_ENV_VAR}: {exc}\n")
        return int(ExitCode.USAGE)
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else sys.argv[1:])
    where = " ".join(filter(None, (args.command, getattr(args, "verb", None))))

    # The classified-error boundary (exit_code): a named stop prints its
    # message; a transient or unexpected exception is logged with its
    # traceback and exits 75 or 70. SystemExit and KeyboardInterrupt are not
    # Exception subclasses and pass through.
    try:
        if args.command == "vpo":
            return vpo.command(args)
        if args.command == "inject":
            return inject.command(args)
        if args.command in ("run", "job", "official", "publish", "loop", "reprocess", "exposure", "dataset"):
            return _foundation_command(args)
    except Exception as exc:  # noqa: BLE001 - the classified-error boundary
        code = exit_code(exc)
        if isinstance(exc, CommandExit):
            sys.stderr.write(f"rapidpipe {where}: {exc}\n")
        elif isinstance(exc, foundation.Refused):
            sys.stderr.write(f"rapidpipe {where}: refused: {exc}\n")
        elif isinstance(exc, ConnectionConfigError):
            sys.stderr.write(f"rapidpipe {where}: database configuration error: {exc}\n")
        elif isinstance(exc, ConnectionUnavailable):
            sys.stderr.write(f"rapidpipe {where}: database unavailable: {exc}\n")
        elif isinstance(exc, foundation.NotFound):
            sys.stderr.write(f"rapidpipe {where}: {exc}\n")
        else:
            logging.getLogger("rapidpipe.cli").exception(
                "rapidpipe %s: %s error", where, "transient" if code == ExitCode.TRANSIENT_FAILURE else "unexpected")
        return code

    parser.print_help()
    return int(ExitCode.SUCCESS) if args.command is None else int(ExitCode.USAGE)


if __name__ == "__main__":
    sys.exit(main())
