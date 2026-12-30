# roman_footprint

Where a Roman Wide Field Instrument exposure falls on the sky: the corners
of its 18 detectors, and maps of where and when Roman observed.

    pip install "git+https://github.com/Caltech-IPAC/rapid#subdirectory=roman_footprint"

It needs `numpy`. A coverage map also needs `astropy`, `mocpy` and
`pyarrow`, which the `coverage` extra installs.

## Detector corners from a pointing

```python
import roman_footprint as rf

pa_v3 = rf.v3_position_angle(pa_aperture=174.456)             # the SOC's aperture position angle
corners = rf.detector_corners(36.7546, -3.2673, pa_v3)        # shape (18, 4, 2): ra, dec in degrees
```

The pointing places an aperture's reference point, by default the
array's centre (`WFI_CEN`); name another with `aperture=`, as an
exposure's target aperture does. With the velocity-aberration scale
factor (`scale=`), the corners of a sky exposure begun on or after
2026-10-13 are within 0.01 arcsec of the polygon MAST gives for it.
Earlier exposures were placed with other detector positions and differ
by up to 2.3 arcsec.

The detector positions are the file `apertures.json`, written from
pysiaf 0.30.0 (the SOC's aperture-file release PRDOPSRSOC-016) by
`python -m roman_footprint.make_apertures`. The package does not import
pysiaf, so its footprints do not depend on the pysiaf installed. The
file is temporary: the pipeline's Python environment pins pysiaf 0.29.0,
which carries the pre-flight detector positions, and once that pin is at
0.30.0 or later the package reads pysiaf and the file goes.

## The archive's polygon

```python
corners = rf.parse_s_region("POLYGON ICRS 36.7576 -3.2410 36.7692 -3.3632 36.8943 -3.3517 36.8821 -3.2296")
```

For an exposure that has been observed, the polygon in MAST's Roman
search (`s_region`, one for each detector) is the record of where it
fell.

## Where and when Roman observed

A space-time coverage map (an IVOA ST-MOC) answers, for any position and
time, whether that point was inside a detector while an exposure was
open. From a Parquet table of MAST's Roman search rows, one row for each
exposure and detector:

    python -m roman_footprint coverage exposures.parquet roman-images.fits --types WFI_IMAGE

```python
from astropy.time import Time
import astropy.units as u
from mocpy import STMOC

observed = STMOC.from_fits("roman-images.fits")
observed.contains(Time(["2026-12-23T01:06:00"]), [36.826] * u.deg, [-3.296] * u.deg)
```

A cell of the map is covered when a detector's polygon touches it, so
the map never misses observed sky and overstates each detector by up to
one cell at its edges.
