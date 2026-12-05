# ported-from: pipeline/computeStatisticsForAstroObjects.py, modules/utils/rapid_pipeline_subs.py @ c740f3e3
"""The statistics stage's science: per-object position and flux statistics, ported from `dev`.

Source: `origin/dev`'s ``pipeline/computeStatisticsForAstroObjects.py`` and
``modules/utils/rapid_pipeline_subs.py`` (``compute_radec_statistics``).
The port principle (2026-09-22): minimise differences to `dev`;
improvements come later.

- ``lightcurve``: the alert's per-filter flux statistics (rebuild only).
- ``sums``: `dev`'s per-object statistics (mean position, per-axis spread,
  flux mean and standard deviation, source count) from an object's
  sufficient sums, carried per membership (its offsets and flux) and summed
  over the official ones.

This subpackage imports nothing from ``rapidpipe.stages``, ``launch`` or
``cli`` (stage contract, dependency direction), and does no database I/O.
"""
