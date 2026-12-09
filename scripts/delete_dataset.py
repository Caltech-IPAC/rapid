"""List a dataset's rows and, when told to, delete them in one transaction.

Deletion is by dataset, never by run, and is an administrator's deliberate
act (rapid_docs tool.md, What the tool does not have, and foundation.md;
Ben, 2026-12-09): a
dataset is a closed world, its runs sharing its objects, references and
intake and later runs pointing at earlier runs' rows, and the schema has no
cascades. Outside the pipeline, like ``validate_run.py``.

Usage::

    python scripts/delete_dataset.py --dataset NAME
    python scripts/delete_dataset.py --dataset NAME --execute --confirm NAME

with the database named as for every rapidpipe command
(``rapidpipe.db.connection``), as the schema's owner: it deletes rows, drops
child tables and builds indexes. Stop the dataset's runs first (``rapidpipe
run stop``); the loop resolves exposure ids without touching a run.

``--dataset`` alone is the dry listing, in a read-only transaction: the
dataset's runs, per table the rows that would go, and the output prefixes
of its runs. With ``--execute`` and the name typed again in ``--confirm``,
one transaction removes them and commits; any error rolls all of it back
and exits non-zero. It deletes no file: the prefixes it prints are left for
the administrator to delete by hand.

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
  ``job_fields``. Children are shared across datasets, so a child holding
  only the dataset's rows is dropped and any other loses the dataset's rows.
  A table with children of another shape is refused.
- Before anything is removed, every foreign key into a table that loses
  rows is checked, children's columns included (the children carry none):
  a row that stays and names a row that goes (another dataset's job naming
  one of this dataset's jobs as an input, a membership of another dataset in
  one of its objects) refuses the deletion, naming the column, the count
  and the first values.
- The tables lose their rows in an order the foreign keys allow, the
  children first and ``datasets`` last. A foreign key whose column leads no
  index gets one for the transaction's length, dropped before it commits:
  the database checks the key once per removed row, and without one each
  check is a scan.
- The dataset's ``datasets``, ``runs`` and ``jobs`` rows are locked first,
  so nothing of it is recorded or published while the transaction runs.

Its stdout is tab-separated records: ``run`` (id, who, created, stopped,
why), ``rows`` (table, rows; a split table's are its children's),
``children`` (parent, children dropped, children shared), ``prefix`` (run,
the run's prefix ``<root>/<run>/``, or ``none`` when no job of the run
published), and, after ``--execute``, ``seconds`` (the transaction's).
Exit 0 on success, 64 on a usage error or a refusal.
"""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass, field
from typing import TextIO

from psycopg2 import sql

from rapidpipe.db.connection import connect
from rapidpipe.exitcodes import ArgumentParser, ExitCode
from rapidpipe.foundation.children import FIELD_PARENTS, PARENTS

#: The dataset's jobs, as a subquery a predicate reads.
JOBS = "SELECT id FROM jobs WHERE run IN (SELECT id FROM runs WHERE dataset = %(dataset)s)"


#: The foreign keys that are a table's own owner columns: a row they name the dataset's is the dataset's.
OWNER_KEYS = {("job", "jobs"), ("run", "runs"), ("dataset", "datasets")}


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
    #: each such table's predicate on its own rows: true for the dataset's
    owned: dict[str, str]
    #: the foreign keys into those tables, which the refusal check reads
    keys: list[Key]
    #: (table, column) of each such key whose column leads no index
    unindexed: list[tuple[str, str]]
    #: each split table to its children, by name
    children: dict[str, set[str]] = field(default_factory=dict)


def predicate(table: Table) -> str | None:
    """The SQL condition true of ``table``'s rows that are the dataset's, or None when it has no owner column."""
    terms = []
    if table.name == "datasets":
        terms.append("name = %(dataset)s")
    if "job" in table.columns:
        terms.append(f"job IN ({JOBS})")
    if "run" in table.columns:
        terms.append("run IN (SELECT id FROM runs WHERE dataset = %(dataset)s)")
    if "dataset" in table.columns:
        terms.append("dataset = %(dataset)s")
    if table.name == "official":
        terms.append("key ->> 'dataset' = %(dataset)s")
    return f"coalesce({' OR '.join(terms)}, false)" if terms else None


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
    owned = {t.name: p for t in tables if t.parent is None and (p := predicate(t)) is not None}
    for parent in children:
        if parent in owned and parent not in PARENTS + FIELD_PARENTS:
            raise Refused(f"{parent} has child tables this script cannot find a dataset's rows in")
    # A child's rows go before any table's (it carries no key by design; its parent's are checked over it).
    into = [k for k in keys if k.target in owned and k.table != k.target and by_name[k.table].parent is None]
    for k in into:
        if by_name[k.table].parent is None and k.table not in owned:
            raise Refused(f"{k.table} references {k.target} and has no job, run or dataset column:"
                          " this script cannot tell which of its rows are the dataset's")
    order, done = [], set()
    while len(order) < len(owned):
        ready = sorted(t for t in owned if t not in done
                       and all(k.table in done or k.table not in owned for k in into if k.target == t))
        if not ready:
            raise Refused(f"the foreign keys among {sorted(set(owned) - done)} form a cycle")
        order += ready
        done |= set(ready)
    unindexed = sorted({(k.table, k.column) for k in into
                        if k.table in owned and k.column not in by_name[k.table].indexed})
    return Plan(order, owned, into, unindexed, children)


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


