"""The publisher (foundation plan v5, Part 1 statement 6; the amendment of 2026-10-24).

Run by foundation.yml against database/schema.sql; db-migrations.yml ignores it.
"""

from __future__ import annotations

import importlib
import json
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from rapidpipe.foundation import PublishError, apply, create_run, job_show, publish, published
from rapidpipe.foundation import catalog as object_catalog
from rapidpipe.foundation.prefix import local_path
from tests.db.foundation_helpers import (
    DATASET, FIELD_KEY, SURVEY, memberships_rows, new_job, new_run, objects_rows, open_bindings,
    register_datasets, wait_until_blocked, write_attempt,
)
from tests.db.test_children import NOV4, xsource_rows


def _count(conn, table, job):
    with conn.cursor() as cur:
        cur.execute(f"SELECT count(*) FROM {table} WHERE job = %s", (job,))
        n = cur.fetchone()[0]
    conn.commit()
    return n


def _attempt(tmp_path, conn, job, attempt=1):
    source_set = new_job(conn, new_run(conn))
    return write_attempt(tmp_path / f"job-{job}" / f"attempt-{attempt}", {
        "objects": objects_rows(), "memberships": memberships_rows(source_set)})


def test_publish_loads_its_outputs_once_and_a_retry_stops_even_without_files(connect, tmp_path):
    conn = connect()
    job = new_job(conn, new_run(conn))
    prefix = _attempt(tmp_path, conn, job)

    first = publish(conn, job, 1, prefix)
    retry = publish(conn, job, 1, prefix)
    shutil.rmtree(tmp_path / f"job-{job}")
    gone = publish(conn, job, 2, prefix)

    assert first["published"] and not retry["published"] and not gone["published"]
    assert (_count(conn, "objects", job), _count(conn, "memberships", job)) == (3, 3)
    shown = job_show(conn, job)
    assert (shown["state"], shown["published_attempt"]) == ("published", 1)
    assert shown["manifest"]["prefix"] == prefix


@pytest.mark.parametrize("damage", ["missing", "altered"])
def test_an_attempt_whose_outputs_do_not_verify_publishes_nothing(connect, tmp_path, damage):
    conn = connect()
    job = new_job(conn, new_run(conn))
    prefix = _attempt(tmp_path, conn, job)
    memberships = tmp_path / f"job-{job}" / "attempt-1" / "memberships.parquet"
    if damage == "missing":
        memberships.unlink()
    else:
        memberships.write_bytes(memberships.read_bytes() + b"x")

    with pytest.raises(PublishError):
        publish(conn, job, 1, prefix)

    assert (_count(conn, "objects", job), _count(conn, "memberships", job)) == (0, 0)
    assert job_show(conn, job)["state"] == "launched"


def test_a_live_runs_job_binds_the_keys_it_expects(connect, tmp_path):
    conn = connect()
    job = new_job(conn, new_run(conn, live=True),
                  expects=[{"product": "objects", "key": FIELD_KEY, "binding": None}])

    result = publish(conn, job, 1, _attempt(tmp_path, conn, job))

    assert result["group"] is not None and result["refusal"] is None
    assert [r[3] for r in open_bindings(conn, product="objects")] == [job]
    assert _count(conn, "objects", job) == 3


def test_a_job_whose_run_is_not_live_is_published_unbound_with_the_refusal_recorded(
        connect, tmp_path):
    conn = connect()
    new_run(conn, live=True)
    job = new_job(conn, new_run(conn),
                  expects=[{"product": "objects", "key": FIELD_KEY, "binding": None}])

    result = publish(conn, job, 1, _attempt(tmp_path, conn, job))

    assert result["published"] and result["group"] is None and result["live"] is False
    assert job_show(conn, job)["refusal"] == result["refusal"] and "not live" in result["refusal"]
    assert _count(conn, "objects", job) == 3
    assert open_bindings(conn, product="objects") == []


