"""List a dataset's rows and, when told to, delete them in one transaction.

Deletion is by dataset, never by run, and is an administrator's deliberate
act (rapid_docs tool.md, What the tool does not have, and foundation.md;
Ben, 2026-12-09): a
dataset is a closed world, its runs sharing its objects, references and
intake and later runs pointing at earlier runs' rows, and the schema has no
cascades. Outside the pipeline, like ``validate_run.py``.

Usage::

    python scripts/delete_dataset.py --dataset NAME
    python scripts/delete_dataset.py --dataset NAME --sql FILE --confirm NAME
    python scripts/delete_dataset.py --dataset NAME --execute --confirm NAME

with the database named as for every rapidpipe command
(``rapidpipe.db.connection``). Stop the dataset's runs first (``rapidpipe
run stop``); the loop resolves exposure ids without touching a run.

``--dataset`` alone is the dry listing, in a read-only transaction: the
dataset's runs, per table the rows that would go, the children that would be
dropped or cleared, and the output prefixes of its runs. It also runs the
foreign-key checks below, so a deletion that would be refused is refused
here. Any login that reads the schema serves, the pipeline's included.

``--sql FILE`` makes the same plan with the same login and writes the whole
deletion as one SQL file, a transaction that runs as the schema's owner (it
drops child tables and builds indexes). On the estate that is how a
dataset is deleted: the owner logs in only on the database host, and
``rapidctl db apply ENV FILE`` (rapid_systems) runs one file there with
``psql -v ON_ERROR_STOP=1``, any error rolling all of it back. The file
names the dataset by literal values and names its jobs by subquery, so it
stays within the 48 KiB rapidctl sends (about 41 KiB at 352 children in
each of the eight split tables, tests/db/test_delete_dataset.py).
``--execute`` runs the same statements on the connection it has, which must
be the owner's, and commits. ``--confirm`` repeats the dataset's name for
either.

The transaction, in order:

- The dataset's ``datasets``, ``runs`` and ``jobs`` rows are locked, and it
  stops if the dataset no longer matches the plan: other runs, another
  number of jobs, or a job neither published nor failed
  (``rapidpipe.foundation.loop.ENDED``).
- Every foreign key into a table that loses rows is checked, children's
  columns included (the children carry none), each child share-locked
  first: a row that stays and names a row that goes (another dataset's job
  naming one of this dataset's jobs as an input, a membership of another
  dataset in one of its objects) stops it, naming the column, the count and
  the first values. A child the plan drops is checked again to hold only
  the dataset's rows.
- The children are dropped or cleared as planned, then the tables lose their
  rows in an order the foreign keys allow, ``datasets`` last. A foreign key
  whose column leads no index gets one for the transaction's length: the
  database checks the key once per removed row, and without one each check
  is a scan.

Which rows are the dataset's is read from the catalog, so a table added
later is covered or refused, never skipped:

- A table with a ``job`` column loses the rows of the dataset's jobs (the
  jobs of its runs), one with a ``run`` column those of its runs, one with
  a ``dataset`` column those naming it; ``datasets`` loses its row and
  ``official`` also the product bindings whose key names it. A table with
  none of these and a foreign key to a table that loses rows is refused,
  named: the script cannot tell which of its rows are the dataset's.
- The rows of ``sources`` and ``xsources`` live in children by date and
  SCA, those of the field-split tables in children by field
  (``rapidpipe.foundation.children``); a parent holds none. A child is
  found as the schema's readers find it, through the date and SCA of the
  dataset's difference images (``catalog_child_name``) or through
  ``job_fields``. Children are shared across datasets: the plan counts each
  child's rows (the slow part, a scan of every candidate child), and one
  holding only the dataset's rows is dropped, any other cleared of them.
  A table with children of another shape is refused.

It deletes no file: the prefixes it prints are left for the administrator
to delete by hand. Its stdout is tab-separated records: ``run`` (id, who,
created, stopped, why), ``rows`` (table, rows planned; a split table's are
its children's), ``children`` (parent, children dropped, children cleared),
``prefix`` (run, the run's prefix ``<root>/<run>/``, or ``none`` when no job
of the run published), after ``--sql`` ``sql`` (file, bytes) and after
``--execute`` ``seconds`` (the transaction's). Exit 0 on success, 64 on a
usage error or a refusal.
"""

