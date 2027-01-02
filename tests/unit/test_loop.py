"""``rapidpipe loop``: one pass's decisions from a listing and one snapshot of the tables.

Contracts: a listed stem with no published intake and no intake job of the
run is submitted once, and not again while its job is pending; a reference
is submitted only once its field has ``min_frames`` official L2 rows whose
``overlapfields`` list it, of any SCA, and only for a field some row to be
differenced has as its own, scoped to that row's SCA (a dithered visit's
last epoch gets one from three earlier epochs centred in two other fields;
a fixed pointing's frames are its own field's rows, whatever neighbours
they overlap); every
official source set gets one packet job naming its reference, Gaia, PSF and
source set only, in any order, whatever else of its field is upstream or
pending (association is in the difference job), in every field in the same
pass; a pass with nothing new, pending or to submit is
drained and the verb exits 0; the listing pages only the observations of
the selected filters; the packet stage's Gaia input names the catalog by
its whole key, dataset included. With ``before_mjd`` set: the reference
names only rows before it and waits while a selected stem is unpublished;
a difference is submitted only at or after it; a field with too few rows
before it is reported held and the pass still drains; absent, nothing
changes; a field no row at or after the bound has as its own gets no
reference and is not held. Against Batch: a container that ended without
its row recording it is marked failed with Batch's reason; a row marked
failed whose Batch job is still running is Batch's retry, held pending; a
local job (no Batch id) is left alone. PSFs: a new stem whose filter and
SCA lack an official science PSF gets one ``psf`` job for the
pair, expecting both keys, and no intake; an official pair admits intakes;
a psf job of the run pending for the pair submits nothing more. A container
that died unrecorded is rerun once and held pending, a rerun's death fails
the pass, a job the code failed is not rerun; a pass submits at most its cap,
in stage order, an exposure's expectation kept on its first intake; an intake
names the dataset's official Gaia catalog, and only the PSF without one.
`--passes` selects the survey's passes in stems and rows alike, all by default.
`job wait` returns once every named job is published or failed, holds a
failed row under Batch's retry, gives up at its timeout and names a missing job;
it exits 0 when all published, 1 when one failed or was published with its
binding refused, 2 at the timeout, and 0 for a job published unbound only
because its run is not live, printing the states alone in every case. A job
published with its binding refused is reported under ``failed`` with its
reason and its key not resubmitted, and the loop exits 1 for it as for a
failed job once the rest drains.
A pass reports the quality gate's held sets when given the query.
A Batch loop sends nothing to the topic and asks the gate nothing: a set
left unstamped neither keeps it from draining nor fails it (the sweep is
``rapidpipe publish``'s).
Spot, with ``[batch.spot]``: a stage's submissions go to the Spot queue
while more than ``backlog`` remain, the rest to the prompt queue, and none
without the table; a Spot job that ended unpublished for any reason is
rerun (a reclaim counted), the rerun never again; a Spot job past
``hedge_factor`` times its stage's median since its start or submission is
terminated and rerun, one inside it, a prompt one, or one with no median is
not; a pass reports its submissions by queue.
OpenUniverse (``[intake] reader = "openuniverse"``): the listing pages only
the selected filters' prefixes in the RAPID spelling and keeps
``_simple.asdf`` stems; a pointing is the observing sequence's row, in
stems and rows alike; a SOC stem is not admitted, a selection with passes
is refused; a missing PSF submits one psf job.
RimTimSim (``rimtimsim``): the listing pages the root once and keeps the
selected filters' lite stems; a pointing is the exposure number, in stems
and rows alike; no other reader's stem is admitted, a selection with
passes is refused.
socsims lite (``socsims-lite``): the listing pages the SOC observations and
keeps ``_cal_lite.fits.gz`` stems.
The exposure id (rapid_docs exposure-id): the 18 stems of one exposure get
one scope ``expid``, the id the pass resolved for their one name, and
exactly one of them the ``exposures`` expectation; two stems whose digits
pack to one integer (program 1043's two plans) get two names, two ids and two
expectations; a reader's name function is the only thing a naming change
touches, the plan and the selection the same under another one-to-one
naming; ``--passes``, ``--pointings`` and ``--programs`` select an official
row by its intake stem, and a row with no stem (an import's) only when no
pass, pointing or exposure term is set; ``--exposures``: a stem or row is
admitted when its name starts with any given prefix, and no other.
Coverage (``[reference.selection] selection_type = "coverage"``): a row under
a neighbouring tile of the reference's footprint is a candidate, and not
under ``"nframes"``; candidates are walked by ``mjdobs``, then distance from
the reference's centre, then key, to ``max_frames``; a field short of
coverage is held, with or without the bound, and planned once a new frame
lifts its estimate; a reference job refused for its coverage is planned again
once the rule gives it a frame it did not have, and one failed otherwise never; frames across R.A. 0 are taken, nearest first.
``--programs``: a stem is admitted only when the program intake will write
for it (the run's fixed ``program_id``, else the stem's) is selected, a row
only when its exposure's official ``program_id`` is, a row without one never;
no intake, reference frame or difference comes from an unselected program,
and an official reference built from any program is still used; all by default.
With ``[reference.psfcat] enabled`` a reference names the PSF rows
``[difference] reference_psf`` calls for at its filter and scope SCA, and
under ``"measured"`` expects the 18 keys of its own measured set, each
naming the binding it replaces; a missing science row plans one psf job
from the reference's stem and holds the reference, and a missing set row
stops the pass; with the catalog off a reference names no PSF.
Handed its references' frames (``given``): a pass plans a reference only for
a field and filter it is handed, from exactly those frames and once each is
official, naming what it waits for; handed none it plans none, and handed
nothing it chooses; one official, in work or failed is not planned again, one
refused for its coverage only for other frames; every row of the field is
differenced against it.
The drain on request (SIGUSR1): a pass never asked returns what it returns
without the question; once asked, between two submissions, no later psf,
intake, reference or difference submission starts while the packets still
go, and a pass asked before it plans submits its packets whatever the cap
the other stages would have taken; the work left is counted by stage, the
deferred differences with it; a dead difference or packet job is rerun and
a dead psf, intake or reference job is left failed; a Batch loop sent the
signal (twice) carries a difference that publishes passes later to its
packet, reports ``draining`` in every pass from the signal and in none
before, and exits 2 once nothing is pending, or 1 with a failed job, its
last stderr line the drain and its counts; a ``--local`` loop asked
mid-job runs the pass's packet and nothing else; ``--once``, ``--stage``
and ``--dry-run`` take no drain, and no loop touches SIGTERM or SIGINT;
the help describes the drain and no send. A loop whose pass drains prints
the run's account last and keeps its own exit code, also when the account
cannot be read; a ``--once`` pass that does not drain prints none.

Several submissions at a time, with ``[batch] submissions_at_once``: they are
made together and returned in the plan's order, one that fails leaves the
others to be made and its error ends the pass, a pass whose every submission
fails begins no more, and a drain stops those not begun.
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import signal
import threading
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor

import pytest

from rapidpipe.cli import main as cli
from rapidpipe.exitcodes import ExitCode
from rapidpipe.foundation import loop

D = "r00342"
SEL = loop.Selection.parse("F146", "8", "all")
SETTINGS = {"intake": {"source_root": "s3://bucket/l2/", "unsigned": True},
            "reference": {"selection": {"min_frames": 2}},
            "packet": {"forced_window_days": 30.0, "gaia_match": True, "ned_match": False,
                       "lvs_match": False, "ss_match": False}, "kafka": {}}


#: The loop's own account printer, before the fixture below stands in for it.
PRINT_ACCOUNT = cli._print_account


@pytest.fixture(autouse=True)
def accounts(monkeypatch):
    """The runs a drained loop printed the account of; it reads nothing here (``test_account.py``)."""
    printed: list[int] = []
    monkeypatch.setattr(cli, "_print_account", lambda connect_fn, run: printed.append(run))
    return printed


def stem(p: int, v: int, e: int, sca: int = 8, program: int = 342) -> str:
    return f"r{program:05d}010{p:02d}001004{v:03d}_{e:04d}_wfi{sca:02d}_f146"


def expid(p: int, v: int, e: int) -> int:
    """An id for the exposure of pass ``p``, visit ``v``, exposure ``e``: any integer that tells the tests'
    exposures apart (the serial carries no meaning, and nothing reads its digits)."""
    return 1000 * p + 100 * v + e


def name(stem: str) -> str:
    return loop.stem_ids(stem)["name"]


def resolved(*stems: str) -> dict[str, int]:
    """The ids a pass resolved for the stems' exposures (``loop.exposure_ids``): each SOC stem's is
    :func:`expid` of its pass, visit and exposure; any other reader's is numbered from 9001 in name order."""
    out = {}
    for s in stems:
        if (m := loop.STEM.match(s)) is not None:
            out[name(s)] = expid(int(m["pass"]), int(m["visit"]), int(m["exposure"]))
    others = sorted({name(s) for s in stems if loop.STEM.match(s) is None})
    out.update({n: 9001 + i for i, n in enumerate(others)})
    return out


class Pages:
    """A fake S3 bucket of ``keys`` under ``l2/``: ``list_objects_v2`` answers ``StartAfter`` and
    ``MaxKeys`` in key order, and its paginator returns a prefix's keys in two pages; every
    paginated prefix is recorded."""

    def __init__(self, keys: list[str]):
        self.keys, self.listed = sorted("l2/" + k for k in keys), []

    def list_objects_v2(self, Bucket, Prefix, StartAfter, MaxKeys):
        found = [k for k in self.keys if k.startswith(Prefix) and k > StartAfter][:MaxKeys]
        return {"Contents": [{"Key": k} for k in found]} if found else {}

    def get_paginator(self, name):
        assert name == "list_objects_v2"
        return self

    def paginate(self, Bucket, Prefix):
        self.listed.append(Prefix)
        keys = [k for k in self.keys if k.startswith(Prefix)]
        half = len(keys) // 2
        return [{"Contents": [{"Key": k} for k in keys[:half]]},
                {"Contents": [{"Key": k} for k in keys[half:]]}]


def snap(**kw) -> loop.Snapshot:
    base = dict(dataset=D, survey="HLWAS", settings=SETTINGS, fids={"W146": 8, "F184": 1},
                published_stems=set(), jobs=[],
                psfs={(8, 8, "science", None): (10, 100)},
                exposures=set(), l2={}, refs={}, diffs={}, sources={}, packets={},
                catalogs={"gaia": {"key": {"dataset": D, "name": "gaia", "version": "DR3"}, "job": 12}})
    base.update(kw)
    return loop.Snapshot(**base)


def l2row(field: int, mjd: float, job: int, overlap: tuple[int, ...] = (), program: int | None = 342,
          stem: str | None = None) -> dict:
    """An official L2 row centred in ``field`` that overlaps ``overlap`` too, of exposure program ``program``,
    its intake job having read ``stem`` (``None``: an imported row)."""
    return {"field": field, "overlapfields": sorted({field, *overlap}), "mjdobs": mjd, "job": job,
            "program": program, "stem": stem}


def stages(subs: list[dict], name: str) -> list[dict]:
    return [s for s in subs if s["stage"] == name]


def test_listing_reads_every_page_and_keeps_cal_stems():
    keys = [stem(1, 1, 1) + "_cal.asdf", stem(1, 1, 1) + "_wcs.asdf",
            stem(2, 1, 1) + "_cal.asdf", stem(2, 1, 1) + "_thumb.png"]
    assert loop.list_stems(Pages(keys), "s3://bucket/l2/", SEL) == [stem(1, 1, 1), stem(2, 1, 1)]


def test_listing_refuses_a_root_without_its_trailing_slash():
    with pytest.raises(ValueError, match="trailing / required"):
        loop.list_stems(Pages([stem(1, 1, 1) + "_cal.asdf"]), "s3://bucket/l2", SEL)


def test_listing_requests_only_the_selected_filters_observations():
    """F146 is observation 004 in passes 1 and 2 and 001 in pass 6; F087 holds 001 in pass 1."""
    f087 = "r0034201001001001001_0001_wfi08_f087"
    f146 = [stem(1, 1, 1), stem(2, 2, 1), "r0034201006001001001_0001_wfi08_f146"]
    client = Pages([s + "_cal.asdf" for s in [f087, *f146]] + [f087 + "_wcs.asdf"])
    stems = loop.list_stems(client, "s3://bucket/l2/", loop.Selection.parse("F146", "8", "all"))
    assert client.listed == ["l2/r0034201001001004", "l2/r0034201002001004", "l2/r0034201006001001"]
    assert sorted(stems) == sorted(f146)


def test_new_stem_is_submitted_once_and_not_again_while_pending():
    stems = [stem(1, 1, 2), stem(1, 1, 2, sca=9), stem(1, 1, 1)]
    subs, counts = loop.plan(snap(published_stems={stem(1, 1, 1)}), stems, SEL, ids=resolved(*stems))
    intake = stages(subs, "intake")
    assert [s["scope"]["file"] for s in intake] == [stem(1, 1, 2)]
    assert intake[0]["scope"]["expid"] == expid(1, 1, 2)
    assert intake[0]["expects"][1]["key"] == {"dataset": D, "expid": expid(1, 1, 2), "sca": 8, "fid": 8}
    assert counts["new"] == 1

    pending = [{"id": 50, "stage": "intake", "state": "running",
                "scope": {"dataset": D, "file": stem(1, 1, 2), "expid": expid(1, 1, 2)}}]
    subs, counts = loop.plan(snap(published_stems={stem(1, 1, 1)}, jobs=pending), stems, SEL,
                             ids=resolved(*stems))
    assert stages(subs, "intake") == [] and counts["pending"]["intake"] == 1


def test_reference_waits_for_min_frames():
    one = {(expid(1, 1, 1), 8, 8): l2row(7, 1.0, 20)}
    subs, _ = loop.plan(snap(l2=one), [], SEL)
    assert stages(subs, "reference") == []

    two = {**one, (expid(2, 1, 1), 8, 8): l2row(7, 2.0, 21)}
    subs, _ = loop.plan(snap(l2=two), [], SEL)
    ref = stages(subs, "reference")
    assert len(ref) == 1 and ref[0]["scope"] == {"field": 7, "fid": 8, "sca": 8}
    assert [i["source_job"] for i in ref[0]["inputs"]] == [20, 21]


def test_every_official_source_set_gets_one_packet_in_any_order():
    k1, k2, k3 = ((expid(p, 1, 1), 8, 8) for p in (1, 2, 3))
    l2 = {k1: l2row(7, 1.0, 20), k2: l2row(7, 2.0, 21), k3: l2row(7, 3.0, 22)}
    refs, diffs = {(7, 8): 30}, {k1: 41, k2: 42, k3: 43}

    # The earliest epoch's source set is still upstream: the later two go anyway, together.
    subs, _ = loop.plan(snap(l2=l2, refs=refs, diffs=diffs, sources={k2: 42, k3: 43}), [], SEL)
    packets = stages(subs, "packet")
    assert [p["scope"]["expid"] for p in packets] == [k2[0], k3[0]]
    assert packets[0]["inputs"] == [
        {"product": "refimages", "key": {"dataset": D, "field": 7, "fid": 8}, "source_job": 30},
        {"product": "catalogs", "key": {"dataset": D, "name": "gaia", "version": "DR3"},
         "source_job": 12},
        {"product": "psfs", "key": {"dataset": D, "fid": 8, "sca": 8, "kind": "science"},
         "source_job": 10, "binding": 100},
        {"product": "sources", "key": {"dataset": D, "expid": k2[0], "sca": 8, "fid": 8},
         "source_job": 42}]
    assert packets[0]["expects"] == [{"product": "packets", "key": {"dataset": D, "expid": k2[0],
                                                                    "sca": 8, "fid": 8}, "binding": None}]

    # One pending for k2 and k3's official: only k1's goes.
    pend = [{"id": 60, "stage": "packet", "state": "launched", "scope": {"expid": k2[0], "sca": 8, "fid": 8}}]
    subs, _ = loop.plan(snap(l2=l2, refs=refs, diffs=diffs, sources=diffs, packets={k3: 90}, jobs=pend),
                        [], SEL)
    assert [p["scope"]["expid"] for p in stages(subs, "packet")] == [k1[0]]


def test_an_intake_pending_holds_no_packet():
    k1 = (expid(1, 1, 1), 8, 8)
    pend = [{"id": 70, "stage": "intake", "state": "running",
             "scope": {"dataset": D, "file": stem(2, 1, 1), "expid": expid(2, 1, 1)}}]
    subs, _ = loop.plan(snap(l2={k1: l2row(7, 1.0, 20)}, refs={(7, 8): 30}, diffs={k1: 41},
                             sources={k1: 41}, jobs=pend), [], SEL)
    assert [p["scope"]["expid"] for p in stages(subs, "packet")] == [k1[0]]


def test_two_fields_advance_in_the_same_pass():
    a1, a2 = (expid(1, 1, 1), 8, 8), (expid(1, 1, 2), 8, 8)
    l2 = {a1: l2row(7, 1.0, 20), a2: l2row(9, 1.1, 21)}
    subs, _ = loop.plan(snap(l2=l2, refs={(7, 8): 30, (9, 8): 31}, diffs={a1: 41, a2: 42},
                             sources={a1: 41, a2: 42}), [], SEL)
    assert sorted(p["inputs"][0]["key"]["field"] for p in stages(subs, "packet")) == [7, 9]


def test_failed_job_is_reported_and_its_key_not_resubmitted():
    k1 = (expid(1, 1, 1), 8, 8)
    failed = [{"id": 80, "stage": "difference", "state": "failed", "scope": {"expid": k1[0], "sca": 8, "fid": 8}}]
    subs, counts = loop.plan(snap(l2={k1: l2row(7, 1.0, 20)}, refs={(7, 8): 30}, jobs=failed), [], SEL)
    assert stages(subs, "difference") == []
    assert counts["failed"] == [{"job": 80, "stage": "difference", "scope": failed[0]["scope"],
                                 "refusal": None}]


