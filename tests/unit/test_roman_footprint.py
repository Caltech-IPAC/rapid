"""roman_footprint: detector corners from a pointing, the archive's polygons, and the space-time coverage map.

The fixture is MAST's own rows for six sky exposures (tests/fixtures/roman_footprint/mast_rows.json): the
contract is that a pointing gives the polygons the archive gives.
"""

from __future__ import annotations

import collections
import json
from pathlib import Path

import numpy as np
import pytest

import roman_footprint
from roman_footprint.__main__ import main

ROWS = json.loads((Path(__file__).resolve().parents[1] / "fixtures" / "roman_footprint" / "mast_rows.json").read_text())["rows"]
EXPOSURES = collections.defaultdict(list)
for _row in ROWS:
    EXPOSURES[_row["fileSetName"].split("_wfi")[0]].append(_row)


def separation_arcsec(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Between positions (…, 2) in degrees; small angles."""
    return np.hypot((a[..., 0] - b[..., 0]) * np.cos(np.radians(b[..., 1])), a[..., 1] - b[..., 1]) * 3600.0


@pytest.mark.parametrize("name", sorted(EXPOSURES))
def test_a_pointing_gives_the_corners_the_archive_gives(name):
    rows = EXPOSURES[name]
    first = rows[0]
    aperture = first["target_aperture"]
    own = [r["v3yangle"] for r in rows if r["detector"] + "_FULL" == aperture]      # the target detector's own angle
    pa_v3 = roman_footprint.v3_position_angle(first["pa_aperture"], aperture, own[0] if own else None)
    corners = roman_footprint.detector_corners(first["target_ra"], first["target_dec"], pa_v3, aperture, first["scale_factor"])
    assert corners.shape == (18, 4, 2)
    for row in rows:
        ours = corners[roman_footprint.DETECTORS.index(row["detector"])]
        for corner in roman_footprint.parse_s_region(row["s_region"]):
            assert separation_arcsec(ours, corner).min() < 0.01, (row["fileSetName"], corner)


def test_the_fixture_covers_each_kind_of_target_aperture():
    apertures = {rows[0]["target_aperture"] for rows in EXPOSURES.values()}
    assert "WFI_CEN" in apertures and "BORESIGHT" in apertures and any(a.endswith("_FULL") for a in apertures)


@pytest.mark.parametrize("text", ["", "CIRCLE ICRS 10 20 0.1", "POLYGON ICRS 1 2 3 4 5", "POLYGON FK5 1 2 3 4 5 6"])
def test_a_region_that_is_not_an_icrs_polygon_is_refused(text):
    with pytest.raises(ValueError):
        roman_footprint.parse_s_region(text)


def _exposures():
    from astropy.time import Time

    names = sorted(EXPOSURES)
    starts = Time([EXPOSURES[n][0]["exposure_start_time"][:26] for n in names], scale="utc")
    ends = Time([EXPOSURES[n][0]["exposure_end_time"][:26] for n in names], scale="utc")
    regions = [np.stack([roman_footprint.parse_s_region(r["s_region"]) for r in EXPOSURES[n]]) for n in names]
    return names, starts, ends, regions


def _covered(coverage, when, rows) -> np.ndarray:
    """Whether each row's detector centre is covered at one time."""
    import astropy.units as u
    from astropy.time import Time

    times = Time([when.isot] * len(rows), scale="utc")
    return coverage.contains(times, [r["ra"] for r in rows] * u.deg, [r["dec"] for r in rows] * u.deg)


def test_a_coverage_map_holds_each_detector_during_its_exposure_and_not_before():
    import astropy.units as u

    names, starts, ends, regions = _exposures()
    coverage = roman_footprint.space_time_coverage(starts, ends, regions)
    for name, start, end in zip(names, starts, ends):
        middle = start + (end - start) / 2
        assert _covered(coverage, middle, EXPOSURES[name]).all(), name
        assert not _covered(coverage, start - 1 * u.hour, EXPOSURES[name]).any(), name


def test_the_command_writes_the_map_of_a_tables_sky_exposures(tmp_path, capsys):
    import pyarrow as pa
    import pyarrow.parquet as pq
    from mocpy import STMOC

    dark = dict(EXPOSURES[sorted(EXPOSURES)[0]][0], fileSetName="r0999901001001001001_0001_wfi01_dark", exposure_type="WFI_IM_DARK",
                exposure_start_time="2026-12-01T00:00:00.0000000", exposure_end_time="2026-12-01T00:05:00.0000000")
    old = dict(ROWS[0], s_region="POLYGON ICRS 10.0 10.0 10.1 10.0 10.1 10.1 10.0 10.1")     # a superseded version of a row
    table = [dict(r, current=True) for r in ROWS] + [dict(dark, current=True), dict(old, current=False)]
    pq.write_table(pa.Table.from_pylist(table), tmp_path / "exposures.parquet")

    assert main(["coverage", str(tmp_path / "exposures.parquet"), str(tmp_path / "map.fits")]) == 0
    said = json.loads(capsys.readouterr().out)
    assert said["exposures"] == len(EXPOSURES) and said["detectors"] == len(ROWS)

    coverage = STMOC.from_fits(tmp_path / "map.fits")
    names, starts, ends, _ = _exposures()
    for name, start, end in zip(names, starts, ends):
        assert _covered(coverage, start + (end - start) / 2, EXPOSURES[name]).all(), name
    import astropy.units as u
    from astropy.time import Time

    assert not coverage.contains(Time(["2026-12-01T00:02:30"], scale="utc"), [dark["ra"]] * u.deg, [dark["dec"]] * u.deg).any()