from __future__ import annotations

import datetime
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TextIO

import psycopg2.errors
from psycopg2 import sql

from rapidpipe.db.connection import connect
from rapidpipe.exitcodes import ArgumentParser, ExitCode
from rapidpipe.foundation.children import FIELD_PARENTS, PARENTS
from rapidpipe.foundation.loop import ENDED

#: The dataset's jobs, as a subquery a predicate reads; ``{dataset}`` is the name as SQL.
JOBS = "SELECT id FROM jobs WHERE run IN (SELECT id FROM runs WHERE dataset = {dataset})"

#: The foreign keys that are a table's own owner columns: a row they name the dataset's is the dataset's.
OWNER_KEYS = {("job", "jobs"), ("run", "runs"), ("dataset", "datasets")}

#: The dollar-quote tag of the file's blocks; a value holding it is refused.
TAG = "$delete_dataset$"


class Refused(Exception):
    """The deletion cannot be made safely; the message names why."""


@dataclass(frozen=True)
class Table:
    """One table of the schema as the catalog states it."""

    name: str
    columns: frozenset[str]
    parent: str | None = None
    #: the columns that lead a valid, non-partial index
    indexed: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Key:
    """A one-column foreign key: ``table.column`` references ``target.target_column``."""

    table: str
    column: str
    target: str
    target_column: str


@dataclass
class Plan:
    """What deleting a dataset touches, from the catalog alone."""

    #: the tables that lose rows (children excepted), in an order the foreign keys allow
    order: list[str]
    #: each such table's predicate on its own rows (``{dataset}`` the name): true for the dataset's
    owned: dict[str, str]
    #: the foreign keys into those tables, which the refusal check reads
    keys: list[Key]
    #: (table, column) of each such key whose column leads no index
    unindexed: list[tuple[str, str]]
    #: each split table to its children, by name
    children: dict[str, set[str]] = field(default_factory=dict)


@dataclass
class Deletion:
    """One dataset's deletion as planned: what the listing prints and the statements are made from."""

    dataset: str
    plan: Plan
    #: (id, who, created, stopped, why) of each of its runs, by id
    runs: list[tuple]
    #: how many jobs its runs hold
    jobs: int
    #: how many of them are neither published nor failed
    unended: int
    #: each split table to its children that hold the dataset's rows, by name
    children: dict[str, list[str]]
    #: the children holding only the dataset's rows, which are dropped
    dropped: set[str]
    #: each table to the rows planned to go (a split table's over its children)
    rows: dict[str, int]
    #: (run, prefix) of each run some job of which published
    prefixes: list[tuple[int, str]]


def predicate(table: Table) -> str | None:
    """The SQL condition true of ``table``'s rows that are the dataset's, or None when it has no owner column.

    ``{dataset}`` stands for the dataset's name (:func:`owned`). The terms
    are joined bare, so an index on a term's column serves a delete; a
    test of a row outside the dataset wraps it in ``coalesce(..., false)``.
    """
    terms = []
    if table.name == "datasets":
        terms.append("name = {dataset}")
    if "job" in table.columns:
        terms.append(f"job IN ({JOBS})")
    if "run" in table.columns:
        terms.append("run IN (SELECT id FROM runs WHERE dataset = {dataset})")
    if "dataset" in table.columns:
        terms.append("dataset = {dataset}")
    if table.name == "official":
        terms.append("key ->> 'dataset' = {dataset}")
    return f"({' OR '.join(terms)})" if terms else None


def owned(template: str, dataset: sql.Composable) -> sql.Composed:
    """A predicate of :func:`predicate` (or :data:`JOBS`) with ``dataset`` for the name."""
    return sql.SQL(template).format(dataset=dataset)


