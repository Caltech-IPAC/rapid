"""``rapidpipe reprocess``: one L2 file processed again within its dataset (rapid_docs decision-reprocess-verb).

Contracts: :func:`rapidpipe.foundation.reprocess.reprocess` records an
intake, a difference and a packet job in turn, each expecting the binding
open on its key when it is recorded, so under the live run each replaces its
predecessor's binding and the exposure's binding stays; each later job names
its predecessor in the chain by job; ``skip_intake`` starts at the difference,
which reads the official L2 row; under a run that is not live every job is
published unbound and the official bindings stay; a failed job stops the
chain with nothing after it recorded; a file with no official row is
``NotFound``, a job of the run pending on the key is ``Refused``, and a dry
run records nothing. :func:`~rapidpipe.foundation.reprocess.reprocess_selection`
reprocesses every file its selection admits, each key's bindings moving once
to the file's new jobs. The stages stand in through ``execute``, which writes
each stage's minimal rows and publishes them. Run by database-tests.yml against
database/schema.sql.
"""

from __future__ import annotations

import contextlib
import datetime
import json

import pytest

from rapidpipe.foundation import NotFound, Refused, create_job, loop, publish, reprocess
from tests.db.foundation_helpers import write_attempt
from tests.db.proof.fixture import CURRENT, DATASET, World

#: Every packet catalog switch off, so the packet job names the reference, the PSF and the source set.
SETTINGS = {"reference": {"selection": {"min_frames": 1}},
            "packet": {"gaia_match": False, "ned_match": False, "lvs_match": False, "ss_match": False}}
#: F184 (fid 1), SCA 3, field 7, exposure 5.
FID, SCA, FIELD, EXPID = 1, 3, 7, 5
STEM = "r0034201001001004001_0001_wfi03_f184"
KEY = {"dataset": DATASET, "expid": EXPID, "sca": SCA, "fid": FID}
REF_KEY = {"dataset": DATASET, "field": FIELD, "fid": FID}
PSF_KEY = {"dataset": DATASET, "fid": FID, "sca": SCA, "kind": "science"}


def key_of(sca: int) -> dict:
    """The L2 key of the file of ``sca`` in exposure 5."""
    return {**KEY, "sca": sca}


def stem_of(sca: int) -> str:
    return STEM.replace("wfi03", f"wfi{sca:02d}")


def l2file(key: dict = KEY) -> dict:
    ra, dec = 10.0, -5.0
    return {**key, "field": FIELD, "hp6": 0, "hp9": 0, "dateobs": datetime.datetime(2026, 10, 5),
            "mjdobs": 61005.0, "exptime": 60.0, "filename": "l2.fits", "checksum": "0" * 32, "status": 1,
            "crval1": ra, "crval2": dec, "crpix1": 1.0, "crpix2": 1.0, "cd11": 1e-5, "cd12": 0.0,
            "cd21": 0.0, "cd22": 1e-5, "ra": ra, "dec": dec, "overlapfields": [FIELD],
            **{f"{c}{n}": v for n in range(5) for c, v in (("ra", ra), ("dec", dec))}}


def diffimage(key: dict = KEY) -> dict:
    return {**key, "field": FIELD, "jd": 2461005.5, "infobitssci": 0, "infobitsref": 0, "status": 1,
            "filename": "diff.fits", **{f"{c}{n}": v for n in range(5) for c, v in (("ra", 10.0), ("dec", -5.0))}}


def stage_outputs(stage: str, key: dict = KEY) -> tuple[dict, list[str]]:
    """The tables a stand-in job of ``stage`` publishes on ``key``, and those it declares empty_ok."""
    if stage == "intake":
        return {"l2files": [l2file(key)]}, []
    if stage == "difference":
        return {"diffimages": [diffimage(key)]}, ["sources"]
    return {}, ["packets"]


