"""The quality gate's query: should a packet set go to the topic, or be held?

Plan v9 Part 7, second iteration: an epoch off-scale against its run is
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
- ``n_sources_snr_gt20`` above ``[gate] snr_gt20_factor`` times the
  median over the run's published difference jobs;
- ``core_fraction`` or ``ring_fraction`` beyond ``[gate]
  core_fraction_max_abs`` or ``ring_fraction_max_abs`` in absolute value
  (signed values near zero make a ratio to the median meaningless, so the
  bound is absolute);

the first two named first, since lost sky or a misregistration inflates the
count and the residuals after it; and only once the run has at least
``[gate] min_epochs`` published difference jobs with the count, so a run's
first epochs set its scale before any is held. A metric the difference job could not compute is not a
reason to hold. Nothing is deleted or unbound: a held set stays official and
unsent, and a later pass whose answer is send sends it (the run's median
moves as epochs arrive); there is no release verb.

:func:`judge` is the rule on numbers alone; :func:`decide_all` reads them for many
sets at once (the sweep's pass), :func:`decide` for one (the packet job's own send).
"""

from __future__ import annotations

import math
from typing import Any

from rapidpipe.foundation.official import NotFound

#: The ``[gate]`` table's defaults, for a run whose body predates it.
DEFAULTS = {"snr_gt20_factor": 3.0, "core_fraction_max_abs": 0.025, "ring_fraction_max_abs": 0.015,
            "min_epochs": 5, "usable_fraction_min": 0.9, "registration_max_px": 0.25}


def judge(metrics: dict[str, float], median: float | None, epochs: int,
          settings: dict[str, Any] | None = None) -> dict:
    """``{"send", "metric", "value", "bound", "reason"}`` for one difference job's ``metrics``.

    ``median`` and ``epochs`` are the run's ``n_sources_snr_gt20`` median and its count
    of published difference jobs carrying it. A send has ``metric``, ``value`` and
    ``bound`` ``None``; a hold names the first metric beyond its bound.
    """
    s = {**DEFAULTS, **(settings or {})}
    send = {"send": True, "metric": None, "value": None, "bound": None, "reason": None}
    if epochs < int(s["min_epochs"]):
        return send
    usable, bound = metrics.get("usable_fraction"), float(s["usable_fraction_min"])
    if usable is not None and usable < bound:
        return {"send": False, "metric": "usable_fraction", "value": usable, "bound": bound,
                "reason": f"usable_fraction {usable:.4f} below {bound:g}"}
    dx, dy = metrics.get("registration_dx_px"), metrics.get("registration_dy_px")
    if dx is not None and dy is not None and math.hypot(dx, dy) > float(s["registration_max_px"]):
        offset, bound = math.hypot(dx, dy), float(s["registration_max_px"])
        return {"send": False, "metric": "registration", "value": offset, "bound": bound,
                "reason": f"registration offset {offset:.3f} px ({dx:+.3f}, {dy:+.3f}) above {bound:g} px"}
    count = metrics.get("n_sources_snr_gt20")
    if count is not None and median is not None and count > float(s["snr_gt20_factor"]) * median:
        bound = float(s["snr_gt20_factor"]) * median
        return {"send": False, "metric": "n_sources_snr_gt20", "value": count, "bound": bound,
                "reason": f"n_sources_snr_gt20 {count:g} above {s['snr_gt20_factor']:g} times the run's"
                          f" median {median:g} over {epochs} epochs"}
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

    ``settings`` is the sets' run's ``[gate]`` table (its defaults when absent). Each
    answer adds ``difference_job``. The difference judged is the set's own: of the
    ``sources`` inputs it names (its own, and the source sets of the objects it
    associated with), the one keyed by its scope's ``expid``, ``sca`` and ``fid``; a set
    naming no such input has no answer. The run's median is read once per call, not once
    per set: one read costs about half a second, and a sweep that read it for each of
    run 298's 6,512 held sets took 55 minutes (2026-12-03). Nothing is kept between
    calls, since the median moves as epochs arrive.
    """
    if not packet_jobs:
        return {}
    with conn.cursor() as cur:
        cur.execute("SELECT DISTINCT ON (i.job) i.job, i.source_job FROM job_inputs i JOIN jobs p ON p.id = i.job"
                    " WHERE i.job = ANY(%s) AND i.kind = 'input' AND i.product = 'sources'"
                    " AND i.key -> 'expid' = p.scope -> 'expid' AND i.key -> 'sca' = p.scope -> 'sca'"
                    " AND i.key -> 'fid' = p.scope -> 'fid' ORDER BY i.job, i.source_job", (list(packet_jobs),))
        difference = dict(cur.fetchall())
        cur.execute("SELECT id, run FROM jobs WHERE id = ANY(%s)", (sorted(set(difference.values())),))
        run_of = dict(cur.fetchall())
        metrics: dict[int, dict[str, float]] = {job: {} for job in run_of}
        cur.execute("SELECT job, metric, value FROM job_metrics WHERE job = ANY(%s)", (list(run_of),))
        for job, metric, value in cur.fetchall():
            metrics[job][metric] = value
        cur.execute("SELECT run, count(*), percentile_cont(0.5) WITHIN GROUP (ORDER BY value)"
                    " FROM job_metrics WHERE run = ANY(%s) AND stage = 'difference' AND state = 'published'"
                    " AND metric = 'n_sources_snr_gt20' GROUP BY run", (sorted(set(run_of.values())),))
        scale = {run: (median, int(epochs)) for run, epochs, median in cur.fetchall()}
    conn.commit()
    return {job: {**judge(metrics[d], *scale.get(run_of[d], (None, 0)), settings), "difference_job": d}
            for job, d in difference.items()}