def test_a_job_published_with_its_binding_refused_is_reported_failed_and_its_key_not_resubmitted():
    k1 = (expid(1, 1, 1), 8, 8)
    refused = [{"id": 81, "stage": "difference", "state": "published", "refusal": "no sources rows",
                "scope": {"expid": k1[0], "sca": 8, "fid": 8}}]
    subs, counts = loop.plan(snap(l2={k1: l2row(7, 1.0, 20)}, refs={(7, 8): 30}, jobs=refused), [], SEL)
    assert stages(subs, "difference") == []
    assert counts["failed"] == [{"job": 81, "stage": "difference", "scope": refused[0]["scope"],
                                 "refusal": "no sources rows"}]


def test_drained_pass_exits_zero_and_prints_the_runs_account_last(monkeypatch, capsys, accounts):
    k1 = (expid(1, 1, 1), 8, 8)
    done = snap(published_stems={stem(1, 1, 1)}, l2={k1: l2row(7, 1.0, 20, stem=stem(1, 1, 1))}, refs={(7, 8): 30},
                diffs={k1: 41}, sources={k1: 41}, packets={k1: 90})
    monkeypatch.setattr(loop, "snapshot", lambda conn, run: done)
    monkeypatch.setattr(cli, "connect", lambda **kw: contextlib.nullcontext(None))
    monkeypatch.setattr(cli.foundation, "run_show", lambda conn, run: {"settings": SETTINGS})
    monkeypatch.setattr(cli.storage, "s3_client", lambda unsigned=False: Pages([stem(1, 1, 1) + "_cal.asdf"]))
    monkeypatch.setattr(cli.launch, "batch_client", lambda: Batch({}))
    monkeypatch.setattr(loop, "reconcile", lambda conn, run, client, *a: {"retrying": []})
    monkeypatch.setattr(loop.attempts, "run_entries", lambda conn, run: [])
    code = cli.main(["loop", "--run", "12", "--filters", "F146", "--scas", "8", "--pointings", "001_0001",
                     "--job-definition", "jd", "--interval", "0"])
    assert code == ExitCode.SUCCESS and accounts == [12]
    assert '"drained": true' in capsys.readouterr().out


@pytest.mark.parametrize("state, code", [("published", ExitCode.SUCCESS), ("failed", ExitCode.FAILURE)])
def test_an_account_that_cannot_be_read_leaves_the_loops_exit_code_as_it_was(monkeypatch, capsys, state, code):
    k1 = (expid(1, 1, 1), 8, 8)
    done = snap(published_stems={stem(1, 1, 1)}, l2={k1: l2row(7, 1.0, 20, stem=stem(1, 1, 1))}, refs={(7, 8): 30},
                diffs={k1: 41}, sources={k1: 41}, packets={k1: 90},
                jobs=[{"id": 90, "stage": "packet", "state": state, "refusal": None,
                       "scope": {"expid": k1[0], "sca": 8, "fid": 8}}])

    def unreadable(conn, run):
        raise RuntimeError("the database went away")
    monkeypatch.setattr(cli, "_print_account", PRINT_ACCOUNT)
    monkeypatch.setattr(cli.run_account, "account", unreadable)
    monkeypatch.setattr(loop, "snapshot", lambda conn, run: done)
    monkeypatch.setattr(cli, "connect", lambda **kw: contextlib.nullcontext(None))
    monkeypatch.setattr(cli.foundation, "run_show", lambda conn, run: {"settings": SETTINGS})
    monkeypatch.setattr(cli.storage, "s3_client", lambda unsigned=False: Pages([stem(1, 1, 1) + "_cal.asdf"]))
    monkeypatch.setattr(cli.launch, "batch_client", lambda: Batch({}))
    monkeypatch.setattr(loop, "reconcile", lambda conn, run, client, *a: {"retrying": []})
    monkeypatch.setattr(loop.attempts, "run_entries", lambda conn, run: [])
    assert cli.main(["loop", "--run", "12", "--filters", "F146", "--scas", "8", "--pointings", "001_0001",
                     "--job-definition", "jd", "--interval", "0"]) == code
    out, err = capsys.readouterr()
    assert "run 12's account could not be read (RuntimeError: the database went away)" in err
    assert '"account"' not in out and json.loads(out.splitlines()[-1])["drained"]


@pytest.mark.parametrize("listed, code", [([], ExitCode.USAGE), ([stem(1, 1, 1)], ExitCode.SUCCESS)],
                         ids=["nothing-listed", "drained"])
def test_a_first_pass_listing_no_stem_of_the_selection_exits_64_and_a_drained_one_0(
        monkeypatch, capsys, listed, code):
    k1 = (expid(1, 1, 1), 8, 8)
    done = snap(published_stems={stem(1, 1, 1)}, l2={k1: l2row(7, 1.0, 20, stem=stem(1, 1, 1))}, refs={(7, 8): 30},
                diffs={k1: 41}, sources={k1: 41}, packets={k1: 90})
    monkeypatch.setattr(loop, "snapshot", lambda conn, run: done)
    monkeypatch.setattr(cli, "connect", lambda **kw: contextlib.nullcontext(None))
    monkeypatch.setattr(cli.foundation, "run_show", lambda conn, run: {"settings": SETTINGS})
    monkeypatch.setattr(cli.storage, "s3_client", lambda unsigned=False: Pages([s + "_cal.asdf" for s in listed]))
    monkeypatch.setattr(cli.launch, "batch_client", lambda: Batch({}))
    monkeypatch.setattr(loop, "reconcile", lambda conn, run, client, *a: {"retrying": []})
    monkeypatch.setattr(loop.attempts, "run_entries", lambda conn, run: [])
    assert cli.main(["loop", "--run", "12", "--filters", "F146", "--scas", "8", "--pointings", "001_0001",
                     "--passes", "1", "--job-definition", "jd", "--interval", "0"]) == code
    if code == ExitCode.USAGE:
        err = capsys.readouterr().err
        assert f"no soc-l2 file under {SETTINGS['intake']['source_root']}" in err     # an empty root: no term's doing


@pytest.mark.parametrize("state, refusal", [("failed", None), ("published", "binding refused")])
def test_a_failed_chain_holds_only_its_own_work_and_the_loop_exits_1_once_the_rest_drains(
        monkeypatch, capsys, accounts, state, refusal):
    k1, k2 = (expid(1, 1, 1), 8, 8), (expid(2, 1, 1), 8, 8)
    failed = {"id": 80, "stage": "difference", "state": state, "refusal": refusal,
              "scope": {"expid": k1[0], "sca": 8, "fid": 8}}
    rows = {"published_stems": {stem(1, 1, 1), stem(2, 1, 1)},
            "l2": {k1: l2row(7, 1.0, 20, stem=stem(1, 1, 1)), k2: l2row(7, 1.1, 21, stem=stem(2, 1, 1))},
            "refs": {(7, 8): 30}, "diffs": {k2: 42}, "sources": {k2: 42}}
    passes = iter([snap(jobs=[failed], **rows),                                     # k2's packet is due
                   snap(jobs=[failed, {"id": 91, "stage": "packet", "state": "published",
                                       "scope": {"expid": k2[0], "sca": 8, "fid": 8}}],
                        packets={k2: 91}, **rows)])
    submitted = []
    monkeypatch.setattr(loop, "snapshot", lambda conn, run: next(passes))
    monkeypatch.setattr(cli, "connect", lambda **kw: contextlib.nullcontext(None))
    monkeypatch.setattr(cli.foundation, "run_show", lambda conn, run: {"settings": SETTINGS})
    monkeypatch.setattr(cli.foundation, "create_job", lambda conn, run, stage, *a: submitted.append(stage) or 91)
    monkeypatch.setattr(cli.launch, "submit", lambda *a, **kw: "batch-91")
    monkeypatch.setattr(cli.launch, "job_environment", lambda settings: {})
    monkeypatch.setattr(cli.storage, "s3_client",
                        lambda unsigned=False: Pages([stem(1, 1, 1) + "_cal.asdf", stem(2, 1, 1) + "_cal.asdf"]))
    monkeypatch.setattr(cli.launch, "batch_client", lambda: Batch({}))
    monkeypatch.setattr(loop, "reconcile", lambda conn, run, client, *a: {"retrying": []})
    monkeypatch.setattr(loop.attempts, "run_entries", lambda conn, run: [])
    code = cli.main(["loop", "--run", "12", "--filters", "F146", "--scas", "8", "--pointings", "001_0001",
                     "--job-definition", "jd", "--interval", "0"])
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert submitted == ["packet"] and len(lines) == 2           # the other chain went on past the failure
    assert lines[-1]["drained"] and lines[-1]["failed"][0]["job"] == 80
    assert code == ExitCode.FAILURE and accounts == [12]      # the account printed, the loop's own exit kept


class Batch:
    """A fake Batch client: ``describe_jobs`` answers from ``{batch id: (status, reason[, job name[,
    extra fields]])}``, the queue ``prompt-q`` unless the extra fields name one; ``terminate_job`` is
    recorded."""

    def __init__(self, jobs: dict):
        self.jobs, self.calls, self.terminated = jobs, [], []

    def describe_jobs(self, jobs):
        self.calls.append(list(jobs))
        return {"jobs": [{"jobId": j, "status": self.jobs[j][0], "statusReason": self.jobs[j][1],
                          "jobName": self.jobs[j][2] if len(self.jobs[j]) > 2 else f"rapid-x-{j}",
                          "jobQueue": "arn:aws:batch:r:1:job-queue/prompt-q",
                          **(self.jobs[j][3] if len(self.jobs[j]) > 3 else {})}
                         for j in jobs if j in self.jobs]}

    def terminate_job(self, jobId, reason):
        self.terminated.append((jobId, reason))


class Rows:
    """A fake connection: the jobs ``SELECT`` returns ``rows``; each ``UPDATE`` is recorded
    and applies (``rowcount`` 1) while the row is still ``launched`` or ``running``."""

    def __init__(self, rows):
        self.rows, self.updates, self.rowcount = rows, [], 0

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params):
        self.sql = sql
        if sql.startswith("UPDATE"):
            self.updates.append(params)
            self.rowcount = 1

    def fetchall(self):
        return [] if "attempts FROM jobs" in self.sql else self.rows

    def commit(self):
        pass


def test_a_container_that_ended_unrecorded_is_marked_failed_with_batchs_reason():
    conn = Rows([(70, "intake", "launched", "b-70", None), (71, "intake", "running", "b-71", None)])
    batch = Batch({"b-70": ("FAILED", "Terminated by the operator"), "b-71": ("RUNNING", "")})
    checked = loop.reconcile(conn, 12, batch)
    assert checked["ended"] == [{"job": 70, "stage": "intake",
                                 "reason": "Batch FAILED: Terminated by the operator"}]
    failed = [u for u in conn.updates if len(u) == 3]
    assert [u[-1] for u in failed] == [70] and failed[0][1].startswith("Batch FAILED")
    assert checked["retrying"] == []


def test_a_failed_row_under_batchs_retry_is_held_pending_not_failed(monkeypatch):
    k1 = (expid(1, 1, 1), 8, 8)
    job = {"id": 80, "stage": "difference", "state": "failed",
           "scope": {"expid": k1[0], "sca": 8, "fid": 8}}
    monkeypatch.setattr(loop, "snapshot",
                        lambda conn, run: snap(l2={k1: l2row(7, 1.0, 20)}, refs={(7, 8): 30}, jobs=[job]))
    conn = Rows([(80, "difference", "failed", "b-80", None)])
    summary = loop.run_pass(lambda: contextlib.nullcontext(conn), 12, SEL, [], lambda item: None,
                            batch=Batch({"b-80": ("RUNNABLE", "")}))
    assert summary["failed"] == [] and summary["pending"]["difference"] == 1
    assert summary["submitted"]["difference"] == 0 and conn.updates == []


def test_a_local_job_without_a_batch_id_is_left_alone():
    conn, batch = Rows([(90, "import", "running", None, None)]), Batch({})
    checked = loop.reconcile(conn, 12, batch)
    assert batch.calls == [] and conn.updates == [] and checked["described"] == 0


BOUND = {**SETTINGS, "reference": {"selection": {"min_frames": 2, "before_mjd": 2.5}}}


def test_the_bound_reference_names_only_rows_before_it_and_waits_for_the_selections_intake():
    k1, k2, k3 = ((expid(p, 1, 1), 8, 8) for p in (1, 2, 3))
    l2 = {k1: l2row(7, 1.0, 20), k2: l2row(7, 2.0, 21), k3: l2row(7, 3.0, 22)}
    listed = [stem(p, 1, 1) for p in (1, 2, 3)]
    subs, _ = loop.plan(snap(settings=BOUND, l2=l2, published_stems=set(listed)), listed, SEL)
    (ref,) = stages(subs, "reference")
    assert [i["source_job"] for i in ref["inputs"]] == [20, 21]

    # A selected stem not yet published (listed, beyond max_intake): no intake pending, but no reference.
    subs, counts = loop.plan(snap(settings=BOUND, l2={k1: l2[k1], k3: l2[k3]},
                                  published_stems={listed[0], listed[2]}), listed, SEL, max_intake=0)
    assert stages(subs, "reference") == [] and counts["pending"]["intake"] == 0 and counts["held"] == []


def test_the_bound_differences_only_rows_at_or_after_it():
    k1, k2, k3 = ((expid(p, 1, 1), 8, 8) for p in (1, 2, 3))
    l2 = {k1: l2row(7, 1.0, 20), k2: l2row(7, 2.5, 21), k3: l2row(7, 3.0, 22)}
    subs, _ = loop.plan(snap(settings=BOUND, l2=l2, refs={(7, 8): 30}), [], SEL)
    assert sorted(d["scope"]["expid"] for d in stages(subs, "difference")) == [k2[0], k3[0]]
    # A difference names the science PSF only: it measures the reference's itself.
    assert {(i["key"]["kind"], i["source_job"]) for d in stages(subs, "difference")
            for i in d["inputs"] if i["product"] == "psfs"} == {("science", 10)}

    # Packets start at the bound, not at the reference's rows.
    sources = {k2: 42, k3: 43}
    subs, _ = loop.plan(snap(settings=BOUND, l2=l2, refs={(7, 8): 30}, diffs=sources, sources=sources),
                        [], SEL)
    assert [p["inputs"][-1]["source_job"] for p in stages(subs, "packet")] == [42, 43]


def test_a_field_with_too_few_rows_before_the_bound_is_held_and_the_pass_drains():
    k3, k4, k5 = (expid(3, 1, 1), 8, 8), (expid(4, 1, 2), 8, 8), (expid(5, 1, 3), 8, 8)
    # Field 7: one row before the bound overlaps it; field 11: none. Field 9 is no later row's own.
    l2 = {k3: l2row(7, 3.0, 22), k4: l2row(9, 1.0, 23, overlap=(7,)), k5: l2row(11, 3.0, 24)}
    done = [stem(3, 1, 1), stem(4, 1, 2), stem(5, 1, 3)]
    subs, counts = loop.plan(snap(settings=BOUND, l2=l2, published_stems=set(done)), done, SEL)
    assert subs == []
    assert [(h["field"], h["reason"].split()[0]) for h in counts["held"]] == [(7, "1"), (11, "0")]
    assert counts["new"] == 0 and not any(counts["pending"].values())


def test_a_dithered_visits_last_epoch_is_referenced_from_the_earlier_epochs_that_overlap_its_field():
    # Program 1049's four dithered F158 WFI02 epochs (2026-10-24): centred in three fields, every
    # earlier one overlapping epoch 4's; the bound between epochs 3 and 4.
    sel = loop.Selection.parse("F146", "2", "all")
    e1, e2, e3, e4 = ((expid(1, 1, n), 2, 8) for n in (1, 2, 3, 4))
    l2 = {e1: l2row(3014319, 1.0, 20, overlap=(3010224, 3014320)),
          e2: l2row(3014320, 2.0, 21, overlap=(3010224, 3014319)),
          e3: l2row(3014320, 2.1, 22, overlap=(3010224, 3014319)),
          e4: l2row(3010224, 3.0, 23, overlap=(3014320,))}
    subs, counts = loop.plan(snap(settings=BOUND, l2=l2, psfs={(8, 2, "science", None): (10, 100)}), [], sel)
    (ref,) = stages(subs, "reference")
    assert ref["scope"] == {"field": 3010224, "fid": 8, "sca": 2}
    assert [i["source_job"] for i in ref["inputs"]] == [20, 21, 22] and counts["held"] == []

    # Once it is official, epoch 4 is differenced against it, and nothing else is.
    subs, _ = loop.plan(snap(settings=BOUND, l2=l2, refs={(3010224, 8): 30},
                             psfs={(8, 2, "science", None): (10, 100)}), [], sel)
    (diff,) = stages(subs, "difference")
    assert diff["scope"]["expid"] == e4[0] and diff["inputs"][-1]["source_job"] == 30


def test_a_fixed_pointings_reference_takes_its_own_rows_and_none_is_built_for_the_fields_it_overlaps():
    k1, k2, k3 = ((expid(p, 1, 1), 8, 8) for p in (1, 2, 3))
    l2 = {k: l2row(7, mjd, job, overlap=(6, 8)) for k, mjd, job in ((k1, 1.0, 20), (k2, 2.0, 21), (k3, 3.0, 22))}
    subs, counts = loop.plan(snap(settings=BOUND, l2=l2), [], SEL)
    (ref,) = stages(subs, "reference")
    assert ref["scope"]["field"] == 7 and [i["source_job"] for i in ref["inputs"]] == [20, 21]
    assert counts["held"] == []


