"""scripts/delete_dataset.py against the schema: a dataset's rows listed, removed, or refused.

Two datasets are built as the procedure proof builds one (tests/db/proof/
fixture.py): runs, difference jobs with their images, sources, xsources,
objects and memberships, packet jobs with their index and forced rows,
bindings, recorded reads and exposure ids. Dataset B first, then A, which
shares B's field and one of its SCAs on the same dates (so children hold
both datasets' rows) and has a second run in a field of its own (children
holding A's rows only).

Contracts: the dry listing changes nothing and counts the rows that would
go; ``--execute``, and the file ``--sql`` writes run by psql as ``rapidctl
db apply`` runs it, each leave the database exactly as it was before A was
made (every table, children and indexes included), so they removed every
row of A and nothing of B, whether A shares children with B or has only
its own; the file stops and leaves everything in place when a job of A was
added after the plan, or when a child the plan drops has since taken a row
of another dataset; a mismatched ``--confirm`` removes nothing; a row of B
naming a row of A, in a table or in a child, refuses the deletion by name
and removes nothing; the file for 352 children in each split table fits
the 48 KiB ``rapidctl db apply`` sends; the catalog of this schema is
classified whole, and a table added later is covered or refused. Run by
foundation.yml against database/schema.sql.
"""

from __future__ import annotations

import datetime
import importlib.util
import io
import subprocess
import sys
from pathlib import Path

import pytest

from rapidpipe.foundation import create_job
from tests.db.proof import fixture

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "delete_dataset.py"
_SPEC = importlib.util.spec_from_file_location("delete_dataset", SCRIPT)
dd = sys.modules["delete_dataset"] = importlib.util.module_from_spec(_SPEC)   # dataclasses look it up
_SPEC.loader.exec_module(dd)

#: The dataset's jobs, in the tests' own queries.
A_JOBS = "SELECT id FROM jobs WHERE run IN (SELECT id FROM runs WHERE dataset = 'A')"


def _rows(conn, query, params=()) -> list[tuple]:
    with conn.cursor() as cur:
        cur.execute(query, params)
        rows = cur.fetchall()
    conn.commit()
    return rows


def _snapshot(conn) -> dict[str, list[str]]:
    """Every table's rows (children included, each on its own) and every index's name."""
    got = {"(indexes)": [r[0] for r in _rows(conn, "SELECT indexname FROM pg_indexes"
                                                    " WHERE schemaname = 'public' ORDER BY 1")]}
    for (name,) in _rows(conn, "SELECT c.relname FROM pg_class c JOIN pg_namespace n"
                               " ON n.oid = c.relnamespace AND n.nspname = 'public'"
                               " WHERE c.relkind = 'r' ORDER BY 1"):
        got[name] = [r[0] for r in _rows(conn, f'SELECT md5(t::text) FROM ONLY "{name}" t ORDER BY 1')]
    return got


def _dataset(world, monkeypatch, name: str, field: int, scas: tuple, live: bool = True,
             epochs=fixture.EPOCHS) -> int:
    """A run of dataset ``name`` in ``field`` on ``scas``: differences and packets per epoch."""
    monkeypatch.setattr(fixture, "DATASET", name)
    monkeypatch.setattr(fixture, "FIELD", field)
    monkeypatch.setattr(fixture, "FIELD_KEY", {"dataset": name, "field": field})
    monkeypatch.setattr(fixture, "SCAS", scas)
    run = world.run(f"{name} in field {field}", live=live)
    world.recipe(run, epochs=epochs)
    _rows(world.conn, "INSERT INTO exposure_ids (dataset, name) SELECT %s, 'exposure-' || e"
                      " FROM generate_series(1, 2) e ON CONFLICT DO NOTHING RETURNING expid", (name,))
    return run


def _a(world, monkeypatch) -> list[int]:
    """Dataset A's two runs: field 1 on SCAs 1 and 2 (sharing B's), and field 2 on SCA 1."""
    return [_dataset(world, monkeypatch, "A", 1, (1, 2)),
            _dataset(world, monkeypatch, "A", 2, (1,), live=False, epochs=(1,))]


def _records(out: io.StringIO) -> list[list[str]]:
    return [line.split("\t") for line in out.getvalue().splitlines()]


def _apply(path: Path) -> subprocess.CompletedProcess:
    """The file run as ``rapidctl db apply`` runs it, on the test database (the PG* environment)."""
    return subprocess.run(["psql", "-X", "-v", "ON_ERROR_STOP=1", "-f", str(path)],
                          capture_output=True, text=True)


def _delete(connect, tmp_path, mode: str) -> io.StringIO:
    """Dataset A removed by ``--execute`` or by the file ``--sql`` writes, applied."""
    out = io.StringIO()
    if mode == "execute":
        assert dd.delete_dataset(connect(), "A", out, execute=True) == 0
    else:
        path = tmp_path / "delete-A.sql"
        assert dd.delete_dataset(connect(), "A", out, sql_path=path) == 0
        applied = _apply(path)
        assert applied.returncode == 0, applied.stdout + applied.stderr
    return out


