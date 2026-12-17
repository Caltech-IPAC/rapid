"""Tests for rapidpipe.science.alerts.kona: the solar-system predictions, with a fake kete.

The real kete fetches kernels from the network at import and integrates
n-body; ``tests/support/fakekete.py`` stands in, so what these check is the
port's own work: the ephemeris read from an L2 header, the observer's
state, the day chosen, the day's files, and the predictions in a cone.

The kernel-set and ingest contracts run the real ``kona._kete`` with
``import kete`` finding a stand-in module (``standin_kete``): kete is not
imported unless every file its kernel set lists is on local disk with its
recorded SHA-256, and the error names the file; with a whole set the import
follows with ``KETE_CACHE_DIR`` at the staged copy; the ingest asks for the
orbit table exactly once, with a User-Agent naming the application and the
contact, hands kete that table, never follows a redirect or retries an
error, and refuses without a contact before any request.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import logging
import math
import os
import sys
import threading
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from astropy.io import fits

from rapidpipe.foundation.prefix import get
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


REAL_KETE = kona._kete

#: What a day's record carries from the orbit-table request, for a test that makes none.
REQUEST = {"fetched_at": "2027-10-07T00:00:00+00:00", "user_agent": "test", "table_bytes": 2,
           "table_sha256": hashlib.sha256(b"{}").hexdigest()}


@pytest.fixture(autouse=True)
def fake_kete(monkeypatch, tmp_path):
    monkeypatch.setattr(kona, "_kete", lambda: fakekete)
    (tmp_path / "kete-cache").mkdir()
    monkeypatch.setenv("KETE_CACHE_DIR", str(tmp_path / "kete-cache"))
    monkeypatch.setattr(kona, "fetch_orbit_table", lambda contact, url=None: (b"{}", dict(REQUEST)))


@pytest.fixture
def standin_kete(tmp_path, monkeypatch):
    """The real ``kona._kete`` and ``fetch_orbit_table``, with ``import kete`` finding a stand-in
    that has the fake's names and records the cache directory it was imported under."""
    package = tmp_path / "standin"
    package.mkdir()
    (package / "kete.py").write_text(
        "import os\n"
        "from tests.support.fakekete import *  # noqa: F401,F403\n"
        "CACHE_AT_IMPORT = os.environ.get('KETE_CACHE_DIR')\n"
        "KERNELS_AT_IMPORT = sorted(os.listdir(os.path.join(CACHE_AT_IMPORT, 'kernels', 'core')))\n")
    monkeypatch.undo()
    monkeypatch.syspath_prepend(str(package))
    monkeypatch.delitem(sys.modules, "kete", raising=False)
    monkeypatch.setattr(kona, "_kernels", None)
    monkeypatch.setattr(kona, "_kete_cache", None)
    monkeypatch.delenv("KETE_CACHE_DIR", raising=False)
    assert kona._kete is REAL_KETE
    yield
    sys.modules.pop("kete", None)


def kernel_set(root, files={"kernels/core/a.bsp": b"planets", "kernels/core/b.bpc": b"earth"}) -> str:
    """A kernel set under ``root`` as the store holds one: the files and their SHA256SUMS; its ``file://`` prefix."""
    for rel, data in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(data)
    (root / kona.KERNEL_SUMS).write_text(
        "".join(f"{hashlib.sha256(data).hexdigest()}  {rel}\n" for rel, data in files.items()))
    return root.as_uri()


class Jpl:
    """A stand-in for JPL's API on the loopback: each GET is recorded and answered from ``answers`` in turn."""

    def __init__(self, *answers) -> None:
        self.answers, self.requests = list(answers), []
        jpl = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                jpl.requests.append((self.path, self.headers.get("User-Agent")))
                status, body = jpl.answers.pop(0) if jpl.answers else (500, b"")
                self.send_response(status)
                if status in (301, 302):
                    self.send_header("Location", f"http://127.0.0.1:{jpl.server.server_port}/elsewhere")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/sbdb_query.api"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def table(*objects) -> bytes:
    """An orbit table as JPL answers: ``objects`` are ``(designation, ra, dec)``."""
    return json.dumps({"fields": ["pdes", "H", "G", "sigma_ma", "n", "ra", "dec"],
                       "data": [[d, 11.0, 0.15, 2e-4, 0.25, ra, dec] for d, ra, dec in objects]}).encode()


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


