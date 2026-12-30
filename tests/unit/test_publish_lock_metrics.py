"""A publish records its field-lock tries, its wait and its hold split by step in the job's metrics.

The publisher's field-lock wait can be a large part of a run (27.8 % of the host-hours of 1,980
differences on overlapping sky, 2026-11-11, an upper bound); its tries, wait and hold are
``job_metrics`` fields: the publish returns them and ``run_job`` adds them to the job's manifest
in its write after the commit that releases the locks.
"""

from __future__ import annotations

import importlib
import json

from tests.support.outputs import one_row_output

# The package re-exports the function ``publish`` under the module's name.
publisher = importlib.import_module("rapidpipe.foundation.publish")


def _connection(committed: list[tuple]):
    pending: list[tuple] = []

    class Cursor:
        row = None

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, statement, params=()):
            pending.append((statement, params))
            if "FOR UPDATE" in statement:
                self.row = ("launched", 1, None, None)
            elif statement.startswith("SELECT state FROM jobs"):
                self.row = ("launched",)

        def fetchone(self):
            return self.row

        def fetchall(self):
            return []

    class Connection:
        def cursor(self):
            return Cursor()

        def commit(self):
            committed.extend(pending)
            pending.clear()

        def rollback(self):
            pending.clear()

    return Connection()


def test_one_publish_records_its_tries_wait_and_hold_by_step(tmp_path, monkeypatch):
    path = tmp_path / "diffimages.parquet"
    (tmp_path / "manifest.json").write_text(json.dumps({"outputs": [one_row_output(path, "diffimages")]}))
    monkeypatch.setattr(publisher, "_rows", lambda path, output: [{"mjdobs": 61348.7, "sca": 8}])
    monkeypatch.setattr(publisher, "_insert", lambda cur, table, rows, job: None)
    held = iter([False, True])  # the first try finds a lock held
    monkeypatch.setattr(publisher.object_catalog, "try_lock", lambda cur, run, fields: next(held))
    monkeypatch.setattr(publisher, "lock_wait", lambda tries: 0.0)
    committed: list[tuple] = []

    metrics = publisher.publish(_connection(committed), 1, 1, tmp_path.as_uri() + "/")["metrics"]

    assert metrics["publish_lock_tries"] == 2 and metrics["publish_lock_fields"] == 0
    assert metrics["publish_lock_wait_s"] >= 0
    steps = {k for k in metrics if k.startswith("publish_hold_") and k != "publish_hold_s"}
    # No field lock protects diffimages: the first try loaded it before the locks and lost them, and
    # the second loaded it under them, a step of the hold.
    assert steps == {"publish_hold_load_diffimages_s", "publish_hold_record_s",
                     "publish_hold_bind_s", "publish_hold_commit_s"}
    assert "publish_load_diffimages_s" in metrics
    assert sum(metrics[k] for k in steps) <= metrics["publish_hold_s"] + 0.001 * len(steps)
