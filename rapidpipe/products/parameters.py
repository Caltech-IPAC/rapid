"""The deployment's SSM parameters, named under the environment a process runs in.

A deployment keeps its parameters under its environment's name
(``/rapid/pipeline/s3/catalogs-bucket`` in the environment ``rapid``), and
several environments may share one region. The shipped settings therefore
name a parameter without its environment (``pipeline/s3/catalogs-bucket``),
and :func:`full_name` adds the one this process runs in.
"""

from __future__ import annotations

import os

#: The environment of a process whose ``RAPID_PARAMETER_PATH`` is not set: production's.
DEFAULT_ENVIRONMENT = "rapid"


def full_name(name: str) -> str:
    """The SSM name of the parameter a setting names.

    A name that starts with ``/`` is whole and is used as written, so a run
    that names a path outright, or was created when the shipped settings
    did, reads that path in any environment. Any other is under the
    environment, the first component of ``RAPID_PARAMETER_PATH``
    (``/rapid/pipeline``: ``rapid``). ``PGHOST`` plays no part: it says
    where the database is, not which environment this is.
    """
    if name.startswith("/"):
        return name
    environment = os.environ.get("RAPID_PARAMETER_PATH", "").strip("/").split("/")[0]
    return f"/{environment or DEFAULT_ENVIRONMENT}/{name}"