def test_a_given_midpoint_is_the_mid_time_and_the_headers_time_cards_are_not_needed():
    """00.10: the packet stage passes the trigger's midpointMjd; the header gives only the observatory state."""
    from astropy.time import Time

    by_header = kona.ephemeris_from_header(l2_header())
    mid_mjd = float(Time(by_header.mid_time, format="isot", scale="utc").mjd)
    given = kona.ephemeris_from_header(l2_header(), mid_mjd)
    assert Time(given.mid_time, format="isot", scale="utc").mjd == pytest.approx(mid_mjd, abs=1e-9)
    assert (given.time, given.frame, given.position, given.velocity) == (
        by_header.time, by_header.frame, by_header.position, by_header.velocity)
    no_times = {k: v for k, v in EPHEMERIS.items() if k != "meta exposure mid_time"}
    assert kona.ephemeris_from_header(l2_header(no_times), 61685.5).mid_time == "2027-10-07T12:00:00.000"
    short = {k: v for k, v in no_times.items() if k != "meta ephemeris velocity_z"}
    with pytest.raises(ValueError, match="meta ephemeris velocity_z"):
        kona.ephemeris_from_header(l2_header(short), 61685.5)


#: A fresh process (astropy checks its leap-second table once, at the first UTC time it handles)
#: with the tables treated as expired (today moved far past every expiry), an empty download
#: cache and every way out refused and recorded: the flight branch's mid-time, then the attempts.
FLIGHT_MID_TIME_PROCESS = """
import sys, warnings
import pytest
from astropy.config import set_temp_cache
from astropy.io import fits
from astropy.time import Time
from astropy.utils import iers
from rapidpipe.science.alerts import kona
from tests.support.network import refuse_network

if sys.argv[2] == "astropy-default":
    iers.conf.auto_download = True
iers.LeapSeconds._today = staticmethod(lambda: Time("2099-01-01", scale="tai"))
attempts = refuse_network(pytest.MonkeyPatch())
header = fits.Header()
for card, value in {"meta exposure start_time": "2026-10-24T10:56:43.838",
                    "meta exposure end_time": "2026-10-24T10:57:47.086",
                    "meta ephemeris time": 61685.5, "meta ephemeris ephemeris_reference_frame": "?",
                    "meta ephemeris spatial_x": 1.0, "meta ephemeris spatial_y": 1.0, "meta ephemeris spatial_z": 1.0,
                    "meta ephemeris velocity_x": 1.0, "meta ephemeris velocity_y": 1.0,
                    "meta ephemeris velocity_z": 1.0}.items():
    header[card] = value
with set_temp_cache(sys.argv[1]), warnings.catch_warnings():
    warnings.simplefilter("ignore")
    print("mid_time", kona.ephemeris_from_header(header).mid_time)
print("attempts", len(attempts))
import astropy.time.core
print("automatic_check", hasattr(astropy.time.core, "_check_leapsec"))
"""


