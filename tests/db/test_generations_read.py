"""A run under ``[reference.generations] rule = "doubling"``, read back by the account and by the injected score.

Contracts (:mod:`rapidpipe.vpo.run_rows`, :mod:`rapidpipe.science.injection.score`,
:mod:`rapidpipe.foundation.account`): an image's difference, reference, detections and alerts are its search's after a
history difference has taken its bindings; an image never searched is ``not_searched`` on every source, though it has a
history difference; an image whose search failed is a loss, its expected change against the reference the search was
given; a finished, clean run's account has nothing unaccounted and exits 0.

The tile, its three passes and the planner are :mod:`tests.db.test_loop_generations`'s; here each job also publishes
what the score reads.
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from rapidpipe.foundation import account, create_job
from rapidpipe.science.injection import score
from rapidpipe.vpo import run_rows
from tests.db.foundation_helpers import source_rows, xsource_rows
from tests.db.proof.fixture import DATASET, World
from tests.db.test_loop_generations import DAYS, FID, SCA, SETTINGS, _given, _key, _plan, _sky, _started
from tests.unit.test_loop import CENTRE

ZERO = 31.4                                   # an image's zero point, so that DN/s are nJy
#: The one source's AB at each pass.
MAGS = {1: 24.0, 2: 22.0, 3: 21.0}
NJY = {p: 10 ** (0.4 * (ZERO - m)) for p, m in MAGS.items()}
NAMES = {p: f"r0104305{p:03d}001004001_0001" for p in DAYS}


def _run(connect, tmp_path) -> tuple[World, int]:
    w, run = _started(connect, tmp_path)
    settings = {**SETTINGS, "intake": {"limmag_nsigma": 5.0}, "difference": {"paths": {"work_subdirectory": "diff"}},
                "kafka": {"send": False}}
    w.rows("UPDATE runs SET settings = %s WHERE id = %s RETURNING id", (json.dumps(settings), run))
    w.rows("UPDATE l2files SET zptmag = %s, limmag = 26 RETURNING rid", (ZERO,))
    for p, name in NAMES.items():
        w.rows("INSERT INTO exposure_ids (expid, dataset, name) OVERRIDING SYSTEM VALUE VALUES (%s, %s, %s) RETURNING expid",
               (p, DATASET, name))
    return w, run


def _publish(w: World, run: int, sub: dict, alerted: bool = True) -> int:
    """The planned job's work: a difference finds the source, at half a magnitude fainter in a history, and its packet
    set alerts of it."""
    p, scope, given = sub["scope"].get("expid"), sub["scope"], {k: sub[k] for k in ("inputs", "expects")}
    if sub["stage"] == "reference":
        rfid = 700 + scope["generation"]
        return w.job(run, "reference", scope, {
            "refimages": [{"rfid": rfid, "dataset": DATASET, "field": scope["field"], "fid": FID, "filename": "r.fits",
                           "checksum": "0" * 32, "status": 1, "nframes": 1, "cov5percent": 50.0}],
            "refimimages": [{"rfid": rfid, "rid": 500 + i["key"]["expid"]} for i in sub["inputs"]
                            if i["product"] == "l2files"]}, **given)
    if sub["stage"] == "packet":
        source = _given(sub, "sources")
        index = [{"source_job": source, "sid": 1, "object_job": source, "aid": 1, "expid": p, "sca": SCA,
                  "trigger_mjd": DAYS[p], "filename": "p.avro", "byte_offset": 0, "byte_length": 1}]
        return w.job(run, "packet", scope, lambda url: {
            "packets": [{**_key(p), "source_job": source, "trigger_mjd": DAYS[p], "band": "F184",
                         "schema_version": "00.13", "npackets": 1, "filename": "p.avro",
                         "index_filename": f"{url}/packets.parquet"}], "packet_index": index}, **given)
    sky = {k: v for k, v in _sky(p).items() if k != "overlapfields"}
    here = {**_key(p), "pid": 10 * p + (scope["purpose"] == "history"), "field": sky["field"], "mjdobs": DAYS[p]}
    flux = NJY[p] * (1.0 if scope["purpose"] == "search" else 0.63)
    return w.job(run, "difference", scope, {
        "diffimages": [{**{k: v for k, v in here.items() if k != "mjdobs"}, **sky, "rid": 500 + p,
                        "rfid": 700 + scope["generation"], "infobitssci": 0, "infobitsref": 0, "status": 1,
                        "filename": "d.fits"}],
        "sources": [{**source_rows(0.0, SCA, n=1)[0], **here}],
        "xsources": [{**xsource_rows(0.0, SCA, n=1)[0], **here, "ra": CENTRE[0], "dec": CENTRE[1], "fluxfit": flux,
                      "rb": 0.9}]}, **given)


def _fail(w: World, run: int, sub: dict) -> int:
    job = create_job(w.conn, run, sub["stage"], sub["scope"], sub["inputs"], sub["expects"])
    w.rows("UPDATE jobs SET state = 'failed', exit_code = 70, refusal = 'ToolFailed: a test' WHERE id = %s RETURNING id", (job,))
    return job


def _drain(w: World, run: int, fails: tuple = ()) -> dict:
    """Every pass until one plans nothing; the jobs by ``(kind, pass)``. ``fails``: the kinds and passes that fail."""
    made: dict = {}
    while found := _plan(w, run)[1]:
        for kind, of in found.items():
            for p, sub in of.items():
                p = p if kind != "reference" else sub["scope"]["generation"]
                made[kind, p] = (_fail if (kind, p) in fails else _publish)(w, run, sub)
        assert len(made) < 20
    return made


def _scored(w: World, run: int) -> tuple[dict, pd.DataFrame]:
    read = run_rows.load(w.conn, run)
    truth = pd.DataFrame([{"src_id": 1, "ra": CENTRE[0], "dec": CENTRE[1], "x": 9.0, "y": 9.0, "mag_ab": MAGS[p],
                           "exposure": NAMES[p], "sca": SCA, "mjd": DAYS[p]} for p in DAYS])
    rows, _ = score.score(truth, read)
    return read, rows.set_index("expid")


def test_an_image_is_read_by_its_search_after_its_history_difference_has_its_bindings(connect, tmp_path):
    w, run = _run(connect, tmp_path)
    made = _drain(w, run)
    assert w.rows("SELECT expid, job FROM diffimages_official ORDER BY expid") == [
        (1, made["history", 1]), (2, made["history", 2]), (3, made["search", 3])]
    read, rows = _scored(w, run)
    images = read["images"].set_index("expid")
    assert images["job"].dropna().to_dict() == {2: made["search", 2], 3: made["search", 3]}
    assert images["rfid"].dropna().to_dict() == {2: 701, 3: 702} and images["not_searched"].to_dict() == {1: True, 2: False, 3: False}
    assert set(read["sources"]["job"]) == {made["search", 2], made["search", 3]} == set(read["files"])
    assert rows["outcome"].to_dict() == {1: "not_searched", 2: "alerted", 3: "alerted"}
    assert rows.loc[2, "change_njy"] == pytest.approx(NJY[2] - NJY[1])                      # against generation 1
    assert rows.loc[3, "change_njy"] == pytest.approx(NJY[3] - (NJY[1] + NJY[2]) / 2)
    assert rows.loc[2, "measured_njy"] == pytest.approx(NJY[2], rel=1e-5) and np.isnan(rows.loc[1, "change_njy"])


def test_an_image_whose_search_failed_is_a_loss_against_the_reference_it_was_given(connect, tmp_path):
    w, run = _run(connect, tmp_path)
    made = _drain(w, run, fails=(("search", 2),))
    assert ("history", 2) not in made
    read, rows = _scored(w, run)
    assert rows["outcome"].to_dict() == {1: "not_searched", 2: "no_difference", 3: "alerted"}
    assert read["images"].set_index("expid").loc[2, "rfid"] == 701                          # not the newest, 702
    assert rows.loc[2, "change_njy"] == pytest.approx(NJY[2] - NJY[1])
    got = account.account(w.conn, run)
    inputs = {k: v for k, v in got["completeness"]["inputs"].items() if v}
    assert inputs == {"difference_published": 1, "difference_failed": 1, "not_searched": 1}
    assert got["attention"] == ["1 difference jobs failed and 0 were refused their binding"] and account.exit_status(got) == 1


def test_an_image_whose_packet_job_failed_keeps_its_search_and_is_unknown(connect, tmp_path):
    w, run = _run(connect, tmp_path)
    made = _drain(w, run, fails=(("packet", 2),))
    read, rows = _scored(w, run)
    assert rows["outcome"].to_dict() == {1: "not_searched", 2: "unknown", 3: "alerted"}
    assert rows.loc[2, "difference_job"] == made["search", 2]


def test_a_finished_clean_run_has_nothing_unaccounted_and_exits_0(connect, tmp_path):
    w, run = _run(connect, tmp_path)
    _drain(w, run)
    w.rows("UPDATE jobs SET ended = now() WHERE run = %s RETURNING id", (run,))
    w.rows("UPDATE jobs SET kafka_published_at = ended WHERE run = %s AND stage = 'packet' RETURNING id", (run,))
    got = account.account(w.conn, run)
    assert {k: v for k, v in got["completeness"]["differences"].items() if v} == {"packet_set_published": 2, "history_only": 1}
    assert got["generations"] == {
        "images": {"searched": 2, "waiting": 0, "not_searched": {"no earlier pass": 1}}, "tiles": 1,
        "built": {1: 1, 2: 1}, "newest": {2: 1}, "refused": {}}
    assert (got["attention"], got["outstanding"], account.exit_status(got)) == ([], [], 0)