def test_a_reference_takes_overlapping_rows_of_any_sca_scoped_to_the_first_sca_it_serves():
    sel = loop.Selection.parse("F146", "8,9", "all")
    a, b, c = (expid(1, 1, 1), 8, 8), (expid(2, 1, 1), 9, 8), (expid(3, 1, 1), 9, 8)
    l2 = {a: l2row(5, 1.0, 20, overlap=(7,)), b: l2row(7, 2.0, 21), c: l2row(7, 3.0, 22)}
    subs, _ = loop.plan(snap(settings=BOUND, l2=l2, psfs={(8, 8, "science", None): (10, 100),
                                                         (8, 9, "science", None): (11, 101)}), [], sel)
    (ref,) = stages(subs, "reference")
    assert ref["scope"] == {"field": 7, "fid": 8, "sca": 9}
    assert [(i["key"]["sca"], i["source_job"]) for i in ref["inputs"]] == [(8, 20), (9, 21)]


def test_without_the_bound_the_reference_takes_every_row_and_nothing_is_held():
    k1, k3 = (expid(1, 1, 1), 8, 8), (expid(3, 1, 1), 8, 8)
    l2 = {k1: l2row(7, 1.0, 20), k3: l2row(7, 3.0, 22)}
    subs, counts = loop.plan(snap(l2=l2), [stem(5, 1, 1)], SEL, max_intake=0)
    (ref,) = stages(subs, "reference")
    assert [i["source_job"] for i in ref["inputs"]] == [20, 22] and counts["held"] == []


def test_a_missing_psf_submits_one_psf_job_and_no_intake_of_that_sca():
    sel = loop.Selection.parse("F146", "8,9", "all")
    stems = [stem(1, 1, 1), stem(2, 1, 1), stem(1, 1, 1, sca=9), stem(2, 1, 1, sca=9)]
    psfs = {(8, 9, "science", None): (12, 102)}
    subs, _ = loop.plan(snap(psfs=psfs), stems, sel, ids=resolved(*stems))   # SCA 8 lacks its science PSF
    (psf,) = stages(subs, "psf")
    assert psf["scope"] == {"dataset": D, "file": stem(1, 1, 1)}
    assert [(e["product"], e["key"], e["binding"]) for e in psf["expects"]] == [
        ("psfs", {"dataset": D, "fid": 8, "sca": 8, "kind": "science"}, None)]
    assert sorted(s["scope"]["file"] for s in stages(subs, "intake")) == [stem(1, 1, 1, sca=9),
                                                                          stem(2, 1, 1, sca=9)]
    # Neither SCA has a PSF: a job each, and no stem of either is admitted.
    subs, _ = loop.plan(snap(psfs={}), stems, sel, ids=resolved(*stems))
    assert sorted(s["scope"]["file"] for s in stages(subs, "psf")) == [stem(1, 1, 1), stem(1, 1, 1, sca=9)]
    assert stages(subs, "intake") == []


def test_an_official_science_psf_admits_intakes_and_submits_no_psf_job():
    subs, _ = loop.plan(snap(), [stem(1, 1, 1), stem(2, 1, 1)], SEL, ids=resolved(stem(1, 1, 1), stem(2, 1, 1)))
    assert stages(subs, "psf") == []
    assert [s["scope"]["file"] for s in stages(subs, "intake")] == [stem(1, 1, 1), stem(2, 1, 1)]


def test_a_psf_job_of_the_run_leaves_the_intakes_their_exposure_ids():
    done = [{"id": 60, "stage": "psf", "state": "published", "scope": {"dataset": D, "file": stem(1, 1, 1)}}]
    stems = [stem(1, 1, 1), stem(2, 1, 1)]
    subs, _ = loop.plan(snap(jobs=done), stems, SEL, ids=resolved(*stems))
    assert [s["scope"]["expid"] for s in stages(subs, "intake")] == [resolved(s)[name(s)] for s in stems]


def test_a_pending_psf_job_submits_nothing_more():
    pending = [{"id": 60, "stage": "psf", "state": "running", "scope": {"dataset": D, "file": stem(1, 1, 1)}}]
    subs, counts = loop.plan(snap(psfs={}, jobs=pending), [stem(1, 1, 1), stem(2, 1, 1)], SEL)
    assert subs == [] and counts["pending"]["psf"] == 1 and counts["new"] == 2


def test_an_intake_names_the_datasets_gaia_catalog_once_it_is_official():
    named, _ = loop.plan(snap(), [stem(1, 1, 1)], SEL, ids=resolved(stem(1, 1, 1)))
    assert [i for i in stages(named, "intake")[0]["inputs"] if i["product"] == "catalogs"] == [
        {"product": "catalogs", "key": {"dataset": D, "name": "gaia", "version": "DR3"}, "source_job": 12}]
    alone, _ = loop.plan(snap(catalogs={}), [stem(1, 1, 1)], SEL, ids=resolved(stem(1, 1, 1)))
    assert [i["product"] for i in stages(alone, "intake")[0]["inputs"]] == ["psfs"]


def test_a_packet_job_names_every_switched_on_catalog_and_a_missing_one_is_a_usage_error():
    k2 = (expid(2, 1, 1), 8, 8)
    l2 = {k2: l2row(7, 61591.5, 20)}
    base = dict(l2=l2, refs={(7, 8): 30}, diffs={k2: 41}, sources={k2: 42})
    ned = {"key": {"dataset": D, "name": "ned", "version": "36.1"}, "job": 13}
    lvs = {"key": {"dataset": D, "name": "lvs", "version": "20260424"}, "job": 14}
    gaia = {"key": {"dataset": D, "name": "gaia", "version": "DR3"}, "job": 12}
    ss = {"key": {"dataset": D, "name": "ss", "version": "rolling"}, "job": 15}
    on = {**SETTINGS, "packet": {**SETTINGS["packet"], "ned_match": True, "lvs_match": True, "ss_match": True}}
    # all four on and official: named in order, gaia, ned, lvs, ss
    subs, _ = loop.plan(snap(**base, settings=on, catalogs={"gaia": gaia, "lvs": lvs, "ned": ned, "ss": ss}),
                        [], SEL)
    named = [i["key"]["name"] for i in stages(subs, "packet")[0]["inputs"] if i["product"] == "catalogs"]
    assert named == ["gaia", "ned", "lvs", "ss"]
    # ss on but not official: refused like the others
    with pytest.raises(loop.NotFound, match="named ss for the packet stage, and .*ss_match is on"):
        loop.plan(snap(**base, settings=on, catalogs={"gaia": gaia, "lvs": lvs, "ned": ned}), [], SEL)
    # a run whose body predates a switch (resolved before ss existed) has it off: gaia alone named
    older = {**SETTINGS, "packet": {k: v for k, v in SETTINGS["packet"].items() if k != "ss_match"}}
    subs, _ = loop.plan(snap(**base, settings=older, catalogs={"gaia": gaia}), [], SEL)
    named = [i["key"]["name"] for i in stages(subs, "packet")[0]["inputs"] if i["product"] == "catalogs"]
    assert named == ["gaia"]
    # ned on but not official: refused as a usage error, naming the switch
    with pytest.raises(loop.NotFound, match="named ned for the packet stage, and .*ned_match is on"):
        loop.plan(snap(**base, settings=on, catalogs={"gaia": gaia, "lvs": lvs, "ss": ss}), [], SEL)
    # ned and lvs off (the test settings' default): gaia alone, an official ned not named
    subs, _ = loop.plan(snap(**base, catalogs={"gaia": gaia, "ned": ned}), [], SEL)
    named = [i["key"]["name"] for i in stages(subs, "packet")[0]["inputs"] if i["product"] == "catalogs"]
    assert named == ["gaia"]


def test_a_container_that_died_unrecorded_is_rerun_once_and_held_pending(monkeypatch):
    k1 = (expid(1, 1, 1), 8, 8)
    job = {"id": 81, "stage": "difference", "state": "failed", "scope": {"expid": k1[0], "sca": 8, "fid": 8}}
    monkeypatch.setattr(loop, "snapshot",
                        lambda conn, run: snap(l2={k1: l2row(7, 1.0, 20)}, refs={(7, 8): 30}, jobs=[dict(job)]))
    conn, reruns = Rows([(81, "difference", "running", "b-81", None)]), []
    summary = loop.run_pass(lambda: contextlib.nullcontext(conn), 12, SEL, [], lambda item: None,
                            batch=Batch({"b-81": ("FAILED", "Host EC2 (instance i-1) terminated.")}),
                            rerun=lambda j, s: reruns.append((j, s)))
    assert reruns == [(81, "difference")] and summary["rerun"] == [81]
    assert summary["failed"] == [] and summary["pending"]["difference"] == 1
    # The rerun's container dies too: no second rerun, and the job fails the pass.
    conn, reruns = Rows([(81, "difference", "failed", "b-82", "Batch FAILED: Task failed to start")]), []
    summary = loop.run_pass(lambda: contextlib.nullcontext(conn), 12, SEL, [], lambda item: None,
                            batch=Batch({"b-82": ("FAILED", "Task failed to start", "rapid-difference-81-rerun")}),
                            rerun=lambda j, s: reruns.append((j, s)))
    assert reruns == [] and [(f["job"], f["stage"]) for f in summary["failed"]] == [(81, "difference")]


def test_a_job_the_code_failed_is_not_rerun():
    conn = Rows([(83, "difference", "failed", "b-83", "reference PSF: 4 stars, fewer than 10")])
    checked = loop.reconcile(conn, 12, Batch({"b-83": ("FAILED", "Essential container in task exited")}))
    assert checked["rerun"] == [] and checked["ended"] == []


def test_a_pass_submits_at_most_the_cap_in_stage_order_and_defers_the_rest():
    stems = [stem(1, 1, 1), stem(1, 1, 1, sca=9), stem(2, 1, 1)]
    sel = loop.Selection.parse("F146", "8,9", "all")
    psfs = {(8, 8, "science", None): (10, 100), (8, 9, "science", None): (11, 101)}
    subs, counts = loop.plan(snap(psfs=psfs), stems, sel, max_submissions=2, ids=resolved(*stems))
    assert [s["scope"]["file"] for s in subs] == stems[:2] and counts["deferred"] == 1
    assert [e["product"] for e in subs[0]["expects"]] == ["exposures", "l2files"]
    whole, counts = loop.plan(snap(psfs=psfs), stems, sel, ids=resolved(*stems))
    assert len(whole) == 3 and counts["deferred"] == 0


def differences_ready(n: int, in_flight: int, settings: dict = SETTINGS) -> loop.Snapshot:
    """A run with ``in_flight`` differences in Batch (one launched, the rest running), ``n`` more
    official L2 rows of field 7 ready for theirs, and one official source set awaiting its packet."""
    flying = [(expid(1, 1, e), 8, 8) for e in range(1, in_flight + 1)]
    ready = [(expid(2, 1, e), 8, 8) for e in range(1, n + 1)]
    done = (expid(3, 1, 1), 8, 8)
    jobs = [{"id": 500 + i, "stage": "difference", "state": "launched" if i == 0 else "running",
             "scope": {"expid": k[0], "sca": 8, "fid": 8}} for i, k in enumerate(flying)]
    l2 = {k: l2row(7, 1.0 + i, 20 + i) for i, k in enumerate([*flying, *ready, done])}
    return snap(settings=settings, l2=l2, refs={(7, 8): 30}, diffs={done: 41}, sources={done: 41}, jobs=jobs)


def capped(cap: int) -> dict:
    return {**SETTINGS, "batch": {"max_differences_in_flight": cap}}


def test_a_pass_with_n_differences_in_flight_submits_at_most_the_cap_minus_n_more_and_counts_the_rest():
    subs, counts = loop.plan(differences_ready(5, in_flight=2, settings=capped(4)), [], SEL)
    assert [s["scope"]["expid"] for s in stages(subs, "difference")] == [expid(2, 1, 1), expid(2, 1, 2)]
    assert counts["deferred_differences"] == 3 and counts["deferred"] == 0
    # Under the cap with room to spare, every ready difference goes and none is deferred.
    subs, counts = loop.plan(differences_ready(5, in_flight=2, settings=capped(7)), [], SEL)
    assert len(stages(subs, "difference")) == 5 and counts["deferred_differences"] == 0
    with pytest.raises(ValueError, match="max_differences_in_flight"):
        loop.plan(differences_ready(1, in_flight=0, settings=capped(0)), [], SEL)


def test_a_pass_at_the_difference_cap_still_submits_the_other_stages_jobs():
    stems = [stem(4, 1, 1)]
    subs, counts = loop.plan(differences_ready(3, in_flight=2, settings=capped(2)), stems, SEL, ids=resolved(*stems))
    assert counts["submitted"] == {"psf": 0, "intake": 1, "reference": 0, "difference": 0, "packet": 1}
    assert counts["deferred_differences"] == 3


def test_a_run_whose_settings_lack_the_difference_cap_behaves_as_at_the_default():
    assert "batch" not in SETTINGS
    n = loop.DIFFERENCES_IN_FLIGHT
    lacking, _ = loop.plan(differences_ready(n + 2, in_flight=1), [], SEL)
    default, counts = loop.plan(differences_ready(n + 2, in_flight=1, settings=capped(n)), [], SEL)
    assert lacking == default and len(stages(default, "difference")) == n - 1
    assert counts["deferred_differences"] == 3


def test_the_shipped_difference_cap_is_the_default_a_run_without_the_key_gets():
    shipped = tomllib.loads(cli._SHIPPED_SETTINGS.read_text())
    assert shipped["batch"]["max_differences_in_flight"] == loop.DIFFERENCES_IN_FLIGHT


def test_passes_select_the_surveys_passes_in_stems_and_rows_and_default_to_all():
    sel = loop.Selection.parse("F146", "8", "all", "1,3")
    stems = [stem(1, 1, 1), stem(2, 1, 1), stem(3, 1, 1)]
    assert [s for s in stems if sel.admits_stem(s)] == [stem(1, 1, 1), stem(3, 1, 1)]
    assert [p for p in (1, 2, 3) if sel.admits_row(stem(p, 1, 1), 8, 8, {8})] == [1, 3]
    subs, _ = loop.plan(snap(), stems, sel, ids=resolved(*stems))
    assert [s["scope"]["file"] for s in stages(subs, "intake")] == [stem(1, 1, 1), stem(3, 1, 1)]
    assert sel.summary()["passes"] == [1, 3] and SEL.passes is None and SEL.summary()["passes"] == "all"


def test_passes_pointings_and_programs_select_a_row_by_its_intake_stem_and_a_stemless_row_only_when_none_is_set():
    """An imported row has no intake stem: it answers no pass, pointing or exposure term."""
    by_pass = loop.Selection.parse("F146", "8", "all", "2")
    by_pointing = loop.Selection.parse("F146", "8", "001_0002")
    by_program = loop.Selection.parse("F146", "8", "all", programs="1049")
    row = {(expid(2, 1, 2), 8, 8): l2row(7, 1.0, 20, program=1049, stem=stem(2, 1, 2, program=1049)),
           (expid(3, 1, 1), 8, 8): l2row(7, 2.0, 21, program=1018, stem=stem(3, 1, 1, program=1018)),
           (expid(9, 9, 9), 8, 8): l2row(7, 3.0, 22, program=1049)}                 # imported: no stem
    for sel, chosen in ((by_pass, [20]), (by_pointing, [20]), (by_program, [20, 22]), (SEL, [20, 21, 22])):
        subs, _ = loop.plan(snap(l2=row, refs={(7, 8): 30}), [], sel)
        assert sorted(d["inputs"][0]["source_job"] for d in stages(subs, "difference")) == chosen, sel
    assert not by_pass.admits_row(None, 8, 8, {8}) and SEL.admits_row(None, 8, 8, {8})
    assert not loop.Selection.parse("F146", "8", "all", exposures="r00342").admits_row(None, 8, 8, {8})
    assert by_program.admits_row(None, 8, 8, {8}, 1049) and not by_program.admits_row(None, 8, 8, {8}, None)


def test_the_18_stems_of_one_exposure_get_one_scope_expid_and_exactly_one_exposures_expectation():
    stems = [stem(1, 1, 1, sca=s) for s in range(1, 19)]
    sel = loop.Selection.parse("F146", ",".join(str(s) for s in range(1, 19)), "all")
    psfs = {(8, s, "science", None): (10 + s, 100 + s) for s in range(1, 19)}
    ids = resolved(*stems)
    assert list(ids) == [name(stems[0])]                                     # one name for the 18
    subs, _ = loop.plan(snap(psfs=psfs), stems, sel, ids=ids)
    intakes = stages(subs, "intake")
    assert len(intakes) == 18 and {s["scope"]["expid"] for s in intakes} == {expid(1, 1, 1)}
    assert sum(any(e["product"] == "exposures" for e in s["expects"]) for s in intakes) == 1
    assert {tuple(e["key"]["expid"] for e in s["expects"]) for s in intakes} == {(expid(1, 1, 1),)} | {
        (expid(1, 1, 1), expid(1, 1, 1))}
    # The exposure claimed by a pending intake, or held, gets no second expectation.
    pending = [{"id": 50, "stage": "intake", "state": "running",
                "scope": {"dataset": D, "file": stems[0], "expid": expid(1, 1, 1)}}]
    subs, _ = loop.plan(snap(psfs=psfs, jobs=pending), stems, sel, ids=ids)
    assert not any(e["product"] == "exposures" for s in stages(subs, "intake") for e in s["expects"])


def test_two_stems_that_pack_to_one_old_expid_get_two_names_two_ids_and_two_exposures_expectations():
    """Program 1043's plan 01 and plan 02 of one pass, observation, visit and exposure (MAST, 2026-11-14)."""
    plan_1, plan_2 = "r0104301001001001001_0001_wfi08_f146", "r0104302001001001001_0001_wfi08_f146"
    assert name(plan_1) != name(plan_2)
    ids = {name(plan_1): 501, name(plan_2): 502}
    subs, _ = loop.plan(snap(), [plan_1, plan_2], SEL, ids=ids)
    intakes = stages(subs, "intake")
    assert [s["scope"]["expid"] for s in intakes] == [501, 502]
    assert [e["key"] for s in intakes for e in s["expects"] if e["product"] == "exposures"] == [
        {"dataset": D, "expid": 501}, {"dataset": D, "expid": 502}]


