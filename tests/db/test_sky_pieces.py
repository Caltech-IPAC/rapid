"""The tables divided by sky: a fixed number of pieces, what lands in each, and what the stages read.

``database/schema.sql`` makes the pieces of ``sources``, ``xsources``,
``objects``, ``memberships``, ``xobjects``, ``xmemberships`` and ``forced``
with the schema. Contracts: the pipeline makes no table; an object's
memberships and forced photometry are in its piece; a job's row names the
cells its rows are in; each statement a stage sends opens only the pieces of
the cells it names; jobs that publish at once found each object once; the
publisher's reconcile read and the packet stage's reads return what the plain
conditions on the whole tables return. Run by database-tests.yml against
database/schema.sql.
"""

from __future__ import annotations

import contextlib
import json
import re
from concurrent.futures import ThreadPoolExecutor

import psycopg2
import psycopg2.extras

from rapidpipe.foundation import create_run, publish
from rapidpipe.foundation.catalog import between
from rapidpipe.foundation.local import run_job
from rapidpipe.foundation.publish import DIVIDED, FIELD_LOCKED
from rapidpipe.products.spatial import sky_cell, sky_cells, tessellation_field
from rapidpipe.science.spatial import field_center, field_neighbours
from rapidpipe.stages import packet
from tests.db.foundation_helpers import (
    DATASET, forced_row, new_job, new_run, register_datasets, write_attempt,
)


def _rows(conn, query, params=()):
    with conn.cursor() as cur:
        cur.execute(query, params)
        rows = cur.fetchall()
    conn.commit()
    return rows


def _object(aid: int, field: int) -> dict:
    return {"aid": aid, "dataset": DATASET, "field": field,
            "ra0": 10.0 + aid, "dec0": -5.0}


def _member(job: int, aid: int, field: int, sid: int) -> dict:
    return {"object_job": job, "aid": aid, "field": field, "source_job": job, "sid": sid,
            "dra": 1e-6 * sid, "ddec": 0.0, "flux": 100.0 + sid}


def _packet_set(root, forced: list[dict], image: dict[int, int], window=()) -> str:
    """A packet set's attempt: its forced rows, and the ``diffimages`` reads a packet job records,
    one per image of its window, which holds every image it has a row on and those of ``window``."""
    url = write_attempt(root, {"forced": forced})
    manifest = json.loads((root / "manifest.json").read_text())
    manifest["reads"] = [{"product": "diffimages", "source_job": image[pid],
                          "key": {"dataset": DATASET, "expid": pid, "sca": 8, "fid": 1}}
                         for pid in sorted({r["pid"] for r in forced} | set(window))]
    (root / "manifest.json").write_text(json.dumps(manifest))
    return url


def _xobject(xaid: int, field: int) -> dict:
    return {"xaid": xaid, "dataset": DATASET, "field": field,
            "ra0": 20.0 + xaid, "dec0": -5.0, "flux0": 7.5}


def _xmember(job: int, xaid: int, field: int, xsid: int) -> dict:
    return {"object_job": job, "xaid": xaid, "field": field, "source_job": job, "xsid": xsid,
            "dra": -1e-6 * xsid, "ddec": 0.0, "flux": 50.0 + xsid}


#: The tables of the schema, pieces included.
TABLES = "SELECT count(*) FROM pg_class WHERE relkind IN ('r', 'p') AND relnamespace = 'public'::regnamespace"


