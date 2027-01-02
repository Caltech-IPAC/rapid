"""The packet stage reads the object catalog as it stands at its read and records the read.

Contract: a packet job naming only its
source set, PSF, Gaia and reference builds each packet from the object its
trigger's difference job made it a member of; the index names that object
(founding job and id), the record carries the object and its position; the
object's members counted are its official ones and the set's own, never a
membership from a source set that is not official; each source's exposure
is the official ``exposures`` row of its key, published by another job than
its source set's (as intake publishes it), and gives the record its
exposure time, Roman observation identifiers and survey (null for a program
with no ``surveys`` row); the reliability fields are null; the source sets,
the exposures and the forced window it read are recorded as the job's
``input`` rows. A
reference with no ``refimcatalogs`` row fails the job: the reference stage
always writes one. The packets are made from the set's xsources, xobjects
and xmemberships (rapid_docs decision-packets-from-xsources), never from
its sources.
"""

from __future__ import annotations

import contextlib
import io
import json
from datetime import datetime

import fastavro
import pyarrow as pa
import pytest

from rapidpipe.foundation import change, create_job, create_run, publish, published, run_job
from rapidpipe.foundation.local import local_path
from rapidpipe.science.alerts import kona
from rapidpipe.science.alerts.param_registry import dia_source_pair
from rapidpipe.science.catalogs.store import gaia_from_table
from rapidpipe.stages import packet
from tests.db.foundation_helpers import alert_index, register_datasets, write_attempt, xsource_rows
from tests.db.test_named_reads import _script
from tests.support import fakekete
from tests.support.catalogs import ra_offset, write_hp6_store, write_lvs_store, write_ss_store
from tests.unit.test_packet import MJD, SETTINGS, corners, wcs, write_epoch, write_l2, write_refcat

SURVEY, DATASET, FIELD = "S", "D", 4658155
#: The run's settings body: the packet table, the real/bogus model whose version it stamps, and
#: the reference's background subtracted as the shipped settings do (bkgest, not SWarp).
RUN_SETTINGS = {"packet": {**SETTINGS, "ned_match": False, "lvs_match": False, "ss_match": False,  # gaia alone
                           "rb_threshold": 0.5134, "rb_version": ""},
                "difference": {"rubrat": {"model_prefix": "", "model_key": "rubrat/m-1"},
                               "swarp": {"swarp_subtract_back": "N"},
                               "bkgest": {"subtract_from_reference": True}}}
IMAGE_KEY = {"dataset": DATASET, "expid": 1, "sca": 8, "fid": 8}
OBJECT_KEY = {"dataset": DATASET, "field": FIELD}
#: An exposures row's Roman observation identifiers, by column.
IDENTIFIERS = {"execution_plan": 1, "pass": 4, "segment": 1, "observation": 1, "visit": 1,
               "exposure": 1, "visit_id": "0034201004001001001",
               "observation_id": "003420100400100100101101001"}
#: Each column's alert field.
WIRE_NAMES = {"execution_plan": "plan", "pass": "pass", "segment": "segment",
              "observation": "observation", "visit": "visit", "exposure": "exposure",
              "observation_id": "observationId"}


def query(conn, sql, params=()):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall()
    conn.commit()
    return rows


def image_rows(directory) -> dict[str, list[dict]]:
    """One epoch's l2files, diffimages, exposures and sources rows over the synthetic image."""
    ra, dec = (float(v[0]) for v in wcs().all_pix2world([50.0], [50.0], 1))
    c = corners()
    footprint = {"ra0": ra, "dec0": dec, **{f"{a}{i}": c[2 * (i - 1) + (a == "dec")]
                                             for i in range(1, 5) for a in ("ra", "dec")}}
    image = {"dataset": DATASET, "expid": 1, "sca": 8, "fid": 8, "field": FIELD}
    return {
        "l2files": [{**image, **footprint, "rid": 501, "hp6": 0, "hp9": 0,
                     "dateobs": datetime(2026, 8, 21), "mjdobs": MJD[1], "exptime": 60.0,
                     "filename": (directory / "l2.fits").as_uri(), "checksum": "0" * 32,
                     "crval1": ra, "crval2": dec, "crpix1": 50.0, "crpix2": 50.0,
                     "cd11": 1.0, "cd12": 0.0, "cd21": 0.0, "cd22": 1.0, "ra": ra, "dec": dec,
                     "zptmag": 31.4}],  # 1 DN/s is 1 nJy: the fluxes below read the same in both
        "diffimages": [{**image, **footprint, "pid": 601, "rid": 501, "infobitssci": 0,
                        "infobitsref": 0,
                        "filename": (directory / "zogy_diffimage_masked.fits").as_uri()}],
        "exposures": [{"dataset": DATASET, "expid": 1, "dateobs": datetime(2026, 8, 21),
                       "exptime": 60.0, "program_id": -1, **IDENTIFIERS}],
        "sources": [{"sid": 1, "dataset": DATASET, "expid": 1, "sca": 8, "fid": 8, "pid": 601,
                     "id": 1, "field": FIELD, "hp6": 0, "hp9": 0, "mjdobs": MJD[1],
                     "ra": ra, "dec": dec, "xfit": 49.0, "yfit": 49.0, "xerr": 0.1, "yerr": 0.1,
                     "fluxfit": 400.0, "fluxerr": 10.0, "flags": 0, "qfit": 0.0, "cfit": 0.0,
                     "npixfit": 49, "sharpness": 0.0, "roundness1": 0.0, "roundness2": 0.0,
                     "peak": 1.0}],
    }


