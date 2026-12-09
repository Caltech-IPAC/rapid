"""The reprocess verb's pure parts: the file's official row and the run's jobs pending on it.

Contracts: :func:`rapidpipe.foundation.reprocess.target` finds the official
L2 row read from a stem and names the loop for a stem with none;
:func:`~rapidpipe.foundation.reprocess.pending_on` counts the run's
``launched`` and ``running`` intakes of the file and differences and packets
of its key, and nothing ended or of another key; the jobs it builds expect
the bindings given and name the given predecessors (rapid_docs
decision-reprocess-verb). :func:`~rapidpipe.foundation.reprocess.selected`
admits the official rows the loop's selection admits and no imported row;
many files go stage by stage, every intake before any difference and every
difference before any packet, each stage in chunks of at most the run's
``[batch]`` ceilings, each chunk waited for, and a file whose job fails goes
no further while the others go on.
"""

from __future__ import annotations

import contextlib

import pytest

from rapidpipe.foundation import NotFound, loop, reprocess

STEM = "r0034201001001004001_0001_wfi03_f184"
KEY = (5, 3, 1)


def snapshot(jobs=(), catalogs=None, difference=None, batch=None) -> loop.Snapshot:
    row = {"field": 7, "overlapfields": [7], "mjdobs": 61005.0, "job": 11, "stem": STEM, "program": -4}
    other = {**row, "job": 12, "stem": STEM.replace("wfi03", "wfi04")}
    imported = {**row, "job": 13, "stem": None}
    return loop.Snapshot(
        dataset="D", survey="S", settings={"packet": {"gaia_match": True}, "difference": difference or {},
                                           "batch": batch or {}},
        fids={"F184": 1}, published_stems={STEM}, jobs=list(jobs),
        psfs={(1, sca, "science", None): (2, 20) for sca in (3, 4)} | {(1, 3, "reference", "set-a"): (4, 21)},
        exposures={5}, l2={KEY: row, (5, 4, 1): other, (6, 3, 1): imported}, refs={(7, 1): 30}, diffs={KEY: 40},
        sources={KEY: 40},
        packets={KEY: 50}, catalogs=catalogs if catalogs is not None else {"gaia": {"key": {"name": "gaia"}, "job": 3}})


def test_target_is_the_row_read_from_the_stem_and_a_stem_without_one_names_the_loop():
    key, row = reprocess.target(snapshot(), STEM)
    assert key == KEY and row["job"] == 11
    with pytest.raises(NotFound, match="rapidpipe loop --stems"):
        reprocess.target(snapshot(), STEM.replace("wfi03", "wfi09"))


def test_pending_on_counts_only_the_runs_unended_jobs_on_the_file_or_its_key():
    jobs = [{"id": 1, "stage": "intake", "state": "running", "scope": {"file": STEM}},
            {"id": 2, "stage": "intake", "state": "published", "scope": {"file": STEM}},
            {"id": 3, "stage": "difference", "state": "launched", "scope": {"expid": 5, "sca": 3, "fid": 1}},
            {"id": 4, "stage": "packet", "state": "running", "scope": {"expid": 5, "sca": 4, "fid": 1}},
            {"id": 5, "stage": "reference", "state": "running", "scope": {"field": 7, "fid": 1, "sca": 3}},
            {"id": 6, "stage": "packet", "state": "failed", "scope": {"expid": 5, "sca": 3, "fid": 1}}]
    assert reprocess.pending_on(snapshot(jobs), STEM, KEY) == [1, 3]


def test_the_jobs_expect_the_given_bindings_and_name_the_given_predecessors():
    snap = snapshot()
    bindings = {"l2files": 101, "diffimages": 102, "sources": 103, "packets": 104}
    intake = reprocess.intake_item(snap, KEY, STEM, bindings)
    assert intake["scope"] == {"dataset": "D", "file": STEM, "expid": 5}
    assert [e["product"] for e in intake["expects"]] == ["l2files"] and intake["expects"][0]["binding"] == 101
    assert [i["product"] for i in intake["inputs"]] == ["psfs", "catalogs"]
    diff = reprocess.difference_item(snap, KEY, 77, 7, bindings)
    assert {e["product"]: e["binding"] for e in diff["expects"]} == {"diffimages": 102, "sources": 103}
    assert {i["product"]: i["source_job"] for i in diff["inputs"]} == {"l2files": 77, "psfs": 2, "refimages": 30}
    packet = reprocess.packet_item(snap, KEY, 7, 88, {})
    assert packet["expects"] == [{"product": "packets", "key": {"dataset": "D", "expid": 5, "sca": 3, "fid": 1},
                                  "binding": None}]
    assert {i["product"]: i["source_job"] for i in packet["inputs"]} == {
        "refimages": 30, "catalogs": 3, "psfs": 2, "sources": 88}
    with pytest.raises(NotFound, match="no official refimages row for field 8"):
        reprocess.difference_item(snap, KEY, 77, 8, bindings)
    with pytest.raises(NotFound, match="gaia"):
        reprocess.packet_item(snapshot(catalogs={}), KEY, 7, 88, {})


