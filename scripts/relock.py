#!/usr/bin/env python3
"""Solve the Python lock again: python-lock/README.md, "The relock".

Run from the repository's root, by .github/workflows/relock-python.yml or by
hand on linux-64, with uv and curl on the path:

    uv run --no-project --with packaging python -m scripts.relock

1. The delivery: the newest ROMANDP-<x.y.z>+<quarter>_B<n> of the STASIS
   release index (a version with a suffix, rc or otherwise, is not tracked),
   and its package list for the Python minor environment-rapid.yml names.
2. The constraints: the delivery's pins on the names of stasis-stack.txt and
   on nothing else, less the overrides (`constrain`).
3. The solve, fresh each time: the interpreter layer by the newest micromamba,
   and requirements.txt with fleet-extras.txt by `uv pip compile`.
4. The files are written when the locks, the constraints or an input list
   changed. A difference in comment lines alone is not a change.

A report (`drift:` lines) comes before the outcome, the last line printed:
`relock: unchanged` or `relock: changed`.
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from packaging.requirements import Requirement
from packaging.version import Version

from scripts.check_locked_versions import _normal, pins

INDEX = "https://ssb.stsci.edu/stasis/releases/roman/"
MICROMAMBA = "https://github.com/mamba-org/micromamba-releases/releases/latest/download/micromamba-linux-64"

ROOT = Path(__file__).resolve().parents[1]
LOCK_DIR = ROOT / "python-lock"
INTERPRETER = LOCK_DIR / "environment-rapid.yml"
LISTS = (ROOT / "requirements.txt", LOCK_DIR / "fleet-extras.txt")
CONSTRAINTS = LOCK_DIR / "stasis-constraints.txt"
CONDA_LOCK = LOCK_DIR / "conda-linux-64-rapid.lock"
PIP_LOCK = LOCK_DIR / "requirements-pip-rapid.txt"


def newest_delivery(index: str) -> str:
    """The newest release delivery an index page links to."""
    found = re.findall(r'href="(ROMANDP-([0-9.]+)(?:\+|%2B)([0-9]{2}Q[0-9])_B([0-9.]+))/"', index)
    if not found:
        raise SystemExit(f"relock: no ROMANDP-<x.y.z>+<quarter>_B<n> entry at {INDEX}")
    return max(found, key=lambda f: (Version(f[1]), f[2], Version(f[3])))[0].replace("%2B", "+")


def constrain(stack: list[str], delivered: dict[str, str], lists: list[str]) -> tuple[list[str], list[str], list[str]]:
    """The delivery's pins to solve under, the input lists after retirements, and the report.

    A floor above the delivery's pin on a stack name replaces that pin, since
    the two cannot both hold. Once the pin meets the floor, a line marked
    `# override:` is rewritten to the bare name; an unmarked floor says what
    the code needs and stays.
    """
    taken, report = [], []
    lists = [text.splitlines() for text in lists]
    lines = {}
    for text in lists:
        for i, line in enumerate(text):
            if req := line.partition("#")[0].strip():
                req = Requirement(req)
                floor = max((Version(s.version) for s in req.specifier if s.operator == ">="), default=None)
                lines[_normal(req.name)] = (text, i, req, floor, "# override:" in line)
    for name in stack:
        pin = delivered.get(name)
        if pin is None:
            report.append(f"stack name {name} is not pinned by the delivery")
            continue
        text, i, req, floor, marked = lines.get(name, (None, None, None, None, False))
        if floor is not None and floor > Version(pin):
            report.append(f"override kept: {name}>={floor} over the delivery's {pin}")
            continue
        taken.append(f"{name}=={pin}")
        if floor is not None and marked:
            text[i] = req.name
            report.append(f"override retired: {name}>={floor} (the delivery pins {pin})")
    report += [f"override kept: {req} (off the stack list)"
               for name, (_, _, req, _, marked) in lines.items() if marked and name not in stack]
    return taken, ["\n".join(text) + "\n" for text in lists], report


def content(text: str) -> list[str]:
    """A file's lines without its comment lines."""
    return [line for line in text.splitlines() if not line.lstrip().startswith("#")]


