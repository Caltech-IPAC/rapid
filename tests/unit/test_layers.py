"""Tests for rapidpipe.foundation.layers: the three layers a run's body is resolved from."""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from pathlib import Path

import pytest

from rapidpipe.foundation.layers import LayerError, body_hash, override, parse_set, resolve, to_toml

SETTINGS = Path(__file__).resolve().parents[2] / "rapidpipe" / "settings"
SHIPPED = SETTINGS / "base.toml"
HLWAS = SETTINGS / "datasets" / "hlwas-r00342.toml"


def _toml(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text)
    return path


@pytest.fixture()
def base(tmp_path):
    return _toml(tmp_path, "base.toml", "[a]\nx = 1\ny = [1, 2]\n[a.b]\nz = 'dev'\n"
                                        "[intake]\nunsigned = false\n"
                                        "[reference.selection]\nmin_frames = 2\n")


def test_layers_apply_low_to_high_and_tables_merge_key_by_key(tmp_path, base):
    overlay = _toml(tmp_path, "ds.toml", "[a]\nx = 2\n[a.b]\nz = 'ds'\n")
    body, _ = resolve(base, overlay, ["a.x=3", "a.y=[9]"])
    assert body["a"] == {"x": 3, "y": [9], "b": {"z": "ds"}}
    assert body["intake"] == {"unsigned": False}


def test_a_later_set_replaces_an_earlier_one(base):
    body, _ = resolve(base, None, ["a.x=5", "a.x=6"])
    assert body["a"]["x"] == 6


@pytest.mark.parametrize("text, value", [
    ("a.x=61591.4056", 61591.4056), ("a.x=7", 7), ("a.x=true", True),
    ('a.x="s3://bucket/prefix/"', "s3://bucket/prefix/"), ("a.x=[1, 2]", [1, 2]),
])
def test_set_values_are_toml_typed(text, value):
    assert parse_set(text) == (("a", "x"), value)
    assert type(parse_set(text)[1]) is type(value)


@pytest.mark.parametrize("text", ["a.x=s3://unquoted", "ax=1", "a.x", ".x=1"])
def test_a_malformed_set_is_refused(text):
    with pytest.raises(LayerError, match="--set"):
        parse_set(text)


def test_an_overlay_key_the_base_lacks_is_refused_by_name(tmp_path, base):
    overlay = _toml(tmp_path, "ds.toml", "[intake]\nunsinged = true\n")
    with pytest.raises(LayerError, match="'intake.unsinged'"):
        resolve(base, overlay)


def test_a_set_key_the_base_lacks_is_refused_by_name(base):
    with pytest.raises(LayerError, match="'a.b.w'"):
        resolve(base, None, ["a.b.w=1"])


def test_a_value_may_not_replace_a_table(base):
    with pytest.raises(LayerError, match="changes shape"):
        resolve(base, None, ["a.b=1"])


def test_the_documented_optional_keys_may_be_added(base):
    body, _ = resolve(base, None, ['intake.source_root="s3://b/l2/"',
                                   "reference.selection.before_mjd=61591.4056"])
    assert body["intake"]["source_root"] == "s3://b/l2/"
    assert body["reference"]["selection"] == {"min_frames": 2, "before_mjd": 61591.4056}


def test_a_stored_body_is_changed_only_by_the_keys_named_and_its_record_says_so(base):
    body, record = resolve(base, None, ["a.x=5"])
    shipped = {"a": {"x": 0}, "new": {"key": 0}}
    changed, now = override(body, record, ["a.x=6", "new.key=1"], shipped)
    assert changed == {**body, "a": {**body["a"], "x": 6}, "new": {"key": 1}}
    assert now["layers"][:-1] == record["layers"] and now["layers"][-1]["sets"] == ["a.x=6", "new.key=1"]
    assert now["settings_hash"] == body_hash(changed)
    with pytest.raises(LayerError, match="a.nothing"):
        override(body, record, ["a.nothing=1"], shipped)


def test_a_key_the_stored_body_has_and_the_shipped_base_lacks_is_refused(base):
    body, record = resolve(base, None, ["a.x=5"])
    assert "x" in body["a"]
    with pytest.raises(LayerError, match="a.x"):
        override(body, record, ["a.x=6"], {"a": {"y": 0}})