def _candidate_children(cur, the_plan: Plan, params: dict) -> dict[str, list[str]]:
    """Each split table's children that can hold the dataset's rows, as the schema's readers find them."""
    found: dict[str, list[str]] = {}
    cur.execute(f"SELECT DISTINCT field FROM job_fields WHERE job IN ({JOBS})", params)
    fields = [f for (f,) in cur.fetchall()]
    for parent in FIELD_PARENTS:
        names = {f"{parent}_{f}" for f in fields}
        found[parent] = sorted(names & the_plan.children.get(parent, set()))
    for parent in PARENTS:
        cur.execute("SELECT DISTINCT catalog_child_name(%(parent)s, coalesce(l.mjdobs, d.jd - 2400000.5),"
                    " d.sca) FROM diffimages d LEFT JOIN l2files l ON l.rid = d.rid"
                    f" WHERE d.job IN ({JOBS})", {**params, "parent": parent})
        names = {n for (n,) in cur.fetchall()}
        found[parent] = sorted(names & the_plan.children.get(parent, set()))
    return found


def _offenders(cur, the_plan: Plan, children: dict[str, list[str]], params: dict) -> list[str]:
    """Each foreign key a staying row breaks: a row outside the dataset naming a row that goes."""
    found = []
    for k in the_plan.keys:
        if (k.column, k.target) in OWNER_KEYS:     # a row naming a doomed row by these is doomed itself
            continue
        relations = [k.table, *children.get(k.table, [])]
        own = the_plan.owned[k.table]              # plan() refused a referencing table it has none for
        target = sql.SQL("SELECT {} FROM ONLY {} WHERE " + the_plan.owned[k.target]).format(
            sql.Identifier(k.target_column), sql.Identifier(k.target))
        for relation in relations:
            cur.execute(sql.SQL("SELECT count(*), (array_agg(DISTINCT {c} ORDER BY {c}))[1:5]"
                                " FROM ONLY {t} WHERE NOT " + own + " AND {c} IN ({target})").format(
                c=sql.Identifier(k.column), t=sql.Identifier(relation), target=target), params)
            n, values = cur.fetchone()
            if n:
                found.append(f"{relation}.{k.column}: {n} row(s) outside the dataset name"
                             f" {k.target}.{k.target_column} {', '.join(map(str, values))}")
    return found


