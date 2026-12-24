"""Tests for rapidpipe.science.reference: dev's arithmetic, command lines, stamp.

The expected values are recomputed here from `dev`'s formulas
(``pipeline/referenceImageSubs.py`` and ``modules/utils/rapid_pipeline_subs.py``
on origin/dev), not read back from the code under test.
"""

from __future__ import annotations

import gzip
import math
import warnings
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits
from astropy.utils.exceptions import AstropyUserWarning

from rapidpipe.products import filters as products_filters
from rapidpipe.science.reference import awaicgen, catalog, header, measure, prep

AWAICGEN = {
    "awaicgen_input_images_list_file": "refimage_sci_inputs.txt",
    "awaicgen_input_uncert_list_file": "refimage_unc_inputs.txt",
    "awaicgen_pixelscale_absolute": 0.11,
    "awaicgen_inv_var_weight_flag": 0,
    "awaicgen_pixelflux_scale_flag": 1,
    "awaicgen_simple_coadd_flag": 1,
    "awaicgen_num_threads": 2,
    "awaicgen_output_mosaic_image_file": "awaicgen_output_mosaic_image.fits",
    "awaicgen_output_mosaic_cov_map_file": "awaicgen_output_mosaic_cov_map.fits",
    "awaicgen_output_mosaic_uncert_image_file": "awaicgen_output_mosaic_uncert_image.fits",
    "zprefimg_w146": 26.8630336165,
    "zprefimg_f184": 25.1999194557,
    "zprefimg": 17.0,
}


# ----------------------------------------------------------------------
# Filters and zero points
# ----------------------------------------------------------------------


@pytest.mark.parametrize("name", ["W146", "F146", "w146", " f146 "])
def test_zero_point_resolves_either_spelling(name):
    assert prep.get_reference_image_zeropoint(AWAICGEN, name) == 26.8630336165


def test_zero_point_falls_back_to_the_scalar():
    assert prep.get_reference_image_zeropoint(AWAICGEN, "H158") == 17.0
    assert prep.get_reference_image_zeropoint(AWAICGEN, None) == 17.0


def test_zero_point_without_scalar_or_entry_raises():
    d = {k: v for k, v in AWAICGEN.items() if k != "zprefimg"}
    with pytest.raises(KeyError):
        prep.get_reference_image_zeropoint(d, "H158")


def test_same_filter_accepts_both_spellings_only():
    assert prep.same_filter("F146", "W146")
    assert prep.same_filter("W146", "w146")
    assert prep.same_filter("F184", "F184")
    assert not prep.same_filter("F146", "F184")


def test_rapid_filter_name_normalises_to_the_rapid_spelling():
    assert prep.rapid_filter_name("F146") == "W146"
    assert prep.rapid_filter_name(" w146 ") == "W146"
    assert prep.rapid_filter_name("F062") == "R062"
    assert prep.rapid_filter_name("F184") == "F184"
    assert prep.rapid_filter_name("X999") == "X999"


def test_the_filter_map_resolves_to_the_one_in_products():
    """`rapidpipe.science.reference.prep` re-exports the one copy of `dev`'s
    filter map, in `rapidpipe.products.filters`, not an equal copy of it."""
    assert prep.rapid_filter_name is products_filters.rapid_filter_name
    assert prep.ROMAN_TO_RAPID_FILTER_NAMES is products_filters.ROMAN_TO_RAPID_FILTER_NAMES


def test_mjd_to_jd():
    assert prep.convert_mjd_to_jd(61679.086) == 61679.086 + 2400000.5


# ----------------------------------------------------------------------
# Per-frame preparation: dev's arithmetic
# ----------------------------------------------------------------------


