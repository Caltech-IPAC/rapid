"""Scope: which delivered L2 an environment fetches and processes, as named entries in the pipeline
database that a person adds and ends by command, with no code release.

The record
----------
Table ``scope_entries`` (``database/schema.sql``), beside ``arrivals``: one row per entry. An entry has

- a ``name``, which the marks it sets carry (``arrivals.rule``), and ``rule_date``, the date they carry
  (the day it was added);
- a ``mark``, ``process`` or ``hold``;
- one set of ``conditions`` (below);
- a ``position``, its place in the order the marks are decided, lowest first;
- when it is in force: from ``added_at`` until ``ended_at``, null while it is;
- who added it and why (``added_by``, ``added_why``), and who ended it and why.

An entry is never edited. A command ends it, which writes its three ``ended`` columns once, and another
is added; no row is deleted, so what was in force at any time is a query. One entry of a name is in
force at a time.

The conditions, and the two ways they are read
----------------------------------------------
``program``, ``filter``, ``detector`` (its number, 1 to 18) and ``exposure_type``, each a list of
accepted values; ``exposure_start_after`` and ``exposure_start_before`` (UTC, exclusive) and
``exposure_start_at_or_before`` (inclusive). All of an entry's conditions must hold; one with none
matches every version.

The same conditions are read twice, as an environment's settings file is today:

- **The fetch** keeps every version that the conditions of any entry marking ``process`` match
  (:func:`selections`, what :func:`rapidpipe.vpo.fetch.select` takes). A hold entry changes marks and
  not the fetch, and a copy once kept stays.
- **The mark** is decided by the first entry, in order, whose conditions match (:func:`rules`, what
  :func:`rapidpipe.vpo.arrivals.mark` takes), among the shipped rules where an environment's own rules
  sit: after ``not-sky-imaging`` and before ``first-version``. An entry that marks ``process`` does so
  only for a file set's first version with a kept copy, as an own rule must; a later version or one
  with no copy goes on to the shipped rules that hold those.

The commands
------------
``rapidpipe vpo scope add NAME --mark process|hold [conditions] --why TEXT [--before ENTRY] [--dry]``,
``vpo scope end NAME --why TEXT [--dry]`` and ``vpo scope show [--all]``. Add and end print one line of
JSON and exit 65 when refused; show prints the entries in force, in order, each with ``governs_now``, the
arrivals that carry its name now, by mark (:func:`in_force`). A new entry is last in the order unless ``--before`` names the entry
it is read ahead of: a hold meant to take arrivals from a process entry goes before it.

A change takes effect at each duty's next pass, which reads the record once, at its start: the fetch
duty's for what is kept, the arrivals duty's for the marks. A hold stops new admissions once the
arrivals duty has next marked. No lock keeps a command out of a pass.

What an add says, dry or not (:func:`would`):

- ``governs``: the arrivals already delivered that the entry would govern, the first in order to
  match them, counted (``already_delivered``) and by their present mark and rule. For a process
  entry they are counted as they will be once their copies are kept: first versions, kept or not.
- ``fetch``: for a process entry, the catalogue's versions its conditions match (``versions``, later
  versions included) and those of them neither kept nor missing at source (``to_fetch``). ``bytes``
  is ``unknown``: the catalogue's record gives no size. ``estimate_bytes`` is ``to_fetch`` times the
  mean size of the ASDF copies kept so far, or null with none kept.
- ``no_end``: whether the conditions have no upper bound on the exposure's start, so that arrivals
  delivered later join it.
"""

from __future__ import annotations

import datetime
import re
from typing import Any

from rapidpipe.vpo import arrivals, fetch

MARKS = arrivals.MARKS
#: What an entry may name with a list of accepted values, and what each value is.
LISTED = {"program": int, "filter": str, "detector": int, "exposure_type": str}
TIMES = ("exposure_start_after", "exposure_start_before", "exposure_start_at_or_before")
#: The fetch selection's name for a condition, where it is not the entry's.
CATALOGUE = {"filter": "optical_element"}
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
COLUMNS = ["name", "added_at", "mark", "conditions", "position", "rule_date", "added_by", "added_why",
           "ended_at", "ended_by", "ended_why"]
#: What every add and end says of when it holds.
EFFECT = ("at each duty's next pass: the fetch duty's for what is kept, the arrivals duty's for the marks; "
          "a hold stops new admissions once the arrivals duty has next marked")