def test_the_record_names_and_hashes_each_layer_given(tmp_path, base):
    overlay = _toml(tmp_path, "ds.toml", "[a]\nx = 2\n")
    sets = ["a.x=3", "intake.unsigned=true"]
    body, record = resolve(base, overlay, sets)
    assert record == {
        "settings_hash": body_hash(body),
        "layers": [
            {"layer": "base", "name": "base.toml",
             "sha256": hashlib.sha256(base.read_bytes()).hexdigest()},
            {"layer": "overlay", "name": "ds.toml",
             "sha256": hashlib.sha256(overlay.read_bytes()).hexdigest()},
            {"layer": "set", "sets": sets,
             "sha256": hashlib.sha256("\n".join(sets).encode()).hexdigest()},
        ]}
    assert [layer["layer"] for layer in resolve(base)[1]["layers"]] == ["base"]


def test_the_body_hash_ignores_key_order():
    assert body_hash({"a": 1, "b": {"c": 2, "d": 3}}) == body_hash({"b": {"d": 3, "c": 2}, "a": 1})


def test_a_json_base_is_a_stored_body_taken_whole(tmp_path):
    full = tmp_path / "full.json"
    full.write_text(json.dumps({"a": {"x": 1}, "intake": {"source_root": "s3://b/"}}))
    body, record = resolve(full)
    assert body == {"a": {"x": 1}, "intake": {"source_root": "s3://b/"}}
    assert record["layers"][0]["name"] == "full.json"


def test_the_hlwas_overlay_resolves_to_the_hand_built_body():
    """Shipped defaults + the HLWAS overlay + the per-run --sets equals the base with these keys
    set by hand, hash included: the two intake keys, the reference bound, the DQ mask, the WCS
    translation, the HLWAS program id, and no sources records, ZOGY or naive subtraction."""
    root, bound = "s3://bucket/r00342/l2/", 61591.4056
    hand_built = tomllib.loads(SHIPPED.read_text())
    hand_built["intake"].update(source_root=root, unsigned=True, dq_mask_bits=34671617,
                                crpix_shift=[0.12, -0.99], program_id=-4)
    hand_built["difference"]["skip_loading_sources_records"] = True
    hand_built["difference"]["zogy"]["run_zogy"] = False
    hand_built["difference"]["naive_diffimage"]["naive_diffimage_flag"] = False
    hand_built["reference"]["selection"]["before_mjd"] = bound
    body, record = resolve(SHIPPED, HLWAS, [f'intake.source_root="{root}"',
                                            f"reference.selection.before_mjd={bound}"])
    assert body == hand_built
    assert record["settings_hash"] == body_hash(hand_built)


@pytest.mark.parametrize("path", sorted([*(SETTINGS / "datasets").glob("*.toml"), *(SETTINGS / "recipes").glob("*.toml")]),
                         ids=lambda p: f"{p.parent.name}/{p.name}")
def test_every_dataset_overlay_and_recipe_resolves_and_holds_only_keys_that_differ_from_the_base(path):
    resolve(SHIPPED, path)  # a key the base lacks is refused
    base, overlay = tomllib.loads(SHIPPED.read_text()), tomllib.loads(path.read_text())

    def differing(upper, lower):
        for key, value in upper.items():
            if isinstance(value, dict):
                differing(value, lower[key])
            else:
                assert lower[key] != value, f"{key} repeats the base's value"

    differing(overlay, base)


FLIGHT = SETTINGS / "datasets" / "flight.toml"
FLIGHT_DIFFERENCE = {("sci_image", "repair_extreme_artifact_pixels"): False,
                     ("sfft", "crossconv_flag"): False,
                     ("gainmatch", "magrefthresmin"): 10.0,
                     ("gainmatch", "magrefthresmax"): 30.0,
                     ("gainmatch", "refmagkeep"): 30.0,
                     ("psfcat_diffimage", "sharphi"): 1.8}


def test_the_flight_overlay_carries_commissionings_difference_values():
    """Flight 1049's resolved body holds the flight difference values and crossconv_flag false."""
    body, _ = resolve(SHIPPED, FLIGHT)
    for (table, key), value in FLIGHT_DIFFERENCE.items():
        assert body["difference"][table][key] == value, f"{table}.{key}"


@pytest.mark.parametrize("path", sorted(p for p in (SETTINGS / "datasets").glob("*.toml") if p != FLIGHT),
                         ids=lambda p: p.name)
