"""The reference rule ``doubling`` through the database: a generation replaces the last, and a search keeps its own.

Contracts (``rapidpipe.foundation.loop``, ``rapidpipe.foundation.publish``): the reference job the planner
makes for generation 2 closes generation 1's ``refimages`` binding as it opens its own, while a difference
planned against generation 1 still reads its row by its job and is published and bound after the
replacement; the packet job then planned names generation 1, its search's reference, and not the official
one; the snapshot gives each difference's purpose and the reference it was given. An image's history
difference is planned only once its search's packets are official, so the packet job's window holds one
difference of its own image; publishing it replaces the image's ``diffimages`` and ``sources`` bindings,
or opens them where it had none, and no packet job follows. Run by
database-tests.yml against database/schema.sql.
"""

from __future__ import annotations

import datetime

from rapidpipe.foundation import loop
from rapidpipe.foundation.generations import Difference
from rapidpipe.stages import packet
from tests.db.proof.fixture import CURRENT, DATASET, World
from tests.unit.test_loop import CENTRE, covering, sky_row

#: F184, the filters seed's fid 1; SCA 8; three passes three days apart, long ended.
FID, SCA, DAYS = 1, 8, {1: 61000.0, 2: 61003.0, 3: 61006.0}
SETTINGS = {**covering(), "packet": {"gaia_match": False}}
SETTINGS["reference"]["generations"] = {"rule": "doubling"}
SEL = loop.Selection.parse("F184", str(SCA))


def _key(p: int) -> dict:
    return {"dataset": DATASET, "expid": p, "sca": SCA, "fid": FID}


def _sky(p: int) -> dict:
    """Pass ``p``'s one frame, which covers the whole reference: its field, footprint and centre."""
    row = sky_row(*CENTRE, DAYS[p], 0, size=0.3)
    ras, decs = row["corners"]
    return {"field": row["field"], "ra0": row["ra0"], "dec0": row["dec0"], "overlapfields": row["overlapfields"],
            **{f"ra{i}": v for i, v in enumerate(ras, 1)}, **{f"dec{i}": v for i, v in enumerate(decs, 1)}}


def _l2(w: World, run: int, p: int) -> None:
    sky = _sky(p)
    row = {**_key(p), **sky, "rid": 500 + p, "hp6": 0, "hp9": 0, "dateobs": datetime.datetime(2026, 1, p), "mjdobs": DAYS[p],
           "exptime": 60.0, "filename": f"l2-{p}.fits", "checksum": "0" * 32, "status": 1,
           "crval1": sky["ra0"], "crval2": sky["dec0"], "crpix1": 1.0, "crpix2": 1.0, "cd11": 1e-5, "cd12": 0.0,
           "cd21": 0.0, "cd22": 1e-5, "ra": sky["ra0"], "dec": sky["dec0"]}
    w.job(run, "intake", {"dataset": DATASET, "file": f"r0104305{p:03d}001004001_0001_wfi08_f184", "expid": p},
          {"l2files": [row]}, expects=[{"product": "l2files", "key": _key(p), "binding": CURRENT}])


def _publish(w: World, run: int, sub: dict) -> int:
    """Record a planned submission as the loop does and publish what its stage would write."""
    p = sub["scope"].get("expid")
    if sub["stage"] == "packet":
        outputs = {"packets": [{**_key(p), "source_job": _given(sub, "sources"), "trigger_mjd": DAYS[p], "band": "F184",
                                "schema_version": "00.12", "npackets": 0, "filename": f"packets-{p}.avro",
                                "index_filename": f"packets-{p}.parquet"}]}
    elif sub["stage"] == "reference":
        outputs = {"refimages": [{"dataset": DATASET, "field": sub["scope"]["field"], "fid": FID,
                                  "filename": f"ref-{sub['scope']['generation']}.fits", "checksum": "0" * 32,
                                  "status": 1, "nframes": 1, "cov5percent": 50.0}]}
    else:
        sky = {k: v for k, v in _sky(p).items() if k != "overlapfields"}
        outputs = {"diffimages": [{**_key(p), **sky, "rid": 500 + p, "jd": 2460000.5, "infobitssci": 0, "infobitsref": 0,
                                   "status": 1, "filename": f"diff-{p}.fits"}],
                   "sources": [{"sid": 1, **_key(p), "pid": p, "id": 1, "field": sky["field"], "hp6": 0, "hp9": 0,
                                "mjdobs": DAYS[p], "ra": sky["ra0"], "dec": sky["dec0"], "xfit": 1.0, "yfit": 1.0,
                                "xerr": 0.1, "yerr": 0.1, "fluxfit": 100.0, "fluxerr": 1.0, "flags": 0, "qfit": 0.0,
                                "cfit": 0.0, "npixfit": 9, "sharpness": 0.5, "roundness1": 0.0, "roundness2": 0.0,
                                "peak": 10.0}]}
    return w.job(run, sub["stage"], sub["scope"], outputs, inputs=sub["inputs"], expects=sub["expects"])