def test_a_flight_header_s_mid_time_asks_no_outside_host_when_the_leap_second_table_has_expired(tmp_path):
    """The pipeline never asks astropy to download. The flight branch does arithmetic on UTC
    times, where astropy looks for a newer leap-second table once the installed one has expired
    and, left to itself, downloads one (astropy through 8.0.2, the image's; 8.0.3 dropped the
    automatic look). With the tables treated as expired: under the setting the pipeline's import
    leaves in force the branch makes no request; and where astropy still looks by itself, the
    same branch with astropy's own default restored does make one, which shows the test would
    see it."""
    import subprocess

    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

    def lines(setting):
        done = subprocess.run([sys.executable, "-c", FLIGHT_MID_TIME_PROCESS, str(tmp_path / setting), setting],
                              capture_output=True, text=True, cwd=root, env={**os.environ, "PYTHONPATH": root})
        assert done.returncode == 0, done.stderr
        return done.stdout.splitlines()

    mid_time, attempts, _ = lines("as-the-pipeline-sets-it")
    assert (mid_time, attempts) == ("mid_time 2026-10-24T10:57:15.462", "attempts 0")
    mid_time, attempts, automatic_check = lines("astropy-default")
    assert mid_time == "mid_time 2026-10-24T10:57:15.462"
    if automatic_check == "automatic_check True":
        assert attempts != "attempts 0"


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
    hg = {"2024 AB": (18.0, math.nan, math.nan), "433": (math.nan, 0.2, 1e-3)}
    eph = kona.ephemeris_from_header(l2_header())
    found = kona.predict(day_states, hg, eph, 10.0, 5.0, radius_deg=0.15)
    assert {d: v[:3] for d, v in found.items()} == {"2024 AB": (10.0, 5.0, 23.0),
                                                    "433": (10.1, 5.05, None)}   # no H: no magnitude
    assert found["2024 AB"][4] is None                  # no sigma_t: no sigmaAlong
    assert found["433"][4] == 0.0                       # the fake's object does not move
    assert all(0.0 <= v[3] < 360.0 for v in found.values())   # moving against Roman's velocity


def test_sky_motion_gives_the_motion_angle_and_the_along_track_sigma():
    # On the RA/Dec origin the line of sight is x, East is y and North is z.
    assert kona.sky_motion(0.0, 0.0, 2.0, (0, 0, 0), (0, 1, 0), math.nan)[0] == pytest.approx(90.0)
    assert kona.sky_motion(0.0, 0.0, 2.0, (0, 0, 0), (0, 0, 1), math.nan)[0] == pytest.approx(0.0)
    assert kona.sky_motion(0.0, 0.0, 2.0, (0, 0, 0), (0, -1, -1), math.nan)[0] == pytest.approx(225.0)
    assert kona.sky_motion(90.0, 0.0, 2.0, (0, 0, 0), (-1, 0, 0), math.nan)[0] == pytest.approx(90.0)
    assert kona.sky_motion(0.0, 0.0, 2.0, (0, 0, 0), (0.5, 0, 0), math.nan) == (None, None)  # radial only
    # 0.01 au/d across the line of sight (the 0.3 along it does not count), 1e-3 d at 2 au: 5e-6 rad
    pa, sigma = kona.sky_motion(0.0, 0.0, 2.0, (0.3, 0.01, 0.0), (0, 1, 0), 1e-3)
    assert pa == pytest.approx(90.0) and sigma == pytest.approx(5e-6 * 206264.806)
    assert kona.sky_motion(0.0, 0.0, 2.0, (0.3, 0.01, 0.0), (0, 1, 0), math.nan)[1] is None
    assert kona.sky_motion(0.0, 0.0, 0.0, (0.3, 0.01, 0.0), (0, 1, 0), 1e-3)[1] is None


def test_sigma_t_is_the_mean_anomaly_sigma_over_the_mean_motion():
    assert kona.sigma_t_days(2e-4, 0.5) == pytest.approx(4e-4)
    assert kona.sigma_t_days(0.0, 0.25) == 0.0
    for sigma_ma, n in ((math.nan, 0.5), (2e-4, math.nan), (None, 0.5), (2e-4, 0.0), (2e-4, -0.1),
                        (-1e-4, 0.5), ("", 0.5), (math.inf, 0.5)):
        assert math.isnan(kona.sigma_t_days(sigma_ma, n)), (sigma_ma, n)   # missing, open orbit or bad
    fields = kona.ORBITS_URL.split("fields=", 1)[1].split("&", 1)[0].split(",")
    assert {"sigma_ma", "n"} <= set(fields)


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
    assert all(math.isnan(v[2]) for v in hg.values())    # a day written before sigma_t was kept
    assert kona.read_days(str(root)) == ["20271005", "20271007"]
    with pytest.raises(ValueError, match="no day"):
        kona.SsReader((tmp_path / "empty").as_uri())


#: ``ingest_day``'s kernel set and contact where the fake kete is patched in and no request is made.
INGEST = {"kernels": "file:///nowhere/a-set", "contact": "ops@example.org"}