def test_the_base_and_the_sim_overlays_keep_devs_difference_values(path):
    """A sim overlay resolves the flight keys to its own value where it sets one, else the base's."""
    base = tomllib.loads(SHIPPED.read_text())["difference"]
    own = tomllib.loads(path.read_text()).get("difference", {})
    body, _ = resolve(SHIPPED, path)
    for table, key in FLIGHT_DIFFERENCE:
        expected = own.get(table, {}).get(key, base[table][key])
        assert body["difference"][table][key] == expected, f"{table}.{key}"


#: Keys the base does not have that a stored body may hold, at the values stored bodies hold.
REMOVED = {
    "packet.edge_pixels": 2,
    "reference.paths.rapid_sw": "/code",
    "reference.awaicgen.awaicgen_pixelscale_factor": 1.0,
    "reference.awaicgen.awaicgen_mos_cellsize_factor": 0.5,
    "reference.awaicgen.awaicgen_drizzle_factor": 1.0,
    "reference.awaicgen.awaicgen_unc_sigfigs_retained": 1,
    "reference.awaicgen.awaicgen_debug": 0,
    "reference.awaicgen.awaicgen_verbose": 1,
    "reference.fake_sources.inject_fake_sources_flag": False,
    "difference.paths.rapid_sw": "/code",
    "difference.sfft.run_sfft": True,
    "difference.psfcat_diffimage.output_naive_psfcat_filename": "naive_diffimage_masked_psfcat.txt",
    "difference.psfcat_diffimage.output_naive_psfcat_finder_filename": "naive_diffimage_masked_psfcat_finder.txt",
    "difference.psfcat_diffimage.output_naive_psfcat_residual_filename": "naive_diffimage_masked_psfcat_residual.fits",
    "difference.fake_sources.inject_fake_sources_flag": False,
}
#: Two more the base does not have, which a stored body may hold from a run's own overlay or --set.
NEVER_SHIPPED = {"difference.diff_flavor": "sfft", "packet.alert_catalog": "xsources"}


def _with(body, keys):
    """A copy of ``body`` holding ``keys`` (dotted path to value) too."""
    body = json.loads(json.dumps(body))
    for dotted, value in keys.items():
        *tables, key = dotted.split(".")
        table = body
        for name in tables:
            table = table.setdefault(name, {})
        table[key] = value
    return body


@pytest.mark.parametrize("removed", [{}, REMOVED, {**REMOVED, **NEVER_SHIPPED}], ids=["without", "with", "older"])
def test_a_stored_body_is_accepted_with_and_without_the_keys_the_base_no_longer_has(tmp_path, removed):
    """It resolves, passes the stages' settings checks, and is copied to a candidate label with a --set
    of a key the base has, keeping what it held."""
    from rapidpipe.stages import difference, reference

    shipped = tomllib.loads(SHIPPED.read_text())
    stored = _with(shipped, removed)
    path = tmp_path / "stored.json"
    path.write_text(json.dumps(stored))
    body, record = resolve(path)
    assert body == stored
    difference.check_settings(body["difference"])
    reference.check_settings(body["reference"])
    copied, _ = override(body, record, ["packet.max_alerts=7"], shipped)
    assert copied == _with(stored, {"packet.max_alerts": 7})


@pytest.mark.parametrize("dotted, value", [*REMOVED.items(), *NEVER_SHIPPED.items()])
def test_an_overlay_or_set_naming_a_removed_key_is_refused_as_any_unknown_key(tmp_path, dotted, value):
    table, key = dotted.rsplit(".", 1)
    overlay = _toml(tmp_path, "ds.toml", f"[{table}]\n{key} = {json.dumps(value)}\n")
    with pytest.raises(LayerError, match="unknown settings key"):
        resolve(SHIPPED, overlay)
    with pytest.raises(LayerError, match="unknown settings key"):
        resolve(SHIPPED, None, [f"{dotted}={json.dumps(value)}"])
    with pytest.raises(LayerError, match="unknown settings key"):
        override(_with(tomllib.loads(SHIPPED.read_text()), REMOVED), None, [f"{dotted}={json.dumps(value)}"],
                 tomllib.loads(SHIPPED.read_text()))


