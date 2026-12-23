"""Tests for the canopy fuel layers: known profiles in, known fuels out."""
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src import fuels, lidar  # noqa: E402

FMA = 1 / (0.51 / 0.8 + 0.49 / 0.225)


def _counts(cbd, n=2_000_000, cos=1.0):
    """Returns per 1 m layer that a canopy with this bulk density profile would produce (forward Beer-Lambert)."""
    keep = np.exp(-np.asarray(cbd) / FMA * 0.5 * 0.77 / cos)
    out = np.zeros(len(cbd)); left = float(n)
    for i in range(len(cbd) - 1, 0, -1):
        out[i] = left * (1 - keep[i]); left -= out[i]
    out[0] = left
    return np.round(out)


def test_known_profile_is_recovered():
    true = np.zeros(80); true[8:20] = 0.10
    for cos in (1.0, 0.95):
        got = fuels.bulk_density_profile(_counts(true, cos=cos)[None], np.array([cos]))[0]
        assert np.allclose(got[8:20], 0.10, atol=0.001) and got[1:8].max() < 1e-4
    f = fuels.canopy_fuels(got[None], np.array([20.0]))
    assert f["cbd"][0] == pytest.approx(0.10, abs=0.001)
    assert f["cbh"][0] == 7                                        # the 3 m mean reaches one layer below the crowns
    assert f["cfl"][0] == pytest.approx(1.2, abs=0.01)             # 12 m x 0.10 kg/m3


def test_shrubs_are_not_canopy_and_open_ground_has_no_fuel():
    p = np.zeros((2, 80)); p[0, 0:2] = 0.5; p[0, 10:20] = 0.08     # shrubs under a lifted canopy
    f = fuels.canopy_fuels(p, np.array([20.0, np.nan]))
    assert f["cbd"][0] == pytest.approx(0.5 / 3)                   # smoothing pulls the 1 to 2 m layer into the 2 to 3 m one
    f = fuels.canopy_fuels(p, np.array([20.0, np.nan]), cbh_min_height_m=3)
    assert f["cbd"][0] == pytest.approx(0.08) and f["cbh"][0] == 9
    assert f["cbd"][1] == 0 and f["cfl"][1] == 0


def test_landfire_units():
    e = lambda k, *v: fuels.encode_landfire(k, np.array(v, dtype=float)).tolist()
    assert e("cbd", 0.0, 0.001, 0.123, 0.9, np.nan) == [0, 1, 12, 45, -9999]
    assert e("cbh", 2.0, 14.0) == [20, 100] and e("ch", 23.4) == [234] and e("cc", 61.6) == [62]


def test_landfire_bounds_snap():
    b = fuels.landfire_bounds((-2000001.0, 1999999.0, -1990000.0, 2010000.0))
    assert b[0] <= -2000001 and b[1] <= 1999999 and b[2] >= -1990000 and b[3] >= 2010000
    assert all((b[i] - fuels.LANDFIRE_ORIGIN[0]) % 30 == 0 for i in (0, 2)) and all((fuels.LANDFIRE_ORIGIN[1] - b[i]) % 30 == 0 for i in (1, 3))


def test_scan_cos_units():
    assert lidar.scan_cos(NS(scan_angle=np.array([10000])), 1)[0] == pytest.approx(0.5, abs=1e-4)     # 60 degrees
    assert lidar.scan_cos(NS(scan_angle_rank=np.array([-60])), 1)[0] == pytest.approx(0.5, abs=1e-4)
    assert lidar.scan_cos(NS(), 3).tolist() == [1, 1, 1]


def test_strips_match_a_single_pass_and_refuse_old_partials(tmp_path):
    rng = np.random.default_rng(1); ps = []
    for i, ro in enumerate((0, 5)):                                # two tiles that overlap in rows 5 to 7
        p = tmp_path / f"t{i}.npz"; ps.append(p)
        np.savez(p, r_off=ro, c_off=i, hist=rng.integers(0, 9, (8, 4, lidar.N_BINS)).astype("uint32"),
                 n_low=rng.integers(0, 9, (8, 4, lidar.N_LOW)).astype("uint32"), n_all=np.full((8, 4), 10.0), cos_sum=np.full((8, 4), 9.0))
    grid = (0, 0, 30, 13, 5)
    one = np.concatenate([c for _, c, _ in fuels.profile_strips(ps, grid, 100)])
    many = np.concatenate([c for _, c, _ in fuels.profile_strips(ps, grid, 3)])
    assert np.array_equal(one, many) and one.sum() == sum(int(np.load(p)["hist"].sum() + np.load(p)["n_low"].sum()) for p in ps)
    old = tmp_path / "old.npz"; np.savez(old, r_off=0, c_off=0)
    assert not lidar.partial_current(old)
    with pytest.raises(SystemExit):
        list(fuels.profile_strips([old], grid))