def _empty_ok(prefix, tables):
    manifest = local_path(prefix) / "manifest.json"
    manifest.write_text(json.dumps({**json.loads(manifest.read_text()), "empty_ok": tables}))


@pytest.mark.parametrize("output", ["empty", "undeclared"])
def test_an_expected_product_that_loaded_no_rows_is_published_unbound_with_the_refusal(
        connect, tmp_path, output):
    conn = connect()
    job = new_job(conn, new_run(conn, live=True),
                  expects=[{"product": "objects", "key": FIELD_KEY, "binding": None},
                           {"product": "sources", "key": FIELD_KEY, "binding": None}])
    tables = {"objects": objects_rows()} | ({"sources": []} if output == "empty" else {})
    result = publish(conn, job, 1, write_attempt(tmp_path / "attempt", tables))

    assert result["published"] and result["group"] is None and result["live"] is True
    assert "sources" in result["refusal"] and job_show(conn, job)["refusal"] == result["refusal"]
    assert job_show(conn, job)["state"] == "published" and _count(conn, "objects", job) == 3
    assert open_bindings(conn, product="objects") == [] == open_bindings(conn, product="sources")


def test_an_expected_product_its_stage_declared_empty_ok_binds_with_no_rows(connect, tmp_path):
    conn = connect()
    job = new_job(conn, new_run(conn, live=True),
                  expects=[{"product": "objects", "key": FIELD_KEY, "binding": None},
                           {"product": "sources", "key": FIELD_KEY, "binding": None}])
    prefix = write_attempt(tmp_path / "attempt", {"objects": objects_rows(), "sources": []})
    _empty_ok(prefix, ["sources"])

    result = publish(conn, job, 1, prefix)

    assert result["group"] is not None and result["refusal"] is None
    assert [r[3] for r in open_bindings(conn, product="sources")] == [job]


def test_publication_racing_a_cutover_publishes_unbound(connect, tmp_path):
    a, b = connect(), connect()
    old_run = new_run(a, live=True)
    bound = new_job(a, old_run, expects=[{"product": "objects", "key": FIELD_KEY, "binding": None}])
    publish(a, bound, 1, _attempt(tmp_path, a, bound))
    binding = open_bindings(a, product="objects")[0][0]
    live = [r for r in open_bindings(a) if r[4] == old_run][0][0]
    late = new_job(a, old_run, expects=[{"product": "objects", "key": FIELD_KEY,
                                         "binding": binding}])
    prefix = _attempt(tmp_path, a, late)
    new_run_id = new_run(a)
    replacement = new_job(a, new_run_id)

    with a.cursor() as cur:
        apply(cur, [
            {"close": binding, "open": {"product": "objects", "key": FIELD_KEY,
                                        "job": replacement}},
            {"close": live, "open": {"survey": SURVEY, "dataset": DATASET, "run": new_run_id}},
        ], "a", "cutover")
    with ThreadPoolExecutor(1) as pool:
        pending = pool.submit(publish, b, late, 1, prefix)
        wait_until_blocked(connect(), b.get_backend_pid())
        a.commit()
        result = pending.result(timeout=10)

    assert result["published"] and result["group"] is None
    assert f"binding {binding} is no longer open" in result["refusal"]
    assert _count(a, "objects", late) == 3
    assert [r[3] for r in open_bindings(a, product="objects")] == [replacement]


def _difference_attempt(tmp_path, job, founded, memberships, reads, radius=1e-4, fields=None,
                        dataset=DATASET):
    """A difference job's catalog outputs, with its read and the catalog key in the manifest.

    ``fields`` names the locked fields (the field rule's manifest); without it the manifest
    names its one field as one written before the rule did.
    """
    root = tmp_path / f"job-{job}" / "attempt-1"
    write_attempt(root, {"objects": [{"field": 1, **o, "dataset": dataset}
                                     for o in founded],
                         "memberships": memberships})
    manifest = json.loads((root / "manifest.json").read_text())
    manifest["reads"] = reads
    manifest["catalog"] = ({"dataset": dataset, "field": 1, "radius": radius} if fields is None else
                           {"dataset": dataset, "fields": fields, "radius": radius})
    (root / "manifest.json").write_text(json.dumps(manifest))
    return root.as_uri()


