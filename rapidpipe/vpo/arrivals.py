"""The arrivals duty: one record of every delivered L2 version RAPID has seen, each marked process
or hold by a named, dated rule.

The duty
--------
``arrivals``, group ``plan``, every 300 s: ``rapidpipe vpo run arrivals``, the command a person runs and
the one the timer runs. It reads the catalogue's record (``catalogue_l2``) and the fetch duty's
(``fetches``) in the pipeline database (the one :func:`rapidpipe.db.connection.connect` reaches,
under ``RAPID_PARAMETER_PATH`` where the duties run), and its rules from
``rapidpipe/settings/vpo-arrivals.toml``. It writes only its own table there, ``arrivals``. It
calls no other duty.

The record: one row per delivered L2 version
--------------------------------------------
A **delivery** is one version of one file set (the catalogue's ``fileSetName``, the stem every job
scope uses). The catalogue's own key (``fileSetName, filedate, productLevel``) is not one row per
delivery: one delivery can have two L2 rows a fraction of a second apart, since a row's
``filedate`` is that of whichever file of the set it stands for, and a row with no L2 is no
delivered L2 version at all. So catalogue L2 rows of one file set within ``tie_seconds`` (60 s,
the fetch duty's ``TIE_SECONDS``) of a delivery are that delivery, and a row further from every
delivery of its file set is a new one. Rows are met in the order of their first sight, then their
``filedate``, so the grouping does not depend on the order the catalogue lists them. A delivery is
keyed by ``delivered``, the ``filedate`` of the row that started it, and keeps that key: a row of
the same delivery seen later, even one with an earlier ``filedate``, joins it and never renames it.

Its columns (``database/schema.sql``, table ``arrivals``): ``file_set`` and ``delivered`` (the key);
``catalogue_rows``, how many catalogue rows are this delivery; ``program``, ``filter``,
``detector``, ``exposure_type`` and ``exposure_start`` from the row that started it, so a mark or a
report is SQL with no Parquet; ``first_seen``, RAPID's first sight of it (the catalogue's
``first_seen``, or the catalogue's first poll for a row of that poll's baseline, when ``baseline``
is true and no receipt time is known); ``kept_url``, the fetch duty's kept copy of any of its rows,
or null; the mark (``mark``, ``rule``, ``rule_date``, ``marked_at``); ``approved_for``, the version
labels a person approved this delivery for (``rapidpipe vpo approve``); ``recorded_at``.

The mark
--------
The rules are ordered, named and dated entries: the mechanical ones every environment runs, in
``vpo-arrivals.toml``, and the environment's own choices of data, read
between ``not-sky-imaging`` and ``first-version``: the entries of its scope record where that record has
ever had an entry, and else its settings file's rules (:func:`rapidpipe.vpo.scope.chosen`, read once at a
pass's start; ``did``'s ``scope`` says which, ``record`` or ``file``). An own rule that marks ``process`` must say
``later_version = false`` and ``not_kept = false``, since it comes before the rules that hold those.
The first rule whose
conditions all hold sets the mark, ``process`` or ``hold``, with the rule's name and its date, and
the last rule has no conditions, so every row is marked. The conditions read the record's own
columns, ``later_version``, whether a copy is kept, and two values read from the catalogue's record
at each pass and not kept here: ``calibration_software_version`` and ``crds_context``. A delivery
the catalogue lists without them, or does not list, matches no value a rule accepts.

**The first-version rule.** A file set's first version is the delivery with the earliest
``first_seen``, ties broken by ``delivered``. It does not depend on the order a pass meets rows or
on whether that version was kept. A later delivery is held by the rule ``first-version`` until a
person approves a reprocess.

**A mark follows its inputs.** A pass sets the mark of a row it adds, and sets again the mark of
a row whose inputs changed: its kept copy appeared, or the rule that governs it now is another, or
has another date. Such a row gets a new ``marked_at``; no other row is touched. A kept copy, once
recorded, stays recorded, and a row the catalogue stops listing stays as it is, so a fresh start
of the stores changes nothing already recorded.

The version label and the current marker
----------------------------------------
Table ``processing_versions``: one row per version label, a person's name for one version of the
processing, with ``run``, the one run that makes its products (the run pins the revision and the
settings, and each job records its image digest). ``current_since`` set and ``retired_at`` null is
the current marker; ``current_since`` and ``retired_at`` both null is the candidate. At most one of
each, held by two partial unique indexes. Making a label and moving the marker are people's acts:
the ``products`` duty makes the first current label, ``rapidpipe vpo candidate`` makes a candidate
and ``rapidpipe vpo current`` moves the marker to it (``rapidpipe.vpo.products``). ``topic`` is the
Kafka topic the label's alerts go to, null for none (that module's "The topic").

What has been made from an arrival under a label is a join: the label's run, its intake job whose
``scope->>'file'`` is the file set (and whose ``manifest->>'source'`` is ``kept_url`` when the
intake read this delivery's kept copy), that intake's ``l2files`` row, and the difference and
packet jobs of its key. The arrivals eligible at a label are those marked ``process`` and those
whose ``approved_for`` names it; the planner decides what is outstanding.

One pass
--------
1. With no catalogue (its record lists no L2 version), nothing: ``did`` all zeros.
2. Read the catalogue's L2 rows, the fetch duty's kept rows and the record.
3. Group the rows into deliveries: rows within ``tie_seconds`` of a recorded delivery join it; the
   rest form new deliveries.
4. Mark every delivery by the rules.
5. Insert the deliveries the record lacks, and update the recorded rows whose
   ``catalogue_rows``, ``kept_url`` or mark changed. Nothing else is written, so a second pass with
   nothing changed writes nothing. ``--dry`` writes nothing at all.

``did``: ``scope`` (``record`` or ``file``: where the pass read the environment's own rules), ``added``,
``marked_again`` (by the rule that now governs), ``kept_since`` (rows whose kept
copy appeared), ``joined`` (rows another catalogue row joined), ``rows`` (the record's size after
the pass), ``failing`` (always empty: a row is written or the pass fails), ``backlog`` and ``oldest_hours``.

The backlog figure
------------------
``backlog`` is the number of the catalogue's L2 deliveries not yet in the record plus the
recorded rows whose mark is to be set again: what a dry pass would write, and zero after a pass
that worked. ``oldest_hours`` is the age of the oldest of them from its first sight (the first
poll's time for a baseline row), or null.
"""

