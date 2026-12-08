"""The image build's consumer gate: what it counts as an outside attempt, and what fails it.

The gate itself runs in the built image (``containers/rapid-pipeline/build.sh``), with the kernel
set, the model and a tracer; here its reading of a trace and its verdicts are checked on the lines
``strace`` writes, and ``build.sh``'s handling of a gate that fails on a stand-in container engine.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
from pathlib import Path

import pytest

RECIPE = Path(__file__).resolve().parents[2] / "containers" / "rapid-pipeline"


@pytest.fixture(scope="module")
def gate():
    spec = importlib.util.spec_from_file_location("consumer_gate", RECIPE / "consumer-gate.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


#: Lines as strace 6.12 wrote them (``-f -o``), one per kind of call and address.
OUTSIDE = """\
101 connect(3, {sa_family=AF_INET, sin_port=htons(443), sin_addr=inet_addr("203.0.113.9")}, 16) = -1 ENETUNREACH (Network is unreachable)
101 sendto(3, "\\0224\\1\\0", 29, 0, {sa_family=AF_INET, sin_port=htons(53), sin_addr=inet_addr("192.0.2.53")}, 16) = -1 ENETUNREACH (Network is unreachable)
102 sendmsg(3, {msg_name={sa_family=AF_INET, sin_port=htons(4000), sin_addr=inet_addr("198.51.100.7")}, msg_namelen=16, msg_iov=[{iov_base="hello", iov_len=5}], msg_iovlen=1, msg_controllen=0, msg_flags=0}, 0) = 5
103 connect(4, {sa_family=AF_INET6, sin6_port=htons(443), sin6_flowinfo=htonl(0), inet_pton(AF_INET6, "2001:db8::1", &sin6_addr), sin6_scope_id=0}, 28) = 0
103 connect(7, {sa_family=AF_INET, sin_port=htons(53), sin_addr=inet_addr("127.0.0.1")}, 16) = 0
"""

LOCAL = """\
101 connect(5, {sa_family=AF_INET, sin_port=htons(9), sin_addr=inet_addr("127.0.0.1")}, 16) = 0
101 connect(6, {sa_family=AF_INET6, sin6_port=htons(9), sin6_flowinfo=htonl(0), inet_pton(AF_INET6, "::1", &sin6_addr), sin6_scope_id=0}, 28) = 0
101 connect(8, {sa_family=AF_UNIX, sun_path="/var/run/nscd/socket"}, 23) = -1 ENOENT (No such file or directory)
101 sendto(3, [{nlmsg_len=20, nlmsg_type=RTM_GETADDR}], 20, 0, {sa_family=AF_NETLINK, nl_pid=0, nl_groups=00000000}, 12) = 20
101 sendto(3, "x", 1, MSG_NOSIGNAL, NULL, 0) = 1
101 +++ exited with 0 +++
"""


def test_an_attempt_is_any_traced_call_to_an_address_outside_the_loopback_whatever_it_returned(gate):
    """A connection, an addressed send and a message's destination each count, on IPv4 and IPv6,
    whether the call failed or succeeded; a lookup counts even when the resolver is the loopback."""
    found = gate.attempts(OUTSIDE)
    assert [(a["pid"], a["address"], a["port"], a["lookup"]) for a in found] == [
        (101, "203.0.113.9", 443, False), (101, "192.0.2.53", 53, True), (102, "198.51.100.7", 4000, False),
        (103, "2001:db8::1", 443, False), (103, "127.0.0.1", 53, True)]
    assert found[0]["result"].startswith("-1 ENETUNREACH") and found[3]["result"] == "0"


def test_calls_that_stay_on_the_host_are_not_attempts(gate):
    assert gate.attempts(LOCAL) == []


def test_a_call_another_thread_interrupted_keeps_its_address_and_takes_its_result_from_the_resumed_line(gate):
    split = ('201 connect(9, {sa_family=AF_INET, sin_port=htons(80), sin_addr=inet_addr("203.0.113.9")}, 16 <unfinished ...>\n'
             '202 connect(5, {sa_family=AF_INET, sin_port=htons(9), sin_addr=inet_addr("127.0.0.1")}, 16) = 0\n'
             "201 <... connect resumed>) = -1 ENETUNREACH (Network is unreachable)\n")
    (attempt,) = gate.attempts(split)
    assert (attempt["pid"], attempt["address"]) == (201, "203.0.113.9") and "ENETUNREACH" in attempt["result"]


def canary_line(gate, result="-1 ENETUNREACH (Network is unreachable)"):
    address, port = gate.CANARY
    return f'301 connect(3, {{sa_family=AF_INET, sin_port=htons({port}), sin_addr=inet_addr("{address}")}}, 16) = {result}\n'


def test_a_consumer_fails_on_an_attempt_though_it_returned_its_result_and_on_no_result_though_it_was_silent(gate):
    result = {"scored": 20}
    assert gate.verdict("realbogus", 0, result, []) == []
    (why,) = gate.verdict("realbogus", 0, result, gate.attempts(OUTSIDE)[:1])
    assert "203.0.113.9 port 443" in why
    assert gate.verdict("realbogus", 0, None, []) != []          # skipped: no result
    assert gate.verdict("realbogus", 1, result, []) != []


def test_the_gate_fails_when_its_own_trace_does_not_hold_the_canary_s_attempt(gate):
    """The self-check: the canary passes only with its attempt traced and refused as unreachable
    (the network removed); inverted, the same attempt fails the gate naming the address."""
    seen = gate.attempts(canary_line(gate))
    assert gate.verdict("canary", 0, {"child_exit": 0}, seen) == []
    (blind,) = gate.verdict("canary", 0, {"child_exit": 0}, [])
    assert "the tracer sees nothing" in blind
    (networked,) = gate.verdict("canary", 0, {"child_exit": 0}, gate.attempts(canary_line(gate, "-1 EINPROGRESS (Operation now in progress)")))
    assert "network removed" in networked
    (inverted,) = gate.verdict("canary", 0, {"child_exit": 0}, seen, invert_self_check=True)
    assert gate.CANARY[0] in inverted
    # an attempt elsewhere by the canary's process tree is still an attempt
    assert any("203.0.113.9" in why for why in gate.verdict("canary", 0, {"child_exit": 0}, seen + gate.attempts(OUTSIDE)[:1]))


ENGINE = """#!/usr/bin/env bash
# A container engine that builds anything and whose `run` exits as GATE_EXIT says.
echo "$@" >> "$ENGINE_CALLS"
case $1 in run) exit "${GATE_EXIT:-0}" ;; images) echo sha256:0 ;; esac
"""


@pytest.mark.parametrize("gate_exit, stand_in, built", [(0, False, True), (1, False, False), (1, True, True)])
def test_a_build_whose_gate_fails_removes_its_tag_and_exits_non_zero_and_only_a_stand_in_build_runs_none(
        tmp_path, gate_exit, stand_in, built):
    """``build.sh`` is the one place a release image is made: it must not end 0, nor leave the
    tag its caller would push, when the gate did not pass."""
    tools = tmp_path / "bin"
    tools.mkdir()
    for name, text in (("engine", ENGINE), ("strace", "#!/bin/sh\n")):
        (tools / name).write_text(text)
        (tools / name).chmod(0o755)
    calls = tmp_path / "calls"
    calls.touch()
    env = {**os.environ, "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}", "ENGINE_CALLS": str(calls),
           "GATE_EXIT": str(gate_exit), "TMPDIR": str(tmp_path)}
    done = subprocess.run([str(RECIPE / "build.sh"), "HEAD", "--allow-dirty", "--base", "base", "--tag", "image:t",
                           "--engine", "engine", *(["--install-requirements"] if stand_in else [])],
                          capture_output=True, text=True, env=env)
    ran = [line.split()[0] for line in calls.read_text().splitlines()]
    assert (done.returncode == 0) is built, done.stderr
    assert ("TAG=image:t" in done.stdout) is built
    assert ("run" in ran) is not stand_in
    assert ("rmi" in ran) is not built
    if gate_exit == 0:       # the inputs are read with the network, the consumers run without it
        reads, consumers = [line for line in calls.read_text().splitlines() if line.startswith("run ")]
        assert "--network=none" not in reads and " fetch " in reads
        assert "--network=none" in consumers and " run " in consumers
