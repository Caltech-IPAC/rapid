"""``rapidpipe vpo run``: a held pass reaches the database and does no work; unheld, it is not built."""

from __future__ import annotations

import json
import threading
import time

import pytest

from rapidpipe.cli import main as cli
from rapidpipe.cli import vpo
from rapidpipe.db.connection import ConnectionUnavailable
from rapidpipe.exitcodes import ExitCode


class _Database:
    """A connection that answers, or refuses with ``error``; ``statements`` is what it was asked."""

    def __init__(self, error=None):
        self.error, self.statements = error, []

    def connect(self, **_):
        if self.error:
            raise self.error
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def cursor(self):
        return self

    def execute(self, statement):
        self.statements.append(statement)


@pytest.fixture
def database(monkeypatch):
    def use(error=None):
        db = _Database(error)
        monkeypatch.setattr(vpo, "connect", db.connect)
        return db
    return use


def test_a_held_pass_reaches_the_database_and_admits_and_submits_nothing(database, capsys):
    db = database()
    assert cli.main(["vpo", "run", "--hold", "--once"]) == ExitCode.SUCCESS
    summary = json.loads(capsys.readouterr().out)
    assert db.statements == ["SELECT 1"]
    assert (summary["pass"], summary["admitted"], summary["submitted"]) == (1, 0, 0)
    assert "unreachable" not in summary


def test_a_pass_the_database_refuses_says_so_and_the_command_stays(database, capsys):
    database(ConnectionUnavailable("no route to the pooler"))
    assert cli.main(["vpo", "run", "--hold", "--once"]) == ExitCode.SUCCESS
    assert json.loads(capsys.readouterr().out)["unreachable"] == "no route to the pooler"


def test_no_pass_reaching_the_database_for_patience_exits_75(database):
    database(ConnectionUnavailable("no route to the pooler"))
    assert cli.main(["vpo", "run", "--hold", "--interval", "0.01", "--patience", "0.05"]) == ExitCode.TRANSIENT_FAILURE


def test_the_command_is_resident_until_told_to_stop(database, capsys):
    database()
    stop = threading.Event()
    args = cli._build_parser().parse_args(["vpo", "run", "--hold", "--interval", "0.01"])
    worker = threading.Thread(target=vpo.run_held, args=(args, stop))
    worker.start()
    time.sleep(0.2)
    assert worker.is_alive()
    stop.set()
    worker.join(2)
    assert not worker.is_alive()
    assert len(capsys.readouterr().out.splitlines()) > 2


def test_without_hold_the_command_is_not_built(capsys):
    assert cli.main(["vpo", "run"]) == ExitCode.NOT_IMPLEMENTED
    assert "--hold" in capsys.readouterr().err