def packet_job(conn, tmp_path, refcat_row: bool = True, program_id: int = -1,
               max_alerts: int | None = None, second_source: bool = False,
               xsources: list[dict] | None = None, scores: list[dict] | None = None,
               scorers: list[dict] | None = None, injected: str | None = None,
               ss: bool = False, without: tuple[str, ...] = (), host: str | None = None):
    """A live run's packet job over one imported epoch, and the import, stray and exposure jobs.

    The set's xsources (rows of ``xsources`` but ``job``) are published with it: by default one
    fitted xsource at (50, 50), S/N 40, founding xobject 201; ``second_source`` adds a weaker one
    (xsid 2, S/N 4) founding xobject 202; ``xsources`` replaces the list. Each row with
    ``"member": True`` founds xobject ``200 + xsid`` holding it, and the stray set's xmembership
    joins xobject 201. ``max_alerts`` overrides the run's ``[packet] max_alerts``.
    ``scores`` are rows of ``xsource_scores`` but ``job`` and ``field``, published with the set,
    ``scorers`` the run's ``[difference] scorers`` and ``injected`` its dataset's mark.
    ``ss`` switches the solar-system match on: an ``ss`` catalog registered at a root holding the day of the epoch
    with one known object 0.3" from the first xsource, and the epoch's L2 file carrying the
    ephemeris cards (the match runs on tests/support/fakekete.py). ``without`` names
    ``[packet]`` keys left out of the run's body, as a body resolved before they existed.
    ``host`` switches the NED and NED-LVS matches on: one galaxy of that name 3" from the first
    xsource in both copies, the import job registering both, as one import registers them live."""
    settings = {**RUN_SETTINGS, "associate": {"xsource_flags": 0}}
    if without:
        settings = {**settings, "packet": {k: v for k, v in settings["packet"].items() if k not in without}}
    if ss:
        settings = {**settings, "packet": {**settings["packet"], "ss_match": True}}
    if host:
        settings = {**settings, "packet": {**settings["packet"], "ned_match": True, "lvs_match": True}}
    if scorers is not None:
        settings = {**settings, "difference": {**settings["difference"], "scorers": scorers}}
    if max_alerts is not None:
        settings = {**settings, "packet": {**settings["packet"], "max_alerts": max_alerts}}
    if xsources is None:
        xsources = [xsource(1, 50, 50, member=True, fluxfit=400.0, snrfit=40.0, flagsfit=0)]
        if second_source:
            xsources.append(xsource(2, 20, 80, member=True, fluxfit=40.0, snrfit=4.0, flagsfit=0))
    register_datasets(conn, DATASET)
    with conn, conn.cursor() as cur:
        cur.execute("UPDATE datasets SET injected = %s WHERE name = %s", (injected, DATASET))
    live = create_run(conn, "tester", "live", "abc123", settings, SURVEY, DATASET)
    other = create_run(conn, "tester", "a recipe that is not live", "def456",
                       settings, SURVEY, DATASET)
    change(conn, [{"open": {"survey": SURVEY, "dataset": DATASET, "run": live}}], "tester", "live")
    write_epoch(tmp_path / "e1", [(50, 50, 400.0)], l2_stem="l2")      # image_rows' l2.fits
    gaia = tmp_path / "gaia"  # an empty Gaia mirror: no matches, not the contract here
    gaia_from_table(str(gaia), pa.table({"source_id": pa.array([], pa.int64()),
                                         "ra": pa.array([], pa.float64()),
                                         "dec": pa.array([], pa.float64())}), "gaia_test")

    catalog_keys = [{"dataset": DATASET, "name": "gaia", "version": "DR3"}]
    if ss:
        catalog_keys.append({"dataset": DATASET, "name": "ss", "version": kona.SS_RELEASE})
    if host:
        catalog_keys += [{"dataset": DATASET, "name": "ned", "version": "36.1"},
                         {"dataset": DATASET, "name": "lvs", "version": "20260424"}]
    imported = create_job(conn, live, "import", {}, expects=[
        {"product": p, "key": k, "binding": None} for p, k in (
            ("l2files", IMAGE_KEY), ("diffimages", IMAGE_KEY), ("sources", IMAGE_KEY),
            ("psfs", {"dataset": DATASET, "fid": 8, "sca": 8, "kind": "science"}),
            *[("catalogs", k) for k in catalog_keys])])
    tables = image_rows(tmp_path / "e1")
    exposures = [{**tables.pop("exposures")[0], "program_id": program_id}]
    tables["psfs"] = [{"psfid": 701, "dataset": DATASET, "fid": 8, "sca": 8, "kind": "science",
                       "checksum": "0" * 32,
                       "filename": (tmp_path / "e1" / "diffpsf.fits").as_uri()}]
    tables["catalogs"] = [{"dataset": DATASET, "name": "gaia", "version": "DR3",
                           "location": gaia.as_uri() + "/"}]
    if ss:
        write_l2(tmp_path / "e1" / "l2.fits", MJD[1])
        write_ss_store(tmp_path / "ss", kona.day_of(MJD[1]),
                       [("2024 AB", xsources[0]["ra"] - ra_offset(xsources[0]["dec"], 0.3),
                         xsources[0]["dec"], 18.0)])
        tables["catalogs"].append({"dataset": DATASET, "name": "ss", "version": kona.SS_RELEASE,
                                   "location": (tmp_path / "ss").as_uri() + "/"})
    if host:
        ra, dec = xsources[0]["ra"], xsources[0]["dec"]
        galaxy = {"ra": ra - ra_offset(dec, 3.0), "dec": dec}
        (tmp_path / "ned").mkdir()
        write_hp6_store(tmp_path / "ned", [{**galaxy, "prefname": host, "ptype": "G"}])
        write_lvs_store(tmp_path / "ned", [{**galaxy, "objname": host}])
        tables["catalogs"] += [{"dataset": DATASET, "name": name, "version": version,
                                "location": (tmp_path / "ned").as_uri() + "/"}
                               for name, version in (("ned", "36.1"), ("lvs", "20260424"))]
    tables["refimages"] = [{"rfid": 801, "dataset": DATASET, "field": FIELD, "fid": 8,
                            "filename": (tmp_path / "e1" / "ref.fits").as_uri(), "checksum": "0" * 32}]
    if refcat_row:
        write_refcat(tmp_path / "e1" / "refcat.txt")
        tables["refimcatalogs"] = [{"rfid": 801, "cattype": packet.REFCAT_CATTYPE, "checksum": "0" * 32,
                                    "filename": (tmp_path / "e1" / "refcat.txt").as_uri()}]
    ra, dec = xsources[0]["ra"], xsources[0]["dec"]
    # The trigger's catalog rows, as its difference job publishes them beside its set: the
    # xsources, and the xobjects and xmemberships its cross-match made. (The set's `sources`
    # rows stay published as the import stage still writes them; the packet stage reads none.)
    members = [x for x in xsources if x.get("member")]
    tables["xsources"] = [{k: v for k, v in x.items() if k != "member"} for x in xsources]
    if scores:
        tables["xsource_scores"] = [{**s, "field": FIELD} for s in scores]
    tables["xobjects"] = [{"xaid": 200 + x["xsid"], "dataset": DATASET,
                           "field": FIELD, "ra0": x["ra"], "dec0": x["dec"], "flux0": x["fluxap"]}
                          for x in members]
    tables["xmemberships"] = [{"object_job": imported, "xaid": 200 + x["xsid"], "field": FIELD,
                               "source_job": imported, "xsid": x["xsid"], "dra": 0.0, "ddec": 0.0,
                               "flux": x["fluxap"]} for x in members]
    publish(conn, imported, 1, write_attempt(tmp_path / "import", tables))
    # The exposure, published by its own job, as intake publishes it apart from the source set.
    exposure = create_job(conn, live, "intake", {}, expects=[
        {"product": "exposures", "key": {"dataset": DATASET, "expid": 1}, "binding": None}])
    publish(conn, exposure, 1, write_attempt(tmp_path / "intake", {"exposures": exposures}))
    # A recipe that is not live: its unofficial source set joined xobject 201 too; never counted.
    stray = create_job(conn, other, "import", {})
    stray_tables = {"sources": tables["sources"], "xsources": tables["xsources"],
                    "xmemberships": [{**tables["xmemberships"][0], "source_job": stray}]}
    publish(conn, stray, 1, write_attempt(tmp_path / "stray", stray_tables))

    inputs = [{"product": p, "key": k, "source_job": j} for p, k, j in (
        ("sources", IMAGE_KEY, imported),
        ("psfs", {"dataset": DATASET, "fid": 8, "sca": 8, "kind": "science"}, imported),
        *[("catalogs", k, imported) for k in catalog_keys],
        ("refimages", {"dataset": DATASET, "field": FIELD, "fid": 8}, imported))]
    job = create_job(conn, live, "packet", {"expid": 1, "sca": 8, "fid": 8}, inputs=inputs,
                     expects=[{"product": "packets", "key": IMAGE_KEY, "binding": None}])
    return job, imported, stray, ra, dec, exposure


