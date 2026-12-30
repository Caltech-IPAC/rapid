"""scripts/relock.py: which delivery is tracked, and which of its pins the solve runs under."""

from __future__ import annotations

import pytest

from scripts import relock


def test_newest_delivery_is_the_highest_version_without_a_suffix():
    names = ["1.9.0%2B26Q4_B23", "1.10.0%2B27Q1_B24", "1.10.0%2B27Q1_B24.1", "1.11.0rc1%2B27Q2_B25"]
    index = "".join(f'<a href="ROMANDP-{n}/">' for n in names)
    assert relock.newest_delivery(index) == "ROMANDP-1.10.0+27Q1_B24.1"


@pytest.mark.parametrize("line, constraints, after", [
    ("pkg", ["pkg==1.10"], "pkg"),
    ("pkg>=1.2,<4  # what the code needs", ["pkg==1.10"], "pkg>=1.2,<4  # what the code needs"),
    ("pkg>=1.11  # override: a fix", [], "pkg>=1.11  # override: a fix"),       # kept, in the pin's place
    ("pkg>=1.11", [], "pkg>=1.11"),
    ("pkg>=1.9  # override: a fix", ["pkg==1.10"], "pkg"),                       # retired: the pin meets it
    ("other>=2  # override: a fix", ["pkg==1.10"], "other>=2  # override: a fix"),  # off the stack: never retired
])
def test_a_floor_against_the_deliverys_pin(line, constraints, after):
    taken, (first, second), _ = relock.constrain(["pkg"], {"pkg": "1.10", "off": "3"}, ["# c\nnumpy\n", line + "\n"])
    assert (taken, first, second) == (constraints, "# c\nnumpy\n", after + "\n")
