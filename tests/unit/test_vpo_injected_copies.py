"""The injected-copies duty and an archive that refuses: what a refused request costs, and where it shows.

A pass runs on an in-memory record and a directory store, and asks through the real download over a faked archive, its
door and its bucket. The draw itself is stood in for: each frame is on sky of its own, open but for the frames a test
says are closed (the real draw on the real record: ``tests/db/test_injected_copies.py``).
"""

from __future__ import annotations

import datetime
import email.message
import hashlib
import io
import re
import urllib.error
import urllib.request

import pandas as pd
import pytest

from rapidpipe.science.injection import catalogue
from rapidpipe.vpo import injected_copies as copies

NOW = datetime.datetime(2027, 1, 2, 12, 0, tzinfo=datetime.timezone.utc)
AGE, LIFETIME = 290, 300


class Archive:
    """The door and the bucket. ``answers`` has, by file set, how its requests go in turn: a status of the bucket, ``door``
    and a status, ``timeout``, or ``good``, which is also what follows them."""

    def __init__(self):
        self.answers: dict[str, list[str]] = {}
        self.asked: list[str] = []                       # the file set of each request at the door
        out = io.BytesIO()
        pd.DataFrame({c: [1.0] for c in ("ra", "dec", "is_extended", "kron_abmag", "fluxfrac_radius_50")}).to_parquet(out)
        self.body = out.getvalue()

    def open(self, request, timeout):
        name = re.search(r"product_name=(\w+)_cat\.parquet", request.full_url)[1]
        self.asked.append(name)
        self.next = self.answers[name].pop(0) if self.answers.get(name) else "good"
        headers = email.message.Message()
        made = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=AGE)
        headers["Location"] = (f"https://private.s3.amazonaws.com:443/{name}?X-Amz-Date={made:%Y%m%dT%H%M%SZ}"
                               f"&X-Amz-Expires={LIFETIME}&X-Amz-Signature=secret")
        code = int(self.next.removeprefix("door ")) if self.next.startswith("door ") else 307
        raise urllib.error.HTTPError(request.full_url, code, "", headers, None)

    def urlopen(self, request, timeout):
        if self.next == "timeout":
            raise TimeoutError("timed out")
        if self.next != "good":
            raise urllib.error.HTTPError(request.full_url, int(self.next), "", email.message.Message(), None)
        reply = io.BytesIO(self.body)
        reply.headers = {"x-amz-meta-content-md5": hashlib.md5(self.body).hexdigest()}
        return reply


class Duty(copies.Supply):
    """The record and the supply of one pass over ``frames``, in that order."""

    def __init__(self, root, frames: str):
        super().__init__()
        self.at, self.submitted = root, []
        self.rows = {f: {"version": "2", "file_set": f, "delivered": NOW, "kept_url": f"s3://kept/l2/{f}/1.asdf",
                         "admitted_at": NOW, "state": None, "reason": None, "changed_at": None, "sources": None, "renders": 0}
                     for f in frames}

    def versions(self):
        return ["2"]

    def owed(self):
        return list(self.rows.values())

    def sideless(self):
        return 0

    def uncounted(self):
        return []

    def near(self, row, fields):
        return []

    def write(self, row, **values):
        row.update({"reason": None, "changed_at": NOW, **values} if "state" in values else values)

    def root(self, version):
        return str(self.at)

    def frame(self, url):
        return {"stem": url.split("/")[-2]}

    def submit(self, row, catalogues):
        self.submitted.append(row["file_set"])
        return "job"

    def ended(self, ids):
        return {}

    def one_pass(self, hours: float = 0) -> dict:
        return copies.run(self, self, dry=False, now=NOW + datetime.timedelta(hours=hours))


