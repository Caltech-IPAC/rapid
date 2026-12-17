"""Readers of the split tables read child tables, and read the same rows the parents give.

``sources_of`` and ``xsources_of`` (``database/schema.sql``) and the named queries and
operator scripts rewritten on them and on the field children's ``<parent>_in``,
``<parent>_of`` and ``objects_official_in`` (rapid_docs decisions.md, children-reads and
field-children) are checked against readings of the parent tables on the same data; test
code may read a parent.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import re
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from rapidpipe.foundation import publish
from rapidpipe.stages import packet
from tests.db.foundation_helpers import DATASET, alert_index, new_job, new_run, write_attempt
from tests.db.proof.fixture import World
from tests.db.test_children import NOV4, source_rows, xsource_rows
from tests.db.test_queries import load_queries, q3c_present, world  # noqa: F401 (the fixture)

REPO = Path(__file__).resolve().parents[2]
#: The columns the packet stage reads of an xsource.
XSOURCE_FIELDS = re.findall(r"s\.(\w+)", packet.XSOURCE_COLUMNS)


def _script(name: str):
    spec = importlib.util.spec_from_file_location(name, REPO / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _rows(conn, query, params=()):
    with conn.cursor() as cur:
        cur.execute(query, params)
        rows = cur.fetchall()
    conn.commit()
    return rows


def test_sources_of_and_xsources_of_read_the_sets_rows_from_their_children(connect, tmp_path):
    conn = connect()
    run = new_run(conn)
    jobs = []
    for n, (mjdobs, sca, with_l2) in enumerate(((NOV4 + 0.2, 8, True), (NOV4 + 1.3, 3, False))):
        job = new_job(conn, run)
        key = {"dataset": DATASET, "expid": n + 1, "sca": sca, "fid": 1}
        diff = {"pid": 500 + n, **key, "field": 1, "jd": mjdobs + 2400000.5, "infobitssci": 0,
                "infobitsref": 0, "status": 1, "filename": "d.fits",
                **{f"{c}{i}": 1.0 for i in range(5) for c in ("ra", "dec")}}
        tables = {"diffimages": [diff], "sources": source_rows(mjdobs, sca, expid=n + 1),
                  "xsources": xsource_rows(mjdobs, sca)}
        if with_l2:                                   # the lineage the stages write; the other
            diff["rid"] = 9000 + n                    # set has none and falls back to its jd
            tables["l2files"] = [{"rid": 9000 + n, **key, "field": 1, "hp6": 1, "hp9": 1,
                                  "dateobs": "2026-11-04T04:48:00", "mjdobs": mjdobs, "exptime": 60.0,
                                  "filename": "l2.fits", "checksum": "0" * 32, "crval1": 1.0,
                                  "crval2": 1.0, "crpix1": 1.0, "crpix2": 1.0, "cd11": 1.0, "cd12": 0.0,
                                  "cd21": 0.0, "cd22": 1.0, "ra": 1.0, "dec": 1.0,
                                  **{f"{c}{i}": 1.0 for i in range(5) for c in ("ra", "dec")}}]
        publish(conn, job, 1, write_attempt(tmp_path / f"job-{job}", tables))
        jobs.append(job)
    empty = new_job(conn, run)                        # a set with no rows: no child, no rows

    for table in ("sources", "xsources"):
        key = "sid" if table == "sources" else "xsid"
        want = _rows(conn, f"SELECT * FROM {table} WHERE job = ANY(%s) ORDER BY job, {key}",
                     (jobs + [empty],))
        got = _rows(conn, f"SELECT * FROM {table}_of(%s::bigint[]) ORDER BY job, {key}",
                    (jobs + [empty],))
        assert got == want and len(got) == (6 if table == "sources" else 4)
        assert _rows(conn, f"SELECT count(*) FROM {table}_of(%s::bigint[])", ([jobs[1]],)) == [
            (3 if table == "sources" else 2,)]
        assert _rows(conn, f"SELECT count(*) FROM {table}_of(%s::bigint[])", ([empty],)) == [(0,)]
    assert _rows(conn, "SELECT source_set_child('sources', %s), source_set_child('xsources', %s)",
                 (jobs[0], jobs[1])) == [("sources_20261104_8", "xsources_20261105_3")]


#: The named queries as they read the parents before the changes (rapid 523, and the field
#: children's), the reference. ``alerts`` is every set's index file as a table, one row per alert
#: (``_alerts_table``): what ``packets`` held before it held one row a set.
QUERIES_ON_PARENTS = {
    "current_image_and_source_set": """