def check(conditions: dict) -> dict:
    """``conditions`` as the record holds them: each list's values of their kind, each time UTC to the
    second or finer in ISO form; refused when a name is unknown, a list is empty or two upper bounds are given."""
    unknown = sorted(set(conditions) - set(LISTED) - set(TIMES))
    if unknown:
        raise ValueError(f"unknown conditions {unknown}: an entry may name {', '.join([*LISTED, *TIMES])}")
    if "exposure_start_before" in conditions and "exposure_start_at_or_before" in conditions:
        raise ValueError("exposure_start_before and exposure_start_at_or_before are both upper bounds: give one")
    held: dict[str, Any] = {}
    for key, value in conditions.items():
        if key in LISTED:
            if not isinstance(value, (list, tuple)) or not value:
                raise ValueError(f"{key} is a list of accepted values, with at least one")
            held[key] = [LISTED[key](v) for v in value]
        else:
            at = datetime.datetime.fromisoformat(str(value))
            if at.tzinfo is not None:
                at = at.astimezone(datetime.timezone.utc).replace(tzinfo=None)
            held[key] = at.isoformat()
    return held


def rule(entry: dict) -> dict:
    """The entry as a rule of the arrivals duty (:func:`rapidpipe.vpo.arrivals.mark`)."""
    first_kept = {"later_version": False, "not_kept": False} if entry["mark"] == "process" else {}
    return {"name": entry["name"], "date": entry["rule_date"], "mark": entry["mark"], **entry["conditions"], **first_kept}


def rules(entries: list[dict]) -> list[dict]:
    """The entries, in their order, as the own rules of the arrivals duty."""
    return [rule(e) for e in entries]


def selection(entry: dict) -> dict:
    """The entry's conditions as a selection of the fetch duty (:func:`rapidpipe.vpo.fetch.select`)."""
    made: dict[str, Any] = {"on": True}
    for key, value in entry["conditions"].items():
        made[CATALOGUE.get(key, key)] = [f"WFI{n:02d}" for n in value] if key == "detector" else value
    return made


def selections(entries: list[dict]) -> dict[str, dict]:
    """What the fetch duty keeps: the entries that mark ``process``, by name."""
    return {e["name"]: selection(e) for e in entries if e["mark"] == "process"}


class Record:
    """The table ``scope_entries`` on one connection, with what an add's account reads of the other
    records. The caller commits."""

    def __init__(self, conn: Any):
        self.conn = conn

    def entries(self, ended: bool = False) -> list[dict]:
        """The entries in force, in the order the marks are decided; with ``ended``, every entry ever added."""
        with self.conn.cursor() as cur:
            cur.execute(f"SELECT {', '.join(COLUMNS)} FROM scope_entries {'' if ended else 'WHERE ended_at IS NULL'}"
                        " ORDER BY position, added_at")
            return [dict(zip(COLUMNS, row)) for row in cur.fetchall()]

    def add(self, entry: dict) -> None:
        from psycopg2.extras import Json

        with self.conn.cursor() as cur:
            cur.execute("INSERT INTO scope_entries (name, mark, conditions, position, rule_date, added_by, added_why)"
                        " VALUES (%s, %s, %s, %s, %s, %s, %s)",
                        (entry["name"], entry["mark"], Json(entry["conditions"]), entry["position"], entry["rule_date"],
                         entry["added_by"], entry["added_why"]))

    def end(self, name: str, who: str, why: str) -> None:
        with self.conn.cursor() as cur:
            cur.execute("UPDATE scope_entries SET ended_at = now(), ended_by = %s, ended_why = %s"
                        " WHERE name = %s AND ended_at IS NULL", (who, why, name))
            if cur.rowcount != 1:
                raise ValueError(f"{name} is not as it was read: nothing changed")

    def arrivals(self) -> Any:
        """The arrivals record's rows, with what a rule reads and each one's present mark."""
        import pandas as pd

        columns = ["file_set", "delivered", "program", "filter", "detector", "exposure_type", "exposure_start",
                   "first_seen", "kept_url", "mark", "rule"]
        with self.conn.cursor() as cur:
            cur.execute(f"SELECT {', '.join(columns)} FROM arrivals")
            return pd.DataFrame(cur.fetchall(), columns=columns)

    def governed(self) -> dict[str, dict[str, int]]:
        """How many arrivals carry each rule's name now, by mark."""
        found: dict[str, dict[str, int]] = {}
        with self.conn.cursor() as cur:
            cur.execute("SELECT rule, mark, count(*) FROM arrivals GROUP BY rule, mark ORDER BY rule, mark")
            for name, mark, count in cur.fetchall():
                found.setdefault(name, {})[mark] = count
        return found

    def listed(self) -> Any:
        """The catalogue's L2 versions (:meth:`rapidpipe.vpo.catalogue.Versions.read`)."""
        from rapidpipe.vpo import catalogue

        return catalogue.Versions(self.conn).read()

    def fetched(self) -> dict[tuple, dict]:
        """The fetch duty's record, by version: each one's ``state``, ``key`` and ``bytes``."""
        with self.conn.cursor() as cur:
            cur.execute("SELECT file_set, filedate, product_level, state, key, bytes FROM fetches")
            return {fetch._key(*row[:3]): dict(zip(("state", "key", "bytes"), row[3:])) for row in cur.fetchall()}


