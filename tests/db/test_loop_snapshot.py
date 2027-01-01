"""The loop's snapshot reads each official L2 row's program and the stem its intake job read.

Contracts: :func:`rapidpipe.foundation.loop.snapshot` gives every official
``l2files`` row of the dataset the ``program_id`` of the official
``exposures`` row of its (dataset, expid), or ``None`` while that exposure
has none; a ``--programs`` selection over a two-program dataset then plans
a reference from the selected program's frames only, and, once the field
has an official reference, differences only the selected program's rows.
Each row carries the file its intake job's scope names (``stem``), ``None``
for an imported row, so ``--passes`` and ``--pointings`` select rows by it
and never by the id's digits (rapid_docs exposure-id). Under ``[reference.generations] rule =
"doubling"`` it carries every generation of each tile, the official, those
it replaced and those the stage refused for coverage, with the passes and
frames each was given; under ``"once"`` none. Run by
database-tests.yml against database/schema.sql.
"""

from __future__ import annotations

import dataclasses
import datetime

from rapidpipe.foundation import loop
from rapidpipe.foundation.generations import Generation
from tests.db.proof.fixture import CURRENT, DATASET, World

SETTINGS = {"reference": {"selection": {"min_frames": 1}},
            "packet": {"gaia_match": False, "ned_match": False, "lvs_match": False, "ss_match": False}}
#: F184, the filters seed's fid 1; SCA 1; tessellation field 7.
FID, SCA, FIELD = 1, 1, 7


def _key(expid: int) -> dict:
    return {"dataset": DATASET, "expid": expid, "sca": SCA, "fid": FID}


def _l2file(expid: int) -> dict:
    """An L2 row of exposure ``expid`` centred in :data:`FIELD`."""
    ra, dec = 10.0, -5.0
    return {**_key(expid), "field": FIELD, "hp6": 0, "hp9": 0,
            "dateobs": datetime.datetime(2026, 10, 1) + datetime.timedelta(days=expid),
            "mjdobs": 61000.0 + expid, "exptime": 60.0, "filename": f"l2-{expid}.fits",
            "checksum": "0" * 32, "status": 1, "crval1": ra, "crval2": dec, "crpix1": 1.0,
            "crpix2": 1.0, "cd11": 1e-5, "cd12": 0.0, "cd21": 0.0, "cd22": 1e-5, "ra": ra,
            "dec": dec, "overlapfields": [FIELD],
            **{f"{c}{n}": v for n in range(5) for c, v in (("ra", ra), ("dec", dec))}}


def _intake(w: World, run: int, expid: int, program: int | None, stem: str | None = None) -> None:
    """Publish exposure ``expid``'s L2 row, and its exposures row of ``program`` unless ``None``: an
    ``intake`` job of ``stem`` when given, else an ``import``."""
    outputs = {"l2files": [_l2file(expid)]}
    expects = [{"product": "l2files", "key": _key(expid), "binding": CURRENT}]
    if program is not None:
        outputs["exposures"] = [{"dataset": DATASET, "expid": expid, "exptime": 60.0, "program_id": program,
                                 "dateobs": datetime.datetime(2026, 10, 1)}]
        expects.append({"product": "exposures", "key": {"dataset": DATASET, "expid": expid},
                        "binding": CURRENT})
    if stem is None:
        w.job(run, "import", {"expid": expid}, outputs, expects=expects)
    else:
        w.job(run, "intake", {"dataset": DATASET, "file": stem, "expid": expid}, outputs, expects=expects)


def test_the_snapshot_reads_program_id_and_a_two_program_dataset_plans_only_the_selected_one(connect, tmp_path):
    w = World(connect(), tmp_path)
    run = w.run("programs", SETTINGS, live=True)
    _intake(w, run, 1, 1049)
    _intake(w, run, 2, 1018)
    _intake(w, run, 3, None)                 # its exposures row not yet official
    snap = loop.snapshot(w.conn, run)
    assert {k[0]: v["program"] for k, v in snap.l2.items()} == {1: 1049, 2: 1018, 3: None}

    sel = loop.Selection.parse("F184", str(SCA), "all", programs="1049")
    subs, _ = loop.plan(snap, [], sel)
    refs = [s for s in subs if s["stage"] == "reference"]
    assert len(refs) == 1 and [i["key"]["expid"] for i in refs[0]["inputs"]] == [1]
    everyone, _ = loop.plan(snap, [], loop.Selection.parse("F184", str(SCA), "all"))
    assert [i["key"]["expid"] for s in everyone if s["stage"] == "reference" for i in s["inputs"]] == [1, 2, 3]

    w.job(run, "import", {"reference": FIELD}, {"refimages": [{
        "dataset": DATASET, "field": FIELD, "fid": FID, "filename": "ref.fits", "checksum": "0" * 32,
        "status": 1, "nframes": 2, "cov5percent": 50.0}]},
        expects=[{"product": "refimages", "key": {"dataset": DATASET, "field": FIELD, "fid": FID},
                  "binding": CURRENT}])
    snap = dataclasses.replace(loop.snapshot(w.conn, run), psfs={(FID, SCA, "science", None): (1, 1)})
    subs, _ = loop.plan(snap, [], sel)
    assert [s["stage"] for s in subs] == ["difference"] and subs[0]["scope"]["expid"] == 1


