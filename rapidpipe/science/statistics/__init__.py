"""An object's position and flux statistics.

- ``lightcurve``: the alert's per-filter flux statistics.
- ``sums``: an object's statistics (mean position, per-axis spread, flux
  mean and standard deviation, source count) from its sufficient sums,
  carried per membership (its offsets and flux) and summed over the
  official ones.

This subpackage imports nothing from ``rapidpipe.stages``, ``launch`` or
``cli`` (stage contract, dependency direction), and does no database I/O.
"""
