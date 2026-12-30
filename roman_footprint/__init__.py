"""Where a Roman WFI exposure falls on the sky: detector corners and coverage maps.

Installable on its own (its own ``pyproject.toml``), and it imports nothing of ``rapidpipe``. The one place
for this arithmetic in RAPID's repositories:

- :func:`detector_corners`: the 18 detectors' corners from a pointing (:mod:`roman_footprint.geometry`).
- :func:`v3_position_angle`: the angle that function takes, from the SOC's aperture position angle.
- :func:`parse_s_region`: the corners in a polygon as the archive writes it.
- :func:`space_time_coverage` and :func:`from_exposure_table`: where and when exposures observed, as an
  IVOA ST-MOC (:mod:`roman_footprint.coverage`); ``python -m roman_footprint coverage`` writes one.
"""

from .coverage import SKY_TYPES, from_exposure_table, space_time_coverage
from .geometry import DETECTORS, REFERENCE, SOURCE, detector_corners, parse_s_region, v3_position_angle

__all__ = ["DETECTORS", "REFERENCE", "SKY_TYPES", "SOURCE", "detector_corners", "from_exposure_table",
           "parse_s_region", "space_time_coverage", "v3_position_angle"]
