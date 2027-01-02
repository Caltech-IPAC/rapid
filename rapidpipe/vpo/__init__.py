"""The VPO: RAPID's regular operations as a group of small duties of one shape.

A duty keeps one thing up to date. Each is one function that looks at what is recorded, works
off the difference, and returns; run twice with nothing changed outside, the second pass does
nothing. Duties never call each other: one's output is recorded, and the next works off what is
recorded and not yet done. So any one can be run, paused or replaced alone.

Every duty looks the same from outside:

- a name, the same in the command, its state, its log line and its alarm;
- a group: ``supply`` (what comes from outside), ``plan`` (what should run), ``deliver`` (what
  goes out) or ``watch`` (what people see);
- one command, ``rapidpipe vpo run <duty>``, which makes one pass and prints one line of JSON:
  ``duty``, ``at``, ``seconds``, ``state`` (``ok``, ``paused``, ``failed`` or ``dry``), ``did``
  (what the pass changed), and ``error`` when it failed;
- a pause that is a recorded state, not a stopped timer: a paused duty's pass does no work and
  says so, with who paused it, when and why.

A duty is named for what it keeps up to date, in whole lowercase words joined by hyphens: never
an abbreviation, and never the name of a command it calls, which its row's text names instead.
``fetch`` alone names its action and not what it keeps.

Every duty reports a backlog where one has meaning: ``backlog``, the number of things known to be
outstanding, and ``oldest_hours``, the age of the oldest of them, in its pass line and in ``vpo
status``. Each row's ``backlog`` text defines it, or says why a backlog has no meaning for that
duty. How long since the last pass that worked is the duty's freshness, shown under that name,
and is not a backlog.

Every pass that looked says what the duty is failing on, as ``failing`` in its line's ``did`` and
apart from the backlog in ``vpo status``: how many things, and the commonest reasons, a line each
(:mod:`rapidpipe.vpo.failing`), empty when nothing is. A pass is ``ok`` with things failing: it did
its work, and they are what is left of it.

Everything about a duty is here: the rows of :data:`DUTIES` give each one's name, group, what it
keeps, its backlog, how often it runs (an interval, or a day at an hour of UTC) and its work. The deployment knows no duty by name. It asks
``rapidpipe vpo due`` every minute and starts each duty named as its own unit, so duties cannot
overlap themselves or hold each other up; which groups an environment runs is the one fact it
supplies (``--groups`` or ``RAPIDPIPE_VPO_GROUPS``). The same call says which duties need
attention: one that has gone three of its intervals, or the time its row gives, without a pass that worked.
A pass that fails is tried again an interval later and tells nobody until then, since most failures are a
source that is briefly down. That list is all the deployment's alarm reads. A paused duty is
neither due nor in need of attention.

Nine duties are built. Six are in ``supply``: ``schedule``, the SOC's site; ``catalogue``, MAST's
rows of what is delivered, apart from it so that a slow site never delays the check for new L2; ``fetch``, which works off what the
catalogue records; ``injected-copies``, which works off what is admitted at a label that names a version of the
synthetic catalogue; and the two daily duties, ``solar-system`` and ``calibration``, which do the work
of the catalog store's commands ``ingest-ss`` and ``sync-crds``. One is in ``watch``: ``injected-score``, which scores
each pair of images of a label with an injected side as ``products`` records that both have ended. Two are in ``plan``: ``arrivals``, the record
of every delivered version with its mark, process or hold, which works off what ``catalogue`` and
``fetch`` record; and ``products``, which works off
that record and takes each arrival marked process to finished products at the current version
through the pipeline's planner. A daily duty is due at its hour, and
a duty first seen is due at its next hour, not at once, so its first pass is the scheduled one.
"""

from __future__ import annotations

import datetime
import json
import time
from dataclasses import dataclass
from typing import Any, Callable

from rapidpipe.vpo import arrivals, calibration, catalogue, fetch, injected_copies, injected_score, products, schedule, solar_system
from rapidpipe.vpo.store import Store

GROUPS = ("supply", "plan", "deliver", "watch")


@dataclass(frozen=True)
class Duty:
    name: str
    group: str
    keeps: str                               # what it keeps up to date, one sentence
    every: int                               # seconds from one pass's start to the next
    work: Callable[[Store, bool], dict]      # one pass; ``dry`` says what it would do and changes nothing
    backlog: str = ""                        # what its backlog counts, or why it has none
    at: str | None = None                    # HH:MM UTC: a daily duty's hour (``every`` is then a day)
    attention: int | None = None             # seconds without a pass that worked before it needs attention; None: three intervals

    @property
    def patience(self) -> int:
        return 3 * self.every if self.attention is None else self.attention


DAILY = 27 * 3600     # a daily duty's attention: a pass missed or failed is noticed three hours after its hour

POLLED = 3 * 3600     # a duty that asks an outside source every few minutes: a short outage tells nobody