def _publish_two_fields(conn, tmp_path) -> tuple[int, int, int]:
    """A difference job founding objects and xobjects in fields 7 and 9 and a packet job carrying
    both fields' objects; returns (run, difference job, packet job)."""
    run = new_run(conn)
    diff = new_job(conn, run)
    publish(conn, diff, 1, write_attempt(tmp_path / f"job-{diff}", {
        "objects": [_object(1, 7), _object(2, 7), _object(3, 9)],
        "memberships": [_member(diff, 1, 7, 1), _member(diff, 2, 7, 2), _member(diff, 3, 9, 3)],
        "xobjects": [_xobject(1, 7), _xobject(4, 9)],
        "xmemberships": [_xmember(diff, 1, 7, 1), _xmember(diff, 4, 9, 2), _xmember(diff, 4, 9, 3)]}))
    pkt = new_job(conn, run)
    publish(conn, pkt, 1, write_attempt(tmp_path / f"job-{pkt}", {
        "forced": [forced_row(1, 7, 11), forced_row(3, 9, 33)]}))
    return run, diff, pkt


def test_every_divided_table_has_the_same_fixed_number_of_pieces(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT p.relname, count(*), min(pg_get_expr(c.relpartbound, c.oid)) FROM pg_inherits i"
                    " JOIN pg_class p ON p.oid = i.inhparent JOIN pg_class c ON c.oid = i.inhrelid"
                    " WHERE p.relkind = 'p' GROUP BY 1")
        pieces = {name: (n, bound) for name, n, bound in cur.fetchall()}
    assert set(pieces) == DIVIDED
    ((n, bound),) = set(pieces.values())
    assert f"modulus {n}," in bound and n & (n - 1) == 0          # whole, and can be doubled piece by piece


def test_a_job_s_rows_land_in_their_fields_cells_and_no_table_is_made(connect, tmp_path):
    conn = connect()
    tables = _rows(conn, TABLES)
    _, diff, pkt = _publish_two_fields(conn, tmp_path)
    for table in FIELD_LOCKED:
        assert _rows(conn, f"SELECT DISTINCT field, cell FROM {table} ORDER BY 1") == [
            (7, sky_cell(7)), (9, sky_cell(9))], table
    assert _rows(conn, "SELECT cells FROM jobs WHERE id = ANY(%s)", ([diff, pkt],)) == [
        (sky_cells([7, 9]),)] * 2
    # An object, its memberships and its forced photometry are in the same numbered piece.
    piece = "substring(tableoid::regclass::text FROM '[0-9]+$')"
    for aid, tabs in ((1, ("objects", "memberships", "forced")), (3, ("objects", "memberships", "forced"))):
        assert len({r for t in tabs for r in _rows(conn, f"SELECT {piece} FROM {t} WHERE aid = %s", (aid,))}) == 1
    # COPY keeps a NaN, a null and every digit of a float.
    assert _rows(conn, "SELECT psf_flux = 'NaN', psf_fluxerr, science_flux FROM forced WHERE aid = 1") == [
        (True, None, 1.0 / 3.0)]
    assert _rows(conn, TABLES) == tables


def test_a_membership_attached_to_an_object_in_another_field_goes_to_that_object_s_piece(
        connect, tmp_path):
    """Job A's object in field 1 was published with no membership; job B founded at the same
    star in field 2, and the reconcile attaches B's membership to A's object: it is filed under
    A's object's field, whose cell B's row then names."""
    conn = connect()
    run = new_run(conn)
    a, b = new_job(conn, run), new_job(conn, run)
    publish(conn, a, 1, write_attempt(tmp_path / f"job-{a}", {"objects": [_object(7, 1)]}))
    root = tmp_path / f"job-{b}"
    write_attempt(root, {"objects": [{**_object(8, 2), "ra0": 17.0 + 0.5e-4}],
                         "memberships": [_member(b, 8, 2, 1)]})
    manifest = json.loads((root / "manifest.json").read_text())
    manifest["catalog"] = {"dataset": DATASET, "fields": [1, 2], "radius": 1e-4}
    (root / "manifest.json").write_text(json.dumps(manifest))

    result = publish(conn, b, 1, root.as_uri())

    assert result["published"]
    assert _rows(conn, "SELECT job, aid, field FROM objects") == [(a, 7, 1)]
    assert _rows(conn, "SELECT object_job, aid, field, cell FROM memberships") == [(a, 7, 1, sky_cell(1))]
    assert _rows(conn, "SELECT cells FROM jobs WHERE id = %s", (b,)) == [([sky_cell(1)],)]


