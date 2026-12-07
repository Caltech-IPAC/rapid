"""Tests for rapidpipe.science.alerts.kona: the solar-system predictions, with a fake kete.

The real kete fetches orbits and kernels from the network and integrates
n-body; ``tests/support/fakekete.py`` stands in, so what these check is the
port's own work: the ephemeris read from an L2 header, the observer's
state, the day chosen, the day's files, and the predictions in a cone.
"""

from __future__ import annotations

import gzip
import json
import math
import os

import logging

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from astropy.io import fits

from rapidpipe.science.alerts import kona
from rapidpipe.stages import import_products
from tests.support import fakekete
from tests.support.catalogs import write_ss_store

#: An L2 primary header's ephemeris cards, as the intake writes the ASDF meta tree.
EPHEMERIS = {"meta exposure mid_time": "2027-10-07T12:00:27.360",
             "meta ephemeris time": 61685.5, "meta ephemeris ephemeris_reference_frame": "?",
             "meta ephemeris spatial_x": 1.0e8, "meta ephemeris spatial_y": -1.0e8,
             "meta ephemeris spatial_z": 5.0e7, "meta ephemeris velocity_x": 10.0,
             "meta ephemeris velocity_y": 20.0, "meta ephemeris velocity_z": -5.0}


@pytest.fixture(autouse=True)
def fake_kete(monkeypatch):
    monkeypatch.setattr(kona, "_kete", lambda: fakekete)


def l2_header(cards=EPHEMERIS) -> fits.Header:
    header = fits.Header()
    header["SIMPLE"] = True
    header["BITPIX"] = 8
    header["NAXIS"] = 0
    for key, value in cards.items():
        header[key] = value
    return header


def test_the_ephemeris_is_read_from_the_hierarch_cards_and_a_missing_one_is_named():
    eph = kona.ephemeris_from_header(l2_header())
    assert eph.mid_time == "2027-10-07T12:00:27.360" and eph.time == 61685.5 and eph.frame == "?"
    assert eph.position == (1.0e8, -1.0e8, 5.0e7) and eph.velocity == (10.0, 20.0, -5.0)
    short = {k: v for k, v in EPHEMERIS.items() if k != "meta ephemeris velocity_z"}
    with pytest.raises(ValueError, match="meta ephemeris velocity_z"):
        kona.ephemeris_from_header(l2_header(short))


def test_a_flight_header_without_mid_time_takes_the_mean_of_start_and_end():
    """Flight L2 files carry start_time and end_time and no mid_time; a header with neither names mid_time."""
    cards = {k: v for k, v in EPHEMERIS.items() if k != "meta exposure mid_time"}
    flight = dict(cards, **{"meta exposure start_time": "2026-10-24T10:56:43.838",
                            "meta exposure end_time": "2026-10-24T10:57:47.086"})
    assert kona.ephemeris_from_header(l2_header(flight)).mid_time == "2026-10-24T10:57:15.462"
    with pytest.raises(ValueError, match="meta exposure mid_time"):
        kona.ephemeris_from_header(l2_header(cards))


def test_the_primary_header_is_read_from_a_plain_or_gzipped_file_without_the_data(tmp_path):
    """Only the header's blocks are read: a gzipped L2 streams up to its END card."""
    hdus = fits.HDUList([fits.PrimaryHDU(header=l2_header()),
                         fits.ImageHDU(data=[[1.0] * 100] * 100, name="SCI")])
    plain = tmp_path / "l2.fits"
    hdus.writeto(plain)
    (tmp_path / "l2.fits.gz").write_bytes(gzip.compress(plain.read_bytes()))
    for name in ("l2.fits", "l2.fits.gz"):
        header = kona.l2_primary_header((tmp_path / name).as_uri())
        assert header["meta ephemeris spatial_x"] == 1.0e8 and "SCI" not in repr(header)
    with pytest.raises(ValueError, match="neither"):
        kona.l2_primary_header("http://nowhere/l2.fits")


