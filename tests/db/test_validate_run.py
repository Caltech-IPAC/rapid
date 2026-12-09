"""scripts/validate_run.py's lineage check of a set declared empty, and scripts/check.py's sampled tables.

Contracts: an official binding of a published job whose manifest lists its
product in ``empty_ok`` and that holds no rows of it (``[difference]
skip_loading_sources_records``) is not an orphan, and the lineage summary
counts it under its product; a binding with no rows and no such declaration
still fails lineage, naming the binding; a set listed in ``empty_ok`` that
holds rows resolves to them and is not counted as empty. A job's
recorded ``input`` row from such a set is held to the same rule: counted as
declared empty when its producer declares the product and holds no rows of
it, a failure naming the reading job when the producer declares nothing, and
a failure when the producer holds rows the input does not resolve to.
``check.py``'s ``tables`` on a sample of a run's published jobs examines
that many of them and reads ``sample passed``, never ``passed``; on every
job it reads ``passed``. Run by foundation.yml against database/schema.sql.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

from rapidpipe.foundation import change, create_job, create_run, publish
from rapidpipe.foundation.prefix import local_path
from tests.db.foundation_helpers import (
    DATASET, SURVEY, new_job, objects_rows, register_datasets, write_attempt)
from tests.db.test_children import NOV4, source_rows

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))
_SPEC = importlib.util.spec_from_file_location("validate_run", SCRIPTS / "validate_run.py")
validate_run = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(validate_run)
_CHECK = importlib.util.spec_from_file_location("check", SCRIPTS / "check.py")
check = sys.modules["check"] = importlib.util.module_from_spec(_CHECK)   # its dataclasses look it up
_CHECK.loader.exec_module(check)

ASSOCIATE = {"match_radius": 1.0, "source_flags": 0, "min_snr": 5.0}
KEY = {"dataset": DATASET, "expid": 1, "sca": 8, "fid": 1}


def _validate(monkeypatch, conn):
    """validate_run's queries on the test's connection."""
    monkeypatch.setattr(validate_run._local, "conn", conn, raising=False)
    return validate_run


def _live_run(conn) -> int:
    register_datasets(conn, DATASET)
    run = create_run(conn, "tester", "test", "abc123", {"associate": ASSOCIATE}, SURVEY, DATASET)
    change(conn, [{"open": {"survey": SURVEY, "dataset": DATASET, "run": run}}], "tester", "live")
    return run


def _sources_set(conn, tmp_path, run: int, rows: list[dict], key: dict = KEY) -> int:
    """A published, bound sources set whose manifest declares sources ``empty_ok``, beside the
    diffimages row a difference writes (``sources_of`` finds the set's child through it)."""
    job = new_job(conn, run, expects=[{"product": "sources", "key": key, "binding": None}])
    diff = {"pid": 500 + key["expid"], **key, "field": 1, "jd": NOV4 + 0.7 + 2400000.5, "infobitssci": 0,
            "infobitsref": 0, "status": 1, "filename": "d.fits",
            **{f"{c}{i}": 1.0 for i in range(5) for c in ("ra", "dec")}}
    prefix = write_attempt(tmp_path / f"job-{job}", {"diffimages": [diff], "sources": rows})
    manifest = local_path(prefix) / "manifest.json"
    manifest.write_text(json.dumps({**json.loads(manifest.read_text()), "empty_ok": ["sources"]}))
    assert publish(conn, job, 1, prefix)["group"] is not None
    return job


def _reader(conn, run: int, source_job: int, key: dict = KEY) -> int:
    """A packet job that recorded reading ``key``'s sources from ``source_job``."""
    return create_job(conn, run, "packet", {"field": 1},
                      inputs=[{"product": "sources", "key": key, "source_job": source_job}])


def _binding(conn, job: int) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT id FROM official WHERE job = %s AND product = 'sources'", (job,))
        (binding,) = cur.fetchone()
    conn.commit()
    return binding


def test_a_set_declared_empty_passes_lineage_counted_under_its_product(connect, tmp_path, monkeypatch, capsys):
    conn = connect()
    run = _live_run(conn)
    _sources_set(conn, tmp_path, run, [])

    assert _validate(monkeypatch, conn).check_lineage(run)
    line = capsys.readouterr().out
    assert "0 bindings resolve to published rows" in line and "not resolved: 1 sources" in line


def test_a_set_with_no_rows_and_no_declaration_fails_lineage_naming_its_binding(connect, tmp_path, monkeypatch,
                                                                                capsys):
    conn = connect()
    run = _live_run(conn)
    job = _sources_set(conn, tmp_path, run, [])
    with conn.cursor() as cur:
        cur.execute("UPDATE jobs SET manifest = manifest - 'empty_ok' WHERE id = %s", (job,))
    conn.commit()

    assert not _validate(monkeypatch, conn).check_lineage(run)
    assert f"binding {_binding(conn, job)}: sources" in capsys.readouterr().out


def test_a_set_declared_empty_ok_that_holds_rows_is_not_counted_as_empty(connect, tmp_path, monkeypatch, capsys):
    conn = connect()
    run = _live_run(conn)
    _sources_set(conn, tmp_path, run, source_rows(NOV4 + 0.7, 8))

    assert _validate(monkeypatch, conn).check_lineage(run)
    line = capsys.readouterr().out
    assert "1 bindings resolve to published rows" in line and "not resolved: none" in line


def test_an_input_from_a_set_declared_empty_passes_lineage_counted_under_its_product(connect, tmp_path,
                                                                                     monkeypatch, capsys):
    conn = connect()
    run = _live_run(conn)
    _reader(conn, run, _sources_set(conn, tmp_path, run, []))

    assert _validate(monkeypatch, conn).check_lineage(run)
    line = capsys.readouterr().out
    assert "0 input rows and" in line and "input rows declared empty, not resolved: 1 sources" in line


def test_an_input_with_no_rows_and_no_declaration_fails_lineage_naming_its_job(connect, tmp_path, monkeypatch,
                                                                               capsys):
    conn = connect()
    run = _live_run(conn)
    source_job = _sources_set(conn, tmp_path, run, [])
    reader = _reader(conn, run, source_job)
    with conn.cursor() as cur:
        cur.execute("UPDATE jobs SET manifest = manifest - 'empty_ok' WHERE id = %s", (source_job,))
    conn.commit()

    assert not _validate(monkeypatch, conn).check_lineage(run)
    assert f"job {reader} input sources" in capsys.readouterr().out


def test_an_input_unresolved_in_a_set_declared_empty_ok_that_holds_rows_fails_lineage(connect, tmp_path,
                                                                                      monkeypatch, capsys):
    conn = connect()
    run = _live_run(conn)
    source_job = _sources_set(conn, tmp_path, run, source_rows(NOV4 + 0.7, 8))
    reader = _reader(conn, run, source_job, {**KEY, "expid": 2})

    assert not _validate(monkeypatch, conn).check_lineage(run)
    assert f"job {reader} input sources" in capsys.readouterr().out


def test_check_tables_on_a_sample_reads_sample_passed_and_on_every_job_passed(connect, tmp_path, monkeypatch):
    conn = connect()
    run = _live_run(conn)
    for expid in (1, 2, 3):
        _sources_set(conn, tmp_path, run, source_rows(NOV4 + 0.7, 8, expid=expid), {**KEY, "expid": expid})
    monkeypatch.setattr(check.vr._local, "conn", conn, raising=False)   # the worker threads open their own

    with check.vr._opened:
        sample = check.perform(check.BY_NAME["tables"], run, 1, None, {})
        full = check.perform(check.BY_NAME["tables"], run, None, None, {})
    assert (sample.state, sample.examined, sample.of, sample.first_failure) == ("sample passed", 1, 3, None)
    assert (full.state, full.examined, full.of) == ("passed", 3, 3)


def _founder(conn, tmp_path, run: int) -> int:
    """A published difference job whose objects (field 1, dataset DATASET) a later job read."""
    job = new_job(conn, run)
    assert publish(conn, job, 1, write_attempt(tmp_path / f"job-{job}", {"objects": objects_rows()}))["published"]
    return job


def _catalog_reader(conn, run: int, founder: int, *keys: dict) -> int:
    return create_job(conn, run, "difference", {"field": 2},
                      inputs=[{"product": "objects", "key": key, "source_job": founder} for key in keys])


def test_a_catalog_read_keyed_by_dataset_alone_or_by_dataset_and_field_passes_lineage(
        connect, tmp_path, monkeypatch, capsys):
    """rapid_docs decision-catalog-reads-by-job: a difference job's read of a founding job's objects is
    keyed by the dataset alone; a read recorded before it names the field as well. Each resolves
    to the founding job's published rows whose key contains it."""
    conn = connect()
    run = _live_run(conn)
    founder = _founder(conn, tmp_path, run)
    _catalog_reader(conn, run, founder, {"dataset": DATASET}, {"dataset": DATASET, "field": 1})

    passed = _validate(monkeypatch, conn).check_lineage(run)
    out = capsys.readouterr().out
    assert passed, out
    assert "not resolved: none" in out


def test_a_catalog_read_of_another_field_or_dataset_fails_lineage_naming_its_job(
        connect, tmp_path, monkeypatch, capsys):
    conn = connect()
    run = _live_run(conn)
    founder = _founder(conn, tmp_path, run)
    reader = _catalog_reader(conn, run, founder, {"dataset": "E"}, {"dataset": DATASET, "field": 2})

    assert not _validate(monkeypatch, conn).check_lineage(run)
    out = capsys.readouterr().out
    assert "lineage: FAIL (2)" in out and f"job {reader} input objects" in out