from __future__ import annotations

import datetime
import tomllib
from pathlib import Path
from typing import Any

from rapidpipe.vpo import fetch, settings
from rapidpipe.vpo.store import Store

SETTINGS = Path(__file__).resolve().parents[1] / "settings" / "vpo-arrivals.toml"
MARKS = ("process", "hold")
#: The shipped rule an environment's own rules are read just before.
BEFORE = "first-version"
#: What the catalogue's record says of a delivery that a rule may name and this record does not keep.
MADE_BY = ("calibration_software_version", "crds_context")
#: What a rule may name with a list of accepted (or, with ``_not``, refused) values.
LISTED = ("program", "filter", "detector", "exposure_type", *MADE_BY)
FLAGS = ("later_version", "not_kept")
TIMES = ("exposure_start_at_or_before", "exposure_start_before", "exposure_start_after")
COLUMNS = ["file_set", "delivered", "catalogue_rows", "program", "filter", "detector", "exposure_type",
           "exposure_start", "first_seen", "baseline", "kept_url", "mark", "rule", "rule_date", "marked_at"]
#: The columns a pass may change on a recorded row.
CHANGES = ["file_set", "delivered", "catalogue_rows", "kept_url", "mark", "rule", "rule_date", "marked_at"]


def load_rules(path: Path = SETTINGS, name: str | None = None, own: list[dict] | None = None) -> tuple[float, list[dict]]:
    """``(tie_seconds, rules)`` from the rules file, with ``own``, or without it the rules of the environment's
    settings file (or of the one named), before :data:`BEFORE`; refused unless every rule is well formed, an
    own rule takes only kept first versions where it marks ``process``, and the last holds for every row."""
    body = tomllib.loads(Path(path).read_text())
    rules, own = body.get("rules") or [], settings.load(name)["rules"] if own is None else own
    for rule in own:
        if rule.get("mark") == "process" and (rule.get("later_version"), rule.get("not_kept")) != (False, False):
            raise ValueError(f"rule {rule.get('name')} marks process: it must say later_version = false and not_kept = false")
    if own:
        at = [r.get("name") for r in rules].index(BEFORE)
        rules = [*rules[:at], *own, *rules[at:]]
    if not rules:
        raise ValueError(f"{path}: no rules")
    known = {"name", "date", "mark", *LISTED, *(f"{c}_not" for c in LISTED), *FLAGS, *TIMES}
    names = [r.get("name") for r in rules]
    if len(set(names)) != len(names) or not all(names):
        raise ValueError(f"{path}: every rule needs a name of its own")
    for rule in rules:
        unknown = sorted(set(rule) - known)
        if unknown:
            raise ValueError(f"{path}: rule {rule['name']} has unknown conditions {unknown}")
        if rule.get("mark") not in MARKS:
            raise ValueError(f"{path}: rule {rule['name']}'s mark must be one of {MARKS}")
        rule["date"] = datetime.date.fromisoformat(str(rule.get("date")))
    if set(rules[-1]) - {"name", "date", "mark"}:
        raise ValueError(f"{path}: the last rule ({rules[-1]['name']}) must have no conditions")
    return float(body.get("tie_seconds", fetch.TIE_SECONDS)), rules


