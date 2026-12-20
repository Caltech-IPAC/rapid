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

The deployment schedules the command; this package holds no timer and no resident loop of its
own. (``rapidpipe vpo run --hold`` with no duty is the older resident command, which the
deployment's service still starts; it is to be replaced by scheduled duties.)

The duties are the rows of :data:`DUTIES`. One is built: ``catalogue``.
"""

from __future__ import annotations

import datetime
import json
import time
from dataclasses import dataclass
from typing import Any, Callable

from rapidpipe.vpo import catalogue
from rapidpipe.vpo.store import Store

GROUPS = ("supply", "plan", "deliver", "watch")


@dataclass(frozen=True)
class Duty:
    name: str
    group: str
    keeps: str                               # what it keeps up to date, one sentence
    every: str                               # how often it is meant to run
    work: Callable[[Store, bool], dict]      # one pass; ``dry`` says what it would do and changes nothing


DUTIES = {d.name: d for d in (
    Duty("catalogue", "supply", "what the SOC says exists: every program, segment and APT file of its site, and MAST's row "
         "for each exposure and detector, every version seen", "hourly", catalogue.work),
)}


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def state(store: Store, name: str) -> dict:
    """A duty's recorded state: ``pause`` (who, at, why) or None, and ``last``, its last pass's line."""
    raw = store.get(f"vpo/{name}.json")
    return json.loads(raw) if raw else {"pause": None, "last": None}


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
    if line["state"] in ("ok", "failed"):
        _record(store, duty.name, last=line)
    return line
