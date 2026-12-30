"""The run account's categorisation and exit status, from faked query results.

Contracts (:mod:`rapidpipe.foundation.account`): every L2 key the run took in
lands in exactly one outcome, the explained absences (a reference epoch, no
reference, a reference pending or failed) apart from ``unaccounted``; a key
with no job at its next stage is ``not_yet_planned`` while any job of the run
is pending, else ``no_difference`` (no error) or, for a published difference
with no packet set, ``unaccounted``; failed and refused jobs are grouped by
the start of their refusal with one example each; a catalog whose match did
not run for a published packet set is a reason under ``attention``; the exit
status is 1 with anything under ``attention``, else 2 with anything
``outstanding``, else 0.
Under a run that is not live a job published unbound for that alone is
``unbound`` and its key ``*_unbound``, never a failure or attention; under
the live run the same refusal is a refused binding and needs attention.
The database reads are tests/db/test_account.py's.
"""

from __future__ import annotations

from types import SimpleNamespace

from rapidpipe.exitcodes import ExitCode
from rapidpipe.foundation import account

FID, SCA = 8, 1


def job(id_: int, stage: str, state: str = "published", refusal: str | None = None, **scope) -> dict:
    return {"id": id_, "stage": stage, "state": state, "refusal": refusal, "scope": scope}


def l2(expid: int, intake: int, field: int = 7, mjdobs: float = 61000.0) -> dict:
    return {"expid": expid, "sca": SCA, "fid": FID, "field": field, "mjdobs": mjdobs, "job": intake}


def key(expid: int) -> tuple[int, int, int]:
    return expid, SCA, FID


def snapshot(**kw) -> SimpleNamespace:
    base = dict(settings={"reference": {"selection": {"before_mjd": 60990.0}}}, l2={}, refs={}, diffs={},
                packets={})
    base.update(kw)
    return SimpleNamespace(**base)


def chain_world(pending: bool):
    """One L2 key of each input outcome but ``not_yet_planned``; a pending job when ``pending``."""
    epochs = {"published": 1, "other_run": 2, "outstanding": 3, "failed": 4, "refused": 5, "epoch": 6,
              "ref_outstanding": 7, "ref_failed": 8, "no_reference": 9, "no_difference": 10,
              "intake_refused": 11, "lost": 12}
    field_of = {"ref_outstanding": 70, "ref_failed": 80, "no_reference": 90}
    jobs = [job(100 + e, "intake", refusal="run 3 is not live" if name == "intake_refused" else None,
                dataset="D", file=f"stem{e}", expid=e) for name, e in epochs.items()]
    rows = [l2(e, 100 + e, field_of.get(name, 7), 60980.0 if name == "epoch" else 61000.0)
            for name, e in epochs.items()]
    diff = lambda e, **kw: job(200 + e, "difference", expid=e, sca=SCA, fid=FID, **kw)   # noqa: E731
    jobs += [diff(1), diff(3, state="running"), diff(4, state="failed", refusal="Batch FAILED: Essential"),
             diff(5, refusal="job 205 loaded no sources rows"),
             job(300, "reference", state="launched", field=70, fid=FID, sca=SCA),
             job(301, "reference", refusal="status 0 reference", field=80, fid=FID, sca=SCA),
             job(400, "packet", expid=1, sca=SCA, fid=FID)]
    if not pending:
        jobs = [j for j in jobs if j["state"] not in ("launched", "running")]
    official = {e: {"field": field_of.get(name, 7), "mjdobs": 60980.0 if name == "epoch" else 61000.0}
                for name, e in epochs.items() if name not in ("intake_refused", "lost")}
    snap = snapshot(l2={key(e): v for e, v in official.items()}, refs={(7, FID): 900},
                    diffs={key(1): 201, key(2): 999}, packets={key(1): 400})
    return jobs, rows, snap


