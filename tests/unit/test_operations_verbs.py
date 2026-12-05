"""The operations verbs' draft contract: each is declared, documents itself and exits 69 until built."""

from __future__ import annotations

import pytest

from rapidpipe.cli import main as cli
from rapidpipe.exitcodes import ExitCode

VERBS = [
    ["arrival", "scan", "--run", "1"],
    ["arrival", "list"],
    ["arrival", "show", "r0034201001001004001_0001_wfi01_f158"],
    ["vpo", "run", "--run", "1", "--dry-run"],
    ["vpo", "run", "--run", "1", "--job-definition", "d"],
    ["status"],
    ["status", "latency"],
    ["status", "--collect"],
    ["run", "list"],
    ["job", "list", "--run", "1"],
    ["logs", "job", "1"],
    ["logs", "vpo"],
    ["logs", "scheduled-job", "arrival-scan"],
    ["report"],
]


@pytest.mark.parametrize("argv", VERBS, ids=" ".join)
def test_a_declared_verb_parses_and_says_it_is_not_built(argv, capsys):
    assert cli.main(argv) == ExitCode.NOT_IMPLEMENTED
    assert "not built yet" in capsys.readouterr().err


@pytest.mark.parametrize("argv", sorted({tuple(a for a in v[:2] if a.isalpha()) for v in VERBS}), ids=" ".join)
def test_a_declared_verb_prints_its_help(argv, capsys):
    with pytest.raises(SystemExit) as stop:
        cli.main([*argv, "--help"])
    assert stop.value.code == 0
    assert len(capsys.readouterr().out) > 200


@pytest.mark.parametrize("argv", [
    ["vpo", "run", "--run", "1"],                   # Batch needs a job definition
    ["status", "platform", "--collect"],            # collecting reads no area
    ["logs", "job"],                                # which job
    ["logs", "vpo", "3"],                           # there is one VPO
], ids=" ".join)
def test_an_invocation_that_cannot_be_meant_is_a_usage_error(argv):
    assert cli.main(argv) == ExitCode.USAGE


@pytest.fixture
def vpo(monkeypatch, capsys):
    """``vpo run --hold --once`` against a faked run row; returns (exit code, the summary line)."""
    import contextlib
    import json

    from rapidpipe import foundation
    from rapidpipe.cli import operations

    def run(row, lock="free"):
        monkeypatch.setattr(operations, "connect", lambda **_: contextlib.nullcontext())
        monkeypatch.setattr(operations, "maintenance_lock_holder", lambda: lock)
        if isinstance(row, Exception):
            def run_show(conn, run_id):
                raise row
        else:
            def run_show(conn, run_id):
                return {"survey": "S", "dataset": "flight", "stopped": None, "live": 7, **row}
        monkeypatch.setattr(foundation, "run_show", run_show)
        code = cli.main(["vpo", "run", "--run", "3", "--hold", "--once", "--patience", "0"])
        out = capsys.readouterr().out
        return code, json.loads(out) if out else None
    return run


def test_a_held_pass_reaches_the_database_and_submits_nothing(vpo):
    code, summary = vpo({})
    assert code == ExitCode.SUCCESS
    assert (summary["held"], summary["admitted"], summary["submitted"]) == ("--hold", 0, 0)
    assert summary["maintenance"] == "free" and "unreachable" not in summary


def test_the_vpo_refuses_a_run_that_is_not_live(vpo):
    assert vpo({"live": None})[0] == ExitCode.USAGE


def test_the_vpo_refuses_a_stopped_run(vpo):
    import datetime
    stopped = {"stopped": datetime.datetime(2026, 12, 5), "stopped_by": "a", "stopped_why": "b"}
    assert vpo(stopped)[0] == ExitCode.FAILURE


def test_a_database_unreachable_past_patience_exits_75(vpo, monkeypatch):
    import time

    from rapidpipe.db.connection import ConnectionUnavailable
    ticks = iter(range(0, 1000, 10))
    monkeypatch.setattr(time, "monotonic", lambda: next(ticks))
    assert vpo(ConnectionUnavailable("no route"))[0] == ExitCode.TRANSIENT_FAILURE
