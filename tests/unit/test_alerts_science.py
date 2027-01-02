"""Tests for rapidpipe.science.alerts: the schema, stamps, container byte ranges, assembly.

No database, no network: the pure functions.
"""

from __future__ import annotations

import io
import json
import math

import fastavro
import numpy as np
import pytest
from astropy.io import fits

import rapid_alert_packet
from rapid_alert_packet import read_cutout

from rapidpipe.science.alerts import assemble, crossmatch, cutouts, gen_schema
from rapidpipe.science.alerts.param_registry import (
    ALERT_PARAMS, DIA_SOURCE_JOB_BITS, DIA_SOURCE_XSID_BITS, NOT_USED, VERSION, dia_source_id,
    dia_source_pair)
from rapidpipe.science.alerts.records import Cutouts, ObjectRecord, ReliabilityScore, Source


#: An exposures row's Roman observation identifiers, as the packet stage selects them.
IDENTIFIERS = {"program_id": -1, "execution_plan": 1, "obs_pass": 4, "segment": 1,
               "observation": 1, "visit": 1, "exposure": 1,
               "observation_id": "003420100400100100101101001"}

#: Each identifier's alert field.
WIRE_NAMES = {"program_id": "program", "execution_plan": "plan", "obs_pass": "pass",
              "segment": "segment", "observation": "observation", "visit": "visit",
              "exposure": "exposure", "observation_id": "observationId"}

#: A set's pipelineVersion, the image's commit cut to 8 hex.
PIPELINE_VERSION = "8ac9aa58"

#: Half of :func:`_source`'s 139.8 s exposure: its midpoint is its mjdobs plus this (00.10's times).
HALF_EXPOSURE_DAYS = 139.8 / 2.0 / 86400.0


def _source(sid, **overrides):
    row = {"sid": sid, "source_job": 77, "expid": 1234, "sca": 7, "mjdobs": 61273.125, "ra": 269.45,
           "dec": -28.77, "x": 10.0, "y": 12.0, "band": "F184", "xerr": 0.01,
           "yerr": 0.02, "raerr": 3.0e-7, "decerr": 6.0e-7, "ixx": 0.6, "iyy": 0.5, "ixy": -0.05, "fluxfit": 100.0, "fluxerr": 2.0, "flags": 0, "field": 5321,
           "hp6": 1, "hp9": 2, "pid": 4242, "isdiffpos": True, "qfit": 0.1, "cfit": 0.1,
           "redchi": 1.0, "npixfit": 25, "sharpness": 0.5, "roundness1": 0.0,
           "roundness2": 0.0, "peak": 12.0, "xapflux": None, "xapfluxerr": None, "exptime": 139.8, "mjdmid": None, **IDENTIFIERS,
           "survey": "SOCSIMS", "program_category": "SIM", "rb": None, "rblabel": None,
           "zptmag": 25.801, "pixel_area_map": "roman_wfi_area_0085.asdf", "elongation": 1.1}
    row.update(overrides)
    return Source.from_row(row, strict=True)


def _object_row(object_id, sid, **overrides):
    # One detection's position statistics: the mean at ra0, dec0, a standard deviation of 0
    row = {"sid": sid, "merges_aid": object_id, "association_set": "A1", "aid": object_id, "ra0": 269.45, "dec0": -28.77,
           "meanra": 269.45, "meandec": -28.77, "stdevra": 0.0, "stdevdec": 0.0, "nsources": 1}
    row.update(overrides)
    return row


def test_packaged_schema_matches_the_registry():
    assert assemble.schema_problems() == []
    assert assemble.SCHEMA_VERSION == VERSION == "00.13"
    schema = assemble.load_schema()
    assert schema["name"] == "rapid.v00_13.alert"


