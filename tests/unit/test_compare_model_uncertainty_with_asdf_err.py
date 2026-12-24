"""scripts/compare_model_uncertainty_with_asdf_err.py: effective gain and readout noise.

Contracts: arrays built from a known gain and readout noise give them back;
with no var_rnoise array the read-noise variance is err**2 - var_poisson,
less var_flat when that is given; pixels with dq != 0 are not used; a
COMPLETE flux step (data possibly in MJy/sr) is refused unless allowed,
and any other status is accepted; the shipped settings give the
intake stage's conversion parameters and the difference stage's
saturation level and seed, and the flight overlay its DQ mask; GAINEFF and
RDNOIEFF are written into the PRIMARY and SCI headers, their units in the
comments, with valid checksums, every GAIN and RDNOISE card removed and the
pixels untouched; the gain arithmetic is rapidpipe.science.effective_gain's;
datascale is half the 16th-to-84th percentile
spread, about sigma for Gaussian values; the DQ selection excludes only
pixels with a chosen bit set (all bits by default, keeping dq == 0), and
its option parses all, integers, flag names and mixes of them.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pytest

_SPEC = importlib.util.spec_from_file_location(
    "compare_model_uncertainty_with_asdf_err",
    Path(__file__).resolve().parents[2] / "scripts" / "compare_model_uncertainty_with_asdf_err.py")
script = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(script)

GAIN = 1.7          # [electrons/DN]
READOUT_NOISE = 4.6  # [electrons]
EXPTIME = 300.0     # [s]


def _arrays(shape=(50, 60)):
    """Return data, var_poisson and var_rnoise [DN/s] for GAIN, READOUT_NOISE and EXPTIME."""
    rng = np.random.default_rng(7)
    data = rng.uniform(0.1, 50.0, shape)
    var_poisson = data / (GAIN * EXPTIME)
    var_rnoise = np.full(shape, READOUT_NOISE ** 2 / (GAIN ** 2 * EXPTIME ** 2))
    return data, var_poisson, var_rnoise


def test_known_gain_and_readout_noise_are_recovered():
    data, var_poisson, var_rnoise = _arrays()
    err = np.sqrt(var_poisson + var_rnoise)
    dq = np.zeros(data.shape, dtype=np.uint32)

    given = script.effective_gain_and_readout_noise_from_arrays(
        data, err, var_poisson, dq, EXPTIME, var_rnoise=var_rnoise)
    derived = script.effective_gain_and_readout_noise_from_arrays(
        data, err, var_poisson, dq, EXPTIME)

    assert given["var_rnoise_source"] == "var_rnoise"
    assert derived["var_rnoise_source"] == "err**2 - var_poisson"
    for result in (given, derived):
        assert result["gain"] == pytest.approx(GAIN, rel=1e-9)
        assert result["readout_noise"] == pytest.approx(READOUT_NOISE, rel=1e-9)
        assert result["gain_npix"] == data.size


def test_var_flat_is_subtracted_when_var_rnoise_is_absent():
    data, var_poisson, var_rnoise = _arrays()
    var_flat = (0.01 * data) ** 2
    err = np.sqrt(var_poisson + var_rnoise + var_flat)
    dq = np.zeros(data.shape, dtype=np.uint32)

    result = script.effective_gain_and_readout_noise_from_arrays(
        data, err, var_poisson, dq, EXPTIME, var_flat=var_flat)

    assert result["var_rnoise_source"] == "err**2 - var_poisson - var_flat"
    assert result["readout_noise"] == pytest.approx(READOUT_NOISE, rel=1e-9)


def test_flagged_pixels_are_not_used():
    data, var_poisson, var_rnoise = _arrays()
    err = np.sqrt(var_poisson + var_rnoise)
    dq = np.zeros(data.shape, dtype=np.uint32)
    dq[:10] = 1
    var_poisson[:10] *= 100.0
    err[:10] *= 100.0

    result = script.effective_gain_and_readout_noise_from_arrays(data, err, var_poisson, dq, EXPTIME)

    assert result["gain"] == pytest.approx(GAIN, rel=1e-9)
    assert result["readout_noise"] == pytest.approx(READOUT_NOISE, rel=1e-9)
    assert result["gain_npix"] == result["rnoise_npix"] == data.size - 10 * data.shape[1]


@pytest.mark.parametrize("status", ["COMPLETE", "complete", " COMPLETE "])
def test_complete_flux_step_is_refused_unless_allowed(status):
    with pytest.raises(ValueError, match="MJy/sr"):
        script.check_flux_step(status)
    script.check_flux_step(status, allow_flux_complete=True)


@pytest.mark.parametrize("status", ["INCOMPLETE", "SKIPPED", "N/A", None])
def test_other_flux_step_statuses_are_accepted(status):
    script.check_flux_step(status)


def test_parameters_from_the_shipped_settings_and_flight_overlay():
    from rapidpipe.foundation.layers import resolve

    base, _ = resolve(script.SHIPPED_SETTINGS)
    conversion, saturation_level, seed, rederive_wcs = script.pipeline_parameters(base)
    assert conversion["sip_degree"] == base["intake"]["sip_degree"]
    assert conversion["dq_mask_bits"] == 0
    assert "gw_ghost" not in conversion
    assert saturation_level == base["difference"]["sci_image"]["saturation_level"]
    assert seed == base["difference"]["statistics"]["clip_correction_seed"]
    assert rederive_wcs is False

    flight, _ = resolve(script.SHIPPED_SETTINGS,
                        script.REPO_ROOT / "rapidpipe" / "settings" / "datasets" / "flight.toml")
    conversion, *_ = script.pipeline_parameters(flight)
    assert conversion["dq_mask_bits"] == flight["intake"]["dq_mask_bits"] != 0


def test_effective_gain_keywords_replace_gain_in_primary_and_sci(tmp_path):
    from astropy.io import fits

    path = tmp_path / "l2.fits"
    sci = np.arange(12, dtype=np.float32).reshape(3, 4)
    primary = fits.PrimaryHDU()
    primary.header["GAIN"] = 2.0
    err = fits.ImageHDU(sci, name="ERR")
    err.header["RDNOISE"] = 9.4
    fits.HDUList([primary, fits.ImageHDU(sci, name="SCI"), err]).writeto(path, checksum=True)

    script.add_effective_gain_keywords(str(path), GAIN, READOUT_NOISE)

    with fits.open(path, checksum=True) as hdul:
        for hdu in (hdul[0], hdul["SCI"]):
            assert hdu.header["GAINEFF"] == pytest.approx(GAIN)
            assert hdu.header.comments["GAINEFF"] == "[e-/DN] effective gain from L2 var_poisson"
            assert hdu.header["RDNOIEFF"] == pytest.approx(READOUT_NOISE)
            assert hdu.header.comments["RDNOIEFF"] == "[e-] effective readout noise from L2 err"
            assert hdu.verify_checksum() == 1
        for hdu in hdul:
            assert "GAIN" not in hdu.header and "RDNOISE" not in hdu.header
        assert "GAINEFF" not in hdul["ERR"].header and hdul["ERR"].verify_checksum() == 1
        np.testing.assert_array_equal(hdul["SCI"].data, sci)


def test_the_gain_arithmetic_is_the_pipelines():
    from rapidpipe.science import effective_gain

    assert script.effective_gain_and_readout_noise_from_arrays is \
        effective_gain.effective_gain_and_readout_noise_from_arrays
    assert script.dq_keep is effective_gain.dq_keep


def test_datascale_is_half_the_16_to_84_percentile_spread():
    values = np.arange(101, dtype=float)
    assert script.datascale(values) == pytest.approx(0.5 * (84.0 - 16.0))

    gaussian = np.random.default_rng(3).normal(5.0, 2.0, 200_000)
    assert script.datascale(gaussian) == pytest.approx(2.0, rel=0.01)


def test_dq_bits_select_which_flags_exclude_a_pixel():
    data, var_poisson, var_rnoise = _arrays()
    err = np.sqrt(var_poisson + var_rnoise)
    dq = np.zeros(data.shape, dtype=np.uint32)
    dq[:10] = 4          # e.g. JUMP_DET
    dq[10:15] = 1        # e.g. DO_NOT_USE
    dq[15:16] = 0x80000000
    var_poisson[:16] *= 100.0   # flagged pixels would pull the gain down if kept
    n_cols = data.shape[1]

    by_default = script.effective_gain_and_readout_noise_from_arrays(data, err, var_poisson, dq, EXPTIME)
    only_bit_0 = script.effective_gain_and_readout_noise_from_arrays(data, err, var_poisson, dq, EXPTIME,
                                                                     dq_bits=1)
    nothing = script.effective_gain_and_readout_noise_from_arrays(data, err, var_poisson, dq, EXPTIME,
                                                                  dq_bits=0)

    assert by_default["gain_npix"] == data.size - 16 * n_cols
    assert by_default["gain"] == pytest.approx(GAIN, rel=1e-9)
    assert only_bit_0["gain_npix"] == data.size - 5 * n_cols
    assert nothing["gain_npix"] == data.size
    assert script.dq_keep(dq, 1).sum() == data.size - 5 * n_cols
    assert script.dq_keep(dq, script.ALL_DQ_BITS).sum() == data.size - 16 * n_cols


def test_parse_dq_bits_and_labels():
    assert script.parse_dq_bits("all") == script.ALL_DQ_BITS == 0xFFFFFFFF
    assert script.parse_dq_bits("34671619") == 34671619
    assert script.parse_dq_bits("0x5") == 5
    assert script.parse_dq_bits("1, 4") == 5
    assert script.parse_dq_bits("0") == 0
    with pytest.raises(ValueError, match="32-bit"):
        script.parse_dq_bits(str(2 ** 32))
    assert script.dq_selection_label(script.ALL_DQ_BITS) == "dq = 0"
    assert script.dq_selection_label(0) == "all pixels"
    assert script.dq_selection_label(5) == "dq & 5 = 0"


def test_parse_dq_bits_flag_names():
    pytest.importorskip("roman_datamodels")
    assert script.parse_dq_bits("DO_NOT_USE,saturated,JUMP_DET") == 1 | 2 | 4
    assert script.parse_dq_bits("do_not_use,0x10") == 1 | 16
    with pytest.raises(ValueError, match="pixel-flag name"):
        script.parse_dq_bits("NOT_A_FLAG")