def _frame(path: Path, data: np.ndarray, *, exptime=140.0, zptmag=26.84, mjd=61679.086,
           filt="W146", gz=True, pixel_scale=0.11, err=None) -> str:
    sci = fits.ImageHDU(data=data, name="SCI")
    sci.header["CTYPE1"], sci.header["CTYPE2"] = "RA---TAN", "DEC--TAN"
    sci.header["CRVAL1"], sci.header["CRVAL2"] = 150.0, 2.0
    sci.header["CD1_1"], sci.header["CD2_2"] = -pixel_scale / 3600.0, pixel_scale / 3600.0
    sci.header["CD1_2"], sci.header["CD2_1"] = 0.0, 0.0
    sci.header["EXPTIME"] = exptime
    sci.header["ZPTMAG"] = zptmag
    sci.header["MJD-OBS"] = mjd
    sci.header["FILTER"] = filt
    raw = path.with_suffix("") if gz else path
    hdus = [fits.PrimaryHDU(), sci] + ([fits.ImageHDU(data=err, name="ERR")] if err is not None else [])
    fits.HDUList(hdus).writeto(raw)
    if gz:
        path.write_bytes(gzip.compress(raw.read_bytes()))
        raw.unlink()
    return path.name


def _area_factor(path: Path) -> float:
    """A_mosaic / A as prep computes it, from the frame's CD as written (the card keeps ~15 digits)."""
    hdr = fits.getheader(path, 1)
    return ((0.11 / 3600.0) * (0.11 / 3600.0)) / abs(hdr["CD1_1"] * hdr["CD2_2"] - hdr["CD1_2"] * hdr["CD2_1"])


def test_reformat_frame_matches_devs_formulas_with_the_read_noise_in_electrons(tmp_path):
    rng = np.random.default_rng(1)
    data = rng.normal(1000.0, 50.0, size=(16, 12)).astype(np.float32)
    data[3, 4] = -200.0  # a negative pixel: dev takes |data_norm|
    name = _frame(tmp_path / "frame_a.fits.gz", data)
    gain, rn = 2.0, 9.4
    area_factor = _area_factor(tmp_path / name)

    result = prep.reformat_frame(tmp_path, name, AWAICGEN, gain, rn)

    # dev's arithmetic, with the pixel-area factor of decision reference-surface-brightness (~1 here)
    exptime, zptmag, zp = 140.0, 26.84, 26.8630336165
    scale = 10 ** (0.4 * (zp - zptmag)) * area_factor
    norm = np.array(data) / exptime
    expected = norm * scale
    # The read noise in electrons, its variance over gain**2 in DN**2 (dev's difference stage, d5ea8844).
    expected_unc = (np.sqrt(np.abs(norm) * exptime / gain + rn ** 2 / gain ** 2) / exptime) * scale

    assert result.reformatted == "frame_a_reformatted.fits"
    assert result.reformatted_unc == "frame_a_reformatted_unc.fits"
    assert result.flux_scale_factor == scale
    assert result.zprefimg == zp and result.exptime == exptime
    assert result.jd == 61679.086 + 2400000.5
    assert result.uncertainty_source == "model"  # no ERR HDU
    with fits.open(tmp_path / result.reformatted, checksum=True) as hdul:
        assert len(hdul) == 1
        assert hdul[0].header["BUNIT"] == "DN/s"
        assert hdul[0].header["FILTER"] == "W146"
        np.testing.assert_array_equal(hdul[0].data, expected)
        assert hdul[0].data.dtype.newbyteorder("=") == expected.dtype == np.float32
    with fits.open(tmp_path / result.reformatted_unc, checksum=True) as hdul:
        np.testing.assert_array_equal(hdul[0].data, expected_unc)
    # The delivered and unzipped files are gone, as dev removes them.
    assert not (tmp_path / "frame_a.fits").exists()
    assert not (tmp_path / "frame_a.fits.gz").exists()