def test_a_readers_name_function_is_the_only_thing_a_naming_change_touches(monkeypatch):
    """Under another one-to-one naming (``stem_ids``' name mapped, the ``--exposures`` prefixes with it, every
    id the mapping's) the plan's submissions and the selection are the same but for the names."""
    stems = [stem(1, 1, 1), stem(1, 1, 1, sca=9), stem(2, 3, 1), stem(2, 4, 1)]
    sel = loop.Selection.parse("F146", "8,9", "all", "1,2", exposures="r0034201001,r0034201002001004003")
    world = dict(psfs={(8, 8, "science", None): (10, 100), (8, 9, "science", None): (11, 101)}, refs={(7, 8): 30},
                 l2={(expid(1, 1, 1), 8, 8): l2row(7, 1.0, 20, stem=stem(1, 1, 1)),
                     (expid(2, 3, 1), 8, 8): l2row(7, 2.0, 21, stem=stem(2, 3, 1)),
                     (expid(2, 4, 1), 8, 8): l2row(7, 3.0, 22, stem=stem(2, 4, 1))})
    before = loop.plan(snap(**world), stems, sel, ids=resolved(*stems))
    stems_before = [sel.admits_stem(s) for s in stems]
    rows_before = [sel.admits_row(r["stem"], 8, 8, {8}) for r in world["l2"].values()]

    digits = str.maketrans("0123456789", "9876543210")
    original = loop.stem_ids

    def rename(exposure: str) -> str:
        return "x/" + exposure.translate(digits)

    def renamed(stem):
        ids = original(stem)
        return None if ids is None else {**ids, "name": rename(ids["name"])}

    rekeyed = {rename(n): e for n, e in resolved(*stems).items()}
    monkeypatch.setattr(loop, "stem_ids", renamed)
    renamed_sel = dataclasses.replace(sel, exposures=tuple(sorted(rename(p) for p in sel.exposures)))
    after = loop.plan(snap(**world), stems, renamed_sel, ids=rekeyed)
    stems_after = [renamed_sel.admits_stem(s) for s in stems]
    rows_after = [renamed_sel.admits_row(r["stem"], 8, 8, {8}) for r in world["l2"].values()]
    assert after == before
    assert {s["scope"]["expid"] for s in stages(after[0], "intake")} == {expid(1, 1, 1), expid(2, 3, 1)}
    assert [a and rename(a["name"]) for a in stems_before] == [a and a["name"] for a in stems_after]
    assert [a and {k: v for k, v in a.items() if k != "name"} for a in stems_before] == [
        a and {k: v for k, v in a.items() if k != "name"} for a in stems_after]
    assert rows_after == rows_before == [True, True, False]


class Polled(Rows):
    """A fake connection whose jobs ``SELECT`` returns the next of ``snapshots`` each check."""

    def __init__(self, snapshots):
        super().__init__(snapshots[0])
        self.snapshots, self.reads = snapshots, 0

    def fetchall(self):
        self.reads += 1
        return self.snapshots[min(self.reads - 1, len(self.snapshots) - 1)]


def test_job_wait_returns_once_every_job_is_published_or_failed():
    conn = Polled([[(1, 12, "running"), (2, 12, "launched")], [(1, 12, "published"), (2, 12, "failed")]])
    slept = []
    result = loop.wait(lambda: contextlib.nullcontext(conn), [1, 2], None, timeout=600, interval=5,
                       sleep=slept.append, clock=lambda: 0.0)
    assert result["ended"] and result["states"] == {1: "published", 2: "failed"} and slept == [5]


def test_job_wait_holds_a_failed_row_under_batchs_retry_and_gives_up_at_the_timeout(monkeypatch):
    monkeypatch.setattr(loop, "reconcile", lambda conn, run, client, *a: {"retrying": [3]})
    conn = Polled([[(3, 12, "failed")]])
    ticks = iter([0.0, 0.0, 30.0, 61.0])
    result = loop.wait(lambda: contextlib.nullcontext(conn), [3], Batch({}), timeout=60, interval=30,
                       sleep=lambda s: None, clock=lambda: next(ticks))
    assert not result["ended"] and result["states"] == {3: "failed"}


class Waited(Rows):
    """A fake connection holding one job of run 12, and whether that run is live."""

    def __init__(self, state, refusal, live):
        super().__init__([(1, 12, state)])
        self.refusal, self.live = refusal, live

    def cursor(self, **kw):
        return self

    def fetchall(self):
        if "FROM official" in self.sql:
            return [{"?column?": 1}] if self.live else []
        return [{"id": 1, "run": 12, "refusal": self.refusal}] if "refusal" in self.sql else self.rows


UNBOUND = "run 12 is not live for its survey and dataset"


@pytest.mark.parametrize("state, refusal, live, code", [
    pytest.param("published", None, True, ExitCode.SUCCESS, id="published and bound"),
    pytest.param("published", "job 1 loaded no sources rows", True, ExitCode.FAILURE, id="refused, run live"),
    pytest.param("published", UNBOUND, False, ExitCode.SUCCESS, id="unbound, run not live"),
    pytest.param("published", "job 1 loaded no sources rows", False, ExitCode.FAILURE, id="refused, run not live"),
    pytest.param("failed", "MissingReference: x", True, ExitCode.FAILURE, id="failed"),
    pytest.param("running", None, True, ExitCode.INCOMPLETE, id="pending at the timeout")])
def test_job_wait_exits_by_the_accounts_rule_and_prints_the_states_alone(
        monkeypatch, capsys, state, refusal, live, code):
    monkeypatch.setattr(cli, "connect", lambda **kw: contextlib.nullcontext(Waited(state, refusal, live)))
    monkeypatch.setattr(cli.launch, "batch_client", lambda: None)
    assert cli.main(["job", "wait", "--job", "1", "--timeout", "0"]) == code
    out, err = capsys.readouterr()
    printed = json.loads(out)
    assert printed.keys() == {"states", "ended", "seconds"} and printed["states"] == {"1": state}
    assert ("job 1 " in err) == (code == ExitCode.FAILURE) and (code != ExitCode.FAILURE or refusal in err)


def test_job_wait_names_a_job_that_does_not_exist():
    conn = Polled([[(1, 12, "published")]])
    try:
        loop.wait(lambda: contextlib.nullcontext(conn), [1, 9], None, timeout=60)
    except LookupError as exc:
        assert "9" in str(exc)
    else:
        raise AssertionError("no LookupError")


def test_a_pass_reports_the_gates_held_sets_when_given(monkeypatch):
    held = [{"job": 5, "metric": "core_fraction", "value": 0.04}]
    monkeypatch.setattr(loop, "snapshot", lambda conn, run: snap())
    summary = loop.run_pass(lambda: contextlib.nullcontext(None), 12, SEL, [], lambda item: None,
                            unsent_sets=lambda: [{**held[0], "send": False}])
    assert summary["held_sets"] == held and summary["sets_unsent"] == []
    assert "held_sets" not in loop.run_pass(lambda: contextlib.nullcontext(None), 12, SEL, [],
                                            lambda item: None)


def test_a_batch_loop_sends_nothing_and_drains_with_a_set_unsent(monkeypatch, capsys):
    """The sweep is ``rapidpipe publish``'s: a pass makes no producer, asks the gate nothing, and an
    unstamped set neither keeps the loop from draining nor fails it."""
    k1 = (expid(1, 1, 1), 8, 8)
    done = snap(published_stems={stem(1, 1, 1)}, l2={k1: l2row(7, 1.0, 20, stem=stem(1, 1, 1))}, refs={(7, 8): 30},
                diffs={k1: 41}, sources={k1: 41}, packets={k1: 90})

    def refuse(*a, **kw):
        raise AssertionError("the loop reached for the topic or the gate")

    patch = monkeypatch.setattr
    patch(loop, "snapshot", lambda conn, run: done)
    patch(cli, "connect", lambda **kw: contextlib.nullcontext(None))
    patch(cli.foundation, "run_show", lambda conn, run: {"settings": SETTINGS})
    patch(cli.storage, "s3_client", lambda unsigned=False: Pages([stem(1, 1, 1) + "_cal.asdf"]))
    patch(cli.launch, "batch_client", lambda: Batch({}))
    patch(loop, "reconcile", lambda conn, run, client, *a: {"retrying": []})
    patch(loop.attempts, "run_entries", lambda conn, run: [])
    for name in ("unpublished_sets", "settling_sets", "late_sets", "endpoint", "producer", "publish"):
        patch(cli.publish_kafka, name, refuse)
    patch(cli.gate, "decide", refuse)
    patch(cli.gate, "decide_all", refuse)
    code = cli.main(["loop", "--run", "12", "--filters", "F146", "--scas", "8", "--pointings", "001_0001",
                     "--job-definition", "jd", "--interval", "0"])
    line = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert code == ExitCode.SUCCESS and line["drained"]
    assert not {"sets_unsent", "held_sets", "sets_waiting", "sets_produced", "send_error"} & set(line)


SPOT = {"queue": "spot-q", "backlog": 2, "hedge_factor": 3.0}
ON_SPOT = {"jobQueue": "arn:aws:batch:r:1:job-queue/spot-q"}


def test_a_stages_backlog_goes_to_spot_and_its_last_wave_to_the_prompt_queue():
    stems = [stem(p, 1, 1) for p in range(1, 6)]
    subs, _ = loop.plan(snap(settings={**SETTINGS, "batch": {"spot": SPOT}}), stems, SEL, ids=resolved(*stems))
    assert [s.get("queue") for s in stages(subs, "intake")] == ["spot-q", "spot-q", "spot-q", None, None]
    subs, _ = loop.plan(snap(), stems, SEL, ids=resolved(*stems))
    assert not any("queue" in s for s in subs)


def test_the_jobs_a_pass_puts_off_count_in_the_backlog_so_a_full_lane_is_refilled_on_spot():
    stems = [stem(p, 1, 1) for p in range(1, 6)]
    given = snap(settings={**SETTINGS, "batch": {"spot": SPOT}})
    for how in ({"max_submissions": 1}, {"max_intake": 1}):
        subs, _ = loop.plan(given, stems, SEL, ids=resolved(*stems), **how)
        assert [s.get("queue") for s in subs] == ["spot-q"], how
        subs, _ = loop.plan(given, stems[:2], SEL, ids=resolved(*stems), **how)
        assert [s.get("queue") for s in subs] == [None], how


def test_a_refusal_for_coverage_on_spot_is_an_answer_and_is_not_rerun():
    conn = Rows([(84, "reference", "failed", "b-84", "CommandExit: measured coverage 0.3764 < 0.4")])
    checked = loop.reconcile(conn, 12, Batch({"b-84": ("FAILED", "x", "rapid-reference-84", ON_SPOT)}), SPOT)
    assert checked["rerun"] == []


def test_a_spot_job_that_ended_unpublished_for_any_reason_is_rerun_and_a_reclaim_counted():
    conn = Rows([(84, "difference", "failed", "b-84", "reference PSF: 4 stars, fewer than 10"),
                 (85, "intake", "running", "b-85", None)])
    checked = loop.reconcile(conn, 12, Batch({
        "b-84": ("FAILED", "Essential container in task exited", "rapid-difference-84", ON_SPOT),
        "b-85": ("FAILED", "Host EC2 (instance i-1) terminated.", "rapid-intake-85", ON_SPOT)}), SPOT)
    assert [r["job"] for r in checked["rerun"]] == [84, 85] and checked["reclaims"] == 1
    # The rerun, on the prompt queue, is not rerun again whatever it dies of.
    conn = Rows([(84, "difference", "failed", "b-86", "reference PSF: 4 stars, fewer than 10")])
    checked = loop.reconcile(conn, 12, Batch({"b-86": ("FAILED", "x", "rapid-difference-84-rerun")}), SPOT)
    assert checked["rerun"] == []


def test_a_spot_straggler_past_the_factor_is_terminated_and_rerun_and_one_inside_it_is_not():
    now = 10_000.0
    conn = Rows([(87, "intake", "running", "b-87", None), (88, "intake", "launched", "b-88", None),
                 (89, "intake", "running", "b-89", None)])
    batch = Batch({"b-87": ("RUNNING", "", "rapid-intake-87", {**ON_SPOT, "startedAt": (now - 400) * 1000}),
                   "b-88": ("RUNNABLE", "", "rapid-intake-88", {**ON_SPOT, "createdAt": (now - 100) * 1000}),
                   "b-89": ("RUNNING", "", "rapid-intake-89", {"startedAt": (now - 400) * 1000})})
    checked = loop.reconcile(conn, 12, batch, SPOT, {"intake": 100.0}, clock=lambda: now)
    assert [t[0] for t in batch.terminated] == ["b-87"] and "hedge" in batch.terminated[0][1]
    assert [h["job"] for h in checked["hedged"]] == [87] and [r["job"] for r in checked["rerun"]] == [87]
    assert loop.reconcile(Rows([(87, "intake", "running", "b-87", None)]), 12, Batch({}), SPOT, None)["hedged"] == []


@pytest.mark.parametrize("whose", ["the run's", "the caller's"])
def test_a_pass_reports_its_submissions_by_queue(monkeypatch, whose):
    one = {"queue": "spot-q", "backlog": 1}
    runs = {**SETTINGS, "batch": {"spot": one}} if whose == "the run's" else SETTINGS
    monkeypatch.setattr(loop, "snapshot", lambda conn, run: snap(settings=runs))
    monkeypatch.setattr(loop, "exposure_ids", lambda conn, dataset, names: resolved(*(stem(p, 1, 1) for p in (1, 2, 3))))
    ids = iter(range(500, 600))
    summary = loop.run_pass(lambda: contextlib.nullcontext(None), 12, SEL, [stem(p, 1, 1) for p in (1, 2, 3)],
                            lambda item: next(ids), spot=None if whose == "the run's" else one)
    assert summary["queues"] == {"spot-q": [500, 501], "prompt": [502]}


def test_a_passs_submissions_share_one_connection_and_the_loops_batch_client(monkeypatch):
    """A connection opened per submission (its login read from SSM and Secrets Manager) and a new Batch
    client per submission were most of a submission's time; a pass's submissions use one of each."""
    stems = [stem(p, 1, 1) for p in (1, 2, 3)]
    batch, conns, clients = Batch({}), [], []
    monkeypatch.setattr(loop, "snapshot", lambda conn, run: snap())
    monkeypatch.setattr(loop, "exposure_ids", lambda conn, dataset, names: resolved(*stems))
    monkeypatch.setattr(cli, "connect", lambda **kw: contextlib.nullcontext(object()))
    monkeypatch.setattr(cli.foundation, "run_show", lambda conn, run: {"settings": SETTINGS})
    monkeypatch.setattr(cli.foundation, "create_job", lambda conn, run, stage, *a: conns.append(conn) or 91)
    monkeypatch.setattr(cli.launch, "submit",
                        lambda *a, conn, client=None, **kw: conns.append(conn) or clients.append(client) or "b-91")
    monkeypatch.setattr(cli.launch, "job_environment", lambda settings: {})
    monkeypatch.setattr(cli.storage, "s3_client", lambda unsigned=False: Pages([s + "_cal.asdf" for s in stems]))
    monkeypatch.setattr(cli.launch, "batch_client", lambda: batch)
    monkeypatch.setattr(loop, "reconcile", lambda conn, run, client, *a: {"retrying": []})
    monkeypatch.setattr(loop.attempts, "run_entries", lambda conn, run: [])
    cli.main(["loop", "--run", "12", "--filters", "F146", "--scas", "8", "--job-definition", "jd", "--once"])
    assert len(conns) == 6 and len({id(c) for c in conns}) == 1
    assert clients == [batch] * 3



# --- several submissions at a time ---

def _eight(monkeypatch) -> list[str]:
    """A pass of eight intakes, its stems returned in the plan's order."""
    stems = [stem(p, 1, 1) for p in range(1, 9)]
    monkeypatch.setattr(loop, "snapshot", lambda conn, run: snap())
    monkeypatch.setattr(loop, "exposure_ids", lambda conn, dataset, names: resolved(*stems))
    return stems


def _pass(stems: list[str], submit, **how) -> dict:
    return loop.run_pass(lambda: contextlib.nullcontext(None), 12, SEL, stems, submit, **how)


def test_four_at_a_time_eight_submissions_take_two_answers_and_are_returned_in_the_plans_order(monkeypatch):
    stems = _eight(monkeypatch)
    four = threading.Barrier(4, timeout=10)         # Batch answers only once four submissions wait on it

    def submit(item: dict) -> int:
        n = stems.index(item["scope"]["file"])
        four.wait()
        time.sleep(0.02 * (3 - n % 4))              # the first planned of each four is answered last
        return 500 + n
    summary = _pass(stems, submit, at_once=4)
    assert summary["queues"] == {"prompt": list(range(500, 508))} and summary["submitted"]["intake"] == 8


def test_a_submission_that_fails_leaves_the_others_to_be_made_and_its_error_ends_the_pass(monkeypatch):
    stems, made = _eight(monkeypatch), []

    def submit(item: dict) -> int:
        if item["scope"]["file"] == stems[2]:
            raise RuntimeError("Batch: no")
        made.append(item["scope"]["file"])
        return 0
    with pytest.raises(RuntimeError, match="Batch: no"):
        _pass(stems, submit, at_once=4)
    assert sorted(made) == sorted(s for s in stems if s != stems[2])