def plan(tables: list[Table], keys: list[Key]) -> Plan:
    """The tables a dataset's deletion touches, their order and the keys it must check.

    Parameters
    ----------
    tables : list of Table
        Every table of the schema, children included.
    keys : list of Key
        Every one-column foreign key between them.

    Returns
    -------
    Plan

    Raises
    ------
    Refused
        A table with no owner column references a table that loses rows,
        or a table that loses rows has children the script cannot find.
    """
    by_name = {t.name: t for t in tables}
    children: dict[str, set[str]] = {}
    for t in tables:
        if t.parent is not None:
            children.setdefault(t.parent, set()).add(t.name)
    own = {t.name: p for t in tables if t.parent is None and (p := predicate(t)) is not None}
    for parent in children:
        if parent in own and parent not in PARENTS + FIELD_PARENTS:
            raise Refused(f"{parent} has child tables this script cannot find a dataset's rows in")
    # A child's rows go before any table's (it carries no key by design; its parent's are checked over it).
    into = [k for k in keys if k.target in own and k.table != k.target and by_name[k.table].parent is None]
    for k in into:
        if by_name[k.table].parent is None and k.table not in own:
            raise Refused(f"{k.table} references {k.target} and has no job, run or dataset column:"
                          " this script cannot tell which of its rows are the dataset's")
    order, done = [], set()
    while len(order) < len(own):
        ready = sorted(t for t in own if t not in done
                       and all(k.table in done or k.table not in own for k in into if k.target == t))
        if not ready:
            raise Refused(f"the foreign keys among {sorted(set(own) - done)} form a cycle")
        order += ready
        done |= set(ready)
    unindexed = sorted({(k.table, k.column) for k in into
                        if k.table in own and k.column not in by_name[k.table].indexed})
    return Plan(order, own, into, unindexed, children)


def read_catalog(cur) -> tuple[list[Table], list[Key]]:
    """The tables of schema ``public`` and their one-column foreign keys, from the catalog."""
    cur.execute(
        "SELECT c.relname,"
        " array(SELECT a.attname::text FROM pg_attribute a"
        "       WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped),"
        " (SELECT p.relname FROM pg_inherits i JOIN pg_class p ON p.oid = i.inhparent"
        "  WHERE i.inhrelid = c.oid),"
        " array(SELECT a.attname::text FROM pg_index x"
        "       JOIN pg_attribute a ON a.attrelid = x.indrelid AND a.attnum = x.indkey[0]"
        "       WHERE x.indrelid = c.oid AND x.indisvalid AND x.indpred IS NULL)"
        " FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'public'"
        " WHERE c.relkind IN ('r', 'p')")
    tables = [Table(name, frozenset(columns), parent, frozenset(indexed))
              for name, columns, parent, indexed in cur.fetchall()]
    cur.execute(
        "SELECT r.relname, a.attname, f.relname, af.attname, cardinality(k.conkey)"
        " FROM pg_constraint k"
        " JOIN pg_class r ON r.oid = k.conrelid"
        " JOIN pg_namespace n ON n.oid = r.relnamespace AND n.nspname = 'public'"
        " JOIN pg_class f ON f.oid = k.confrelid"
        " JOIN pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = k.conkey[1]"
        " JOIN pg_attribute af ON af.attrelid = k.confrelid AND af.attnum = k.confkey[1]"
        " WHERE k.contype = 'f'")
    keys = []
    for table, column, target, target_column, width in cur.fetchall():
        if width != 1:
            raise Refused(f"{table} has a foreign key of {width} columns, which this script does not read")
        keys.append(Key(table, column, target, target_column))
    return tables, keys


def run_prefix(prefix: str, run: int, stage: str, job: int, attempt: int) -> str:
    """A job's run prefix, ``<root>/<run>/``, from its attempt prefix ``<root>/<run>/<stage>/<job>/<attempt>/``.

    A prefix of any other shape is returned whole, so no file is left unnamed.
    """
    tail = f"/{run}/{stage}/{job}/{attempt}/"
    return prefix[:-len(tail)] + f"/{run}/" if prefix.endswith(tail) else prefix