def test_the_reconcile_read_gives_the_dataset_s_objects_in_the_fields_founded_outside_the_read_in_order(
        connect, tmp_path):
    """catalog.between: the dataset's xobjects in the job's fields, of every run, whose founding job
    is neither the job nor one the read saw (the read's list as recorded, one entry per field and
    job), none of another dataset's or another field's, ordered by job and xaid."""
    conn = connect()
    register_datasets(conn, DATASET, "E")
    gbtds, hlwas, other = (create_run(conn, "tester", "t", "abc123", {}, survey, dataset)
                           for survey, dataset in (("GBTDS", DATASET), ("HLWAS", DATASET), ("GBTDS", "E")))
    founders = {}                                 # (xaid, field) of each, xaids out of job order
    for name, run, dataset, xaids in (("read", gbtds, DATASET, ((9, 7), (2, 9))),
                                      ("me", gbtds, DATASET, ((6, 7),)),
                                      ("since", gbtds, DATASET, ((8, 9), (3, 7), (5, 8))),
                                      ("other run", hlwas, DATASET, ((1, 7),)),
                                      ("other dataset", other, "E", ((4, 7),))):
        job = founders[name] = new_job(conn, run)
        publish(conn, job, 1, write_attempt(tmp_path / f"job-{job}", {
            "xobjects": [{**_xobject(xaid, field), "dataset": dataset} for xaid, field in xaids],
            "xmemberships": [_xmember(job, xaid, field, xaid) for xaid, field in xaids]}))
    with conn.cursor() as cur:
        got = between(cur, founders["me"], {"dataset": DATASET, "fields": [9, 7], "radius": 1.0},
                      [founders["read"], founders["read"]], "xobjects")
    conn.commit()
    expected = sorted((founders[name], xaid, 20.0 + xaid, -5.0, field)
                      for name, xaids in (("since", ((8, 9), (3, 7))), ("other run", ((1, 7),)))
                      for xaid, field in xaids)
    assert [tuple(r) for r in got] == expected


#: The reconcile read by its plain condition: every object of the dataset in the fields, less the jobs'.
_BETWEEN = ("SELECT o.job, o.{ident}, o.ra0, o.dec0, o.field FROM {table} o"
            " WHERE o.field = ANY(%s::integer[]) AND o.dataset = %s"
            " AND o.job <> %s AND NOT o.job = ANY(%s::bigint[]) ORDER BY o.job, o.{ident}")