def test_reformat_frame_takes_the_uncertainty_from_err_when_the_file_has_one(tmp_path):
    """Decision reference-err-uncertainty: ERR (DN) over EXPTIME, times the frame's scale, NaN kept."""
    rng = np.random.default_rng(2)
    data = rng.normal(1000.0, 50.0, size=(16, 12)).astype(np.float32)
    err = rng.uniform(5.0, 40.0, size=data.shape).astype(np.float32)
    data[5, 6] = err[5, 6] = np.nan  # a pixel intake masked
    name = _frame(tmp_path / "frame_e.fits.gz", data, err=err)

    result = prep.reformat_frame(tmp_path, name, AWAICGEN, 2.0, 9.4)

    expected_unc = (err / 140.0) * result.flux_scale_factor
    assert result.uncertainty_source == "err"
    with fits.open(tmp_path / result.reformatted_unc, checksum=True) as hdul:
        assert len(hdul) == 1
        assert hdul[0].header["BUNIT"] == "DN/s"
        np.testing.assert_array_equal(hdul[0].data, expected_unc)
        assert np.isnan(hdul[0].data[5, 6])
        assert np.count_nonzero(np.isnan(hdul[0].data)) == 1
    # Neither the gain nor the read noise enters: other values give the same image.
    other = prep.reformat_frame(tmp_path, _frame(tmp_path / "frame_f.fits.gz", data, err=err), AWAICGEN, 1.0, 20.0)
    np.testing.assert_array_equal(fits.getdata(tmp_path / other.reformatted_unc), expected_unc)


def test_reformat_frame_takes_an_unzipped_frame(tmp_path):
    name = _frame(tmp_path / "frame_b.fits", np.ones((4, 4), dtype=np.float32), gz=False)
    result = prep.reformat_frame(tmp_path, name, AWAICGEN, 2.0, 9.4)
    assert result.reformatted == "frame_b_reformatted.fits"


NOMINAL = {"F146": 27.01, "F184": 25.34}


def test_without_the_override_each_frame_is_scaled_by_its_own_zptmag(tmp_path):
    data = np.ones((4, 4), np.float32)
    names = [_frame(tmp_path / f"own_{i}.fits.gz", data, zptmag=zptmag) for i, zptmag in enumerate((26.84, 26.88))]
    factors = [_area_factor(tmp_path / n) for n in names]
    results = [prep.reformat_frame(tmp_path, n, AWAICGEN, 2.0, 9.4) for n in names]
    assert [r.flux_scale_factor for r in results] == [
        10 ** (0.4 * (26.8630336165 - zptmag)) * f for zptmag, f in zip((26.84, 26.88), factors)]
    assert {r.zptmag_source for r in results} == {"header"}


@pytest.mark.parametrize("filt", ["W146", "F146"])
def test_under_the_override_frames_of_a_filter_share_the_nominal_scale_factor(tmp_path, filt):
    """Commissioning 8a4a172d: the filter's nominal ZPTMAG, not the header's, sets the scale."""
    data = np.ones((4, 4), np.float32)
    area = (0.11 / 3600.0) ** 2
    results = [prep.reformat_frame(tmp_path, _frame(tmp_path / f"nom_{i}.fits.gz", data, zptmag=zptmag,
                                                    filt=filt), AWAICGEN, 2.0, 9.4, nominal_zptmag=NOMINAL,
                                   reference_pixel_area=area)
               for i, zptmag in enumerate((26.84, 26.88))]
    scale = 10 ** (0.4 * (26.8630336165 - 27.01))
    assert [r.flux_scale_factor for r in results] == [scale, scale]
    assert [r.zptmag for r in results] == [26.84, 26.88]  # the header values, for zptmag_rms
    assert {r.zptmag_source for r in results} == {"nominal"}
    with fits.open(tmp_path / results[0].reformatted) as hdul:
        np.testing.assert_array_equal(hdul[0].data, data / 140.0 * scale)


def test_under_the_override_a_filter_without_a_nominal_zptmag_fails(tmp_path):
    name = _frame(tmp_path / "h158.fits.gz", np.ones((4, 4), np.float32), filt="H158")
    with pytest.raises(KeyError, match="no nominal ZPTMAG for FILTER = H158"):
        prep.reformat_frame(tmp_path, name, AWAICGEN, 2.0, 9.4, nominal_zptmag=NOMINAL,
                            reference_pixel_area=(0.11 / 3600.0) ** 2)


