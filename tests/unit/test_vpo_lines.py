"""What every duty's pass line and ``vpo status`` say: what it is failing on, its backlog, and when it needs attention."""

from __future__ import annotations

import datetime
import json

import pytest

from rapidpipe import vpo
from rapidpipe.cli import main as cli
from rapidpipe.exitcodes import ExitCode
from rapidpipe.science.difference.tools import ToolFailed
from rapidpipe.vpo import catalogue, failing, injected_copies, injected_score, products, schedule
from rapidpipe.vpo.store import Store
from tests.support.vpo import Versions
from tests.unit import test_vpo_arrivals as of_arrivals
from tests.unit import test_vpo_fetch as of_fetch
from tests.unit import test_vpo_products as of_products
from tests.unit.test_vpo_arrivals import world as arriving  # noqa: F401 (fixtures, here and below)
from tests.unit.test_vpo_daily import crds, jpl  # noqa: F401
from tests.unit.test_vpo_duties import soc  # noqa: F401
from tests.unit.test_vpo_fetch import world as fetching  # noqa: F401


def _tool_failure(job: int) -> str:
    output = "\n".join(f"output line {job}-{n}" for n in range(30))
    return f"difference job {job}: ToolFailed: {ToolFailed('bkgest', 35, output)}"


def _failed(reasons: list[str]) -> list[dict]:
    return [{**of_products.arrival(f"s{i}"), "admitted_at": of_products.NOW, "state": "failed", "reason": r}
            for i, r in enumerate(reasons)]


def test_a_summary_gives_the_count_and_the_five_commonest_reasons_each_a_short_line_and_is_empty_with_none():
    said = failing.summary(["common\nmore of it"] * 3 + ["x" * 1000] + [f"rare {n}" for n in range(9)] + [None])
    assert said["count"] == 14 and len(said["reasons"]) == 5
    assert said["reasons"][0] == {"reason": "common", "count": 3}
    assert all("\n" not in r["reason"] and len(r["reason"]) <= failing.LENGTH for r in said["reasons"])
    assert failing.summary([]) == {}


def test_images_whose_own_jobs_failed_alike_share_one_reason_without_the_tools_output():
    did = products.figures(_failed([_tool_failure(n) for n in (12, 13, 14)] + [
        "reference job 7 of field 9 filter 2: E: x", "reference job 8 of field 10 filter 4: E: x"]), of_products.NOW)
    assert did["failing"] == {"count": 5, "reasons": [
        {"reason": "difference: ToolFailed: bkgest exited with code 35", "count": 3}, {"reason": "reference: E: x", "count": 2}]}


def test_the_schedule_says_how_many_pages_failed_and_the_programs_they_are_of(tmp_path, soc):  # noqa: F811
    store = Store(str(tmp_path))
    assert schedule.work(store, dry=False)["failing"] == {}
    soc.down = ("segments/?program=1400",)
    soc.at += datetime.timedelta(hours=1)
    did = schedule.work(store, dry=False)
    assert did["failing"] == {"count": 2, "reasons": [{"reason": "HTTP 500: segments of programs 1400", "count": 2}]}


def test_fetch_gives_the_reason_a_version_failed_for(fetching):  # noqa: F811
    store, _, archive = fetching
    of_fetch._catalogue(store, [of_fetch._row("a", "2026-12-15T05:51:57.558")])
    archive.failing = {"a"}
    said = of_fetch._pass(fetching)["failing"]
    assert said["count"] == 1 and "HTTP Error 404: Not Found" in said["reasons"][0]["reason"]


def test_status_shows_what_a_duty_is_failing_on_apart_from_its_backlog(tmp_path, monkeypatch, capsys):
    did = {"failing": failing.summary([_tool_failure(1), _tool_failure(1)]), "backlog": 20, "oldest_hours": 3.0}
    row = vpo.Duty("thing", "supply", "", 3600, lambda store, dry: did)
    monkeypatch.setattr("rapidpipe.cli.vpo.DUTIES", {"thing": row})
    vpo.run_pass(Store(str(tmp_path)), row)
    assert cli.main(["vpo", "status", "--root", str(tmp_path)]) == ExitCode.SUCCESS
    head, line = capsys.readouterr().out.splitlines()
    at = head.index("failing")
    assert line[head.index("state"):].startswith("ok ") and line[head.index("backlog"):at].strip() == "20 (3.0h)"
    assert line[at:head.index("fresh")].strip().startswith("2 (difference") and "bkgest exited" in line[at:]