def test_the_reconcile_read_by_founding_job_gives_the_rows_of_its_plain_condition(
        connect, tmp_path):
    """catalog.between, which walks the fields' founding jobs, on both catalogs: two
    datasets' jobs founding in the same fields, two runs of one dataset, a job founding in
    three fields, a field with no object, and every job as the reader with no read, each one other
    job read and all of them read. The rows and their order are the same every time, and another
    dataset's rows in a shared field never come back."""
    conn = connect()
    register_datasets(conn, DATASET, "E")
    gbtds, hlwas, other = (create_run(conn, "tester", "t", "abc123", {}, survey, dataset)
                           for survey, dataset in (("GBTDS", DATASET), ("HLWAS", DATASET), ("GBTDS", "E")))
    founders, ids = {}, iter(range(1, 100))
    for name, run, dataset, placed in (("g1", gbtds, DATASET, (7, 9)), ("g2", gbtds, DATASET, (7, 8, 9)),
                                       ("g3", gbtds, DATASET, (8,)), ("h1", hlwas, DATASET, (7, 7, 9)),
                                       ("e1", other, "E", (7, 9)), ("e2", other, "E", (7, 8))):
        job = founders[name] = new_job(conn, run)
        placed = [(next(ids), field) for field in placed]
        publish(conn, job, 1, write_attempt(tmp_path / f"job-{job}", {
            "objects": [{**_object(i, field), "dataset": dataset} for i, field in placed],
            "memberships": [_member(job, i, field, i) for i, field in placed],
            "xobjects": [{**_xobject(i, field), "dataset": dataset} for i, field in placed],
            "xmemberships": [_xmember(job, i, field, i) for i, field in placed]}))
    ours = [founders[name] for name in ("g1", "g2", "g3", "h1")]
    compared = returned = 0
    with conn.cursor() as cur:
        for table, ident in (("objects", "aid"), ("xobjects", "xaid")):
            for dataset, jobs in ((DATASET, ours), ("E", [founders["e1"], founders["e2"]])):
                for me in jobs:
                    for read in ([], *([j] for j in jobs if j != me), [j for j in jobs if j != me],
                                 [founders["e1"]]):
                        for fields in ([7], [9, 7], [8, 11, 7, 9, 7], [11]):
                            got = between(cur, me, {"dataset": dataset, "fields": fields, "radius": 1.0},
                                          read, table)
                            cur.execute(_BETWEEN.format(table=table, ident=ident),
                                        (sorted(fields), dataset, me, read))
                            assert got == cur.fetchall(), (table, dataset, me, read, fields)
                            if dataset == DATASET:
                                assert not {founders["e1"], founders["e2"], me, *read} & {r[0] for r in got}
                            compared += 1
                            returned += len(got)
    conn.commit()
    assert compared == 2 * (4 * 6 + 2 * 4) * 4 and returned > compared


#: The packet stage's reads by their plain conditions on the whole tables.
_ORIGINS = ("SELECT o.{aid} AS aid, o.ra0, o.dec0 FROM {objects} o"
            " WHERE (o.job, o.{aid}) IN (SELECT * FROM unnest(%(jobs)s::bigint[], %(aids)s::bigint[]))")
_MEMBERSHIPS = (
    "SELECT m.{aid} AS aid, m.source_job, m.{sid} AS sid FROM {memberships} m"
    " WHERE (m.object_job, m.{aid}) IN (SELECT * FROM unnest(%(jobs)s::bigint[], %(aids)s::bigint[]))"
    " AND (m.job = %(own)s OR EXISTS (SELECT 1 FROM official o WHERE o.closed_at IS NULL"
    " AND o.product = 'sources' AND o.job = m.job))")
_REUSE = ("SELECT f.*, o.key ->> 'dataset' AS p_dataset, (o.key ->> 'expid')::integer AS p_expid,"
          " (o.key ->> 'sca')::smallint AS p_sca, (o.key ->> 'fid')::smallint AS p_fid"
          " FROM forced f JOIN official o ON o.closed_at IS NULL"
          " AND o.product = 'packets' AND o.job = f.job WHERE f.field = ANY(%s::integer[]) AND f.pid = ANY(%s)")


def _bind(conn, product: str, job: int, expid: int, closed: bool = False) -> None:
    with conn.cursor() as cur:
        cur.execute("INSERT INTO official (product, key, job, opened_group, opened_by, opened_why,"
                    " closed_group, closed_by, closed_at, closed_why) VALUES (%s, %s, %s, 1, 't', 'test',"
                    " %s, %s, CASE WHEN %s THEN now() END, %s)",
                    (product, json.dumps({"dataset": DATASET, "expid": expid, "sca": 8, "fid": 1}), job,
                     *((2, "t", True, "test") if closed else (None, None, False, None))))
    conn.commit()


def _sorted_rows(conn, query, params):
    """The rows as text, sorted: the multiset a query returns, NaN equal to itself."""
    with conn.cursor() as cur:
        cur.execute(query, params)
        rows = sorted(repr(r) for r in cur.fetchall())
    conn.commit()
    return rows


