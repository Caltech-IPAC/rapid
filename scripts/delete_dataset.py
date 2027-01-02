"""List a dataset's rows and, when told to, delete them in one transaction.

Deletion is by dataset, never by run, and is an administrator's deliberate
act (rapid_docs tool.md, What the tool does not have, and foundation.md): a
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
dataset's runs, per table the rows that would go, and the output prefixes
of its runs. It also runs the
foreign-key checks below, so a deletion that would be refused is refused
here. Any login that reads the schema serves, the pipeline's included.

``--sql FILE`` makes the same plan with the same login and writes the whole
deletion as one SQL file, a transaction that runs as the schema's owner (it
builds indexes). On the estate that is how a
dataset is deleted: the owner logs in only on the database host, and
``rapidctl db apply ENV FILE`` (rapid_systems) runs one file there with
``psql -v ON_ERROR_STOP=1``, any error rolling all of it back. The file
names the dataset by literal values and names its jobs by subquery, so it
stays far within the 48 KiB rapidctl sends (tests/db/test_delete_dataset.py).
``--execute`` runs the same statements on the connection it has, which must
be the owner's, and commits. ``--confirm`` repeats the dataset's name for
either.

The transaction, in order:

- The dataset's ``datasets``, ``runs`` and ``jobs`` rows are locked, and it
  stops if the dataset no longer matches the plan: other runs, another
  number of jobs, or a job neither published nor failed
  (``rapidpipe.foundation.loop.ENDED``).
- Every column naming a row of a table that loses rows is checked, a foreign
  key or one of the tables divided by sky, which declare none (:data:`UNDECLARED`)
  and are share-locked first: a row that stays and names a row that goes
  (another dataset's job naming one of this dataset's jobs as an input, a
  membership of another dataset in one of its objects) stops it, naming the
  column, the count and the first values.
- The tables lose their rows in an order the references allow, ``datasets``
  last. A foreign key whose column leads no index gets one for the
  transaction's length: the database checks the key once per removed row, and
  without one each check is a scan.

Which rows are the dataset's is read from the catalog, so a table added
later is covered or refused, never skipped:

- A table with a ``job`` column loses the rows of the dataset's jobs (the
  jobs of its runs), one with a ``run`` column those of its runs, one with
  a ``dataset`` column those naming it; ``datasets`` loses its row and
  ``official`` also the product bindings whose key names it. A table with
  none of these and a foreign key to a table that loses rows is refused,
  named: the script cannot tell which of its rows are the dataset's.

A table divided by sky (``database/schema.sql``) is one table here: its pieces
are the database's business, and stay.

It deletes no file: the prefixes it prints are left for the administrator
to delete by hand. Its stdout is tab-separated records: ``run`` (id, who,
created, stopped, why), ``rows`` (table, rows planned),
``prefix`` (run, the run's prefix ``<root>/<run>/``, or ``none`` when no job
of the run published), ``root`` (a version label of the dataset and the prefix
that holds all its products, ``<store's bucket>/<label>/``, or ``none`` when no
job of it published), after ``--sql`` ``sql`` (file, bytes) and after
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
    #: the columns that lead a valid, non-partial index
    indexed: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Key:
    """``table.column`` references ``target.target_column``: a foreign key, or one of :data:`UNDECLARED`."""

    table: str
    column: str
    target: str
    target_column: str


#: The references to jobs of the tables divided by sky, which declare no foreign key
#: (database/schema.sql, "The pieces of the divided tables").
UNDECLARED = [Key(table, column, "jobs", "id") for table, columns in (
    ("sources", ("job",)), ("xsources", ("job",)), ("xsource_scores", ("job",)),
    ("objects", ("job",)), ("xobjects", ("job",)),
    ("memberships", ("job", "object_job", "source_job")),
    ("xmemberships", ("job", "object_job", "source_job")), ("forced", ("job",))) for column in columns]


@dataclass
class Plan:
    """What deleting a dataset touches, from the catalog alone."""

    #: the tables that lose rows, in an order the references allow
    order: list[str]
    #: each such table's predicate on its own rows (``{dataset}`` the name): true for the dataset's
    owned: dict[str, str]
    #: the references into those tables, which the refusal check reads
    keys: list[Key]
    #: (table, column) of each foreign key among them whose column leads no index
    unindexed: list[tuple[str, str]]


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
    #: each table to the rows planned to go
    rows: dict[str, int]
    #: (run, prefix) of each run some job of which published
    prefixes: list[tuple[int, str]]
    #: (label, the prefix all its products are under or None) of each version label with a store
    roots: list[tuple[str, str | None]] = field(default_factory=list)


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
        Every table of the schema.
    keys : list of Key
        Every reference between them.

    Returns
    -------
    Plan

    Raises
    ------
    Refused
        A table with no owner column references a table that loses rows.
    """
    by_name = {t.name: t for t in tables}
    own = {t.name: p for t in tables if (p := predicate(t)) is not None}
    into = [k for k in keys if k.target in own and k.table != k.target]
    for k in into:
        if k.table not in own:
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
                        if k not in UNDECLARED and k.column not in by_name[k.table].indexed})
    return Plan(order, own, into, unindexed)