def test_ingest_day_writes_the_states_the_hg_table_and_the_record(tmp_path, monkeypatch):
    class Orbits:
        desig = ["433", "2024 AB", "-146 P1"]
        H = [11.0, float("nan"), float("nan")]
        G = [0.15, float("nan"), float("nan")]
        sigma_ma = [2e-4, float("nan"), 1.0]         # deg; JPL gives no sigma for 2024 AB
        n = [0.5, 0.2, float("nan")]                 # deg/d
        ra = [10.0, 12.0, 14.0]
        dec = [5.0, 5.0, 5.0]
        jd = [fakekete.EPOCH_JD, fakekete.EPOCH_JD, 1667909.5]   # an ancient comet: outside the kernels
    monkeypatch.setattr(fakekete.horizons, "fetch_known_orbit_data", staticmethod(lambda: Orbits()))
    with pytest.raises(ValueError, match="yyyymmdd"):
        kona.ingest_day(str(tmp_path / "ss"), "2027-10-07", **INGEST)
    record = kona.ingest_day(str(tmp_path / "ss"), "20271007", **INGEST)
    assert record["n_objects"] == 2 and record["epoch_jd"] == kona.noon_jd("20271007") and record["complete"]
    assert record["n_dropped_epoch"] == 1 and record["kernels"] == "a-set"
    assert json.loads((tmp_path / "ss" / "20271007" / kona.SS_INFO).read_text()) == record
    reader = kona.SsReader(str(tmp_path / "ss"))
    states, hg, _ = reader.load("20271007")
    assert [s.desig for s in states] == ["433", "2024 AB"] and hg["433"] == (11.0, 0.15, pytest.approx(4e-4))
    assert math.isnan(hg["2024 AB"][2])                         # no sigma_ma: no sigma_t
    # a day already written is left as it is (the bucket seals a release create-once)
    Orbits.desig = ["433"]
    assert kona.ingest_day(str(tmp_path / "ss"), "20271007", **INGEST) == record
    assert [s.desig for s in reader.load("20271007")[0]] == ["433", "2024 AB"]


def test_ketes_log_records_reach_the_pipelines_handlers(caplog):
    """kete's set_logging() gives its logger a stream handler at import; it is removed, so the
    records propagate to the pipeline's handlers and are written once, in its format."""
    kete_log = logging.getLogger("kete")
    kete_log.addHandler(logging.StreamHandler())          # what kete's import does
    kete_log.setLevel(logging.INFO)
    kona._route_kete_logging()
    assert kete_log.handlers == [] and kete_log.propagate
    with caplog.at_level(logging.INFO, logger="kete"):
        logging.getLogger("kete.cache").info("Loaded 7 kernels")
    assert [r.getMessage() for r in caplog.records] == ["Loaded 7 kernels"]


def test_the_orbit_table_converts_on_either_kete_line():
    """kete 2.0.0 moved mpc.table_to_states to conversion.table_to_states; the port takes whichever
    the installed kete has (requirements.txt pins 3.3.0 until IPAC's 1.x installs on 3.14)."""
    class Orbits:
        desig, ra, dec = ["433"], [10.0], [5.0]

    class OldKete:
        mpc = fakekete.mpc
    assert [s.desig for s in kona._table_to_states(fakekete, Orbits())] == ["433"]
    assert [s.desig for s in kona._table_to_states(OldKete, Orbits())] == ["433"]


def test_kete_is_not_imported_when_a_kernel_is_absent_or_altered_and_the_file_is_named(tmp_path, standin_kete):
    with pytest.raises(kona.KernelSetError, match="no kernel set is named"):
        kona._kete()
    location = kernel_set(tmp_path / "set")
    kona.use_kernels(lambda: location, get)
    (tmp_path / "set/kernels/core/b.bpc").unlink()
    with pytest.raises(kona.KernelSetError, match="kernels/core/b.bpc is not in the kernel set"):
        kona._kete()
    (tmp_path / "set/kernels/core/b.bpc").write_bytes(b"other bytes")
    with pytest.raises(kona.KernelSetError, match="kernels/core/b.bpc .* recorded SHA-256"):
        kona._kete()
    (tmp_path / "set" / kona.KERNEL_SUMS).unlink()
    with pytest.raises(kona.KernelSetError, match="SHA256SUMS is not in the kernel set"):
        kona._kete()
    assert "kete" not in sys.modules and "KETE_CACHE_DIR" not in os.environ