SELECT l.rid, l.filename AS l2file, d.pid, d.filename AS diffimage, o.job AS source_set,
       (SELECT count(*) FROM sources s WHERE s.job = o.job) AS nsources
FROM l2files_official l
LEFT JOIN diffimages_official d
    ON (d.dataset, d.expid, d.sca, d.fid) = (l.dataset, l.expid, l.sca, l.fid)
LEFT JOIN official o
    ON o.closed_at IS NULL AND o.product = 'sources'
    AND o.key = jsonb_build_object('dataset', l.dataset, 'expid', l.expid, 'sca', l.sca, 'fid', l.fid)
WHERE l.dataset = %(dataset)s AND l.expid = %(expid)s AND l.sca = %(sca)s AND l.fid = %(fid)s""",
    "object_history": """
SELECT * FROM (
    SELECT 'detection' AS kind, s.mjdobs, s.fluxfit::double precision AS flux,
           s.fluxfit::double precision / nullif(s.snrfit, 0) AS fluxerr, m.source_job AS job, m.xsid AS id
    FROM xmemberships_official m
    JOIN xsources s ON s.job = m.source_job AND s.xsid = m.xsid
    WHERE m.object_job = %(object_job)s AND m.xaid = %(aid)s
    UNION ALL
    (SELECT DISTINCT ON (f.forced_id) 'forced', f.mjdobs, f.psf_flux, f.psf_fluxerr, f.job,
            f.forced_id
     FROM forced f
     WHERE f.aid = %(aid)s
       AND EXISTS (SELECT 1 FROM alerts p WHERE p.job = f.job AND p.aid = f.aid
                   AND p.object_job = %(object_job)s)
     ORDER BY f.forced_id, f.job)
) history
ORDER BY mjdobs, kind, job, id""",
    "chip_sources": """
SELECT s.sid, s.ra, s.dec, s.fluxfit, s.fluxerr, f.filter, e.exptime
FROM sources_official s
JOIN filters f ON f.fid = s.fid
LEFT JOIN exposures_official e ON (e.dataset, e.expid) = (s.dataset, s.expid)
WHERE s.dataset = %(dataset)s AND s.expid = %(expid)s AND s.sca = %(sca)s AND s.fid = %(fid)s
  AND s.flags & ~16384 = 0
ORDER BY s.sid""",
    "field_objects_and_members": """
SELECT o.job AS object_job, o.aid, o.ra0, o.dec0, o.nsources, m.source_job, m.sid
FROM objects_official o
JOIN memberships_official m ON m.object_job = o.job AND m.aid = o.aid
WHERE o.dataset = %(dataset)s AND o.field = %(field)s
ORDER BY o.aid, m.source_job, m.sid""",
    "packet_history_by_observation": """
SELECT p.job, p.sid, p.aid, p.object_job, p.source_job, p.trigger_mjd, p.schema_version,
       o.id AS binding
FROM alerts p
LEFT JOIN official o ON o.closed_at IS NULL AND o.product = 'packets' AND o.job = p.job
WHERE p.dataset = %(dataset)s AND p.expid = %(expid)s AND p.sca = %(sca)s AND p.fid = %(fid)s
ORDER BY p.job, p.sid""",
    "packet_history_by_source": """