def publish_stage(w: World, job: int, stage: str, key: dict = KEY) -> None:
    tables, empty = stage_outputs(stage, key)
    root = w.root / f"job-{job}" / "attempt-1"
    write_attempt(root, tables)
    manifest = json.loads((root / "manifest.json").read_text())
    (root / "manifest.json").write_text(json.dumps({**manifest, "empty_ok": empty}))
    publish(w.conn, job, 1, w.prefix(job, 1))


def world(connect, tmp_path, others: tuple[int, ...] = ()) -> tuple[World, int, dict]:
    """A live run whose dataset holds the file's intake, PSF, reference, difference and packet set, all bound,
    and the same for the file of each SCA of ``others`` in the same exposure and field.

    Returns the world, the run and the first file's jobs by stage (and ``exposure``, the intake's).
    """
    w = World(connect(), tmp_path)
    run = w.run("first", SETTINGS, live=True)
    jobs = {"psf": w.job(run, "psf", {"dataset": DATASET, "file": STEM}, {"psfs": [{
        **PSF_KEY, "filename": "psf.fits", "checksum": "0" * 32, "status": 1}]},
        expects=[{"product": "psfs", "key": PSF_KEY, "binding": CURRENT}])}
    jobs["intake"] = w.job(run, "intake", {"dataset": DATASET, "file": STEM, "expid": EXPID}, {
        "l2files": [l2file()],
        "exposures": [{"dataset": DATASET, "expid": EXPID, "exptime": 60.0, "program_id": -4,
                       "dateobs": datetime.datetime(2026, 10, 5)}]},
        expects=[{"product": "l2files", "key": KEY, "binding": CURRENT},
                 {"product": "exposures", "key": {"dataset": DATASET, "expid": EXPID}, "binding": CURRENT}])
    jobs["reference"] = w.job(run, "reference", {"field": FIELD, "fid": FID, "sca": SCA}, {"refimages": [{
        **REF_KEY, "filename": "ref.fits", "checksum": "0" * 32, "status": 1}]},
        expects=[{"product": "refimages", "key": REF_KEY, "binding": CURRENT}])
    for stage in ("difference", "packet"):
        products = reprocess.PRODUCTS[stage]
        job = create_job(w.conn, run, stage, {"expid": EXPID, "sca": SCA, "fid": FID}, (),
                         [{"product": p, "key": KEY, "binding": None} for p in products])
        publish_stage(w, job, stage)
        jobs[stage] = job
    for sca in others:
        key, psf_key = key_of(sca), {**PSF_KEY, "sca": sca}
        w.job(run, "psf", {"dataset": DATASET, "file": stem_of(sca)}, {"psfs": [{
            **psf_key, "filename": "psf.fits", "checksum": "0" * 32, "status": 1}]},
            expects=[{"product": "psfs", "key": psf_key, "binding": CURRENT}])
        w.job(run, "intake", {"dataset": DATASET, "file": stem_of(sca), "expid": EXPID}, {"l2files": [l2file(key)]},
              expects=[{"product": "l2files", "key": key, "binding": CURRENT}])
        for stage in ("difference", "packet"):
            job = create_job(w.conn, run, stage, {"expid": EXPID, "sca": sca, "fid": FID}, (),
                             [{"product": p, "key": key, "binding": None} for p in reprocess.PRODUCTS[stage]])
            publish_stage(w, job, stage, key)
    return w, run, jobs


def executor(w: World, run: int, fail: str | None = None):
    """``execute`` standing in for the stages: record the item's job and publish its stage's rows,
    or mark it failed when its stage is ``fail``; the items are kept on ``execute.items``."""
    def execute(item: dict) -> int:
        execute.items.append(item)
        job = create_job(w.conn, run, item["stage"], item["scope"], item["inputs"], item["expects"])
        if item["stage"] == fail:
            w.rows("UPDATE jobs SET state = 'failed', refusal = 'stand-in failure' WHERE id = %s RETURNING id",
                   (job,))
        else:
            publish_stage(w, job, item["stage"], item["expects"][0]["key"])
        return job
    execute.items = []
    return execute


def factory(connect):
    return lambda: contextlib.closing(connect())


