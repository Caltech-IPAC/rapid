"""scripts/delete_dataset.py's plan from the catalog, its run prefixes and its confirmation.

Contracts: a table with a ``job``, ``run`` or ``dataset`` column loses the
dataset's rows by it, ``official`` also by its key's dataset; a table with
none that references one that loses rows is refused, named; a table that
loses rows with children of an unknown shape is refused; the order removes
every referencing table before the table it references; a foreign key whose
column leads no index is listed for a transaction index; a job's attempt
prefix reduces to its run's, and a prefix of another shape is kept whole;
``--sql`` or ``--execute`` without a matching ``--confirm``, ``--confirm``
without either, and both together exit 64 before connecting.
The database half is tests/db/test_delete_dataset.py.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "delete_dataset.py"
_SPEC = importlib.util.spec_from_file_location("delete_dataset", SCRIPT)
dd = sys.modules["delete_dataset"] = importlib.util.module_from_spec(_SPEC)   # dataclasses look it up
_SPEC.loader.exec_module(dd)

T, K = dd.Table, dd.Key


def _schema(*extra_tables, extra_keys=()):
    tables = [T("datasets", frozenset({"name", "description"}), indexed=frozenset({"name"})),
              T("runs", frozenset({"id", "dataset"}), indexed=frozenset({"id"})),
              T("jobs", frozenset({"id", "run"}), indexed=frozenset({"id", "run"})),
              T("official", frozenset({"id", "job", "run", "dataset", "key"}), indexed=frozenset({"id"})),
              T("job_inputs", frozenset({"job", "source_job", "binding"}), indexed=frozenset({"job"})),
              T("filters", frozenset({"fid"}), indexed=frozenset({"fid"})),
              T("objects", frozenset({"job", "dataset", "field"}), indexed=frozenset({"job"})),
              T("objects_7", frozenset({"job", "dataset", "field"}), parent="objects"),
              *extra_tables]
    keys = [K("runs", "dataset", "datasets", "name"), K("jobs", "run", "runs", "id"),
            K("official", "job", "jobs", "id"), K("official", "run", "runs", "id"),
            K("job_inputs", "job", "jobs", "id"), K("job_inputs", "source_job", "jobs", "id"),
            K("job_inputs", "binding", "official", "id"), K("objects", "job", "jobs", "id"),
            *extra_keys]
    return tables, keys


def test_each_owner_column_claims_rows_and_official_also_by_its_key():
    assert "job IN (" in dd.predicate(T("x", frozenset({"job"})))
    assert "run IN (" in dd.predicate(T("x", frozenset({"run"})))
    assert "dataset = {dataset}" in dd.predicate(T("x", frozenset({"dataset"})))
    assert "key ->> 'dataset'" in dd.predicate(T("official", frozenset({"job"})))
    assert "key ->> 'dataset'" not in dd.predicate(T("job_inputs", frozenset({"job", "key"})))
    assert dd.predicate(T("datasets", frozenset({"name"}))) == "(name = {dataset})"
    assert dd.predicate(T("filters", frozenset({"fid", "filter"}))) is None


def test_the_order_removes_every_referencing_table_before_what_it_references():
    the_plan = dd.plan(*_schema())
    position = {t: n for n, t in enumerate(the_plan.order)}
    assert set(position) == {"datasets", "runs", "jobs", "official", "job_inputs", "objects"}
    for k in the_plan.keys:
        assert position[k.table] < position[k.target], k
    assert the_plan.children == {"objects": {"objects_7"}}


def test_a_table_without_an_owner_column_that_references_one_is_refused_by_name():
    with pytest.raises(dd.Refused, match="notes references objects"):
        dd.plan(*_schema(T("notes", frozenset({"aid"})),
                         extra_keys=[K("notes", "aid", "objects", "aid")]))


def test_a_table_without_an_owner_column_referencing_only_shared_tables_is_left_alone():
    the_plan = dd.plan(*_schema(T("bands", frozenset({"fid"})),
                                extra_keys=[K("bands", "fid", "filters", "fid")]))
    assert "bands" not in the_plan.owned and "filters" not in the_plan.owned


def test_a_new_table_with_a_job_column_is_covered():
    the_plan = dd.plan(*_schema(T("notes", frozenset({"job"})),
                                extra_keys=[K("notes", "job", "jobs", "id")]))
    assert "notes" in the_plan.owned and the_plan.order.index("notes") < the_plan.order.index("jobs")


def test_children_of_an_unknown_shape_are_refused():
    with pytest.raises(dd.Refused, match="notes has child tables"):
        dd.plan(*_schema(T("notes", frozenset({"job"})), T("notes_1", frozenset({"job"}), parent="notes")))


def test_an_unindexed_key_column_into_a_table_that_loses_rows_is_listed():
    the_plan = dd.plan(*_schema())
    assert ("job_inputs", "binding") in the_plan.unindexed
    assert ("official", "job") in the_plan.unindexed
    assert ("job_inputs", "job") not in the_plan.unindexed
    assert ("jobs", "run") not in the_plan.unindexed


@pytest.mark.parametrize("prefix, expected", [
    ("s3://bucket/rapidpipe/runs/12/difference/345/2/", "s3://bucket/rapidpipe/runs/12/"),
    ("file:///tmp/out/12/difference/345/2/", "file:///tmp/out/12/"),
    ("file:///tmp/job-345/attempt-2/", "file:///tmp/job-345/attempt-2/"),
])
def test_an_attempt_prefix_reduces_to_its_run_and_any_other_is_kept_whole(prefix, expected):
    assert dd.run_prefix(prefix, 12, "difference", 345, 2) == expected


@pytest.mark.parametrize("argv", [
    ["--dataset", "D", "--execute"],
    ["--dataset", "D", "--execute", "--confirm", "E"],
    ["--dataset", "D", "--sql", "d.sql"],
    ["--dataset", "D", "--sql", "d.sql", "--confirm", "E"],
    ["--dataset", "D", "--confirm", "D"],
    ["--dataset", "D", "--sql", "d.sql", "--execute", "--confirm", "D"],
])
def test_sql_or_execute_without_a_matching_confirm_exits_64_before_connecting(argv, monkeypatch):
    monkeypatch.setattr(dd, "connect", lambda **_: pytest.fail("connected"))
    assert dd.main(argv) == 64