def test_a_packet_job_matches_the_registered_ss_days_predictions_from_the_l2_header(connect, tmp_path,
                                                                                    monkeypatch):
    """The ss catalog registered once at its root: the job reads the day of the trigger, places the
    observer from the L2 file's header, and the trigger 0.3" from the prediction is a candidate."""
    monkeypatch.setattr(kona, "_kete", lambda: fakekete)
    conn = connect()
    job, founder, *_ = packet_job(conn, tmp_path, ss=True)
    result = run_job(lambda: contextlib.closing(connect()), job, tmp_path.as_uri(), packet.run)
    assert result["published"] and result["refusal"] is None
    (record,) = _records(conn, job).values()
    assert [(m["designation"], m["predVMag"]) for m in record["ssMatches"]] == [("2024 AB", pytest.approx(23.0))]
    assert record["ssMatches"][0]["sep"] == pytest.approx(0.3, abs=0.01)
    assert record["diaSource"]["isSSCandidate"] is True
    assert [(m["catid"], m["catalog_job"]) for m in external(conn, job)] == [("2024 AB", founder)]
    recorded = query(conn, "SELECT key ->> 'name' FROM job_inputs WHERE job = %s AND kind = 'input'"
                           " AND product = 'catalogs' ORDER BY 1", (job,))
    assert recorded == [("gaia",), ("ss",)]


def test_a_source_matched_to_one_name_in_ned_and_ned_lvs_publishes_one_external_row(connect, tmp_path):
    """Every NED-LVS galaxy is a NED object under the same name, and one import registers both
    copies, so a source within both radii of one galaxy matches it twice under one catalog job,
    two rows on one key of ``external``. The set
    publishes, each field carries its match, and `external` holds the entry once, the NED-LVS match's."""
    conn = connect()
    job, founder, *_ = packet_job(conn, tmp_path, host="COSMOS 0518787")
    result = run_job(lambda: contextlib.closing(connect()), job, tmp_path.as_uri(), packet.run)
    assert result["published"] and result["refusal"] is None
    (record,) = _records(conn, job).values()
    assert [m["prefName"] for m in record["nedMatches"]] == ["COSMOS 0518787"]
    assert [m["prefName"] for m in record["lvsMatches"]] == ["COSMOS 0518787"]
    (row,) = external(conn, job)
    assert (row["catid"], row["catalog_job"]) == ("COSMOS 0518787", founder)
    assert row["sep"] == pytest.approx(record["lvsMatches"][0]["sep"])


