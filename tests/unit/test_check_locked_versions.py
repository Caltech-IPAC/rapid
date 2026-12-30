"""scripts/check_locked_versions.py: a named package agrees only when installed at its locked version.

A package with no installed version, or none in the lock, fails as a different one does.
"""

from __future__ import annotations

import pytest

from scripts import check_locked_versions as check

LOCK = """\
some-package==1.2 \\
    --hash=sha256:00
    # via -r requirements.in
other==3.0 ; python_version > '3'
"""


@pytest.mark.parametrize("requirement, have, agrees", [
    ("some_package>=1.0,<2  # why", "1.2", True),       # names compare as PEP 503 normalizes them
    ("Other", "3.0", True),
    ("some_package>=1.0", "1.3", False),
    ("some_package>=1.0", None, False),
    ("unlocked", "1.0", False),
    ("unlocked", None, False),
])
def test_agreement(requirement, have, agrees):
    (row,) = check.compare(f"# a comment\n\n{requirement}\n", LOCK, version=lambda name: have)
    assert check.agrees(*row[1:]) is agrees