def _candidate_children(cur, the_plan: Plan, name: sql.Composable) -> dict[str, list[str]]:
    """Each split table's children that can hold the dataset's rows, as the schema's readers find them."""
    found: dict[str, list[str]] = {}
    cur.execute(owned(f"SELECT DISTINCT field FROM job_fields WHERE job IN ({JOBS})", name))
    fields = [f for (f,) in cur.fetchall()]
    for parent in FIELD_PARENTS:
        names = {f"{parent}_{f}" for f in fields}
        found[parent] = sorted(names & the_plan.children.get(parent, set()))
    for parent in PARENTS:
        cur.execute(sql.SQL("SELECT DISTINCT catalog_child_name({}, coalesce(l.mjdobs, d.jd - 2400000.5),"
                            " d.sca) FROM diffimages d LEFT JOIN l2files l ON l.rid = d.rid"
                            " WHERE d.job IN ({})").format(sql.Literal(parent), owned(JOBS, name)))
        names = {n for (n,) in cur.fetchall()}
        found[parent] = sorted(names & the_plan.children.get(parent, set()))
    return found


def survey(cur, dataset: str) -> Deletion:
    """Plan ``dataset``'s deletion from reads alone: its runs, jobs, children and rows.

    Raises
    ------
    Refused
        The dataset does not exist or a table cannot be classified.
    """
    name = sql.Literal(dataset)
    cur.execute("SELECT 1 FROM datasets WHERE name = %s", (dataset,))
    if cur.fetchone() is None:
        raise Refused(f"dataset {dataset!r} does not exist")
    the_plan = plan(*read_catalog(cur))
    cur.execute("SELECT id, who, created, stopped, why FROM runs WHERE dataset = %s ORDER BY id", (dataset,))
    runs = cur.fetchall()
    cur.execute(sql.SQL("SELECT count(*), count(*) FILTER (WHERE state <> ALL ({})) FROM jobs"
                        " WHERE id IN ({})").format(sql.Literal(list(ENDED)), owned(JOBS, name)))
    jobs, unended = cur.fetchone()
    children = _candidate_children(cur, the_plan, name)
    rows: dict[str, int] = {}
    dropped: set[str] = set()
    for parent, names in children.items():
        for child in names:
            cur.execute(sql.SQL("SELECT count(*) FILTER (WHERE {}), count(*) FROM ONLY {}").format(
                owned(the_plan.owned[parent], name), sql.Identifier(child)))
            own, total = cur.fetchone()
            rows[parent] = rows.get(parent, 0) + own
            if own == total:
                dropped.add(child)
    for table in the_plan.order:
        cur.execute(sql.SQL("SELECT count(*) FROM ONLY {} WHERE {}").format(
            sql.Identifier(table), owned(the_plan.owned[table], name)))
        rows[table] = rows.get(table, 0) + cur.fetchone()[0]
    cur.execute(sql.SQL("SELECT run, stage, id, published_attempt, manifest ->> 'prefix' FROM jobs"
                        " WHERE id IN ({}) AND manifest ? 'prefix'").format(owned(JOBS, name)))
    prefixes = sorted({(r[0], run_prefix(r[4], *r[:4])) for r in cur.fetchall()})
    return Deletion(dataset, the_plan, runs, jobs, unended, children, dropped, rows, prefixes)


def _block(body: sql.Composed, conn) -> str:
    """An anonymous code block of ``body``, rendered; a body that would end its quoting early is refused."""
    text = body.as_string(conn)
    if TAG in text:
        raise Refused(f"a value holds {TAG}, which quotes the file's blocks")
    return f"DO {TAG}\n{text}\n{TAG}"


def guard(d: Deletion, conn) -> str:
    """The first statement: the dataset's rows locked and the plan's runs, jobs and their ends confirmed."""
    name = sql.Literal(d.dataset)
    return _block(sql.SQL("""BEGIN
    PERFORM 1 FROM datasets WHERE name = {name} FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'dataset % does not exist', {name};
    END IF;
    PERFORM 1 FROM runs WHERE dataset = {name} FOR UPDATE;
    PERFORM 1 FROM jobs WHERE run IN (SELECT id FROM runs WHERE dataset = {name}) FOR UPDATE;
    IF array(SELECT id FROM runs WHERE dataset = {name} ORDER BY id) <> {runs}::bigint[] THEN
        RAISE EXCEPTION 'dataset %: its runs are not the planned %', {name}, {runs}::bigint[];
    END IF;
    IF (SELECT count(*) FROM jobs WHERE run IN (SELECT id FROM runs WHERE dataset = {name})) <> {jobs} THEN
        RAISE EXCEPTION 'dataset %: its runs do not hold the planned % jobs', {name}, {jobs};
    END IF;
    IF EXISTS (SELECT FROM jobs WHERE run IN (SELECT id FROM runs WHERE dataset = {name})
               AND state <> ALL ({ended})) THEN
        RAISE EXCEPTION 'dataset %: a job of it is neither published nor failed; stop its runs', {name};
    END IF;
END""").format(name=name, runs=sql.Literal([r[0] for r in d.runs]), jobs=sql.Literal(d.jobs),
               ended=sql.Literal(list(ENDED))), conn)