def bound(w: World, product: str, key: dict = KEY) -> int | None:
    """The job holding the open binding on (product, key)."""
    return w._one("SELECT job FROM official WHERE closed_at IS NULL AND product = %s AND key = %s::jsonb",
                  (product, json.dumps(key)))


def test_under_the_live_run_each_job_replaces_its_predecessors_binding_and_the_exposure_stays(connect, tmp_path):
    w, run, first = world(connect, tmp_path)
    old = {p: w.binding(p, KEY) for p in ("l2files", "diffimages", "sources", "packets")}
    execute = executor(w, run)
    result = reprocess.reprocess(factory(connect), run, STEM, execute)

    assert result["complete"] and result["live"] and result["stopped_at"] is None
    intake, difference, packet = (j["job"] for j in result["jobs"])
    assert [j["stage"] for j in result["jobs"]] == ["intake", "difference", "packet"]
    assert all(j["state"] == "published" and j["group"] is not None and not j["refusal"] for j in result["jobs"])
    assert (bound(w, "l2files"), bound(w, "diffimages"), bound(w, "sources"), bound(w, "packets")) == (
        intake, difference, difference, packet)
    assert bound(w, "exposures", {"dataset": DATASET, "expid": EXPID}) == first["intake"]
    items = {i["stage"]: i for i in execute.items}
    assert items["intake"]["scope"] == {"dataset": DATASET, "file": STEM, "expid": EXPID}
    assert items["intake"]["expects"] == [{"product": "l2files", "key": KEY, "binding": old["l2files"]}]
    assert {e["product"]: e["binding"] for e in items["difference"]["expects"]} == {
        "diffimages": old["diffimages"], "sources": old["sources"]}
    assert {i["product"]: i["source_job"] for i in items["difference"]["inputs"]} == {
        "l2files": intake, "psfs": first["psf"], "refimages": first["reference"]}
    assert items["packet"]["expects"] == [{"product": "packets", "key": KEY, "binding": old["packets"]}]
    assert {i["product"]: i["source_job"] for i in items["packet"]["inputs"]} == {
        "refimages": first["reference"], "psfs": first["psf"], "sources": difference}


def test_skip_intake_differences_the_official_l2_row_and_leaves_its_binding(connect, tmp_path):
    w, run, first = world(connect, tmp_path)
    execute = executor(w, run)
    result = reprocess.reprocess(factory(connect), run, STEM, execute, skip_intake=True)

    assert result["complete"] and [j["stage"] for j in result["jobs"]] == ["difference", "packet"]
    difference, packet = (j["job"] for j in result["jobs"])
    assert bound(w, "l2files") == first["intake"]
    assert (bound(w, "diffimages"), bound(w, "packets")) == (difference, packet)
    l2_input = next(i for i in execute.items[0]["inputs"] if i["product"] == "l2files")
    assert l2_input["source_job"] == first["intake"]


def test_under_a_run_that_is_not_live_every_job_is_an_unbound_candidate(connect, tmp_path):
    w, live, first = world(connect, tmp_path)
    candidate = w.run("candidate", SETTINGS)
    execute = executor(w, candidate)
    result = reprocess.reprocess(factory(connect), candidate, STEM, execute)

    assert result["complete"] and not result["live"]
    assert all(j["state"] == "published" and j["group"] is None and j["refusal"] for j in result["jobs"])
    assert (bound(w, "l2files"), bound(w, "diffimages"), bound(w, "packets")) == (
        first["intake"], first["difference"], first["packet"])
    intake, difference, _ = (j["job"] for j in result["jobs"])
    items = {i["stage"]: i for i in execute.items}
    assert next(i for i in items["difference"]["inputs"] if i["product"] == "l2files")["source_job"] == intake
    assert next(i for i in items["packet"]["inputs"] if i["product"] == "sources")["source_job"] == difference