def test_flight_masks_saturated_the_soc_simulations_do_not_and_the_lite_readers_mask_nothing():
    """SATURATED is masked on flight's real cores and left on the SOC simulations, which flag every bright
    star's core; a reader without a usable DQ plane refuses a nonzero mask."""
    from roman_datamodels.dqflags import pixel

    for path in sorted((SETTINGS / "datasets").glob("*.toml")):
        intake = resolve(SHIPPED, path)[0]["intake"]
        saturated = bool(intake["dq_mask_bits"] & int(pixel.SATURATED))
        assert saturated == (path == FLIGHT), path.name
        if intake["reader"] in ("socsims-lite", "rimtimsim"):
            assert intake["dq_mask_bits"] == 0, path.name
    for path in (HLWAS, SETTINGS / "datasets" / "gbtds-r00340.toml"):
        assert resolve(SHIPPED, path)[0]["intake"]["dq_mask_bits"], path.name


@pytest.mark.parametrize("path", [SHIPPED, *sorted((SETTINGS / "datasets").glob("*.toml")),
                                  *sorted((SETTINGS / "recipes").glob("*.toml"))], ids=lambda p: f"{p.parent.name}/{p.name}")
def test_every_nonzero_dq_mask_is_decimal_under_a_comment_that_sums_its_named_flags(path):
    from roman_datamodels.dqflags import pixel

    lines = path.read_text().splitlines()
    for i, line in enumerate(lines):
        match = re.fullmatch(r"dq_mask_bits = (\S+)", line)
        if not match or match.group(1) == "0":
            continue
        assert match.group(1).isdigit(), f"{path.name}: {line} is not decimal"
        terms = re.findall(r"([A-Z_]+) (\d+)", lines[i - 1])
        assert lines[i - 1] == "# " + " + ".join(f"{name} {value}" for name, value in terms), lines[i - 1]
        assert all(int(value) == int(pixel[name]) for name, value in terms), lines[i - 1]
        assert sum(int(value) for _, value in terms) == int(match.group(1))


def test_flight_scales_reference_inputs_by_the_on_orbit_nominal_zptmag_and_the_base_does_not():
    """The on-orbit table and the flag that scales by it: on for flight, off in the base (the sims)."""
    from rapidpipe.products.filters import ROMAN_TO_RAPID_FILTER_NAMES

    base, _ = resolve(SHIPPED)
    flight, _ = resolve(SHIPPED, SETTINGS / "datasets" / "flight.toml")
    assert base["reference"]["awaicgen"]["use_nominal_zptmag"] is False
    assert flight["reference"]["awaicgen"]["use_nominal_zptmag"] is True
    assert flight["intake"]["nominal_zptmag"] == {
        "F062": 26.04, "F087": 25.73, "F106": 25.78, "F129": 25.77,
        "F146": 27.01, "F158": 25.80, "F184": 25.34, "F213": 25.29}
    for body in (base, flight):
        assert set(body["intake"]["nominal_zptmag"]) == set(ROMAN_TO_RAPID_FILTER_NAMES)


@pytest.mark.parametrize("overlay", [None, *sorted((SETTINGS / "datasets").glob("*.toml"))],
                         ids=lambda p: p.name if p else "base")
def test_a_stored_body_written_as_toml_resolves_to_the_same_body_and_hash(tmp_path, overlay):
    """``run show --toml``'s contract: the file is a base ``run create --settings`` reads to the stored body."""
    body, record = resolve(SHIPPED, overlay, ['intake.source_root="s3://bucket/l2/"',
                                              "reference.selection.before_mjd=61591.0"])
    stored = json.loads(json.dumps(body))                 # as the database returns it
    again, written = resolve(_toml(tmp_path, "run.toml", to_toml(stored)))
    assert again == body and written["settings_hash"] == record["settings_hash"]


def test_toml_holds_every_value_a_body_can_and_refuses_a_null_naming_its_key():
    body = {"plain": {"text": 'a "quoted"\\ line\nand a tab\t, ünïcode', "whole": 61591.0, "small": 1e-05,
                      "count": -3, "on": True, "nested": [[1, 2], [3.5]], "rows": [{"a": 1}, {"b": "x"}],
                      "empty": [], "a key.with dots": 1, "deep": {"er": {}}}}
    assert tomllib.loads(to_toml(body)) == body
    with pytest.raises(LayerError, match="plain.missing"):
        to_toml({"plain": {"missing": None}})