def test_the_dry_listing_counts_what_would_go_and_changes_nothing(connect, tmp_path, monkeypatch):
    conn = connect()
    world = fixture.World(conn, tmp_path)
    _dataset(world, monkeypatch, "B", 1, (2, 3))
    runs = _a(world, monkeypatch)
    before = _snapshot(conn)

    out = io.StringIO()
    assert dd.delete_dataset(connect(), "A", out) == 0

    assert _snapshot(conn) == before
    records = _records(out)
    rows = {r[1]: int(r[2]) for r in records if r[0] == "rows"}
    for table in ("sources", "xsources", "objects", "memberships", "packets", "forced", "job_inputs",
                  "job_fields", "diffimages"):
        assert rows[table] == _rows(conn, f"SELECT count(*) FROM {table} WHERE job IN ({A_JOBS})")[0][0] > 0
    assert rows["jobs"] == _rows(conn, f"SELECT count(*) FROM ({A_JOBS}) j")[0][0]
    assert rows["official"] == _rows(conn, f"SELECT count(*) FROM official WHERE job IN ({A_JOBS})"
                                           " OR dataset = 'A'")[0][0]
    assert (rows["runs"], rows["datasets"], rows["exposure_ids"]) == (2, 1, 2)
    assert [int(r[1]) for r in records if r[0] == "run"] == runs
    assert {int(r[1]) for r in records if r[0] == "prefix"} == set(runs)
    assert not any(r[0] in ("seconds", "sql") for r in records)


@pytest.mark.parametrize("mode", ["execute", "sql"])
def test_removal_leaves_the_database_as_it_was_before_the_dataset_was_made(connect, tmp_path, monkeypatch,
                                                                            mode):
    conn = connect()
    world = fixture.World(conn, tmp_path)
    _dataset(world, monkeypatch, "B", 1, (2, 3))
    b_only = _snapshot(conn)
    _a(world, monkeypatch)
    a_jobs = _rows(conn, f"SELECT count(*) FROM ({A_JOBS}) j")[0][0]

    out = _delete(connect, tmp_path, mode)

    assert _snapshot(conn) == b_only
    records = _records(out)
    assert {r[1]: int(r[2]) for r in records if r[0] == "rows"}["jobs"] == a_jobs
    children = {r[1]: (int(r[2]), int(r[3])) for r in records if r[0] == "children"}
    assert children["objects"] == (1, 1)                        # field 2 A's alone, field 1 shared
    assert children["sources"] == (2, 2)                        # SCA 1 A's alone, SCA 2 shared, two dates
    assert any(r[0] == ("seconds" if mode == "execute" else "sql") for r in records)


@pytest.mark.parametrize("mode", ["execute", "sql"])
def test_a_dataset_with_only_children_of_its_own_is_removed_whole(connect, tmp_path, monkeypatch, mode):
    conn = connect()
    world = fixture.World(conn, tmp_path)
    before = _snapshot(conn)
    _a(world, monkeypatch)

    out = _delete(connect, tmp_path, mode)

    assert _snapshot(conn) == before
    children = {r[1]: (int(r[2]), int(r[3])) for r in _records(out) if r[0] == "children"}
    assert children["objects"] == (2, 0) and children["sources"] == (4, 0)


def test_the_file_stops_and_removes_nothing_when_a_job_was_added_after_the_plan(connect, tmp_path,
                                                                               monkeypatch):
    conn = connect()
    world = fixture.World(conn, tmp_path)
    _dataset(world, monkeypatch, "B", 1, (2, 3))
    runs = _a(world, monkeypatch)
    path = tmp_path / "delete-A.sql"
    dd.delete_dataset(connect(), "A", io.StringIO(), sql_path=path)
    create_job(conn, runs[0], "packet", {"epoch": 99})
    before = _snapshot(conn)

    applied = _apply(path)

    assert applied.returncode != 0 and "planned" in applied.stderr, applied.stderr
    assert _snapshot(conn) == before


def test_a_child_planned_to_drop_that_took_another_datasets_row_stops_the_file(connect, tmp_path,
                                                                                monkeypatch):
    conn = connect()
    world = fixture.World(conn, tmp_path)
    b_run = _dataset(world, monkeypatch, "B", 1, (2, 3))
    _a(world, monkeypatch)
    path = tmp_path / "delete-A.sql"
    out = io.StringIO()
    dd.delete_dataset(connect(), "A", out, sql_path=path)
    assert ["children", "objects", "1", "1"] in _records(out)    # objects_2, A's alone, is to be dropped
    b_job = _rows(conn, "SELECT min(id) FROM jobs WHERE run = %s", (b_run,))[0][0]
    _rows(conn, "UPDATE objects_2 SET job = %s, dataset = 'B' WHERE aid = (SELECT min(aid) FROM objects_2)"
                " RETURNING 1", (b_job,))
    before = _snapshot(conn)

    applied = _apply(path)

    assert applied.returncode != 0 and "objects_2 holds rows of another dataset" in applied.stderr, \
        applied.stderr
    assert _snapshot(conn) == before


