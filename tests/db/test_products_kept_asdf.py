"""The kept copy is the SOC's ASDF, and each label's intake converts and masks it (keep-current-asdf).

On the real record. Contracts: under a label whose image reads only the older FITS copies, an arrival
kept as ASDF is ``waiting`` with that reason and gets no intake job, by a pass or by a person's retry,
and a candidate with a newer image takes it in; the reader a label's run names and the label's note
agree, for an image gone back to as well; and from empty stores the fetch, arrivals and products passes
take one delivered file to an image masked by its label's settings, a second label masking the same
kept bytes otherwise.
"""

from __future__ import annotations

import datetime
import gzip
import hashlib
import io
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import asdf
import numpy as np
import pandas as pd
import pytest
from astropy.io import fits
from astropy.time import Time

from rapidpipe.foundation.local import run_job
from rapidpipe.stages import intake
from rapidpipe.vpo import arrivals, catalogue, fetch, products
from rapidpipe.vpo.store import Store
from tests.db import test_products_stuck as stuck
from tests.db.test_products_calibration import IMAGE, OLD_IMAGE, World, world  # noqa: F401 (world: a fixture)
from tests.db.test_products_route import IMAGE as NEW_IMAGE
from tests.db.test_products_route import route  # noqa: F401 (a fixture)
from tests.db.test_products_stuck import duty, stem  # noqa: F401 (duty: a fixture)
from tests.unit.test_intake import FLAGGED, NATIVE_NAN, write_asdf

NOW = datetime.datetime(2026, 12, 21, 12, 0, 0)


def kept_as_asdf(route, n: int) -> str:  # noqa: F811
    """Arrival ``n``, its copy the SOC's ASDF."""
    route.arrive(n)
    ((url,),) = route.sql("UPDATE arrivals SET kept_url = replace(kept_url, '.fits.gz', '.asdf') WHERE file_set = %s"
                          " RETURNING kept_url", (stem(n),))
    return url


@pytest.mark.parametrize("note", [{}, {"kept_copy": "named"}])
def test_an_asdf_under_a_label_whose_image_reads_only_fits_waits_with_the_reason_and_a_newer_image_takes_it_in(
        route, monkeypatch, note):  # noqa: F811
    from psycopg2.extras import Json
    route.sql("UPDATE processing_versions SET calibration = calibration || %s", (Json(note),))
    route.arrive(1)
    url = kept_as_asdf(route, 2)
    did = route.one_pass()
    assert [scope["file"] for _, scope in route.intakes("v1")] == [stem(1)]
    assert route.duty.states()[stem(2)] == ("waiting", products.ASDF_KEPT) and did["states"]["waiting"] == 1
    assert stuck.submitted(route.one_pass()) == 0

    monkeypatch.setenv("RAPID_SOURCE_REVISION", NEW_IMAGE[2])                # the duty runs in the newer image
    route.candidate(image="production")
    route.approve(2)
    route.one_pass()
    ((_, scope),) = route.intakes("v2")
    assert scope["file"] == stem(2) and scope["source"] == url
    route.end_jobs()
    route.move()                                                             # the closed label still says why
    assert route.sql("SELECT state, reason FROM admissions WHERE label = 'v1' AND file_set = %s", (stem(2),)) == [
        ("waiting", products.ASDF_KEPT)]


def test_a_failed_intake_of_an_asdf_is_not_repeated_under_an_image_that_reads_only_fits(route):  # noqa: F811
    route.arrive(1)
    route.one_pass()
    ((job, _),) = route.intakes("v1")
    route.sql("UPDATE arrivals SET kept_url = replace(kept_url, '.fits.gz', '.asdf')")
    route.duty.end(job, "ResponseStreamingError: Connection broken")
    route.duty.age(job)
    assert route.one_pass()["retried"] == []
    left = products.retry_run(route.record, route.planner, stuck.BOUNDS, route.duty.run_id, [job], False)
    assert left["retried"] == [] and left["left"] == [{"job": job, "why": products.ASDF_KEPT}]


