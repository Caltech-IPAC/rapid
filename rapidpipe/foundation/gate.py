"""The quality gate's query: should a packet set go to the topic, or be held?

Plan v9 Part 7, second iteration: an epoch whose difference fails a bound is
held, not sent, and reported each pass as ``held`` fields are. The gate
itself sits at the send boundary (the packet job's own send and the loop's
recovery sweep, ``rapidpipe.foundation.publish_kafka``); this module only
answers. Given a packet set (its job), :func:`decide` reads the metrics of
the difference job of the set's own exposure and SCA (``job_metrics``) and holds it
when any of:

- ``usable_fraction`` below ``[gate] usable_fraction_min`` (lost sky: a
  reference that covers part of the SCA, non-finite difference pixels);
- the registration offset, ``hypot(registration_dx_px,
  registration_dy_px)``, above ``[gate] registration_max_px`` (a WCS
  offset like HLWAS's 1 px before its overlay's ``crpix_shift``);
- ``n_xsources_snr_gt20``, the kept positive xsources above PSF-fit S/N 20,
  above ``[gate] snr_gt20_fraction_max`` times ``n_xsources_read_positive``,
  the positive SExtractor catalog's rows before the edge cut and the
  prefilter, when that catalog read at least ``[gate] snr_gt20_min_read``
  rows (a smaller catalog makes the ratio noise);
- ``core_fraction`` or ``ring_fraction`` beyond ``[gate]
  core_fraction_max_abs`` or ``ring_fraction_max_abs`` in absolute value;

the first two named first, since lost sky or a misregistration inflates the
count and the residuals after it. Every bound is the difference's own, read
against no other job, so a run's first epoch is judged as its last is
(rapid_docs decision-gate-xsources-fraction, which retired the run-median
count and ``min_epochs``). A metric the difference job could not compute is
not a reason to hold. Nothing is deleted or unbound: a held set stays
official and unsent; there is no release verb.

:func:`judge` is the rule on numbers alone; :func:`decide_all` reads them for many
sets at once (the sweep's pass), :func:`decide` for one (the packet job's own send).
"""

from __future__ import annotations

import math
from typing import Any

from rapidpipe.foundation.official import NotFound

#: The ``[gate]`` table's defaults, for a run whose body predates it.
DEFAULTS = {"snr_gt20_fraction_max": 0.32, "snr_gt20_min_read": 100, "core_fraction_max_abs": 0.025,
            "ring_fraction_max_abs": 0.015, "usable_fraction_min": 0.9, "registration_max_px": 0.25}


def judge(metrics: dict[str, float], settings: dict[str, Any] | None = None) -> dict:
    """Judge one difference job's metrics against the ``[gate]`` bounds, which read no other job.

    Parameters
    ----------
    metrics : dict
        The difference job's ``job_metrics``, metric name to value.
    settings : dict, optional
        The run's ``[gate]`` table; :data:`DEFAULTS` fill what it lacks, and a key it
        holds that the gate no longer reads (a run body stored before
        decision-gate-xsources-fraction) is ignored.

    Returns
    -------
    dict
        ``{"send", "metric", "value", "bound", "reason"}``: a send has ``metric``,
        ``value``, ``bound`` and ``reason`` ``None``; a hold names the first metric
        beyond its bound.
    """
    s = {**DEFAULTS, **(settings or {})}
    send = {"send": True, "metric": None, "value": None, "bound": None, "reason": None}
    usable, bound = metrics.get("usable_fraction"), float(s["usable_fraction_min"])
    if usable is not None and usable < bound:
        return {"send": False, "metric": "usable_fraction", "value": usable, "bound": bound,
                "reason": f"usable_fraction {usable:.4f} below {bound:g}"}
    dx, dy = metrics.get("registration_dx_px"), metrics.get("registration_dy_px")
    if dx is not None and dy is not None and math.hypot(dx, dy) > float(s["registration_max_px"]):
        offset, bound = math.hypot(dx, dy), float(s["registration_max_px"])
        return {"send": False, "metric": "registration", "value": offset, "bound": bound,
                "reason": f"registration offset {offset:.3f} px ({dx:+.3f}, {dy:+.3f}) above {bound:g} px"}
    count, read = metrics.get("n_xsources_snr_gt20"), metrics.get("n_xsources_read_positive")
    if count is not None and read is not None and read >= float(s["snr_gt20_min_read"]):
        bound = float(s["snr_gt20_fraction_max"]) * read
        if count > bound:
            return {"send": False, "metric": "n_xsources_snr_gt20", "value": count, "bound": bound,
                    "reason": f"n_xsources_snr_gt20 {count:g} above {s['snr_gt20_fraction_max']:g} times"
                              f" the {read:g} rows of the positive SExtractor catalog"}
    for name in ("core_fraction", "ring_fraction"):
        value, bound = metrics.get(name), float(s[f"{name}_max_abs"])
        if value is not None and abs(value) > bound:
            return {"send": False, "metric": name, "value": value, "bound": bound,
                    "reason": f"{name} {value:+.4f} beyond ±{bound:g}"}
    return send


def decide(conn, packet_job: int, settings: dict[str, Any] | None = None) -> dict:
    """:func:`decide_all` for the one packet set ``packet_job``.

    ``NotFound`` when it names no ``sources`` input of its own exposure and SCA.
    """
    answers = decide_all(conn, [packet_job], settings)
    if packet_job not in answers:
        raise NotFound(f"packet set {packet_job} names no sources input of its own exposure and SCA")
    return answers[packet_job]


def decide_all(conn, packet_jobs: list[int], settings: dict[str, Any] | None = None) -> dict[int, dict]:
    """:func:`judge` for each packet set of ``packet_jobs``, read from ``job_metrics`` in one transaction.

    The difference judged is the set's own: of the ``sources`` inputs it names (its
    own, and the source sets of the objects it associated with), the one keyed by its
    scope's ``expid``, ``sca`` and ``fid``. Two reads serve any number of sets, and
    neither reads another difference job, so nothing is kept between calls.

    Parameters
    ----------
    conn : connection
        A psycopg2 connection; the transaction is committed before returning.
    packet_jobs : list of int
        The packet sets' jobs.
    settings : dict, optional
        The sets' run's ``[gate]`` table (its defaults when absent).

    Returns
    -------
    dict
        Packet job to :func:`judge`'s answer plus ``difference_job``; a set naming no
        ``sources`` input of its own exposure and SCA has no answer.
    """
    if not packet_jobs:
        return {}
    with conn.cursor() as cur:
        cur.execute("SELECT DISTINCT ON (i.job) i.job, i.source_job FROM job_inputs i JOIN jobs p ON p.id = i.job"
                    " WHERE i.job = ANY(%s) AND i.kind = 'input' AND i.product = 'sources'"
                    " AND i.key -> 'expid' = p.scope -> 'expid' AND i.key -> 'sca' = p.scope -> 'sca'"
                    " AND i.key -> 'fid' = p.scope -> 'fid' ORDER BY i.job, i.source_job", (list(packet_jobs),))
        difference = dict(cur.fetchall())
        metrics: dict[int, dict[str, float]] = {job: {} for job in set(difference.values())}
        if metrics:
            cur.execute("SELECT job, metric, value FROM job_metrics WHERE job = ANY(%s)", (sorted(metrics),))
            for job, metric, value in cur.fetchall():
                metrics[job][metric] = value
    conn.commit()
    return {job: {**judge(metrics[d], settings), "difference_job": d} for job, d in difference.items()}