def read_catalog(cur) -> tuple[list[Table], list[Key]]:
    """The tables of schema ``public`` and the references between them, from the catalog and :data:`UNDECLARED`."""
    cur.execute(
        "SELECT c.relname,"
        " array(SELECT a.attname::text FROM pg_attribute a"
        "       WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped),"
        " array(SELECT a.attname::text FROM pg_index x"
        "       JOIN pg_attribute a ON a.attrelid = x.indrelid AND a.attnum = x.indkey[0]"
        "       WHERE x.indrelid = c.oid AND x.indisvalid AND x.indpred IS NULL)"
        " FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'public'"
        " WHERE c.relkind IN ('r', 'p') AND NOT c.relispartition")
    tables = [Table(name, frozenset(columns), frozenset(indexed)) for name, columns, indexed in cur.fetchall()]
    cur.execute(
        "SELECT r.relname, a.attname, f.relname, af.attname, cardinality(k.conkey)"
        " FROM pg_constraint k"
        " JOIN pg_class r ON r.oid = k.conrelid"
        " JOIN pg_namespace n ON n.oid = r.relnamespace AND n.nspname = 'public'"
        " JOIN pg_class f ON f.oid = k.confrelid"
        " JOIN pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = k.conkey[1]"
        " JOIN pg_attribute af ON af.attrelid = k.confrelid AND af.attnum = k.confkey[1]"
        " WHERE k.contype = 'f'")
    names = {t.name for t in tables}
    keys = [k for k in UNDECLARED if k.table in names]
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