def reads(world, label: str) -> tuple:  # noqa: F811
    """The reader the label's run names, and what the label's note says its image reads."""
    return world.sql("SELECT r.settings #>> '{intake,reader}', v.calibration ->> 'kept_copy' FROM processing_versions v"
                     " JOIN runs r ON r.id = v.run WHERE v.label = %s", (label,))[0]


def test_a_labels_reader_and_its_note_are_its_images_and_an_image_gone_back_to_keeps_what_it_reads(world, monkeypatch):  # noqa: F811
    world.fill()
    world.one_pass()
    assert reads(world, "keep-current-1") == ("kept", "either")
    world.candidate("older", image=OLD_IMAGE[1])                             # not known to read an ASDF
    assert reads(world, "older") == ("kept-fits", None)
    products.retire_candidate(world.record, world.planner, products.load_settings(), "older", "a test", "ben", False)
    monkeypatch.setenv("RAPID_SOURCE_REVISION", "later-code")                # the duties have moved on from the label's image
    world.candidate("copied")
    assert reads(world, "copied") == ("kept", "either")
    products.retire_candidate(world.record, world.planner, products.load_settings(), "copied", "a test", "ben", False)
    world.candidate("back", image=IMAGE[1])
    assert reads(world, "back") == ("kept", "either")


# -- the whole path, from empty stores

FILE_SET = "r0034201001001004001_0001_wfi08_f184"
FILE_DATE = "2026-12-15T05:51:56.091"
SELECTIONS = {"all": {"on": True}}


class Metadata:
    """What the object store must keep beside the bytes for the fetch duty: an object's own metadata."""

    def __init__(self, s3):
        self.s3, self.of, put, head = s3, {}, s3.put_object, s3.head_object

        def put_object(*, Bucket, Key, Metadata=None, **more):
            self.of[Bucket, Key] = Metadata or {}
            return put(Bucket=Bucket, Key=Key, **more)

        def head_object(*, Bucket, Key):
            return {**head(Bucket=Bucket, Key=Key), "Metadata": self.of.get((Bucket, Key), {}),
                    "LastModified": datetime.datetime.now(datetime.timezone.utc)}

        class Pages:
            @staticmethod
            def paginate(**which):
                return [s3.list_objects_v2(**which)]
        s3.put_object, s3.head_object, s3.get_paginator = put_object, head_object, lambda name: Pages


def delivered(tmp_path: Path) -> bytes:
    """The SOC's file as the archive serves it: a small flight-like L2, with its own name and date."""
    path, served = tmp_path / f"{FILE_SET}_cal.asdf", io.BytesIO()
    write_asdf(path, FILE_SET)
    with asdf.open(path) as af:                      # a data model stamps its own date as it saves
        af["roman"]["meta"]["file_date"] = type(af["roman"]["meta"]["file_date"])(Time(FILE_DATE))
        af.write_to(served)
    return served.getvalue()


def archive(body: bytes):
    def download(name, path):
        Path(path).write_bytes(body)
        md5 = hashlib.md5(body).hexdigest().upper()
        return {"source_bucket": "archive", "source_key": f"{name}_cal.asdf", "source_bytes": len(body), "source_etag": md5,
                "source_md5": md5, "source_stamp": FILE_DATE, "md5_ok": True}
    return download


