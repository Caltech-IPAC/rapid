"""What every test shares: the environment it runs in, which is never the host's."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _the_tests_own_environment(monkeypatch):
    """An environment with no settings file (``rapidpipe/settings/vpo``) and no parameters, whatever the
    shell exports; a test that wants another names it."""
    monkeypatch.setenv("RAPID_PARAMETER_PATH", "/no-file/pipeline")