def test_a_run_body_without_a_catalog_switch_has_that_match_off(connect, tmp_path):
    """A body resolved before a catalog existed lacks its switch: the job runs,
    the match did not run, and no binding is demanded, as the loop reads the same body."""
    conn = connect()
    job, *_ = packet_job(conn, tmp_path, without=("ss_match", "ss_radius_arcsec", "ss_max_matches",
                                                  "ss_cone_radius_deg", "ss_floor_arcsec",
                                                  "ss_along_nsigma", "ss_along_cap_arcsec"))
    result = run_job(lambda: contextlib.closing(connect()), job, tmp_path.as_uri(), packet.run)
    assert result["published"] and result["refusal"] is None
    (record,) = _records(conn, job).values()
    assert record["ssMatches"] is None and record["diaSource"]["isSSCandidate"] is None


def test_a_packet_job_reads_the_catalog_as_it_stands_and_records_the_read(connect, tmp_path):
    conn = connect()
    job, founder, stray, ra, dec, exposure = packet_job(conn, tmp_path)
    result = run_job(lambda: contextlib.closing(connect()), job, tmp_path.as_uri(), packet.run)
    assert result["published"] and result["refusal"] is None

    (row,) = alert_index(conn, job)
    assert (row["object_job"], row["aid"]) == (founder, 201)
    filename, offset, length = row["filename"], row["byte_offset"], row["byte_length"]
    assert query(conn, "SELECT npackets, source_job, trigger_mjd, band, schema_version, filename"
                       " FROM packets_official WHERE job = %s", (job,)) == [
        (1, founder, row["trigger_mjd"], row["band"], row["schema_version"], filename)]
    data = local_path(filename).read_bytes()
    with local_path(filename).open("rb") as stream:
        header_end = next(fastavro.block_reader(stream)).offset
    (record,) = list(fastavro.reader(io.BytesIO(data[:header_end] + data[offset:offset + length])))
    assert record["diaObject"]["diaObjectId"] == 201
    assert record["diaObject"]["ra0"] == ra
    assert record["diaObject"]["nDiaSources"] == 1
    assert {r[0] for r in query(conn, "SELECT aid FROM forced WHERE job = %s", (job,))} == {201}
    assert record["diaSource"]["psfFitFlags"] == 0
    recorded = query(conn, "SELECT product, source_job FROM job_inputs WHERE job = %s"
                           " AND kind = 'input' ORDER BY product, source_job", (job,))
    assert ("sources", founder) in recorded and ("diffimages", founder) in recorded
    assert not {"l2files", "exposures"} & {product for product, _ in recorded}     # the rows above give them
    everything = {(r["product"], r["source_job"]) for r in reads_of(conn, job)}
    assert {("sources", founder), ("diffimages", founder), ("l2files", founder),
            ("exposures", exposure)} <= everything and ("sources", stray) not in everything
    source = record["diaSource"]
    assert source["exposureTime"] == 60.0
    assert {WIRE_NAMES[k]: v for k, v in IDENTIFIERS.items() if k in WIRE_NAMES} == {
        w: source[w] for w in WIRE_NAMES.values()}
    assert (source["program"], source["survey"]) == (-1, "SOCSIMS GBTDS")
    assert (source["reliability"], source["reliabilityThreshold"], source["reliabilityVersion"]) \
        == (None, None, None)
    assert source["reliabilityScores"] is None and record["injectionVersion"] is None


def test_the_alerts_state_the_datasets_injection_and_list_each_triggers_scores(connect, tmp_path):
    """Two triggers of an injected dataset, one scored by RuBR-AT and a named scorer, one by that
    scorer alone: each lists its own, the threshold the run's setting, the mark ``datasets.injected``."""
    conn = connect()
    fitted = {"member": True, "fluxfit": 400.0, "snrfit": 40.0, "flagsfit": 0}
    job, *_ = packet_job(
        conn, tmp_path, injected="inj-1", scorers=[{"name": "stand-in", "version": "v1", "threshold": 0.5}],
        xsources=[xsource(1, 50, 50, **{**fitted, "rb": 0.75, "rblabel": 1}), xsource(2, 20, 80, **fitted)],
        scores=[{"xsid": i, "scorer": "stand-in", "version": "v1", "score": 0.25 * i} for i in (1, 2)])
    result = run_job(lambda: contextlib.closing(connect()), job, tmp_path.as_uri(), packet.run)
    assert result["published"] and result["refusal"] is None
    records = _records(conn, job)
    assert {r["injectionVersion"] for r in records.values()} == {"inj-1"}
    assert {xsid: [(s["scorer"], s["version"], s["score"], s["threshold"])
                   for s in r["diaSource"]["reliabilityScores"]] for xsid, r in records.items()} == {
        1: [("RuBR-AT", "m-1", 0.75, pytest.approx(0.5134)), ("stand-in", "v1", 0.25, 0.5)],
        2: [("stand-in", "v1", 0.5, 0.5)]}