DUTIES = {d.name: d for d in (
    Duty("schedule", "supply", "what the SOC's program-information site says is planned and done: every program's page, "
         "segment table and APT file, each distinct content kept once", 3600, schedule.work,
         "none: each pass copies what the site says at that moment, so nothing is known to be outstanding between "
         "passes; how current the copy is, is its freshness"),
    # catalogue and fetch every 300 s: with hourly passes a new file waits 31 minutes at the median to be listed and
    # 19 more to be kept (measured 2026-12-29). A pass of catalogue takes a minute or two, nearly all of it the search answering.
    Duty("catalogue", "supply", "the L2 the SOC has delivered: MAST's row for each exposure and detector, every version "
         "seen; once a day it asks for every row, not the last days' alone", 300, catalogue.work,
         "none: each pass copies what the search says at that moment, so nothing is known to be "
         "outstanding between passes; how current the catalogue is, is its freshness", attention=POLLED),
    Duty("fetch", "supply", "RAPID's own copy of delivered L2: the SOC's ASDF, unchanged, for each version the catalogue lists "
         "and a selection takes, kept put-once beside the catalogue's store and recorded; one that failed is tried again an hour later", 300, fetch.work,
         "the versions the selections take that are neither kept nor missing at source, failing ones included; "
         "the oldest's age from when the catalogue first saw it", attention=POLLED),
    Duty("solar-system", "supply", "each day's solar-system catalogue: JPL's orbits propagated to the day's noon, written "
         "once under the catalogs bucket's ss/ (the command ingest-ss, whose work it calls); JPL is asked at most once a day",
         86400, solar_system.work,
         "today's catalogue once its hour has come and it is not written: 1 or 0, aged from the hour; past days are "
         "never written, so nothing older is outstanding", solar_system.AT, DAILY),
    Duty("calibration", "supply", "the calibration reference files the pipeline reads (ePSF, pixel area, distortion, "
         "photom) that the operational CRDS context names, copied once under the catalogs bucket's crds/ "
         "(the command sync-crds, whose work it calls)", 86400, calibration.work,
         "the files the operational context names that the store lacks after the pass (for a dry pass, those it would "
         "copy); their age is not known, since CRDS records no time a file joined a context", calibration.AT, DAILY),
    Duty("injected-copies", "supply", "an injected copy, with its truth, of every arrival admitted at a label that names a version of "
         "the synthetic catalogue: the kept copy with that version's sources rendered in, each part of the sky drawn on the first "
         "frame taken that covers it, one render a copy on Batch (the command inject), written once under the store "
         "other-kept's injected/<version>/; a render that failed is submitted again an hour later", 300, injected_copies.work,
         "the arrivals owed a copy and not yet recorded with one, those rendering, failing or waiting for a source "
         "catalogue included; the oldest's age from its admission", attention=POLLED),
    # arrivals every 300 s: a kept copy waits 40 minutes on average for an hourly pass
    # (measured 2026-12-22), and a pass takes 4 s. It may run while a fetch pass does: the
    # fetch record is written a row a version, so a pass reads the copies kept so far and the next the rest.
    Duty("arrivals", "plan", "the record of every delivered L2 version the catalogue lists, one row each in the "
         "pipeline database's arrivals table, with its kept copy and its mark, process or hold, set by a named, "
         "dated rule of vpo-arrivals.toml or the environment's own", 300, arrivals.work,
         "the catalogue's L2 deliveries not yet in the record plus the recorded rows whose mark is to be set again "
         "(their kept copy appeared or their rule changed): what a dry pass would write, zero after a pass that "
         "worked; the oldest's age from its first sight"),
    # products at every question (TICK): an image takes about four passes (admission and intake, then difference,
    # then packet, then finished) and under a replay each step of observing time as many, so the interval is most of
    # the wait. A pass with nothing to submit takes 11.7 s on production's label (80 passes to 2027-01-02). One that
    # submits thousands takes minutes (up to 488 s beside v3): it is not overlapped, a duty being one unit on its host
    # and a pass holding the record's lock, and the next starts at the question after it ends. Attention as at 300 s:
    # three intervals of 60 s would be passed by one long pass.
    Duty("products", "plan", "every arrival marked process taken to finished products at the current version of the "
         "processing: admitted from the arrivals record, at most a bound a pass, submitted by the pipeline's own "
         "planner under a ceiling on outstanding jobs, then the arrivals a person approved for the candidate version, a job failed for a passing cause submitted once more, each "
         "image's state and times in the admissions table", 60,
         products.work,
         "the arrivals eligible at the current version (marked process, or approved for it) still to be worked: "
         "not yet admitted, admitted, waiting on a reference, working, or failed and owed another try; the oldest's "
         "age from its first sight. Failed images nothing will retry are counted apart, as not_retried", attention=900),
    # injected-score every 300 s: no work waits for a score, which follows an image's end in the products duty's record.
    Duty("injected-score", "watch", "the score of each pair of images of a label that has an injected side, one arrival as "
         "delivered and from its injected copy: what became of every synthetic source the image covers, and the delivered "
         "image's alerts, in the pipeline database's pair_scores and opportunity_scores tables; a pair is scored once both "
         "sides have ended, finished, failed or not searched, and again when a side tried again ends (the command vpo score prints a label's)", 300,
         injected_score.work,
         "the pairs whose two sides have ended and that have no score, or one older than either side's end; the oldest's "
         "age from its later side's end"),
)}


