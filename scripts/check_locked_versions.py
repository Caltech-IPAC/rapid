#!/usr/bin/env python3
"""Every package a requirements file names is installed at the version the lock pins.

Run by the interpreter whose packages are in question (the test workflows run
it before pytest, .github/actions/locked-python): prints one line per package,
and exits 1 if any has no installed version, no lock entry, or two versions
that differ.

    python scripts/check_locked_versions.py requirements.txt python-lock/requirements-pip-rapid.txt
"""

from __future__ import annotations

import re
import sys
from importlib import metadata
from pathlib import Path


def _normal(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def named(requirements: str) -> list[str]:
    """The packages a requirements file names, one a line, in its order."""
    return [_normal(m[1]) for m in re.finditer(r"^[ \t]*([A-Za-z0-9][A-Za-z0-9._-]*)", requirements, re.M)]


def pins(lock: str) -> dict[str, str]:
    """The lock's ``name==version`` lines."""
    return {_normal(m[1]): m[2] for m in re.finditer(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;\\]+)", lock, re.M)}


def installed(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def compare(requirements: str, lock: str, version=installed) -> list[tuple[str, str | None, str | None]]:
    """(name, installed version, locked version) for every package the requirements name."""
    locked = pins(lock)
    return [(name, version(name), locked.get(name)) for name in named(requirements)]


def agrees(have: str | None, want: str | None) -> bool:
    return have is not None and have == want


def main(argv: list[str]) -> int:
    requirements, lock = (Path(p).read_text() for p in argv)
    rows = compare(requirements, lock)
    print(f"locked versions: Python {sys.version.split()[0]}, {sys.executable}")
    for name, have, want in rows:
        print(f"{'ok  ' if agrees(have, want) else 'FAIL'} {name}: installed {have}, locked {want}")
    wrong = sum(not agrees(have, want) for _, have, want in rows)
    print(f"locked versions: {len(rows) - wrong} of {len(rows)} packages agree")
    return 1 if wrong or not rows else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