@pytest.mark.parametrize("at_once", [1, 2])
def test_a_pass_whose_every_submission_fails_begins_no_more_once_as_many_as_it_makes_at_a_time_have(monkeypatch, at_once):
    stems, asked = _eight(monkeypatch), []

    def submit(item: dict) -> int:
        asked.append(item)
        raise RuntimeError("Batch: no")
    with pytest.raises(RuntimeError, match="Batch: no"):
        _pass(stems, submit, at_once=at_once)
    assert at_once <= len(asked) <= 2 * at_once - 1         # those in flight when the last of them failed


def test_a_drain_raised_midway_stops_the_submissions_not_begun(monkeypatch):
    stems, asked, made = _eight(monkeypatch), threading.Event(), []
    two = threading.Barrier(2, action=asked.set, timeout=10)        # the request comes with two in flight

    def submit(item: dict) -> int:
        two.wait()
        made.append(item)
        return len(made)
    summary = _pass(stems, submit, at_once=2, draining=asked.is_set)
    assert len(made) == 2 and summary["submitted"]["intake"] == 2 and summary["left"]["intake"] == 6


def test_one_at_a_time_a_pass_submits_in_its_own_thread_in_the_plans_order(monkeypatch):
    stems, seen = _eight(monkeypatch), []
    _pass(stems, lambda item: seen.append((threading.current_thread(), item["scope"]["file"])))
    assert seen == [(threading.current_thread(), s) for s in stems]


def test_each_thread_has_a_connection_of_its_own_kept_until_an_error_and_all_are_closed():
    opened, closed = [], []

    @contextlib.contextmanager
    def connect():
        opened.append(object())
        mine = opened[-1]
        yield mine
        closed.append(mine)
    with loop.own_connections(connect) as own:
        def use() -> object:
            with own() as conn:
                return conn
        here = use()
        assert use() is here
        with ThreadPoolExecutor(1) as other:
            assert other.submit(use).result() is not here
        with pytest.raises(RuntimeError), own():
            raise RuntimeError("the connection was lost")
        assert use() is not here and not closed
    assert len(opened) == 3 and set(closed) == set(opened)


def test_a_run_makes_one_submission_at_a_time_unless_it_says_otherwise():
    shipped = tomllib.loads(cli._SHIPPED_SETTINGS.read_text())
    assert loop.submissions_at_once({}) == loop.submissions_at_once(shipped) == 1
    assert loop.submissions_at_once({"batch": {"submissions_at_once": 8}}) == 8
    with pytest.raises(ValueError, match="submissions_at_once"):
        loop.submissions_at_once({"batch": {"submissions_at_once": 0}})


OU = "openuniverse"


def ou(pointing: int, sca: int = 10, band: str = "H158") -> str:
    return f"roman_tds_{band}_{pointing}_wfi{sca:02d}"


def test_an_openuniverse_listing_pages_the_selected_filters_and_keeps_simple_stems():
    keys = [f"H158/1012/{ou(1012)}_simple.asdf", f"H158/1012/{ou(1012, 4)}_simple.asdf",
            f"H158/1012/{ou(1012)}_thumb.png", f"R062/1000/{ou(1000, band='R062')}_simple.asdf"]
    client = Pages(keys)
    sel = loop.Selection.parse("F158", "10", "all", reader=OU)
    assert sorted(loop.list_stems(client, "s3://bucket/l2/", sel)) == [ou(1012, 4), ou(1012)]
    assert client.listed == ["l2/H158/"]


def test_an_openuniverse_pointing_is_the_sequence_row_in_stems_and_rows():
    sel = loop.Selection.parse("F158", "10", "1012,2034", reader=OU)
    stems = [ou(1012), ou(2034), ou(3000), ou(1012, 4), stem(1, 1, 1, sca=10)]
    ids = resolved(*stems)
    subs, counts = loop.plan(snap(fids={"H158": 2}, psfs={(2, 10, "science", None): (10, 100)}), stems, sel, ids=ids)
    intake = stages(subs, "intake")
    assert [s["scope"]["file"] for s in intake] == [ou(1012), ou(2034)] and counts["admitted"] == 2
    assert name(ou(1012)) == "roman_tds_H158_1012" == name(ou(1012, 4))
    assert intake[0]["expects"][1]["key"] == {"dataset": D, "expid": ids[name(ou(1012))], "sca": 10, "fid": 2}
    assert sel.admits_row(ou(2034), 10, 2, {2}) and not sel.admits_row(ou(3000), 10, 2, {2})
    assert sel.summary()["pointings"] == [1012, 2034]


def test_an_openuniverse_selection_with_passes_is_refused():
    with pytest.raises(ValueError, match="no passes"):
        loop.Selection.parse("F158", "10", "all", "1,2", reader=OU)


def test_an_openuniverse_stem_without_its_psf_gets_one_psf_job():
    sel = loop.Selection.parse("F158", "10", "all", reader=OU)
    subs, _ = loop.plan(snap(fids={"H158": 2}, psfs={}), [ou(1012), ou(2034)], sel)
    (psf,) = stages(subs, "psf")
    assert psf["scope"] == {"dataset": D, "file": ou(1012)} and stages(subs, "intake") == []
    assert psf["expects"][0]["key"] == {"dataset": D, "fid": 2, "sca": 10, "kind": "science"}
    pending = [{"id": 60, "stage": "psf", "state": "running", "scope": {"dataset": D, "file": ou(1012)}}]
    subs, _ = loop.plan(snap(fids={"H158": 2}, psfs={}, jobs=pending), [ou(1012), ou(2034)], sel)
    assert subs == []


RTS = "rimtimsim"


def rts(exposure: int, band: str = "F213", sca: int = 2) -> str:
    return f"rimtimsim_WFI_{band}_SCA{sca:02d}_{exposure:09d}_lite"


def test_a_rimtimsim_listing_pages_the_root_and_keeps_the_selected_filters_lite_stems():
    keys = [rts(411) + ".fits.gz", rts(827) + ".fits.gz", rts(203, "F087") + ".fits.gz",
            rts(411) + ".fits", "_manifest.json"]
    client = Pages(keys)
    sel = loop.Selection.parse("F213", "2", "all", reader=RTS)
    assert sorted(loop.list_stems(client, "s3://bucket/l2/", sel)) == [rts(411), rts(827)]
    assert client.listed == ["l2/"]


def test_a_rimtimsim_pointing_is_the_exposure_number_in_stems_and_rows():
    sel = loop.Selection.parse("F213", "2", "411,827", reader=RTS)
    stems = [rts(411), rts(827), rts(1243), rts(411, sca=3), ou(411, 2, "K213"), stem(1, 1, 1, sca=2)]
    ids = resolved(*stems)
    subs, counts = loop.plan(snap(fids={"K213": 4}, psfs={(4, 2, "science", None): (10, 100)}), stems, sel, ids=ids)
    intake = stages(subs, "intake")
    assert [s["scope"]["file"] for s in intake] == [rts(411), rts(827)] and counts["admitted"] == 2
    assert name(rts(411)) == "rimtimsim_WFI_F213_000000411" == name(rts(411, sca=3))
    assert intake[0]["expects"][1]["key"] == {"dataset": D, "expid": ids[name(rts(411))], "sca": 2, "fid": 4}
    assert sel.admits_row(rts(827), 2, 4, {4}) and not sel.admits_row(rts(1243), 2, 4, {4})
    with pytest.raises(ValueError, match="no passes"):
        loop.Selection.parse("F213", "2", "all", "1", reader=RTS)


def test_a_socsims_lite_listing_keeps_the_lite_stems_of_the_soc_observations():
    keys = [stem(1, 1, 1) + "_cal_lite.fits.gz", stem(2, 1, 1) + "_cal_lite.fits.gz",
            stem(2, 1, 1) + "_cal.asdf", "_manifest.json"]
    sel = loop.Selection.parse("F146", "8", "all", reader="socsims-lite")
    assert loop.list_stems(Pages(keys), "s3://bucket/l2/", sel) == [stem(1, 1, 1), stem(2, 1, 1)]


def test_exposures_admit_a_stem_or_row_whose_name_starts_with_a_prefix_and_no_other():
    """Pass 1 of r00342 whole, and pass 2 observation 4 visit 3: stretches of the SOC hierarchy,
    each a name prefix with the program and plan in it."""
    sel = loop.Selection.parse("F146", "8", "all", "1,2", exposures="r0034201001,r0034201002001004003")
    stems = [stem(1, 7, 1), stem(2, 3, 1), stem(2, 4, 1), stem(3, 3, 1), stem(2, 3, 1, program=1049)]
    assert [s for s in stems if sel.admits_stem(s)] == [stem(1, 7, 1), stem(2, 3, 1)]
    assert sel.admits_row(stem(2, 3, 1), 8, 8, {8}) and not sel.admits_row(stem(2, 4, 1), 8, 8, {8})
    assert not sel.admits_row(stem(1, 7, 1), 9, 8, {8})                      # with the other terms
    assert not sel.admits_row(stem(2, 3, 1, program=1049), 8, 8, {8})        # the program is in the name
    assert sel.summary()["exposures"] == ["r0034201001", "r0034201002001004003"]
    assert SEL.summary()["exposures"] == "all"
    whole = loop.Selection.parse("F146", "8,9", "all", exposures="r0034201001001004001_0001")
    assert whole.admits_stem(stem(1, 1, 1)) and whole.admits_stem(stem(1, 1, 1, sca=9))
    assert not whole.admits_stem(stem(1, 1, 2))
    with pytest.raises(ValueError, match="prefix"):
        loop.Selection.parse("F146", "8", "all", exposures=" , ")


# Coverage selection (``[reference.selection] selection_type = "coverage"``): frames placed on the
# sky, their fields and overlapfields from the tessellation.

THIN_MOSAIC = {"naxis1": 9100, "naxis2": 9100, "cdelt1": -0.000030555555556, "cdelt2": 0.000030555555556,
               "rotation": 0.0, "ra_center": "", "dec_center": ""}
COVERAGE = {"selection_type": "coverage", "min_frames": 2, "max_frames": 50, "min_coverage_depth": 1,
            "min_coverage_fraction": 0.5, "max_coverage_depth": 4, "max_coverage_fraction": 1.0,
            "coverage_estimate_tolerance": 0.05}
PIX = 0.11 / 3600.0


def covering(**selection) -> dict:
    return {**SETTINGS, "reference": {"selection": {**COVERAGE, **selection}, "mosaic": THIN_MOSAIC}}


def sky_row(ra: float, dec: float, mjd: float, job: int, size: float = 0.05) -> dict:
    """An official L2 row of a square ``size``-degree frame centred on ``(ra, dec)``, as intake writes it."""
    from rapidpipe.products.coverage import make_refimage_wcs
    from rapidpipe.products.spatial import overlapping_fields, tessellation_field
    n = int(size / PIX)
    w = make_refimage_wcs(ra % 360.0, dec, n, n, -PIX, PIX, 0.0)
    sky = w.pixel_to_world([-0.5, n - 0.5, n - 0.5, -0.5], [-0.5, -0.5, n - 0.5, n - 0.5])
    field = tessellation_field(ra % 360.0, dec)
    return {"field": field, "mjdobs": mjd, "job": job, "ra0": ra % 360.0, "dec0": dec,
            "overlapfields": overlapping_fields(ra % 360.0, dec, *w.wcs.crpix, -PIX, 0.0, 0.0, PIX, n, n, field=field),
            "corners": (list(sky.ra.deg), list(sky.dec.deg)), "program": 342}


FIELD = 3034797                               # centred on (150.0293, 2.01472); its tile is 0.088 x 0.075 deg
CENTRE = (150.0293, 2.01472)


def references(subs: list[dict], field: int = FIELD) -> list[dict]:
    return [s for s in stages(subs, "reference") if s["scope"]["field"] == field]


def test_coverage_takes_a_row_under_a_neighbouring_tile_of_the_footprint_and_nframes_does_not():
    ra, dec = CENTRE
    own, beside = (expid(1, 1, 2), 8, 8), (expid(1, 1, 1), 8, 8)
    l2 = {own: sky_row(ra, dec, 1.0, 20), beside: sky_row(ra + 0.1, dec, 1.0, 21)}
    assert l2[own]["field"] == FIELD and FIELD not in l2[beside]["overlapfields"]
    subs, counts = loop.plan(snap(settings=covering(min_coverage_fraction=0.01), l2=l2), [], SEL)
    (ref,) = references(subs)
    # Same mjdobs: the nearer frame first, though its key is the higher.
    assert [i["source_job"] for i in ref["inputs"]] == [20, 21] and counts["held"] == []

    nframes = {**SETTINGS, "reference": {"selection": {"min_frames": 1}}}
    (ref,) = references(loop.plan(snap(settings=nframes, l2=l2), [], SEL)[0])
    assert [i["source_job"] for i in ref["inputs"]] == [20]


def test_coverage_walks_rows_in_mjdobs_then_distance_then_key_order_and_stops_at_max_frames():
    ra, dec = CENTRE
    l2 = {(expid(1, 1, 3), 8, 8): sky_row(ra + 0.05, dec, 2.0, 22),
          (expid(1, 1, 2), 8, 8): sky_row(ra - 0.02, dec, 2.0, 21),
          (expid(1, 1, 4), 8, 8): sky_row(ra + 0.02, dec, 2.0, 24),      # ties 21 on distance: the key decides
          (expid(1, 1, 1), 8, 8): sky_row(ra + 0.1, dec, 1.0, 20)}
    subs, _ = loop.plan(snap(settings=covering(min_coverage_fraction=0.01), l2=l2), [], SEL)
    (ref,) = references(subs)
    assert [i["source_job"] for i in ref["inputs"]] == [20, 21, 24, 22]
    subs, _ = loop.plan(snap(settings=covering(min_coverage_fraction=0.01, max_frames=2), l2=l2), [], SEL)
    (ref,) = references(subs)
    assert [i["source_job"] for i in ref["inputs"]] == [20, 21]


@pytest.mark.parametrize("bound", [None, 2.5])
def test_a_field_short_of_coverage_is_held_with_or_without_a_bound_and_planned_once_a_frame_lifts_it(bound):
    ra, dec = CENTRE
    settings = covering(**({} if bound is None else {"before_mjd": bound}))
    small, large, later = (expid(1, 1, 1), 8, 8), (expid(2, 1, 1), 8, 8), (expid(3, 1, 1), 8, 8)
    l2 = {small: sky_row(ra, dec, 1.0, 20), later: sky_row(ra, dec, 3.0, 22)}
    listed = [stem(1, 1, 1), stem(3, 1, 1)]
    subs, counts = loop.plan(snap(settings=settings, l2=l2, published_stems=set(listed)), listed, SEL)
    assert references(subs) == [] and counts["new"] == 0 and not any(counts["pending"].values())
    (held,) = [h for h in counts["held"] if h["field"] == FIELD]
    assert held["reason"].startswith("estimated coverage 0.0") and "< 0.5" in held["reason"]

    l2[large] = sky_row(ra, dec, 2.0, 21, size=0.3)
    listed.append(stem(2, 1, 1))
    subs, counts = loop.plan(snap(settings=settings, l2=l2, published_stems=set(listed)), listed, SEL)
    (ref,) = references(subs)
    assert [i["source_job"] for i in ref["inputs"]] == ([20, 21] if bound else [20, 21, 22])
    assert [h for h in counts["held"] if h["field"] == FIELD] == []


def refused_reference(job: int, frames: set, refusal: str = "CommandExit: measured coverage 0.4812 < 0.5",
                      state: str = "failed") -> dict:
    return {"id": job, "stage": "reference", "state": state, "scope": {"field": FIELD, "fid": 8, "sca": 8},
            "refusal": refusal, "frames": frames}


def test_a_reference_refused_for_coverage_is_planned_again_only_when_the_rule_gives_it_a_frame_it_did_not_have():
    ra, dec = CENTRE
    first, elsewhere, second = ((expid(p, 1, 1), 8, 8) for p in (1, 2, 3))
    l2 = {first: sky_row(ra, dec, 1.0, 20, size=0.3)}
    jobs = [refused_reference(40, {first[:2]})]

    def planned():
        return references(loop.plan(snap(settings=covering(), l2=l2, jobs=jobs), [], SEL)[0])
    assert planned() == []
    l2[elsewhere] = sky_row(ra + 2.0, dec, 2.0, 21, size=0.3)               # more frames, none of them the rule's for it
    assert planned() == []
    l2[second] = sky_row(ra, dec, 3.0, 22, size=0.3)
    (again,) = planned()
    assert [i["source_job"] for i in again["inputs"]] == [20, 22]
    jobs.append(refused_reference(41, {first[:2], second[:2]}, state="running", refusal=None))
    assert planned() == []
    jobs[-1] = refused_reference(41, {first[:2], second[:2]})
    assert planned() == []                                                  # refused again, nothing new since


def test_a_reference_failed_for_any_other_cause_is_not_planned_again_whatever_frames_arrive():
    ra, dec = CENTRE
    l2 = {(expid(p, 1, 1), 8, 8): sky_row(ra, dec, float(p), 20 + p, size=0.3) for p in (1, 2)}
    jobs = [refused_reference(40, set(), "ToolFailed: awaicgen exited with code 4")]
    assert references(loop.plan(snap(settings=covering(), l2=l2, jobs=jobs), [], SEL)[0]) == []