def test_precomputed_without_a_reference_psf_set_is_refused():
    """A run whose difference job would read a set names it."""
    with pytest.raises(LayerError, match="needs a reference_psf_set"):
        resolve(SHIPPED, None, ['difference.reference_psf="precomputed"'])
    body, _ = resolve(SHIPPED, None, ['difference.reference_psf="precomputed"',
                                      'difference.reference_psf_set="1043_20260928"'])
    assert body["difference"]["reference_psf_set"] == "1043_20260928"
    flight, _ = resolve(SHIPPED, FLIGHT)
    assert (flight["difference"]["reference_psf"], flight["difference"]["reference_psf_set"]) == (
        "precomputed", "1043_20260928")
    with pytest.raises(LayerError, match="needs a reference_psf_set"):
        resolve(SHIPPED, FLIGHT, ['difference.reference_psf_set=""'])


COVERAGE = 'reference.selection.selection_type="coverage"'
DOUBLING = 'reference.generations.rule="doubling"'


def test_a_replay_step_is_a_number_of_days_and_needs_the_rule_doubling():
    assert resolve(SHIPPED)[0]["reference"]["generations"] == {"rule": "once", "replay_step_days": 0.0,
                                                                  "history_needs_another_pass": False,
                                                                  "injected_at_second_pass": False, "replay_areas": False}
    body, _ = resolve(SHIPPED, None, [COVERAGE, DOUBLING, "reference.generations.replay_step_days=1.0"])
    assert body["reference"]["generations"] == {"rule": "doubling", "replay_step_days": 1.0, "history_needs_another_pass": False,
                                               "injected_at_second_pass": False, "replay_areas": False}
    with pytest.raises(LayerError, match="replay_step_days needs rule"):
        resolve(SHIPPED, None, ["reference.generations.replay_step_days=1.0"])
    for bad in ("-1.0", '"1"', "true", "inf", "nan"):
        with pytest.raises(LayerError, match="not a number of days"):
            resolve(SHIPPED, None, [COVERAGE, DOUBLING, f"reference.generations.replay_step_days={bad}"])


def test_a_clock_for_each_area_is_off_and_needs_a_replay():
    areas, step = "reference.generations.replay_areas", "reference.generations.replay_step_days"
    body, _ = resolve(SHIPPED, None, [COVERAGE, DOUBLING, f"{step}=1.0", f"{areas}=true"])
    assert body["reference"]["generations"]["replay_areas"] is True
    for sets in ([COVERAGE, DOUBLING], [COVERAGE, DOUBLING, f"{step}=0.0"]):
        with pytest.raises(LayerError, match="replay_areas needs a replay_step_days above 0"):
            resolve(SHIPPED, None, [*sets, f"{areas}=true"])
    with pytest.raises(LayerError, match="replay_areas needs rule"):
        resolve(SHIPPED, None, [f"{areas}=true"])
    with pytest.raises(LayerError, match="replay_areas 1 is not true or false"):
        resolve(SHIPPED, None, [COVERAGE, DOUBLING, f"{step}=1.0", f"{areas}=1"])


def test_the_late_injected_side_is_off_and_needs_the_rule_doubling():
    late = "reference.generations.injected_at_second_pass"
    body, _ = resolve(SHIPPED, None, [COVERAGE, DOUBLING, f"{late}=true"])
    assert body["reference"]["generations"]["injected_at_second_pass"] is True
    with pytest.raises(LayerError, match="injected_at_second_pass needs rule"):
        resolve(SHIPPED, None, [f"{late}=true"])
    with pytest.raises(LayerError, match="not true or false"):
        resolve(SHIPPED, None, [COVERAGE, DOUBLING, f"{late}=1"])


def test_the_history_rule_and_the_coverage_floor_are_off_and_need_the_rule_doubling():
    another, floor = "reference.generations.history_needs_another_pass", "difference.reference_covered_fraction_min"
    shipped, _ = resolve(SHIPPED)
    assert shipped["reference"]["generations"]["history_needs_another_pass"] is False
    assert shipped["difference"]["reference_covered_fraction_min"] == 0.0
    body, _ = resolve(SHIPPED, None, [COVERAGE, DOUBLING, f"{another}=true", f"{floor}=0.5"])
    assert body["reference"]["generations"]["history_needs_another_pass"] is True
    assert body["difference"]["reference_covered_fraction_min"] == 0.5
    for text in (f"{another}=true", f"{floor}=0.5"):
        with pytest.raises(LayerError, match="needs .*rule = .doubling"):
            resolve(SHIPPED, None, [text])
    for text, what in ((f"{another}=1", "not true or false"), (f"{floor}=1.5", "not a fraction"), (f"{floor}=true", "not a fraction")):
        with pytest.raises(LayerError, match=what):
            resolve(SHIPPED, None, [COVERAGE, DOUBLING, text])
