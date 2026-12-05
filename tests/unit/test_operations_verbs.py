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