def test_an_intake_never_submitted_is_planned_again_with_its_exposure_claimed_once_and_holds_the_references():
    lost, sister = stem(1, 1, 1), stem(1, 1, 1, sca=9)
    listed = [lost, sister]
    sel = loop.Selection.parse("F146", "8,9", "all")
    l2 = {(expid(2, 1, e), 8, 8): l2row(7, float(e), 20 + e) for e in (1, 2)}
    psfs = {(8, s, "science", None): (10, 100) for s in (8, 9)}

    def intake(job, name, state, claims, refusal=None):
        return {"id": job, "stage": "intake", "state": state, "refusal": refusal, "claims": claims,
                "scope": {"dataset": D, "file": name, "expid": expid(1, 1, 1)}}
    jobs = [intake(50, lost, "failed", True, loop.NEVER_SUBMITTED + "x"), intake(51, sister, "published", False)]
    published = {sister}
    subs, counts = loop.plan(snap(l2=l2, jobs=jobs, psfs=psfs, published_stems=published), listed, sel, ids=resolved(*listed))
    assert [s["scope"]["file"] for s in stages(subs, "intake")] == [lost] and stages(subs, "reference") == []
    assert [e["product"] for e in subs[0]["expects"]] == ["exposures", "l2files"] and counts["failed"] == []

    jobs = [jobs[0], intake(51, sister, "running", False)]                  # pending, and not the one that claims it
    subs, _ = loop.plan(snap(l2=l2, jobs=jobs, psfs=psfs), listed, sel, ids=resolved(*listed))
    assert [e["product"] for e in subs[0]["expects"]] == ["exposures", "l2files"]

    jobs.append(intake(52, lost, "running", True))
    subs, _ = loop.plan(snap(l2=l2, jobs=jobs, psfs=psfs), listed, sel, ids=resolved(*listed))
    assert subs == []                                                       # the new intake is pending like any other
    jobs[1:] = [intake(51, sister, "published", False), intake(52, lost, "published", True)]
    subs, _ = loop.plan(snap(l2=l2, jobs=jobs, psfs=psfs, published_stems=set(listed)), listed, sel, ids=resolved(*listed))
    assert len(stages(subs, "reference")) == 1 and stages(subs, "intake") == []


def test_coverage_across_ra_zero_takes_the_frames_on_both_sides_nearest_first():
    field = 3033090                              # centred on (0.0, 2.01472), its tile across R.A. 0
    dec = 2.01472
    l2 = {(expid(1, 1, 1), 8, 8): sky_row(0.06, dec, 1.0, 20),
          (expid(1, 1, 2), 8, 8): sky_row(-0.03, dec, 1.0, 21),
          (expid(1, 1, 3), 8, 8): sky_row(-0.1, dec, 1.0, 22, size=0.04)}
    assert {r["field"] for r in l2.values()} >= {field} and l2[(expid(1, 1, 2), 8, 8)]["ra0"] > 359.0
    subs, counts = loop.plan(snap(settings=covering(min_coverage_fraction=0.01), l2=l2), [], SEL)
    (ref,) = references(subs, field)
    assert [i["source_job"] for i in ref["inputs"]] == [21, 20, 22]


def test_programs_admit_stems_by_their_program_and_rows_by_their_exposures_program():
    sel = loop.Selection.parse("F146", "8", "all", programs="1049,1018")
    stems = [stem(1, 1, 1, program=1049), stem(1, 2, 1, program=1083), stem(1, 3, 1, program=1018)]
    assert [s for s in stems if sel.admits_stem(s)] == [stems[0], stems[2]]
    assert sel.admits_row(stems[0], 8, 8, {8}, 1049) and not sel.admits_row(stems[0], 8, 8, {8}, 1083)
    assert not sel.admits_row(stems[0], 8, 8, {8}, None)            # no official exposures row yet
    assert not sel.admits_row(stems[0], 9, 8, {8}, 1049)            # with the other terms
    assert sel.summary()["programs"] == [1018, 1049] and SEL.programs is None
    assert SEL.summary()["programs"] == "all" and SEL.admits_row(stems[0], 8, 8, {8}, None)
    with pytest.raises(ValueError):
        loop.Selection.parse("F146", "8", "all", programs="1049,x")


def test_a_fixed_program_is_every_stems_program_whatever_its_digits():
    """A simulation's dataset sets its negative id, which intake writes for every file: r00340 is -1."""
    sel = loop.Selection.parse("F146", "8", "all", reader="socsims-lite", programs="-1", fixed_program=-1)
    assert sel.admits_stem(stem(1, 1, 1, program=340))
    assert not loop.Selection.parse("F146", "8", "all", programs="340", fixed_program=-1).admits_stem(
        stem(1, 1, 1, program=340))
    sim = loop.Selection.parse("F158", "10", "all", reader=OU, programs="-2", fixed_program="-2")
    assert sim.admits_stem(ou(1012))
    assert not loop.Selection.parse("F158", "10", "all", reader=OU, programs="-2").admits_stem(
        ou(1012))                                                 # no program in the stem, none fixed


def test_a_program_selection_plans_nothing_from_an_unselected_programs_rows():
    sel = loop.Selection.parse("F146", "8", "all", programs="1049")
    mine, theirs = (expid(1, 1, 1), 8, 8), (expid(1, 2, 1), 8, 8)
    later_mine, later_theirs, orphan = (expid(2, 1, 1), 8, 8), (expid(2, 2, 1), 8, 8), (expid(2, 3, 1), 8, 8)
    l2 = {mine: l2row(7, 1.0, 20, program=1049), theirs: l2row(7, 1.1, 21, program=1018),
          later_mine: l2row(7, 2.0, 22, program=1049), later_theirs: l2row(7, 2.1, 23, program=1018),
          orphan: l2row(7, 2.2, 24, program=None)}
    stems = [stem(3, 1, 1, program=1049), stem(3, 2, 1, program=1018)]
    subs, counts = loop.plan(snap(l2=l2), stems, sel, ids=resolved(*stems))
    assert [s["scope"]["file"] for s in stages(subs, "intake")] == [stems[0]] and counts["admitted"] == 1
    refs = stages(subs, "reference")
    assert len(refs) == 1 and [i["key"]["expid"] for i in refs[0]["inputs"]] == [mine[0], later_mine[0]]
    # The field's official reference, whichever programs built it, serves the selected rows only.
    sources = {later_mine: 42, later_theirs: 43}
    subs, _ = loop.plan(snap(l2=l2, refs={(7, 8): 30}, sources=sources, diffs=dict(sources)), [], sel)
    assert stages(subs, "reference") == []
    assert sorted(s["scope"]["expid"] for s in stages(subs, "difference")) == [mine[0]]
    assert [s["scope"]["expid"] for s in stages(subs, "packet")] == [later_mine[0]]


@pytest.mark.parametrize("programs", ["1049", "1049,x"])
def test_the_loop_selects_by_programs_and_exits_64_when_none_of_the_listing_is_selected(
        monkeypatch, capsys, programs):
    monkeypatch.setattr(loop, "snapshot", lambda conn, run: snap())
    monkeypatch.setattr(cli, "connect", lambda **kw: contextlib.nullcontext(None))
    monkeypatch.setattr(cli.foundation, "run_show", lambda conn, run: {"settings": SETTINGS})
    monkeypatch.setattr(cli.storage, "s3_client", lambda unsigned=False: Pages([stem(1, 1, 1) + "_cal.asdf"]))
    monkeypatch.setattr(cli.launch, "batch_client", lambda: Batch({}))
    monkeypatch.setattr(loop, "reconcile", lambda conn, run, client, *a: {"retrying": []})
    monkeypatch.setattr(loop.attempts, "run_entries", lambda conn, run: [])
    assert cli.main(["loop", "--run", "12", "--filters", "F146", "--scas", "8", "--pointings", "all",
                     "--programs", programs, "--job-definition", "jd", "--interval", "0"]) == ExitCode.USAGE
    captured = capsys.readouterr()
    if programs == "1049":                      # the listed stem is program 342's
        assert json.loads(captured.out)["selection"]["programs"] == [1049]
        assert "programs 1049" in captured.err


def test_every_term_defaults_to_all_in_stems_rows_and_the_listing():
    sel = loop.Selection.parse()
    assert sel.filters is None and sel.scas is None and sel.pointings is None
    other = stem(1, 1, 1, sca=3).replace("f146", "f184")
    assert sel.admits_stem(stem(1, 1, 1)) and sel.admits_stem(other)
    assert sel.summary()["filters"] == "all" and sel.summary()["scas"] == "all" and sel.summary()["stems"] == "all"
    pages = Pages([stem(1, 1, 1) + "_cal.asdf", other + "_cal.asdf"])
    assert sorted(loop.list_stems(pages, "s3://bucket/l2/", sel)) == sorted([stem(1, 1, 1), other])
    subs, _ = loop.plan(snap(), [stem(1, 1, 1), other], sel,      # every filter of the table is planned
                        ids=resolved(stem(1, 1, 1), other))
    assert {s["scope"]["file"] for s in subs if s["stage"] in ("intake", "psf")} == {stem(1, 1, 1), other}


def test_stems_select_the_named_files_and_their_rows_and_refuse_another_readers():
    sel = loop.Selection.parse(stems=f"{stem(1, 1, 1)}, {stem(2, 1, 1)}")
    assert sel.admits_stem(stem(1, 1, 1)) and not sel.admits_stem(stem(3, 1, 1))
    k1, k3 = (expid(1, 1, 1), 8, 8), (expid(3, 1, 1), 8, 8)
    s = snap(published_stems={stem(1, 1, 1), stem(3, 1, 1)},
             l2={k1: l2row(7, 1.0, 20, stem=stem(1, 1, 1)), k3: l2row(7, 3.0, 22, stem=stem(3, 1, 1))},
             refs={(7, 8): 30})
    subs, _ = loop.plan(s, [stem(1, 1, 1), stem(2, 1, 1), stem(3, 1, 1)], sel, ids=resolved(stem(2, 1, 1)))
    assert [x["scope"]["file"] for x in stages(subs, "intake")] == [stem(2, 1, 1)]
    assert [x["scope"]["expid"] for x in stages(subs, "difference")] == [expid(1, 1, 1)]   # k3 not named
    assert sel.summary()["stems"] == [stem(1, 1, 1), stem(2, 1, 1)]
    # A row is its named stem's by exposure name, SCA and filter; an imported row (no stem) is no named stem's.
    assert sel.admits_row(stem(1, 1, 1), 8, 8, {8}) and not sel.admits_row(stem(1, 1, 1, sca=9), 9, 8, {8})
    assert not sel.admits_row(None, 8, 8, {8})
    with pytest.raises(ValueError, match="not a soc-l2 stem"):
        loop.Selection.parse(stems="roman_tds_H158_1012_wfi08")


def test_an_mjd_window_bounds_the_rows_not_the_files_and_dates_exclude_the_day_after():
    k1, k2, k3 = (expid(1, 1, 1), 8, 8), (expid(2, 1, 1), 8, 8), (expid(3, 1, 1), 8, 8)
    s = snap(published_stems={stem(1, 1, 1), stem(2, 1, 1), stem(3, 1, 1)},
             l2={k1: l2row(7, 61352.5, 20), k2: l2row(7, 61354.0, 21), k3: l2row(7, 61355.0, 22)},
             refs={(7, 8): 30})
    sel = loop.Selection.parse(mjd="61352-61354")                     # --mjd: inclusive
    subs, _ = loop.plan(s, [stem(1, 1, 1), stem(2, 1, 1), stem(3, 1, 1), stem(4, 1, 1)], sel,
                        ids=resolved(stem(4, 1, 1)))
    assert [x["scope"]["expid"] for x in stages(subs, "difference")] == [expid(1, 1, 1), expid(2, 1, 1)]
    assert [x["scope"]["file"] for x in stages(subs, "intake")] == [stem(4, 1, 1)]     # files are not bounded
    dated = loop.Selection.parse(mjd="61352-61354", mjd_hi_exclusive=True)   # --dates 2026-11-08..2026-11-09
    subs, _ = loop.plan(s, [], dated)
    assert [x["scope"]["expid"] for x in stages(subs, "difference")] == [expid(1, 1, 1)]
    assert not sel.admits_mjd(None) and sel.summary()["mjd"] == "61352.0-61354.0"
    with pytest.raises(ValueError, match="low end is above"):
        loop.Selection.parse(mjd="5-4")


def test_stage_keeps_one_stages_submissions_and_such_a_pass_never_drains():
    k1 = (expid(1, 1, 1), 8, 8)
    s = snap(published_stems={stem(1, 1, 1)}, l2={k1: l2row(7, 1.0, 20)}, refs={(7, 8): 30})
    monkey = {"snapshot": s}
    submitted = []
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(loop, "snapshot", lambda conn, run: monkey["snapshot"])
        mp.setattr(loop, "exposure_ids", lambda conn, dataset, names: resolved(stem(2, 1, 1)))
        summary = loop.run_pass(lambda: contextlib.nullcontext(None), 12, SEL, [stem(1, 1, 1), stem(2, 1, 1)],
                                lambda item: submitted.append(item["stage"]), stage="difference")
    assert submitted == ["difference"]
    assert summary["submitted"] == {"psf": 0, "intake": 0, "reference": 0, "difference": 1, "packet": 0}
    assert summary["cut"] == {"intake": 1} and not summary["drained"]
    with pytest.raises(ValueError, match="not one of"):
        loop.cut_to_stage([], {"submitted": {}}, "associate")


def _local_patches(monkeypatch, snapshots: list[loop.Snapshot], listed: list[str]) -> None:
    """A loop that must not touch Batch or sleep: each pass sees the next of ``snapshots``, a pass
    resolves the listed stems' ids, and a dry run finds ``exposure_ids`` holding none of them."""
    seen = iter(snapshots)
    monkeypatch.setattr(loop, "snapshot", lambda conn, run: next(seen))
    monkeypatch.setattr(loop, "exposure_ids", lambda conn, dataset, names: resolved(*listed))
    monkeypatch.setattr(loop, "known_exposure_ids", lambda conn, dataset, names: dict.fromkeys(names))
    monkeypatch.setattr(cli, "connect", lambda **kw: contextlib.nullcontext(None))
    monkeypatch.setattr(cli.foundation, "run_show", lambda conn, run: {"settings": SETTINGS})
    monkeypatch.setattr(cli.storage, "s3_client", lambda unsigned=False: Pages([s + "_cal.asdf" for s in listed]))
    monkeypatch.setattr(cli.publish_kafka, "unpublished_sets", lambda conn, run: [])
    monkeypatch.setattr(cli.launch, "batch_client", lambda: pytest.fail("Batch asked"))
    monkeypatch.setattr(cli.time, "sleep", lambda s: pytest.fail("slept"))


def test_dry_run_prints_the_pass_plan_and_records_nothing(monkeypatch, capsys):
    _local_patches(monkeypatch, [snap(psfs={})], [stem(1, 1, 1)])
    monkeypatch.setattr(cli.foundation, "create_job", lambda *a, **k: pytest.fail("recorded"))
    assert cli.main(["loop", "--run", "12", "--dry-run", "--stems", stem(1, 1, 1)]) == ExitCode.SUCCESS
    printed = json.loads(capsys.readouterr().out)
    assert [s["stage"] for s in printed["submissions"]] == ["psf"]
    assert printed["submissions"][0]["expects"][0]["product"] == "psfs"
    assert printed["submitted"]["psf"] == 1 and printed["selection"]["stems"] == [stem(1, 1, 1)]


def test_a_dry_run_assigns_no_id_and_plans_an_unseen_exposure_with_a_null_expid_named_unassigned(
        monkeypatch, capsys):
    """The dry run's plan for an exposure ``exposure_ids`` does not hold: the pass's own, but for the id."""
    seen, unseen = stem(1, 1, 1), stem(2, 1, 1)
    _local_patches(monkeypatch, [snap()], [seen, stem(1, 1, 1, sca=9), unseen])
    monkeypatch.setattr(loop, "exposure_ids", lambda *a: pytest.fail("an id assigned"))
    monkeypatch.setattr(loop, "known_exposure_ids",
                        lambda conn, dataset, names: {**dict.fromkeys(names), **resolved(seen)})
    monkeypatch.setattr(cli.foundation, "create_job", lambda *a, **k: pytest.fail("recorded"))
    assert cli.main(["loop", "--run", "12", "--dry-run", "--scas", "8"]) == ExitCode.SUCCESS
    printed = json.loads(capsys.readouterr().out)
    by_file = {s["scope"]["file"]: s for s in printed["submissions"] if s["stage"] == "intake"}
    assert by_file[seen]["scope"]["expid"] == expid(1, 1, 1) and by_file[unseen]["scope"]["expid"] is None
    assert [e["product"] for e in by_file[unseen]["expects"]] == ["exposures", "l2files"]
    assert printed["unassigned"] == [name(unseen)]
    with pytest.raises(KeyError):                 # a pass's plan never takes a name it did not resolve
        loop.plan(snap(), [unseen], SEL, ids={})


def test_dry_run_of_a_selection_matching_nothing_exits_64(monkeypatch, capsys):
    _local_patches(monkeypatch, [snap()], [stem(1, 1, 1)])
    assert cli.main(["loop", "--run", "12", "--dry-run", "--filters", "F184"]) == ExitCode.USAGE
    assert "filters F184" in capsys.readouterr().err


def test_local_runs_each_planned_job_here_in_order_and_repeats_at_once_until_drained(monkeypatch, capsys):
    k1 = (expid(1, 1, 1), 8, 8)
    first = snap(psfs={})                                                       # nothing yet: a psf job
    second = snap()                                                             # the PSF official: intake
    third = snap(published_stems={stem(1, 1, 1)}, l2={k1: l2row(7, 1.0, 20)}, refs={(7, 8): 30},
                 diffs={k1: 41}, sources={k1: 41}, packets={k1: 90})            # drained
    _local_patches(monkeypatch, [first, second, third], [stem(1, 1, 1)])
    monkeypatch.setenv("RAPIDPIPE_OUTPUTS_ROOT", "file:///tmp/out")
    ran = []
    monkeypatch.setattr(cli.foundation, "create_job", lambda conn, run, stage, scope, inputs, expects:
                        ran.append(stage) or len(ran))
    monkeypatch.setattr(cli, "_stage_run", lambda stage: stage)
    monkeypatch.setattr(cli.foundation, "run_job", lambda connect, job, root, stage_run, exit_code:
                        {"job": job, "published": True, "group": 5, "refusal": None, "live": True})
    code = cli.main(["loop", "--run", "12", "--local", "--interval", "600"])
    assert code == ExitCode.SUCCESS and ran == ["psf", "intake"]
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [line["drained"] for line in lines] == [False, False, True]
    assert lines[0]["queues"] == {"local": [1]} and "batch" not in lines[0]