def test_a_failed_job_stops_the_chain_and_records_nothing_after_it(connect, tmp_path):
    w, run, first = world(connect, tmp_path)
    result = reprocess.reprocess(factory(connect), run, STEM, executor(w, run, fail="difference"))

    assert not result["complete"] and not result["incomplete"] and result["stopped_at"] == "difference"
    assert [(j["stage"], j["state"]) for j in result["jobs"]] == [("intake", "published"), ("difference", "failed")]
    assert w.rows("SELECT count(*) FROM jobs WHERE run = %s AND stage = 'packet'", (run,)) == [(1,)]  # the first's
    assert bound(w, "diffimages") == first["difference"]


def test_a_file_without_an_official_row_a_pending_job_and_a_dry_run(connect, tmp_path):
    w, run, first = world(connect, tmp_path)
    with pytest.raises(NotFound, match="a file not yet taken in is the loop's"):
        reprocess.reprocess(factory(connect), run, STEM.replace("wfi03", "wfi04"), executor(w, run))

    plan = reprocess.reprocess(factory(connect), run, STEM, None, dry_run=True)
    assert [s["stage"] for s in plan["submissions"]] == ["intake", "difference", "packet"]
    assert plan["submissions"][0]["expects"][0]["binding"] == w.binding("l2files", KEY)
    assert next(i for i in plan["submissions"][1]["inputs"] if i["product"] == "l2files")["source_job"] is None
    assert w.rows("SELECT count(*) FROM jobs WHERE run = %s", (run,)) == [(5,)]

    pending = create_job(w.conn, run, "difference", {"expid": EXPID, "sca": SCA, "fid": FID})
    with pytest.raises(Refused, match=f"job {pending} of run {run} is still pending on {STEM}"):
        reprocess.reprocess(factory(connect), run, STEM, executor(w, run))


def test_a_selection_reprocesses_every_file_it_admits_and_each_keys_bindings_move_once(connect, tmp_path):
    w, run, _ = world(connect, tmp_path, others=(4,))
    products = ("l2files", "diffimages", "sources", "packets")
    old = {(sca, p): w.binding(p, key_of(sca)) for sca in (SCA, 4) for p in products}
    execute = executor(w, run)
    result = reprocess.reprocess_selection(factory(connect), run, loop.Selection.parse(filters="F184"),
                                           execute, None)

    assert result["complete"] and result["count"] == 2 and result["not_started"] == []
    assert [i["stage"] for i in execute.items] == ["intake", "intake", "difference", "difference",
                                                   "packet", "packet"]
    assert sorted(f["stem"] for f in result["files"]) == [stem_of(SCA), stem_of(4)]
    for f in result["files"]:
        assert f["outcome"] == "complete"
        jobs = {j["stage"]: j["job"] for j in f["jobs"]}
        assert [bound(w, p, f["key"]) for p in products] == [
            jobs["intake"], jobs["difference"], jobs["difference"], jobs["packet"]]
        for p in products:
            history = w.rows("SELECT id, closed_at IS NULL FROM official WHERE product = %s AND key = %s::jsonb"
                             " ORDER BY id", (p, json.dumps(f["key"])))
            assert history[0] == (old[f["key"]["sca"], p], False) and [s for _, s in history] == [False, True]


def test_a_selection_that_admits_nothing_is_not_found_and_a_pending_file_is_not_started(connect, tmp_path):
    w, run, _ = world(connect, tmp_path, others=(4,))
    with pytest.raises(NotFound, match="admits no official l2files row"):
        reprocess.reprocess_selection(factory(connect), run, loop.Selection.parse(scas="9"), None, None,
                                      dry_run=True)
    pending = create_job(w.conn, run, "difference", {"expid": EXPID, "sca": 4, "fid": FID})
    plan = reprocess.reprocess_selection(factory(connect), run, loop.Selection.parse(filters="F184"), None, None,
                                         dry_run=True)
    assert plan["files"] == [{"stem": STEM, "key": KEY}] and plan["count"] == 1
    assert [(n["stem"], str(pending) in n["reason"]) for n in plan["not_started"]] == [(stem_of(4), True)]