def test_from_empty_stores_one_delivered_file_is_kept_recorded_and_masked_by_each_labels_own_settings(
        world, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(products.Pipeline, "_import_catalogs", lambda *a: None)
    monkeypatch.setattr("rapidpipe.science.catalogs.readers.CATALOG_KINDS", ())   # no star catalogue: none is read here
    monkeypatch.setattr(fetch, "_pool", lambda workers: ThreadPoolExecutor(workers))
    body = delivered(tmp_path)
    monkeypatch.setattr(fetch, "download", archive(body))
    Metadata(world.s3)
    world.fill()
    duties, kept = Store("s3://kept/vpo"), Store("s3://kept/")
    with world.connect() as conn:                    # what a catalogue pass records of the one delivery
        catalogue.Versions(conn).add(pd.DataFrame([{
            "fileSetName": FILE_SET, "filedate": pd.Timestamp("2026-12-15T05:51:57.558"), "productLevel": "1, 2, 4",
            "program": 342, "pass": 1, "optical_element": "F184", "detector": "WFI08", "exposure_type": "WFI_IMAGE",
            "exposure_start_time": pd.Timestamp("2026-12-14T10:00:00"), "first_seen": pd.Timestamp("2026-12-15T06:00:00")}]))
        conn.commit()
        record = fetch.Record(conn)
        did = fetch.run(duties, kept, SELECTIONS, False, E=catalogue.Versions(conn).read(), saved=record)
        assert did["kept"] == 1, [r["reason"] for r in record.read().values()]
    (key,) = kept.keys("l2/")
    assert key == f"l2/{FILE_SET}/20261215T055156091.asdf" and kept.get(key) == body
    with world.connect() as conn:
        assert arrivals.run(duties, arrivals.Record(conn), arrivals.load_rules(), False, NOW)["added"] == 1
        conn.commit()
    assert world.sql("SELECT mark, kept_url FROM arrivals") == [("process", f"s3://kept/{key}")]

    def image(label: str) -> tuple[np.ndarray, str]:
        """The label's intake job, run as its container runs it: the science image and the source it read."""
        did = world.one_pass()
        did = did if label == "keep-current-1" else did["candidate"]
        assert did["submitted"]["intake"] == 1, did
        ((job, run),) = world.sql("SELECT j.id, j.run FROM jobs j JOIN processing_versions v ON v.run = j.run"
                                  " WHERE v.label = %s AND j.stage = 'intake'", (label,))
        assert run_job(world.connect, job, world.planner.root, intake.run)["refusal"] is None
        ((url,),) = world.sql("SELECT l.filename FROM l2files l JOIN jobs j ON j.id = l.job WHERE j.id = %s", (job,))
        with gzip.open(url.removeprefix("file://")) as stream, fits.open(stream) as hdul:
            assert hdul[0].header["ORIGFILE"] == f"{FILE_SET}_cal.asdf"
            data = np.array(hdul["SCI"].data)
        ((scope,),) = world.sql("SELECT scope FROM jobs WHERE id = %s", (job,))
        return data, scope["source"]

    def expected(bits: int) -> set:
        return {(y, x) for y, x, dq in FLAGGED if dq & bits} | set(NATIVE_NAN)

    first, source = image("keep-current-1")
    bits = world.settings("keep-current-1")["intake"]["dq_mask_bits"]
    assert source == f"s3://kept/{key}"
    assert {tuple(p) for p in np.argwhere(np.isnan(first))} == expected(bits) != expected(4)
    world.candidate("v2", image="production", sets=["intake.dq_mask_bits=4"])
    products.approve_arrivals(world.record, world.planner, products.load_settings(), "v2", "a test", "ben", False,
                              file_sets=[FILE_SET])
    second, again = image("v2")
    assert again == source and {tuple(p) for p in np.argwhere(np.isnan(second))} == expected(4)
    assert kept.keys("l2/") == [key] and kept.get(key) == body


def test_a_pass_counts_the_images_waiting_for_a_copy_their_labels_image_can_read_apart_from_those_waiting_on_a_reference(route):  # noqa: F811
    route.arrive(1)
    kept_as_asdf(route, 2)
    route.one_pass()
    route.duty.take_in(route.intakes("v1")[0][0])
    did = route.one_pass()                               # the first image's reference is in work; the second cannot be read
    assert did["states"]["waiting"] == 2
    assert did["waiting_on"] == {"kept asdf": 1, "several copies": 0, "reference": 1}