def test_a_program_with_no_surveys_row_gives_survey_null(connect, tmp_path):
    conn = connect()
    job, *_ = packet_job(conn, tmp_path, program_id=4242)
    result = run_job(lambda: contextlib.closing(connect()), job, tmp_path.as_uri(), packet.run)
    assert result["published"]
    ((filename,),) = query(conn, "SELECT DISTINCT filename FROM packets WHERE job = %s", (job,))
    with local_path(filename).open("rb") as stream:
        (record,) = list(fastavro.reader(stream))
    assert (record["diaSource"]["program"], record["diaSource"]["survey"]) == (4242, None)


def test_a_reference_without_its_catalog_row_fails_the_packet_job(connect, tmp_path):
    conn = connect()
    job, *_ = packet_job(conn, tmp_path, refcat_row=False)
    with pytest.raises(ValueError, match="no refimcatalogs row"):
        run_job(lambda: contextlib.closing(connect()), job, tmp_path.as_uri(), packet.run)
    assert query(conn, "SELECT state FROM jobs WHERE id = %s", (job,)) == [("failed",)]


@pytest.mark.parametrize("max_alerts, kept", [(1, [201]), (-1, [201, 202])])
def test_the_cap_drops_the_weaker_triggers_before_anything_is_measured(connect, tmp_path,
                                                                       max_alerts, kept):
    """[packet] max_alerts 1 of two triggers: one packet, forced rows for its object only, the
    drop counted in the manifest; -1 keeps both."""
    conn = connect()
    job, *_ = packet_job(conn, tmp_path, max_alerts=max_alerts, second_source=True)
    result = run_job(lambda: contextlib.closing(connect()), job, tmp_path.as_uri(), packet.run)
    assert result["published"] and result["refusal"] is None
    assert sorted(r["aid"] for r in alert_index(conn, job)) == kept
    # The cut is the stage's own in the histories too: the stronger of the two, by its S/N.
    assert query(conn, "SELECT aid FROM set_alerts(ARRAY[%s]::bigint[]) ORDER BY aid", (job,)) == [
        (a,) for a in kept]
    assert [a for (a,) in query(conn, "SELECT DISTINCT aid FROM forced WHERE job = %s ORDER BY aid",
                                (job,))] == kept
    ((dropped, packets),) = query(
        conn, "SELECT (manifest -> 'packet' ->> 'triggers_dropped_by_cap')::int,"
              " (manifest -> 'packet' ->> 'packets')::int FROM jobs WHERE id = %s", (job,))
    assert (dropped, packets) == (2 - len(kept), len(kept))


def earlier_epoch(conn, live, tmp_path, route: str) -> tuple[int, int | None]:
    """An official difference image of SCA 9 on the trigger's footprint a day before it, its
    science PSF reached by ``route``: ``"input"`` (its job named a psf job's row), ``"official"``
    (its job published and bound the row itself; it named none) or ``"none"`` (no row anywhere).
    Returns the image's job and the psf job."""
    write_epoch(tmp_path / "e2", [(50, 50, 300.0)], l2_stem="l2")
    rows = image_rows(tmp_path / "e2")
    psf_key = {"dataset": DATASET, "fid": 8, "sca": 9, "kind": "science"}
    psf_row = {"psfid": 702, **psf_key, "checksum": "0" * 32,
               "filename": (tmp_path / "e2" / "diffpsf.fits").as_uri()}
    psf_job = None
    inputs, expects, tables = [], [], {}
    if route == "input":
        psf_job = create_job(conn, live, "psf", {}, expects=[{"product": "psfs", "key": psf_key,
                                                             "binding": None}])
        publish(conn, psf_job, 1, write_attempt(tmp_path / "psf9", {"psfs": [psf_row]}))
        inputs = [{"product": "psfs", "key": psf_key, "source_job": psf_job}]
    elif route == "official":
        expects = [{"product": "psfs", "key": psf_key, "binding": None}]
        tables["psfs"] = [psf_row]
    image_key = {"dataset": DATASET, "expid": 2, "sca": 9, "fid": 8}
    expects += [{"product": p, "key": image_key, "binding": None} for p in ("l2files", "diffimages")]
    tables["l2files"] = [{**rows["l2files"][0], "expid": 2, "sca": 9, "rid": 502, "mjdobs": MJD[1] - 1.0}]
    tables["diffimages"] = [{**rows["diffimages"][0], "expid": 2, "sca": 9, "pid": 602, "rid": 502}]
    image_job = create_job(conn, live, "import", {}, inputs=inputs, expects=expects)
    publish(conn, image_job, 1, write_attempt(tmp_path / "import2", tables))
    return image_job, psf_job


@pytest.mark.parametrize("route", ["input", "official", "none"])
def test_each_window_image_is_measured_with_its_own_science_psf(connect, tmp_path, route):
    """A window image of another SCA takes the psfs row its
    own job named, else the official one of its key, each read recorded; with no row its science
    fluxes are null and the set still publishes."""
    conn = connect()
    job, founder, _, _, _, _ = packet_job(conn, tmp_path)
    live = query(conn, "SELECT run FROM jobs WHERE id = %s", (job,))[0][0]
    image_job, psf_job = earlier_epoch(conn, live, tmp_path, route)
    result = run_job(lambda: contextlib.closing(connect()), job, tmp_path.as_uri(), packet.run)
    assert result["published"] and result["refusal"] is None

    forced = {pid: (sci, diff) for pid, sci, diff in query(
        conn, "SELECT pid, science_flux, psf_flux FROM forced WHERE job = %s", (job,))}
    assert set(forced) == {601, 602}                        # the trigger's image and the earlier one
    assert forced[601][0] is not None and forced[601][1] is not None
    assert forced[602][1] is not None
    assert (forced[602][0] is not None) == (route != "none")
    recorded = query(conn, "SELECT product, key, source_job FROM job_inputs WHERE job = %s"
                           " AND kind = 'input' AND product = 'psfs'", (job,))
    psf_reads = {(k["sca"], j) for _, k, j in recorded}
    expected_read = {"input": {(9, psf_job)}, "official": {(9, image_job)}, "none": set()}[route]
    assert psf_reads == {(8, founder)} | expected_read         # the named input, and the one read
    ((without,),) = query(conn, "SELECT (manifest -> 'packet' ->> 'window_without_science_psf')::int"
                                " FROM jobs WHERE id = %s", (job,))
    assert without == (1 if route == "none" else 0)


