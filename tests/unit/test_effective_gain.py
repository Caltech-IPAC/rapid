"""The effective gain and readout noise, their keywords, and the L2 err in the difference uncertainties.

Contracts: intake's FITS arrays in DN built from a known gain and readout
noise give them back, through var_rnoise when the file has it and
err**2 - var_poisson (- var_flat) when not, NaN and flagged pixels left out;
a file without ERR or VAR_POISSON, or with too few usable pixels, has none;
a negative median read-noise variance gives a readout noise of 0;
``update_fits_keywords`` removes every GAIN and RDNOISE card and writes
GAINEFF and RDNOIEFF where asked, their units and source in the comments,
checksums kept valid; the keywords read back only when both are present and
the gain is positive; the reformatted images carry no GAIN or RDNOISE, and
intake's GAINEFF in them is the gain times EXPTIME [e- per DN/s]; the
L2 err becomes a DN/s uncertainty image padded with its median, NaN kept;
and with it the difference uncertainty's science term is the source part of
its variance, max(err**2 - clipped median(err**2), 0).
"""

from __future__ import annotations

import numpy as np
import pytest
from astropy.io import fits

from rapidpipe.science import effective_gain
from rapidpipe.science.difference import reformat, uncertainty

GAIN = 1.7              # [e-/DN]
READOUT_NOISE = 4.6     # [e-]
EXPTIME = 300.0
N = 40


def write_l2(path, *, var_rnoise=False, var_flat=None, drop=(), dq=None, sci=None):
    """An L2 FITS file in DN as intake writes it, its arrays from GAIN and READOUT_NOISE."""
    rng = np.random.default_rng(3)
    data = rng.uniform(50.0, 5000.0, (N, N)) if sci is None else sci          # DN
    var_poisson = data / GAIN                                                  # DN**2
    var_rn = np.full((N, N), (READOUT_NOISE / GAIN) ** 2)                      # DN**2
    flat = np.zeros((N, N)) if var_flat is None else var_flat
    err = np.sqrt(var_poisson + var_rn + flat)
    primary = fits.PrimaryHDU()
    primary.header["EXPTIME"] = EXPTIME
    hdus = {"SCI": data, "ERR": err, "VAR_POISSON": var_poisson}
    if var_rnoise:
        hdus["VAR_RNOISE"] = var_rn
    if var_flat is not None:
        hdus["VAR_FLAT"] = var_flat
    if dq is not None:
        hdus["DQ"] = dq
    hdul = [primary] + [fits.ImageHDU(np.asarray(a, dtype=np.float32 if name != "DQ" else np.uint32),
                                      name=name) for name, a in hdus.items() if name not in drop]
    hdul[1].header["EXPTIME"] = EXPTIME
    fits.HDUList(hdul).writeto(path, checksum=True)
    return path


@pytest.mark.parametrize("var_rnoise", [True, False], ids=["var_rnoise", "err - var_poisson"])
def test_a_known_gain_and_readout_noise_come_back_from_the_dn_file(tmp_path, var_rnoise):
    result = effective_gain.effective_gain_from_fits(write_l2(tmp_path / "l2.fits", var_rnoise=var_rnoise))
    assert result["gain"] == pytest.approx(GAIN, rel=1e-5)
    assert result["readout_noise"] == pytest.approx(READOUT_NOISE, rel=1e-3)
    assert result["gain_npix"] == N * N


def test_var_flat_is_subtracted_when_there_is_no_var_rnoise(tmp_path):
    result = effective_gain.effective_gain_from_fits(
        write_l2(tmp_path / "l2.fits", var_flat=np.full((N, N), 25.0)))
    assert result["var_rnoise_source"] == "err**2 - var_poisson - var_flat"
    assert result["readout_noise"] == pytest.approx(READOUT_NOISE, rel=1e-3)


def test_nan_and_flagged_pixels_are_left_out(tmp_path):
    dq = np.zeros((N, N), dtype=np.uint32)
    dq[:5] = 4
    path = write_l2(tmp_path / "l2.fits", dq=dq)
    with fits.open(path, mode="update") as hdul:
        hdul["SCI"].data[5:10] = 1.0e6       # wrong, so the gain moves unless these are left out
        hdul["SCI"].data[:5] = 1.0e6
        hdul["ERR"].data[5:10] = np.nan      # set NaN by intake's DQ mask
    result = effective_gain.effective_gain_from_fits(path)
    assert result["gain"] == pytest.approx(GAIN, rel=1e-5)
    assert result["gain_npix"] == N * N - 10 * N


@pytest.mark.parametrize("drop", [("ERR",), ("VAR_POISSON",)])
def test_a_file_without_err_or_var_poisson_has_no_effective_gain(tmp_path, drop):
    assert effective_gain.effective_gain_from_fits(write_l2(tmp_path / "l2.fits", drop=drop)) is None