def test_each_input_lands_in_its_own_outcome_and_unaccounted_names_its_key():
    jobs, rows, snap = chain_world(pending=True)
    got = account.completeness(jobs, rows, snap)["inputs"]
    assert {k: v for k, v in got.items() if v and k != "examples"} == {
        "difference_published": 1, "difference_by_another_run": 1, "difference_outstanding": 1,
        "difference_failed": 2, "reference_epoch": 1, "reference_outstanding": 1, "reference_failed": 1,
        "not_yet_planned": 2, "intake_refused": 1, "unaccounted": 1}
    assert got["examples"] == [{"expid": 12, "sca": SCA, "fid": FID}]


def test_with_nothing_pending_an_absence_is_no_reference_or_no_difference_not_an_error():
    jobs, rows, snap = chain_world(pending=False)
    got = account.completeness(jobs, rows, snap)["inputs"]
    assert (got["no_reference"], got["no_difference"], got["not_yet_planned"]) == (2, 2, 0)
    # epochs 3 and 7 too: their difference and reference jobs were the pending ones
    assert got["reference_outstanding"] == 0 and got["difference_outstanding"] == 0


def test_a_published_difference_without_a_packet_set_is_unaccounted_only_once_nothing_is_pending():
    jobs = [job(201, "difference", expid=1, sca=SCA, fid=FID), job(202, "difference", expid=2, sca=SCA, fid=FID),
            job(203, "difference", expid=3, sca=SCA, fid=FID), job(204, "difference", expid=4, sca=SCA, fid=FID),
            job(401, "packet", expid=1, sca=SCA, fid=FID),
            job(402, "packet", state="failed", refusal="MissingReference: x", expid=2, sca=SCA, fid=FID)]
    snap = snapshot(diffs={key(e): 200 + e for e in (1, 2, 3, 4)} | {key(5): 999}, packets={key(1): 401})
    done = account.completeness(jobs, [], snap)["differences"]
    assert (done["packet_set_published"], done["packet_failed"], done["unaccounted"]) == (1, 1, 2)
    assert [e["expid"] for e in done["examples"]] == [3, 4]                  # 5 is another run's difference
    running = account.completeness(jobs + [job(403, "packet", state="running", expid=3, sca=SCA, fid=FID)],
                                   [], snap)["differences"]
    assert (running["packet_outstanding"], running["not_yet_planned"], running["unaccounted"]) == (1, 1, 0)


def test_failures_are_grouped_by_the_start_of_their_refusal_with_one_example():
    jobs = [job(5, "difference", "failed", "Batch FAILED: Essential container in task exited"),
            job(3, "difference", "failed", "Batch FAILED: Host EC2 terminated"),
            job(9, "packet", "published", "job 9 loaded no packets rows"),
            job(8, "packet", "published", "job 8 loaded no packets rows"),
            job(7, "packet", "running"), job(6, "packet")]
    got = account.jobs_summary(jobs)
    assert got["stages"]["packet"] == {"launched": 0, "running": 1, "published": 1, "failed": 0, "refused": 2,
                                         "unbound": 0}
    assert got["failures"] == [
        {"stage": "difference", "refusal": "Batch FAILED", "jobs": 2, "example": 3},
        {"stage": "packet", "refusal": "job N loaded no packets rows", "jobs": 2, "example": 8}]


def report(failed=0, unsent=0, unaccounted=0, running=0, in_window=0, not_run=()) -> dict:
    r = {"jobs": {"stages": {"difference": {"launched": 0, "running": running, "published": 3,
                                            "failed": failed, "refused": 0}}},
         "delivery": {"unsent_past_window": unsent, "in_window": in_window},
         "completeness": {"inputs": {"unaccounted": unaccounted}, "differences": {"unaccounted": 0}},
         "matches_not_run": list(not_run)}
    r["attention"], r["outstanding"] = account.attention(r), account.outstanding(r)
    return r


def test_the_exit_is_1_with_attention_else_2_while_work_is_outstanding_else_0():
    assert account.exit_status(report()) == ExitCode.SUCCESS and report()["attention"] == []
    for wrong in ({"failed": 1}, {"unsent": 1}, {"unaccounted": 1},
                  {"not_run": [{"catalog": "ned", "sets": 3, "example": 812}]}):
        r = report(running=1, in_window=1, **wrong)
        assert account.exit_status(r) == ExitCode.FAILURE and len(r["attention"]) == 1
    for pending in ({"running": 1}, {"in_window": 1}):
        r = report(**pending)
        assert account.exit_status(r) == ExitCode.INCOMPLETE and r["attention"] == []