STAMP = "%Y-%m-%dT%H:%M:%SZ"
TICK = 60       # seconds between the deployment's questions (``vpo due``)


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime(STAMP)


def _age(stamp: str, now: str) -> float:
    return (datetime.datetime.strptime(now, STAMP) - datetime.datetime.strptime(stamp, STAMP)).total_seconds()


def state(store: Store, name: str) -> dict:
    """A duty's recorded state: ``pause`` (who, at, why) or None, and ``last``, its last pass's line."""
    raw = store.get(f"vpo/{name}.json")
    return json.loads(raw) if raw else {"pause": None, "last": None}


def next_due(store: Store, duty: Duty, now: str | None = None) -> str:
    """When ``duty``'s next pass is due: an interval after its last pass (now, for a new one), or
    for a daily duty its first hour after its last pass, or after it was first seen. A pass starts
    some seconds after the question that found it due, so the interval is counted half a tick
    short: the question asked an interval after that one finds the next pass due, not the one after."""
    now, recorded = now or _now(), state(store, duty.name)
    last = recorded["last"]
    if duty.at is None:
        if last is None:
            return now
        return (datetime.datetime.strptime(last["at"], STAMP) + datetime.timedelta(seconds=duty.every - TICK // 2)).strftime(STAMP)
    since = datetime.datetime.strptime(last["at"] if last else recorded.get("seen") or now, STAMP)
    hour, minute = map(int, duty.at.split(":"))
    slot = since.replace(hour=hour, minute=minute, second=0)
    return (slot if slot > since else slot + datetime.timedelta(days=1)).strftime(STAMP)


def health(store: Store, duty: Duty, now: str | None = None) -> tuple[str, bool]:
    """A duty's condition and whether a pass is due: ``paused``, ``new`` (no pass yet), ``ok``,
    ``failed`` (its last pass, to be tried again when next due) or ``overdue`` (its
    ``patience`` gone since a pass that worked, or since the duty was first seen)."""
    now, recorded = now or _now(), state(store, duty.name)
    if recorded["pause"]:
        return "paused", False
    last = recorded["last"]
    worked = recorded.get("worked") or recorded.get("seen")
    if worked and _age(worked, now) > duty.patience:
        condition = "overdue"
    else:
        condition = "new" if last is None else last["state"]
    return condition, next_due(store, duty, now) <= now


def due(store: Store, groups: list[str], now: str | None = None) -> dict:
    """What the deployment asks every minute: the duties of ``groups`` to start now, and those that
    need attention. A duty seen for the first time is stamped, whatever its state already holds (a
    pause, say), so a daily one has an hour to be due at and one that never passes shows."""
    now = now or _now()
    line: dict[str, Any] = {"at": now, "groups": groups, "due": [], "attention": [], "paused": []}
    for duty in DUTIES.values():
        if duty.group not in groups:
            continue
        if "seen" not in state(store, duty.name):
            _record(store, duty.name, seen=now)
        condition, is_due = health(store, duty, now)
        if is_due:
            line["due"].append(duty.name)
        if condition == "overdue":
            line["attention"].append(duty.name)
        if condition == "paused":
            line["paused"].append(duty.name)
    return line


def _record(store: Store, name: str, **change: Any) -> None:
    store.put(f"vpo/{name}.json", json.dumps({**state(store, name), **change}, indent=1).encode())


def pause(store: Store, name: str, who: str, why: str) -> None:
    _record(store, name, pause={"who": who, "at": _now(), "why": why})


def resume(store: Store, name: str) -> None:
    _record(store, name, pause=None)


def run_pass(store: Store, duty: Duty, dry: bool = False, **how: Any) -> dict:
    """One pass of ``duty``: its line. ``how`` goes to its work (``full``, the catalogue's). A pass that worked or failed is recorded as the duty's last; a
    dry pass, failed or not, or a paused one is not, so the last work done stays on show while a duty is paused."""
    started, line = time.monotonic(), {"duty": duty.name, "at": _now()}
    paused = state(store, duty.name)["pause"]
    if paused and not dry:
        line.update(state="paused", paused=paused)
    else:
        try:
            line.update(state="dry" if dry else "ok", did=duty.work(store, dry, **how))
        except Exception as exc:  # a pass reports its failure; the command's exit status tells the deployment
            line.update(state="failed", error=(str(exc).strip() or type(exc).__name__).splitlines()[0])
    line["seconds"] = round(time.monotonic() - started, 1)
    if dry:
        return line
    if line["state"] == "ok":
        _record(store, duty.name, last=line, worked=line["at"])
    elif line["state"] == "failed":
        recorded = state(store, duty.name)  # a duty first run by hand is first seen now
        _record(store, duty.name, last=line, seen=recorded.get("seen") or line["at"])
    return line