def _passes(tmp_path, soc, fetching, arriving, jpl, crds):  # noqa: F811
    """Passes of every duty, each with its name, with something outstanding and with nothing."""
    store = Store(str(tmp_path / "vpo"))
    yield "schedule", schedule.work(store, dry=False)
    yield "catalogue", catalogue.run(store, Versions(store), dry=False)

    archive = fetching[2]
    of_fetch._catalogue(fetching[0], [of_fetch._row("a", "2026-12-15T05:51:57.558")])
    archive.serves, archive.failing = {"a": "2026-12-15T05:51:56.091"}, {"a"}
    yield "fetch", of_fetch._pass(fetching)
    archive.failing = set()
    of_fetch.after_an_hour(fetching)
    yield "fetch", of_fetch._pass(fetching)

    listed, _, arrive = arriving
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("RAPID_PARAMETER_PATH", "/no-file/pipeline")    # ``jpl`` names one whose rules would join the test's
        yield "arrivals", arrive()
        of_arrivals._put(listed, "exposures", [of_arrivals._row("a", "2026-12-14T11:00:00")])
        yield "arrivals", arrive(dry=True)
        yield "arrivals", arrive()

    for rows in ([], [of_products.arrival("a")]):
        yield "products", products.run(of_products.FakeRecord(rows), of_products.FakePlanner(), of_products.SETTINGS,
                                       dry=False, now=of_products.NOW)
    for labels in ([], ["2"]):
        record = _Copies(labels)
        yield "injected-copies", injected_copies.run(record, record, dry=False, now=of_products.NOW)
    for owed in ([], [{"file_set": "a", "ended": of_products.NOW}]):
        yield "injected-score", injected_score.run(_Pairs(owed), _unread, dry=False, now=of_products.NOW)
    jpl["clock"] = jpl["clock"].replace(hour=15)
    for name in ("solar-system", "calibration"):
        for dry in (True, False):
            yield name, vpo.run_pass(store, vpo.DUTIES[name], dry=dry)["did"]


def _unread(row):
    raise FileNotFoundError("its truth")


class _Pairs:
    """The score's record, with the pairs owed one."""

    def __init__(self, owed: list[dict]):
        self._owed, self.conn = owed, self

    def owed(self):
        return self._owed

    def rollback(self):
        pass


class _Copies:
    """The injected copies' record and supply in one, with one arrival owed a copy and nothing of it to be read."""

    def __init__(self, labels: list[str]):
        self.labels, self.row = labels, {
            "version": "2", "file_set": "a", "kept_url": "a/b.asdf", "admitted_at": of_products.NOW, "state": None,
            "reason": None, "sources": None, "renders": 0}

    def versions(self):
        return self.labels

    def owed(self):
        return [self.row]

    def sideless(self):
        return 0

    def uncounted(self):
        return []

    def write(self, row, **values):
        row.update(values)

    def root(self, version):
        return "/nonexistent"

    def frame(self, url):
        raise ValueError("unread")


def test_every_duty_whose_row_defines_a_backlog_gives_it_and_its_age_as_numbers_and_no_other_gives_either(
        tmp_path, soc, fetching, arriving, jpl, crds):  # noqa: F811
    seen: dict[str, set[bool]] = {}
    for name, did in _passes(tmp_path, soc, fetching, arriving, jpl, crds):
        did = json.loads(json.dumps(did))
        if vpo.DUTIES[name].backlog.startswith("none"):
            assert not {"backlog", "oldest_hours"} & set(did), name
            seen[name] = {True, False}
            continue
        assert type(did["backlog"]) is int and "oldest_hours" in did, name
        aged = did["backlog"] > 0 and "age is not known" not in vpo.DUTIES[name].backlog
        assert type(did["oldest_hours"]) in ((int, float) if aged else (type(None),)), name
        seen.setdefault(name, set()).add(did["backlog"] > 0)
    assert seen == {name: {True, False} for name in vpo.DUTIES}


def test_a_pass_of_every_duty_leaves_one_table_in_the_store_the_exposures(tmp_path, soc, fetching, arriving, jpl, crds):  # noqa: F811
    assert {name for name, _ in _passes(tmp_path, soc, fetching, arriving, jpl, crds)} == set(vpo.DUTIES)
    assert [path.name for path in tmp_path.rglob("*.parquet") if "vpo" in path.parts] == ["exposures.parquet"]


@pytest.mark.parametrize("name", list(vpo.DUTIES))
def test_a_duty_needs_attention_after_three_intervals_a_polled_one_after_3_hours_and_a_daily_one_after_27(tmp_path, name):
    store, duty = Store(str(tmp_path)), vpo.DUTIES[name]
    worked = datetime.datetime(2026, 12, 20, 14, 0)
    vpo._record(store, name, seen=worked.strftime(vpo.STAMP), worked=worked.strftime(vpo.STAMP))
    hours = 27 if duty.at else 3 if duty.group == "supply" else 0.25
    limit = datetime.timedelta(hours=hours)

    def attention(after):
        return vpo.due(store, [duty.group], (worked + after).strftime(vpo.STAMP))["attention"]
    assert name not in attention(limit)
    assert name in attention(limit + datetime.timedelta(minutes=1))
