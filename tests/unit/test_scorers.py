"""rapidpipe.science.difference.scorers: the stand-in's formula, its weights' reading, and the setting's checks."""

from __future__ import annotations

import hashlib
import json
import math

import pyarrow as pa
import pytest

from rapidpipe.science.difference import scorers

#: One xsource row's columns that the stand-in reads, every value present.
ROW = {"xsid": 1, "field": 7, "flags": 0, "snrfit": 9.5, "fluxap": 5.0, "fluxap1": 10.0, "fluxap2": 14.0, "fluxap3": 18.0,
       "fluxap4": 20.0, "fluxap5": -3.0, "fluxerrap1": 2.0, "awinimage": 0.9, "bwinimage": 0.8, "fwhmimage": 2.1,
       "classstar": 0.6, "sumrat": 0.9, "sharpness": 0.5, "roundness1": -0.2, "roundness2": 0.3, "x2win": 0.7,
       "y2win": 0.6, "xywin": 0.05, "nneg": 2, "nbad": 1, "redchi": 1.4, "cfit": 0.01, "npixfit": 25, "flagsfit": 0,
       "isdiffpos": True}
#: The row's 25 values as the fit names them: a ratio is over the 3 px aperture's flux.
VALUES = {"snrfit": 9.5, "snrap1": 5.0, "fluxap_ratio": 0.5, "fluxap2_ratio": 1.4, "fluxap3_ratio": 1.8,
          "fluxap4_ratio": 2.0, "fluxap5_ratio": -0.3, "nneg": 2.0, "nbad": 1.0, "npixfit": 25.0, "flagsfit": 0.0,
          "isdiffpos": 1.0, **{k: ROW[k] for k in (
              "awinimage", "bwinimage", "fwhmimage", "classstar", "sumrat", "sharpness", "roundness1", "roundness2",
              "x2win", "y2win", "xywin", "redchi", "cfit")}}
MAY_BE_MISSING = ("snrfit", "sumrat", "sharpness", "roundness1", "roundness2", "redchi", "cfit")


def _weights() -> dict:
    """Weights of the fit's shape, each column's numbers its own."""
    columns = []
    for i, name in enumerate(VALUES):
        columns.append({"name": name, "feature": name, "indicator": False, "missing": 0.1 * i, "h": 1.0 + i,
                        "mean": 0.01 * i, "sd": 1.0 + 0.1 * i, "weight": 0.3 - 0.02 * i})
        if name in MAY_BE_MISSING:
            columns.append({"name": f"{name} missing", "feature": name, "indicator": True, "mean": 0.02, "sd": 0.5,
                            "weight": 0.2 + 0.01 * i})
    return {"intercept": -0.4, "columns": columns}


def _expected(values: dict) -> float:
    total = -0.4
    for c in _weights()["columns"]:
        v = values[c["feature"]]
        if c["indicator"]:
            u = 1.0 if v is None else 0.0
        else:
            u = 0.0 if v is None else math.asinh((v - c["missing"]) / c["h"])
        total += c["weight"] * (u - c["mean"]) / c["sd"]
    return 1 / (1 + math.exp(-total))


def test_a_row_with_every_value_scores_by_the_fits_formula():
    assert len(VALUES) == 25
    (score,) = scorers.stand_in(pa.Table.from_pylist([ROW]), _weights())
    assert score == pytest.approx(_expected(VALUES), abs=1e-12)


@pytest.mark.parametrize("name", MAY_BE_MISSING)
def test_a_missing_value_takes_the_median_and_sets_its_mark(name):
    rows = pa.Table.from_pylist([ROW, {**ROW, name: None}])
    whole, without = scorers.stand_in(rows, _weights())
    assert whole == pytest.approx(_expected(VALUES), abs=1e-12)
    assert without == pytest.approx(_expected({**VALUES, name: None}), abs=1e-12)


def test_a_ratio_that_cannot_be_formed_is_a_missing_value():
    (score,) = scorers.stand_in(pa.Table.from_pylist([{**ROW, "fluxerrap1": 0.0}]), _weights())
    assert score == pytest.approx(_expected({**VALUES, "snrap1": None}), abs=1e-12)


def test_every_xsource_gets_its_column_and_only_those_the_database_takes_a_row():
    rows = pa.Table.from_pylist([ROW, {**ROW, "xsid": 2, "flags": 2}, {**ROW, "xsid": 3, "field": 8, "cfit": None}])
    named = [scorers.Scorer("stand-in", v, {**_weights(), "intercept": i}) for v, i in (("a", 0.0), ("b", 1.0))]
    scored, kept = scorers.score_rows(rows, named, 0)
    assert scored.column_names == rows.column_names + ["stand-in/a", "stand-in/b"]
    a, b = (scored.column(s.column).to_pylist() for s in named)
    assert kept.to_pylist() == [
        {"xsid": x, "field": f, "scorer": "stand-in", "version": v, "score": values[i]}
        for v, values in (("a", a), ("b", b)) for i, x, f in ((0, 1, 7), (2, 3, 8))]


def _settings(*entries) -> dict:
    return {"scorers": list(entries), "rubrat": {"model_bucket_parameter": "unread"}}


def test_the_weights_are_read_beside_the_model_and_checked(tmp_path, monkeypatch):
    monkeypatch.setenv("RAPIDPIPE_MODEL_BUCKET", "models")
    text = json.dumps(_weights())
    files = {"s3://models/stand-in/v1/weights.json": text,
             "s3://models/stand-in/v1/SHA256SUMS": f"{hashlib.sha256(text.encode()).hexdigest()}  weights.json\n"}

    def get(url):
        path = tmp_path / url.rsplit("/", 1)[-1]
        path.write_text(files[url])
        return path

    entry = {"name": "stand-in", "version": "v1"}
    assert scorers.fetch(_settings(entry), get) == [scorers.Scorer("stand-in", "v1", _weights())]
    files["s3://models/stand-in/v1/weights.json"] = text + " "
    with pytest.raises(ValueError, match="weights.json: sha256"):
        scorers.fetch(_settings(entry), get)


@pytest.mark.parametrize("settings", [{}, _settings()])
def test_a_run_that_names_no_scorer_reads_nothing(settings):
    def get(url):
        raise AssertionError(f"read {url}")

    assert scorers.fetch(settings, get) == []


@pytest.mark.parametrize("entries, message", [
    ("stand-in", "must be a list"),
    (["stand-in"], "is not a name, a version"),
    ([{"name": "stand-in"}], "is not a name, a version"),
    ([{"name": "other", "version": "v1"}], "'other' is not one of stand-in"),
    ([{"name": "stand-in", "version": "a/b"}], "is not a version"),
    ([{"name": "stand-in", "version": "v1", "threshold": "0.5"}], "must be a number"),
    ([{"name": "stand-in", "version": "v1"}, {"name": "stand-in", "version": "v1", "threshold": 0.5}], "twice"),
])
def test_a_scorer_the_stage_cannot_run_is_refused(entries, message):
    with pytest.raises(ValueError, match=message):
        scorers.named({"scorers": entries})