def test_the_snapshot_reads_each_rows_intake_stem_and_the_selection_reads_the_row_by_it(connect, tmp_path):
    w = World(connect(), tmp_path)
    run = w.run("stems", SETTINGS, live=True)
    pass_1 = "r0034201001001004001_0001_wfi01_f184"
    pass_2 = "r0034201002001004001_0001_wfi01_f184"
    _intake(w, run, 11, -4, stem=pass_1)
    _intake(w, run, 12, -4, stem=pass_2)
    _intake(w, run, 13, -4)                  # imported: its scope names no file
    snap = loop.snapshot(w.conn, run)
    assert {k[0]: v["stem"] for k, v in snap.l2.items()} == {11: pass_1, 12: pass_2, 13: None}

    sel = loop.Selection.parse("F184", str(SCA), "all", "2")
    subs, _ = loop.plan(snap, [], sel)
    (ref,) = [s for s in subs if s["stage"] == "reference"]
    assert [i["key"]["expid"] for i in ref["inputs"]] == [12]
    everyone, _ = loop.plan(snap, [], loop.Selection.parse("F184", str(SCA), "all"))
    (ref,) = [s for s in everyone if s["stage"] == "reference"]
    assert [i["key"]["expid"] for i in ref["inputs"]] == [11, 12, 13]


def test_the_snapshot_carries_every_generation_of_a_tile_under_doubling_and_none_under_once(connect, tmp_path):
    w = World(connect(), tmp_path)
    doubling = {**SETTINGS, "reference": {**SETTINGS["reference"], "generations": {"rule": "doubling"}}}
    run = w.run("generations", doubling, live=True)
    for expid in (1, 2, 3):
        _intake(w, run, expid, 1043)
    key = {"dataset": DATASET, "field": FIELD, "fid": FID}
    row = {**key, "filename": "ref.fits", "checksum": "0" * 32, "status": 1, "nframes": 1, "cov5percent": 50.0}

    def reference(frames: list[int], scope: dict, published: bool = True) -> int:
        return w.job(run, "reference", {"field": FIELD, "fid": FID, "sca": SCA, **scope}, {"refimages": [row]},
                     inputs=[{"product": "l2files", "key": _key(e)} for e in frames],
                     expects=[{"product": "refimages", "key": key, "binding": CURRENT}], published=published)
    passes = [[1043, 5, p] for p in (1, 2, 3, 4)]
    reference([1, 2, 3], {})                                     # made by another rule: no generation
    first = reference([1], {"generation": 1, "passes": passes[:1]})
    second = reference([1, 2], {"generation": 2, "passes": passes[:2]})
    refused = reference([1, 2, 3], {"generation": 4, "passes": passes}, published=False)
    died = reference([1, 2, 3], {"generation": 4, "passes": passes}, published=False)
    with w.conn.cursor() as cur:
        for job, why in ((refused, "CommandExit: measured coverage 0.3000 < 0.4"), (died, "ToolFailed: awaicgen")):
            cur.execute("UPDATE jobs SET state = 'failed', refusal = %s WHERE id = %s", (why, job))
    w.conn.commit()

    ids = [tuple(p) for p in passes]
    snap = loop.snapshot(w.conn, run)
    assert snap.refs == {(FIELD, FID): second}
    assert snap.generations == {(FIELD, FID): [
        Generation(first, 1, frozenset(ids[:1]), frozenset({(1, SCA)})),
        Generation(second, 2, frozenset(ids[:2]), frozenset({(1, SCA), (2, SCA)}), official=True),
        Generation(refused, 4, frozenset(ids), frozenset({(1, SCA), (2, SCA), (3, SCA)}), refused=True)]}
    assert loop.snapshot(w.conn, w.run("once", SETTINGS)).generations == {}