SELECT p.job, p.expid, p.sca, p.fid, p.aid, p.object_job, p.trigger_mjd, o.id AS binding
FROM alerts p
LEFT JOIN official o ON o.closed_at IS NULL AND o.product = 'packets' AND o.job = p.job
WHERE p.source_job = %(source_job)s AND p.sid = %(sid)s
ORDER BY p.job""",
    "packet_history_by_object": """
SELECT p.job, p.expid, p.sca, p.fid, p.source_job, p.sid, p.object_job, p.trigger_mjd,
       o.id AS binding
FROM alerts p
LEFT JOIN official o ON o.closed_at IS NULL AND o.product = 'packets' AND o.job = p.job
WHERE p.object_job = %(object_job)s AND p.aid = %(aid)s
ORDER BY p.trigger_mjd, p.job""",
}

#: The q3c named query as it read the parent; compared where q3c is installed.
Q3C_ON_PARENTS = {
    "objects_in_cone": """
SELECT o.aid, o.ra0, o.dec0, o.nsources, o.job AS object_job
FROM objects_official o
WHERE q3c_radial_query(o.ra0, o.dec0, %(ra)s, %(dec)s, %(radius)s)
  AND o.dataset = %(dataset)s
ORDER BY o.aid""",
}


def _alerts_table(conn) -> None:
    """A temporary table ``alerts`` of the rows of every packet set's index file."""
    sets = [job for (job,) in _rows(conn, "SELECT job FROM packets ORDER BY job")]
    with conn.cursor() as cur:
        cur.execute("CREATE TEMP TABLE alerts (job bigint, dataset text, expid integer, sca smallint, fid smallint,"
                    " object_job bigint, aid bigint, source_job bigint, sid bigint, trigger_mjd float8,"
                    " schema_version text)")
        columns = ("dataset", "expid", "sca", "fid", "object_job", "aid", "source_job", "sid", "trigger_mjd",
                   "schema_version")
        for job in sets:
            cur.executemany("INSERT INTO alerts VALUES (%s" + ", %s" * len(columns) + ")",
                            [(job, *(r[c] for c in columns)) for r in alert_index(conn, job)])
    conn.commit()


def test_the_named_queries_give_the_rows_they_gave_on_the_parents(world):
    w, params = world
    _alerts_table(w.conn)
    queries = load_queries()
    references = {**QUERIES_ON_PARENTS, **(Q3C_ON_PARENTS if q3c_present(w.conn) else {})}
    for name, reference in references.items():
        assert re.search(r"\b(?:\w+_(?:of|in)|set_alerts)\(", queries[name][1]), name
        with w.conn.cursor() as cur:
            cur.execute(reference, params)
            want = cur.fetchall()
            cur.execute(queries[name][1], params)
            got = cur.fetchall()
        w.conn.commit()
        assert want, f"{name} returned no rows to compare"
        assert got == want, name


def _proof_run(connect, tmp_path, settings) -> tuple[World, int, dict]:
    w = World(connect(), tmp_path / "world")
    run = w.run("children-reads", settings=settings, live=True)
    return w, run, w.recipe(run, epochs=(1, 2))


