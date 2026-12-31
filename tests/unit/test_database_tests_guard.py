"""The database-backed tests refuse a database that is not local, before anything connects."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from tests.support.localdb import refusal

REPOSITORY = Path(__file__).resolve().parents[2]
ELSEWHERE = "192.0.2.1"      # reserved for documentation: no host has it


@pytest.fixture(autouse=True)
def _names(monkeypatch):
    """Two names besides the literal addresses, resolved without a resolver."""
    real, names = socket.getaddrinfo, {"localhost": "127.0.0.1", "db.example": ELSEWHERE}
    monkeypatch.setattr(socket, "getaddrinfo",
                        lambda host, *args, **kw: real(names.get(host, host), *args, **kw))


@pytest.mark.parametrize("environ", [
    {"PGHOST": "127.0.0.1"},
    {"PGHOST": "::1"},
    {"PGHOST": "localhost"},
    {"PGHOST": "/var/run/postgresql"},
    {"PGHOST": "localhost", "PGHOSTADDR": "127.0.0.1"},
])
def test_a_local_database_is_taken(environ):
    assert refusal(environ) is None


@pytest.mark.parametrize("environ, named", [
    ({}, "PGHOST"),
    ({"PGHOST": "db.example"}, "db.example"),
    ({"PGHOST": ELSEWHERE}, ELSEWHERE),
    ({"PGHOST": "127.0.0.1,db.example"}, "db.example"),
    ({"PGHOST": "127.0.0.1", "PGHOSTADDR": ELSEWHERE}, "PGHOSTADDR"),
    ({"PGHOST": "/var/run/postgresql", "PGHOSTADDR": ELSEWHERE}, "PGHOSTADDR"),
    ({"PGHOST": "127.0.0.1", "PGSERVICE": "elsewhere"}, "PGSERVICE"),
])
def test_any_other_is_refused_by_the_variable_or_host_at_fault(environ, named):
    assert named in refusal(environ)


@pytest.mark.parametrize("conftest", ["tests.db.conftest", "tests.cli.conftest"])
def test_no_test_of_either_suite_starts_against_a_database_elsewhere(conftest, tmp_path):
    """Any test under the suite's fixtures, one that asks for no connection included."""
    (tmp_path / "conftest.py").write_text(f"from {conftest} import *\n")
    (tmp_path / "test_one.py").write_text(
        "from pathlib import Path\n\ndef test_one():\n    Path(__file__).with_name('ran').touch()\n")
    environ = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(tmp_path)],
                          cwd=tmp_path, capture_output=True, text=True,
                          env={**environ, "PGHOST": ELSEWHERE, "PYTHONPATH": str(REPOSITORY)})
    assert done.returncode == 1, done.stdout + done.stderr
    assert f"PGHOST names {ELSEWHERE}" in done.stdout
    assert not (tmp_path / "ran").exists()