def test_the_header_zptmag_pixel_area_is_replaced_by_the_mosaic_pixel(tmp_path):
    """Decision reference-surface-brightness: ZPTMAG's area (the frame's WCS pixel) out, the
    0.11 arcsec mosaic pixel's in, so two frames differing only in pixel size get the same
    surface brightness scale once their ZPTMAG carries that size."""
    data = np.ones((4, 4), np.float32)
    zp = 26.8630336165
    results = []
    for i, scale in enumerate((0.11, 0.10)):
        zptmag = 26.84 - 2.5 * np.log10(scale ** 2 / 0.11 ** 2)  # ZPTMAG = -2.5 log10(photmjsr x area), photmjsr fixed
        results.append(prep.reformat_frame(tmp_path, _frame(tmp_path / f"sb_{i}.fits.gz", data, zptmag=zptmag,
                                                            pixel_scale=scale), AWAICGEN, 2.0, 9.4))
    assert results[0].flux_scale_factor == pytest.approx(10 ** (0.4 * (zp - 26.84)), rel=1e-12)
    assert results[1].flux_scale_factor == pytest.approx(results[0].flux_scale_factor, rel=1e-12)
    assert results[1].pixel_area == pytest.approx((0.10 / 3600.0) ** 2, rel=1e-12)


def test_the_nominal_zptmag_needs_the_coadds_one_pixel_area(tmp_path):
    name = _frame(tmp_path / "noarea.fits.gz", np.ones((4, 4), np.float32), filt="F146")
    with pytest.raises(ValueError, match="reference_pixel_area"):
        prep.reformat_frame(tmp_path, name, AWAICGEN, 2.0, 9.4, nominal_zptmag=NOMINAL)


def test_a_run_body_from_before_nominal_pixel_area_keeps_devs_factor(tmp_path):
    name = _frame(tmp_path / "legacy.fits.gz", np.ones((4, 4), np.float32), pixel_scale=0.10)
    result = prep.reformat_frame(tmp_path, name, AWAICGEN, 2.0, 9.4, surface_brightness=False)
    assert result.flux_scale_factor == 10 ** (0.4 * (26.8630336165 - 26.84))


def test_pixel_area_reads_cd_or_cdelt_and_refuses_a_header_without_sky_axes():
    hdr = fits.Header({"CTYPE1": "RA---TAN-SIP", "CTYPE2": "DEC--TAN-SIP", "CDELT1": -2e-5, "CDELT2": 3e-5})
    assert prep.pixel_area_deg2(hdr) == pytest.approx(6e-10)
    hdr.update({"CD1_1": -1e-5, "CD1_2": 1e-6, "CD2_1": 2e-6, "CD2_2": 1e-5})
    assert prep.pixel_area_deg2(hdr) == pytest.approx(abs(-1e-5 * 1e-5 - 1e-6 * 2e-6))
    with pytest.raises(ValueError, match="no celestial WCS"):
        prep.pixel_area_deg2(fits.Header({"CTYPE1": "LINEAR", "CTYPE2": "LINEAR"}))


def test_list_files_stop_at_max(tmp_path):
    frames = [prep.PreparedFrame(f"f{i}_reformatted.fits", f"f{i}_reformatted_unc.fits",
                                 1.0, 1.0, 1.0, 1.0, 1.0, 1.0) for i in range(4)]
    prep.write_list_files(tmp_path, AWAICGEN, frames, 3)
    assert (tmp_path / "refimage_sci_inputs.txt").read_text() == \
        "f0_reformatted.fits\nf1_reformatted.fits\nf2_reformatted.fits\n"
    assert (tmp_path / "refimage_unc_inputs.txt").read_text().splitlines()[0] == \
        "f0_reformatted_unc.fits"


# ----------------------------------------------------------------------
# awaicgen
# ----------------------------------------------------------------------