def _member(job, owner, aid, sid, dra=0.0, field=1):
    return {"object_job": owner, "aid": aid, "field": field, "source_job": job, "sid": sid,
            "dra": dra, "ddec": 0.0, "flux": 1.0}


def test_reconcile_attaches_a_founder_to_one_founded_since_the_read_and_records_the_read(
        connect, tmp_path):
    """Jobs A and B of one run both read an empty catalog and founded an object at one star,
    0.18 arcseconds apart; A publishes first; B's object is not inserted and its membership
    goes to A's, rebased; a job C that read
    A's object publishes its own founder elsewhere untouched."""
    conn = connect()
    run = new_run(conn)
    a, b, c = (new_job(conn, run) for _ in range(3))
    publish(conn, a, 1, _difference_attempt(tmp_path, a, [{"aid": 7, "ra0": 10.0, "dec0": -5.0}],
                                            [_member(a, a, 7, 1)], []))
    d = 0.5e-4
    result = publish(conn, b, 1, _difference_attempt(
        tmp_path, b, [{"aid": 8, "ra0": 10.0 + d, "dec0": -5.0}], [_member(b, b, 8, 1, dra=0.1e-4)], []))
    publish(conn, c, 1, _difference_attempt(
        tmp_path, c, [{"aid": 9, "ra0": 11.0, "dec0": -5.0}], [_member(c, a, 7, 1), _member(c, c, 9, 2)],
        [{"product": "objects", "key": FIELD_KEY, "source_job": a}]))

    assert result["published"]
    assert job_show(conn, b)["manifest"]["reconcile"] == {
        "objects_between": 1, "reconciled": 1, "attached_memberships": 1}
    with conn.cursor() as cur:
        cur.execute("SELECT job, aid FROM objects ORDER BY job")
        assert cur.fetchall() == [(a, 7), (c, 9)]
        cur.execute("SELECT object_job, aid, dra FROM memberships WHERE job = %s", (b,))
        ((owner, aid, dra),) = cur.fetchall()
    conn.commit()
    assert (owner, aid) == (a, 7) and dra == pytest.approx(0.1e-4 + d)
    shown = job_show(conn, c)
    assert shown["inputs"] == []          # its membership's object_job names A; its manifest.json its read
    assert "reads" not in shown["manifest"]
    assert [r["source_job"] for r in published.reads(shown["manifest"]["prefix"])] == [a]
    assert shown["manifest"]["reconcile"]["reconciled"] == 0