def test_the_observer_is_the_barycentric_state_in_au_slid_to_the_mid_time_and_recentred():
    """dev 0e7113b7: km to AU, km/s to AU/day, the position moved along the velocity from the
    ephemeris time to the mid-time, built on the barycentre and re-centred on the Sun."""
    eph = kona.ephemeris_from_header(l2_header())
    observer, image_time = kona.observer_state(eph)
    au = fakekete.AU_KM
    eph_jd = 2400000.5 + 61685.5
    dt = image_time.jd - eph_jd
    assert 0.0 < dt < 1.0 / 24.0                                    # 27 s after the ephemeris epoch
    vel = [v / au * 86400.0 for v in (10.0, 20.0, -5.0)]
    assert observer.vel.xyz == pytest.approx(vel)
    assert observer.pos.xyz == pytest.approx([p / au + v * dt for p, v in zip((1.0e8, -1.0e8, 5.0e7), vel)])
    assert observer.center_id == 10 and observer.pos.frame == fakekete.Frames.Equatorial
    ecliptic = kona.Ephemeris("2027-10-07T12:00:27.360Z", 61685.5, "Ecliptic", (1.0, 0.0, 0.0), (0.0, 0.0, 0.0))
    assert kona.observer_state(ecliptic)[0].pos.frame == fakekete.Frames.Ecliptic


def test_days_and_epochs():
    assert kona.day_of(61685.5) == "20271007" and kona.day_of(61685.0) == "20271007"
    assert kona.noon_jd("20271007") == pytest.approx(2400000.5 + 61685.5)
    days = ["20271001", "20271005", "20271007"]
    assert kona.day_to_read(days, 61685.9) == "20271007"            # the day itself
    assert kona.day_to_read(days, 61684.2) == "20271005"            # a gap: the newest before
    assert kona.day_to_read(days, 61700.0) == "20271007"            # after every day: the newest
    assert kona.day_to_read(days, 61670.0) == "20271001"            # before every day: the oldest


def test_predict_gives_the_objects_in_the_cone_with_their_hg_magnitude():
    day_states = [fakekete.State(d, None, fakekete.Vector((1, 0, 0), ra=ra, dec=dec), fakekete.Vector((0, 0, 0)))
                  for d, ra, dec in (("2024 AB", 10.0, 5.0), ("433", 10.1, 5.05), ("far", 40.0, 5.0))]
    hg = {"2024 AB": (18.0, math.nan), "433": (math.nan, 0.2)}
    eph = kona.ephemeris_from_header(l2_header())
    found = kona.predict(day_states, hg, eph, 10.0, 5.0, radius_deg=0.15)
    assert found == {"2024 AB": (10.0, 5.0, 23.0), "433": (10.1, 5.05, None)}   # no H: no magnitude


def test_the_reader_lists_the_days_picks_one_by_date_and_loads_its_files(tmp_path):
    root = tmp_path / "ss"
    write_ss_store(root, "20271005", [("433", 10.0, 5.0, 11.0)])
    write_ss_store(root, "20271007", [("433", 10.2, 5.0, 11.0), ("2024 AB", 12.0, 5.0, 18.0)], epoch_jd=2461685.5)
    (root / "notaday").mkdir()
    (root / "notaday" / kona.SS_INFO).write_text("{}")
    reader = kona.SsReader(root.as_uri())
    assert reader.days == ["20271005", "20271007"] and reader.release == "rolling"
    assert reader.day_for(61685.9) == "20271007" and reader.day_for(61684.0) == "20271005"
    assert reader.day_for(61649.0) == "20271005"                    # 20270901, before every day: the oldest
    states, hg, record = reader.load("20271007")
    assert [s.desig for s in states] == ["433", "2024 AB"] and hg["2024 AB"][0] == 18.0
    assert math.isnan(hg["433"][1]) and record["epoch_jd"] == 2461685.5 and reader.n_reads == 1
    assert kona.read_days(str(root)) == ["20271005", "20271007"]
    with pytest.raises(ValueError, match="no day"):
        kona.SsReader((tmp_path / "empty").as_uri())


