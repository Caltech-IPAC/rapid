"""The sky corners of Roman's 18 WFI detectors, from a pointing or from the archive's polygon.

The detector geometry is ``apertures.json``: each detector's four corners and each aperture's reference
point in the telescope frame (V2, V3, arcseconds), written from pysiaf by :mod:`roman_footprint.make_apertures`.
It is the geometry in force since the telescope's final focus: with it, :func:`detector_corners` puts every
corner within 0.01 arcsec of the polygon MAST gives for a sky exposure begun on or after 2026-10-13. Earlier
exposures were placed with other detector positions and differ by up to 2.3 arcsec; for those, and for any
observed exposure, the archive's own polygon is the record (:func:`parse_s_region`).

The file is temporary. It stands in for pysiaf while the pipeline's Python environment pins pysiaf 0.29.0,
which carries Roman's pre-flight detector positions (0.30.0 carries the flight ones). Once that pin is at
0.30.0 or later, this module reads the geometry from pysiaf, and ``apertures.json`` and ``make_apertures`` go.

A corner is an outer corner of the detector's 4088 by 4088 science pixels. Corners run in pixel order: (low x,
low y), (high x, low y), (high x, high y), (low x, high y). MAST's polygons hold the same four points and do
not all run in one direction, so two footprints are compared as sets of corners.
"""

from __future__ import annotations

import json
import pathlib

import numpy as np

# Temporary, until the pipeline environment's pysiaf pin moves from 0.29.0 to 0.30.0 or later (module docstring).
_TABLE = json.loads(pathlib.Path(__file__).with_name("apertures.json").read_text())

#: The detectors, in the order every array of this package holds them.
DETECTORS = tuple(f"WFI{n:02d}" for n in range(1, 19))
#: Where the geometry came from: the pysiaf version and the SOC's aperture-file release.
SOURCE = dict(_TABLE["source"])
#: Each aperture's reference point: V2 and V3 in arcseconds, and the angle from V3 to its ideal Y axis in degrees.
REFERENCE = {name: (a["v2"], a["v3"], a["v3_idl_yangle"]) for name, a in _TABLE["reference"].items()}
_CORNERS = np.array([_TABLE["corners"][d] for d in DETECTORS])          # (18, 4, 2) V2, V3 arcsec

_ARCSEC = np.pi / 648000.0


def _rotation(axis: int, degrees: float) -> np.ndarray:
    c, s = np.cos(np.radians(degrees)), np.sin(np.radians(degrees))
    return np.array({1: [[1, 0, 0], [0, c, -s], [0, s, c]],
                     2: [[c, 0, s], [0, 1, 0], [-s, 0, c]],
                     3: [[c, -s, 0], [s, c, 0], [0, 0, 1]]}[axis])


def v3_position_angle(pa_aperture: float, aperture: str = "WFI_CEN", v3_idl_yangle: float | None = None) -> float:
    """The position angle of V3 at an aperture's reference point, in degrees east of north, from the
    position angle of the aperture's own Y axis (the SOC's ``pa_aperture``).

    ``v3_idl_yangle`` replaces the geometry's angle for the aperture. An observed exposure whose target
    aperture is one detector needs it: the angle that detector's file carries (``v3yangle``) differs from
    the geometry's by up to 1.2 degrees, which moved corners by 6 to 61 arcsec in the exposures checked.
    """
    angle = REFERENCE[aperture][2] if v3_idl_yangle is None else v3_idl_yangle
    return (pa_aperture - angle) % 360.0


def detector_corners(ra: float, dec: float, pa_v3: float, aperture: str = "WFI_CEN", scale: float = 1.0) -> np.ndarray:
    """The corners of the 18 detectors, shape (18, 4, 2), ICRS right ascension and declination in degrees.

    ``aperture`` is the aperture the pointing places, an exposure's target aperture: its reference point is
    at ``ra``, ``dec`` (degrees) and V3 there is at position angle ``pa_v3`` (:func:`v3_position_angle`).
    ``scale`` is the velocity-aberration scale factor, applied about that point; it moves a corner by up to
    0.15 arcsec, and 1 leaves it out.
    """
    v2_0, v3_0, _ = REFERENCE[aperture]
    v2 = (v2_0 + scale * (_CORNERS[..., 0] - v2_0)) * _ARCSEC
    v3 = (v3_0 + scale * (_CORNERS[..., 1] - v3_0)) * _ARCSEC
    telescope = np.stack([np.cos(v3) * np.cos(v2), np.cos(v3) * np.sin(v2), np.sin(v3)], axis=-1)
    attitude = (_rotation(3, ra) @ _rotation(2, -dec) @ _rotation(1, -pa_v3)
                @ _rotation(2, v3_0 / 3600.0) @ _rotation(3, -v2_0 / 3600.0))
    sky = telescope @ attitude.T
    lon = np.degrees(np.arctan2(sky[..., 1], sky[..., 0])) % 360.0
    lat = np.degrees(np.arcsin(np.clip(sky[..., 2], -1.0, 1.0)))
    return np.stack([lon, lat], axis=-1)


def parse_s_region(text: str) -> np.ndarray:
    """A polygon as the archive writes it, ``POLYGON ICRS ra1 dec1 ra2 dec2 ...``, as an (n, 2) array of
    degrees. Anything else is a ValueError."""
    words = text.split()
    if len(words) < 8 or words[0] != "POLYGON" or words[1] != "ICRS" or len(words) % 2:
        raise ValueError(f"not a POLYGON ICRS region: {text!r}")
    return np.array(words[2:], dtype=float).reshape(-1, 2)