def test_a_founder_attaches_to_another_runs_object_of_its_dataset_and_never_another_datasets(
        connect, tmp_path):
    """Objects across runs: a GBTDS run's job A founds an object at a star; an HLWAS run's job B
    of the same dataset read an empty catalog and founded one 0.18 arcseconds away, and at
    publish attaches to A's; a job E of another dataset founded one at A's very position, which
    B's reconcile never reads."""
    conn = connect()
    register_datasets(conn, DATASET, "E")
    runs = {name: create_run(conn, "tester", "t", "abc123", {}, survey, dataset)
            for name, survey, dataset in (("g", "GBTDS", DATASET), ("h", "HLWAS", DATASET),
                                          ("e", "GBTDS", "E"))}
    a, b, e = new_job(conn, runs["g"]), new_job(conn, runs["h"]), new_job(conn, runs["e"])
    publish(conn, a, 1, _difference_attempt(tmp_path, a, [{"aid": 7, "ra0": 10.0, "dec0": -5.0}],
                                            [_member(a, a, 7, 1)], []))
    publish(conn, e, 1, _difference_attempt(tmp_path, e, [{"aid": 7, "ra0": 10.0, "dec0": -5.0}],
                                            [_member(e, e, 7, 1)], [], dataset="E"))
    d = 0.5e-4
    result = publish(conn, b, 1, _difference_attempt(
        tmp_path, b, [{"aid": 8, "ra0": 10.0 + d, "dec0": -5.0}], [_member(b, b, 8, 1, dra=0.1e-4)], []))

    assert result["published"]
    assert job_show(conn, b)["manifest"]["reconcile"] == {
        "objects_between": 1, "reconciled": 1, "attached_memberships": 1}
    with conn.cursor() as cur:
        cur.execute("SELECT job, aid, dataset FROM objects ORDER BY job")
        assert cur.fetchall() == [(a, 7, DATASET), (e, 7, "E")]
        cur.execute("SELECT object_job, aid, dra FROM memberships WHERE job = %s", (b,))
        ((owner, aid, dra),) = cur.fetchall()
    conn.commit()
    assert (owner, aid) == (a, 7) and dra == pytest.approx(0.1e-4 + d)


def test_another_runs_publisher_holding_a_field_of_the_dataset_holds_a_job_back(
        connect, tmp_path, monkeypatch):
    """The field locks are the dataset's, with no run in the key: while another transaction holds
    field 1's lock of the dataset, as another run's publisher would, the job finds it held and
    tries again, and publishes once it is released; the same field's lock of another dataset is
    not held."""
    holder, conn = connect(), connect()
    run = new_run(holder)
    b = new_job(holder, run)
    prefix = _difference_attempt(tmp_path, b, [{"aid": 8, "ra0": 10.0, "dec0": -5.0}],
                                 [_member(b, b, 8, 1)], [], fields=[1])
    with holder.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s), 1)", (DATASET,))
    with conn.cursor() as cur:
        assert object_catalog.held(cur, DATASET, [1]) and not object_catalog.held(cur, "E", [1])
    conn.commit()
    refused, looking = threading.Event(), object_catalog.held

    def held(cur, dataset, fields):
        found = looking(cur, dataset, fields)
        if found:
            refused.set()
        return found

    monkeypatch.setattr(object_catalog, "held", held)
    with ThreadPoolExecutor(1) as pool:
        pending = pool.submit(publish, conn, b, 1, prefix)
        assert refused.wait(10)
        holder.commit()
        result = pending.result(timeout=10)
    assert result["published"] and result["metrics"]["publish_lock_tries"] > 1


def test_two_founders_either_side_of_a_boundary_serialise_on_a_shared_lock_and_end_as_one_object(
        connect, tmp_path, monkeypatch):
    """The field rule: job A founds in field 1 and job B in field 2, 0.18 arcseconds apart, both
    after an empty read, each locking both fields (each touched field and its neighbours). While
    another transaction holds field 1's lock B's publication finds it held and tries again; once
    it is released B's reconcile reads A's object in the neighbouring field and attaches to it."""
    a_conn, b_conn = connect(), connect()
    run = new_run(a_conn)
    a, b = new_job(a_conn, run), new_job(a_conn, run)
    publish(a_conn, a, 1, _difference_attempt(
        tmp_path, a, [{"aid": 7, "field": 1, "ra0": 10.0, "dec0": -5.0}], [_member(a, a, 7, 1)], [],
        fields=[1, 2]))
    prefix = _difference_attempt(
        tmp_path, b, [{"aid": 8, "field": 2, "ra0": 10.0 + 0.5e-4, "dec0": -5.0}],
        [_member(b, b, 8, 1, field=2)], [], fields=[2, 1])
    with a_conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s), 1)", (DATASET,))
    refused, looking = threading.Event(), object_catalog.held

    def held(cur, dataset, fields):
        found = looking(cur, dataset, fields)
        if found:
            refused.set()
        return found

    monkeypatch.setattr(object_catalog, "held", held)
    with ThreadPoolExecutor(1) as pool:
        pending = pool.submit(publish, b_conn, b, 1, prefix)
        assert refused.wait(10)
        a_conn.commit()
        result = pending.result(timeout=10)

    assert result["published"]
    assert job_show(a_conn, b)["manifest"]["reconcile"]["reconciled"] == 1
    with a_conn.cursor() as cur:
        cur.execute("SELECT job, aid, field FROM objects ORDER BY job")
        assert cur.fetchall() == [(a, 7, 1)]
        cur.execute("SELECT object_job, aid FROM memberships WHERE job = %s", (b,))
        assert cur.fetchall() == [(a, 7)]
        # The attached membership is filed under the surviving object's field, 1, not B's 2.
        cur.execute("SELECT tableoid::regclass::text, field FROM memberships WHERE job = %s", (b,))
        assert cur.fetchall() == [("memberships_1", 1)]
        cur.execute("SELECT parent, field FROM job_fields WHERE job = %s ORDER BY 1, 2", (b,))
        assert cur.fetchall() == [("memberships", 1)]
    a_conn.commit()