def test_the_packet_stage_s_reads_give_the_rows_of_their_plain_conditions(connect, tmp_path):
    """Two runs' rows in fields 7 and 9: an object founded by each run, memberships into run A's
    objects from an official set, from run B's unbound set and from a set whose binding is closed,
    and forced rows of an open, a closed and an unbound packet set, each set with image 3 in its
    window and no row on it, for every own set and every pair and image chosen, other runs' rows
    included."""
    from psycopg2.extras import RealDictCursor

    from rapidpipe.stages.packet import ALERT_CATALOG, MEMBERSHIPS_SQL, ORIGINS_SQL, reuse_rows

    conn = connect()
    run_a, run_b = new_run(conn), new_run(conn)
    a, b, c = new_job(conn, run_a), new_job(conn, run_b), new_job(conn, run_b)
    publish(conn, a, 1, write_attempt(tmp_path / f"job-{a}", {
        "objects": [_object(1, 7), _object(3, 9)],
        "memberships": [_member(a, 1, 7, 1), _member(a, 3, 9, 3)],
        "xobjects": [_xobject(1, 7), _xobject(4, 9)],
        "xmemberships": [_xmember(a, 1, 7, 1), _xmember(a, 4, 9, 2)]}))
    for job, sid in ((b, 5), (c, 6)):                             # members of run A's objects
        publish(conn, job, 1, write_attempt(tmp_path / f"job-{job}", {
            "objects": [_object(1, 7)], "xobjects": [_xobject(4, 9)],
            "memberships": [_member(job, 1, 7, 1), {**_member(job, 1, 7, sid), "object_job": a},
                            {**_member(job, 3, 9, sid + 10), "object_job": a}],
            "xmemberships": [{**_xmember(job, 4, 9, sid), "object_job": a}, _xmember(job, 4, 9, 1)]}))
    _bind(conn, "sources", a, 1)
    _bind(conn, "sources", c, 3, closed=True)
    image = {pid: new_job(conn, run_a) for pid in (1, 2, 3, 5)}    # each image's difference job
    packets = [new_job(conn, run) for run in (run_a, run_b, run_b)]
    for n, pkt in enumerate(packets):
        publish(conn, pkt, 1, _packet_set(tmp_path / f"job-{pkt}", [
            {**forced_row(1, 7, 100 * n + 1), "pid": 1}, {**forced_row(3, 9, 100 * n + 2), "pid": 2},
            {**forced_row(3, 9, 100 * n + 3), "pid": 5}], image, window=[3]))
    _bind(conn, "packets", packets[0], 1)
    _bind(conn, "packets", packets[1], 2, closed=True)              # packets[2] is never bound

    for name, catalog in ((ALERT_CATALOG.parent, ALERT_CATALOG),):
        field = {1: 7, 3: 9, 4: 9}                                     # each object id's
        for jobs, aids in [([a], [1]), ([a, a], [1, 3]), ([a, a, b, c], [1, 4, 1, 4]), ([b], [1]), ([], [])]:
            keys = {"jobs": jobs, "aids": aids, "cells": sky_cells(field[x] for x in aids),
                    "object_cells": [sky_cell(field[x]) for x in aids]}
            assert _sorted_rows(conn, catalog.sql(ORIGINS_SQL), keys) == _sorted_rows(
                conn, catalog.sql(_ORIGINS), keys), (name, keys)
            for own in (a, b, c, 0):
                assert _sorted_rows(conn, catalog.sql(MEMBERSHIPS_SQL), {**keys, "own": own}) == _sorted_rows(
                    conn, catalog.sql(_MEMBERSHIPS), {**keys, "own": own}), (name, keys, own)
        assert len(_sorted_rows(conn, catalog.sql(_MEMBERSHIPS),
                                {"jobs": [a, a, a], "aids": [1, 3, 4], "own": b})) == 3   # not an empty case
    # The reuse read: the rows of the objects asked for, and the sets of all the fields' rows there.
    for fields in ([7, 9], [9], [8], []):
        for pids in ([1], [1, 2], [2, 5], [3], []):
            for aids in (a for a in ([1], [3], [1, 3], [4], []) if {field[x] for x in a} <= {*fields}):
                with conn.cursor(cursor_factory=RealDictCursor) as cur:
                    cur.execute(_REUSE, (fields, pids))
                    shipped = [dict(r) for r in cur.fetchall()]
                    reuse, sets = reuse_rows(cur, fields, aids, pids, [image[p] for p in pids])
                conn.commit()
                want = {r["forced_id"]: {k: v for k, v in r.items()
                                         if k not in ("job", "cell", "p_dataset", "p_expid", "p_sca", "p_fid")}
                        for r in shipped if r["aid"] in aids}
                assert repr(sorted(reuse.items())) == repr(sorted(want.items())), (fields, pids, aids)
                assert sets == ({r["job"]: {"dataset": r["p_dataset"], "expid": r["p_expid"],
                                            "sca": r["p_sca"], "fid": r["p_fid"]} for r in shipped}
                                if aids else {}), (fields, pids, aids)
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        reuse, sets = reuse_rows(cur, [7, 9], [1, 3], [1, 2], [image[1], image[2]])
    conn.commit()
    assert len(reuse) == 2 and list(sets) == [packets[0]]          # the open set's two