def test_schema_problems_names_a_drifted_file(tmp_path):
    root = tmp_path / "schema"
    for path in assemble.schema_paths():
        target = root / path.relative_to(assemble.SCHEMA_ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(path.read_text())
    alert = root / "00" / "13" / "rapid.v00_13.alert.avsc"
    data = json.loads(alert.read_text())
    data["fields"] = data["fields"][:-1]
    alert.write_text(json.dumps(data))
    assert any("alert.avsc" in p for p in assemble.schema_problems(root))
    with pytest.raises(RuntimeError, match="out of sync"):
        assemble.load_schema(schema_root=root)


def _copy_packaged_schema(root):
    for path in assemble.schema_paths():
        target = root / path.relative_to(assemble.SCHEMA_ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(path.read_text())


def test_gen_schema_reproduces_the_packaged_files_byte_for_byte(tmp_path):
    """The checked-in 00.13 files are exactly what the writer makes from the registry."""
    assert gen_schema.generate(schema_root=tmp_path, out=io.StringIO()) is True
    for path in assemble.schema_paths():
        written = tmp_path / path.relative_to(assemble.SCHEMA_ROOT)
        assert written.read_text() == path.read_text(), path.name


def test_gen_schema_check_flags_a_type_change(tmp_path):
    """A field whose type drifts is a problem, which the names-only check missed."""
    root = tmp_path / "schema"
    _copy_packaged_schema(root)
    assert gen_schema.main(["--check", "--schema-root", str(root)]) == 0
    source = root / "00" / "13" / "rapid.v00_13.diaSource.avsc"
    data = json.loads(source.read_text())
    field = next(f for f in data["fields"] if f["name"] == "ra")
    field["type"] = "float"
    source.write_text(json.dumps(data))
    assert assemble.schema_problems(root) == ["rapid.v00_13.diaSource.avsc differs from the registry"]
    out = io.StringIO()
    assert gen_schema.generate(schema_root=root, check=True, out=out) is False
    assert "DIFFERS  rapid.v00_13.diaSource.avsc" in out.getvalue()
    assert '-      "type": "float"' in out.getvalue()
    assert gen_schema.main(["--check", "--schema-root", str(root)]) == 1


def test_gen_schema_writes_a_new_version_that_loads(tmp_path):
    assert gen_schema.main(["01.02", "--schema-root", str(tmp_path)]) == 0
    paths = assemble.schema_paths("01.02", tmp_path)
    assert all(p.exists() for p in paths)
    assert json.loads(paths[0].read_text())["namespace"] == "rapid.v01_02"
    assert not (tmp_path / "latest.txt").exists()
    schema = assemble.load_schema("01.02", tmp_path)
    assert schema["name"] == "rapid.v01_02.alert"


def test_gen_schema_rejects_a_malformed_version(capsys):
    with pytest.raises(SystemExit) as exc:
        gen_schema.main(["7"])
    assert exc.value.code == 64
    assert "must be <major>.<minor>" in capsys.readouterr().err


def test_extract_stamp_is_devs_geometry_with_shifted_crpix():
    image = np.arange(200 * 200, dtype=np.float32).reshape(200, 200)
    header = fits.Header()
    header["CTYPE1"], header["CTYPE2"] = "RA---TAN", "DEC--TAN"
    header["CRPIX1"], header["CRPIX2"] = 100.5, 100.5
    header["CRVAL1"], header["CRVAL2"] = 269.45, -28.77
    header["OBJECT"] = "not copied"
    stamp = cutouts.extract_stamp(image, 101.0, 101.0, header=header)
    with fits.open(io.BytesIO(stamp)) as hdus:
        assert hdus[0].data is None and isinstance(hdus[1], fits.CompImageHDU)   # fpack's layout
    data, out = read_cutout(stamp)
    assert data.shape == (129, 129) and data.dtype == np.float32
    # 1-based (101, 101) is numpy [100, 100], the stamp's centre
    assert data[64, 64] == image[100, 100]
    assert out["CRPIX1"] == pytest.approx(100.5 - (100 - 64))
    assert out["CRPIX2"] == pytest.approx(100.5 - (100 - 64))
    assert "OBJECT" not in out


def test_every_stamp_has_a_bunit_the_parents_when_it_has_one():
    image = np.ones((50, 50), dtype=np.float32)
    header = fits.Header()
    header["BUNIT"] = "DN"
    _, copied = read_cutout(cutouts.extract_stamp(image, 25.0, 25.0, header=header))
    assert copied["BUNIT"] == "DN"
    _, unheaded = read_cutout(cutouts.extract_stamp(image, 25.0, 25.0))
    _, unitless = read_cutout(cutouts.extract_stamp(image, 25.0, 25.0, header=fits.Header()))
    assert unheaded["BUNIT"] == unitless["BUNIT"] == cutouts.STAMP_DEFAULT_BUNIT == "DN/s"


def test_extract_stamp_fills_off_chip_pixels_and_refuses_no_overlap():
    image = np.ones((50, 50), dtype=np.float32)
    stamp = cutouts.extract_stamp(image, 1.0, 1.0)
    data, _ = read_cutout(stamp)
    assert data.shape == (129, 129)
    assert data[0, 0] == cutouts.STAMP_FILL_VALUE and data[64, 64] == pytest.approx(1.0, abs=0.1)
    assert cutouts.extract_stamp(image, 500.0, 500.0) is None
    assert cutouts.extract_stamp(None, 1.0, 1.0) is None


def test_a_stamp_is_quantized_to_a_quarter_of_its_noise_keeps_zeros_and_nans_and_repeats_its_bytes():
    rng = np.random.default_rng(7)
    image = rng.normal(0.0, 2.0, (300, 300)).astype(np.float32)
    image[150, 60] = np.nan                                         # inside the stamp, on the chip
    stamp = cutouts.extract_stamp(image, 21.0, 151.0)              # 44 columns off the chip
    data, _ = read_cutout(stamp)
    cut = image[86:215, 0:85]
    assert np.all(data[:, :44] == cutouts.STAMP_FILL_VALUE) and not np.any(data[:, 44:] == 0.0)
    assert np.array_equal(np.isnan(data[:, 44:]), np.isnan(cut))
    error = (data[:, 44:] - cut)[np.isfinite(cut)]
    assert np.abs(error).max() < 2.0 / 4 and 0.0 < error.std() < 2.0 / 8   # the step is noise / 4
    assert len(stamp) < 129 * 129 * 4 / 2                                 # under half the float32 pixels
    assert cutouts.extract_stamp(image, 21.0, 151.0) == stamp
    plain = io.BytesIO()
    fits.PrimaryHDU(cut).writeto(plain)
    assert np.array_equal(read_cutout(plain.getvalue())[0], cut, equal_nan=True)   # a 00.08 stamp still reads


def test_load_fits_image_reads_the_first_image_hdu(tmp_path):
    path = tmp_path / "x.fits"
    fits.HDUList([fits.PrimaryHDU(), fits.ImageHDU(np.zeros((3, 4), dtype=np.float32))]).writeto(path)
    pixels, header = cutouts.load_fits_image(path)
    assert pixels.shape == (3, 4) and header is not None
    assert cutouts.load_fits_image(tmp_path / "missing.fits") == (None, None)


def _alert(sid=1, *, prv=(), cutout=None, source=None, reliability=(None, None), scores=(),
           injection_version=None):
    source = source or _source(sid)
    obj = ObjectRecord.from_row(_object_row(900, sid), strict=True)
    ss = None                                        # the solar-system match did not run
    source.is_ss_candidate = crossmatch.ss_candidate(ss)
    return assemble.assemble_alert(source, obj, list(prv), ss_matches=ss, ref_matches=None,
                                   ned_matches=None, cutouts=Cutouts(difference=cutout),
                                   time_proc=61274.0, reliability=reliability, scores=scores,
                                   pipeline_version=PIPELINE_VERSION, injection_version=injection_version)


def test_assemble_alert_is_devs_packet():
    earlier = _source(2, mjdobs=61200.0, aid=900)
    alert = _alert(prv=[earlier], cutout=b"FITS")
    assert set(alert) == {p.name for p in ALERT_PARAMS if p.status is not NOT_USED}
    assert alert["schemaVersion"] == "00.13"
    assert alert["diaObject"]["diaObjectId"] == 900 and "diaObjectId" not in alert["diaSource"]
    assert alert["diaSource"]["isNegative"] is False
    assert alert["diaSource"]["isSSCandidate"] is None
    assert alert["diaObject"]["firstDiaSourceMjd"] == pytest.approx(61200.0 + HALF_EXPOSURE_DAYS)
    assert alert["diaObject"]["lastDiaSourceMjd"] == alert["diaSource"]["midpointMjd"]
    assert "validityStartMjd" not in alert["diaObject"]     # out of 00.10 until reprocessing is designed
    assert len(alert["prvDiaSources"]) == 1
    assert alert["ssMatches"] is None and alert["refStarMatches"] is None
    decoded = fastavro.schemaless_reader(
        io.BytesIO(assemble.serialize_alert(alert, assemble.load_schema())),
        assemble.load_schema())
    assert decoded["diaSourceId"] == dia_source_id(77, 1) and decoded["cutoutDifference"] == b"FITS"


def test_dia_source_id_tells_apart_one_xsid_in_two_jobs_and_decodes_to_the_pair():
    """The id packs (job, xsid): one xsid in two sets gives two ids, each decoding to its pair."""
    ids = [dia_source_id(job, 7) for job in (161137, 161138)]
    assert ids[0] != ids[1]
    assert [dia_source_pair(i) for i in ids] == [(161137, 7), (161138, 7)]
    largest = dia_source_id((1 << DIA_SOURCE_JOB_BITS) - 1, (1 << DIA_SOURCE_XSID_BITS) - 1)
    assert largest == (1 << 63) - 1                     # the largest positive Avro long
    assert dia_source_pair(largest) == ((1 << DIA_SOURCE_JOB_BITS) - 1, (1 << DIA_SOURCE_XSID_BITS) - 1)


@pytest.mark.parametrize("job, xsid", [(1 << DIA_SOURCE_JOB_BITS, 1), (1, 1 << DIA_SOURCE_XSID_BITS),
                                       (-1, 1), (1, -1), (None, 1), (1, 2.0)])
def test_dia_source_id_refuses_a_job_or_xsid_past_its_width(job, xsid):
    """Past its width, negative or not an integer: refused, never wrapped into another pair's id."""
    with pytest.raises((ValueError, TypeError)):
        dia_source_id(job, xsid)


def _flux_block(dia_object, band):
    return {k: v for k, v in dia_object.items() if k.startswith(band + "PsfFlux")}


def test_the_diaobject_carries_the_per_filter_statistics_of_the_detections():
    """The trigger and its history, grouped by filter; a filter with no detection ships null."""
    earlier = _source(2, mjdobs=61200.0, aid=900, fluxfit=200.0, fluxerr=4.0)     # F184, as the trigger
    other = _source(3, mjdobs=61100.0, aid=900, band="W146", fluxfit=50.0, fluxerr=5.0, isdiffpos=False)
    alert = _alert(prv=[earlier, other])
    obj = alert["diaObject"]
    assert _flux_block(obj, "F184") == {
        "F184PsfFluxMean": pytest.approx(150.0), "F184PsfFluxMeanErr": pytest.approx(math.hypot(2.0, 4.0) / 2),
        "F184PsfFluxSigma": pytest.approx(50.0), "F184PsfFluxNdata": 2, "F184PsfFluxMin": 100.0,
        "F184PsfFluxMax": 200.0, "F184PsfFluxMaxSlope": pytest.approx(100.0 / 73.125),
        "F184PsfFluxErrMean": pytest.approx(3.0)}
    assert _flux_block(obj, "F146") == {       # the negative detection, negated, in Roman's spelling
        "F146PsfFluxMean": -50.0, "F146PsfFluxMeanErr": 5.0, "F146PsfFluxSigma": 0.0, "F146PsfFluxNdata": 1,
        "F146PsfFluxMin": -50.0, "F146PsfFluxMax": -50.0, "F146PsfFluxMaxSlope": None, "F146PsfFluxErrMean": 5.0}
    assert all(v is None for v in _flux_block(obj, "F062").values())
    assert (obj["ra"], obj["dec"], obj["raSigma"], obj["decSigma"]) == (269.45, -28.77, 0.0, 0.0)


def test_an_object_without_a_mean_position_is_refused_not_sent_null():
    """00.10: ra, dec, raSigma and decSigma are non-null; the trigger is always a member of the sums."""
    source = _source(1)
    obj = ObjectRecord.from_row(_object_row(900, 1, meanra=None, meandec=None), strict=True)
    with pytest.raises(ValueError, match="'ra'"):
        assemble.assemble_alert(source, obj, [], ss_matches=None, ref_matches=None, ned_matches=None,
                                cutouts=Cutouts(), time_proc=61274.0, pipeline_version=PIPELINE_VERSION,
                                injection_version=None)


def test_the_statistics_are_over_the_detections_given_not_the_windowed_history():
    old = _source(2, mjdobs=60000.0, aid=900, fluxfit=300.0, fluxerr=4.0)
    source = _source(1)
    obj = ObjectRecord.from_row(_object_row(900, 1, meanra=269.4501, meandec=-28.7701), strict=True)
    alert = assemble.assemble_alert(source, obj, [], ss_matches=None, ref_matches=None, ned_matches=None,
                                    cutouts=Cutouts(), time_proc=61274.0, detections=[source, old],
                                    pipeline_version=PIPELINE_VERSION, injection_version=None)
    assert alert["diaObject"]["F184PsfFluxNdata"] == 2 and alert["diaObject"]["F184PsfFluxMean"] == 200.0
    # the real first, outside prv's window; each the detection's midpoint
    assert alert["diaObject"]["firstDiaSourceMjd"] == pytest.approx(60000.0 + HALF_EXPOSURE_DAYS)
    assert alert["diaObject"]["lastDiaSourceMjd"] == pytest.approx(61273.125 + HALF_EXPOSURE_DAYS)
    assert (alert["diaObject"]["ra"], alert["diaObject"]["dec"]) ==(269.4501, -28.7701)


def test_the_diasource_carries_the_exposures_identifiers_and_the_survey_and_its_category():
    alert = _alert()
    assert {wire: alert["diaSource"][wire] for wire in WIRE_NAMES.values()} == {
        WIRE_NAMES[k]: v for k, v in IDENTIFIERS.items()}
    assert (alert["diaSource"]["survey"], alert["diaSource"]["programCategory"]) == ("SOCSIMS", "SIM")


def test_a_program_with_no_surveys_row_gives_survey_and_category_null():
    source = _source(1, survey=None, program_category=None, aid=900)
    record = assemble.build_dia_source(source)
    assert (record["survey"], record["programCategory"]) == (None, None)


def test_a_forced_measurement_carries_its_fit_flags():
    from rapidpipe.science.alerts import forced as fp
    from rapidpipe.science.alerts.records import ForcedPhot

    flags = 4 | fp.FLAG_NONFINITE                       # a photutils bit and ours, as packet ORs them
    record = assemble.build_dia_forced_source(ForcedPhot(
        forced_id=1, aid=900, expid=1234, sca=7, ra=269.45, dec=-28.77, mjdobs=61273.125,
        time_proc=61274.0, band="F184", flux=None, fluxerr=None, flags=flags))
    assert record["psfFitFlags"] == 4 | 65536


def test_the_alert_carries_the_pipeline_version_it_is_given_and_requires_one():
    source, obj = _source(1, aid=900), ObjectRecord.from_row(_object_row(900, 1), strict=True)
    alert = assemble.assemble_alert(source, obj, [], ss_matches=None, ref_matches=None, ned_matches=None,
                                    cutouts=Cutouts(), time_proc=61274.0, pipeline_version="8ac9aa58",
                                    injection_version=None)
    assert alert["pipelineVersion"] == "8ac9aa58"
    assert "observationReason" not in alert and "targetName" not in alert
    with pytest.raises(TypeError, match="pipeline_version"):
        assemble.assemble_alert(source, obj, [], ss_matches=None, ref_matches=None,  # type: ignore[call-arg]
                                ned_matches=None, cutouts=Cutouts(), time_proc=61274.0)


def test_an_unfitted_source_sends_null_psf_fields_and_its_aperture_flux():
    unfitted = _source(1, fluxfit=None, fluxerr=None, flags=None, apflux=40.0, apfluxerr=4.0, aid=900)
    alert = _alert(source=unfitted)
    fastavro.validation.validate(alert, assemble.load_schema(), raise_errors=True)
    record = alert["diaSource"]
    assert (record["psfFlux"], record["psfFluxErr"], record["snr"], record["psfFitFlags"]) == (None,) * 4
    assert (record["apFlux"], record["apFluxErr"]) == (40.0, 4.0)
    assert alert["diaObject"]["F184PsfFluxNdata"] is None          # no PSF flux to count


def test_a_catalogs_unknown_flags_are_sent_null_not_false_or_0():
    from rapidpipe.science.alerts.records import GaiaMatch, LvsMatch

    source, obj = _source(1, aid=900), ObjectRecord.from_row(_object_row(900, 1), strict=True)
    alert = assemble.assemble_alert(
        source, obj, [], ss_matches=None, ref_matches=None, ned_matches=None, cutouts=Cutouts(),
        time_proc=61274.0, pipeline_version=PIPELINE_VERSION, injection_version=None,
        gaia_matches=[GaiaMatch(source_id=42, ra=269.45, dec=-28.77, sep=0.1, pa=10.0)],
        lvs_matches=[LvsMatch(prefname="G1", ra=269.45, dec=-28.77, sep=3.0, pa=20.0)])
    fastavro.validation.validate(alert, assemble.load_schema(), raise_errors=True)
    gaia, lvs = alert["gaiaMatches"][0], alert["lvsMatches"][0]
    assert {gaia[k] for k in ("photVariableFlag", "nonSingleStar", "inQsoCandidates", "inGalaxyCandidates",
                              "duplicatedSource", "ipdFracMultiPeak")} == {None}
    assert (lvs["zQual"], lvs["diamQual"]) == (None, None)


def test_the_alert_carries_the_time_it_was_assembled_as_its_diasource_does():
    alert = _alert()
    assert alert["timeProcessedMjd"] == alert["diaSource"]["timeProcessedMjd"]
    source, obj = _source(1, aid=900), ObjectRecord.from_row(_object_row(900, 1), strict=True)
    alert = assemble.assemble_alert(source, obj, [], ss_matches=None, ref_matches=None, ned_matches=None,
                                    cutouts=Cutouts(), time_proc=61274.5, pipeline_version=PIPELINE_VERSION,
                                    injection_version=None)
    assert alert["timeProcessedMjd"] == alert["diaSource"]["timeProcessedMjd"] == 61274.5


def test_a_negative_source_carries_its_fluxes_and_snr_negative_on_the_wire():
    """Fitted on the negated difference image and stored positive, its psfFlux and snr are sent
    signed; its forced apFlux, measured on the positive image, is signed already and sent as is."""
    negative = _source(1, isdiffpos=False, apflux=-40.0, apfluxerr=4.0, aid=900)
    wire = assemble.build_dia_source(negative)
    assert (wire["psfFlux"], wire["apFlux"], wire["snr"]) == (-100.0, -40.0, -50.0)
    assert (wire["psfFluxErr"], wire["apFluxErr"], wire["isNegative"]) == (2.0, 4.0, True)
    assert negative.fluxfit == 100.0                               # the record keeps the stored sign
    positive = assemble.build_dia_source(_source(2, apflux=40.0, apfluxerr=4.0, aid=900))
    assert (positive["psfFlux"], positive["apFlux"], positive["snr"]) == (100.0, 40.0, 50.0)


def test_a_history_detection_sends_the_trigger_photometry_null():
    """Measured on the trigger alone and stored nowhere (decision-trigger-forced-photometry)."""
    wire = assemble.build_dia_source(_source(2, aid=900, xapflux=40.0, xapfluxerr=4.0))
    names = ("apFlux", "apFluxErr", "apFlags", "scienceFlux", "scienceFluxErr", "sciencePsfFitFlags",
             "scienceApFlux", "scienceApFluxErr", "scienceApFlags", "refFlux", "refFluxErr",
             "refPsfFitFlags", "refApFlux", "refApFluxErr", "refApFlags")
    assert {wire[name] for name in names} == {None}               # SExtractor's aperture is not sent


def _reliability(record):
    return record["reliability"], record["reliabilityThreshold"], record["reliabilityVersion"]


def test_a_scored_trigger_carries_its_score_and_the_runs_threshold_and_model():
    earlier = _source(2, mjdobs=61200.0, aid=900, rb=0.2, rblabel=0)
    alert = _alert(source=_source(1, rb=0.9, rblabel=1), prv=[earlier],
                   reliability=(0.5134, "model-a"))
    assert _reliability(alert["diaSource"]) == (pytest.approx(0.9), pytest.approx(0.5134), "model-a")
    # a prior detection keeps its own score, without the run's threshold and model
    assert _reliability(alert["prvDiaSources"][0]) == (pytest.approx(0.2), None, None)


def test_an_unscored_trigger_carries_none_of_the_three():
    alert = _alert(source=_source(1, rb=None, rblabel=-1), reliability=(0.5134, "model-a"))
    assert _reliability(alert["diaSource"]) == (None, None, None)
    assert alert["diaSource"]["reliabilityScores"] is None


STAND_IN = ReliabilityScore("stand-in", "v1", 0.25)


def _wire(alert):
    """The alert as a reader of the newest schema gets it from a Kafka message."""
    registry = rapid_alert_packet.SchemaRegistry.from_filesystem()
    value = rapid_alert_packet.serialize_alert(alert, registry.get_by_version("00.13"))
    return rapid_alert_packet.deserialize_alert(value, registry)


def test_a_scored_trigger_lists_the_official_score_first_then_the_other_scorers():
    earlier = _source(2, mjdobs=61200.0, aid=900, rb=0.2, rblabel=0)
    read = _wire(_alert(source=_source(1, rb=0.9, rblabel=1), prv=[earlier],
                        reliability=(0.5134, "model-a"), scores=[STAND_IN]))
    source = read["diaSource"]
    official, other = source["reliabilityScores"]
    assert official == {"scorer": "RuBR-AT", "version": source["reliabilityVersion"],
                        "score": source["reliability"], "threshold": source["reliabilityThreshold"]}
    assert other == {"scorer": "stand-in", "version": "v1", "score": 0.25, "threshold": None}
    assert read["prvDiaSources"][0]["reliabilityScores"] is None
    assert read["injectionVersion"] is None


def test_a_trigger_only_the_stand_in_scored_lists_it_alone():
    source = _wire(_alert(reliability=(0.5134, "model-a"), scores=[STAND_IN]))["diaSource"]
    assert source["reliability"] is None
    assert [s["scorer"] for s in source["reliabilityScores"]] == ["stand-in"]


def test_a_trigger_of_a_run_that_names_no_scorer_lists_the_official_score_alone():
    source = _wire(_alert(source=_source(1, rb=0.9, rblabel=1), reliability=(0.5134, "model-a")))["diaSource"]
    assert [s["scorer"] for s in source["reliabilityScores"]] == ["RuBR-AT"]


def test_an_injected_images_alert_carries_the_catalogues_version_and_none_is_assumed():
    assert _wire(_alert(injection_version="inj-1"))["injectionVersion"] == "inj-1"
    source, obj = _source(1, aid=900), ObjectRecord.from_row(_object_row(900, 1), strict=True)
    with pytest.raises(TypeError, match="injection_version"):
        assemble.assemble_alert(source, obj, [], ss_matches=None, ref_matches=None,  # type: ignore[call-arg]
                                ned_matches=None, cutouts=Cutouts(), pipeline_version=PIPELINE_VERSION)


def test_a_reader_that_holds_only_00_12_refuses_a_00_13_alert_by_name():
    packaged, older = rapid_alert_packet.SchemaRegistry.from_filesystem(), rapid_alert_packet.SchemaRegistry()
    older.register_schema(packaged.get_by_version("00.12"))
    value = rapid_alert_packet.serialize_alert(_alert(), packaged.get_by_version("00.13"))
    with pytest.raises(LookupError, match=r"version 00\.13.*upgrade rapid_alert_packet"):
        rapid_alert_packet.deserialize_alert(value, older)


def _container(sids, cutout_bytes, marker=b"0123456789abcdef"):
    buf = io.BytesIO()
    container = assemble.AlertContainer(buf, assemble.load_schema(), sync_marker=marker)
    assert [container.write(_alert(sid, cutout=b"x" * cutout_bytes)) for sid in sids] == \
        list(range(len(sids)))
    container.flush()
    return buf.getvalue()


def test_the_same_records_and_marker_give_the_same_bytes():
    assert _container([1, 2], 10) == _container([1, 2], 10)
    assert _container([1, 2], 10) != _container([1, 2], 10, marker=b"fedcba9876543210")
    assert assemble.sync_marker_for("A") == assemble.sync_marker_for("A") != \
        assemble.sync_marker_for("B")
    assert len(assemble.sync_marker_for("A")) == 16


def test_an_empty_container_is_a_readable_header():
    buf = io.BytesIO()
    assemble.AlertContainer(buf, assemble.load_schema())
    assert list(fastavro.reader(io.BytesIO(buf.getvalue()))) == []


def test_match_ss_predictions_without_motion_is_the_circle_and_flags_the_source():
    source = _source(1)
    predictions = {"2026 AB": (269.45, -28.77 + 0.1 / 3600, 18.0),     # (ra, dec, vmag)
                   "far": (270.0, -28.0, None)}
    matches = crossmatch.match_ss_predictions(source.ra, source.dec, predictions)
    assert [m.designation for m in matches] == ["2026 AB"]
    assert matches[0].norm_sep == pytest.approx(0.1) and matches[0].sigma_along is None   # the 1" circle
    assert crossmatch.ss_candidate(matches) is True             # of either sign
    assert crossmatch.ss_candidate([]) is False
    assert crossmatch.ss_candidate(None) is None                # the match did not run


def _north(arcsec):  # a prediction `arcsec` North of _source(1)
    return 269.45, -28.77 + arcsec / 3600


def _east(arcsec):
    return 269.45 + arcsec / 3600 / np.cos(np.radians(-28.77)), -28.77


def test_the_ss_match_ellipse_widens_along_the_motion_by_the_orbit_uncertainty():
    def one(pos, motion_pa, sigma, **kw):
        found = crossmatch.match_ss_predictions(269.45, -28.77, {"x": (*pos, None, motion_pa, sigma)}, **kw)
        return found[0]
    # 1.5" ahead along a northward motion: hypot(1, 3 * 0.5) = 1.80" half-length, inside
    m = one(_north(1.5), 0.0, 0.5)
    assert m.norm_sep == pytest.approx(1.5 / np.hypot(1.0, 1.5), rel=1e-4) and m.sigma_along == 0.5
    assert crossmatch.ss_candidate([m]) is True
    assert one(_north(1.5), 0.0, None).norm_sep == pytest.approx(1.5, rel=1e-4)    # no sigma: the circle
    assert one(_east(1.5), 0.0, 0.5).norm_sep == pytest.approx(1.5, rel=1e-4)      # across: 1" stays
    assert one(_north(1.5), None, 0.5).norm_sep == pytest.approx(1.5, rel=1e-4)    # no motion: the circle
    # capped at 4": 4.5" ahead is outside however poor the orbit
    assert one(_north(4.5), 0.0, 100.0).norm_sep == pytest.approx(4.5 / 4.0, rel=1e-4)
    assert one(_north(4.5), 0.0, 100.0, along_cap_arcsec=5.0).norm_sep < 1.0
    # a cap below the floor cannot narrow the circle
    assert one(_north(0.8), 0.0, 100.0, along_cap_arcsec=0.1).norm_sep == pytest.approx(0.8, rel=1e-4)
    # a 0.5" floor, which a run body without the ellipse's keys has
    assert one(_north(0.4), 0.0, None, floor_arcsec=0.5).norm_sep == pytest.approx(0.8, rel=1e-4)
    assert one(_east(1.5), 0.0, 0.5, floor_arcsec=0.5).norm_sep == pytest.approx(3.0, rel=1e-4)


def test_ss_matches_are_ordered_by_norm_sep_within_twelve_arcsec():
    predictions = {"near, well known": (*_east(0.8), None, 0.0, 0.01),     # across: norm_sep 0.8
                   "farther, poor orbit": (*_north(2.0), None, 0.0, 1.0),  # along, 3.16" half-length: 0.63
                   "beyond the radius": (*_north(12.5), None, 0.0, 1.0)}
    matches = crossmatch.match_ss_predictions(269.45, -28.77, predictions)
    assert [m.designation for m in matches] == ["farther, poor orbit", "near, well known"]
    assert [m.sep for m in matches] == pytest.approx([2.0, 0.8], rel=1e-4)
    assert crossmatch.match_ss_predictions(269.45, -28.77, predictions, n_max=1)[0].designation == \
        "farther, poor orbit"


@pytest.mark.parametrize("case", ["unreadable", "empty", "missing a column"])
def test_a_reference_catalog_that_cannot_serve_the_match_raises(tmp_path, case):
    from tests.unit.test_packet import write_refcat
    path = tmp_path / "refcat.txt"
    if case == "unreadable":
        path.write_bytes(b"\x00\x01 not a catalog")
    elif case == "empty":
        write_refcat(path, rows=0)
    else:
        write_refcat(path, columns=[c for c in crossmatch.REFCAT_COLUMNS if c != "CLASS_STAR"])
    with pytest.raises(ValueError, match="refcat.txt"):
        crossmatch.load_refcat(str(path))


def test_a_complete_reference_catalog_loads(tmp_path):
    from tests.unit.test_packet import write_refcat
    write_refcat(tmp_path / "refcat.txt", rows=2)
    assert len(crossmatch.load_refcat(str(tmp_path / "refcat.txt")).columns["NUMBER"]) == 2


@pytest.mark.parametrize("masked", ["non-finite", "mask"])
def test_an_image_with_no_good_pixel_has_no_error_array(masked):
    """No background level exists without a good pixel: it raises rather than return all NaN."""
    from rapidpipe.science.alerts import forced

    data = np.full((16, 16), np.nan) if masked == "non-finite" else np.ones((16, 16))
    mask = None if masked == "non-finite" else np.ones((16, 16), dtype=bool)
    with pytest.raises(ValueError, match="no good pixel"):
        forced.error_array(data, "diff", mask=mask, box_size=8)


@pytest.mark.parametrize("product, gain", [("diff", None), ("science", None), ("science", 2.0)])
def test_the_error_about_positions_is_the_whole_images_error_bit_for_bit(product, gain):
    """Computed only about the positions, the error there is the whole image's, byte for byte."""
    from rapidpipe.science.alerts import forced

    rng = np.random.default_rng(3)
    yy, xx = np.mgrid[0:100, 0:90]                       # not a multiple of the box: padded, cropped
    data = 5.0 + 0.02 * xx + 0.01 * yy + rng.normal(0.0, 1.0 + xx / 90.0, (100, 90))
    data[40, 40] = np.nan
    mask = np.zeros(data.shape, dtype=bool)
    mask[60:63, 10:12] = True
    x, y = np.array([3.0, 41.2, 88.6, 30.0]), np.array([2.0, 40.7, 99.4, 61.5])   # 1-based, edges too
    whole = forced.error_array(data, product, gain=gain, mask=mask, box_size=8)
    near = forced.error_array(data, product, gain=gain, mask=mask, box_size=8, at=(x, y))
    for y0, y1, x0, x1 in forced._windows(data.shape, x, y, forced.STAMP_MARGIN_PX):
        assert near[y0:y1, x0:x1].tobytes() == whole[y0:y1, x0:x1].tobytes()
    assert np.isnan(near[20, 70]) and np.isfinite(whole[20, 70])   # outside every window: not computed


@pytest.mark.parametrize("kind", ["meshes", "global level"])
def test_the_error_from_a_written_meshes_file_is_the_whole_images_error_bit_for_bit(tmp_path, kind):
    """The science image's error computed from its meshes file (made once by the difference stage)
    is the error computed from the whole image, byte for byte, and so is a Background2D failure's
    global level."""
    from rapidpipe.science.alerts import forced

    rng = np.random.default_rng(5)
    data = 7.0 + rng.normal(0.0, 1.5, (100, 90))
    data[40, 40] = np.nan
    box = 8
    x, y = np.array([3.0, 41.2, 88.6]), np.array([2.0, 40.7, 99.4])
    mask = ~np.isfinite(data)
    if kind == "global level":                            # every box mostly masked: Background2D fails
        mask |= np.ones(data.shape, dtype=bool)
        mask[::4, ::4] = False
    meshes = forced.error_meshes(data, mask=mask, box_size=box)
    assert ("level" in meshes) == (kind == "global level")
    forced.write_error_meshes(tmp_path / "e.fits", meshes)
    read = forced.read_error_meshes(str(tmp_path / "e.fits"))
    got = forced.error_at(data, "science", read, gain=2.0, mask=mask, at=(x, y))
    want = forced.error_array(data, "science", gain=2.0, mask=mask, box_size=box, at=(x, y))
    assert got.tobytes() == want.tobytes()


def _flat(n=40, value=1.0):
    data = np.full((n, n), value)
    return data, np.ones((n, n)), np.zeros((n, n), dtype=bool)


def test_an_aperture_on_a_flat_image_sums_its_exact_area():
    from rapidpipe.science.alerts import forced

    data, error, mask = _flat()
    from photutils.aperture import CircularAperture

    flux, fluxerr, flags = forced.apphot(data, error, mask, [20.5], [20.5], diameter=6.0)
    assert flux[0] == pytest.approx(math.pi * 9.0, rel=1e-6)
    # photutils 3.1's aperture_sum_err weights each unit error by its overlap squared, below
    # sqrt(area); 3.0's weighted by the overlap and gave sqrt(area), and fails here
    overlap = CircularAperture((19.5, 19.5), r=3.0).to_mask(method="exact").data
    assert fluxerr[0] == pytest.approx(math.sqrt(np.sum(overlap ** 2)), rel=1e-6)
    assert fluxerr[0] < math.sqrt(math.pi * 9.0)
    assert flags[0] == 0


def test_an_aperture_beyond_the_image_is_flagged_and_sums_what_is_on_it():
    from rapidpipe.science.alerts import forced

    data, error, mask = _flat()
    flux, _, flags = forced.apphot(data, error, mask, [1.0, 3.6], [20.5, 20.5], diameter=6.0)
    assert flags[0] == forced.FLAG_AP_EDGE and flux[0] < math.pi * 9.0     # its center on the first pixel
    assert flags[1] == 0                                                   # 0.1 px inside the edge


def test_a_masked_pixel_inside_an_aperture_is_flagged_and_left_out():
    from rapidpipe.science.alerts import forced

    data, error, mask = _flat()
    data[19, 19] = np.nan                                  # the 1-based (20, 20) pixel, wholly inside
    mask[19, 19] = True
    flux, fluxerr, flags = forced.apphot(data, error, mask, [20.0], [20.0], diameter=6.0)
    assert flags[0] == forced.FLAG_AP_MASKED
    assert flux[0] == pytest.approx(math.pi * 9.0 - 1.0, rel=1e-6)
    assert np.isfinite(fluxerr[0])


def _star(masked, n=41, flux=5000.0):
    """A Gaussian star of ``flux`` at the image's centre under unit noise, ``masked`` (a boolean 7 x 7 on
    the fit box) set NaN: the image, its error and mask, the PSF and the 1-based position."""
    from photutils.psf import ImagePSF

    yy, xx = np.mgrid[:n, :n]
    shape = np.exp(-((xx - 20) ** 2 + (yy - 20) ** 2) / (2 * 1.2 ** 2)) / (2 * np.pi * 1.2 ** 2)
    data = flux * shape + np.random.default_rng(2).normal(0.0, 1.0, (n, n))
    data[17:24, 17:24][masked] = np.nan
    psf = ImagePSF(shape[8:33, 8:33], flux=1.0, x_0=0.0, y_0=0.0)
    psf.x_0.fixed = psf.y_0.fixed = True
    return data, np.ones((n, n)), ~np.isfinite(data), psf, np.array([21.0]), np.array([21.0])


def test_a_forced_fit_with_too_little_unmasked_light_is_null_and_flagged():
    from rapidpipe.science.alerts import forced

    core = np.zeros((7, 7), dtype=bool)
    core[1:6, 1:6] = True                                  # the wings are left
    (flux,), (fluxerr,), (flags,) = forced.psfphot(*_star(core), min_light=0.25)
    assert np.isnan(flux) and np.isnan(fluxerr)
    assert flags & forced.FLAG_LOW_LIGHT and flags & forced.FLAG_NONFINITE


def test_the_least_light_counts_light_and_not_pixels():
    """More pixels masked than in the core above, all in the wings: the fit keeps the star's flux."""
    from rapidpipe.science.alerts import forced

    wings = np.ones((7, 7), dtype=bool)
    wings[2:5, 2:5] = False                                # 40 of the 49 pixels, the core is left
    (flux,), (fluxerr,), (flags,) = forced.psfphot(*_star(wings), min_light=0.25)
    assert abs(flux - 5000.0) < 5 * fluxerr
    assert not flags & (forced.FLAG_LOW_LIGHT | forced.FLAG_NONFINITE)


def test_unmasked_light_is_a_fraction_from_none_to_all_and_light_off_the_image_is_missing():
    from rapidpipe.science.alerts import forced

    *_, psf, x, y = _star(np.zeros((7, 7), dtype=bool))
    clear = np.zeros((41, 41), dtype=bool)
    assert forced.unmasked_light(clear, psf, x, y) == pytest.approx(1.0)
    assert forced.unmasked_light(~clear, psf, x, y) == 0.0
    half = clear.copy()
    half[:, 20:] = True                                    # the star's column and all to its right
    (left,) = forced.unmasked_light(half, psf, x, y)
    (off,) = forced.unmasked_light(clear, psf, np.array([0.0]), y)    # its column and all to the left are off
    assert 0.0 < left < 0.5 and off == pytest.approx(left)


def test_an_aperture_on_the_negated_image_is_exactly_the_negative():
    """Why the packet measures a negative source's apFlux on the positive (sci - ref) image."""
    from rapidpipe.science.alerts import forced

    rng = np.random.default_rng(7)
    data = rng.normal(0.0, 1.0, (40, 40))
    error, mask = np.ones((40, 40)), np.zeros((40, 40), dtype=bool)
    positive = forced.apphot(data, error, mask, [17.3], [22.8], diameter=6.0)
    negative = forced.apphot(-data, error, mask, [17.3], [22.8], diameter=6.0)
    assert negative[0][0] == pytest.approx(-positive[0][0], rel=1e-12)
    assert (negative[1][0], negative[2][0]) == (positive[1][0], positive[2][0])


def _gaussian_stamp(n, sigma):
    c = (n - 1) / 2.0
    yy, xx = np.mgrid[0:n, 0:n]
    return np.exp(-((xx - c) ** 2 + (yy - c) ** 2) / (2.0 * sigma ** 2))


@pytest.mark.parametrize("oversampling", [1, 4])
def test_the_aperture_correction_of_a_gaussian_psf_is_its_encircled_fraction(oversampling):
    """1 / (1 - exp(-r^2 / 2 s^2)), in detector pixels at any sampling. Each sample is read as its
    pixel's light, so a point-sampled Gaussian acts as one convolved with a sample-wide box:
    s^2 = sigma^2 + 1 / (12 oversampling^2) [detector pixel^2], as a pixel-integrated ePSF is."""
    from rapidpipe.science.alerts import forced

    sigma, diameter = 1.5, 4.0
    stamp = _gaussian_stamp(41 * oversampling, sigma * oversampling)
    s2 = sigma ** 2 + 1.0 / (12.0 * oversampling ** 2)
    expected = 1.0 / (1.0 - math.exp(-(diameter / 2.0) ** 2 / (2.0 * s2)))
    assert forced.aperture_correction(stamp, oversampling, diameter) == pytest.approx(expected, rel=0.01)


def test_an_aperture_holding_the_whole_stamp_needs_no_correction():
    from rapidpipe.science.alerts import forced

    assert forced.aperture_correction(_gaussian_stamp(15, 1.0), 1, diameter=40.0) == pytest.approx(1.0)


@pytest.mark.parametrize("cards, expected", [
    ({"GAIN": 5.0, "GAINEFF": 600.0}, 600.0),     # GAINEFF [e- per DN/s], never GAIN
    ({"GAIN": 5.0}, None),
    ({}, None),
])
def test_the_science_images_poisson_gain_is_its_gaineff_never_its_gain(tmp_path, monkeypatch, cards,
                                                                       expected):
    from rapidpipe.science.alerts import forced

    n = 41
    header = fits.Header({"CTYPE1": "RA---TAN", "CTYPE2": "DEC--TAN", "CRVAL1": 150.0, "CRVAL2": 2.0,
                          "CRPIX1": 21.0, "CRPIX2": 21.0, "CD1_1": -3e-5, "CD1_2": 0.0, "CD2_1": 0.0,
                          "CD2_2": 3e-5, **cards})
    yy, xx = np.mgrid[:n, :n]
    star = np.exp(-((xx - 20) ** 2 + (yy - 20) ** 2) / 4.0)
    fits.PrimaryHDU((100.0 * star).astype(np.float32), header).writeto(tmp_path / "science.fits")
    fits.PrimaryHDU((star[15:26, 15:26] / star[15:26, 15:26].sum()).astype(np.float32)).writeto(
        tmp_path / "psf.fits")
    gains = []

    def error_at(data, product, meshes, gain=None, **kwargs):
        gains.append(gain)
        return np.ones(data.shape)

    monkeypatch.setattr(forced, "error_at", error_at)
    rows = forced.forced_photometry(str(tmp_path / "science.fits"), str(tmp_path / "psf.fits"),
                                    [forced.Position(1, 150.0, 2.0)], rid=3, product="science")
    assert len(rows) == 1 and gains == [expected]