def xsource(xsid: int, column: float, line: float, **columns) -> dict:
    """One xsource of the trigger's set at one-based pixel (``column``, ``line``), fitted, flags 0."""
    ra, dec = (float(v[0]) for v in wcs().all_pix2world([column], [line], 1))
    (row,) = [r for r in xsource_rows(MJD[1], 8, n=xsid) if r["xsid"] == xsid]
    return {**row, "expid": 1, "fid": 8, "pid": 601, "field": FIELD, "ra": ra, "dec": dec,
            "x": column, "y": line, "isdiffpos": True, **columns}


def external(conn, job) -> list[dict]:
    """The packet set's catalog matches, from the file its row leads to."""
    ((prefix,),) = query(conn, "SELECT manifest ->> 'prefix' FROM jobs WHERE id = %s", (job,))
    return published.read_file(prefix.rstrip("/") + "/external.parquet").to_pylist()


def reads_of(conn, job) -> list[dict]:
    """Everything the job recorded reading, from its attempt's manifest."""
    ((prefix,),) = query(conn, "SELECT manifest ->> 'prefix' FROM jobs WHERE id = %s", (job,))
    return published.reads(prefix)


def _records(conn, job) -> dict[int, dict]:
    """The packet set's records, by the xsid their diaSourceId packs."""
    ((filename,),) = query(conn, "SELECT DISTINCT filename FROM packets WHERE job = %s", (job,))
    with local_path(filename).open("rb") as stream:
        return {dia_source_pair(r["diaSourceId"])[1]: r for r in fastavro.reader(stream)}


def test_an_xsources_packet_set_is_made_from_the_xsources_their_xobjects_and_xmemberships(
        connect, tmp_path):
    """rapid_docs decision-packets-from-xsources: the triggers are the set's xmember xsources with
    flags = [associate] xsource_flags, the index names their xobjects and xsids, never the sources'
    object 100; a fitted xsource carries its fit in psfFlux, an unfitted one psfFlux and
    psfFitFlags null (rapid_docs decision-psfflux-never-aperture), both the forced aperture on
    the difference image in apFlux, never SExtractor's stored fluxap1
    (decision-trigger-forced-photometry);
    x and y are zero-based; history counts official xmemberships
    only; the source sets read are recorded as sources reads, and the run's checks pass."""
    conn = connect()
    xsources = [
        xsource(1, 50, 50, member=True, fluxfit=400.0, snrfit=40.0, flagsfit=0, rb=0.875,
                fluxap1=380.0, fluxerrap1=12.0, redchi=1.25, npixfit=49, sharpness=0.25),
        xsource(2, 20, 80, member=True, fluxfit=None, snrfit=None, flagsfit=None,
                fluxap1=60.0, fluxerrap1=10.0),
        xsource(3, 80, 20, member=True, flags=2),        # SExtractor flags: not a trigger
        xsource(4, 80, 80)]                              # in no xobject: not a trigger
    job, founder, stray, *_ = packet_job(conn, tmp_path, xsources=xsources)
    result = run_job(lambda: contextlib.closing(connect()), job, tmp_path.as_uri(), packet.run)
    assert result["published"] and result["refusal"] is None

    assert [(r["object_job"], r["aid"], r["sid"]) for r in alert_index(conn, job)] == [
        (founder, 201, 1), (founder, 202, 2)]
    assert query(conn, "SELECT count(*) FROM xsources WHERE job = %s", (founder,)) == [(3,)]   # not flags 2
    assert {a for (a,) in query(conn, "SELECT aid FROM forced WHERE job = %s", (job,))} == {201, 202}
    records = _records(conn, job)
    fitted, aperture = records[1], records[2]
    assert fitted["diaObject"]["diaObjectId"] == 201
    assert fitted["diaObject"]["nDiaSources"] == 1                 # the stray set's xmembership not counted
    source = fitted["diaSource"]
    assert (source["psfFlux"], source["psfFluxErr"], source["snr"]) == (400.0, 10.0, 40.0)
    # the forced aperture on the 400 star (unit noise), not the stored fluxap1 of 380 +- 12
    assert source["apFlux"] == pytest.approx(400.0, abs=5 * source["apFluxErr"])
    assert source["apFluxErr"] != 12.0 and source["apFlags"] == 0
    # the zero point is the L2 row's, through the source's difference image; the row names no map
    assert source["zeroPoint"] == pytest.approx(31.4) and source["pixelAreaFactor"] is None
    assert (source["x"], source["y"], source["psfFitFlags"]) == (49.0, 49.0, 0)
    assert (source["psfRChi2"], source["psfNdata"], source["sharpness"]) == (1.25, 49, 0.25)
    assert (source["psfQfit"], source["peak"], source["xErr"]) == (None, None, None)
    assert source["reliability"] == 0.875
    source = aperture["diaSource"]
    assert (source["psfFlux"], source["psfFluxErr"], source["snr"]) == (
        None, None, None)                                           # no fit: never the aperture's
    # the forced aperture on blank sky at (20, 80), not the stored fluxap1 of 60
    assert source["apFlux"] == pytest.approx(0.0, abs=5 * source["apFluxErr"])
    assert (source["psfFitFlags"], source["psfRChi2"]) == (None, 1.0)
    # the diaObject's per-filter statistics over the detections read (fid 8 is W146, F146 on the
    # wire) and its mean position from the xobject's sums; an unfitted detection has no PSF flux
    obj = fitted["diaObject"]
    assert (obj["F146PsfFluxNdata"], obj["F146PsfFluxMean"], obj["F146PsfFluxMeanErr"]) == (1, 400.0, 10.0)
    assert obj["F146PsfFluxSigma"] == 0.0 and obj["F146PsfFluxMaxSlope"] is None
    assert aperture["diaObject"]["F146PsfFluxNdata"] is None
    for record in (fitted, aperture):
        obj = record["diaObject"]
        assert obj["F184PsfFluxNdata"] is None
        assert obj["ra"] == pytest.approx(obj["ra0"], abs=1e-9) and obj["dec"] is not None
    recorded = query(conn, "SELECT product, source_job FROM job_inputs WHERE job = %s"
                           " AND kind = 'input' ORDER BY product, source_job", (job,))
    assert ("sources", founder) in recorded and ("sources", stray) not in recorded

    reader = _script("read_packets")
    assert reader.read_set(conn, job)[1] == []
    validate = _script("validate_run")
    validate._s3 = None
    assert validate.packet_set_failures(job)[0] == []
    assert len(validate.members_by_aid(job, [(founder, 201)])[(founder, 201)]) == 1