def checks(d: Deletion, conn, remove: bool) -> str:
    """The block that checks every table and child keeping rows and, with ``remove``, drops or clears children.

    For each table with a foreign key into a table that loses rows, and each
    split table, the table itself and its children: no row outside the
    dataset names a row that goes. With ``remove``, each child is first
    share-locked (no other dataset's writer adds a row until it commits), a
    child to drop is checked to hold only the dataset's rows, and once
    nothing is refused the children are dropped or cleared. Children are
    named by their suffix after ``<parent>_``, which keeps the file small.
    The dataset's name is ``$1`` in the dynamic statements.
    """
    p, param = d.plan, sql.SQL("$1")
    rows = []
    for table in sorted({k.table for k in p.keys if (k.column, k.target) not in OWNER_KEYS} | set(d.children)):
        keys = [k for k in p.keys if k.table == table and (k.column, k.target) not in OWNER_KEYS]
        names = d.children.get(table, [])
        suffixes = {n: n[len(table) + 1:] for n in names if n.startswith(table + "_")}
        if len(suffixes) != len(names):
            raise Refused(f"a child of {table} is not named {table}_<suffix>")
        rows.append(sql.SQL("({}, {}, {}::text[], {}::text[], {}::text[], {}::text[], {}::text[])").format(
            sql.Literal(table), sql.Literal(owned(p.owned[table], param).as_string(conn)),
            sql.Literal([suffixes[n] for n in names if n in d.dropped]),
            sql.Literal([suffixes[n] for n in names if n not in d.dropped]),
            sql.Literal([k.column for k in keys]),
            sql.Literal([f"{k.target}.{k.target_column}" for k in keys]),
            sql.Literal([sql.SQL("SELECT {} FROM ONLY {} WHERE {}").format(
                sql.Identifier(k.target_column), sql.Identifier(k.target),
                owned(p.owned[k.target], param)).as_string(conn) for k in keys])))
    lock = """
            IF s IS NOT NULL THEN
                EXECUTE format('LOCK TABLE ONLY %I IN SHARE MODE', relation);
            END IF;"""
    recheck = """
            IF s = ANY (t.dropped) THEN
                EXECUTE format('SELECT EXISTS (SELECT FROM ONLY %I WHERE NOT coalesce(%s, false))',
                               relation, t.own) INTO other USING dataset;
                IF other THEN
                    refused := refused || format(E'\\n  %s holds rows of another dataset since the plan', relation);
                END IF;
                drops := drops || relation;
            ELSIF s IS NOT NULL THEN
                clears := clears || relation;
                clear_owns := clear_owns || t.own;
            END IF;"""
    removal = """
    FOREACH s IN ARRAY drops LOOP
        EXECUTE format('DROP TABLE %I', s);
    END LOOP;
    FOR i IN 1 .. coalesce(array_length(clears, 1), 0) LOOP
        EXECUTE format('DELETE FROM ONLY %I WHERE %s', clears[i], clear_owns[i]) USING dataset;
    END LOOP;"""
    return _block(sql.SQL("""DECLARE
    dataset constant text := {name};
    t record; s text; relation text; i integer; n bigint; first text; other boolean;
    refused text := ''; drops text[] := '{{}}'; clears text[] := '{{}}'; clear_owns text[] := '{{}}';
BEGIN
    FOR t IN SELECT * FROM (VALUES
        {rows}
    ) AS v(parent, own, dropped, cleared, columns, targets, queries) LOOP
        FOREACH s IN ARRAY ARRAY[NULL]::text[] || t.dropped || t.cleared LOOP
            relation := coalesce(t.parent || '_' || s, t.parent);""" + (lock if remove else "") + """
            FOR i IN 1 .. coalesce(array_length(t.columns, 1), 0) LOOP
                EXECUTE format('SELECT count(*), array_to_string((array_agg(DISTINCT %1$I ORDER BY %1$I))[1:5], '', '')'
                               ' FROM ONLY %2$I WHERE NOT coalesce(%3$s, false) AND %1$I IN (%4$s)',
                               t.columns[i], relation, t.own, t.queries[i]) INTO n, first USING dataset;
                IF n > 0 THEN
                    refused := refused || format(E'\\n  %s.%s: %s row(s) outside the dataset name %s %s',
                                                 relation, t.columns[i], n, t.targets[i], first);
                END IF;
            END LOOP;""" + (recheck if remove else "") + """
        END LOOP;
    END LOOP;
    IF refused <> '' THEN
        RAISE EXCEPTION 'rows outside the dataset name rows it would remove:%', refused;
    END IF;""" + (removal if remove else "") + """
END""").format(name=sql.Literal(d.dataset), rows=sql.SQL(",\n        ").join(rows)), conn)