def test_validate_runs_checks_pass_and_read_the_parents_rows(connect, tmp_path):
    w, run, made = _proof_run(connect, tmp_path, {
        "associate": {"match_radius": 1.0e-4, "source_flags": 0, "min_snr": 0.0}})
    twice = w.difference(run, 1, 1, expects=None)
    first = made["differences"][(1, 1)]
    validate = _script("validate_run")
    validate._s3 = None
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        verdicts = {"lineage": validate.check_lineage(run), "counts": validate.check_counts(run), "tables": validate.check_tables(run),
                    "twice": validate.check_twice(first, twice)}
    assert verdicts == dict.fromkeys(verdicts, True), out.getvalue()
    pairs = [tuple(r) for r in w.rows("SELECT DISTINCT object_job, xaid FROM xmemberships WHERE job = %s",
                                      (first,))]
    reference: dict = {}
    for object_job, aid, source_job, sid, mjdobs in w.rows(
            "SELECT DISTINCT m.object_job, m.xaid, m.source_job, m.xsid, s.mjdobs FROM xmemberships m"
            " JOIN xsources s ON s.job = m.source_job AND s.xsid = m.xsid JOIN job_inputs i"
            " ON i.job = %s AND i.kind = 'input' AND i.product = 'sources' AND i.source_job = m.job"
            " WHERE (m.object_job, m.xaid) IN (SELECT * FROM unnest(%s::bigint[], %s::bigint[]))",
            (made["packets"][(1, 1)], [p[0] for p in pairs], [p[1] for p in pairs])):
        reference.setdefault((object_job, aid), {})[(source_job, sid)] = mjdobs
    assert reference and dict(validate.members_by_aid(made["packets"][(1, 1)], pairs)) == reference


def test_completeness_reads_the_run_s_official_sets_from_their_files(connect, tmp_path):
    """The detections are every row of the official sets' xsources.parquet, by xsid, the ones the
    database does not hold too; the packets the rows of the official sets' index files; the sets a
    packet job read its manifest's. ``expids`` narrows all three; a superseded set is not read."""
    w, run, made = _proof_run(connect, tmp_path, {"intake": {}})
    w.difference(run, 1, 1, expects=None)                     # published, never bound
    flagged = made["differences"][(1, 1)]
    path = tmp_path / "world" / f"job-{flagged}" / "attempt-1" / "xsources.parquet"
    rows = pq.read_table(path).to_pylist()
    pq.write_table(pa.Table.from_pylist([*rows, {**rows[0], "xsid": 99, "flags": 4, "fluxfit": None}]), path)
    completeness = _script("completeness")
    data = completeness.load(w.conn, run)
    want = w.rows("SELECT s.job, s.xsid FROM xsources_official s WHERE s.run = %s", (run,)) + [(flagged, 99)]
    assert sorted(zip(data["sources"]["job"], data["sources"]["sid"])) == sorted(want)
    (extra,) = data["sources"][data["sources"]["sid"] == 99].to_dict("records")
    assert (extra["flags"], extra["fluxfit"], extra["in_field"]) == (4, 1.5, True)   # no fit: the aperture's
    packets = data["packets"]
    assert set(packets["job"]) == set(made["packets"].values()) and not packets["sent"].any()
    assert sorted(zip(packets["source_job"], packets["sid"])) == sorted(w.rows(
        "SELECT source_job, sid FROM set_alerts(ARRAY(SELECT job FROM packets_official))"))
    assert data["read_sets"] == {made["packets"][k]: {made["differences"][k]} for k in made["packets"]}
    one = completeness.load(w.conn, run, {2})
    assert set(one["sources"]["expid"]) == set(one["packets"]["expid"]) == {2}


def _alerts(conn, job: int) -> list[tuple]:
    return [tuple(r) for r in _rows(conn, "SELECT sid, object_job, aid FROM set_alerts(ARRAY[%s]::bigint[])"
                                          " ORDER BY sid", (job,))]