def test_a_local_job_that_fails_is_logged_and_the_pass_goes_on_around_it(monkeypatch, capsys, caplog, accounts):
    first = snap(psfs={})
    _local_patches(monkeypatch, [first, first], [stem(1, 1, 1)])
    monkeypatch.setenv("RAPIDPIPE_OUTPUTS_ROOT", "file:///tmp/out")
    monkeypatch.setattr(cli.foundation, "create_job", lambda *a: 7)
    monkeypatch.setattr(cli, "_stage_run", lambda stage: stage)

    def boom(*a, **k):
        raise RuntimeError("the stage broke")
    monkeypatch.setattr(cli.foundation, "run_job", boom)
    assert cli.main(["loop", "--run", "12", "--local", "--once"]) == ExitCode.SUCCESS
    assert "job 7 (psf) failed, exit 70: RuntimeError: the stage broke" in caplog.text
    assert accounts == []                                     # a --once pass that did not drain prints none


def test_loop_needs_a_job_definition_unless_local_or_dry_run_and_refuses_a_queue_with_them(monkeypatch, capsys):
    monkeypatch.setattr(cli, "connect", lambda **kw: pytest.fail("connected"))
    assert cli.main(["loop", "--run", "12"]) == ExitCode.USAGE
    assert "--job-definition is required" in capsys.readouterr().err
    assert cli.main(["loop", "--run", "12", "--local", "--job-queue", "q"]) == ExitCode.USAGE
    assert "not with --local" in capsys.readouterr().err
    monkeypatch.delenv("RAPIDPIPE_OUTPUTS_ROOT", raising=False)
    assert cli.main(["loop", "--run", "12", "--local"]) == ExitCode.USAGE
    assert "RAPIDPIPE_OUTPUTS_ROOT" in capsys.readouterr().err
    with pytest.raises(SystemExit) as stop:
        cli.main(["loop", "--run", "12", "--local", "--dry-run"])
    assert stop.value.code == ExitCode.USAGE


def test_dates_are_a_window_of_whole_utc_days(monkeypatch, capsys):
    assert cli._dates_window("2026-11-08..2026-11-09") == "61352-61354"
    assert cli._dates_window("2026-11-08..2026-11-08") == "61352-61353"
    for bad in ("2026-11-09..2026-11-08", "2026-11-08", "yesterday..today"):
        with pytest.raises(cli.CommandExit):
            cli._dates_window(bad)


def test_stems_come_from_a_file_one_per_line(tmp_path):
    listing = tmp_path / "stems.txt"
    listing.write_text(f"{stem(1, 1, 1)}\n\n  {stem(2, 1, 1)}  \n")
    assert cli._stems_argument(f"@{listing}") == [stem(1, 1, 1), stem(2, 1, 1)]
    assert cli._stems_argument("all") == "all"
    with pytest.raises(cli.CommandExit, match="cannot read the stems file"):
        cli._stems_argument(f"@{tmp_path / 'missing.txt'}")


def test_job_local_without_a_stage_names_the_stages(monkeypatch, capsys):
    monkeypatch.setenv("RAPIDPIPE_OUTPUTS_ROOT", "file:///tmp/out")
    monkeypatch.setattr(cli, "connect", lambda **kw: pytest.fail("connected"))
    assert cli.main(["job", "local", "--run", "1", "--scope", "{}"]) == ExitCode.USAGE
    err = capsys.readouterr().err
    assert "--stage is required: one of import, psf, intake, reference, difference, packet" in err
    with pytest.raises(SystemExit) as stop:                       # a stage that does not exist: argparse's list
        cli.main(["job", "local", "--run", "1", "--stage", "associate", "--scope", "{}"])
    assert stop.value.code == ExitCode.USAGE and "'associate'" in capsys.readouterr().err


SELECTION_TERMS = ("filters", "scas", "pointings", "passes", "exposures", "programs", "stems", "mjd", "dates")


def test_every_selection_term_is_all_when_left_out_and_its_help_says_so_and_what_it_bounds():
    """One form for the nine terms: ``all`` the default, and the help naming it and files, rows or both."""
    parser = cli._build_parser()
    args = parser.parse_args(["loop", "--run", "12", "--dry-run"])
    assert {term: getattr(args, term) for term in SELECTION_TERMS} == dict.fromkeys(SELECTION_TERMS, "all")
    loop_parser = parser._subparsers._group_actions[0].choices["loop"]
    helps = {a.dest: a.help for a in loop_parser._actions if a.dest in SELECTION_TERMS}
    assert set(helps) == set(SELECTION_TERMS)
    for term, text in helps.items():
        assert "or 'all' (default). Bounds " in text, term
    assert all("Bounds rows only" in helps[term] for term in ("mjd", "dates"))
    assert all("Bounds files" in helps[term] for term in SELECTION_TERMS[:7])


def test_dates_all_is_no_window(monkeypatch, capsys):
    _local_patches(monkeypatch, [snap(psfs={})], [stem(1, 1, 1)])
    assert cli.main(["loop", "--run", "12", "--dry-run", "--dates", "all"]) == ExitCode.SUCCESS
    assert json.loads(capsys.readouterr().out)["selection"]["mjd"] == "all"


def test_a_selection_admitting_nothing_is_refused_naming_the_term_that_admits_no_file(monkeypatch, capsys):
    listed = [stem(1, 1, 1), stem(2, 1, 1), stem(1, 1, 1, sca=9)]

    def refusal(*terms: str) -> str:
        _local_patches(monkeypatch, [snap()], listed)
        assert cli.main(["loop", "--run", "12", "--dry-run", *terms]) == ExitCode.USAGE
        return capsys.readouterr().err

    # One term admits no file by itself: it alone is named, not the terms that admit some.
    err = refusal("--filters", "F146", "--scas", "8", "--passes", "7")
    assert "--passes 7 admits none of the 3 files under s3://bucket/l2/" in err
    assert "--scas" not in err and "--filters" not in err
    # A filter the root holds no file of is named the same way, though the listing is by filter.
    assert "--filters F184 admits none of the 3 files" in refusal("--filters", "F184")
    # Each term admits some and no file passes both: both are named, with what each admits.
    err = refusal("--scas", "9", "--passes", "2")
    assert "no file under s3://bucket/l2/ is admitted by every term" in err
    assert "--scas 9 admits 1" in err and "--passes 2 admits 1" in err and "of 3 files" in err
    # The MJD window bounds rows, never files: it is not blamed.
    assert "--mjd" not in refusal("--mjd", "1-2", "--passes", "7")


def test_a_root_with_no_file_of_the_runs_reader_is_refused_naming_the_root_and_reader(monkeypatch, capsys):
    _local_patches(monkeypatch, [snap()], [])
    assert cli.main(["loop", "--run", "12", "--dry-run"]) == ExitCode.USAGE
    assert "no soc-l2 file under s3://bucket/l2/" in capsys.readouterr().err


@pytest.mark.parametrize("term, text", [("scas", "eight"), ("passes", "1,,2"), ("programs", "x"),
                                        ("pointings", "0010001"), ("mjd", "then-now")])
def test_a_malformed_selection_term_is_refused_naming_the_term_and_its_text(term, text):
    with pytest.raises(ValueError, match=f"--{term} {text}: "):
        loop.Selection.parse(**{term: text})


def test_a_filter_the_table_lacks_is_refused_naming_the_filters_it_holds():
    with pytest.raises(loop.NotFound, match=r"no filters row for F999; the filters table holds F146, F158"):
        loop._fid("F999", {"W146": 8, "F158": 2})


REFERENCE_SET = "1043_20260928"


def set_settings(mode: str, psf_set: str = REFERENCE_SET) -> dict:
    return {**SETTINGS, "difference": {"reference_psf": mode, "reference_psf_set": psf_set}}


@pytest.mark.parametrize("mode, psf_set, bound", [("precomputed", REFERENCE_SET, True),
                                                  ("measured", REFERENCE_SET, True),
                                                  ("measured", "", False),
                                                  ("science", REFERENCE_SET, False)])
def test_a_difference_names_its_runs_reference_set_row_when_it_may_read_it(mode, psf_set, bound):
    k = (expid(1, 1, 1), 8, 8)
    psfs = {(8, 8, "science", None): (10, 100), (8, 8, "reference", REFERENCE_SET): (15, 105),
            (8, 8, "reference", "other"): (16, 106)}
    subs, _ = loop.plan(snap(settings=set_settings(mode, psf_set), l2={k: l2row(7, 1.0, 20)},
                             refs={(7, 8): 30}, psfs=psfs), [], SEL)
    (diff,) = stages(subs, "difference")
    named = [i for i in diff["inputs"] if i["product"] == "psfs"]
    reference = {"product": "psfs", "key": {"dataset": D, "fid": 8, "sca": 8, "kind": "reference",
                                            "psf_set": REFERENCE_SET}, "source_job": 15, "binding": 105}
    assert named == [{"product": "psfs", "key": {"dataset": D, "fid": 8, "sca": 8, "kind": "science"},
                      "source_job": 10, "binding": 100}] + ([reference] if bound else [])


def test_a_run_naming_a_set_with_no_official_row_plans_no_difference_and_says_why():
    k = (expid(1, 1, 1), 8, 8)
    psfs = {(8, 8, "science", None): (10, 100), (8, 8, "reference", "other"): (16, 106)}
    with pytest.raises(loop.NotFound, match=f"no official reference psfs row of set '{REFERENCE_SET}'"
                                            " for fid 8 sca 8"):
        loop.plan(snap(settings=set_settings("precomputed"), l2={k: l2row(7, 1.0, 20)},
                       refs={(7, 8): 30}, psfs=psfs), [], SEL)


def test_the_snapshot_keys_a_reference_psf_by_its_set():
    class Cursor:
        def __init__(self):
            self.answers = iter([
                [{"dataset": D, "survey": "S", "settings": SETTINGS}], [], [], [],
                [{"id": 100, "product": "psfs", "key": {"dataset": D, "fid": 8, "sca": 8, "kind": "science"},
                  "job": 10},
                 {"id": 105, "product": "psfs", "key": {"dataset": D, "psf_set": REFERENCE_SET, "fid": 8,
                                                        "sca": 8, "kind": "reference"}, "job": 15}],
                []])

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, sql, params=()):
            self.rows = next(self.answers)

        def fetchall(self):
            return self.rows

    class Conn:
        def cursor(self, cursor_factory=None):
            return Cursor()

        def commit(self):
            pass

    assert loop.snapshot(Conn(), 1).psfs == {(8, 8, "science", None): (10, 100),
                                             (8, 8, "reference", REFERENCE_SET): (15, 105)}


def psfcat_settings(mode: str, psf_set: str = "") -> dict:
    return {**SETTINGS, "reference": {"selection": {"min_frames": 2}, "psfcat": {"enabled": True}},
            "difference": {"reference_psf": mode, "reference_psf_set": psf_set}}


def two_rows(sca: int = 8) -> dict:
    return {(expid(1, 1, 1), sca, 8): {**l2row(7, 1.0, 20), "stem": stem(1, 1, 1, sca)},
            (expid(2, 1, 1), sca, 8): {**l2row(7, 2.0, 21), "stem": stem(2, 1, 1, sca)}}


PSFS = {(8, 8, "science", None): (10, 100), (8, 8, "reference", REFERENCE_SET): (15, 105)}


@pytest.mark.parametrize("mode, psf_set, kinds", [
    ("precomputed", REFERENCE_SET, [("reference", 15)]),
    ("measured", REFERENCE_SET, [("reference", 15), ("science", 10)]),
    ("measured", "", [("science", 10)]),
    ("science", "", [("science", 10)]),
])
def test_a_reference_names_the_psf_rows_its_mode_calls_for(mode, psf_set, kinds):
    subs, _ = loop.plan(snap(settings=psfcat_settings(mode, psf_set), l2=two_rows(), psfs=PSFS), [], SEL)
    (ref,) = stages(subs, "reference")
    named = [(i["key"]["kind"], i["source_job"]) for i in ref["inputs"] if i["product"] == "psfs"]
    assert named == kinds and all(i["key"]["sca"] == 8 for i in ref["inputs"] if i["product"] == "psfs")
    expects = [e for e in ref["expects"] if e["product"] == "psfs"]
    assert len(expects) == (18 if mode == "measured" else 0)


def test_a_measured_reference_expects_its_own_sets_18_keys_naming_any_binding_they_replace():
    psfs = {**PSFS, (8, 3, "reference", "refimage-7-F146"): (16, 106)}
    subs, _ = loop.plan(snap(settings=psfcat_settings("measured"), l2=two_rows(), psfs=psfs), [], SEL)
    (ref,) = stages(subs, "reference")
    assert ref["expects"][0]["product"] == "refimages"
    expects = ref["expects"][1:]
    assert [e["key"]["sca"] for e in expects] == list(range(1, 19))
    assert {(e["key"]["psf_set"], e["key"]["kind"], e["key"]["fid"]) for e in expects} == {
        ("refimage-7-F146", "reference", 8)}
    assert [e["binding"] for e in expects if e["binding"] is not None] == [106]
    assert expects[2]["key"]["sca"] == 3 and expects[2]["binding"] == 106


def test_with_the_catalog_off_a_reference_names_no_psf():
    subs, _ = loop.plan(snap(settings={**SETTINGS, "difference": {"reference_psf": "precomputed",
                                                                  "reference_psf_set": REFERENCE_SET}},
                             l2=two_rows(), psfs=PSFS), [], SEL)
    (ref,) = stages(subs, "reference")
    assert [i["product"] for i in ref["inputs"]] == ["l2files", "l2files"] and len(ref["expects"]) == 1


def test_a_missing_science_row_plans_its_psf_job_from_the_references_stem_and_holds_it():
    sel = loop.Selection.parse("F146", "9", "all")
    subs, counts = loop.plan(snap(settings=psfcat_settings("measured"), l2=two_rows(sca=9), psfs=PSFS),
                             [], sel)
    assert stages(subs, "reference") == []
    (psf,) = stages(subs, "psf")
    assert psf["scope"] == {"dataset": D, "file": stem(1, 1, 1, 9)}
    assert psf["expects"][0]["key"] == {"dataset": D, "fid": 8, "sca": 9, "kind": "science"}
    assert counts["held"] == [{"field": 7, "fid": 8, "reason": "waits for the official science psfs row of"
                               " fid 8 sca 9, its psf job planned"}]

    pending = [{"id": 61, "stage": "psf", "state": "running", "scope": {"dataset": D, "file": stem(1, 1, 1, 9)}}]
    subs, counts = loop.plan(snap(settings=psfcat_settings("science"), l2=two_rows(sca=9), psfs=PSFS,
                                  jobs=pending), [], sel)
    assert subs == [] and counts["held"][0]["reason"] == "waits for the official science psfs row of fid 8 sca 9"

    subs, _ = loop.plan(snap(settings=psfcat_settings("science"), l2=two_rows(sca=9),
                             psfs={**PSFS, (8, 9, "science", None): (12, 102)}), [], sel)
    (ref,) = stages(subs, "reference")
    assert [i["source_job"] for i in ref["inputs"] if i["product"] == "psfs"] == [12]


def test_a_reference_whose_runs_set_has_no_official_row_stops_the_pass_and_says_why():
    with pytest.raises(loop.NotFound, match=f"no official reference psfs row of set '{REFERENCE_SET}'"
                                            " for fid 8 sca 8"):
        loop.plan(snap(settings=psfcat_settings("precomputed", REFERENCE_SET), l2=two_rows(),
                       psfs={(8, 8, "science", None): (10, 100)}), [], SEL)


# A pass handed its references' frames.
def handed(*passes: int, sca: int = 8) -> list[tuple[str, int]]:
    """The frames of visit 1, exposure 1 of the given survey passes, as a caller hands them."""
    return [(name(stem(p, 1, 1, sca)), sca) for p in passes]


def taken_in(*passes: int, field: int = 7, sca: int = 8) -> dict:
    """Those frames' official L2 rows, each of job 20 plus its pass."""
    return {(expid(p, 1, 1), sca, 8): l2row(field, float(p), 20 + p, stem=stem(p, 1, 1, sca)) for p in passes}


def frame_jobs(ref: dict) -> list[int]:
    return [i["source_job"] for i in ref["inputs"] if i["product"] == "l2files"]


@pytest.mark.parametrize("settings", [SETTINGS, covering()], ids=["nframes", "coverage"])
def test_a_handed_reference_is_planned_from_exactly_its_frames_and_no_other_reference_is(settings):
    """Pass 3 covers the handed field too, and field 9 has frames enough for either rule."""
    l2 = {**taken_in(1, 2, 3), **taken_in(4, 5, 6, field=9)}
    subs, counts = loop.plan(snap(settings=settings, l2=l2), [], SEL, given={(7, 8): handed(2, 1)})
    (ref,) = stages(subs, "reference")
    assert ref["scope"] == {"field": 7, "fid": 8, "sca": 8} and frame_jobs(ref) == [21, 22]
    assert counts["held"] == []


def test_a_handed_reference_waits_for_every_frames_official_row_and_says_for_which():
    given = {(7, 8): handed(1, 2, 3)}
    subs, counts = loop.plan(snap(l2=taken_in(1, 2)), [], SEL, given=given)
    assert stages(subs, "reference") == []
    (held,) = counts["held"]
    assert (held["field"], held["fid"]) == (7, 8)
    assert held["reason"].startswith("waits for") and name(stem(3, 1, 1)) in held["reason"]
    assert name(stem(1, 1, 1)) not in held["reason"]

    subs, counts = loop.plan(snap(l2=taken_in(1, 2, 3)), [], SEL, given=given)
    assert [frame_jobs(r) for r in stages(subs, "reference")] == [[21, 22, 23]] and counts["held"] == []