def test_the_coverage_count_is_the_official_l2_files_holding_the_object_up_to_the_trigger(
        connect, tmp_path):
    """``nCoverage`` (ZTF's ncovhist): the trigger's own L2 file and one a year before it on
    the same footprint, outside both the forced and the prv windows, count; an official L2 file
    of the field whose footprint is elsewhere, one on the footprint that is not official
    (another recipe's), and one on the footprint after the trigger (00.10: the span
    ``nDiaSources`` counts) do not. ``nDiaSources`` stays the detections."""
    conn = connect()
    job, *_ = packet_job(conn, tmp_path)
    live, other = (r[0] for r in query(conn, "SELECT id FROM runs ORDER BY id"))
    l2 = image_rows(tmp_path / "e1")["l2files"][0]
    shifted = {k: l2[k] + 0.5 for k in ("ra0", "ra1", "ra2", "ra3", "ra4")}  # half a degree east
    for run, expid, rid, extra in ((live, 2, 502, {"mjdobs": MJD[1] - 365.0}),
                                   (live, 3, 503, shifted),
                                   (other, 4, 504, {"mjdobs": MJD[1] - 2.0}),
                                   (live, 5, 505, {"mjdobs": MJD[1] + 10.0})):
        key = {"dataset": DATASET, "expid": expid, "sca": 8, "fid": 8}
        image_job = create_job(conn, run, "import", {},
                               expects=[{"product": "l2files", "key": key, "binding": None}])
        publish(conn, image_job, 1, write_attempt(tmp_path / f"l2-{expid}", {
            "l2files": [{**l2, **extra, "expid": expid, "rid": rid}]}))
    official = query(conn, "SELECT (key ->> 'expid')::int FROM official WHERE product = 'l2files'"
                           " AND closed_at IS NULL ORDER BY 1")
    assert [e for (e,) in official] == [1, 2, 3, 5]                # the other recipe's is not
    result = run_job(lambda: contextlib.closing(connect()), job, tmp_path.as_uri(), packet.run)
    assert result["published"] and result["refusal"] is None
    (record,) = _records(conn, job).values()
    assert record["diaObject"]["nCoverage"] == 2 and record["diaObject"]["nDiaSources"] == 1


def test_an_earlier_images_history_difference_gives_its_detection_and_its_forced_photometry(connect, tmp_path):
    """One object on two images. The earlier image's search is replaced by its history difference
    (``[reference.generations] rule = "doubling"``, rapidpipe.foundation.loop); the later image's packet
    then lists the earlier detection once, with the history's flux, and measures the history's files:
    nothing of the search is read."""
    conn = connect()
    job, founder, *_ = packet_job(conn, tmp_path)
    live = query(conn, "SELECT run FROM jobs WHERE id = %s", (job,))[0][0]
    image_key = {"dataset": DATASET, "expid": 2, "sca": 9, "fid": 8}
    moved = {"expid": 2, "sca": 9, "mjdobs": MJD[1] - 1.0}

    def difference(name: str, pid: int, flux: float, **more) -> int:
        write_epoch(tmp_path / name, [(50, 50, flux)], l2_stem="l2")
        rows = image_rows(tmp_path / name)
        open_now = dict(query(conn, "SELECT product, id FROM official WHERE closed_at IS NULL AND key = %s::jsonb",
                              (json.dumps(image_key),)))
        made = create_job(conn, live, "import", {}, expects=[
            {"product": p, "key": image_key, "binding": open_now.get(p)} for p in ("diffimages", "sources", *more)])
        detection = {**xsource(1, 50, 50, fluxfit=flux, snrfit=flux / 10, flagsfit=0), **moved, "pid": pid}
        result = publish(conn, made, 1, write_attempt(tmp_path / f"{name}-out", {
            **more, "diffimages": [{**rows["diffimages"][0], "expid": 2, "sca": 9, "pid": pid, "rid": 502}],
            "sources": [{**rows["sources"][0], **moved, "pid": pid}], "xsources": [detection],
            "xmemberships": [{"object_job": founder, "xaid": 201, "field": FIELD, "source_job": made,
                              "xsid": 1, "dra": 0.0, "ddec": 0.0, "flux": detection["fluxap"]}]}))
        assert result["refusal"] is None
        return made

    l2 = image_rows(tmp_path / "e1")["l2files"][0]
    search = difference("search", 602, 300.0, l2files=[{**l2, **moved, "rid": 502}])
    history = difference("history", 603, 200.0)
    assert query(conn, "SELECT job FROM diffimages_official WHERE expid = 2") == [(history,)]

    result = run_job(lambda: contextlib.closing(connect()), job, tmp_path.as_uri(), packet.run)
    assert result["published"] and result["refusal"] is None
    (record,) = _records(conn, job).values()
    assert [(dia_source_pair(s["diaSourceId"]), s["psfFlux"]) for s in record["prvDiaSources"]] == [((history, 1), 200.0)]
    assert record["diaObject"]["nDiaSources"] == 2
    forced = dict(query(conn, "SELECT pid, psf_flux FROM forced WHERE job = %s", (job,)))
    assert set(forced) == {601, 603} and forced[603] == pytest.approx(200.0, abs=40.0)
    assert search not in {r["source_job"] for r in reads_of(conn, job) if r["product"] in ("sources", "diffimages")}