def test_a_job_that_founded_nothing_publishes_while_another_holds_its_fields_lock(connect, tmp_path):
    """A job C that read A's object and only joined it founded nothing, so it has nothing to
    reconcile and takes no lock: while another transaction holds field 1's lock of the dataset,
    as a founding publisher would, C publishes at its first try; its membership is on A's object,
    its read, 150 entries long, is in its manifest.json, and its reconcile is recorded as not read."""
    holder, conn = connect(), connect()
    run = new_run(holder)
    a, c = new_job(holder, run), new_job(holder, run)
    publish(holder, a, 1, _difference_attempt(tmp_path, a, [{"aid": 7, "ra0": 10.0, "dec0": -5.0}],
                                              [_member(a, a, 7, 1)], [], fields=[1, 2]))
    reads = [{"product": "objects", "key": {"dataset": DATASET}, "source_job": a}] * 150
    prefix = _difference_attempt(tmp_path, c, [], [_member(c, a, 7, 1)], reads, fields=[1, 2])
    with holder.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s), 1)", (DATASET,))
    with conn.cursor() as cur:
        assert object_catalog.held(cur, DATASET, [1])
    conn.commit()

    result = publish(conn, c, 1, prefix)

    holder.commit()
    assert result["published"]
    assert result["metrics"]["publish_lock_tries"] == 1 and result["metrics"]["publish_lock_fields"] == 0
    shown = job_show(conn, c)
    assert shown["manifest"]["reconcile"] == {
        "objects_between": None, "reconciled": 0, "attached_memberships": 0}
    assert [r["source_job"] for r in published.reads(prefix)] == [a] * 150 and shown["inputs"] == []
    with conn.cursor() as cur:
        cur.execute("SELECT object_job, aid, field FROM memberships WHERE job = %s", (c,))
        assert cur.fetchall() == [(a, 7, 1)]
        cur.execute("SELECT parent, field FROM job_fields WHERE job = %s ORDER BY 1, 2", (c,))
        assert cur.fetchall() == [("memberships", 1)]
    conn.commit()