def test_too_few_usable_pixels_give_no_effective_gain(tmp_path):
    sci = np.full((N, N), -1.0)                     # no positive pixel for the gain ...
    sci[0] = 100.0                                  # ... but one row, fewer than MIN_PIXELS
    assert N < effective_gain.MIN_PIXELS
    assert effective_gain.effective_gain_from_fits(write_l2(tmp_path / "l2.fits", sci=sci)) is None


def test_a_negative_median_read_noise_variance_gives_zero_readout_noise(tmp_path):
    path = write_l2(tmp_path / "l2.fits")
    with fits.open(path, mode="update") as hdul:
        hdul["ERR"].data = np.sqrt(0.9 * hdul["VAR_POISSON"].data)
    result = effective_gain.effective_gain_from_fits(path)
    assert result["readout_noise"] == 0.0 and result["gain"] == pytest.approx(GAIN, rel=1e-5)


def test_update_fits_keywords_removes_gain_everywhere_and_writes_gaineff_where_asked(tmp_path):
    path = tmp_path / "image.fits"
    hdus = [fits.PrimaryHDU(), fits.ImageHDU(np.ones((3, 3), dtype=np.float32), name="SCI"),
            fits.ImageHDU(np.ones((3, 3), dtype=np.float32), name="ERR")]
    for hdu in hdus:
        hdu.header["GAIN"], hdu.header["RDNOISE"] = 2.0, 9.4
    hdus[0].header.append(("GAIN", 3.0))             # a second card is removed too
    fits.HDUList(hdus).writeto(path, checksum=True)

    effective_gain.update_fits_keywords(path, extnames=("PRIMARY", "SCI"), gain=GAIN,
                                        readout_noise=READOUT_NOISE, units="DN")
    with fits.open(path, checksum=True) as hdul:
        for hdu in hdul:
            assert "GAIN" not in hdu.header and "RDNOISE" not in hdu.header
            assert hdu.verify_checksum() == 1
        for hdu in (hdul[0], hdul["SCI"]):
            assert hdu.header["GAINEFF"] == pytest.approx(GAIN)
            assert hdu.header.comments["GAINEFF"] == "[e-/DN] effective gain from L2 var_poisson"
            assert hdu.header["RDNOIEFF"] == pytest.approx(READOUT_NOISE)
            assert hdu.header.comments["RDNOIEFF"] == "[e-] effective readout noise from L2 err"
        assert "GAINEFF" not in hdul["ERR"].header


@pytest.mark.parametrize("source, gain_comment, rn_comment", [
    ("effective", "[e- per DN/s] effective gain x EXPTIME", "[e-] effective readout noise from L2 err"),
    ("settings", "[e- per DN/s] [instrument] sca_gain x EXPTIME", "[e-] [instrument] sca_readout_noise"),
])
def test_a_dn_per_second_image_states_its_units_and_source(source, gain_comment, rn_comment):
    header = fits.Header()
    effective_gain.set_effective_gain_keywords(header, GAIN * EXPTIME, READOUT_NOISE, units="DN/s",
                                               source=source)
    assert header["GAINEFF"] == pytest.approx(GAIN * EXPTIME)
    assert (header.comments["GAINEFF"], header.comments["RDNOIEFF"]) == (gain_comment, rn_comment)


@pytest.mark.parametrize("cards, expected", [
    ({"GAINEFF": GAIN, "RDNOIEFF": READOUT_NOISE}, (GAIN, READOUT_NOISE)),
    ({"GAINEFF": GAIN}, None),
    ({"GAINEFF": 0.0, "RDNOIEFF": READOUT_NOISE}, None),
    ({"GAIN": GAIN, "RDNOISE": READOUT_NOISE}, None),
])
def test_the_keywords_read_back_only_when_both_are_there_and_the_gain_is_positive(cards, expected):
    assert effective_gain.effective_gain_keywords(fits.Header(cards)) == expected


