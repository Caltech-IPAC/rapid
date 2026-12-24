"""What one environment keeps, marks and labels: a named settings file of its own.

The settings every environment runs with ship as ``rapidpipe/settings/vpo-arrivals.toml`` (the
mechanical rules) and ``vpo-products.toml`` (the products duty's bounds and names). A choice of data is
in neither: it is in ``rapidpipe/settings/vpo/<name>.toml``, which may hold

- ``[selections.<name>]``: what the ``fetch`` duty keeps (:mod:`rapidpipe.vpo.fetch`, "The selections");
- ``[[rules]]``: the environment's own rules, which the ``arrivals`` duty reads between the shipped ones
  (:mod:`rapidpipe.vpo.arrivals`, "The mark");
- ``[first_label]``: ``label``, ``why``, ``dataset``, ``survey`` and ``store`` of the version the
  ``products`` duty makes on an empty record.

The name is ``RAPIDPIPE_VPO_SETTINGS`` where it is set, and such a file must exist; else it is the
environment's (:func:`environment`), and an environment with no file has no selection, no rule and no first
label of its own: its duties keep nothing, hold every arrival and make no label.
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path

FILES = Path(__file__).resolve().parents[1] / "settings" / "vpo"
TABLES = {"selections": dict, "rules": list, "first_label": dict}


def environment() -> str:
    """The environment's name: the first component of ``RAPID_PARAMETER_PATH``, production's without it."""
    from rapidpipe.products import parameters
    return os.environ.get("RAPID_PARAMETER_PATH", "").strip("/").split("/")[0] or parameters.DEFAULT_ENVIRONMENT


def chosen(name: str | None = None) -> Path | None:
    """The file of ``name`` (default: see the module's text), or None for an environment that has none."""
    name = name or os.environ.get("RAPIDPIPE_VPO_SETTINGS")
    path = FILES / f"{name or environment()}.toml"
    if path.is_file():
        return path
    if name:
        raise ValueError(f"no settings file {name!r}: there are {', '.join(sorted(p.stem for p in FILES.glob('*.toml')))}")
    return None


def load(name: str | None = None) -> dict:
    """``selections``, ``rules`` and ``first_label`` of the chosen file, each empty where it has none."""
    path = chosen(name)
    body = tomllib.loads(path.read_text()) if path else {}
    if unknown := sorted(set(body) - set(TABLES)):
        raise ValueError(f"{path}: unknown tables {unknown}")
    return {table: body.get(table, kind()) for table, kind in TABLES.items()}