def test_awaicgen_command_is_devs_for_the_default_mosaic():
    d = awaicgen.awaicgen_dict_for_mosaic(
        AWAICGEN, naxis1=7000, naxis2=7000, cdelt1=-0.000030555555556, rotation=0.0,
        ra_center=267.53906, dec_center=-29.827858)
    size = str(math.fabs(-0.000030555555556) * float(7000))
    assert awaicgen.build_awaicgen_command_line_args(d) == [
        "awaicgen", "-f1", "refimage_sci_inputs.txt", "-f3", "refimage_unc_inputs.txt",
        "-X", size, "-Y", size, "-R", "267.53906", "-D", "-29.827858", "-C", "0.0",
        "-pa", "0.11", "-wf", "0", "-sf", "1", "-sc", "1", "-nt", "2",
        "-o1", "awaicgen_output_mosaic_image.fits",
        "-o2", "awaicgen_output_mosaic_cov_map.fits",
        "-o3", "awaicgen_output_mosaic_uncert_image.fits", "-v"]
    # awaicgen truncates size / scale to the pixel count: dev's cdelt gives 7000.
    assert int(float(size) / (0.11 / 3600.0)) == 7000


def test_awaicgen_executable_is_configurable():
    d = awaicgen.awaicgen_dict_for_mosaic(
        AWAICGEN, naxis1=10, naxis2=20, cdelt1=-0.1, rotation=5.0, ra_center=1.0,
        dec_center=2.0)
    args = awaicgen.build_awaicgen_command_line_args(d, "/opt/rapid/bin/awaicgen")
    assert args[0] == "/opt/rapid/bin/awaicgen"
    assert args[args.index("-X") + 1] == str(0.1 * 10.0)
    assert args[args.index("-Y") + 1] == str(0.1 * 20.0)
    assert args[args.index("-C") + 1] == "5.0"


# ----------------------------------------------------------------------
# SExtractor
# ----------------------------------------------------------------------


def test_sextractor_command_sets_devs_per_call_values():
    table = {f"sextractor_{k}": "x" for k in (
        "input_image", "catalog_name", "catalog_type", "parameters_name", "detect_type",
        "detect_minarea", "detect_maxarea", "thresh_type", "detect_thresh",
        "analysis_thresh", "filter", "filter_name", "filter_thresh", "deblend_nthresh",
        "deblend_mincont", "clean", "clean_param", "mask_type", "weight_type",
        "rescale_weights", "weight_image", "weight_gain", "weight_thresh", "flag_image",
        "flag_type", "phot_apertures", "phot_autoparams", "phot_petroparams",
        "phot_autoapers", "phot_fluxfrac", "satur_level", "satur_key", "mag_zeropoint",
        "mag_gamma", "gain", "gain_key", "pixel_scale", "seeing_fwhm", "starnnw_name",
        "back_type", "back_value", "back_size", "back_filtersize", "backphoto_type",
        "backphoto_thick", "back_filtthresh", "checkimage_type", "checkimage_name",
        "memory_objstack", "memory_pixstack", "memory_bufsize", "assoc_name", "assoc_data",
        "assoc_params", "assoccoord_type", "assoc_radius", "assoc_type", "assocselec_type",
        "verbose_type", "header_suffix", "write_xml", "nthreads", "fits_unsigned",
        "interp_maxxlag", "interp_maxylag", "interp_type")}
    args, name = catalog.sextractor_refimage_command(
        table, "/code/cdf", "awaicgen_output_mosaic_image.fits",
        "awaicgen_output_mosaic_uncert_image.fits")
    assert name == "awaicgen_output_mosaic_refimsexcat.txt"
    assert args[:2] == ["sex", "awaicgen_output_mosaic_image.fits"]

    def opt(o):
        return args[args.index(o) + 1]
    assert opt("-CATALOG_NAME") == name
    assert opt("-WEIGHT_IMAGE") == "awaicgen_output_mosaic_uncert_image.fits"
    assert opt("-PARAMETERS_NAME") == "/code/cdf/rapidSexParamsRefImage.inp"
    assert opt("-FILTER_NAME") == "/code/cdf/rapidSexRefImageFilter.conv"
    assert opt("-STARNNW_NAME") == "/code/cdf/rapidSexRefImageStarGalaxyClassifier.nnw"


