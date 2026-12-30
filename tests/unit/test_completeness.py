"""scripts/completeness.py: a truth read, keyed by the run's ids and moved to the pipeline's positions.

Contracts: a truth written with exposure names is matched to the run's ids through the dataset's exposure_ids,
and one written with packed ids through the legacy mapping; a file of each kind read together each keeps its
ids; a packed id that names two of the dataset's exposures is refused, naming both; the catalogue is told from
the truth beside it; the shift through the corrected WCS moves the truth by the translation.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

_SPEC = importlib.util.spec_from_file_location(
    "completeness", Path(__file__).resolve().parents[2] / "scripts" / "completeness.py")
completeness = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(completeness)

PX = 0.11 / 3600.0       # degrees per pixel


def truth_frame(n_epochs=1, key="expid"):
    """Three sources per epoch; the epoch keyed by ``expid`` (the run's id 4001 + e, a truth already mapped)
    or by ``exposure`` (the name of pass 4 + e, a truth as inject_dataset.py writes it)."""
    rows = []
    for e in range(n_epochs):
        for i, (x, y, mag) in enumerate([(100.0, 100.0, 21.2), (300.0, 200.0, 24.1), (500.0, 900.0, 26.6)]):
            rows.append({"src_id": i, "x": x, "y": y, "ra": 10.0 + x * PX, "dec": y * PX, "mag_ab": mag,
                         "dnps": 10 ** (-0.4 * (mag - 26.861)), "zp": 26.861, "sca": 8, "mjd": 61592.0 + e,
                         **({"expid": 4001 + e} if key == "expid" else {"exposure": NAMES[e]})})
    return pd.DataFrame(rows)


#: The names of pass 4 and pass 5, observation 4, visit 1, exposure 1 of r00342, and the run's ids for them.
NAMES = ["r0034201004001004001_0001", "r0034201005001004001_0001"]
IDS = {NAMES[0]: 4001, NAMES[1]: 4002}
#: The packed ids of those two exposures, as a truth written with packed ids names them.
PACKED = {NAMES[0]: 4040101, NAMES[1]: 5040101}


def test_shift_moves_the_truth_by_the_translation():
    truth = truth_frame(key="exposure")
    moved = completeness.corrected_positions(truth, (0.12, -0.99))
    assert np.allclose((moved["ra"] - truth["ra"]) / PX, -0.12, atol=1e-6)
    assert np.allclose((moved["dec"] - truth["dec"]) / PX, 0.99, atol=1e-6)


def test_a_truth_with_names_and_one_with_packed_ids_match_the_run_s_ids():
    named = completeness.truth_ids(truth_frame(2, key="exposure"), IDS)
    assert named["expid"].tolist() == [4001] * 3 + [4002] * 3 and named["exposure"].tolist()[0] == NAMES[0]
    legacy = truth_frame(2, key="exposure").drop(columns="exposure")
    legacy["expid"] = [PACKED[n] for n in [NAMES[0]] * 3 + [NAMES[1]] * 3]
    assert completeness.truth_ids(legacy, IDS)["expid"].tolist() == named["expid"].tolist()
    # A name the dataset has no id for keeps none, never one by guess.
    stranger = completeness.truth_ids(pd.DataFrame({"exposure": ["r0034201009001004001_0001"], "sca": [8]}), IDS)
    assert stranger["expid"].isna().all()


def test_a_packed_id_file_read_beside_a_named_file_keeps_its_ids(tmp_path):
    named = truth_frame(2, key="exposure")
    legacy = named[named["exposure"] == NAMES[0]].drop(columns="exposure").assign(expid=PACKED[NAMES[0]])
    legacy.to_parquet(tmp_path / "legacy.parquet")
    named[named["exposure"] == NAMES[1]].to_parquet(tmp_path / "named.parquet")
    truth, none = completeness.read_truth([tmp_path / "legacy.parquet", tmp_path / "named.parquet"], IDS)
    assert truth["expid"].tolist() == [4001] * 3 + [4002] * 3 and none is None


def test_the_catalogue_is_told_from_the_truth_beside_it(tmp_path):
    truth_frame(key="exposure").to_parquet(tmp_path / "truth.parquet")
    pd.DataFrame({"src_id": [0, 1, 2], "mag": 23.0}).to_parquet(tmp_path / "catalogue.parquet")
    files = [tmp_path / "catalogue.parquet", tmp_path / "truth.parquet"]
    truth, catalogue = completeness.read_truth(files, IDS)
    assert len(truth) == 3 and catalogue["mag"].tolist() == [23.0] * 3
    with pytest.raises(ValueError, match="2 catalogues"):
        completeness.read_truth([*files, files[0]], IDS)


def test_a_packed_id_that_names_two_exposures_of_the_dataset_is_refused_naming_both():
    plans = {"r0104301001001001001_0001": 11, "r0104302001001001001_0001": 12, NAMES[0]: 4001}
    assert completeness.legacy_ids(plans, {4040101}) == {4040101: 4001}      # the clash is not asked for
    with pytest.raises(ValueError, match="r0104301001001001001_0001, r0104302001001001001_0001"):
        completeness.legacy_ids(plans, {1010101, 4040101})
    assert completeness.legacy_ids(plans, {7070707}) == {}                  # no exposure packs to it


def test_a_packed_id_two_names_pack_to_names_the_exposure_stored_under_that_very_id():
    """An exposure stored before the serial kept its packed id; a later name packing alike got a new one."""
    plans = {"r0104301001001001001_0001": 1010101, "r0104302001001001001_0001": 7000003}
    assert completeness.legacy_ids(plans, {1010101}) == {1010101: 1010101}
