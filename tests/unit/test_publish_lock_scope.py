"""What a publish locks, what it loads before its locks and what under them (publish-lock).

Run 313 (2026-12-05) held its differences' field locks for 12,272 s and waited 4.15 million s
on them. Three contracts shorten the hold without changing a row: a catalog the job founded no
object in is neither locked nor read; a table with no field children loads before the locks,
with ``sources`` and ``xsources``, at the job's first try, and under them once the job has lost
a try, since a load before the locks is thrown away by a try that loses one (77,006 s of
``xsources`` loads in run 313, publish-retry); and the job's read goes to ``job_inputs`` in one
statement, under the locks.
"""

from __future__ import annotations

import importlib
import json

from tests.support.outputs import one_row_output

# The package re-exports the function ``publish`` under the module's name.
publisher = importlib.import_module("rapidpipe.foundation.publish")

OBJECT = {"aid": 7, "dataset": "D", "field": 1, "ra0": 10.0, "dec0": -5.0}
XOBJECT = {"xaid": 8, "dataset": "D", "field": 5, "ra0": 10.0, "dec0": -5.0, "flux0": 1.0}
MEMBER = {"object_job": 40, "aid": 3, "field": 1, "source_job": 1, "sid": 1, "dra": 0.0, "ddec": 0.0,
          "flux": 1.0}
XMEMBER = {"object_job": 41, "xaid": 4, "field": 5, "source_job": 1, "xsid": 1, "dra": 0.0,
           "ddec": 0.0, "flux": 1.0}


def _connection(events: list):
    class Cursor:
        row = None

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, statement, params=()):
            statement = statement if isinstance(statement, str) else statement.decode()
            if "FOR UPDATE" in statement:
                self.row = ("launched", 1, None, None)
            elif statement.startswith("SELECT state FROM jobs"):
                self.row = ("launched",)
            elif "create_" in statement:
                self.row = (f"{params[0]}_child",)
            elif statement.startswith("INSERT INTO job_inputs"):
                events.append(("job_inputs", statement.count("'input'")))
            elif statement.startswith("INSERT INTO job_fields"):
                events.append(("job_fields", None))

        def mogrify(self, template, args):
            return ("(" + ", ".join(repr(a) if isinstance(a, (str, int)) else "'{}'" for a in args)
                    + ")").encode()

        @property
        def connection(self):
            class Encoding:
                encoding = "UTF8"
            return Encoding()

        def copy_expert(self, statement, buffer):
            events.append(("copy", next(t for t in ("xmemberships", "xobjects", "memberships",
                                                    "objects", "xsources", "sources")
                                        if f"'{t}_child'" in repr(statement))))

        def fetchone(self):
            return self.row

        def fetchall(self):
            return []

    class Connection:
        def cursor(self):
            return Cursor()

        def commit(self):
            events.append(("commit", None))

        def rollback(self):
            events.append(("rollback", None))

    return Connection()


def _attempt(tmp_path, tables: dict[str, list[dict]], monkeypatch, events: list, **manifest) -> str:
    outputs = []
    for table in tables:
        path = tmp_path / f"{table}.parquet"
        outputs.append(one_row_output(path, table))
    (tmp_path / "manifest.json").write_text(json.dumps({"outputs": outputs, **manifest}))
    monkeypatch.setattr(publisher, "_rows", lambda path, output: [dict(r) for r in tables[path.stem]])
    monkeypatch.setattr(publisher, "_all_loaded", lambda cur, table, given: None)
    monkeypatch.setattr(publisher, "lock_wait", lambda tries: 0.0)
    monkeypatch.setattr(publisher, "_insert",
                        lambda cur, table, rows, job: events.append(("insert", table)))
    return tmp_path.as_uri() + "/"


def _catalogs(monkeypatch, events, locks=None):
    """Record the lock tries and the reconcile reads; ``locks`` gives each try's answer in turn."""
    answers = iter(locks or [])

    def try_lock(cur, dataset, fields):
        events.append(("lock", (dataset, list(fields))))
        return next(answers, True)

    def between(cur, job, catalog, read_jobs, table="objects"):
        events.append(("between", (table, sorted(read_jobs))))
        return []

    monkeypatch.setattr(publisher.object_catalog, "held", lambda cur, dataset, fields: False)
    monkeypatch.setattr(publisher.object_catalog, "try_lock", try_lock)
    monkeypatch.setattr(publisher.object_catalog, "between", between)


def test_a_catalog_the_job_founded_nothing_in_is_neither_locked_nor_read(tmp_path, monkeypatch):
    """The job founded an xobject and no object: only the xcatalog's fields are locked and only
    the xobjects are read; its memberships onto objects already published load as they are, and
    the objects' outcome records the read as not made."""
    events: list = []
    stored = {}
    _catalogs(monkeypatch, events)
    monkeypatch.setattr(publisher, "Json", lambda value: stored.setdefault("manifest", value))
    prefix = _attempt(tmp_path, {"objects": [], "memberships": [MEMBER], "xobjects": [XOBJECT],
                                 "xmemberships": [XMEMBER]}, monkeypatch, events,
                      catalog={"dataset": "D", "fields": [1, 2], "radius": 1e-4},
                      xcatalog={"dataset": "D", "fields": [5, 6], "radius": 1e-4})

    metrics = publisher.publish(_connection(events), 1, 1, prefix)["metrics"]

    assert [e for e in events if e[0] == "lock"] == [("lock", ("D", [5, 6]))]
    assert [e for e in events if e[0] == "between"] == [("between", ("xobjects", []))]
    assert metrics["publish_lock_fields"] == 2
    assert {e[1] for e in events if e[0] == "copy"} == {"memberships", "xobjects", "xmemberships"}
    assert stored["manifest"]["reconcile"] == {
        "objects_between": None, "reconciled": 0, "attached_memberships": 0}
    assert stored["manifest"]["xreconcile"] == {
        "objects_between": 0, "reconciled": 0, "attached_memberships": 0}


