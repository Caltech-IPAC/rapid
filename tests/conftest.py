"""What every test shares: with no RAPID_PARAMETER_PATH, the duties' environment is one with no settings file."""

from __future__ import annotations

import os

import pytest

from rapidpipe.vpo import settings


@pytest.fixture(autouse=True)
def _no_environments_file(monkeypatch):
    """The code's default environment is production, whose file (settings/vpo/rapid.toml) chooses data and a
    label; a test that wants a file names it or sets the variable."""
    named = settings.environment
    monkeypatch.setattr(settings, "environment", lambda: named() if os.environ.get("RAPID_PARAMETER_PATH") else "no-file")