def test_set_alerts_makes_the_packet_stages_choice(connect, tmp_path):
    """The object of a trigger in several is the lowest xaid, then the lowest founding job; where the
    set holds fewer alerts than it had triggers they are its strongest, ranked as ``cap_triggers`` ranks
    them, a source the fit could not fit by its aperture, a tie to the lower xsid; the same set cut
    at every length is compared with that function itself. A set of none has none."""
    from rapidpipe.science.alerts.records import Source
    from rapidpipe.stages.packet import cap_triggers

    conn = connect()
    run = new_run(conn)
    strengths = [(10.0, 9.0), (-40.0, 12.0), (None, None), (3.0, 0.0), (7.0, -11.0), (10.0, 9.0), (0.0, 5.0),
                 (float("nan"), 8.0)]                          # (fluxfit, snrfit) of xsids 1 to 8
    apertures = [(1.0, 1.0)] * 2 + [(20.0, 2.0), (5.0, 0.0)] + [(1.0, 1.0)] * 2 + [(6.0, -1.0), (9.5, 1.0)]
    template = xsource_rows(NOV4 + 0.2, 8, n=len(strengths))
    rows = [{**r, "fluxfit": f, "snrfit": s, "fluxap1": a, "fluxerrap1": e}
            for r, (f, s), (a, e) in zip(template, strengths, apertures)]
    rows.append({**template[0], "xsid": 9, "flags": 2})        # not loaded: never an alert
    sources = new_job(conn, run)
    key = {"dataset": DATASET, "expid": 1, "sca": 8, "fid": 1}
    diff = {"pid": 500, **key, "field": 1, "jd": NOV4 + 0.2 + 2400000.5, "infobitssci": 0, "infobitsref": 0,
            "status": 1, "filename": "d.fits", **{f"{c}{i}": 1.0 for i in range(5) for c in ("ra", "dec")}}
    member = {"object_job": sources, "field": 1, "source_job": sources, "dra": 0.0, "ddec": 0.0, "flux": 1.0}
    publish(conn, sources, 1, write_attempt(tmp_path / "sources", {
        "diffimages": [diff], "xsources": rows,
        "xmemberships": [{**member, "xaid": 100 + r["xsid"], "xsid": r["xsid"]} for r in rows]
        + [{**member, "xaid": 50, "field": 2, "xsid": 1}]}))   # xsid 1 in two objects, of two fields

    def source(r):
        fitted = {k: packet.xsource_fields(r)[k] for k in ("fluxfit", "fluxerr", "apflux", "apfluxerr")}
        return type("S", (), {"sid": r["xsid"], **fitted, "snr": property(Source.snr.fget)})()

    triggers = [source({**dict.fromkeys(XSOURCE_FIELDS), **r}) for r in rows[:-1]]
    for n in range(len(triggers) + 1):
        kept, _ = cap_triggers(triggers, n)
        job = new_job(conn, run)
        publish(conn, job, 1, write_attempt(tmp_path / f"set-{n}", {"packets": [{
            **key, "source_job": sources, "trigger_mjd": 1.0, "band": "F184", "schema_version": "00.10",
            "npackets": n, "filename": "a", "index_filename": "i"}]}))
        assert _alerts(conn, job) == [(s.sid, sources, 50 if s.sid == 1 else 100 + s.sid) for s in kept], n


def test_the_lineage_queries_follow_the_matched_objects_and_the_rows_not_recorded(world):
    """An alert set's ancestors hold the difference that founded an object a set it read matched, and
    the intake of the images, though no job_inputs row names either; a reference's descendants hold
    the difference that matched an object founded against it, and that one's packet set."""
    w, params = world
    queries = load_queries()
    first, second = params["source_job"], w.rows(
        "SELECT source_job FROM packets WHERE job = %s", (params["packet_job"],))[0][0]
    assert w.rows("SELECT count(*) FROM job_inputs WHERE job = %s AND source_job = %s", (second, first)) == [(0,)]
    assert w.rows("SELECT DISTINCT object_job FROM xmemberships WHERE job = %s", (second,)) == [(first,)]
    reference = w.rows("SELECT job FROM refimages WHERE rfid = %s", (params["rfid"],))[0][0]
    with w.conn.cursor() as cur:
        cur.execute(queries["ancestors_of_packet_set"][1], params)
        assert {first, second} <= {r[0] for r in cur.fetchall()}
        cur.execute("INSERT INTO job_inputs (job, kind, product, key, source_job)"
                    " VALUES (%s, 'input', 'refimages', '{}', %s)", (first, reference))
        cur.execute(queries["descendants_of_reference"][1], params)
        assert {first, second, params["packet_job"]} <= {r[0] for r in cur.fetchall()}
    w.conn.rollback()