def mark(D: Any, rules: list[dict]) -> Any:
    """``D`` (deliveries with the record's columns, ``later_version`` and ``kept_url``) with ``mark``,
    ``rule`` and ``rule_date`` set by the first rule whose conditions all hold."""
    import pandas as pd

    D = D.copy()
    D["mark"], D["rule"], D["rule_date"] = None, None, None
    left = pd.Series(True, index=D.index)
    for rule in rules:
        match = left.copy()
        for key, value in rule.items():
            if key in LISTED:
                match &= D[key].isin(value)
            elif key.endswith("_not") and key[:-4] in LISTED:
                match &= ~D[key[:-4]].isin(value)
            elif key == "exposure_start_at_or_before":
                match &= D["exposure_start"] <= pd.Timestamp(value)
            elif key == "exposure_start_before":
                match &= D["exposure_start"] < pd.Timestamp(value)
            elif key == "exposure_start_after":
                match &= D["exposure_start"] > pd.Timestamp(value)
            elif key == "later_version":
                match &= D["later_version"] == bool(value)
            elif key == "not_kept":
                match &= D["kept_url"].isna() == bool(value)
        D.loc[match, ["mark", "rule", "rule_date"]] = [rule["mark"], rule["name"], rule["date"]]
        left &= ~match
    return D


def _l2(E: Any, fetched: Any, first: Any, kept_root: str) -> Any:
    """The catalogue's L2 rows with what the record needs: ``seen``, ``baseline`` and ``kept_url``
    (``fetched``: the fetch duty's kept rows, each a version and its copy's ``key``)."""
    import pandas as pd

    L = E[E["l2"].astype(bool)].copy()
    L["productLevel"] = L["productLevel"].astype(str)
    L["baseline"] = L["first_seen"].isna()
    L["seen"] = L["first_seen"].fillna(first).astype("datetime64[us]")
    L["filedate"] = L["filedate"].astype("datetime64[us]")
    if fetched is not None and len(fetched):
        K = fetched[fetch.VERSION + ["key"]].copy()
        K["productLevel"] = K["productLevel"].astype(str)
        K["filedate"] = K["filedate"].astype("datetime64[us]")
        L = L.merge(K.drop_duplicates(fetch.VERSION), on=fetch.VERSION, how="left")
        L["kept_url"] = (kept_root.rstrip("/") + "/" + L["key"]).where(L["key"].notna(), None)
    else:
        L["kept_url"] = None
    L["detector_number"] = pd.to_numeric(L["detector"].astype(str).str.extract(r"(\d+)")[0], errors="coerce").astype("Int64")
    return L.sort_values(["fileSetName", "seen", "filedate"]).reset_index(drop=True)


def deliveries(L: Any, R: Any, tie: float) -> Any:
    """Each L2 row's delivery (``delivered``) and whether it is new: rows within ``tie`` seconds of a
    recorded delivery of their file set join the nearest; the rest, met in order of first sight then
    ``filedate``, join the first new delivery of their set within ``tie`` or start one."""
    import pandas as pd

    L = L.copy()
    L["delivered"], L["new"] = pd.NaT, True
    L["delivered"] = L["delivered"].astype(L["filedate"].dtype)
    if len(R):
        M = L[["fileSetName", "filedate"]].reset_index().merge(
            R[["file_set", "delivered"]], left_on="fileSetName", right_on="file_set")
        M["gap"] = (M["filedate"] - M["delivered"]).abs().dt.total_seconds()
        M = M[M["gap"] <= tie].sort_values(["index", "gap"]).drop_duplicates("index")
        L.loc[M["index"], "delivered"] = M["delivered"].astype(L["filedate"].dtype).to_numpy()
        L.loc[M["index"], "new"] = False
    U = L[L["new"]]
    single = (~U["fileSetName"].duplicated(keep=False)).to_numpy()
    L.loc[U.index[single], "delivered"] = U["filedate"].to_numpy()[single]
    for _, rows in U[~single].groupby("fileSetName", sort=False):  # already in order of first sight
        started: list = []
        for i, filedate in rows["filedate"].items():
            near = next((d for d in started if abs((filedate - d).total_seconds()) <= tie), None)
            if near is None:
                started.append(filedate)
                near = filedate
            L.at[i, "delivered"] = near
    return L