def _given(sub: dict, product: str) -> int:
    (job,) = [i["source_job"] for i in sub["inputs"] if i["product"] == product]
    return job


def _plan(w: World, run: int) -> tuple[loop.Snapshot, dict]:
    """The snapshot, and the pass's submissions: by stage, the differences by purpose, each a list by pass."""
    snap = loop.snapshot(w.conn, run)
    found: dict = {}
    for s in loop.plan(snap, [], SEL)[0]:
        found.setdefault(s["scope"].get("purpose", s["stage"]), {})[s["scope"].get("expid")] = s
    return snap, found


def _window(w: World, sub: dict) -> list[int]:
    """The differences of the trigger's own image a planned packet job's window holds."""
    own, sky = _given(sub, "sources"), _sky(sub["scope"]["expid"])
    return [job for job, expid in w.rows(
        f"SELECT job, expid FROM ({packet.WINDOW_SQL}) d", {
            "dataset": DATASET, "ra0": sky["ra0"], "dec0": sky["dec0"], "reach": 1.0, "own": own,
            "lo": 60000.0, "hi": 62000.0}) if expid == sub["scope"]["expid"]]


def _started(connect, tmp_path) -> tuple[World, int]:
    """A live run under the rule with its PSF and its three passes' frames taken in."""
    w = World(connect(), tmp_path)
    run = w.run("doubling", SETTINGS, live=True)
    w.job(run, "import", {}, {"psfs": [{"psfid": 1, "dataset": DATASET, "fid": FID, "sca": SCA, "kind": "science",
                                        "filename": "psf.fits", "checksum": "0" * 32}]},
          expects=[{"product": "psfs", "binding": CURRENT,
                    "key": {"dataset": DATASET, "fid": FID, "sca": SCA, "kind": "science"}}])
    for p in DAYS:
        _l2(w, run, p)
    return w, run


def test_generation_two_replaces_ones_binding_and_a_search_and_its_packet_keep_generation_one(connect, tmp_path):
    w, run = _started(connect, tmp_path)
    _, subs = _plan(w, run)
    assert list(subs) == ["reference"]
    one = _publish(w, run, subs["reference"][None])

    _, subs = _plan(w, run)
    assert sorted(subs) == ["reference", "search"]
    search = subs["search"][2]
    two = _publish(w, run, subs["reference"][None])                # generation 2 is official before the search publishes
    assert w.rows("SELECT job, closed_at IS NULL FROM official WHERE product = 'refimages' ORDER BY id") == [
        (one, False), (two, True)]
    (given,) = [i for i in search["inputs"] if i["product"] == "refimages"]
    assert w.rows("SELECT filename FROM refimages WHERE job = %s AND dataset = %s AND field = %s AND fid = %s",
                  (given["source_job"], given["key"]["dataset"], given["key"]["field"], given["key"]["fid"])
                  ) == [("ref-1.fits",)]
    made = _publish(w, run, search)
    assert w.rows("SELECT job FROM diffimages_official") == [(made,)]

    snap, subs = _plan(w, run)
    assert snap.differences == {made: Difference((2, SCA, FID), "search", 1, one)}
    assert list(snap.refs.values()) == [two]
    assert _given(subs["packet"][2], "refimages") == one
    assert subs["search"][3]["scope"] == {"expid": 3, "sca": SCA, "fid": FID, "purpose": "search", "generation": 2}
    assert "reference" not in subs


def test_history_waits_for_the_searchs_packets_replaces_its_bindings_and_makes_none(connect, tmp_path):
    w, run = _started(connect, tmp_path)
    _publish(w, run, _plan(w, run)[1]["reference"][None])
    _, subs = _plan(w, run)
    search = _publish(w, run, subs["search"][2])
    two = _publish(w, run, subs["reference"][None])

    _, subs = _plan(w, run)
    assert {kind: sorted(of) for kind, of in subs.items()} == {"search": [3], "packet": [2], "history": [1]}
    assert _window(w, subs["packet"][2]) == [search]
    never = _publish(w, run, subs["history"][1])              # pass 1 was not searched: its first difference
    packets = _publish(w, run, subs["packet"][2])

    _, subs = _plan(w, run)
    assert {kind: sorted(of) for kind, of in subs.items()} == {"search": [3], "history": [2]}
    assert subs["history"][2]["scope"] == {"expid": 2, "sca": SCA, "fid": FID, "purpose": "history", "generation": 2}
    assert _given(subs["history"][2], "refimages") == two
    history = _publish(w, run, subs["history"][2])
    for table in ("diffimages_official", "sources_official"):
        assert w.rows(f"SELECT expid, job FROM {table} ORDER BY expid") == [(1, never), (2, history)]
    assert w.rows("SELECT expid, job, source_job FROM packets_official") == [(2, packets, search)]

    snap, subs = _plan(w, run)
    assert list(subs) == ["search"]
    assert snap.against == {(1, SCA, FID): two, (2, SCA, FID): two}
