"""The real/bogus scorers a run names beside RuBR-AT: each a score of every xsource, kept by scorer and version.

``[difference] scorers`` lists them, each a ``name`` of :data:`SCORERS` and a
``version``; the shipped list is empty, and then nothing here runs. A scorer
works in the difference stage because it reads the whole xsource row, some of
whose columns are only in the job's ``xsources.parquet`` and not in the
database. Its scores are a column of that file, named :attr:`Scorer.column`,
and, for the rows the database takes, rows of the table ``xsource_scores``
(:func:`score_rows`). RuBR-AT's own score stays ``rb`` and is in neither.

A scorer's weights are the directory ``<name>/<version>`` of the bucket RuBR-AT's
model is in: ``weights.json`` with a ``SHA256SUMS``, which :func:`fetch` checks.

``stand-in`` (:func:`stand_in`) is a logistic fit on 25 values of an xsource
row and the marks of the seven that can be missing, fitted to synthetic
sources against the alerts of the same images without them. Its score is the
probability that the source is real where real and bogus are equally common.
It has no threshold.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from rapidpipe.science import references
from rapidpipe.science.difference import realbogus

#: The file of a scorer's directory that holds its weights.
WEIGHTS = "weights.json"

#: The stand-in's values that are a column over ``fluxap1``, and the column.
STAND_IN_RATIOS = {"snrap1": ("fluxap1", "fluxerrap1"),
                   **{f"{c}_ratio": (c, "fluxap1") for c in ("fluxap", "fluxap2", "fluxap3", "fluxap4", "fluxap5")}}


def stand_in(rows, weights: dict[str, Any]) -> np.ndarray:
    """The stand-in score of each xsource row, 0 to 1.

    Parameters
    ----------
    rows : pyarrow.Table
        Rows of ``xsources.parquet`` (:func:`rapidpipe.science.difference.xsources.xsources_table`).
    weights : dict
        The fit's ``weights.json``: ``intercept`` and ``columns``. A column is a
        value of the row (``feature``) squashed as ``asinh((v - missing) / h)``, a
        missing value taking the median ``missing``, or, where ``indicator``, 1 for
        a missing value and 0 for one present; then less ``mean``, over ``sd``, times ``weight``.

    Returns
    -------
    numpy.ndarray
        One finite score a row, in the rows' order. A value not finite, a ratio
        that cannot be formed among them, is a missing one.
    """
    def column(name: str) -> np.ndarray:
        return np.asarray(rows.column(name).to_numpy(zero_copy_only=False), dtype=np.float64)

    total = np.full(rows.num_rows, float(weights["intercept"]))
    for c in weights["columns"]:
        name = c["feature"]
        if name in STAND_IN_RATIOS:
            over, under = STAND_IN_RATIOS[name]
            with np.errstate(divide="ignore", invalid="ignore"):
                values = column(over) / column(under)
        else:
            values = column(name)
        missing = ~np.isfinite(values)
        if c["indicator"]:
            scaled = missing.astype(np.float64)
        else:
            scaled = np.arcsinh((np.where(missing, c["missing"], values) - c["missing"]) / c["h"])
        total += c["weight"] * (scaled - c["mean"]) / c["sd"]
    return np.exp(-np.logaddexp(0.0, -total))


#: The scorers a run can name: each a function of the xsource rows and its weights.
SCORERS: dict[str, Callable[[Any, dict[str, Any]], np.ndarray]] = {"stand-in": stand_in}


@dataclass(frozen=True)
class Scorer:
    """One scorer of a run, its weights read."""

    name: str
    version: str
    weights: dict[str, Any]

    @property
    def column(self) -> str:
        """Its column in ``xsources.parquet``."""
        return f"{self.name}/{self.version}"


def named(settings: dict[str, Any]) -> list[dict[str, Any]]:
    """The entries of ``[difference] scorers``, checked; none for a run stored before the key was.

    Parameters
    ----------
    settings : dict
        The ``[difference]`` table.

    Returns
    -------
    list of dict
        Each ``name``, ``version`` and, when the scorer has one, ``threshold``.

    Raises
    ------
    ValueError
        An entry that is not such a table, names no scorer of :data:`SCORERS`, or is there twice.
    """
    entries = settings.get("scorers", [])
    if not isinstance(entries, list):
        raise ValueError(f"[difference] scorers must be a list, got {entries!r}")
    seen = set()
    for entry in entries:
        if not isinstance(entry, dict) or not {"name", "version"} <= set(entry) <= {"name", "version", "threshold"}:
            raise ValueError(f"[difference] scorers: {entry!r} is not a name, a version and at most a threshold")
        name, version, threshold = entry["name"], entry["version"], entry.get("threshold", 0.0)
        if name not in SCORERS:
            raise ValueError(f"[difference] scorers: {name!r} is not one of {', '.join(SCORERS)}")
        if not isinstance(version, str) or not version or "/" in version:
            raise ValueError(f"[difference] scorers: {version!r} is not a version of {name}")
        if isinstance(threshold, bool) or not isinstance(threshold, (int, float)):
            raise ValueError(f"[difference] scorers: the threshold of {name} must be a number, got {threshold!r}")
        if (name, version) in seen:
            raise ValueError(f"[difference] scorers names {name} {version} twice")
        seen.add((name, version))
    return entries


def fetch(settings: dict[str, Any], get: Callable[[str], Path]) -> list[Scorer]:
    """The run's scorers with their weights, read through ``get`` and checked against their ``SHA256SUMS``.

    Parameters
    ----------
    settings : dict
        The ``[difference]`` table: ``scorers``, and ``rubrat``'s ``model_bucket_parameter``,
        which names the bucket.
    get : callable
        :func:`rapidpipe.foundation.prefix.get`.

    Returns
    -------
    list of Scorer
        In the setting's order; empty, and nothing read, when the run names none.
    """
    entries = named(settings)
    if not entries:
        return []
    bucket = references.bucket(settings["rubrat"]["model_bucket_parameter"], realbogus.BUCKET_VARIABLE)
    found = []
    for entry in entries:
        prefix = f"s3://{bucket}/{entry['name']}/{entry['version']}"
        path = realbogus.verified(prefix, [WEIGHTS], get)[WEIGHTS]
        found.append(Scorer(entry["name"], entry["version"], json.loads(path.read_text())))
    return found


def score_rows(rows, scorers: Sequence[Scorer], flags: int):
    """The xsources with each scorer's column, and the rows of ``xsource_scores``.

    Parameters
    ----------
    rows : pyarrow.Table
        The set's xsources (:func:`rapidpipe.science.difference.xsources.xsources_table`).
    scorers : sequence of Scorer
        The run's scorers, at least one.
    flags : int
        The run's ``[associate] xsource_flags``: only the rows whose ``flags`` equal it are in
        the database's ``xsources``, so only theirs are in its scores.

    Returns
    -------
    tuple of pyarrow.Table
        ``rows`` with the columns appended, and one row for each xsource the database takes and
        each scorer: ``xsid``, ``field``, ``scorer``, ``version``, ``score``.
    """
    import pyarrow as pa

    taken = np.flatnonzero(rows.column("flags").to_numpy() == int(flags))
    loaded = rows.select(["xsid", "field"]).take(pa.array(taken))
    parts = []
    for scorer in scorers:
        score = SCORERS[scorer.name](rows, scorer.weights)
        rows = rows.append_column(scorer.column, pa.array(score, pa.float64()))
        n = len(taken)
        parts.append(pa.table({
            "xsid": loaded.column("xsid"), "field": loaded.column("field"),
            "scorer": pa.array([scorer.name] * n, pa.string()),
            "version": pa.array([scorer.version] * n, pa.string()), "score": pa.array(score[taken], pa.float64())}))
    return rows, pa.concat_tables(parts)


__all__: Sequence[str] = ("SCORERS", "Scorer", "WEIGHTS", "fetch", "named", "score_rows", "stand_in")
