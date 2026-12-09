"""A publish loads its sources and xsources before its field locks at its first try, and under them after a lost one.

The two loads were 58.0 % of run 234's field-lock hold (publish-lock-metrics) for tables whose rows
go to date-and-SCA children that no field lock protects, so a first try loads them before the
locks. A try that finds a lock held rolls back and waits with no pool connection
(publish-pool-wedge), so it must not have loaded them first; and a job that has lost a try takes
its locks before it loads, since a load before the locks is thrown away when the try loses one
(run 313, publish-retry).
"""

from __future__ import annotations

import hashlib
import importlib
import json

# The package re-exports the function ``publish`` under the module's name.
publisher = importlib.import_module("rapidpipe.foundation.publish")


def _connection(events: list[str], committed: list[str]):
    pending: list[str] = []

    class Cursor:
        row = None

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, statement, params=()):
            if "FOR UPDATE" in statement:
                self.row = ("launched", 1, None, None)
            elif statement.startswith("SELECT state FROM jobs"):
                self.row = ("launched",)
            elif "create_catalog_child" in statement:
                self.row = (f"{params[0]}_child",)

        def copy_expert(self, statement, buffer):
            table = "xsources" if "xsources" in repr(statement) else "sources"
            events.append(f"load {table}")
            pending.extend(f"{table} {line}" for line in buffer.read().splitlines())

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


def _publish(tmp_path, monkeypatch, looks):
    outputs = []
    for table in ("sources", "xsources"):
        path = tmp_path / f"{table}.parquet"
        path.write_bytes(table.encode())
        outputs.append({"table": table, "path": path.name,
                        "checksum": "sha256:" + hashlib.sha256(table.encode()).hexdigest()})
    (tmp_path / "manifest.json").write_text(json.dumps({"outputs": outputs}))
    monkeypatch.setattr(publisher, "_rows", lambda path: [{"mjdobs": 61348.7, "sca": 3, "rb": 0.5}])
    events: list[str] = []
    holder = iter(looks)       # whether another publisher holds a field's lock at each look

    def held(cur, run, fields):
        events.append("look")
        return next(holder, False)

    def try_lock(cur, run, fields):
        events.append("lock")
        return not next(holder, False)

    monkeypatch.setattr(publisher.object_catalog, "held", held, raising=False)
    monkeypatch.setattr(publisher.object_catalog, "try_lock", try_lock)
    monkeypatch.setattr(publisher, "lock_wait", lambda tries: 0.0)
    committed: list[str] = []
    result = publisher.publish(_connection(events, committed), 1, 1, tmp_path.as_uri() + "/")
    assert sorted(committed) == ["sources 61348.7,3,0.5,1", "xsources 61348.7,3,0.5,1"]
    return events, result["metrics"]


def test_a_first_try_that_finds_its_fields_free_loads_sources_and_xsources_before_locking(
        tmp_path, monkeypatch):
    events, metrics = _publish(tmp_path, monkeypatch, [False, False])

    assert events == ["look", "load sources", "load xsources", "lock"]
    assert metrics["publish_lock_tries"] == 1
    assert {"publish_load_sources_s", "publish_load_xsources_s"} <= metrics.keys()
    assert not {"publish_hold_load_sources_s", "publish_hold_load_xsources_s"} & metrics.keys()


def test_a_publish_whose_first_try_finds_a_lock_held_loads_once_under_its_locks(tmp_path, monkeypatch):
    events, metrics = _publish(tmp_path, monkeypatch, [True, False, False])

    assert events == ["look", "look", "lock", "load sources", "load xsources"]
    assert metrics["publish_lock_tries"] == 2
    assert {"publish_hold_load_sources_s", "publish_hold_load_xsources_s"} <= metrics.keys()
    assert not {"publish_load_sources_s", "publish_load_xsources_s"} & metrics.keys()


def test_a_first_try_that_loads_and_loses_a_lock_loads_again_only_under_its_locks(tmp_path, monkeypatch):
    events, metrics = _publish(tmp_path, monkeypatch, [False, True, False, False])

    assert events == ["look", "load sources", "load xsources", "lock",
                      "look", "lock", "load sources", "load xsources"]
    assert metrics["publish_lock_tries"] == 2
    assert {"publish_load_sources_s", "publish_load_xsources_s", "publish_hold_load_sources_s",
            "publish_hold_load_xsources_s"} <= metrics.keys()