def test_ingest_day_writes_the_states_the_hg_table_and_the_record(tmp_path, monkeypatch):
    class Orbits:
        desig = ["433", "2024 AB", "-146 P1"]
        H = [11.0, float("nan"), float("nan")]
        G = [0.15, float("nan"), float("nan")]
        ra = [10.0, 12.0, 14.0]
        dec = [5.0, 5.0, 5.0]
        jd = [fakekete.EPOCH_JD, fakekete.EPOCH_JD, 1667909.5]   # an ancient comet: outside the kernels
    monkeypatch.setattr(fakekete.horizons, "fetch_known_orbit_data", staticmethod(lambda: Orbits()))
    with pytest.raises(ValueError, match="yyyymmdd"):
        kona.ingest_day(str(tmp_path / "ss"), "2027-10-07")
    record = kona.ingest_day(str(tmp_path / "ss"), "20271007", cache_dir=str(tmp_path / "kete"))
    assert record["n_objects"] == 2 and record["epoch_jd"] == kona.noon_jd("20271007") and record["complete"]
    assert record["n_dropped_epoch"] == 1
    assert record["format"] == kona.DAY_FORMAT and record["kete"] is None   # None: the fake, not kete
    assert json.loads((tmp_path / "ss" / "20271007" / kona.SS_INFO).read_text()) == record
    day_file = pq.read_table(tmp_path / "ss" / "20271007" / kona.STATES_NAME)
    assert tuple(day_file.column_names) == kona.DAY_COLUMNS                  # RAPID's file, not kete's
    assert set(day_file.column("frame").to_pylist()) == {"Equatorial"}
    assert (tmp_path / "kete").is_dir()
    reader = kona.SsReader(str(tmp_path / "ss"))
    states, hg, _ = reader.load("20271007")
    assert [s.desig for s in states] == ["433", "2024 AB"] and hg["433"] == (11.0, 0.15)
    # a day already written is left as it is (the bucket seals a release create-once)
    Orbits.desig = ["433"]
    assert kona.ingest_day(str(tmp_path / "ss"), "20271007") == record
    assert [s.desig for s in reader.load("20271007")[0]] == ["433", "2024 AB"]


def test_the_orbit_table_converts_on_either_kete_line():
    """kete 2.0.0 moved mpc.table_to_states to conversion.table_to_states; the port takes whichever
    the installed kete has (IPAC's 1.x line in the image, rapid_docs decision-kete-1x)."""
    class Orbits:
        desig, ra, dec = ["433"], [10.0], [5.0]

    class OldKete:
        mpc = fakekete.mpc
    assert [s.desig for s in kona._table_to_states(fakekete, Orbits())] == ["433"]
    assert [s.desig for s in kona._table_to_states(OldKete, Orbits())] == ["433"]


def test_ingest_day_sets_the_cache_directory_before_importing_kete(tmp_path, monkeypatch):
    """kete reads its kernels and caches the orbit table under KETE_CACHE_DIR: the ingest sets it first."""
    seen = {}

    def importer():
        seen["cache"] = os.environ.get("KETE_CACHE_DIR")
        return fakekete
    monkeypatch.setattr(kona, "_kete", importer)
    monkeypatch.setattr(fakekete.horizons, "fetch_known_orbit_data",
                        staticmethod(lambda: type("O", (), {"desig": [], "H": [], "G": [], "ra": [], "dec": []})()))
    kona.ingest_day(str(tmp_path / "ss"), "20271007", cache_dir=str(tmp_path / "kete"))
    assert seen["cache"] == str(tmp_path / "kete")


def test_a_days_files_are_conditional_creates_as_the_sealed_bucket_requires(tmp_path, monkeypatch):
    """The catalogs bucket denies an unconditional put once sealed: every file of a day goes up
    with If-None-Match: *, and a local store refuses to overwrite one."""
    from rapidpipe.science.catalogs.store import Store

    class Client:
        puts: list[dict] = []

        def put_object(self, **kwargs):
            self.puts.append(kwargs)
    monkeypatch.setattr(Store, "_bucket_region", lambda self: "us-east-1")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    store = Store("s3://bucket/ss")
    store._client = Client()
    store.put_bytes("20271007/ss.json", b"{}", create_once=True)
    store.put_bytes("plain", b"x")
    assert [p.get("IfNoneMatch") for p in Client.puts] == ["*", None]
    assert Client.puts[0]["Key"] == "ss/20271007/ss.json"
    local = Store(str(tmp_path))
    local.put_bytes("a", b"1", create_once=True)
    with pytest.raises(FileExistsError):
        local.put_bytes("a", b"2", create_once=True)
    # the ingest writes its three files that way
    calls = []
    monkeypatch.setattr(Store, "put_bytes", lambda self, rel, data, create_once=False: calls.append((rel, create_once)))
    monkeypatch.setattr(fakekete.horizons, "fetch_known_orbit_data",
                        staticmethod(lambda: type("O", (), {"desig": [], "H": [], "G": [], "ra": [], "dec": []})()))
    kona.ingest_day(str(tmp_path / "ss"), "20271008")
    assert calls == [(f"20271008/{kona.STATES_NAME}", True), (f"20271008/{kona.HG_NAME}", True),
                     (f"20271008/{kona.SS_INFO}", True)]