@pytest.mark.parametrize("with_gaineff", [True, False], ids=["GAINEFF", "none"])
def test_the_reformatted_images_carry_no_gain_and_gaineff_in_their_dn_per_second_units(tmp_path,
                                                                                         with_gaineff):
    path = write_l2(tmp_path / "l2.fits")
    if with_gaineff:
        effective_gain.update_fits_keywords(path, extnames=("PRIMARY", "SCI"), gain=GAIN,
                                            readout_noise=READOUT_NOISE, units="DN")
    with fits.open(path, mode="update") as hdul:
        hdul["SCI"].header["GAIN"], hdul["SCI"].header["RDNOISE"] = 2.0, 9.4
    out, unc = tmp_path / "reformatted.fits", tmp_path / "reformatted_unc.fits"
    reformat.reformat_simdata_fits_file_and_compute_uncertainty_image_via_simple_model(
        path, 2.0, 9.4, 100.0, out, unc)
    reformat.reformat_err_image_as_uncertainty_image(path, tmp_path / "err_unc.fits")
    for name in (out, unc, tmp_path / "err_unc.fits"):
        header = fits.getheader(name, 0)
        assert "GAIN" not in header and "RDNOISE" not in header and header["BUNIT"] == "DN/s"
        if with_gaineff:
            assert header["GAINEFF"] == pytest.approx(GAIN * EXPTIME)
            assert header.comments["GAINEFF"] == "[e- per DN/s] effective gain x EXPTIME"
            assert header["RDNOIEFF"] == pytest.approx(READOUT_NOISE)
        else:
            assert "GAINEFF" not in header and "RDNOIEFF" not in header


def test_the_l2_err_becomes_a_dn_per_second_image_padded_with_its_median(tmp_path):
    path = write_l2(tmp_path / "l2.fits")
    with fits.open(path, mode="update") as hdul:
        err = hdul["ERR"].data.astype(np.float64)
        hdul["ERR"].data[3, 4] = np.nan
    pad = reformat.reformat_err_image_as_uncertainty_image(path, tmp_path / "unc.fits")
    unc = fits.getdata(tmp_path / "unc.fits")
    assert unc.shape == (N + 1, N + 1) and unc.dtype.kind == "f" and unc.dtype.itemsize == 4
    assert np.isnan(unc[3, 4])
    finite = np.isfinite(unc[:N, :N])
    np.testing.assert_allclose(unc[:N, :N][finite], (err / EXPTIME)[finite], rtol=1e-6)
    err[3, 4] = np.nan
    assert pad == pytest.approx(np.nanmedian(err / EXPTIME), rel=1e-6)
    np.testing.assert_allclose(unc[N, :], pad, rtol=1e-6)
    np.testing.assert_allclose(unc[:, N], pad, rtol=1e-6)


def _difference_inputs(tmp_path, err):
    rng = np.random.default_rng(5)
    shape = (60, 60)
    files = {}
    for name, data in (("sci", np.full(shape, 50.0)), ("ref", np.full(shape, 0.4)),
                       ("cov", np.full(shape, 4.0)), ("diff", rng.normal(0.0, 0.05, shape)),
                       ("err", err)):
        files[name] = tmp_path / f"{name}.fits"
        fits.PrimaryHDU(np.asarray(data, dtype=np.float32)).writeto(files[name])
    return files


def test_with_the_err_the_science_term_is_its_source_variance_above_the_background(tmp_path):
    err = np.full((60, 60), 0.03)
    err[30, 30] = 0.5                                # a source
    files = _difference_inputs(tmp_path, err)
    gain = GAIN * EXPTIME
    uncertainty.compute_diffimage_uncertainty(gain, files["sci"], files["ref"], files["cov"], 1.0,
                                              files["diff"], tmp_path / "unc.fits", seed=1,
                                              science_err_filename=files["err"])
    unc = fits.getdata(tmp_path / "unc.fits").astype(np.float64)
    from rapidpipe.science.difference.statistics import fits_data_statistics_with_clipping
    std = fits_data_statistics_with_clipping(files["diff"], 3.0, 0, seed=1)["clippedstd"]
    ref_term = 0.4 / (gain * 4.0)
    err32 = np.float64(np.float32(0.03)) ** 2
    source = np.float64(np.float32(0.5)) ** 2 - err32
    # The science image's 50 DN/s are not read: the err's background gives the sky term zero.
    assert unc[0, 0] == pytest.approx(np.sqrt(ref_term + std ** 2), rel=1e-5)
    assert unc[30, 30] == pytest.approx(np.sqrt(source + ref_term + std ** 2), rel=1e-5)


def test_without_the_err_the_science_term_is_the_simple_poisson_model(tmp_path):
    files = _difference_inputs(tmp_path, np.full((60, 60), 0.03))
    gain = 2.0 * EXPTIME
    uncertainty.compute_diffimage_uncertainty(gain, files["sci"], files["ref"], files["cov"], 1.0,
                                              files["diff"], tmp_path / "unc.fits", seed=1)
    unc = fits.getdata(tmp_path / "unc.fits").astype(np.float64)
    from rapidpipe.science.difference.statistics import fits_data_statistics_with_clipping
    std = fits_data_statistics_with_clipping(files["diff"], 3.0, 0, seed=1)["clippedstd"]
    assert unc[0, 0] == pytest.approx(np.sqrt(50.0 / gain + 0.4 / (gain * 4.0) + std ** 2), rel=1e-5)
