"""The real kete, offline: the solar-system match never reaches the network (rapid_docs decision-kete-1x).

kete 3.3.0 downloaded its SPICE kernels from JPL on ``import kete`` whenever its cache lacked
them, and hid a failed download, so every Batch packet job, starting with an empty cache,
queried JPL. These tests run the installed kete, not tests/support/fakekete.py, in a fresh
interpreter (an import earlier in the session would hide an import-time download), with an
empty kete cache and every socket connection and name lookup refused and recorded before
kete is imported. A kete that reaches for the network on the packet path fails them; kete
3.3.0 fails at its import.

CI installs kete from requirements.txt (1.1.0 from PyPI); the image's 1.1.5 is checked the
same way, with its kernels, by the EC2 acceptance script. Skipped where kete is not installed.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(importlib.util.find_spec("kete") is None, reason="kete is not installed")

REPO = Path(__file__).resolve().parents[2]

#: The guard and the calls, run in a fresh interpreter. It prints one JSON line: the network
#: attempts at each step and what each call raised.
SCRIPT = textwrap.dedent("""
    import json, socket, sys
    attempts = []

    class NetworkRefused(BaseException):
        # Not an Exception: kete 3.3.0 retries a failed download with backoff and suppresses
        # Exception, so an OSError here would hang the import; this ends the step at once.
        pass

    def refuse_connect(self, address):
        attempts.append(f"connect {address!r}")
        raise NetworkRefused(f"connect {address!r}")

    def refuse_lookup(host, *args, **kwargs):
        attempts.append(f"getaddrinfo {host!r}")
        raise NetworkRefused(f"getaddrinfo {host!r}")

    socket.socket.connect = refuse_connect
    socket.getaddrinfo = refuse_lookup
    out = {}

    def step(name, call):
        before = len(attempts)
        try:
            call()
            out[name] = {"raised": None}
        except (Exception, NetworkRefused) as exc:
            out[name] = {"raised": f"{type(exc).__name__}: {exc}"[:300]}
        out[name]["attempts"] = attempts[before:]

    step("import", lambda: __import__("kete"))
    if out["import"]["raised"]:                        # nothing further to run without kete
        print(json.dumps(out))
        sys.exit(0)
    import kete
    from rapidpipe.science.alerts import kona
    step("kona._kete", kona._kete)                     # refuses: no kernels in the empty cache
    kona._kete = lambda: kete                          # past the refusal, to run kete itself
    eph = kona.Ephemeris("2026-12-01T12:00:00.000", 61375.5, "Ecliptic",
                         (1.5e8, 0.0, 0.0), (0.0, 30.0, 0.0))
    step("observer_state", lambda: kona.observer_state(eph))
    t = kete.Time.from_mjd(61370.5)
    state = kete.State("probe", t, kete.Vector([2.5, 0.1, 0.0], frame=kete.Frames.Ecliptic),
                       kete.Vector([0.0, 0.011, 0.0], frame=kete.Frames.Ecliptic), center_id=10)
    step("predict", lambda: kona.predict([state], {}, eph, 10.0, 5.0))
    step("ingest_day", lambda: kona.ingest_day(sys.argv[1], "20261201"))
    print(json.dumps(out))
""")


@pytest.fixture(scope="module")
def offline(tmp_path_factory):
    """One run of the script: an empty KETE_CACHE_DIR, no network."""
    tmp = tmp_path_factory.mktemp("kete-offline")
    (tmp / "cache").mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AWS_", "KETE_"))}
    env.update(KETE_CACHE_DIR=str(tmp / "cache"), PYTHONPATH=str(REPO), PYTHONDONTWRITEBYTECODE="1")
    done = subprocess.run([sys.executable, "-c", SCRIPT, str(tmp / "ss")], cwd=tmp, env=env,
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def ran(offline: dict, step: str) -> dict:
    """A step's outcome, or a failure saying it never ran because importing kete failed first."""
    if step not in offline:
        pytest.fail(f"{step} not run: importing kete failed first, {offline['import']}")
    return offline[step]


def test_importing_kete_with_an_empty_cache_makes_no_network_attempt(offline):
    """kete 3.3.0 fails here: its import fetched de440s, five asteroid kernels and the Earth PCK
    (measured 2026-12-04: its first act is a lookup of naif.jpl.nasa.gov)."""
    assert offline["import"] == {"raised": None, "attempts": []}


def test_the_match_refuses_to_run_without_its_kernels_and_asks_no_one_for_them(offline):
    step = ran(offline, "kona._kete")
    assert step["attempts"] == []
    assert "no SPICE kernels at" in step["raised"]


def test_ketes_own_calls_on_the_packet_path_fail_without_kernels_and_without_the_network(offline):
    """With no kernels, kete cannot place the observer: the match fails loudly and the packet
    stage records it as not run. Neither call may try to download what is missing."""
    for name in ("observer_state", "predict"):
        step = ran(offline, name)
        assert step["attempts"] == [], name
        assert step["raised"], f"{name} returned without its kernels"


def test_the_daily_ingest_reaches_only_jpls_small_body_database_for_its_orbit_table(offline):
    """The ingest is the one step meant to use the network: the orbit table (JPL's SBDB, which
    `dev` calls the MPC's). The kernels check comes first, so with an empty cache it refuses
    before fetching anything; it must not reach for kernels either way."""
    step = ran(offline, "ingest_day")
    assert all("ssd-api.jpl.nasa.gov" in a for a in step["attempts"]), step["attempts"]
    assert step["raised"]