def fetch(url: str) -> bytes:
    return subprocess.run(["curl", "-sSfL", "--retry", "3", url], check=True, stdout=subprocess.PIPE).stdout


def solve(work: Path) -> None:
    """Write the two locks into `work`, which holds the input lists and the constraints."""
    mamba = work / "micromamba"
    mamba.write_bytes(fetch(MICROMAMBA))
    mamba.chmod(0o755)
    env = {**os.environ, "MAMBA_ROOT_PREFIX": str(work / "mamba")}
    prefix = work / "interpreter"
    subprocess.run([mamba, "create", "-y", "-q", "-p", prefix, "-f", INTERPRETER], check=True, env=env, stdout=sys.stderr)
    with open(work / CONDA_LOCK.name, "w") as lock:
        subprocess.run([mamba, "env", "export", "-p", prefix, "--explicit", "--md5"], check=True, env=env, stdout=lock)
    # Relative paths, so the lock's `# via` lines name the inputs and not this directory.
    subprocess.run(["uv", "pip", "compile", "--quiet", *(p.name for p in LISTS), "-c", CONSTRAINTS.name,
                    "--python", prefix / "bin/python", "--generate-hashes", "--no-header", "-o", PIP_LOCK.name],
                   check=True, cwd=work)


def main() -> int:
    minor = re.search(r"^\s*- python=(\d+)\.(\d+)", INTERPRETER.read_text(), re.M)
    if minor is None:
        raise SystemExit(f"relock: no python=<x.y> line in {INTERPRETER}")
    delivery = newest_delivery(fetch(INDEX).decode())
    source = f"delivery/latest-py{minor[1]}{minor[2]}-linux-x86_64.yml"
    delivered = fetch(f"{INDEX}{delivery.replace('+', '%2B')}/{source}")
    delivered_pins = pins(re.sub(r"^\s+- ", "", delivered.decode(), flags=re.M))
    if not delivered_pins:
        raise SystemExit(f"relock: {delivery} pins no pip package")

    stack = [_normal(line) for line in content((LOCK_DIR / "stasis-stack.txt").read_text()) if line.strip()]
    taken, lists, report = constrain(stack, delivered_pins, [p.read_text() for p in LISTS])
    header = ["# The tracked STASIS delivery's pins on the Roman stack (stasis-stack.txt),",
              "# written by scripts/relock.py; a floor above a pin, in requirements.txt or",
              "# fleet-extras.txt, replaces it.",
              f"# delivery: {delivery}",
              f"# {source} sha256: {hashlib.sha256(delivered).hexdigest()}"]

    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        new = dict(zip((*LISTS, CONSTRAINTS), (*lists, "\n".join(header + taken) + "\n")))
        for path, text in new.items():
            (work / path.name).write_text(text)
        solve(work)
        new |= {path: (work / path.name).read_text() for path in (CONDA_LOCK, PIP_LOCK)}
    if "@EXPLICIT" not in new[CONDA_LOCK] or not pins(new[PIP_LOCK]):
        raise SystemExit("relock: the solve left no lock")

    report.insert(0, f"delivery {delivery}, {len(taken)} pins taken")
    conda = [{line.rpartition("/")[2].partition("#")[0] for line in content(text) if "://" in line}
             for text in (CONDA_LOCK.read_text(), new[CONDA_LOCK])]
    report += [f"interpreter layer - {p}" for p in sorted(conda[0] - conda[1])]
    report += [f"interpreter layer + {p}" for p in sorted(conda[1] - conda[0])]
    before, after = pins(PIP_LOCK.read_text()), pins(new[PIP_LOCK])
    report += [f"{name} {before.get(name, 'absent')} -> {after.get(name, 'absent')}"
               for name in sorted(before.keys() | after.keys()) if before.get(name) != after.get(name)]
    report.append(f"{len(after)} pip packages locked")
    print(*(f"drift: {line}" for line in report), sep="\n")

    if all(content(text) == content(path.read_text()) for path, text in new.items()):
        print("relock: unchanged")
        return 0
    for path, text in new.items():
        path.write_text(text)
    print("relock: changed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