def survey(cur, dataset: str) -> Deletion:
    """Plan ``dataset``'s deletion from reads alone: its runs, jobs and rows.

    Raises
    ------
    Refused
        The dataset does not exist or a table cannot be classified.
    """
    name = sql.Literal(dataset)
    cur.execute("SELECT 1 FROM datasets WHERE name = %s", (dataset,))
    if cur.fetchone() is None:
        raise Refused(f"dataset {dataset!r} does not exist")
    tables, keys = read_catalog(cur)
    the_plan = plan(tables, keys)
    cur.execute("SELECT id, who, created, stopped, why FROM runs WHERE dataset = %s ORDER BY id", (dataset,))
    runs = cur.fetchall()
    cur.execute(sql.SQL("SELECT count(*), count(*) FILTER (WHERE state <> ALL ({})) FROM jobs"
                        " WHERE id IN ({})").format(sql.Literal(list(ENDED)), owned(JOBS, name)))
    jobs, unended = cur.fetchone()
    rows: dict[str, int] = {}
    for table in the_plan.order:
        cur.execute(sql.SQL("SELECT count(*) FROM {} WHERE {}").format(
            sql.Identifier(table), owned(the_plan.owned[table], name)))
        rows[table] = cur.fetchone()[0]
    cur.execute(sql.SQL("SELECT run, stage, id, published_attempt, manifest ->> 'prefix' FROM jobs"
                        " WHERE id IN ({}) AND manifest ? 'prefix'").format(owned(JOBS, name)))
    prefixes = sorted({(r[0], run_prefix(r[4], *r[:4])) for r in cur.fetchall()})
    roots = []
    if any(t.name == "processing_versions" and "store" in t.columns for t in tables):
        cur.execute("SELECT v.label, v.run FROM processing_versions v JOIN runs r ON r.id = v.run"
                    " WHERE r.dataset = %s AND v.store IS NOT NULL ORDER BY v.label", (dataset,))
        for label, run in cur.fetchall():
            tail = f"/{label}/{run}/"
            roots.append((label, next((p[:-len(f"{run}/")] for r, p in prefixes if r == run and p.endswith(tail)), None)))
    return Deletion(dataset, the_plan, runs, jobs, unended, rows, prefixes, roots)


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
    """The block that refuses when a row outside the dataset names a row that goes.

    Every column naming another table's row is read, but a table's own owner
    columns (:data:`OWNER_KEYS`). With ``remove``, the tables whose references
    the database does not itself keep are first share-locked, so no other
    dataset's writer adds such a row until the deletion commits.
    """
    p, name = d.plan, sql.Literal(d.dataset)
    keys = [k for k in p.keys if (k.column, k.target) not in OWNER_KEYS]
    locked = sorted({k.table for k in keys if k in UNDECLARED}) if remove else []
    body = [sql.SQL("    LOCK TABLE {} IN SHARE MODE;\n").format(sql.Identifier(t)) for t in locked]
    body += [sql.SQL("""    SELECT count(*), array_to_string((array_agg(DISTINCT {column} ORDER BY {column}))[1:5], ', ')
        INTO n, first FROM {table} WHERE NOT coalesce({own}, false)
        AND {column} IN (SELECT {target_column} FROM {target} WHERE {target_own});
    IF n > 0 THEN
        refused := refused || format(E'\\n  %s: %s row(s) outside the dataset name %s %s', {where}, n, {named}, first);
    END IF;
""").format(column=sql.Identifier(k.column), table=sql.Identifier(k.table), own=owned(p.owned[k.table], name),
           target_column=sql.Identifier(k.target_column), target=sql.Identifier(k.target),
           target_own=owned(p.owned[k.target], name), where=sql.Literal(f"{k.table}.{k.column}"),
           named=sql.Literal(f"{k.target}.{k.target_column}")) for k in keys]
    return _block(sql.SQL("""DECLARE
    n bigint; first text; refused text := '';
BEGIN
{body}    IF refused <> '' THEN
        RAISE EXCEPTION 'rows outside the dataset name rows it would remove:%', refused;
    END IF;
END""").format(body=sql.Composed(body)), conn)


def statements(d: Deletion, conn) -> list[str]:
    """The deletion's statements, which ``--execute`` runs and ``--sql`` writes between BEGIN and COMMIT."""
    p, name = d.plan, sql.Literal(d.dataset)
    indexes = [(sql.Identifier(f"delete_dataset_{n}"), table, column)
               for n, (table, column) in enumerate(p.unindexed)]
    out = [guard(d, conn), checks(d, conn, remove=True)]
    out += [sql.SQL("CREATE INDEX {} ON {} ({})").format(index, sql.Identifier(table), sql.Identifier(column))
            .as_string(conn) for index, table, column in indexes]
    out += [sql.SQL("DELETE FROM {} WHERE {}").format(sql.Identifier(table), owned(p.owned[table], name))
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
              "-- Planned rows per table:"]
    header += [f"--   {table} {d.rows[table]}" for table in sorted(d.rows)]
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
    for table in sorted(d.rows):
        out.write(f"rows\t{table}\t{d.rows[table]}\n")
    published = {run for run, _ in d.prefixes}
    for run_id, prefix in d.prefixes:
        out.write(f"prefix\t{run_id}\t{prefix}\n")
    for run_id, *_ in d.runs:
        if run_id not in published:
            out.write(f"prefix\t{run_id}\tnone\n")
    for label, root in d.roots:
        out.write(f"root\t{label}\t{root or 'none'}\n")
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