def test_a_job_that_lost_a_try_loads_under_its_locks_and_its_rows_are_there_once(
        connect, tmp_path, monkeypatch):
    """A founding job with a table no field lock protects (a catalogs row): its first try finds
    its fields free, loads that table and loses the locks, so the load rolls back; its second try
    takes the locks first and loads under them. The row is there once, the first load is reported
    as made before the locks and the second as a step of the hold (publish-retry)."""
    conn = connect()
    job = new_job(conn, new_run(conn))
    root = tmp_path / f"job-{job}" / "attempt-1"
    write_attempt(root, {
        "catalogs": [{"dataset": DATASET, "name": "gaia", "version": "dr3", "location": "s3://b/gaia"}],
        "objects": [{"aid": 7, "dataset": DATASET, "field": 1, "ra0": 10.0, "dec0": -5.0}],
        "memberships": [_member(job, job, 7, 1)]})
    manifest = json.loads((root / "manifest.json").read_text())
    manifest["catalog"] = {"dataset": DATASET, "fields": [1, 2], "radius": 1e-4}
    (root / "manifest.json").write_text(json.dumps(manifest))
    taking, order = object_catalog.try_lock, []

    def try_lock(cur, dataset, fields):
        cur.execute("SELECT count(*) FROM catalogs WHERE job = %s", (job,))
        order.append(cur.fetchone()[0])                 # the rows loaded when the locks are tried
        return len(order) > 1 and taking(cur, dataset, fields)

    monkeypatch.setattr(object_catalog, "try_lock", try_lock)
    monkeypatch.setattr(importlib.import_module("rapidpipe.foundation.publish"), "lock_wait",
                        lambda tries: 0.0)

    result = publish(conn, job, 1, root.as_uri())

    assert result["published"] and result["metrics"]["publish_lock_tries"] == 2
    assert order == [1, 0]              # loaded before the first try's locks, not before the second's
    assert _count(conn, "catalogs", job) == 1 and _count(conn, "objects", job) == 1
    assert {"publish_load_catalogs_s", "publish_hold_load_catalogs_s"} <= result["metrics"].keys()


def _x_attempt(tmp_path, job, founded, memberships, xfounded, xmemberships, xreads, fields):
    """A difference job's catalog outputs and its xsources' (xobjects, xmemberships) with both
    catalogs' keys in the manifest."""
    root = tmp_path / f"job-{job}" / "attempt-1"
    write_attempt(root, {
        "objects": [{"field": 1, **o, "dataset": DATASET} for o in founded],
        "memberships": memberships,
        "xobjects": [{"field": 1, "flux0": 5.0, **o, "dataset": DATASET}
                     for o in xfounded],
        "xmemberships": xmemberships})
    manifest = json.loads((root / "manifest.json").read_text())
    manifest["reads"] = xreads
    for key in ("catalog", "xcatalog"):
        manifest[key] = {"dataset": DATASET, "fields": fields, "radius": 1e-4}
    (root / "manifest.json").write_text(json.dumps(manifest))
    return root.as_uri()


def _xmember(job, owner, xaid, xsid, dra=0.0, field=1):
    return {"object_job": owner, "xaid": xaid, "field": field, "source_job": job, "xsid": xsid,
            "dra": dra, "ddec": 0.0, "flux": 2.0}


def test_reconcile_attaches_a_founded_xobject_to_one_founded_since_the_read(connect, tmp_path):
    """dev's crossMatchXSources' catalog, reconciled as the objects are: jobs A and B both read an
    empty xobjects catalog and founded an xobject at one star; A publishes first; B's xobject is
    not inserted and its xmembership goes to A's, rebased, recorded as xreconcile beside the
    objects' reconcile (B's objects, elsewhere, are untouched); a job C that read A's xobjects
    founds nothing."""
    conn = connect()
    run = new_run(conn)
    a, b, c = (new_job(conn, run) for _ in range(3))
    publish(conn, a, 1, _x_attempt(tmp_path, a, [], [], [{"xaid": 7, "ra0": 10.0, "dec0": -5.0}],
                                   [_xmember(a, a, 7, 1)], [], [1, 2]))
    d = 0.5e-4
    result = publish(conn, b, 1, _x_attempt(
        tmp_path, b, [{"aid": 5, "ra0": 40.0, "dec0": -5.0}], [_member(b, b, 5, 1)],
        [{"xaid": 8, "ra0": 10.0 + d, "dec0": -5.0}], [_xmember(b, b, 8, 1, dra=0.1e-4)], [], [1, 2]))
    publish(conn, c, 1, _x_attempt(
        tmp_path, c, [], [], [], [_xmember(c, a, 7, 1)],
        [{"product": "xobjects", "key": FIELD_KEY, "source_job": a}], [1, 2]))

    assert result["published"]
    manifest = job_show(conn, b)["manifest"]
    assert manifest["xreconcile"] == {"objects_between": 1, "reconciled": 1, "attached_memberships": 1}
    assert manifest["reconcile"] == {"objects_between": 0, "reconciled": 0, "attached_memberships": 0}
    with conn.cursor() as cur:
        cur.execute("SELECT job, xaid, flux0 FROM xobjects ORDER BY job")
        assert cur.fetchall() == [(a, 7, 5.0)]
        cur.execute("SELECT object_job, xaid, dra FROM xmemberships WHERE job = %s", (b,))
        ((owner, xaid, dra),) = cur.fetchall()
        cur.execute("SELECT job, aid FROM objects")
        assert cur.fetchall() == [(b, 5)]
    conn.commit()
    assert (owner, xaid) == (a, 7) and dra == pytest.approx(0.1e-4 + d)
    # C founded no xobject, so its xobjects catalog was neither locked nor read.
    assert job_show(conn, c)["manifest"]["xreconcile"] == {
        "objects_between": None, "reconciled": 0, "attached_memberships": 0}


