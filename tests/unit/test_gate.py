"""The quality gate: a difference's ``infobitssci`` graded, and the packet set judged on it.

Contracts (decision-infobitssci-gate, decision-infobitssci-refpsf-bits):
``grade`` sets bits 6 to 21, each
when its number is beyond its ``[gate]`` threshold and sent just inside it,
none for a number the job could not compute, never bits 0 to 5; bits 13 to
17 are the five fatal checks, so the shipped mask holds
exactly them and not 18 to 21, the resampled reference's PSF, every bound applying from a run's first epoch and reading no
other job (decision-gate-xsources-fraction); ``judge`` holds a set when
``infobitssci & fatal_infobitssci_bit_mask`` is nonzero and names each fatal
bit, a run's own mask moving the answer; a retired key in an older run body
is ignored; the defaults are the shipped ``[gate]`` table's; ``decide``
reads the set's difference job through its ``sources`` input and that job's
``diffimages.infobitssci`` alone; the header cards are ``cdf/infobitssci.txt``'s,
each key its threshold, the file held line for line to ``INFOBITSSCI_BITS``, and a
line whose value is not ``2**nn`` or that names no ``[gate]`` key is refused.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from rapidpipe.foundation import gate
from rapidpipe.products.diffimage import INFOBITSSCI_BITS, infobitssci_cards

ROOT = Path(__file__).resolve().parents[2]
SHIPPED = ROOT / "rapidpipe" / "settings" / "base.toml"
DEFINITIONS = ROOT / "cdf" / "infobitssci.txt"
HEALTHY = {"sciimage_gmedian": 0.4, "sciimage_gdatascale": 0.05, "sciimage_percentpixsat": 0.1,
           "sciimage_fwhm": 0.3, "sciimage_maglim": 25.0, "sfft_n_pos_sxcat_sources": 4000,
           "refpsf_failed": False, "usable_fraction": 0.9994, "registration_px": 0.123,
           "n_xsources_read_positive": 400.0, "n_xsources_snr_gt20": 19.0,
           "core_fraction": 0.006, "ring_fraction": -0.002, "refpsf_stars": 40,
           "ref_sci_added_variance_px2": 0.30, "psf_centroid_offset_radial_px": 0.012}


@pytest.mark.parametrize("bit, metric, inside, beyond", [
    (6, "sciimage_gmedian", 1.0, 1.0001),
    (7, "sciimage_gdatascale", 0.1, 0.1001),
    (8, "sciimage_percentpixsat", 10.0, 10.01),
    (9, "sciimage_fwhm", 5.0, 5.01),
    (10, "sciimage_maglim", 22.0, 21.99),
    (11, "sfft_n_pos_sxcat_sources", 1000, 999),
    (12, "refpsf_failed", False, True),
    (13, "usable_fraction", 0.9, 0.8999),            # HLWAS SCA 9, its reference from another SCA: 0.704
    (14, "registration_px", 0.25, 0.2546),           # synthetic: no recorded job is past it
    (15, "n_xsources_snr_gt20", 128.0, 129.0),       # 0.32 of the 400 rows read
    (16, "core_fraction", -0.025, -0.0251),
    (17, "ring_fraction", 0.015, 0.0151),
    (18, "refpsf_stars", 20, 19),
    (19, "ref_sci_added_variance_px2", 0.15, 0.1499),          # HLWAS F146 SCA 8 with LANCZOS3: 0.13
    (20, "ref_sci_added_variance_px2", 0.50, 0.5001),
    (21, "psf_centroid_offset_radial_px", 0.05, 0.0501),
])
def test_each_bit_is_clear_inside_its_threshold_and_set_beyond(bit, metric, inside, beyond):
    assert gate.grade({**HEALTHY, metric: inside}) == 0
    assert gate.grade({**HEALTHY, metric: beyond}) == 1 << bit


def test_the_bright_count_is_graded_against_its_own_catalog_from_the_minimum_read():
    assert gate.grade({**HEALTHY, "n_xsources_read_positive": 100.0, "n_xsources_snr_gt20": 33.0}) == 1 << 15
    # Below 100 rows read the ratio is noise and is not judged.
    assert gate.grade({**HEALTHY, "n_xsources_read_positive": 99.0, "n_xsources_snr_gt20": 99.0}) == 0
    # The run's settings move both.
    tight = {"snr_gt20_fraction_max": 0.1, "snr_gt20_min_read": 10}
    assert gate.grade({**HEALTHY, "n_xsources_read_positive": 20.0, "n_xsources_snr_gt20": 3.0}, tight) == 1 << 15


def test_a_number_the_job_could_not_compute_sets_no_bit():
    assert gate.grade({}) == 0
    assert gate.grade({name: None for name in HEALTHY}) == 0
    assert gate.grade({"n_xsources_snr_gt20": 500.0}) == 0                  # no rows-read count
    assert gate.grade({"n_xsources_read_positive": 500.0}) == 0


def test_grade_sets_only_bits_6_to_21_and_the_shipped_mask_is_bits_13_to_17():
    worst = {**HEALTHY, "sciimage_gmedian": 9.0, "sciimage_gdatascale": 9.0, "sciimage_percentpixsat": 90.0,
             "sciimage_fwhm": 9.0, "sciimage_maglim": 10.0, "sfft_n_pos_sxcat_sources": 1,
             "refpsf_failed": True, "usable_fraction": 0.1, "registration_px": 2.0,
             "n_xsources_snr_gt20": 400.0, "core_fraction": 0.5, "ring_fraction": 0.5,
             "refpsf_stars": 3, "ref_sci_added_variance_px2": 0.0, "psf_centroid_offset_radial_px": 1.0}
    assert gate.grade(worst) == sum(1 << bit for bit in range(6, 20)) | 1 << 21     # 19 or 20, not both
    assert gate.grade({**worst, "ref_sci_added_variance_px2": 0.9}) == sum(1 << bit for bit in range(6, 22)) - (1 << 19)
    assert gate.DEFAULTS["fatal_infobitssci_bit_mask"] == 253952 == sum(1 << bit for bit in range(13, 18))


def test_judge_holds_on_a_fatal_bit_and_names_each_one():
    assert gate.judge(0)["send"] and gate.judge(None)["send"]
    assert gate.judge((1 << 6) | (1 << 12) | 0b111111)["send"]               # none of them fatal
    held = gate.judge((1 << 13) | (1 << 16) | (1 << 6))
    assert not held["send"] and held["metric"] == "infobitssci" and held["bound"] == 253952
    assert held["bits"] == [13, 16] and held["value"] == (1 << 13) | (1 << 16) | (1 << 6)
    assert "bit 13 (SFFTDIFFIMG USABLE FRACTION < 0.9)" in held["reason"]
    assert "bit 16 (|CORE_FRACTION| > 0.025)" in held["reason"] and "bit 6" not in held["reason"]


def test_a_runs_own_mask_moves_the_answer():
    assert not gate.judge(1 << 12, {"fatal_infobitssci_bit_mask": 1 << 12})["send"]
    assert gate.judge(1 << 13, {"fatal_infobitssci_bit_mask": 0})["send"]


def test_a_retired_key_of_an_older_run_body_is_ignored():
    older = {"snr_gt20_factor": 3.0, "min_epochs": 5, "core_fraction_max_abs": 0.025}
    assert gate.grade(HEALTHY, older) == 0 and gate.judge(1 << 15, older)["bits"] == [15]


def test_the_defaults_are_the_shipped_gate_table():
    assert tomllib.loads(SHIPPED.read_text())["gate"] == gate.DEFAULTS


def test_every_threshold_a_bit_names_is_a_gate_key_and_its_card_fits():
    assert {key for _, key in INFOBITSSCI_BITS.values() if key} <= set(gate.DEFAULTS)
    cards = infobitssci_cards(DEFINITIONS, gate.DEFAULTS)
    assert [c[0] for c in cards] == [f"BIT{bit:02d}VAL" for bit in range(22)]
    assert cards[6] == ("BIT06VAL", 64, "SCIIMG GMEDIAN > 1 DN/S")
    assert cards[14] == ("BIT14VAL", 16384, "SFFTDIFFIMG REGISTRATION OFFSET > 0.25 pix")
    assert cards[1][2] == "ZOGY NEG SXCATALOG NOT MADE"
    assert cards[18:] == [("BIT18VAL", 262144, "RESAMP REFIMG PSF NSTARS < 20"),
                          ("BIT19VAL", 524288, "RESAMP REFIMG PSF ADDED VARIANCE < 0.15 pix^2"),
                          ("BIT20VAL", 1048576, "RESAMP REFIMG PSF ADDED VARIANCE > 0.5 pix^2"),
                          ("BIT21VAL", 2097152, "RADIAL OFFSET REF-VS-SCI PSFS > 0.05")]
    assert all(10 + 20 + 3 + len(comment) <= 80 for _, _, comment in cards)



def test_the_cdf_definitions_file_lists_every_bit_with_its_gate_key():
    lines = DEFINITIONS.read_text().splitlines()
    assert len(lines) == 32
    for bit, line in enumerate(lines):
        text, key = INFOBITSSCI_BITS.get(bit, ("RESERVED FOR FUTURE USE", None))
        assert line == f"BIT{bit:02d}   = {2**bit:20d} / {text.replace('{}', key) if key else text}"


@pytest.mark.parametrize("line, problem", [
    ("BIT06   =                    6 / SCIIMG GMEDIAN > sciimage_gmedian_max DN/S", "not BITnn = 2**nn"),
    ("BIT06   =                   64 / SCIIMG GMEDIAN > gmedian_ceiling DN/S", "'gmedian_ceiling' is not a [gate] key"),
])
def test_a_definitions_line_with_another_value_or_an_unknown_key_is_refused(tmp_path, line, problem):
    definitions = tmp_path / "infobitssci.txt"
    definitions.write_text(line + "\nBIT22   =              4194304 / RESERVED FOR FUTURE USE\n")
    with pytest.raises(ValueError, match=problem.replace("[", r"\[").replace("*", r"\*")):
        infobitssci_cards(definitions, gate.DEFAULTS)


def test_the_cards_follow_the_file_not_the_code_table(tmp_path):
    definitions = tmp_path / "infobitssci.txt"
    definitions.write_text("BIT14   =                16384 / REGISTRATION > registration_max_px PIX\n\n")
    assert infobitssci_cards(definitions, {"registration_max_px": 0.3}) == [
        ("BIT14VAL", 16384, "REGISTRATION > 0.3 PIX")]


class Cursor:
    """Answers the reads in order: the sets' sources inputs, then their differences' infobitssci."""

    def __init__(self, answers):
        self.answers, self.sql = list(answers), []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return self

    def execute(self, sql, params):
        self.sql.append((sql, params))

    def fetchall(self):
        return self.answers.pop(0)

    def commit(self):
        pass


def test_decide_reads_the_difference_job_the_set_names_and_judges_its_infobitssci_alone():
    conn = Cursor([[(99, 77)], [(77, (1 << 15) | (1 << 6))]])
    answer = gate.decide(conn, 99)
    assert answer["difference_job"] == 77 and not answer["send"] and answer["bits"] == [15]
    assert len(conn.sql) == 2 and "FROM diffimages" in conn.sql[1][0] and conn.sql[1][1] == ([77],)


def test_decide_names_a_set_without_a_sources_input():
    with pytest.raises(LookupError):
        gate.decide(Cursor([[]]), 99)


def test_a_difference_with_no_diffimages_row_holds_nothing():
    answer = gate.decide(Cursor([[(99, 21837)], []]), 99)
    assert answer["difference_job"] == 21837 and answer["send"]


def test_decide_all_reads_any_number_of_sets_in_two_statements_and_judges_each_on_its_own():
    conn = Cursor([[(1, 11), (2, 12), (3, 13)], [(11, 1 << 15), (12, 1 << 11), (13, 1 << 13)]])
    answers = gate.decide_all(conn, [1, 2, 3, 4])
    assert len(conn.sql) == 2
    assert {job: (a["send"], a["difference_job"]) for job, a in answers.items()} == {
        1: (False, 11), 2: (True, 12), 3: (False, 13)}


def test_a_runs_first_set_is_judged():
    conn = Cursor([[(1, 11)], [(11, 1 << 13)]])
    assert not gate.decide_all(conn, [1])[1]["send"]


@pytest.mark.parametrize("share, usable, lost", [
    (1.0, 0.9, False), (1.0, 0.8999, True),           # a whole frame: as without a share
    (0.6, 0.59, False), (0.6, 0.541, False),          # all, or nearly all, of the covered part
    (0.6, 0.5, True)])                                # a sixth of the covered part lost
def test_with_the_references_share_recorded_bit_13_judges_the_covered_part(share, usable, lost):
    assert gate.grade({**HEALTHY, "usable_fraction": usable, "reference_covered_fraction": share}) == lost << 13
    assert gate.grade({**HEALTHY, "usable_fraction": usable}) == (usable < 0.9) << 13