def statements(d: Deletion, conn) -> list[str]:
    """The deletion's statements, which ``--execute`` runs and ``--sql`` writes between BEGIN and COMMIT."""
    p, name = d.plan, sql.Literal(d.dataset)
    indexes = [(sql.Identifier(f"delete_dataset_{n}"), table, column)
               for n, (table, column) in enumerate(p.unindexed)]
    out = [guard(d, conn), checks(d, conn, remove=True)]
    out += [sql.SQL("CREATE INDEX {} ON {} ({})").format(index, sql.Identifier(table), sql.Identifier(column))
            .as_string(conn) for index, table, column in indexes]
    out += [sql.SQL("DELETE FROM ONLY {} WHERE {}").format(sql.Identifier(table), owned(p.owned[table], name))
            .as_string(conn) for table in p.order]
    out += [sql.SQL("DROP INDEX {}").format(index).as_string(conn) for index, _, _ in indexes]
    return out


def _commit() -> str:
    """The commit the script was read from, ``-dirty`` when its checkout differs, or ``unknown``."""
    try:
        return subprocess.run(["git", "-C", str(Path(__file__).resolve().parent), "describe", "--always",
                               "--abbrev=40", "--dirty", "--exclude=*"], capture_output=True, text=True,
                              check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def sql_file(d: Deletion, conn) -> str:
    """The whole deletion as one SQL file: a header, then the statements in one transaction."""
    header = [f"-- delete_dataset.py --sql: dataset {d.dataset!r} removed in one transaction.",
              f"-- Generated {datetime.datetime.now(datetime.timezone.utc):%Y-%m-%dT%H:%M:%SZ}"
              f" from rapid commit {_commit()}.",
              "-- Run as the schema's owner, as one transaction that stops at any error:",
              "--   rapidctl db apply ENV FILE   (psql -X -v ON_ERROR_STOP=1 -U postgres -f FILE)",
              f"-- Planned: runs {', '.join(str(r[0]) for r in d.runs) or 'none'}; {d.jobs} jobs.",
              "-- Planned rows per table (a split table's over its children):"]
    header += [f"--   {table} {d.rows[table]}" for table in sorted(d.rows)]
    header += ["-- Planned children per split table (dropped, cleared):"]
    header += [f"--   {parent} {sum(c in d.dropped for c in names)} {sum(c not in d.dropped for c in names)}"
               for parent, names in sorted(d.children.items())]
    return "\n".join(header + ["", "BEGIN;", *(f"{s};" for s in statements(d, conn)), "COMMIT;", ""])


def delete_dataset(conn, dataset: str, out: TextIO, execute: bool = False, sql_path: Path | None = None) -> int:
    """List the dataset's rows; with ``sql_path`` write its deletion there, with ``execute`` run it; return the exit code.

    Parameters
    ----------
    conn : psycopg2 connection
        Autocommit off, no transaction open. The plan is read in a
        read-only transaction that rolls back; ``execute`` then runs the
        statements of :func:`statements` in one transaction and commits,
        or rolls back on any error.
    dataset : str
        The dataset's name in ``datasets``.
    out : text stream
        Where the records go (the module docstring states them).
    execute : bool
        Remove the rows.
    sql_path : Path, optional
        Write the deletion to this file instead.

    Returns
    -------
    int
        0.

    Raises
    ------
    Refused
        The dataset does not exist, a table cannot be classified, a row
        outside the dataset names one of its rows, a job has not ended (for
        ``execute`` or ``sql_path``), or the database no longer matches the
        plan; nothing is removed.
    """
    started = time.perf_counter()
    conn.set_session(readonly=True)
    try:
        with conn.cursor() as cur:
            d = survey(cur, dataset)
            try:
                cur.execute(checks(d, conn, remove=False))
            except psycopg2.errors.RaiseException as refusal:
                raise Refused(refusal.diag.message_primary) from None
        conn.rollback()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.set_session(readonly=False)
    if (execute or sql_path) and d.unended:
        raise Refused(f"{d.unended} job(s) of dataset {dataset!r} are neither published nor failed;"
                      " stop its runs (rapidpipe run stop) and let them end")
    if execute:
        started = time.perf_counter()
        try:
            with conn.cursor() as cur:
                for statement in statements(d, conn):
                    cur.execute(statement)
            conn.commit()
        except psycopg2.errors.RaiseException as refusal:
            conn.rollback()
            raise Refused(refusal.diag.message_primary) from None
        except BaseException:
            conn.rollback()
            raise
    elif sql_path is not None:
        sql_path.write_text(sql_file(d, conn))
    for run_id, who, created, stopped, why in d.runs:
        out.write(f"run\t{run_id}\t{who}\t{created.isoformat()}\t"
                  f"{stopped.isoformat() if stopped else '-'}\t{why}\n")
    for parent, names in d.children.items():
        dropped = sum(c in d.dropped for c in names)
        out.write(f"children\t{parent}\t{dropped}\t{len(names) - dropped}\n")
    for table in sorted(d.rows):
        out.write(f"rows\t{table}\t{d.rows[table]}\n")
    published = {run for run, _ in d.prefixes}
    for run_id, prefix in d.prefixes:
        out.write(f"prefix\t{run_id}\t{prefix}\n")
    for run_id, *_ in d.runs:
        if run_id not in published:
            out.write(f"prefix\t{run_id}\tnone\n")
    if sql_path is not None:
        out.write(f"sql\t{sql_path}\t{sql_path.stat().st_size}\n")
    if execute:
        out.write(f"seconds\t{time.perf_counter() - started:.1f}\n")
    return int(ExitCode.SUCCESS)


def main(argv: list[str] | None = None) -> int:
    """The command line; the module docstring states it."""
    parser = ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dataset", required=True, help="the dataset's name")
    parser.add_argument("--sql", type=Path, metavar="FILE",
                        help="write the deletion as one SQL file for the schema's owner to run")
    parser.add_argument("--execute", action="store_true", help="remove its rows on this connection")
    parser.add_argument("--confirm", help="the dataset's name again, required with --sql or --execute")
    args = parser.parse_args(argv)
    acting = args.execute or args.sql is not None
    if args.execute and args.sql is not None:
        print("--sql and --execute together; nothing written or removed", file=sys.stderr)
        return int(ExitCode.USAGE)
    if acting and args.confirm != args.dataset:
        print(f"--confirm {args.confirm!r} is not --dataset {args.dataset!r}; nothing written or removed",
              file=sys.stderr)
        return int(ExitCode.USAGE)
    if args.confirm is not None and not acting:
        print("--confirm without --sql or --execute; nothing removed", file=sys.stderr)
        return int(ExitCode.USAGE)
    with connect(application_name="delete_dataset") as conn:
        try:
            return delete_dataset(conn, args.dataset, sys.stdout, execute=args.execute, sql_path=args.sql)
        except Refused as refusal:
            print(f"refused: {refusal}; nothing removed", file=sys.stderr)
            return int(ExitCode.USAGE)


if __name__ == "__main__":
    sys.exit(main())