def _xset(conn, tmp_path, flags: list[int], **changes) -> tuple[int, str]:
    """A job expecting a ``sources`` binding and its attempt: a set with no ``sources`` rows (declared
    empty) and one xsource per entry of ``flags``; ``changes`` edit the xsources' manifest entry."""
    run = new_run(conn, live=True)
    job = new_job(conn, run, expects=[{"product": "sources", "key": {"dataset": DATASET, "expid": 1},
                                       "binding": None}])
    rows = [{**r, "flags": f} for r, f in zip(xsource_rows(NOV4, 8, n=len(flags)), flags)]
    root = tmp_path / f"job-{job}"
    write_attempt(root, {"sources": [], "xsources": rows})
    manifest = json.loads((root / "manifest.json").read_text())
    (entry,) = [o for o in manifest["outputs"] if o["table"] == "xsources"]
    entry.update({k: v for k, v in changes.items() if k != "selected"})
    if "selected" in changes:
        entry["loaded"]["rows"] = changes["selected"]
    manifest["empty_ok"] = ["sources", "xsources"]
    (root / "manifest.json").write_text(json.dumps(manifest))
    return job, root.as_uri()


@pytest.mark.parametrize("flags, loaded", [([0, 2, 0, 4], [1, 3]), ([2, 4], [])])
def test_a_table_loaded_in_part_takes_the_rows_selected_none_being_a_valid_answer(
        connect, tmp_path, flags, loaded):
    conn = connect()
    job, prefix = _xset(conn, tmp_path, flags)
    result = publish(conn, job, 1, prefix)
    assert result["refusal"] is None and result["group"] is not None
    with conn.cursor() as cur:
        cur.execute("SELECT xsid FROM xsources WHERE job = %s ORDER BY xsid", (job,))
        assert [x for (x,) in cur.fetchall()] == loaded
    conn.commit()
    held = published.read_file(prefix + "/xsources.parquet").to_pylist()
    assert [x["xsid"] for x in held] == list(range(1, len(flags) + 1)) and "classstar" in held[0]


@pytest.mark.parametrize("changes, message", [({"rows": 5}, "holds 4 rows, its stage made 5"),
                                              ({"selected": 3}, "its stage selected 3")])
def test_a_file_or_a_selection_that_is_not_what_the_stage_made_publishes_nothing(
        connect, tmp_path, changes, message):
    conn = connect()
    job, prefix = _xset(conn, tmp_path, [0, 2, 0, 4], **changes)
    with pytest.raises(PublishError, match=message):
        publish(conn, job, 1, prefix)
    assert job_show(conn, job)["state"] == "launched" and _count(conn, "xsources", job) == 0