@pytest.fixture()
def archive(monkeypatch):
    fake = Archive()
    monkeypatch.setattr(urllib.request, "build_opener", lambda *handlers: fake)
    monkeypatch.setattr(urllib.request, "urlopen", fake.urlopen)
    monkeypatch.setattr(catalogue, "fields_of", lambda frame, margin: [1])
    monkeypatch.setattr(catalogue, "outline", lambda frame: [])
    monkeypatch.setattr(catalogue, "coverage", lambda field, frame, margin, earlier: 0.0 if frame["stem"] in "xyz" else 1.0)
    monkeypatch.setattr(catalogue, "draw_field", lambda *args: [])
    return fake


def test_a_refusal_answered_at_the_second_ask_draws_the_frame_and_is_counted_on_the_line(archive, tmp_path):
    duty = Duty(tmp_path, "ab")
    archive.answers = {"a": ["403"]}
    did = duty.one_pass()
    assert archive.asked == ["a", "a", "b"] and duty.submitted == ["a", "b"]         # the second ask is the door's too
    assert (did["failing"], did["waiting"]) == ({}, 0)
    assert did["requests_failed"]["count"] == 1 and "bucket answered 403 for a" in did["requests_failed"]["reasons"][0]["reason"]


@pytest.mark.parametrize("answer, says", [
    ("403", rf"the archive's bucket answered 403 for a, its link {AGE // 10}\d s old of {LIFETIME} s$"),
    ("door 429", "the archive's door answered 429 for a$"),
    ("timeout", "timed out$")])
def test_a_frame_refused_or_not_answered_twice_is_failing_for_an_hour_with_its_reason_and_the_next_is_asked_for(
        archive, tmp_path, answer, says):
    duty = Duty(tmp_path, "ab")
    archive.answers = {"a": [answer] * 2}
    did = duty.one_pass()
    assert archive.asked == ["a", "a", "b"] and duty.submitted == ["b"]
    assert re.search(says, duty.rows["a"]["reason"]) and "secret" not in duty.rows["a"]["reason"]
    assert did["failing"] == {"count": 1, "reasons": [{"reason": duty.rows["a"]["reason"], "count": 1}]}
    assert (did["waiting"], did["requests_failed"]["count"]) == (0, 2)
    duty.one_pass(hours=0.9)
    assert len(archive.asked) == 3
    duty.one_pass(hours=1.1)
    assert archive.asked[3:] == ["a"] and duty.submitted == ["b", "a"]


def test_three_frames_in_a_row_that_failed_both_asks_end_the_passs_asking_and_no_frame_that_needs_nothing_is_lost(
        archive, tmp_path):
    duty = Duty(tmp_path, "axbcdey")
    archive.answers = {f: ["403", "timeout"] for f in "abcde"}
    did = duty.one_pass()
    assert archive.asked == list("aabbcc") and duty.submitted == ["x", "y"]
    assert (did["failing"]["count"], did["waiting"], did["requests_failed"]["count"]) == (3, 2, 6)
    assert duty.rows["d"]["state"] is None                                           # unasked: it does not rest
    archive.answers = {f: ["403"] * 2 for f in "abcde"}
    duty.rows = {f: duty.rows[f] for f in "deabc"}
    did = duty.one_pass(hours=1.1)                                                   # a and b stay failing, asked for or not
    assert archive.asked[6:] == list("ddeeaa") and (did["failing"]["count"], did["waiting"]) == (5, 0)


@pytest.mark.parametrize("answer", ["good", "door 404"])
def test_a_frame_that_is_answered_ends_the_count(archive, tmp_path, answer):
    duty = Duty(tmp_path, "abcdef")
    archive.answers = {**{f: ["403"] * 2 for f in "abde"}, "c": [answer]}
    did = duty.one_pass()
    assert archive.asked == list("aabbcddeef") and "f" in duty.submitted
    assert did["failing"]["count"] == 4


def test_a_frame_the_archive_does_not_hold_is_asked_for_once_and_waits_without_failing(archive, tmp_path):
    duty = Duty(tmp_path, "ab")
    archive.answers = {"a": ["door 404"]}
    did = duty.one_pass()
    assert archive.asked == ["a", "b"] and duty.rows["a"]["state"] == "waiting"
    assert (did["waiting"], did["failing"]) == (1, {}) and "requests_failed" not in did
