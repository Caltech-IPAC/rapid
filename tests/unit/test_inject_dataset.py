"""scripts/inject_dataset.py: an injected dataset written outside the pipeline.

Contracts: the catalog is the same for a seed and differs for another;
files before the bound are copied byte for byte and files after it
injected, under their own names; the truth table has one row per source
per injected epoch, keyed by the exposure's name, the same sources in
every epoch of a pointing, with the ePSF they were drawn with; a file's
noise seed follows the seed and the exposure's name, the same for the 18
SCAs' names and another for another exposure; a library template reaches
the injection; an
object already under the destination is skipped, never rewritten; the
dry run writes nothing; the start MJD is the file's own ``start_time``,
read from its ASDF tree without its blocks; a position the WCS inverse
folds back onto the image is neither injected nor in the truth.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np

from tests.unit.fakes3 import FakeClientError, FakeS3

_SPEC = importlib.util.spec_from_file_location(
    "inject_dataset", Path(__file__).resolve().parents[2] / "scripts" / "inject_dataset.py")
inject_dataset = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(inject_dataset)

SRC = "s3://pub/l2/"
DEST = "s3://inputs/r00342-injt/"
STEMS = [f"r00342010{p:02d}001004001_0001_wfi08_f146" for p in (1, 2, 3, 4, 5, 6)]
MJDS = {s: 61587.6 + 1.5 * i for i, s in enumerate(STEMS)}
BOUND = 61591.4


class OnceS3(FakeS3):
    """FakeS3 whose put_object honours If-None-Match: * and get_object a Range, as S3 does."""

    def get_object(self, *, Bucket, Key, **kw):
        out = super().get_object(Bucket=Bucket, Key=Key)
        if rng := kw.get("Range"):
            lo, hi = (int(v) for v in rng.removeprefix("bytes=").split("-"))
            out["Body"] = type(out["Body"])(out["Body"].read()[lo:hi + 1])
            self.ranges.append((lo, hi))
        return out

    def put_object(self, *, Bucket, Key, Body, **kw):
        if kw.get("IfNoneMatch") == "*" and (Bucket, Key) in self._objects:
            raise FakeClientError("PreconditionFailed", "exists")
        return super().put_object(Bucket=Bucket, Key=Key, Body=Body, **kw)


def fake_image(path, stem):
    shift = int(stem[8:11])                      # each pass's WCS a little different
    return inject_dataset.keyed({
        "shape": (4088, 4088), "mjd": MJDS[stem], "zp": 26.861, "context": "roman_0046.pmap",
        "to_sky": lambda x, y: (10.0 + np.asarray(x) * 1e-5, -5.0 + np.asarray(y) * 1e-5),
        "to_pixel": lambda ra, dec: ((np.asarray(ra) - 10.0) / 1e-5 + 0.01 * shift,
                                     (np.asarray(dec) + 5.0) / 1e-5)}, stem)


def fake_inject(path, list_file, out, seed, context):
    out.write_bytes(b"injected:" + Path(path).read_bytes())


def setup(tmp_path, existing=()):
    s3 = OnceS3()
    for s in STEMS:
        s3.seed("pub", f"l2/{s}_cal.asdf", f"bytes of {s}".encode())
    for s in existing:
        s3.seed("inputs", f"r00342-injt/l2/{s}_cal.asdf", b"already")
    actions, groups = inject_dataset.plan(STEMS, MJDS, BOUND)
    ctx = {"source": SRC, "dest": DEST, "source_client": s3, "dest_client": s3,
           "existing": {s + "_cal.asdf" for s in existing}, "work": str(tmp_path), "seed": 7,
           "per_image": 20, "mag_range": (21.0, 27.0), "dataset": "r00342-injt",
           "open_image": fake_image, "inject": fake_inject}
    (group,) = groups.values()
    return s3, actions, group, ctx


def test_catalog_is_deterministic_for_a_seed():
    sky = lambda x, y: (x * 1e-5, y * 1e-5)  # noqa: E731
    a = inject_dataset.draw_catalog(7, (1, 1, 8), 50, (21, 27), (4088, 4088), sky)
    b = inject_dataset.draw_catalog(7, (1, 1, 8), 50, (21, 27), (4088, 4088), sky)
    c = inject_dataset.draw_catalog(8, (1, 1, 8), 50, (21, 27), (4088, 4088), sky)
    assert a == b and a != c
    assert all(21 <= s["mag"] <= 27 for s in a)
    assert all(100 <= s["ra"] / 1e-5 <= 4087 - 100 for s in a)


def test_before_the_bound_copied_after_injected_names_kept(tmp_path):
    s3, actions, group, ctx = setup(tmp_path)
    lines, rows = inject_dataset.process_pointing(group, actions, ctx)
    for s in STEMS:
        body = s3._objects[("inputs", f"r00342-injt/l2/{s}_cal.asdf")]
        if MJDS[s] > BOUND:
            assert body == b"injected:" + f"bytes of {s}".encode()
        else:
            assert body == f"bytes of {s}".encode()
    assert {k for (b, k) in s3._objects if b == "inputs"} == {f"r00342-injt/l2/{s}_cal.asdf" for s in STEMS}
    assert sorted(line.split()[1] for line in lines) == ["copied"] * 3 + ["injected"] * 3


def test_truth_one_row_per_source_per_injected_epoch(tmp_path):
    s3, actions, group, ctx = setup(tmp_path)
    _, rows = inject_dataset.process_pointing(group, actions, ctx)
    injected = [s for s in STEMS if MJDS[s] > BOUND]
    assert len(rows) == 20 * len(injected)
    by_epoch = {}
    for r in rows:
        by_epoch.setdefault(r["exposure"], set()).add((r["src_id"], r["ra"], r["dec"], r["mag_ab"]))
    assert set(by_epoch) == {s[: -len("_wfi08_f146")] for s in injected}        # the exposure's name
    assert len({frozenset(v) for v in by_epoch.values()}) == 1      # the same sources in every epoch
    r = rows[0]
    assert np.isclose(r["dnps"], 10 ** (-0.4 * (r["mag_ab"] - 26.861)))
    assert {r["psf"] for r in rows} == {"crds"}


def test_epsf_library_reaches_the_injection_and_the_truth(tmp_path, monkeypatch):
    calls = []
    fake = type(sys)("rapid_l2_injections")
    fake.inject_variable_stars_into_l2 = lambda *a, **kw: calls.append(kw)
    monkeypatch.setitem(sys.modules, "rapid_l2_injections", fake)
    template = "s3://lib/epsf_os3_FILTER_scaSCAID.fits"
    inject_dataset.inject_file(tmp_path / "in.asdf", tmp_path / "x.list", tmp_path / "out.asdf", 1,
                               "roman_0046.pmap", epsf_library=template)
    assert calls[0]["epsf_library"] == template
    s3, actions, group, ctx = setup(tmp_path)
    _, rows = inject_dataset.process_pointing(group, actions, {**ctx, "epsf_library": template})
    assert {r["psf"] for r in rows} == {template}


def catalog_row(src_id, x, mag_ref, mag_sci, cls):
    return {"src_id": src_id, "ra": 10.0 + x * 1e-5, "dec": -5.0 + 2000 * 1e-5, "mag_ref": mag_ref,
            "mag_sci": mag_sci, "source_type": cls}


def test_catalog_injects_each_epochs_magnitude_and_carries_its_columns(tmp_path):
    catalog = [catalog_row(1, 1000, 20.5, 21.0, "star"), catalog_row(2, 2000, None, 24.0, "blank"),
               catalog_row(3, 3000, 23.5, None, "blank"), catalog_row(4, 9000, 22.0, 22.0, "star")]  # 4 off image
    s3, _, group, ctx = setup(tmp_path)
    actions, _ = inject_dataset.plan(STEMS, MJDS, BOUND, reference=True)
    lines, rows = inject_dataset.process_pointing(group, actions, {**ctx, "catalog": catalog, "extras": ("source_type",)})
    assert sorted(line.split()[1] for line in lines) == ["injected"] * 6
    for s in STEMS:
        name = inject_dataset.stem_ids(s)["name"]
        epoch = {(r["src_id"], r["mag_ab"], r["source_type"]) for r in rows if r["exposure"] == name}
        assert epoch == ({(1, 21.0, "star"), (2, 24.0, "blank")} if MJDS[s] > BOUND else
                         {(1, 20.5, "star"), (3, 23.5, "blank")})
    # a catalog with nothing for the reference's epochs leaves them byte for byte
    s3, _, group, ctx = setup(tmp_path)
    lines, _ = inject_dataset.process_pointing(group, actions, {**ctx, "catalog": catalog[1:2], "extras": ("source_type",)})
    assert sorted(line.split()[1] for line in lines) == ["copied"] * 3 + ["injected"] * 3
    assert s3._objects[("inputs", f"r00342-injt/l2/{STEMS[0]}_cal.asdf")] == f"bytes of {STEMS[0]}".encode()


def test_read_catalog_refuses_a_repeated_id_no_magnitude_and_a_truth_column(tmp_path):
    import pyarrow as pa
    import pyarrow.parquet as pq
    import pytest

    good = [catalog_row(1, 1000, 20.5, 21.0, "star"), catalog_row(2, 2000, None, 24.0, "blank")]
    pq.write_table(pa.Table.from_pylist(good), tmp_path / "ok.parquet")
    rows, extras, _ = inject_dataset.read_catalog(tmp_path / "ok.parquet")
    assert len(rows) == 2 and extras == ("source_type",)
    for name, bad in (("dup", good + [catalog_row(1, 3000, 22.0, None, "blank")]),
                      ("none", good + [catalog_row(3, 3000, None, None, "blank")]),
                      ("clash", [{**r, "mjd": 1.0} for r in good])):
        pq.write_table(pa.Table.from_pylist(bad), tmp_path / f"{name}.parquet")
        with pytest.raises(ValueError):
            inject_dataset.read_catalog(tmp_path / f"{name}.parquet")


def test_a_position_the_inverse_folds_back_onto_the_image_is_not_placed():
    def to_pixel(ra, dec):                       # a position 0.8 deg off lands where 0.8 deg nearer would
        ra = np.asarray(ra)
        return (np.where(ra > 10.5, ra - 0.8, ra) - 10.0) / 1e-5, (np.asarray(dec) + 5.0) / 1e-5
    image = inject_dataset.keyed({
        "shape": (4088, 4088), "mjd": 61590.0, "zp": 26.861, "context": "roman_0046.pmap", "to_pixel": to_pixel,
        "to_sky": lambda x, y: (10.0 + np.asarray(x) * 1e-5, -5.0 + np.asarray(y) * 1e-5)}, STEMS[0])
    catalog = [{"src_id": i, "ra": ra, "dec": -4.99, "mag_ref": None, "mag_sci": 24.0}
               for i, ra in ((1, 10.01), (2, 10.81), (3, 9.9998))]   # on, folded back, 20 px off the edge

    sources = inject_dataset.catalog_sources(catalog, "mag_sci", image)
    rows = inject_dataset.truth_rows([{**c, "mag": 24.0} for c in catalog], image, "inj")

    assert [s["src_id"] for s in sources] == [1, 3]
    assert [r["src_id"] for r in rows] == [1, 3]


def test_existing_object_skipped_not_rewritten(tmp_path):
    s3, actions, group, ctx = setup(tmp_path, existing=[STEMS[0], STEMS[4]])
    lines, rows = inject_dataset.process_pointing(group, actions, ctx)
    assert s3._objects[("inputs", f"r00342-injt/l2/{STEMS[0]}_cal.asdf")] == b"already"
    assert s3._objects[("inputs", f"r00342-injt/l2/{STEMS[4]}_cal.asdf")] == b"already"
    assert sorted(line.split()[1] for line in lines) == ["copied"] * 2 + ["injected"] * 2 + ["skipped"] * 2
    assert {r["exposure"] for r in rows} == {inject_dataset.stem_ids(s)["name"] for s in (STEMS[3], STEMS[5])}


def test_put_once_refuses_an_overwrite():
    s3 = OnceS3()
    assert inject_dataset.put_once(s3, "s3://b/k", b"one")
    assert not inject_dataset.put_once(s3, "s3://b/k", b"two")
    assert s3._objects[("b", "k")] == b"one"


def test_dry_run_writes_nothing(tmp_path, monkeypatch, capsys):
    s3 = OnceS3()
    for s in STEMS:
        s3.seed("pub", f"l2/{s}_cal.asdf", b"x")
    monkeypatch.setattr(inject_dataset, "list_stems", lambda client, root, sel: STEMS)
    monkeypatch.setattr(inject_dataset, "header_mjd", lambda client, root, s: MJDS[s])

    class Paged:
        def paginate(self, **kw):
            return [s3.list_objects_v2(**kw)]

    s3.get_paginator = lambda name: Paged()
    import boto3
    monkeypatch.setattr(boto3, "client", lambda *a, **k: s3)
    before = dict(s3._objects)
    assert inject_dataset.main(["--source-root", SRC, "--filter", "F146", "--scas", "8", "--pointings",
                                "001_0001", "--bound-mjd", str(BOUND), "--dest", DEST, "--dataset", "x",
                                "--truth", str(tmp_path / "t.parquet"), "--dry-run"]) == 0
    assert s3._objects == before and not (tmp_path / "t.parquet").exists()
    out = capsys.readouterr().out
    assert out.count(" inject mjd") == 3 and out.count(" copy mjd") == 3


def test_programs_keeps_other_programs_files_out(tmp_path, monkeypatch, capsys):
    other = [s.replace("r00342", "r01049") for s in STEMS]
    s3 = OnceS3()
    s3.get_paginator = lambda name: type("P", (), {"paginate": lambda self, **kw: [s3.list_objects_v2(**kw)]})()
    monkeypatch.setattr(inject_dataset, "list_stems", lambda client, root, sel: STEMS + other)
    monkeypatch.setattr(inject_dataset, "header_mjd", lambda client, root, s: MJDS[s.replace("r01049", "r00342")])
    import boto3
    monkeypatch.setattr(boto3, "client", lambda *a, **k: s3)
    assert inject_dataset.main(["--source-root", SRC, "--filter", "F146", "--scas", "8", "--pointings", "all",
                                "--programs", "342", "--bound-mjd", str(BOUND), "--dest", DEST, "--dataset", "x",
                                "--truth", str(tmp_path / "t.parquet"), "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert ": 6 files" in out and "r01049" not in out


def test_start_mjd_from_the_files_own_tree_not_its_blocks(tmp_path):
    import asdf
    from astropy.time import Time

    stem = "r0104901001001002001_0004_wfi02_f158"
    start = Time("2026-10-24T11:02:24.623", scale="utc")
    path = tmp_path / "f.asdf"
    asdf.AsdfFile({"roman": {"meta": {"exposure": {"start_time": start}},
                             "data": np.zeros((1024, 1024), np.float32)}}).write_to(path)
    s3 = OnceS3()
    s3.ranges = []
    s3.seed("priv", f"flight-1049/{stem}_cal.asdf", path.read_bytes())
    mjd = inject_dataset.header_mjd(s3, "s3://priv/flight-1049/", stem, chunk=64)
    assert mjd == start.mjd
    assert len(s3.ranges) > 1                                  # the tree read in pieces
    assert s3.ranges[-1][1] < path.stat().st_size // 100           # the 4 MB block never fetched


def test_a_files_noise_seed_follows_the_seed_and_the_exposures_name():
    same_exposure = STEMS[3].replace("wfi08", "wfi09")
    assert inject_dataset.file_seed(7, STEMS[3]) == inject_dataset.file_seed(7, STEMS[3])
    assert inject_dataset.file_seed(7, STEMS[3]) != inject_dataset.file_seed(8, STEMS[3])
    assert inject_dataset.file_seed(7, STEMS[3]) != inject_dataset.file_seed(7, STEMS[4])
    assert inject_dataset.file_seed(7, STEMS[3]) != inject_dataset.file_seed(7, same_exposure)   # the SCA too