def test_the_file_for_352_children_in_each_split_table_fits_what_rapidctl_sends(conn):
    with conn.cursor() as cur:
        the_plan = dd.plan(*dd.read_catalog(cur))
    children = {parent: [f"{parent}_{869000 + i}" for i in range(352)] for parent in dd.FIELD_PARENTS}
    children |= {parent: [f"{parent}_2026{1001 + i // 18:04d}_{i % 18 + 1}" for i in range(352)]
                 for parent in dd.PARENTS}
    runs = [(400 + n, "who", datetime.datetime.now(datetime.timezone.utc), None, "why") for n in range(10)]
    d = dd.Deletion("a-dataset-of-twenty-six-chars", the_plan, runs, 123456, 0, children,
                    {c for names in children.values() for c in names[::2]},
                    dict.fromkeys(the_plan.order, 123456789), [])

    assert len(dd.sql_file(d, conn).encode()) <= 48 * 1024


def test_a_mismatched_confirm_removes_nothing(connect, tmp_path, monkeypatch):
    conn = connect()
    world = fixture.World(conn, tmp_path)
    _a(world, monkeypatch)
    before = _snapshot(conn)

    assert dd.main(["--dataset", "A", "--execute", "--confirm", "B"]) == 64

    assert _snapshot(conn) == before


def _input_of_b(conn, b_run: int, a_job: int) -> str:
    create_job(conn, b_run, "packet", {"epoch": 1}, inputs=[{
        "product": "sources", "key": {"dataset": "A", "expid": 1, "sca": 1, "fid": 1}, "source_job": a_job}])
    return "job_inputs.source_job"


def _membership_of_b(conn, b_run: int, a_job: int) -> str:
    b_job = _rows(conn, "SELECT min(id) FROM jobs WHERE run = %s", (b_run,))[0][0]
    _rows(conn, "INSERT INTO memberships_1 (job, object_job, aid, field, source_job, sid, dra, ddec, flux)"
                " SELECT %s, job, aid, 1, %s, 999, 0, 0, 1 FROM objects_1 WHERE job = %s LIMIT 1"
                " RETURNING 1", (b_job, b_job, a_job))
    return "memberships_1.object_job"


@pytest.mark.parametrize("reference", [_input_of_b, _membership_of_b])
@pytest.mark.parametrize("execute", [False, True])
def test_a_row_of_another_dataset_naming_one_of_its_rows_refuses_by_name(connect, tmp_path, monkeypatch,
                                                                         reference, execute):
    conn = connect()
    world = fixture.World(conn, tmp_path)
    b_run = _dataset(world, monkeypatch, "B", 1, (2, 3))
    _a(world, monkeypatch)
    a_job = _rows(conn, f"SELECT min(j.id) FROM jobs j JOIN objects_1 o ON o.job = j.id"
                        f" WHERE j.id IN ({A_JOBS})")[0][0]
    offender = reference(conn, b_run, a_job)
    before = _snapshot(conn)

    with pytest.raises(dd.Refused, match=offender):
        dd.delete_dataset(connect(), "A", io.StringIO(), execute=execute)

    assert _snapshot(conn) == before


def test_an_unknown_dataset_is_refused(connect):
    with pytest.raises(dd.Refused, match="does not exist"):
        dd.delete_dataset(connect(), "nowhere", io.StringIO(), execute=True)


def test_every_table_reaching_a_job_or_run_is_covered(conn):
    with conn.cursor() as cur:
        tables, keys = dd.read_catalog(cur)
    the_plan = dd.plan(tables, keys)
    reaching = {"datasets"}
    while True:                                  # every table with a key path to datasets
        more = {k.table for k in keys if k.target in reaching} - reaching
        if not more:
            break
        reaching |= more
    tops = {t.name for t in tables if t.parent is None}
    assert reaching & tops <= set(the_plan.owned)
    assert {"jobs", "runs", "official", "job_inputs", "exposure_ids", "job_fields"} <= set(the_plan.owned)
    for parent in the_plan.children:
        assert parent in dd.PARENTS + dd.FIELD_PARENTS


def test_a_table_added_later_is_covered_by_its_job_column_or_refused(conn):
    with conn.cursor() as cur:
        cur.execute("CREATE TABLE later_notes (job bigint REFERENCES jobs (id), rid integer)")
        assert "later_notes" in dd.plan(*dd.read_catalog(cur)).owned
        cur.execute("CREATE TABLE later_links (rid integer REFERENCES l2files (rid))")
        with pytest.raises(dd.Refused, match="later_links references l2files"):
            dd.plan(*dd.read_catalog(cur))