def test_the_import_stage_registers_an_ss_root_by_its_days_and_refuses_an_empty_one(tmp_path):
    root = tmp_path / "ss"
    write_ss_store(root, "20271005", [("433", 10.0, 5.0, 11.0)])
    write_ss_store(root, "20271007", [("433", 10.2, 5.0, 11.0)])
    location, record = import_products._mirror("ss", str(root))
    assert location == root.as_uri() + "/"
    assert record == {"release": "rolling", "days": 2, "oldest": "20271005", "newest": "20271007",
                      "complete": True}
    (tmp_path / "empty").mkdir()
    with pytest.raises(ValueError, match="not an ss root"):
        import_products._mirror("ss", str(tmp_path / "empty"))


def test_a_day_kete_3_wrote_is_read_as_it_stands(tmp_path):
    """The days in S3 before decision-kete-1x are kete 3.3.0's parquet (no frame, center int32);
    the reader converts them to the installed kete's states, so none is rewritten."""
    root = tmp_path / "ss"
    write_ss_store(root, "20271005", [("433", 10.0, 5.0, 11.0), ("2024 AB", 12.0, -3.0, 18.0)], layout="kete3")
    write_ss_store(root, "20271007", [("433", 10.2, 5.0, 11.0)])
    reader = kona.SsReader(root.as_uri())
    old, _, _ = reader.load("20271005")
    new, _, _ = reader.load("20271007")
    assert [s.desig for s in old] == ["433", "2024 AB"] and [s.desig for s in new] == ["433"]
    assert (old[1].pos.ra, old[1].pos.dec) == (pytest.approx(12.0), pytest.approx(-3.0))
    assert old[0].center_id == 10 and old[0].pos.frame == fakekete.Frames.Equatorial


def test_ecliptic_states_are_rotated_to_equatorial_by_ketes_obliquity():
    """kete 1.x may write ecliptic states (frame 2); the day file holds equatorial only. The
    ecliptic pole is at RA 270, Dec 90 - obliquity in equatorial coordinates."""
    eps = kona.OBLIQUITY_J2000
    table = pa.table({"desig": ["pole", "node"], "jd": [2461000.5] * 2,
                      "x": [0.0, 1.0], "y": [0.0, 0.0], "z": [1.0, 0.0],
                      "vx": [0.0, 0.0], "vy": [0.0, 0.01], "vz": [0.0, 0.0],
                      "frame": pa.array([2, 1], pa.int32()), "center": pa.array([10, 10], pa.int64())})
    day = kona.normalize_day_table(table)
    assert tuple(day.column_names) == kona.DAY_COLUMNS and day.column("frame").to_pylist() == ["Equatorial"] * 2
    pole = [day.column(c)[0].as_py() for c in ("x", "y", "z")]
    assert pole == pytest.approx([0.0, -math.sin(eps), math.cos(eps)])
    assert math.degrees(math.asin(pole[2])) == pytest.approx(90.0 - 23.4392911, abs=1e-6)
    assert [day.column(c)[1].as_py() for c in ("x", "vy", "vz")] == pytest.approx([1.0, 0.01, 0.0])  # equatorial: as it was
    galactic = table.set_column(table.schema.get_field_index("frame"), "frame", pa.array([4, 1], pa.int32()))
    with pytest.raises(ValueError, match="kete frames \\[4\\]"):
        kona.normalize_day_table(galactic)
    with pytest.raises(ValueError, match="without jd"):
        kona.normalize_day_table(table.drop_columns(["jd"]))