def test_a_job_that_founded_nothing_takes_no_lock_and_reads_no_catalog(tmp_path, monkeypatch):
    events: list = []
    _catalogs(monkeypatch, events)
    prefix = _attempt(tmp_path, {"memberships": [MEMBER], "xobjects": [], "xmemberships": [XMEMBER]},
                      monkeypatch, events,
                      catalog={"dataset": "D", "fields": [1, 2], "radius": 1e-4},
                      xcatalog={"dataset": "D", "fields": [5, 6], "radius": 1e-4})

    metrics = publisher.publish(_connection(events), 1, 1, prefix)["metrics"]

    assert [e for e in events if e[0] == "lock"] == [("lock", (None, []))]   # no field: no lock
    assert not [e for e in events if e[0] == "between"]
    assert metrics["publish_lock_fields"] == 0 and metrics["publish_lock_tries"] == 1
    assert sorted(e[1] for e in events if e[0] == "copy") == ["memberships", "xmemberships"]


def _difference(tmp_path, monkeypatch, events, locks):
    _catalogs(monkeypatch, events, locks=locks)
    reads = [{"product": "xobjects", "key": {"dataset": "D"}, "source_job": 100 + i}
             for i in range(250)]
    # Reads job_inputs keeps beside the ones it does not, which the reconcile takes from the manifest.
    reads += [{"product": "diffimages", "key": {"dataset": "D"}, "source_job": 900 + i} for i in range(250)]
    source = {"mjdobs": 61348.7, "sca": 3}
    prefix = _attempt(tmp_path, {"diffimages": [{"pid": 1}], "sources": [source], "xsources": [source],
                                 "xobjects": [XOBJECT], "xmemberships": [XMEMBER],
                                 "diffimmeta": [{"pid": 1}]}, monkeypatch, events,
                      reads=reads, xcatalog={"dataset": "D", "fields": [5, 6], "radius": 1e-4})
    metrics = publisher.publish(_connection(events), 1, 1, prefix)["metrics"]
    return events[events.index(("commit", None)) + 1:], metrics   # after the children's transaction


UNPROTECTED = [("insert", "diffimages"), ("copy", "sources"), ("copy", "xsources"),
               ("insert", "diffimmeta")]
LOCK = ("lock", ("D", [5, 6]))
UNDER = [("between", ("xobjects", list(range(100, 350)))), ("copy", "xobjects"),
         ("copy", "xmemberships"), ("job_fields", None), ("job_inputs", 250), ("commit", None)]


def test_a_first_try_loads_what_no_lock_protects_before_its_locks(tmp_path, monkeypatch):
    """The order of a publish that takes its locks at its first try: sources, xsources and the
    tables with no children load before the locks; under them come the reconcile's read, the
    catalogs' rows, job_fields, and the reads job_inputs keeps as one statement however many they
    are; one commit ends it. Those loads are no step of the hold."""
    events, metrics = _difference(tmp_path, monkeypatch, [], locks=[True])

    assert events == [*UNPROTECTED, LOCK, *UNDER]
    assert metrics["publish_lock_tries"] == 1
    assert {"publish_load_diffimages_s", "publish_load_diffimmeta_s", "publish_load_sources_s",
            "publish_load_xsources_s"} <= metrics.keys()
    assert {k for k in metrics if k.startswith("publish_hold_load_")} == {
        "publish_hold_load_xobjects_s", "publish_hold_load_xmemberships_s"}


def test_a_job_that_has_lost_a_try_takes_its_locks_before_it_loads(tmp_path, monkeypatch):
    """The first try loads and loses a lock, so its loads roll back; the second loses again and
    has loaded nothing; the third takes the locks and only then makes those loads, once, under
    them, as steps of the hold that still sum to it (publish-retry)."""
    events, metrics = _difference(tmp_path, monkeypatch, [], locks=[False, False, True])

    assert events == [*UNPROTECTED, LOCK, ("rollback", None), LOCK, ("rollback", None),
                      LOCK, *UNPROTECTED, *UNDER]
    assert metrics["publish_lock_tries"] == 3
    steps = {k for k in metrics if k.startswith("publish_hold_") and k != "publish_hold_s"}
    assert {"publish_hold_load_diffimages_s", "publish_hold_load_sources_s",
            "publish_hold_load_xsources_s", "publish_hold_load_diffimmeta_s",
            "publish_hold_load_xobjects_s", "publish_hold_load_xmemberships_s"} <= steps
    assert sum(metrics[k] for k in steps) <= metrics["publish_hold_s"] + 0.001 * len(steps)
    assert metrics["publish_lock_wait_s"] >= 0