def test_fwhm_statistics_is_the_point_source_mode(tmp_path):
    """fwhmmedpix is the mode over point sources, not the median (dev 1822789e).

    Thirty stars sit at 2.0 px, forty more point sources spread over 2.5 to
    6 px (their median is near 2.7), and twenty elongated galaxies at 9 px
    fail the cut; min and max stay over all sources, fwhm_ref is the mode in
    arcsec.
    """
    params = tmp_path / "p.inp"
    params.write_text("NUMBER\nFLAGS\nELONGATION\nFWHM_IMAGE\nFLUX_AUTO\nFLUXERR_AUTO\n")
    fwhm = [2.0] * 30 + list(np.linspace(2.5, 6.0, 40)) + [9.0] * 20
    elongation = [1.0] * 70 + [2.0] * 20
    rows = [f"{i} 0 {e} {f} 1000.0 10.0" for i, (f, e) in enumerate(zip(fwhm, elongation))]
    cat = tmp_path / "c.txt"
    cat.write_text("#   1 NUMBER\n" + "\n".join(rows) + "\n")
    stats = catalog.fwhm_statistics(cat, params)
    assert np.median(fwhm[:70]) > 2.5
    assert stats.fwhmmedpix == pytest.approx(2.0, abs=0.05)
    assert (stats.fwhmminpix, stats.fwhmmaxpix) == (2.0, 9.0)
    assert stats.nsexcatsources == 90
    assert stats.fwhm_ref == pytest.approx(stats.fwhmmedpix * 0.11)


def test_fwhm_statistics_empty_catalog_raises_as_dev(tmp_path):
    params = tmp_path / "p.inp"
    params.write_text("FLAGS\nELONGATION\nFWHM_IMAGE\nFLUX_AUTO\nFLUXERR_AUTO\n")
    cat = tmp_path / "c.txt"
    cat.write_text("#   1 FWHM_IMAGE\n")
    with pytest.raises(ValueError):
        catalog.fwhm_statistics(cat, params)


# ----------------------------------------------------------------------
# Measurements
# ----------------------------------------------------------------------


def test_cov5percent_on_a_synthetic_map(tmp_path):
    cov = np.array([[0, 1, 5], [7, 10, 2]], dtype=np.float32)
    path = tmp_path / "cov.fits"
    fits.PrimaryHDU(data=cov).writeto(path)
    # capped: 0+1+5+5+5+2 = 18 over 5 * 6 pixels
    assert measure.compute_cov5percent(path) == pytest.approx(18 / 30 * 100)


def test_cov5percent_full_depth_is_100(tmp_path):
    path = tmp_path / "cov.fits"
    fits.PrimaryHDU(data=np.full((4, 4), 9.0, dtype=np.float32)).writeto(path)
    assert measure.compute_cov5percent(path) == 100.0


def test_saturation_rate_is_devs_stopgap():
    assert measure.saturation_level_refimage_rate(100000.0) == 100000.0 / 60.0


def test_measure_mosaic_reports_refimmeta_fields(tmp_path):
    image = np.full((20, 20), 3.0, dtype=np.float32)
    image[0, :] = np.nan
    cov = np.full((20, 20), 2.0, dtype=np.float32)
    unc = np.full((20, 20), 0.5, dtype=np.float32)
    for name, data in (("i.fits", image), ("c.fits", cov), ("u.fits", unc)):
        fits.PrimaryHDU(data=data).writeto(tmp_path / name)
    m = measure.measure_mosaic(tmp_path / "i.fits", tmp_path / "c.fits", tmp_path / "u.fits",
                               sextractor_satur_level=100000.0, seed=7)
    assert m.cov5percent == pytest.approx(40.0)
    assert m.medncov == 2.0 and m.medpixunc == 0.5
    assert m.npixnan == 20 and m.gmedian == 3.0 and m.gmin == 3.0 and m.gmax == 3.0
    assert set(m.to_dict()) == {"cov5percent", "medncov", "medpixunc", "npixsat", "npixnan", "clmean",
                                "clstddev", "clnoutliers", "gmedian", "datascale", "gmin",
                                "gmax"}


# ----------------------------------------------------------------------
# Header stamp
# ----------------------------------------------------------------------


