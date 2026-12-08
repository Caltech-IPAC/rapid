"""Every way a pipeline process starts leaves it unable to contact an outside host on a library's own initiative.

The two settings are made once, by ``import rapidpipe``
(``rapidpipe/__init__.py``): astropy's automatic downloads off, and
onnxruntime's telemetry off. Each entry is launched as its own process, as
it is in a job, because the test process has imported the package already.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

#: The modules a pipeline process is started on: the command line (``rapidpipe job run`` in a
#: Batch container, ``job local``, ``loop``), the catalog store's commands (``ingest-ss``,
#: ``sync-crds``, the catalog imports) and the real/bogus hand tool.
ENTRIES = ("rapidpipe.cli.main", "rapidpipe.science.catalogs.store", "rapidpipe.science.difference.realbogus")

#: Runs the entry as ``python -m`` does, with no arguments (each prints its usage and exits), then
#: reports the two settings the process is left with.
LAUNCH = ("import os, runpy, sys\n"
          "sys.argv = [sys.argv[1]]\n"
          "try:\n"
          "    runpy.run_module(sys.argv[0], run_name='__main__')\n"
          "except SystemExit:\n"
          "    pass\n"
          "from astropy.utils import iers\n"
          "print('settings', iers.conf.auto_download, os.environ.get('ORT_DISABLE_TELEMETRY'))\n")


def launch(code: str, *args: str, home: Path | None = None) -> subprocess.CompletedProcess:
    """``code`` in a fresh interpreter on this checkout, with neither setting made for it beforehand."""
    env = {k: v for k, v in os.environ.items() if k not in ("ORT_DISABLE_TELEMETRY", "XDG_CACHE_HOME")}
    env["PYTHONPATH"] = str(ROOT)
    if home is not None:
        env["HOME"] = str(home)
    return subprocess.run([sys.executable, "-c", code, *args], capture_output=True, text=True, cwd=ROOT, env=env)


@pytest.mark.parametrize("entry", ENTRIES)
def test_astropy_s_download_and_onnxruntime_s_telemetry_are_off_after_the_entry_has_run(entry):
    done = launch(LAUNCH, entry)
    assert done.stdout.splitlines()[-1:] == ["settings False 1"], done.stderr


def test_a_process_that_loads_onnxruntime_after_the_package_keeps_no_telemetry_store(tmp_path):
    """What the telemetry setting buys, seen on the real library: with it on, onnxruntime writes a
    device identifier and an event store under the home directory from its import; a pipeline
    process, which imports the package first, leaves neither."""
    if importlib.util.find_spec("onnxruntime") is None:
        pytest.skip("onnxruntime is not installed")
    done = launch("import rapidpipe, onnxruntime, time\ntime.sleep(1)\nprint('loaded', onnxruntime.__version__)\n",
                  home=tmp_path)
    assert done.returncode == 0 and "loaded" in done.stdout, done.stderr
    assert [p.name for p in tmp_path.rglob("*") if p.name in ("deviceid", "onnxruntime.db")] == []