def test_the_reuse_read_returns_a_trigger_object_s_row_and_not_another_object_s(connect, tmp_path):
    """An official packet set holds two rows on one image, one of the job's object and one of an
    object the job does not alert on: the reuse read returns the first and not the second, and
    records the set as read."""
    from psycopg2.extras import RealDictCursor

    from rapidpipe.stages.packet import reuse_rows

    conn = connect()
    run = new_run(conn)
    image, pkt = new_job(conn, run), new_job(conn, run)
    publish(conn, pkt, 1, _packet_set(tmp_path / f"job-{pkt}", [
        {**forced_row(1, 7, 11), "pid": 4}, {**forced_row(2, 7, 12), "pid": 4}], {4: image}))
    _bind(conn, "packets", pkt, 1)
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        reuse, sets = reuse_rows(cur, [7], [1], [4], [image])
    conn.commit()
    assert list(reuse) == [11] and reuse[11]["aid"] == 1 and "job" not in reuse[11]
    assert sets == {pkt: {"dataset": DATASET, "expid": 1, "sca": 8, "fid": 1}}


def test_the_reuse_read_names_every_column_offorced_row(connect):
    """The read's named columns are forced's, in the table's order, so a column added to the
    table must be added to the read and to forced.parquet."""
    from rapidpipe.stages.packet import REUSE_COLUMNS

    got = [name for (name,) in _rows(connect(), "SELECT attname FROM pg_attribute WHERE attrelid ="
                                                " 'forced'::regclass AND attnum > 0 AND NOT attisdropped"
                                                " ORDER BY attnum")]
    assert list(REUSE_COLUMNS) == [c for c in got if c != "cell"]  # the publisher's, from the field


def test_a_pair_two_official_sets_hold_is_reused_from_the_later_processed_whatever_its_storage_order(
        connect, tmp_path):
    """Two official sets hold one pair, the later processed loaded first: the read keeps that
    copy, not the one stored last, and drops the set's job."""
    from psycopg2.extras import RealDictCursor

    from rapidpipe.stages.packet import reuse_rows

    conn = connect()
    run = new_run(conn)
    image, early, late = new_job(conn, run), new_job(conn, run), new_job(conn, run)
    for pkt, time_proc in ((late, 61000.9), (early, 61000.1)):      # the later processed first
        publish(conn, pkt, 1, _packet_set(tmp_path / f"job-{pkt}",
                                          [{**forced_row(1, 7, 11), "pid": 4, "time_proc": time_proc}],
                                          {4: image}))
    _bind(conn, "packets", late, 1)
    _bind(conn, "packets", early, 2)
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT job FROM forced ORDER BY ctid")
        assert [r["job"] for r in cur.fetchall()] == [late, early]   # storage order would pick early
        reuse, sets = reuse_rows(cur, [7], [1], [4], [image])
    conn.commit()
    assert list(reuse) == [11] and reuse[11]["time_proc"] == 61000.9 and "job" not in reuse[11]
    assert set(sets) == {early, late}