def would(record: Any, entry: dict, entries: list[dict]) -> dict:
    """What ``entry`` would govern and fetch, were it in force among ``entries`` (which hold it, in
    order): see the module's text, "What an add says"."""
    import pandas as pd

    D = record.arrivals()
    D["exposure_start"] = pd.to_datetime(D["exposure_start"]).astype("datetime64[us]")
    D["later_version"] = D.sort_values(["first_seen", "delivered"]).duplicated("file_set").reindex(D.index)
    D["was"] = D["mark"] + " " + D["rule"]
    _, ordered = arrivals.load_rules(own=rules(entries))
    for made in ordered:
        if made["name"] == entry["name"]:
            made.pop("not_kept", None)                  # counted as it will be once the fetch has kept its copies
    mine = arrivals.mark(D, ordered)["rule"] == entry["name"]
    said: dict[str, Any] = {"governs": {"already_delivered": int(mine.sum()),
                                        "by_present_mark": {k: int(v) for k, v in D.loc[mine, "was"].value_counts().items()}},
                            "fetch": "nothing: a hold changes marks and not the fetch"}
    if entry["mark"] == "process":
        fetched = record.fetched()
        S = fetch.select(record.listed(), {entry["name"]: selection(entry)})
        to_fetch = len(fetch.outstanding(S, fetched))
        sizes = [r["bytes"] for r in fetched.values() if r["state"] == "kept" and r["bytes"] and (r["key"] or "").endswith(".asdf")]
        said["fetch"] = {"versions": len(S), "to_fetch": to_fetch, "bytes": "unknown",
                         "estimate_bytes": round(to_fetch * sum(sizes) / len(sizes)) if sizes else None}
    return said


def in_force(record: Any, ended: bool = False) -> list[dict]:
    """The entries in force, in order, each with ``governs_now``, the arrivals that carry its name now, by
    mark; with ``ended``, every entry ever added, an ended one without the count."""
    now = record.governed()
    return [{**e, **({"governs_now": now.get(e["name"], {})} if e["ended_at"] is None else {})} for e in record.entries(ended)]


def add_entry(record: Any, name: str, mark: str, conditions: dict, why: str, who: str, dry: bool,
              before: str | None = None, date: datetime.date | None = None) -> dict:
    """Add the entry ``name``, last in the order or just ahead of the entry ``before``; what it is and what it
    would do (:func:`would`), the same said dry or not. ``date`` is the date its marks carry, today's by default."""
    if not NAME.fullmatch(name):
        raise ValueError(f"{name!r} is not a name: letters, digits, '.', '_' and '-', a letter or digit first")
    if mark not in MARKS:
        raise ValueError(f"the mark is one of {MARKS}")
    shipped = [r["name"] for r in arrivals.load_rules(own=[])[1]]
    if name in shipped:
        raise ValueError(f"{name} is a shipped rule's name ({', '.join(shipped)})")
    held = record.entries()
    names = [e["name"] for e in held]
    if name in names:
        raise ValueError(f"an entry {name} is in force: an entry is never edited, so end it first or take another name")
    if before is None:
        at, position = len(held), (held[-1]["position"] + 1.0 if held else 1.0)
    elif before not in names:
        raise ValueError(f"no entry {before} is in force to go before: there are {', '.join(names) or 'none'}")
    else:
        at = names.index(before)
        position = (held[at - 1]["position"] + held[at]["position"]) / 2 if at else held[at]["position"] - 1.0
    entry = {"name": name, "mark": mark, "conditions": check(conditions), "position": position,
             "rule_date": date or datetime.datetime.now(datetime.timezone.utc).date(), "added_by": who, "added_why": why}
    said = {"entry": name, "added": not dry, "dry": dry, "mark": mark, "conditions": entry["conditions"],
            "order": [*names[:at], name, *names[at:]], **would(record, entry, [*held[:at], entry, *held[at:]]),
            "no_end": not {"exposure_start_before", "exposure_start_at_or_before"} & set(entry["conditions"]),
            "takes_effect": EFFECT}
    if not dry:
        record.add(entry)
    return said


def end_entry(record: Any, name: str, why: str, who: str, dry: bool) -> dict:
    """End the entry ``name``: it stays in the record as it was, with who ended it, when and why."""
    found = [e for e in record.entries() if e["name"] == name]
    if not found:
        raise ValueError(f"no entry {name} is in force: there are {', '.join(e['name'] for e in record.entries()) or 'none'}")
    entry = found[0]
    if not dry:
        record.end(name, who, why)
    return {"entry": name, "ended": not dry, "dry": dry, "mark": entry["mark"], "conditions": entry["conditions"],
            "added_at": entry["added_at"], "added_by": entry["added_by"], "governs_now": record.governed().get(name, {}),
            "kept": "its kept copies stay", "takes_effect": EFFECT}
