"""Tests for the 1 m forest structure layers. No LAZ needed; the synthetic chain in test_server_pipeline.py covers the reading."""
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src import heights, rio, structure  # noqa: E402

BAND = (2.0, 8.0)


def _layers(points, cells=1, min_returns=1):
    """points: (cell, height, first return) rows -> the layers of a one-row grid."""
    cell, h, first = (np.array(v) for v in zip(*points)); n = structure.new_counts(cells)
    structure.add_points(n, cell.astype(int), h.astype(float), first.astype(bool), BAND)
    return structure.percents(n, min_returns)


def test_cover_is_the_share_of_first_returns_above_the_height():
    a = _layers([(0, 0.0, 1), (0, 2.0, 1), (0, 3.0, 1), (0, 20.0, 1), (0, 20.0, 0), (1, 0.1, 1)], cells=2)
    assert a["cover"].tolist() == [50, 0] and a["cover5m"].tolist() == [25, 0]            # exactly 2 m is not above 2 m


def test_understory_is_the_share_of_returns_above_half_a_meter():
    a = _layers([(0, 0.5, 1), (0, 1.0, 1), (0, 2.0, 1), (0, 7.99, 0), (0, 8.0, 1), (0, 0.0, 0)])
    assert a["midcanopy"].tolist() == [50]                                                 # 2 and 7.99 out of 1, 2, 7.99, and 8


def test_cells_with_too_few_returns_are_empty():
    a = _layers([(0, 9.0, 1), (0, 9.0, 1), (1, 9.0, 1), (1, 9.0, 1), (1, 9.0, 1), (3, 0.1, 1), (3, 0.1, 1), (3, 0.1, 1)], cells=4, min_returns=3)
    assert np.isnan(a["cover"]).tolist() == [True, False, True, False] and a["cover"][3] == 0
    assert np.isnan(a["midcanopy"]).tolist() == [True, False, True, True]                  # open ground has no understory share


def test_points_added_in_parts_match_points_added_at_once():
    rng = np.random.default_rng(2); c, h, f = rng.integers(0, 50, 5000), rng.uniform(0, 30, 5000), rng.random(5000) < .7
    a, b = structure.new_counts(50), structure.new_counts(50); structure.add_points(a, c, h, f, BAND)
    for s in (slice(0, 1234), slice(1234, None)):
        structure.add_points(b, c[s], h[s], f[s], BAND)
    assert all(np.array_equal(a[k], b[k]) for k in a)


def test_counts_use_the_same_definitions_as_the_30_m_layers():
    rng = np.random.default_rng(3); n = 20_000; r, c = rng.integers(0, 30, n), rng.integers(0, 30, n); first = rng.random(n) < .7
    h = rng.choice([0, 0.5, 0.51, 1.9, 2.0, 2.01, 5.0, 5.01, 7.99, 8.0, 25.0], n)
    big = heights.new_acc((1, 1)); heights.accumulate(big, r * 0, c * 0, h, first, np.zeros(n, bool), BAND)
    small = structure.new_counts(900); structure.add_points(small, r * 30 + c, h, first, BAND)
    for ours, theirs in (("first", "n_first"), ("first_2m", "n_first_gt2"), ("above_half", "n_gt05"), ("mid", "n_mid")):
        assert small[ours].sum() == big[theirs][0, 0], ours


def test_whole_number_raster_can_be_averaged_to_30_m(tmp_path):
    a = np.zeros((60, 60)); a[:15, :30] = 100; a[30:, 30:] = 1; rio.write_tif(tmp_path / "a.tif", a, 750000, 4310100, 1, 26910, -9999, integer=True)
    rio.warp(tmp_path / "a.tif", tmp_path / "b.tif", 26910, 30, (750000, 4310040, 750060, 4310100), "average", -9999)
    assert rio.read_tif(tmp_path / "b.tif")[0].tolist() == [[50, 0], [0, 1]]