def delete_dataset(conn, dataset: str, execute: bool, out: TextIO) -> int:
    """List the dataset's rows and, with ``execute``, remove them and commit; return the exit code.

    Parameters
    ----------
    conn : psycopg2 connection
        Autocommit off, no transaction open. The dry listing runs read-only
        and rolls back; ``execute`` commits once, or rolls back on any error.
    dataset : str
        The dataset's name in ``datasets``.
    execute : bool
        Remove the rows; else only list them.
    out : text stream
        Where the records go (the module docstring states them).

    Returns
    -------
    int
        0.

    Raises
    ------
    Refused
        The dataset does not exist, a table cannot be classified, or a row
        outside the dataset names one of its rows; nothing is removed.
    """
    conn.set_session(readonly=not execute)
    started = time.perf_counter()
    params = {"dataset": dataset}
    try:
        with conn.cursor() as cur:
            lock = " FOR UPDATE" if execute else ""
            cur.execute("SELECT 1 FROM datasets WHERE name = %(dataset)s" + lock, params)
            if cur.fetchone() is None:
                raise Refused(f"dataset {dataset!r} does not exist")
            if execute:
                cur.execute("SELECT 1 FROM runs WHERE dataset = %(dataset)s FOR UPDATE", params)
                cur.execute(JOBS + " FOR UPDATE", params)
            the_plan = plan(*read_catalog(cur))
            children = _candidate_children(cur, the_plan, params)
            offenders = _offenders(cur, the_plan, children, params)
            if offenders:
                raise Refused("rows outside the dataset name rows it would remove:\n  "
                              + "\n  ".join(offenders))

            cur.execute("SELECT id, who, created, stopped, why FROM runs WHERE dataset = %(dataset)s"
                        " ORDER BY id", params)
            runs = cur.fetchall()
            for run_id, who, created, stopped, why in runs:
                out.write(f"run\t{run_id}\t{who}\t{created.isoformat()}\t"
                          f"{stopped.isoformat() if stopped else '-'}\t{why}\n")
            cur.execute("SELECT run, stage, id, published_attempt, manifest ->> 'prefix' FROM jobs"
                        f" WHERE id IN ({JOBS}) AND manifest ? 'prefix'", params)
            prefixes = sorted({(r[0], run_prefix(r[4], *r[:4])) for r in cur.fetchall()})

            if execute:
                for n, (table, column) in enumerate(the_plan.unindexed):
                    cur.execute(sql.SQL("CREATE INDEX {} ON {} ({})").format(
                        sql.Identifier(f"delete_dataset_{n}"), sql.Identifier(table), sql.Identifier(column)))
            rows: dict[str, int] = {}
            for parent, names in children.items():
                dropped = 0
                for child in names:
                    if execute:                    # no writer of another dataset adds rows while it counts
                        cur.execute(sql.SQL("LOCK TABLE ONLY {} IN SHARE MODE").format(sql.Identifier(child)))
                    cur.execute(sql.SQL("SELECT count(*) FILTER (WHERE " + the_plan.owned[parent] + "),"
                                        " count(*) FROM ONLY {}").format(sql.Identifier(child)), params)
                    own, total = cur.fetchone()
                    rows[parent] = rows.get(parent, 0) + own
                    if own == total:
                        dropped += 1
                        if execute:
                            cur.execute(sql.SQL("DROP TABLE {}").format(sql.Identifier(child)))
                    elif execute:
                        cur.execute(sql.SQL("DELETE FROM ONLY {} WHERE " + the_plan.owned[parent]).format(
                            sql.Identifier(child)), params)
                out.write(f"children\t{parent}\t{dropped}\t{len(names) - dropped}\n")
            for table in the_plan.order:
                statement = "DELETE FROM ONLY {} WHERE " if execute else "SELECT count(*) FROM ONLY {} WHERE "
                cur.execute(sql.SQL(statement + the_plan.owned[table]).format(sql.Identifier(table)), params)
                rows[table] = rows.get(table, 0) + (cur.rowcount if execute else cur.fetchone()[0])
            if execute:
                for n in range(len(the_plan.unindexed)):
                    cur.execute(sql.SQL("DROP INDEX {}").format(sql.Identifier(f"delete_dataset_{n}")))
        for table in sorted(rows):
            out.write(f"rows\t{table}\t{rows[table]}\n")
        if execute:
            conn.commit()
            out.write(f"seconds\t{time.perf_counter() - started:.1f}\n")
        else:
            conn.rollback()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.set_session(readonly=False)
    published = {run for run, _ in prefixes}
    for run_id, prefix in prefixes:
        out.write(f"prefix\t{run_id}\t{prefix}\n")
    for run_id, *_ in runs:
        if run_id not in published:
            out.write(f"prefix\t{run_id}\tnone\n")
    return int(ExitCode.SUCCESS)


def main(argv: list[str] | None = None) -> int:
    """The command line; the module docstring states it."""
    parser = ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dataset", required=True, help="the dataset's name")
    parser.add_argument("--execute", action="store_true", help="remove its rows (default: list them)")
    parser.add_argument("--confirm", help="the dataset's name again, required with --execute")
    args = parser.parse_args(argv)
    if args.execute and args.confirm != args.dataset:
        print(f"--confirm {args.confirm!r} is not --dataset {args.dataset!r}; nothing removed",
              file=sys.stderr)
        return int(ExitCode.USAGE)
    if args.confirm is not None and not args.execute:
        print("--confirm without --execute; nothing removed", file=sys.stderr)
        return int(ExitCode.USAGE)
    with connect(application_name="delete_dataset") as conn:
        try:
            return delete_dataset(conn, args.dataset, args.execute, sys.stdout)
        except Refused as refusal:
            print(f"refused: {refusal}; nothing removed", file=sys.stderr)
            return int(ExitCode.USAGE)


if __name__ == "__main__":
    sys.exit(main())