def _values(n: int = 3) -> header.StampValues:
    return header.StampValues(
        field=4711398, exposure_filter="W146", cov5percent=33.75, nframes=n,
        refimage_input_filenames=tuple(f"frame{i}.fits.gz" for i in range(n)),
        jdstart=2461679.586, jdend=2461679.606, zprefimg=26.8630336165,
        total_refimage_exptime=420.0, run=11, job=12, attempt=2,
        infobits=2**4 + 2**8, status=0,
        infobit_cards=(("BIT04", 4, "pXX PCTILE..."), ("BIT08", 8, "NUMBER OF ...")))


def test_infile_keywords_are_devs():
    assert header.infile_keyword(1) == "INFIL001"
    assert header.infile_keyword(10) == "INFIL010"
    assert header.infile_keyword(99) == "INFIL099"
    assert header.infile_keyword(100) == "INFIL100"


def test_stamp_writes_devs_keywords_without_fid_plus_the_foundations(tmp_path):
    path = tmp_path / "image.fits"
    data = np.arange(12, dtype=np.float64).reshape(3, 4)
    fits.PrimaryHDU(data=data).writeto(path)
    header.add_keywords_to_reference_image_header(path, _values())
    with warnings.catch_warnings():
        warnings.simplefilter("error", AstropyUserWarning)
        with fits.open(path, checksum=True) as hdul:
            hdr = hdul[0].header
            assert hdul[0].data.dtype == np.dtype(">f4")
            np.testing.assert_array_equal(hdul[0].data, data.astype(np.float32))
    assert "FID" not in hdr
    assert hdr["BUNIT"] == "DN/s" and hdr["FIELD"] == 4711398 and hdr["FILTER"] == "W146"
    assert hdr.comments["FIELD"] == "Roman sky-tile number"
    assert hdr["COV5PERC"] == 33.75 and hdr["NFRAMES"] == 3
    assert hdr["JDSTART"] == 2461679.586 and hdr["JDEND"] == 2461679.606
    assert hdr["MAGZP"] == 26.8630336165 and hdr["TOTEXPTM"] == 420.0
    assert [hdr[f"INFIL00{i}"] for i in (1, 2, 3)] == \
        ["frame0.fits.gz", "frame1.fits.gz", "frame2.fits.gz"]
    assert (hdr["RPRUN"], hdr["RPJOB"], hdr["RPATTMPT"], hdr["RPSTAGE"]) == \
        (11, 12, 2, "reference")
    assert (hdr["INFOBITS"], hdr["STATUS"]) == (272, 0)
    assert hdr.comments["INFOBITS"] == "infoBits string; bit(s) = 4, 8"
    assert (hdr["BIT04"], hdr["BIT08"]) == (4, 8)
    assert hdr["ZPSOURCE"] == "header"
    assert "CHECKSUM" in hdr and "DATASUM" in hdr


def test_no_gain_or_gaineff_reaches_a_reformatted_frame_and_no_gain_the_stamped_reference(tmp_path):
    name = _frame(tmp_path / "frame_g.fits", np.ones((4, 4), dtype=np.float32), gz=False)
    with fits.open(tmp_path / name, mode="update") as hdul:
        hdul[1].header["GAIN"], hdul[1].header["RDNOISE"] = 2.0, 9.4
        hdul[1].header["GAINEFF"], hdul[1].header["RDNOIEFF"] = 1.7, 4.6
    result = prep.reformat_frame(tmp_path, name, AWAICGEN, 2.0, 9.4)
    for output in (result.reformatted, result.reformatted_unc):
        hdr = fits.getheader(tmp_path / output, 0)
        assert not {"GAIN", "RDNOISE", "GAINEFF", "RDNOIEFF"} & set(hdr) and hdr["EXPTIME"] == 140.0

    path = tmp_path / "image.fits"
    fits.PrimaryHDU(np.ones((3, 4)), fits.Header({"GAIN": 0.0, "RDNOISE": 9.4})).writeto(path)
    header.add_keywords_to_reference_image_header(path, _values())
    with fits.open(path, checksum=True) as hdul:
        assert "GAIN" not in hdul[0].header and "RDNOISE" not in hdul[0].header
        assert hdul[0].verify_checksum() == 1
