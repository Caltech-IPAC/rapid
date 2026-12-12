"""scripts/check.py: honest result states, deterministic samples, the exit status.

Contracts: a check that examined nothing, or had nothing in scope, is ``not
applicable``, never ``passed``; a sample with no failure is ``sample
passed``, never ``passed``; every item in scope with no failure is
``passed``; a counter-example is ``failed`` however the check ended; a
budget overrun is ``not completed`` with the count examined by then, and a
whole-run database check over its budget has its query cancelled; a
sample picks the same items every time, both ends and evenly between, every
stratum represented; ``forced --full`` is refused above its row limit; the
exit status is 1 on any failure, else 2 on any check not completed, else 0;
a count read from a SQL sum is an int, so ``--json`` can write it.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import threading
import time
from decimal import Decimal
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))
_SPEC = importlib.util.spec_from_file_location("check", SCRIPTS / "check.py")
check = sys.modules["check"] = importlib.util.module_from_spec(_SPEC)   # its dataclasses look it up
_SPEC.loader.exec_module(check)


def fake(items: list, examine, sample: int | None = 2):
    """A check over ``items`` with ``examine`` (an item -> its failures), as the real ones are built."""
    def run(run_id, k, deadline, opts):
        chosen = items if k is None else check.quantile_pick(items, k)
        examined, failures, stopped = check.over(chosen, examine, deadline)
        return examined, len(items), failures, stopped
    return check.Check("fake", "a contract", "items", "items", sample, run)


def test_nothing_in_scope_is_not_applicable_never_passed():
    result = check.perform(fake([], lambda i: []), 1, None, None, {})
    assert (result.state, result.examined, result.of) == ("not applicable", 0, 0)


def test_examining_nothing_of_a_scope_is_not_applicable_not_passed():
    assert check.state(0, 5, failed=False, stopped=False) == "not applicable"
    assert check.state(0, None, failed=False, stopped=False) == "not applicable"


def test_a_sample_with_no_failure_is_sample_passed_and_every_item_passed():
    items = list(range(10))
    assert check.perform(fake(items, lambda i: []), 1, 3, None, {}).state == "sample passed"
    assert check.perform(fake(items, lambda i: []), 1, None, None, {}).state == "passed"
    assert check.perform(fake(items, lambda i: []), 1, 10, None, {}).state == "passed"   # a sample of all
    assert check.state(4, None, failed=False, stopped=False) == "sample passed"           # scope unknown


def test_a_counter_example_fails_and_is_reported_first():
    result = check.perform(fake(list(range(5)), lambda i: [f"item {i} bad"] if i >= 3 else []), 1, None, None, {})
    assert (result.state, result.first_failure, result.examined) == ("failed", "item 3 bad", 5)
    assert check.state(2, 5, failed=True, stopped=True) == "failed"


def test_a_budget_overrun_is_not_completed_with_the_count_examined():
    def slow(i):
        time.sleep(0.2)
        return []
    result = check.perform(fake(list(range(10)), slow), 1, None, 0.5, {})
    assert result.state == "not completed" and result.stopped == "budget"
    assert 1 <= result.examined < 10 and result.of == 10


def test_an_error_stops_a_check_as_not_completed_naming_it():
    def broken(i):
        if i == 2:
            raise RuntimeError("no such file")
        return []
    result = check.perform(fake(list(range(5)), broken), 1, None, None, {})
    assert result.state == "not completed" and 2 <= result.examined < 5   # items already run still count
    assert "no such file" in result.stopped


def test_a_whole_run_check_over_its_budget_has_its_query_cancelled(monkeypatch):
    cancelled = threading.Event()

    class Conn:
        def cancel(self):
            cancelled.set()

    def query_until_cancelled():
        if cancelled.wait(5):
            raise RuntimeError("canceling statement due to user request")
        return True

    monkeypatch.setattr(check, "conn", lambda: Conn())
    failures, stopped = check.whole(query_until_cancelled, time.monotonic() + 0.2)
    assert cancelled.is_set() and (failures, stopped) == ([], "budget")


def test_a_whole_run_check_returns_its_failures(monkeypatch):
    monkeypatch.setattr(check, "conn", lambda: None)
    assert check.whole(lambda: check.vr.report("x", ["first", "second"], "", 0.0), None) == (["first", "second"],
                                                                                         None)


def test_a_sample_is_the_same_items_every_time_both_ends_and_evenly_between():
    items = list(range(101))
    assert check.quantile_pick(items, 5) == [0, 25, 50, 75, 100] == check.quantile_pick(items, 5)
    assert check.quantile_pick(items, 1) == [50]
    assert check.quantile_pick(items[:3], 20) == [0, 1, 2]
    assert len(set(check.quantile_pick(list(range(21)), 20))) == 20


def test_a_stratified_sample_takes_every_stratum_in_proportion():
    jobs = [("intake", i) for i in range(80)] + [("packet", i) for i in range(18)] + [("psf", 0), ("psf", 1)]
    picked = check.stratified(jobs, 10, lambda j: j[0])
    by = {s: [j for j in picked if j[0] == s] for s in ("intake", "packet", "psf")}
    assert (len(by["intake"]), len(by["packet"]), len(by["psf"])) == (8, 1, 1)
    assert picked == check.stratified(jobs, 10, lambda j: j[0])


def test_forced_in_full_is_refused_above_its_row_limit(monkeypatch, capsys):
    monkeypatch.setattr(check.vr, "q", lambda sql, params=(): [{"forced_rows": check.FORCED_FULL_ROWS + 1}])
    with pytest.raises(SystemExit) as stop:
        check.main(["--run", "1", "--only", "forced", "--full"])
    assert stop.value.code == 64 and "holds every one in memory" in capsys.readouterr().err


def result(state: str) -> check.Result:
    return check.Result("c", state, 1, "items", 1, None, None, 0.0)


@pytest.mark.parametrize("states, code", [(["passed", "sample passed", "not applicable"], 0),
                                          (["passed", "not completed"], 2),
                                          (["not completed", "failed", "passed"], 1)],
                         ids=["clean", "not-completed", "failed"])
def test_the_exit_status_is_1_on_a_failure_else_2_on_one_not_completed(states, code):
    assert check.exit_status([result(s) for s in states]) == code


def test_a_count_from_a_sql_sum_is_an_int_that_json_can_write(monkeypatch):
    """Run 349's ``bytes --json``: ``of`` came from ``sum(...::bigint)`` as a Decimal and ``json.dumps`` refused it."""
    monkeypatch.setattr(check.vr, "q", lambda sql, params: [{"n": Decimal(758450)}])
    of = check.count("SELECT 1 n", ())
    assert of == 758450 and type(of) is int
    json.dumps({"of": of})
