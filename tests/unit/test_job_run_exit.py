"""``job run``'s exit code after publishing: the one ``job wait`` gives the same job.

Contracts: a job published unbound only because its run is not live exits
0 from both; one published but refused for any other reason exits 1 from
both, its run live or not; ``job run`` names the refusal on stderr either way.
A run or job the foundation does not find exits 64; any other lookup
error from stage code (a ``KeyError``) is a bug and exits 70. A stage
module whose import fails on a missing dependency is that failure (70),
not "no such stage" (64), which only the stage's own module missing is.
"""

from __future__ import annotations

import contextlib
import importlib

import pytest

from rapidpipe import foundation
from rapidpipe.cli import main as cli
from rapidpipe.exitcodes import ExitCode


@pytest.fixture()
def job_run(monkeypatch, capsys):
    """Run ``job run --job 5`` with ``run_job`` returning ``result``; give the exit code and stderr."""
    monkeypatch.setenv("RAPIDPIPE_OUTPUTS_ROOT", "s3://outputs/foundation")
    monkeypatch.setattr(cli, "connect", lambda **_: contextlib.nullcontext())
    monkeypatch.setattr(foundation, "job_show", lambda conn, job: {"run": 3, "stage": "trivial"})
    monkeypatch.setattr(cli, "_stage_run", lambda stage: None)

    def invoke(result):
        monkeypatch.setattr(foundation, "run_job", lambda *args, **kwargs: {"job": 5, "attempt": 1, **result})
        code = cli.main(["job", "run", "--job", "5"])
        return code, capsys.readouterr().err

    return invoke


class Rows:
    """A connection whose cursor gives ``job wait`` job 5 of run 3 with ``refusal``, and whether the run is live."""

    def __init__(self, refusal, live):
        self.refusal, self.live, self.sql = refusal, live, ""

    def cursor(self, **_):
        return contextlib.nullcontext(self)

    def commit(self):
        pass

    def execute(self, sql, params=None):
        self.sql = sql

    def _rows(self):
        if "FROM official" in self.sql:
            return [{"?column?": 1}] if self.live else []
        return [{"id": 5, "run": 3, "refusal": self.refusal}]

    def fetchall(self):
        return self._rows()

    def fetchone(self):
        return next(iter(self._rows()), None)


NOT_LIVE = "run 3 is not live for its survey and dataset"


@pytest.mark.parametrize("refusal, live, code", [
    pytest.param(None, True, ExitCode.SUCCESS, id="bound"),
    pytest.param("binding 12 is no longer open", True, ExitCode.FAILURE, id="refused, run live"),
    pytest.param(NOT_LIVE, False, ExitCode.SUCCESS, id="unbound, run not live"),
    pytest.param("the stage's own reason", False, ExitCode.FAILURE, id="refused by its stage, run not live")])
def test_job_run_and_job_wait_exit_alike_for_the_same_published_job(job_run, monkeypatch, refusal, live, code):
    ran, err = job_run({"published": True, "group": None, "refusal": refusal, "live": live})
    assert refusal is None or refusal in err
    monkeypatch.setattr(cli, "connect", lambda **_: contextlib.nullcontext(Rows(refusal, live)))
    monkeypatch.setattr(cli.launch, "batch_client", lambda: None)
    monkeypatch.setattr(cli.loop, "wait", lambda *args: {"states": {5: "published"}, "ended": True, "seconds": 0})
    assert (ran, cli.main(["job", "wait", "--job", "5"])) == (code, code)


def _raising(exc):
    def run_job(*args, **kwargs):
        raise exc
    return run_job


def test_a_job_the_foundation_does_not_find_exits_64(job_run, monkeypatch):
    monkeypatch.setattr(foundation, "run_job", _raising(foundation.NotFound("job 5 does not exist")))
    assert cli.main(["job", "run", "--job", "5"]) == ExitCode.USAGE


def test_a_key_error_from_stage_code_exits_70(job_run, monkeypatch):
    monkeypatch.setattr(foundation, "run_job", _raising(KeyError("dq")))
    assert cli.main(["job", "run", "--job", "5"]) == ExitCode.STAGE_ERROR


def _import_failing(name):
    def import_module(module_name):
        raise ModuleNotFoundError(f"No module named {name!r}", name=name)
    return import_module


def test_a_stage_whose_dependency_is_missing_fails_70_not_not_implemented(monkeypatch):
    monkeypatch.setattr(importlib, "import_module", _import_failing("astropy"))
    with pytest.raises(ModuleNotFoundError):
        cli._stage_run("psf")


def test_a_stage_whose_own_module_is_missing_is_a_usage_error(monkeypatch):
    monkeypatch.setattr(importlib, "import_module", _import_failing("rapidpipe.stages.psf"))
    with pytest.raises(cli.CommandExit) as raised:
        cli._stage_run("psf")
    assert raised.value.code == ExitCode.USAGE
