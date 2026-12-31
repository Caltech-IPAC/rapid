"""scripts/exp_lmc_sfft.py: the ruler on images whose answer is known."""

import importlib.util
from pathlib import Path

import numpy as np

SPEC = importlib.util.spec_from_file_location(
    "exp_lmc_sfft", Path(__file__).resolve().parents[2] / "scripts" / "exp_lmc_sfft.py")
exp = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(exp)


def test_core_residual_is_the_absolute_sum_over_the_science_flux_and_skips_masked_cores():
    science, difference = np.full((40, 60), 2.0), np.zeros((40, 60))
    mask = np.zeros(science.shape, bool)
    difference[9:12, 19:22] = [[1, -1, 0], [0, 0, 0], [0, 0, 1]]
    mask[30, 50] = True
    cores = exp.core_residuals(difference, science, mask, np.array([20.2, 49.0]), np.array([9.9, 30.0]))
    assert np.allclose(cores, [3 / 18])


def test_strong_peaks_counts_each_unmasked_extremum_once():
    difference = np.random.default_rng(1).normal(0, 1, (100, 100)).clip(-3, 3)
    mask = np.zeros(difference.shape, bool)
    difference[20, 20:22] = [50, 40]
    difference[60, 60] = -50
    difference[80, 80] = 50
    mask[80, 80] = True
    scatter, positive, negative = exp.strong_peaks(difference, mask)
    assert abs(scatter - 1) < 0.05 and (positive, negative) == (1, 1)


def test_the_area_is_the_densest_square():
    x, y = np.array([10., 300., 310., 320.]), np.array([10., 200., 210., 220.])
    x0, y0, count = exp.choose_area(x, y, (600, 700), 128)
    assert count == 3 and x0 <= 300 and x0 + 128 > 320 and y0 <= 200 and y0 + 128 > 220
