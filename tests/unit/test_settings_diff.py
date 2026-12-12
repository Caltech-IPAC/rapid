"""Tests for ``rapidpipe run diff``: the keys on which two settings bodies differ, and its exit status."""

from __future__ import annotations

import contextlib

import pytest

from rapidpipe.cli import main as cli
from rapidpipe.foundation.layers import differences

BODY = {"intake": {"unsigned": False, "crpix_shift": [0.0, 0.0]}, "reference": {"selection": {"min_frames": 2}}}


def _with(**changes):
    body = {"intake": dict(BODY["intake"]), "reference": {"selection": dict(BODY["reference"]["selection"])}}
    for dotted, value in changes.items():
        *tables, key = dotted.split("__")
        here = body
        for table in tables:
            here = here[table]
        if value is None:
            del here[key]
        else:
            here[key] = value
    return body


def test_equal_bodies_differ_on_no_key():
    assert differences(BODY, _with()) == []


def test_a_key_added_is_one_line_absent_on_the_left():
    assert differences(BODY, _with(intake__source_root="s3://b/l2/")) == ['intake.source_root: (absent) -> "s3://b/l2/"']


def test_a_key_removed_is_one_line_absent_on_the_right():
    assert differences(BODY, _with(reference__selection__min_frames=None)) == [
        "reference.selection.min_frames: 2 -> (absent)"]


def test_a_value_changed_is_one_line_per_key_and_a_list_is_one_value():
    assert differences(BODY, _with(intake__unsigned=True, intake__crpix_shift=[0.12, -0.99])) == [
        "intake.crpix_shift: [0.0, 0.0] -> [0.12, -0.99]", "intake.unsigned: false -> true"]


def test_values_equal_in_python_but_not_in_json_differ():
    assert differences({"a": {"x": 1}}, {"a": {"x": 1.0}}) == ["a.x: 1 -> 1.0"]
    assert differences({"a": {"x": 1}}, {"a": {"x": True}}) == ["a.x: 1 -> true"]


class _Runs:
    def __init__(self, bodies):
        self.bodies = bodies

    def __call__(self, conn, run):
        return {"settings": self.bodies[run]}


@pytest.fixture()
def runs(monkeypatch):
    monkeypatch.setattr(cli, "connect", lambda **_kw: contextlib.nullcontext(None))
    stored = _Runs({1: BODY, 2: _with(), 3: _with(intake__unsigned=True)})
    monkeypatch.setattr(cli.foundation, "run_show", stored)
    return stored


def test_the_verb_exits_0_with_no_output_when_two_runs_agree(runs, capsys):
    assert cli.main(["run", "diff", "1", "2"]) == 0
    assert capsys.readouterr().out == ""


def test_the_verb_prints_each_differing_key_and_exits_1(runs, capsys):
    assert cli.main(["run", "diff", "1", "3"]) == 1
    assert capsys.readouterr().out == "intake.unsigned: false -> true\n"


def test_the_verb_compares_a_run_with_the_body_run_create_would_resolve(runs, tmp_path, capsys):
    base = tmp_path / "base.toml"
    base.write_text("[intake]\nunsigned = false\ncrpix_shift = [0.0, 0.0]\n[reference.selection]\nmin_frames = 2\n")
    recipe = tmp_path / "recipe.toml"
    recipe.write_text("[intake]\nunsigned = true\n")
    assert cli.main(["run", "diff", "3", "--settings", str(base), "--overlay", str(recipe)]) == 0
    assert cli.main(["run", "diff", "1", "--settings", str(base), "--overlay", str(recipe),
                     "--set", "reference.selection.min_frames=3"]) == 1
    assert capsys.readouterr().out == ("intake.unsigned: false -> true\n"
                                       "reference.selection.min_frames: 2 -> 3\n")


def test_the_verb_refuses_another_run_and_layers_together(runs):
    assert cli.main(["run", "diff", "1", "2", "--set", "intake.unsigned=true"]) == 64