def test_with_a_whole_set_kete_is_imported_with_its_cache_directory_holding_the_kernels(tmp_path, standin_kete):
    """The staged copy is the process's own directory, not the store's: kete writes beside its kernels."""
    location = kernel_set(tmp_path / "set")
    kona.use_kernels(lambda: location, get)
    k = kona._kete()
    assert k.CACHE_AT_IMPORT == os.environ["KETE_CACHE_DIR"] and k.KERNELS_AT_IMPORT == ["a.bsp", "b.bpc"]
    staged = os.path.join(k.CACHE_AT_IMPORT, "kernels", "core", "b.bpc")
    assert open(staged, "rb").read() == b"earth" and not staged.startswith(str(tmp_path / "set"))
    assert kona._kete() is k and os.environ["KETE_CACHE_DIR"] == k.CACHE_AT_IMPORT     # staged once


def test_the_ingest_asks_once_with_its_user_agent_and_hands_kete_the_table_it_got(tmp_path, standin_kete):
    """Each day written is one request and that day's table: the second day's object is in the second only."""
    first, second = table(("433", 10.0, 5.0)), table(("433", 10.0, 5.0), ("2027 XY", 12.0, 5.0))
    jpl, kernels = Jpl((200, first), (200, second)), kernel_set(tmp_path / "set")
    try:
        records = [kona.ingest_day(str(tmp_path / "ss"), day, kernels=kernels, contact="ops@example.org", url=jpl.url)
                   for day in ("20271007", "20271008")]
    finally:
        jpl.close()
    assert [path for path, _ in jpl.requests] == ["/sbdb_query.api"] * 2          # one request a day
    agent = jpl.requests[0][1]
    assert agent.startswith("rapid-pipeline/") and "ingest-ss" in agent and "(ops@example.org)" in agent
    for record, body in zip(records, (first, second)):
        assert record["user_agent"] == agent and record["kernels"] == "set" and record["fetched_at"]
        assert (record["table_bytes"], record["table_sha256"]) == (len(body), hashlib.sha256(body).hexdigest())
    reader = kona.SsReader(str(tmp_path / "ss"))
    assert [[s.desig for s in reader.load(day)[0]] for day in ("20271007", "20271008")] == [
        ["433"], ["433", "2027 XY"]]


@pytest.mark.parametrize("status", [302, 403, 503])
def test_a_redirect_or_an_error_answer_fails_the_ingest_after_its_one_request(tmp_path, standin_kete, status):
    jpl, kernels = Jpl((status, b"")), kernel_set(tmp_path / "set")
    try:
        with pytest.raises(urllib.error.HTTPError):
            kona.ingest_day(str(tmp_path / "ss"), "20271007", kernels=kernels, contact="ops@example.org", url=jpl.url)
    finally:
        jpl.close()
    assert len(jpl.requests) == 1 and not (tmp_path / "ss").exists()


def test_the_ingest_refuses_without_a_contact_before_kete_or_any_request(tmp_path, standin_kete):
    jpl, kernels = Jpl((200, table())), kernel_set(tmp_path / "set")
    try:
        for contact in ("", "  "):
            with pytest.raises(ValueError, match="contact"):
                kona.ingest_day(str(tmp_path / "ss"), "20271007", kernels=kernels, contact=contact, url=jpl.url)
            with pytest.raises(ValueError, match="contact"):
                kona.fetch_orbit_table(contact, jpl.url)
    finally:
        jpl.close()
    assert jpl.requests == [] and "kete" not in sys.modules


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
                        staticmethod(lambda: type("O", (), {"desig": [], "H": [], "G": [], "sigma_ma": [], "n": [],
                                                            "ra": [], "dec": []})()))
    kona.ingest_day(str(tmp_path / "ss"), "20271008", **INGEST)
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