def reckon(E: Any, fetched: Any, R: Any, tie: float, rules: list[dict], first: Any, kept_root: str,
           now: Any) -> tuple[Any, Any, dict]:
    """What a pass writes: ``(add, change, figures)``, the rows to insert, the recorded rows to update
    (``CHANGES``) and the counts of ``did``."""
    import pandas as pd

    L = deliveries(_l2(E, fetched, first, kept_root), R, tie)
    G = L.groupby(["fileSetName", "delivered"], sort=False)
    met = G.agg(rows=("filedate", "size"), kept=("kept_url", "first"), new=("new", "first"),
                **{c: (c, "first") for c in MADE_BY}).reset_index()
    start = L[~L.duplicated(["fileSetName", "delivered"])]  # each delivery's first row met: the one that started a new one
    new = met[met["new"]].merge(start, on=["fileSetName", "delivered"], suffixes=("", "_start"))
    N = pd.DataFrame({
        "file_set": new["fileSetName"], "delivered": new["delivered"], "catalogue_rows": new["rows"],
        "program": new["program"], "filter": new["optical_element"], "detector": new["detector_number"],
        "exposure_type": new["exposure_type"], "exposure_start": new["exposure_start_time"],
        "first_seen": new["seen"], "baseline": new["baseline"], "kept_url": new["kept"], **{c: new[c] for c in MADE_BY}})
    old = R.merge(met[~met["new"]].rename(columns={"fileSetName": "file_set"})[
        ["file_set", "delivered", "rows", "kept", *MADE_BY]],
                  on=["file_set", "delivered"], how="left")
    old["was_rows"], old["was_kept"] = old["catalogue_rows"], old["kept_url"]
    old["catalogue_rows"] = old[["catalogue_rows", "rows"]].max(axis=1).astype(int)
    old["kept_url"] = old["kept_url"].where(old["kept_url"].notna(), old["kept"])  # a kept copy stays recorded
    D = pd.concat([old.assign(_new=False), N.assign(_new=True)], ignore_index=True)
    order = D.sort_values(["first_seen", "delivered"])
    D["later_version"] = order.duplicated("file_set").reindex(D.index)
    D = mark(D, rules)
    add = D[D["_new"]].assign(marked_at=now)[COLUMNS]
    rec = D[~D["_new"]]
    remark = (rec["mark"] != rec["mark_was"]) | (rec["rule"] != rec["rule_was"]) | (rec["rule_date"] != rec["rule_date_was"])
    kept_since = rec["was_kept"].isna() & rec["kept_url"].notna()
    joined = rec["catalogue_rows"] != rec["was_rows"]
    again = remark | kept_since
    change = rec[again | joined].copy()
    change.loc[again[again | joined], "marked_at"] = now
    outstanding = pd.concat([add["first_seen"], rec.loc[again, "first_seen"]])
    figures = {"added": len(add), "marked_again": rec.loc[remark, "rule"].value_counts().to_dict(),
               "kept_since": int(kept_since.sum()), "joined": int(joined.sum()), "rows": len(R) + len(add),
               "failing": {}, "backlog": len(outstanding),
               "oldest_hours": round((now - outstanding.min()).total_seconds() / 3600, 1) if len(outstanding) else None}
    return add, change[CHANGES], figures


def _empty_record() -> Any:
    import pandas as pd

    return pd.DataFrame(columns=COLUMNS)


def _prepare(R: Any) -> Any:
    """The record as :func:`reckon` reads it: its mark kept beside as ``*_was``, times naive UTC."""
    import pandas as pd

    R = R.copy()
    for column in ("first_seen", "marked_at"):
        R[column] = pd.to_datetime(R[column], utc=True).dt.tz_convert(None).astype("datetime64[us]")
    for column in ("delivered", "exposure_start"):
        R[column] = pd.to_datetime(R[column]).astype("datetime64[us]")
    R["rule_date"] = [None if d is None else datetime.date.fromisoformat(str(d)[:10]) for d in R["rule_date"]]
    R["kept_url"] = R["kept_url"].astype(object).where(R["kept_url"].notna(), None)
    R["catalogue_rows"] = R["catalogue_rows"].astype(int)
    for column in ("mark", "rule", "rule_date"):
        R[f"{column}_was"] = R[column]
    return R