def test_a_handed_reference_waits_for_no_other_intake_and_needs_no_row_of_its_own_field_or_the_selection():
    """Its frames, of detectors 9 and 10, are centred in field 9 and outside the pass's selection."""
    l2 = {**taken_in(1, field=9, sca=10), **taken_in(2, field=9, sca=9)}
    pending = [{"id": 50, "stage": "intake", "state": "running", "refusal": None, "claims": True,
                "scope": {"dataset": D, "file": stem(5, 1, 1), "expid": expid(5, 1, 1)}}]
    subs, _ = loop.plan(snap(l2=l2, jobs=pending), [], SEL,
                        given={(7, 8): handed(1, sca=10) + handed(2, sca=9)})
    (ref,) = stages(subs, "reference")
    assert frame_jobs(ref) == [21, 22] and ref["scope"]["sca"] == 9


def test_handed_frames_for_no_reference_a_pass_plans_none_and_handed_nothing_it_chooses(monkeypatch):
    monkeypatch.setattr(loop, "snapshot", lambda conn, run: snap(l2=taken_in(1, 2, 3)))
    monkeypatch.setattr(loop, "exposure_ids", lambda conn, dataset, names: {})
    monkeypatch.setattr(loop, "known_exposure_ids", lambda conn, dataset, names: {})

    def connect():
        return contextlib.nullcontext(None)

    def made(**kw):
        submitted = []
        loop.run_pass(connect, 12, SEL, [], lambda item: submitted.append(item["stage"]), **kw)
        planned = [s["stage"] for s in loop.dry_run(connect, 12, SEL, [], **kw)["submissions"]]
        assert planned == submitted
        return submitted
    assert made(given={}) == []
    assert made() == made(given=None) == made(given={(7, 8): handed(1, 2)}) == ["reference"]


@pytest.mark.parametrize("state, refusal", [("launched", None), ("running", None), ("failed", "ToolFailed: x"),
                                            ("published", "binding refused")])
def test_a_handed_reference_official_in_work_or_failed_is_not_planned_again(state, refusal):
    given = {(7, 8): handed(1, 2)}
    subs, _ = loop.plan(snap(l2=taken_in(1, 2), refs={(7, 8): 30}), [], SEL, given=given)
    assert stages(subs, "reference") == []
    job = {"id": 40, "stage": "reference", "state": state, "refusal": refusal, "scope": {"field": 7, "fid": 8, "sca": 8}}
    subs, _ = loop.plan(snap(l2=taken_in(1, 2), jobs=[job]), [], SEL, given=given)
    assert stages(subs, "reference") == []


def test_every_row_is_differenced_against_its_own_fields_handed_reference_the_frames_it_was_built_from_included():
    l2 = {**taken_in(1, 2, 3), **taken_in(4, field=9)}
    subs, _ = loop.plan(snap(l2=l2, refs={(7, 8): 30, (9, 8): 31}), [], SEL,
                        given={(7, 8): handed(1, 2), (9, 8): handed(1, 4)})
    named = {d["scope"]["expid"]: i["source_job"] for d in stages(subs, "difference")
             for i in d["inputs"] if i["product"] == "refimages"}
    assert named == {expid(1, 1, 1): 30, expid(2, 1, 1): 30, expid(3, 1, 1): 30, expid(4, 1, 1): 31}


def test_a_handed_reference_refused_for_coverage_is_reported_and_planned_again_only_for_other_frames():
    job = {**refused_reference(40, {(expid(p, 1, 1), 8) for p in (1, 2)}), "scope": {"field": 7, "fid": 8, "sca": 8}}

    def planned(*passes):
        subs, counts = loop.plan(snap(settings=covering(), l2=taken_in(1, 2, 3), jobs=[job]), [], SEL,
                                 given={(7, 8): handed(*passes)})
        assert [(f["job"], f["refusal"]) for f in counts["failed"]] == [(40, job["refusal"])]
        return [frame_jobs(r) for r in stages(subs, "reference")], [h["reason"] for h in counts["held"]]
    assert planned(1, 2) == ([], [])                                        # more rows arrived; the frames are the same
    assert planned(1, 3) == ([[21, 23]], [])
    again, (why,) = planned(1, 2, 4)
    assert again == [] and name(stem(4, 1, 1)) in why


def test_a_reference_handed_no_frame_is_refused():
    with pytest.raises(ValueError, match="field 7 fid 8 is handed no frame"):
        loop.plan(snap(l2=taken_in(1, 2)), [], SEL, given={(7, 8): []})


# The drain on request (SIGUSR1): the cut at the submission, the packets carried, the exit.

def _due(*, pending: list[dict] = (), packet_due: bool = True, **kw) -> loop.Snapshot:
    """A pass's tables: a reference ready for field 9 (two L2 rows, no reference), and when ``packet_due``
    one official source set of field 7 awaiting its packet; ``kw`` replaces any of them."""
    k1 = (expid(1, 1, 1), 8, 8)
    tables = {"l2": {(expid(1, 1, 2), 8, 8): l2row(9, 1.0, 21), (expid(2, 1, 2), 8, 8): l2row(9, 1.1, 22)},
              "refs": {(7, 8): 30}, "diffs": {}, "sources": {}, "jobs": list(pending)}
    if packet_due:
        tables["l2"][k1] = l2row(7, 1.0, 20)
        tables.update(diffs={k1: 41}, sources={k1: 41})
    return snap(**{**tables, **kw})


def test_a_drain_asked_between_two_submissions_starts_no_later_one_but_the_packets():
    stems = [stem(3, 1, 1), stem(4, 1, 1)]
    asked, submitted = [], []

    def submit(item):
        submitted.append(item["stage"])
        asked.append(True)                       # the request arrives once the first submission returns
        return len(submitted)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(loop, "snapshot", lambda conn, run: _due())
        mp.setattr(loop, "exposure_ids", lambda conn, dataset, names: resolved(*stems))
        plain = loop.run_pass(lambda: contextlib.nullcontext(None), 12, SEL, stems, lambda item: 0)
        summary = loop.run_pass(lambda: contextlib.nullcontext(None), 12, SEL, stems, submit,
                                draining=lambda: bool(asked))
    assert [s for s in plain["submitted"] if plain["submitted"][s]] == ["intake", "reference", "packet"]
    assert "draining" not in plain and "left" not in plain
    assert submitted == ["intake", "packet"]               # the second intake and the reference never start
    assert summary["draining"] is True and summary["submitted"]["intake"] == 1
    assert summary["left"] == {"psf": 0, "intake": 1, "reference": 1, "difference": 0}
    assert not summary["drained"]                          # it submitted a packet: not done


def test_a_pass_never_asked_to_drain_returns_what_it_returns_without_the_question(monkeypatch):
    stems = [stem(3, 1, 1)]
    monkeypatch.setattr(loop, "snapshot", lambda conn, run: _due())
    monkeypatch.setattr(loop, "exposure_ids", lambda conn, dataset, names: resolved(*stems))
    without = loop.run_pass(lambda: contextlib.nullcontext(None), 12, SEL, stems, lambda item: 0)
    asked = loop.run_pass(lambda: contextlib.nullcontext(None), 12, SEL, stems, lambda item: 0,
                          draining=lambda: False)
    assert json.dumps(asked, sort_keys=True) == json.dumps(without, sort_keys=True)


def test_a_draining_pass_submits_the_packets_whatever_the_other_stages_would_take_of_the_cap(monkeypatch):
    stems = [stem(3, 1, 1), stem(4, 1, 1)]
    settings = {**SETTINGS, "batch": {"max_submissions_per_pass": 1}}
    monkeypatch.setattr(loop, "snapshot", lambda conn, run: _due(settings=settings))
    monkeypatch.setattr(loop, "exposure_ids", lambda conn, dataset, names: resolved(*stems))
    submitted = []
    summary = loop.run_pass(lambda: contextlib.nullcontext(None), 12, SEL, stems,
                            lambda item: submitted.append(item["stage"]), draining=lambda: True)
    assert submitted == ["packet"] and summary["deferred"] == 0
    assert summary["left"] == {"psf": 0, "intake": 2, "reference": 1, "difference": 0}


def test_a_draining_pass_counts_the_deferred_differences_as_left_and_submits_none():
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(loop, "snapshot", lambda conn, run: differences_ready(5, in_flight=2, settings=capped(4)))
        submitted = []
        summary = loop.run_pass(lambda: contextlib.nullcontext(None), 12, SEL, [],
                                lambda item: submitted.append(item["stage"]), draining=lambda: True)
    assert submitted == ["packet"]
    assert summary["left"]["difference"] == 5              # two planned and withheld, three deferred
    assert summary["pending"]["difference"] == 2 and not summary["drained"]


def test_a_draining_pass_reruns_a_dead_difference_or_packet_and_leaves_a_dead_intake_failed(monkeypatch):
    died = [{"job": 81, "stage": "difference"}, {"job": 82, "stage": "packet"}, {"job": 83, "stage": "intake"},
            {"job": 84, "stage": "reference"}, {"job": 85, "stage": "psf"}]
    k1 = (expid(1, 1, 1), 8, 8)
    jobs = [{"id": d["job"], "stage": d["stage"], "state": "failed", "scope": {"expid": k1[0], "sca": 8, "fid": 8,
                                                                               "file": stem(1, 1, 1),
                                                                               "field": 9, "fid": 8}}
            for d in died]
    monkeypatch.setattr(loop, "snapshot", lambda conn, run: snap(jobs=[dict(j) for j in jobs]))
    monkeypatch.setattr(loop, "reconcile", lambda *a, **k: {"retrying": [], "rerun": died})
    monkeypatch.setattr(loop.attempts, "run_entries", lambda conn, run: [])
    reruns = []
    summary = loop.run_pass(lambda: contextlib.nullcontext(None), 12, SEL, [], lambda item: None,
                            batch=Batch({}), rerun=lambda j, s: reruns.append(j), draining=lambda: True)
    assert reruns == [81, 82] and summary["rerun"] == [81, 82]
    assert sorted(f["job"] for f in summary["failed"]) == [83, 84, 85]


def _drain_patches(monkeypatch, passes: list[loop.Snapshot], listed: list[str]) -> list[str]:
    """A Batch loop over ``passes``, one a pass, listing ``listed``; returns the stages it submits."""
    seen, submitted = iter(passes), []
    monkeypatch.setattr(loop, "snapshot", lambda conn, run: next(seen))
    monkeypatch.setattr(loop, "exposure_ids", lambda conn, dataset, names: resolved(*listed))
    monkeypatch.setattr(cli, "connect", lambda **kw: contextlib.nullcontext(None))
    monkeypatch.setattr(cli.foundation, "run_show", lambda conn, run: {"settings": SETTINGS})
    monkeypatch.setattr(cli.foundation, "create_job",
                        lambda conn, run, stage, *a: submitted.append(stage) or 100 + len(submitted))
    monkeypatch.setattr(cli.launch, "submit", lambda *a, **kw: "batch-x")
    monkeypatch.setattr(cli.launch, "job_environment", lambda settings: {})
    monkeypatch.setattr(cli.storage, "s3_client", lambda unsigned=False: Pages([s + "_cal.asdf" for s in listed]))
    monkeypatch.setattr(cli.launch, "batch_client", lambda: Batch({}))
    monkeypatch.setattr(loop, "reconcile", lambda conn, run, client, *a: {"retrying": [], "rerun": []})
    monkeypatch.setattr(loop.attempts, "run_entries", lambda conn, run: [])
    return submitted


@pytest.fixture
def usr1():
    """SIGUSR1 at its default before the test and after it, whatever the loop installed."""
    signal.signal(signal.SIGUSR1, signal.SIG_DFL)
    yield
    signal.signal(signal.SIGUSR1, signal.SIG_DFL)


@pytest.mark.parametrize("failed, code", [(False, ExitCode.INCOMPLETE), (True, ExitCode.FAILURE)],
                         ids=["drained-2", "a-job-failed-1"])
def test_a_loop_sent_sigusr1_carries_a_difference_publishing_passes_later_to_its_packet_and_exits(
        monkeypatch, capsys, usr1, failed, code):
    k2 = (expid(2, 1, 1), 8, 8)
    new = stem(5, 1, 1)                                      # listed and never taken in
    in_flight = {"id": 60, "stage": "difference", "state": "running", "scope": {"expid": k2[0], "sca": 8, "fid": 8}}
    broken = [{"id": 61, "stage": "difference", "state": "failed", "refusal": None,
               "scope": {"expid": expid(6, 1, 1), "sca": 8, "fid": 8}}] if failed else []
    row2 = {k2: l2row(7, 1.1, 22)}
    passes = [_due(pending=[in_flight, *broken], packet_due=False),          # before the request
              _due(pending=[in_flight, *broken], packet_due=False),          # draining: the difference runs on
              _due(pending=[{**in_flight, "state": "published"}, *broken], packet_due=False,
                   sources={k2: 60}, diffs={k2: 60}),                         # it published: its packet goes
              _due(pending=[{**in_flight, "state": "published"}, *broken,
                            {"id": 90, "stage": "packet", "state": "running",
                             "scope": {"expid": k2[0], "sca": 8, "fid": 8}}], packet_due=False,
                   sources={k2: 60}, diffs={k2: 60}),
              _due(pending=[{**in_flight, "state": "published"}, *broken], packet_due=False,
                   sources={k2: 60}, diffs={k2: 60}, packets={k2: 90})]
    for i, p in enumerate(passes):
        p.l2.update(row2)
        if i:                                                 # pass 1's intake published
            p.published_stems.add(new)
    submitted = _drain_patches(monkeypatch, passes, [new])
    sent = []

    def between_passes(seconds):                             # the request, twice, while the loop sleeps
        if not sent:
            os.kill(os.getpid(), signal.SIGUSR1)
            os.kill(os.getpid(), signal.SIGUSR1)
            sent.append(True)
    monkeypatch.setattr(cli.time, "sleep", between_passes)
    got = cli.main(["loop", "--run", "12", "--filters", "F146", "--scas", "8", "--job-definition", "jd",
                    "--interval", "0"])
    out = capsys.readouterr()
    lines = [json.loads(line) for line in out.out.splitlines()]
    assert got == code and len(lines) == 5
    assert "draining" not in lines[0] and all(line["draining"] for line in lines[1:])
    assert submitted == ["intake", "reference", "packet"]        # pass 1's; then the packet alone
    assert [line["submitted"]["packet"] for line in lines] == [0, 0, 1, 0, 0]
    assert lines[-1]["drained"] and lines[-1]["left"] == {"psf": 0, "intake": 0, "reference": 1, "difference": 0}
    assert out.err.splitlines()[-1] == ("rapidpipe loop: run 12 drained on request; left unsubmitted: 0 stems not "
                                        "taken in, 0 psf, 1 reference and 0 difference jobs")


def test_a_local_loop_sent_sigusr1_mid_job_runs_the_passs_packet_and_nothing_else(monkeypatch, capsys, usr1):
    listed = [stem(3, 1, 1)]
    _local_patches(monkeypatch, [_due(), _due(packets={(expid(1, 1, 1), 8, 8): 90})], listed)
    monkeypatch.setenv("RAPIDPIPE_OUTPUTS_ROOT", "file:///tmp/out")
    ran = []
    monkeypatch.setattr(cli.foundation, "create_job", lambda conn, run, stage, scope, inputs, expects:
                        ran.append(stage) or len(ran))
    monkeypatch.setattr(cli, "_stage_run", lambda stage: stage)
    monkeypatch.setattr(cli, "_send_own_set", lambda connect, job: {"sent": True})

    def run_job(connect, job, root, stage_run, exit_code, expiring_root):
        if stage_run == "intake":
            os.kill(os.getpid(), signal.SIGUSR1)          # asked while the intake runs here
        return {"job": job, "published": True, "group": 5, "refusal": None, "live": True}
    monkeypatch.setattr(cli.foundation, "run_job", run_job)
    assert cli.main(["loop", "--run", "12", "--local"]) == ExitCode.INCOMPLETE
    assert ran == ["intake", "packet"]                    # the reference planned after it never runs
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [line["draining"] for line in lines] == [True, True] and lines[-1]["drained"]


@pytest.mark.parametrize("mode", [["--once", "--job-definition", "jd"], ["--stage", "packet", "--job-definition", "jd"],
                                  ["--dry-run"]])
def test_once_stage_and_dry_run_take_no_drain_and_no_loop_touches_sigterm_or_sigint(monkeypatch, capsys, usr1, mode):
    listed = [stem(3, 1, 1)]
    _drain_patches(monkeypatch, [_due()], listed)
    monkeypatch.setattr(loop, "known_exposure_ids", lambda conn, dataset, names: dict.fromkeys(names))
    term, intr = signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT)
    assert cli.main(["loop", "--run", "12", *mode]) == ExitCode.SUCCESS
    assert signal.getsignal(signal.SIGUSR1) is signal.SIG_DFL
    assert (signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT)) == (term, intr)


def test_the_loops_help_describes_the_drain_and_no_send():
    text = cli._build_parser()._subparsers._group_actions[0].choices["loop"].description
    assert "SIGUSR1" in text and "--kill-whom=main" in text and "exits 2" in text
    assert "producing" not in text and "newly official packet sets" not in loop.__doc__


def test_a_pass_cap_lowers_the_runs_per_pass_limit_and_replaces_it_only_for_an_own_bound():
    runs = {"batch": {"max_submissions_per_pass": 500}}
    assert loop.pass_cap(runs) == 500 and loop.pass_cap(runs, 2000) == 500 and loop.pass_cap(runs, 100) == 100
    assert loop.pass_cap(runs, 2000, own_bound=True) == 2000 and loop.pass_cap({}, 7) == 7
