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
``vpo scope end NAME --why TEXT [--dry]``, ``vpo scope show [--all]`` and, once, ``vpo scope seed``
("Which is in force"). Add and end print one line of
JSON and exit 65 when refused; show prints the entries in force, in order, each with ``governs_now``, the
arrivals that carry its name now, by mark (:func:`in_force`). A new entry is last in the order unless ``--before`` names the entry
it is read ahead of: a hold meant to take arrivals from a process entry goes before it.

A change takes effect at each duty's next pass, which reads the record once, at its start: the fetch
duty's for what is kept, the arrivals duty's for the marks. A hold stops new admissions once the
arrivals duty has next marked. No lock keeps a command out of a pass.

Which is in force: the record or the settings file
--------------------------------------------------
The fetch and arrivals duties work from the record where it has ever had an entry, an ended one
included, and from the environment's settings file (:mod:`rapidpipe.vpo.settings`) where it never has
(:func:`chosen`, read once at a pass's start). So ending the last entry leaves an empty scope, nothing
fetched and no mark set by an entry, and does not bring the file back. Each of the two duties' lines
says which its pass worked from (``scope``: ``record`` or ``file``), which ``vpo status`` shows, and
``vpo scope show`` says which the next pass will.

The first entry therefore replaces the file whole, so on an environment whose file chooses anything an
add is refused until the file is in the record: ``rapidpipe vpo scope seed --why TEXT [--dry]``
(:func:`seed`), once. It writes the file's choices as entries (:func:`from_file`): each rule becomes an
entry of its name, date and place; a rule that marks ``process`` takes the conditions of the one
selection that has all of its own and the same time bounds, since the entry is read as both; a
selection no rule has becomes an entry of the selection's name, last, dated the day of the seed. A file
one set of conditions cannot say (a rule that marks ``process`` with no such selection, a condition an
entry has no name for) is refused, and that environment stays on its file.

A seed, dry or not, compares the two readers on what the environment holds now, the catalogue's
versions, the kept copies and the stored marks (:func:`compare`), and says every difference:

- ``fetch``: how many versions the file's selections take and the record's would, with those the record
  alone would take (``would_take``) and those it would leave (``would_leave``);
- ``marks``: each arrival whose mark, rule, rule date or marking time the record's reader would set
  otherwise than the file's reader at its own next pass. Those of a selection that had no rule are
  expected, and are listed under their entry (``take_their_entrys_name``): the shipped last rule marked
  them ``process``, and they take the entry's name, its date and a new marking time with the mark
  unchanged. Any other is listed under ``other``. ``due_either_way`` counts the rows either reader's
  next pass writes anyway (a new arrival, a kept copy that appeared), which are no difference.

A seed with a version under ``would_take`` or ``would_leave``, or an arrival under ``other``, says
``refused`` and writes nothing.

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

from rapidpipe.vpo import arrivals, fetch, settings

MARKS = arrivals.MARKS
#: What an entry may name with a list of accepted values, and what each value is.
LISTED = {"program": int, "filter": str, "detector": int, "exposure_type": str}
TIMES = ("exposure_start_after", "exposure_start_before", "exposure_start_at_or_before")
#: The fetch selection's name for a condition, where it is not the entry's, and the entry's for the selection's.
CATALOGUE = {"filter": "optical_element"}
ENTRY = {v: k for k, v in CATALOGUE.items()}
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


def chosen(record: Any) -> tuple[str, dict[str, dict], list[dict]]:
    """What the fetch and arrivals duties work from, read once at a pass's start: ``("record",
    selections, own rules)`` of the entries in force where the record has ever had an entry, and
    ``("file", ...)`` of the environment's settings file where it never has. A record whose every
    entry is ended gives no selection and no own rule, and the file is not read."""
    every = record.entries(ended=True)
    if not every:
        body = settings.load()
        return "file", body["selections"], body["rules"]
    held = [e for e in every if e["ended_at"] is None]
    return "record", selections(held), rules(held)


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
    if not record.entries(ended=True) and any(settings.load()[table] for table in ("selections", "rules")):
        raise ValueError("this environment's scope is still its settings file, which a first entry would replace "
                         "whole: 'rapidpipe vpo scope seed' writes the file into the record first")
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


def from_file(body: dict, today: datetime.date) -> tuple[list[dict], list[str]]:
    """A settings file's choices (:func:`rapidpipe.vpo.settings.load`) as entries, in the order their
    marks are decided, and the names of those made from a selection no rule has: see the module's text,
    "Which is in force". Refused where one set of conditions cannot say the file."""
    on = {name: check({ENTRY.get(k, k): [int(re.sub(r"\D", "", str(d))) for d in v] if k == "detector" else v
                       for k, v in chosen.items() if k != "on"})
          for name, chosen in body["selections"].items() if chosen.get("on", False)}
    entries = []
    for made in body["rules"]:
        process = made.get("mark") == "process"
        mine = check({k: v for k, v in made.items() if k not in ("name", "date", "mark", *(arrivals.FLAGS if process else ()))})
        if process:
            pairs = [n for n, s in on.items() if all(s.get(k) == v for k, v in mine.items()) and all(s.get(t) == mine.get(t) for t in TIMES)]
            if len(pairs) != 1:
                raise ValueError(f"rule {made['name']} marks process, and {len(pairs)} selections that are on have its conditions "
                                 "and its time bounds: one set of conditions cannot say it, so this file is not seeded")
            mine = on.pop(pairs[0])
        entries.append({"name": made["name"], "mark": made["mark"], "conditions": mine,
                        "rule_date": datetime.date.fromisoformat(str(made["date"]))})
    entries += [{"name": name, "mark": "process", "conditions": conditions, "rule_date": today} for name, conditions in on.items()]
    return [{**e, "position": float(at)} for at, e in enumerate(entries, 1)], list(on)


def compare(marks: Any, store: Any, body: dict, entries: list[dict], unnamed: list[str]) -> dict:
    """What the record's reader would decide with ``entries`` beside what the file's reader (``body``) decides,
    on what ``marks`` holds now (an :class:`rapidpipe.vpo.arrivals.Record`: the catalogue's versions, the kept
    copies and the stored marks): see the module's text, "Which is in force". ``unnamed`` are the entries made
    from a selection no rule has."""
    import pandas as pd

    E = marks.listed()
    if E.empty:
        raise ValueError("no catalogue yet: there is nothing to compare the two readers on")

    def taken(chosen: dict[str, dict]) -> set[tuple]:
        return {fetch._key(*v) for v in fetch.select(E, chosen)[fetch.VERSION].itertuples(index=False)}
    by_file, by_record = taken(body["selections"]), taken(selections(entries))
    now = pd.Timestamp(fetch._utcnow())
    R = marks.read()
    R = arrivals._prepare(R if len(R) else arrivals._empty_record())
    told = ["file_set", "delivered", "mark", "rule", "rule_date", "marked_at"]
    stored = {(f, d): m for f, d, *m in R[told].itertuples(index=False, name=None)}
    kept, first = marks.kept(), pd.Timestamp(fetch.first_poll(store) or now)
    writes: dict[str, dict] = {}
    for reader, own in (("file", body["rules"]), ("record", rules(entries))):
        tie, ordered = arrivals.load_rules(own=own)
        add, change, _ = arrivals.reckon(E, kept, R, tie, ordered, first, fetch._parent(store.root), now)
        writes[reader] = {(f, d): m for frame in (add, change) for f, d, *m in frame[told].itertuples(index=False, name=None)}
    last, named, other = ordered[-1]["name"], {name: [] for name in unnamed}, []
    for key in sorted(set(writes["file"]) | set(writes["record"])):
        was, becomes = (writes[reader].get(key) or stored[key] for reader in ("file", "record"))
        if was == becomes:
            continue
        if becomes[1] in named and was[1] == last and was[0] == becomes[0]:
            named[becomes[1]].append([key[0], str(key[1])])
        else:
            other.append({"file_set": key[0], "delivered": str(key[1]), "file": " ".join(map(str, was[:3])),
                          "record": " ".join(map(str, becomes[:3]))})
    return {"fetch": {"file": len(by_file), "record": len(by_record), "would_take": [list(v) for v in sorted(by_record - by_file)],
                      "would_leave": [list(v) for v in sorted(by_file - by_record)]},
            "marks": {"arrivals": len(stored) + len(set(writes["file"]) - set(stored)),
                      "take_their_entrys_name": {name: {"count": len(rows), "arrivals": rows} for name, rows in named.items()},
                      "other": other, "due_either_way": len(writes["file"])}}


def seed(record: Any, marks: Any, store: Any, why: str, who: str, dry: bool, today: datetime.date | None = None) -> dict:
    """Write the environment's settings file into its record as entries, once, on a record that has never had
    one: the entries and the comparison of the two readers, the same said dry or not; refused, nothing written,
    where the record's reader would fetch or mark otherwise than the module's text allows ("Which is in force")."""
    if record.entries(ended=True):
        raise ValueError("the record has had an entry: a seed is its first write, once")
    path, body = settings.chosen(), settings.load()
    entries, unnamed = from_file(body, today or datetime.datetime.now(datetime.timezone.utc).date())
    if not entries:
        raise ValueError(f"nothing to seed: the settings file ({path.stem if path else 'none'}) chooses no data")
    said = {"seeded": not dry, "dry": dry, "from": path.stem,
            "entries": [{k: e[k] for k in ("name", "mark", "conditions", "rule_date")} for e in entries],
            **compare(marks, store, body, entries, unnamed), "takes_effect": EFFECT}
    differs = len(said["fetch"]["would_take"]) + len(said["fetch"]["would_leave"]), len(said["marks"]["other"])
    if any(differs):
        said["refused"] = (f"the record's reader would fetch {differs[0]} versions otherwise than the file's and mark "
                           f"{differs[1]} arrivals otherwise than a seed may")
        if not dry:
            raise ValueError(f"{said['refused']}: nothing written; --dry lists them")
    if not dry:
        for entry in entries:
            record.add({**entry, "added_by": who, "added_why": why})
    return said