class Record:
    """The ``arrivals`` table on one connection: read whole, and written by insert and update, with
    what a pass reads of the catalogue's record and the fetch duty's. The caller commits."""

    def __init__(self, conn: Any):
        self.conn = conn

    def listed(self) -> Any:
        """The catalogue's L2 versions (:meth:`rapidpipe.vpo.catalogue.Versions.read`)."""
        from rapidpipe.vpo import catalogue

        return catalogue.Versions(self.conn).read()

    def kept(self) -> Any:
        """The versions the fetch duty has kept, each with its copy's ``key``."""
        import pandas as pd

        with self.conn.cursor() as cur:
            cur.execute("SELECT file_set, filedate, product_level, key FROM fetches WHERE state = 'kept' AND key IS NOT NULL")
            return pd.DataFrame(cur.fetchall(), columns=fetch.VERSION + ["key"])

    def read(self) -> Any:
        import pandas as pd

        with self.conn.cursor() as cur:
            cur.execute(f"SELECT {', '.join(COLUMNS)} FROM arrivals")
            return pd.DataFrame(cur.fetchall(), columns=COLUMNS)

    def write(self, add: Any, change: Any) -> None:
        from psycopg2.extras import execute_values

        with self.conn.cursor() as cur:
            if len(add):
                execute_values(cur, f"INSERT INTO arrivals ({', '.join(COLUMNS)}) VALUES %s",
                               _values(add, COLUMNS), page_size=5000)
            if len(change):
                execute_values(
                    cur, "UPDATE arrivals a SET catalogue_rows = v.catalogue_rows, kept_url = v.kept_url, mark = v.mark,"
                         " rule = v.rule, rule_date = v.rule_date, marked_at = v.marked_at"
                         f" FROM (VALUES %s) AS v ({', '.join(CHANGES)})"
                         " WHERE a.file_set = v.file_set AND a.delivered = v.delivered",
                    _values(change, CHANGES), page_size=5000,
                    template="(%s, %s::timestamp, %s::smallint, %s::text, %s::text, %s::text, %s::date, %s::timestamptz)")


def _value(column: str, v: Any) -> Any:
    """One value as psycopg2 takes it: no numpy scalars, no NaT or NaN, the stamps of first sight
    and marking as UTC (``timestamptz``), the rest naive UTC (``timestamp``)."""
    import pandas as pd

    if v is None or (not isinstance(v, (str, list, datetime.date)) and pd.isna(v)):
        return None
    if isinstance(v, pd.Timestamp):
        v = v.to_pydatetime()
    if isinstance(v, datetime.datetime) and column in ("first_seen", "marked_at"):
        return v.replace(tzinfo=datetime.timezone.utc)
    if hasattr(v, "item"):
        return v.item()
    return v


def _values(frame: Any, columns: list[str]) -> list[tuple]:
    return [tuple(_value(c, v) for c, v in zip(columns, row)) for row in frame[columns].itertuples(index=False, name=None)]


def run(store: Store, record: Any, rules: tuple[float, list[dict]], dry: bool, now: datetime.datetime | None = None) -> dict:
    """One pass against ``record`` (a :class:`Record`, or a test's stand-in with its four methods):
    see the module's text. ``store`` gives the catalogue's first poll and the kept copies' root."""
    import pandas as pd

    E = record.listed()
    if E.empty:
        return {"added": 0, "marked_again": {}, "kept_since": 0, "joined": 0, "rows": 0, "failing": {}, "backlog": 0, "oldest_hours": None}
    now = pd.Timestamp(now or fetch._utcnow())
    fetched = record.kept()
    first = fetch.first_poll(store) or now
    R = record.read()
    R = _prepare(R if len(R) else _empty_record())
    tie, ordered = rules
    add, change, figures = reckon(E, fetched, R, tie, ordered, pd.Timestamp(first), fetch._parent(store.root), now)
    if dry:
        return figures
    if len(add) or len(change):
        record.write(add, change)
    return {**figures, "backlog": 0, "oldest_hours": None}


def work(store: Store, dry: bool) -> dict:
    """One pass of the duty (the VPO's ``work``): see the module's text."""
    from rapidpipe.db.connection import connect
    from rapidpipe.vpo import scope

    with connect(application_name="rapidpipe-vpo-arrivals") as conn:
        source, _, own = scope.chosen(scope.Record(conn))
        did = run(store, Record(conn), load_rules(own=own), dry)
        if dry:
            conn.rollback()
        else:
            conn.commit()
        return {**did, "scope": source}