def test_a_load_that_takes_fewer_rows_than_it_was_given_publishes_nothing(connect, tmp_path):
    """A trigger that drops a row stands in for a load that loses one without an error."""
    conn = connect()
    job, prefix = _xset(conn, tmp_path, [0, 0, 0])
    with conn.cursor() as cur:
        cur.execute("SELECT create_catalog_child('xsources', %s, 8)", (NOV4,))
        child = cur.fetchone()[0]
        cur.execute("CREATE FUNCTION pg_temp.lose() RETURNS trigger LANGUAGE plpgsql AS"
                    " $$ BEGIN RETURN CASE WHEN NEW.xsid = 2 THEN NULL ELSE NEW END; END $$")
        cur.execute(f"CREATE TRIGGER lose BEFORE INSERT ON {child} FOR EACH ROW EXECUTE FUNCTION pg_temp.lose()")
    conn.commit()
    with pytest.raises(PublishError, match="2 of 3 rows loaded"):
        publish(conn, job, 1, prefix)
    assert job_show(conn, job)["state"] == "launched" and _count(conn, "xsources", job) == 0


def test_a_product_kept_only_as_a_file_loads_nothing_and_must_hold_what_its_stage_made(connect, tmp_path):
    """``external`` has no table: its file is checked and the job binds; one short of a row, or a
    product that has a table declared as a file alone, publishes nothing."""
    conn = connect()
    run = new_run(conn, live=True)
    key = {"dataset": DATASET, "expid": 1, "sca": 8, "fid": 1}
    matches = [{"catid": str(n), "ra": 1.0, "dec": 1.0} for n in range(3)]

    def attempt(job, edit=lambda outputs: None) -> str:
        root = tmp_path / f"job-{job}"
        write_attempt(root, {"packets": [{**key, "source_job": job, "trigger_mjd": 1.0, "band": "F184",
                                          "schema_version": "00.10", "npackets": 0, "filename": "a",
                                          "index_filename": "i"}], "external": matches})
        manifest = json.loads((root / "manifest.json").read_text())
        edit({o["table"]: o for o in manifest["outputs"]})
        (root / "manifest.json").write_text(json.dumps(manifest))
        return root.as_uri()

    short, tabled = new_job(conn, run), new_job(conn, run)
    with pytest.raises(PublishError, match="external.parquet holds 3 rows, its stage made 4"):
        publish(conn, short, 1, attempt(short, lambda outputs: outputs["external"].update(rows=4)))
    with pytest.raises(PublishError, match="'packets' is not a product kept only as a file"):
        publish(conn, tabled, 1, attempt(tabled, lambda outputs: outputs["packets"].update(loaded=False)))
    job = new_job(conn, run, expects=[{"product": "packets", "key": key, "binding": None}])
    result = publish(conn, job, 1, attempt(job))
    assert result["refusal"] is None and result["group"] is not None          # a set of no alerts binds
    (entry,) = [o for o in job_show(conn, job)["manifest"]["outputs"] if o["table"] == "external"]
    assert entry["loaded"] is False and entry["rows"] == 3


def test_job_inputs_keeps_the_reads_no_other_row_gives():
    """The window's images; a source set only when its image is not among them; PSFs and reused packet
    sets; none of what the memberships, the images or their jobs' own inputs give."""
    reads = [{"product": p, "key": {}, "source_job": j} for p, j in (
        ("diffimages", 1), ("sources", 1), ("sources", 2), ("l2files", 3), ("exposures", 4), ("refimages", 5),
        ("psfs", 6), ("packets", 7), ("objects", 8), ("xobjects", 8))]
    publisher = importlib.import_module("rapidpipe.foundation.publish")
    assert [(r["product"], r["source_job"]) for r in publisher.recorded_reads(reads)] == [
        ("diffimages", 1), ("sources", 2), ("psfs", 6), ("packets", 7)]