def test_the_day_is_cast_to_the_installed_ketes_own_columns_and_types(tmp_path):
    """The schema is learned from the installed kete, so the fake's 1.x reader (frame int32,
    center int64, frame required) takes the day file it would refuse as it stands."""
    write_ss_store(tmp_path / "ss", "20271007", [("433", 10.0, 5.0, 11.0)])
    day = pq.read_table(tmp_path / "ss" / "20271007" / kona.STATES_NAME)
    pq.write_table(day, tmp_path / "raw.parquet")
    with pytest.raises(OSError, match="ints"):                       # the string frame, as stored
        fakekete.SimultaneousStates.load_parquet(str(tmp_path / "raw.parquet"))
    schema = kona._kete_schema(fakekete)
    assert schema.field("frame").type == pa.int32() and schema.field("center").type == pa.int64()
    assert [s.desig for s in kona.day_table_to_states(fakekete, day)] == ["433"]


def test_predict_refuses_non_finite_positions_rather_than_an_empty_match(monkeypatch):
    """kete 1.x without its kernels propagates to NaN without raising; predict raises, so the
    packet stage records the match as not run (rapid_docs decision-kete-1x)."""
    eph = kona.ephemeris_from_header(l2_header())
    states = [fakekete.State("433", None, fakekete.Vector(fakekete.unit(10.0, 5.0)), fakekete.Vector((0, 0, 0)))]
    nan = [fakekete.State("433", None, fakekete.Vector((math.nan,) * 3), fakekete.Vector((0, 0, 0)))]
    monkeypatch.setattr(fakekete, "propagate_n_body", lambda s, jd, **kw: nan)
    with pytest.raises(ValueError, match="1 of the first 1 states to non-finite"):
        kona.predict(states, {}, eph, 10.0, 5.0)
    monkeypatch.setattr(fakekete, "propagate_n_body", lambda s, jd, **kw: list(s))
    bad_observer = kona.Ephemeris(eph.mid_time, eph.time, eph.frame, (math.nan, 0.0, 0.0), eph.velocity)
    with pytest.raises(ValueError, match="observer at a non-finite"):
        kona.predict(states, {}, bad_observer, 10.0, 5.0)
    assert list(kona.predict(states, {}, eph, 10.0, 5.0)) == ["433"]


def test_the_kernels_must_be_on_disk_under_kete_cache_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("KETE_CACHE_DIR", str(tmp_path))
    assert kona.kernels_dir() == tmp_path
    with pytest.raises(ValueError, match="no SPICE kernels at .*de440s.bsp"):
        kona.require_kernels()
    (tmp_path / "kernels" / "core").mkdir(parents=True)
    (tmp_path / "kernels" / "core" / "de440s.bsp").write_bytes(b"")
    kona.require_kernels()


def test_ketes_log_records_reach_the_pipelines_handlers_and_a_download_is_a_warning(caplog):
    """kete's set_logging() gives its logger a stream handler at import; it is removed, and the
    cache's download record is raised from INFO to WARNING."""
    kete_log = logging.getLogger("kete")
    kete_log.addHandler(logging.StreamHandler())          # what kete's import does
    kete_log.setLevel(logging.INFO)
    kona._route_kete_logging()
    kona._route_kete_logging()                            # once is enough: no second filter
    assert kete_log.handlers == [] and kete_log.propagate
    assert sum(isinstance(f, kona._DownloadIsAWarning) for f in logging.getLogger("kete.cache").filters) == 1
    with caplog.at_level(logging.INFO, logger="kete"):
        logging.getLogger("kete.cache").info("Downloading file from (%s)", "https://naif.jpl.nasa.gov/x.bsp")
        logging.getLogger("kete.cache").debug("Previously cached file (%s)", "/kete/x.bsp")
        kete_log.info("Loaded 7 kernels")
    levels = {r.getMessage().split(" ")[0]: r.levelname for r in caplog.records}
    assert levels == {"Downloading": "WARNING", "Loaded": "INFO"}