@pytest.mark.parametrize("difference, named", [
    ({"reference_psf": "precomputed", "reference_psf_set": "set-a"}, True),
    ({"reference_psf": "measured", "reference_psf_set": "set-a"}, True),
    ({"reference_psf": "measured", "reference_psf_set": ""}, False),
    ({"reference_psf": "science", "reference_psf_set": "set-a"}, False)])
def test_the_difference_names_the_runs_reference_set_row_as_the_loops_does(difference, named):
    diff = reprocess.difference_item(snapshot(difference=difference), KEY, 77, 7, {})
    sets = [i["key"]["psf_set"] for i in diff["inputs"] if i["key"].get("kind") == "reference"]
    assert sets == (["set-a"] if named else [])
    with pytest.raises(NotFound, match="of set 'set-b'"):
        reprocess.difference_item(snapshot(difference={"reference_psf": "precomputed",
                                                       "reference_psf_set": "set-b"}), KEY, 77, 7, {})


def test_selected_admits_the_rows_the_loops_selection_admits_and_no_imported_row():
    snap = snapshot()
    every = loop.Selection.parse(mjd="61000-61010")
    assert [(stem, key) for stem, key, _ in reprocess.selected(snap, every)] == [
        (STEM, KEY), (STEM.replace("wfi03", "wfi04"), (5, 4, 1))]
    assert [key for _, key, _ in reprocess.selected(snap, loop.Selection.parse(scas="4"))] == [(5, 4, 1)]
    assert reprocess.selected(snap, loop.Selection.parse(mjd="61006-61010")) == []


def test_a_chunk_is_the_submission_ceiling_and_a_differences_also_the_in_flight_one():
    assert reprocess.chunk_size({}, "intake") is None
    assert reprocess.chunk_size({}, "difference") == loop.DIFFERENCES_IN_FLIGHT
    both = {"batch": {"max_submissions_per_pass": 3, "max_differences_in_flight": 2}}
    assert (reprocess.chunk_size(both, "intake"), reprocess.chunk_size(both, "difference")) == (3, 2)
    with pytest.raises(ValueError, match="under 1"):
        reprocess.chunk_size({"batch": {"max_differences_in_flight": 0}}, "difference")


def test_files_go_stage_by_stage_in_chunks_and_a_failed_file_stops_alone(monkeypatch):
    """Two files under a difference ceiling of 1: both intakes together, then one difference per
    chunk, then the packet of the file whose difference published; the other's failed."""
    snap = snapshot(batch={"max_differences_in_flight": 1})
    other = STEM.replace("wfi03", "wfi04")
    files = [(STEM, KEY, snap.l2[KEY]), (other, (5, 4, 1), snap.l2[5, 4, 1])]
    submitted, waited = [], []

    def submit(item):
        submitted.append(item)
        return 100 + len(submitted)

    def ended(conn_factory, jobs):
        def state(job):
            item = submitted[job - 101]
            return "failed" if item["stage"] == "difference" and item["scope"]["sca"] == 4 else "published"
        return {j: {"job": j, "state": state(j), "refusal": None, "group": 1} for j in jobs}

    monkeypatch.setattr(reprocess, "open_bindings", lambda conn, dataset, keys: {k: {} for k in keys})
    monkeypatch.setattr(reprocess, "_ended", ended)
    monkeypatch.setattr(reprocess, "_l2_fields", lambda conn_factory, jobs: {j: 7 for j in jobs})
    out = reprocess._waves(contextlib.nullcontext, snap, True, files, submit, waited.append, False)

    assert [(i["stage"], i["scope"].get("sca")) for i in submitted] == [
        ("intake", None), ("intake", None), ("difference", 3), ("difference", 4), ("packet", 3)]
    assert waited == [[101, 102], [103], [104], [105]]
    assert out[STEM]["complete"] and [j["job"] for j in out[STEM]["jobs"]] == [101, 103, 105]
    assert out[other]["stopped_at"] == "difference" and not out[other]["complete"]
    l2_input = next(i for i in submitted[2]["inputs"] if i["product"] == "l2files")
    sources_input = next(i for i in submitted[4]["inputs"] if i["product"] == "sources")
    assert (l2_input["source_job"], sources_input["source_job"]) == (101, 103)