def test_a_catalog_match_that_did_not_run_is_named_with_its_sets_and_an_example_job():
    r = report(not_run=[{"catalog": "lvs", "sets": 1, "example": 7}, {"catalog": "ned", "sets": 3, "example": 812}])
    assert r["attention"] == [
        "1 packet sets issued without their lvs match, which could not run (job 7's manifest gives the reason)",
        "3 packet sets issued without their ned match, which could not run (job 812's manifest gives the reason)"]


NOT_LIVE = "run 3 is not live for its survey and dataset"


def unbound_world():
    """A run's intake, reference, difference and packet each published with the not-live refusal,
    and one difference that failed on its own account."""
    jobs = [job(101, "intake", refusal=NOT_LIVE, dataset="D", file="stem1", expid=1),
            job(102, "intake", dataset="D", file="stem2", expid=2),
            job(301, "reference", refusal=NOT_LIVE, field=90, fid=FID, sca=SCA),
            job(202, "difference", refusal=NOT_LIVE, expid=2, sca=SCA, fid=FID),
            job(203, "difference", state="failed", refusal="MissingReference: x", expid=3, sca=SCA, fid=FID),
            job(103, "intake", dataset="D", file="stem3", expid=3),
            job(104, "intake", dataset="D", file="stem4", expid=4),
            job(205, "difference", expid=5, sca=SCA, fid=FID),
            job(405, "packet", refusal=NOT_LIVE, expid=5, sca=SCA, fid=FID)]
    rows = [l2(1, 101), l2(2, 102), l2(3, 103), l2(4, 104, field=90)]
    snap = snapshot(l2={key(e): {"field": 90 if e == 4 else 7, "mjdobs": 61000.0} for e in (2, 3, 4)},
                    refs={(7, FID): 900}, diffs={key(5): 205})
    return jobs, rows, snap


def test_under_a_run_that_is_not_live_jobs_published_unbound_are_counted_apart_and_need_no_attention():
    jobs, rows, snap = unbound_world()
    summary = account.jobs_summary(jobs, NOT_LIVE)
    assert summary["stages"]["difference"] == {"launched": 0, "running": 0, "published": 1, "failed": 1,
                                               "refused": 0, "unbound": 1}
    assert [g["refusal"] for g in summary["failures"]] == ["MissingReference"]   # the unbound ones are none
    got = account.completeness(jobs, rows, snap, NOT_LIVE)
    assert {k: v for k, v in got["inputs"].items() if v and k != "examples"} == {
        "intake_unbound": 1, "difference_unbound": 1, "difference_failed": 1, "reference_unbound": 1}
    assert got["differences"]["packet_unbound"] == 1 and got["differences"]["unaccounted"] == 0
    r = {"jobs": summary, "completeness": got, "delivery": {"unsent_past_window": 0, "in_window": 0},
         "matches_not_run": []}
    assert account.attention(r) == ["1 difference jobs failed and 0 were refused their binding"]


def test_under_the_live_run_the_same_refusals_are_refused_bindings_and_need_attention():
    jobs, rows, snap = unbound_world()
    summary = account.jobs_summary(jobs)
    assert (summary["stages"]["difference"]["refused"], summary["stages"]["difference"]["unbound"]) == (1, 0)
    got = account.completeness(jobs, rows, snap)
    assert (got["inputs"]["intake_refused"], got["inputs"]["intake_unbound"], got["inputs"]["difference_failed"],
            got["differences"]["packet_failed"]) == (1, 0, 2, 1)
    r = {"jobs": summary, "completeness": got, "delivery": {"unsent_past_window": 0, "in_window": 0},
         "matches_not_run": []}
    assert len(account.attention(r)) == 4         # intake, reference, difference and packet