def test_the_sets_read_records_a_set_reached_only_through_an_object_the_job_does_not_alert_on(
        connect, tmp_path):
    """An official packet set holds a row on the job's image, of an object in the job's field that
    is not one of the job's: no row is reused, and the set is recorded as read."""
    from psycopg2.extras import RealDictCursor

    from rapidpipe.stages.packet import reuse_rows

    conn = connect()
    run = new_run(conn)
    image, pkt = new_job(conn, run), new_job(conn, run)
    publish(conn, pkt, 1, _packet_set(tmp_path / f"job-{pkt}", [{**forced_row(2, 7, 12), "pid": 4}],
                                      {4: image}))
    _bind(conn, "packets", pkt, 1)
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        reuse, sets = reuse_rows(cur, [7], [1], [4], [image])
    conn.commit()
    assert reuse == {} and list(sets) == [pkt]


#: The sky cells a statement names as values, psycopg2's rendering of a list of integers.
NAMED_CELLS = re.compile(r"cell = ANY\((?:ARRAY\[([\d,]*)\]|'\{\}')::integer\[\]\)")


def _pieces_opened(cur, statement: str) -> set[str]:
    """The pieces of the divided tables in ``statement``'s plan."""
    cur.execute("EXPLAIN (FORMAT JSON) " + statement)
    opened, nodes = set(), [cur.fetchone()[0][0]["Plan"]]
    while nodes:
        node = nodes.pop()
        nodes += node.get("Plans", [])
        if "Relation Name" in node:
            opened.add(node["Relation Name"])
    return {r for r in opened if re.sub(r"_\d+$", "", r) in DIVIDED}


def _pieces_of(cur, cells: set[int]) -> set[str]:
    """The pieces that hold ``cells``, of every divided table."""
    cur.execute("SELECT c.relname FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid"
                " JOIN pg_partitioned_table t ON t.partrelid = i.inhparent"
                " CROSS JOIN LATERAL regexp_match(pg_get_expr(c.relpartbound, c.oid),"
                " 'modulus (\\d+), remainder (\\d+)') b"
                " WHERE EXISTS (SELECT 1 FROM unnest(%s::integer[]) u WHERE"
                " satisfies_hash_partition(i.inhparent, b[1]::integer, b[2]::integer, u))", (sorted(cells),))
    return {name for (name,) in cur.fetchall()}


def _recording(statements: list[str]):
    """A cursor class that keeps each statement it sends, its values filled in."""
    class Recording(psycopg2.extras.RealDictCursor):
        def execute(self, query, vars=None):
            result = super().execute(query, vars)
            statements.append(self.query.decode())
            return result
    return Recording


