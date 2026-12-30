"""The deployment's SSM parameters, named under the environment a process runs in.

A deployment keeps its parameters under its environment's name
(``/rapid/pipeline/s3/catalogs-bucket`` in the environment ``rapid``), and
several environments may share one region. The shipped settings therefore
name a parameter without its environment (``pipeline/s3/catalogs-bucket``),
and :func:`full_name` adds the one this process runs in
(:func:`environment`), which a process must be told: none is assumed.
"""

from __future__ import annotations

import os

from rapidpipe.exitcodes import CommandExit, ExitCode


def environment() -> str:
    """The environment this process runs in: the first component of ``RAPID_PARAMETER_PATH``.

    ``/rapid/pipeline`` is ``rapid``. A process that asks and was told none
    is refused (:class:`~rapidpipe.exitcodes.CommandExit`, exit 64).
    ``PGHOST`` plays no part: it says where the database is, not which
    environment this is.
    """
    name = os.environ.get("RAPID_PARAMETER_PATH", "").strip("/").split("/")[0]
    if not name:
        raise CommandExit(int(ExitCode.USAGE),
                          "this process was not told its environment: set RAPID_PARAMETER_PATH to the"
                          " environment's parameter tree, /<environment>/pipeline")
    return name


def full_name(name: str) -> str:
    """The SSM name of the parameter a setting names.

    A name that starts with ``/`` is whole and is used as written, so a run
    whose stored settings name a path outright reads that path in any
    environment. Any other is under this process's
    (:func:`environment`).
    """
    if name.startswith("/"):
        return name
    return f"/{environment()}/{name}"
