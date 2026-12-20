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

Everything about a duty is here: the rows of :data:`DUTIES` give each one's name, group, what it
keeps, how often it runs and its work. The deployment knows no duty by name. It asks
``rapidpipe vpo due`` every minute and starts each duty named as its own unit, so duties cannot
overlap themselves or hold each other up; which groups an environment runs is the one fact it
supplies (``--groups`` or ``RAPIDPIPE_VPO_GROUPS``). The same call says which duties need
attention: one that has gone three of its intervals without a pass that worked. A pass that
fails is tried again an interval later and tells nobody until then, since most failures are a
source that is briefly down. That list is all the deployment's alarm reads. A paused duty is
neither due nor in need of attention.

(``rapidpipe vpo run --hold`` with no duty is the older resident command, which the deployment's
service still starts; it is to be replaced by scheduled duties.)

Two duties are built: ``catalogue`` and ``fetch``, which works off what the catalogue records.
"""

from __future__ import annotations

import datetime
import json
import time
from dataclasses import dataclass
from typing import Any, Callable

from rapidpipe.vpo import catalogue, fetch
from rapidpipe.vpo.store import Store

GROUPS = ("supply", "plan", "deliver", "watch")


@dataclass(frozen=True)
class Duty:
    name: str
    group: str
    keeps: str                               # what it keeps up to date, one sentence
    every: int                               # seconds from one pass's start to the next
    work: Callable[[Store, bool], dict]      # one pass; ``dry`` says what it would do and changes nothing


DUTIES = {d.name: d for d in (
    Duty("catalogue", "supply", "what the SOC says exists: every program, segment and APT file of its site, and MAST's row "
         "for each exposure and detector, every version seen", 3600, catalogue.work),
    Duty("fetch", "supply", "RAPID's own copy of delivered L2: one unmasked FITS for each version the catalogue lists "
         "and a selection takes, kept put-once beside the catalogue's store and recorded", 3600, fetch.work),
)}


STAMP = "%Y-%m-%dT%H:%M:%SZ"


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime(STAMP)


def _age(stamp: str, now: str) -> float:
    return (datetime.datetime.strptime(now, STAMP) - datetime.datetime.strptime(stamp, STAMP)).total_seconds()


def state(store: Store, name: str) -> dict:
    """A duty's recorded state: ``pause`` (who, at, why) or None, and ``last``, its last pass's line."""
    raw = store.get(f"vpo/{name}.json")
    return json.loads(raw) if raw else {"pause": None, "last": None}


def health(store: Store, duty: Duty, now: str | None = None) -> tuple[str, bool]:
    """A duty's condition and whether a pass is due: ``paused``, ``new`` (no pass yet), ``ok``,
    ``failed`` (its last pass, to be tried again an interval later) or ``overdue`` (three intervals
    since a pass that worked, or since the duty was first seen)."""
    now, recorded = now or _now(), state(store, duty.name)
    if recorded["pause"]:
        return "paused", False
    last = recorded["last"]
    worked = recorded.get("worked") or recorded.get("seen")
    if worked and _age(worked, now) > 3 * duty.every:
        condition = "overdue"
    else:
        condition = "new" if last is None else last["state"]
    return condition, last is None or _age(last["at"], now) >= duty.every


def due(store: Store, groups: list[str], now: str | None = None) -> dict:
    """What the deployment asks every minute: the duties of ``groups`` to start now, and those that
    need attention. A duty seen for the first time is stamped, so one that never passes shows."""
    now = now or _now()
    line: dict[str, Any] = {"at": now, "groups": groups, "due": [], "attention": [], "paused": []}
    for duty in DUTIES.values():
        if duty.group not in groups:
            continue
        if store.get(f"vpo/{duty.name}.json") is None:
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


def run_pass(store: Store, duty: Duty, dry: bool = False) -> dict:
    """One pass of ``duty``: its line. A pass that worked or failed is recorded as the duty's last; a
    dry or paused pass is not, so the last work done stays on show while a duty is paused."""
    started, line = time.monotonic(), {"duty": duty.name, "at": _now()}
    paused = state(store, duty.name)["pause"]
    if paused and not dry:
        line.update(state="paused", paused=paused)
    else:
        try:
            line.update(state="dry" if dry else "ok", did=duty.work(store, dry))
        except Exception as exc:  # a pass reports its failure; the command's exit status tells the deployment
            line.update(state="failed", error=(str(exc).strip() or type(exc).__name__).splitlines()[0])
    line["seconds"] = round(time.monotonic() - started, 1)
    if line["state"] == "ok":
        _record(store, duty.name, last=line, worked=line["at"])
    elif line["state"] == "failed":
        recorded = state(store, duty.name)  # a duty first run by hand is first seen now
        _record(store, duty.name, last=line, seen=recorded.get("seen") or line["at"])
    return line