def test_a_detection_carries_the_dates_of_its_own_references_frames_that_hold_it(connect, tmp_path):
    """rapid_docs decision-reference-dates: a previous detection's ``firstRefMjd`` and
    ``lastRefMjd`` are the earliest and latest of the frames, of the reference its own job named,
    whose footprint holds it: not the frame half a degree away, though it is the oldest. The
    trigger, whose import job named no reference, carries null. The reference is listed as read in the
    manifest, not in job_inputs, where the earlier detection's own difference job names it."""
    conn = connect()
    job, founder, *_ = packet_job(conn, tmp_path)
    live = query(conn, "SELECT run FROM jobs WHERE id = %s", (job,))[0][0]
    rows = image_rows(tmp_path / "e1")
    l2, reference_key = rows["l2files"][0], {"dataset": DATASET, "field": FIELD, "fid": 8}
    elsewhere = {k: l2[k] + 0.5 for k in ("ra0", "ra1", "ra2", "ra3", "ra4")}
    frames = [{**l2, "expid": 11, "rid": 511, "mjdobs": MJD[1] - 400.0},
              {**l2, "expid": 12, "rid": 512, "mjdobs": MJD[1] - 300.0},
              {**l2, **elsewhere, "expid": 13, "rid": 513, "mjdobs": MJD[1] - 500.0}]
    reference = create_job(conn, live, "reference", {})
    publish(conn, reference, 1, write_attempt(tmp_path / "reference", {
        "l2files": frames,
        "refimages": [{"rfid": 802, **reference_key, "checksum": "0" * 32,
                       "filename": (tmp_path / "e1" / "ref.fits").as_uri()}],
        "refimimages": [{"rfid": 802, "rid": f["rid"]} for f in frames]}))

    image_key = {"dataset": DATASET, "expid": 2, "sca": 9, "fid": 8}
    earlier = create_job(conn, live, "import", {},
                         inputs=[{"product": "refimages", "key": reference_key, "source_job": reference}],
                         expects=[{"product": p, "key": image_key, "binding": None}
                                  for p in ("l2files", "diffimages", "sources")])
    moved = {"expid": 2, "sca": 9, "pid": 602, "mjdobs": MJD[1] - 1.0}
    detection = {**xsource(1, 50, 50, fluxfit=300.0, snrfit=30.0, flagsfit=0), **moved}
    publish(conn, earlier, 1, write_attempt(tmp_path / "earlier", {
        "l2files": [{**l2, "expid": 2, "sca": 9, "rid": 502, "mjdobs": MJD[1] - 1.0}],
        "diffimages": [{**rows["diffimages"][0], "expid": 2, "sca": 9, "pid": 602, "rid": 502}],
        "sources": [{**rows["sources"][0], **moved}],
        "xsources": [detection],
        "xmemberships": [{"object_job": founder, "xaid": 201, "field": FIELD, "source_job": earlier,
                          "xsid": detection["xsid"], "dra": 0.0, "ddec": 0.0, "flux": detection["fluxap"]}]}))

    result = run_job(lambda: contextlib.closing(connect()), job, tmp_path.as_uri(), packet.run)
    assert result["published"] and result["refusal"] is None
    (record,) = _records(conn, job).values()
    trigger = record["diaSource"]
    assert (trigger["firstRefMjd"], trigger["lastRefMjd"]) == (None, None)
    (previous,) = record["prvDiaSources"]
    assert previous["midpointMjd"] < trigger["midpointMjd"]
    half = 30.0 / 86400.0                                           # each frame's midpoint: 60 s exposures
    assert (previous["firstRefMjd"], previous["lastRefMjd"]) == (
        pytest.approx(MJD[1] - 400.0 + half, abs=1e-9), pytest.approx(MJD[1] - 300.0 + half, abs=1e-9))
    recorded = query(conn, "SELECT source_job FROM job_inputs WHERE job = %s AND kind = 'input'"
                           " AND product = 'refimages'", (job,))
    assert recorded == [(founder,)]                                  # the named input
    assert [r["source_job"] for r in reads_of(conn, job) if r["product"] == "refimages"] == [reference]