def test_each_read_of_a_stage_opens_only_the_pieces_of_the_cells_it_names(connect, tmp_path, monkeypatch):
    """The statements a packet job sends as it runs, the difference job's reads of both catalogs and
    the publisher's reconcile read: every one that reads a divided table names its cells as values,
    and its plan opens their pieces and no other."""
    from rapidpipe.stages import difference
    from tests.db.test_packet_inputs import packet_job

    conn = connect()
    statements: list[str] = []
    monkeypatch.setattr(packet, "RealDictCursor", _recording(statements))
    job, *_ = packet_job(conn, tmp_path)
    assert run_job(lambda: contextlib.closing(connect()), job, tmp_path.as_uri(), packet.run)["published"]
    with conn.cursor(cursor_factory=_recording(statements)) as cur:
        near = sorted({800000, *field_neighbours(800000)})
        for statement in (difference.OBJECTS_SQL, difference.XOBJECTS_SQL):
            cur.execute(statement, (sky_cells(near), near, DATASET))
        for table in ("objects", "xobjects"):
            between(cur, job, {"dataset": DATASET, "fields": near}, [1, 2], table)
    reading = [s for s in statements if re.search(rf"\b(?:FROM|JOIN) (?:{'|'.join(DIVIDED)})\b", s)]
    with conn.cursor() as cur:
        for statement in reading:
            named = NAMED_CELLS.findall(statement)
            assert named, statement
            cells = {int(c) for group in named for c in group.split(",") if c}
            opened = _pieces_opened(cur, statement)
            assert opened <= _pieces_of(cur, cells), statement
            assert len(opened) <= 4 * len({re.sub(r"_\d+$", "", r) for r in opened}), statement
    conn.commit()
    tables = {t for s in reading for t in re.findall(r"\b(?:FROM|JOIN) (\w+)", s)} & DIVIDED
    assert tables == {"xsources", "xsource_scores", "xmemberships", "xobjects", "objects", "forced"}    # every read seen
    assert len(reading) == 12


def test_jobs_publishing_at_once_found_each_object_once(connect, tmp_path):
    """Six jobs that each read an empty catalog and found the same forty objects, half of them either
    side of a field boundary within the match radius, publish together: one object stands at each
    place, every job a member of it, in its object's piece."""
    conn = connect()
    run = new_run(conn)
    home = 800000
    ra, dec = field_center(home)
    beside = next(f for f in field_neighbours(home) if abs(field_center(f)[1] - dec) < 1e-6
                  and 0 < field_center(f)[0] - ra < 1)
    low, high = ra, field_center(beside)[0]
    while high - low > 1e-9:                                    # the two fields' shared edge
        middle = (low + high) / 2
        low, high = (middle, high) if tessellation_field(middle, dec) == home else (low, middle)
    radius = 2.8e-5
    places = [(high if n % 2 else ra, dec + 1e-3 * n) for n in range(-20, 20)]
    prefixes = {}
    for k in range(6):
        job = new_job(conn, run)
        founded, members = [], []
        for n, (ra0, dec0) in enumerate(places):
            at = ra0 + (1e-6 if (k + n // 2) % 2 else -1e-6)    # two jobs' places fall either side
            field = tessellation_field(at, dec0)
            founded.append({"xaid": 1000 * k + n, "dataset": DATASET, "field": field, "ra0": at, "dec0": dec0,
                            "flux0": 1.0})
            members.append({**_xmember(job, 1000 * k + n, field, n + 1), "dra": 0.0})
        root = tmp_path / f"job-{job}"
        write_attempt(root, {"xobjects": founded, "xmemberships": members})
        manifest = json.loads((root / "manifest.json").read_text())
        fields = {f["field"] for f in founded}
        manifest["xcatalog"] = {"dataset": DATASET, "radius": radius,
                                "fields": sorted(fields.union(*(field_neighbours(f) for f in fields)))}
        (root / "manifest.json").write_text(json.dumps(manifest))
        prefixes[job] = root.as_uri()
    connections = {job: connect() for job in prefixes}
    with ThreadPoolExecutor(len(prefixes)) as pool:
        results = list(pool.map(lambda job: publish(connections[job], job, 1, prefixes[job]), prefixes))

    assert all(r["published"] for r in results)
    assert _rows(conn, "SELECT count(*), count(DISTINCT job), count(DISTINCT field) FROM xobjects") == [(40, 1, 2)]
    assert _rows(conn, "SELECT count(*), count(DISTINCT job), min(n), max(n) FROM (SELECT m.job, count(*) OVER"
                       " (PARTITION BY m.object_job, m.xaid) n FROM xmemberships m JOIN xobjects o"
                       " ON o.cell = m.cell AND o.field = m.field AND o.job = m.object_job"
                       " AND o.xaid = m.xaid) x") == [(240, 6, 6, 6)]
