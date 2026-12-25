"""Tests for the SIG height statistics and 30 m terrain: every statistic against a direct calculation."""
import sys
from pathlib import Path

import numpy as np
import pytest
from scipy import stats

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src import heights, rio, terrain  # noqa: E402

BAND = (2, 8)


def _points(n=60000, seed=0):
    rng = np.random.default_rng(seed)
    ri, ci = rng.integers(0, 6, n), rng.integers(0, 4, n)
    ground = rng.random(n) < 0.2
    h = np.where(ground, 0.0, np.where(rng.random(n) < 0.3, rng.uniform(0, 1, n), rng.gamma(5, 4, n).clip(0, 79)))
    return ri, ci, h, rng.random(n) < 0.6, ground


def test_statistics_match_a_direct_calculation():
    ri, ci, h, first, ground = _points()
    a = heights.new_acc((6, 4))
    for part in np.array_split(np.arange(len(h)), 5):              # chunked, as the LAZ is read
        heights.accumulate(a, ri[part], ci[part], h[part], first[part], ground[part], BAND)
    out = heights.summarize(a, 400, 30)
    here = (ri == 3) & (ci == 2)
    for s, m in (("all", here & ~ground), ("gt2", here & ~ground & (h >= 2))):
        z = h[m]; got = lambda k: out[f"{s}_{k}"][3, 2]
        assert got("mean") == pytest.approx(z.mean()) and got("sd") == pytest.approx(z.std()) and got("max") == z.max()
        assert got("cv") == pytest.approx(z.std() / z.mean())
        assert got("skew") == pytest.approx(stats.skew(z), abs=1e-6) and got("kurt") == pytest.approx(stats.kurtosis(z, fisher=False), abs=1e-6)
        for k, p in (("p10", 10), ("p25", 25), ("median", 50), ("p75", 75), ("p90", 90)):
            assert got(k) == pytest.approx(np.percentile(z, p), abs=0.25)      # one bin
    assert out["cover_gt2m_pct"][3, 2] == pytest.approx(100 * (h[here & first] > 2).mean())
    b = h[here]
    assert out["understory_frac_2_8m"][3, 2] == pytest.approx(((b >= 2) & (b < 8)).sum() / (b > 0.5).sum())


def test_sparse_and_flat_cells():
    a = heights.new_acc((1, 3)); f = np.ones(500, bool); g = np.zeros(500, bool)
    heights.accumulate(a, np.zeros(500, int), np.zeros(500, int), np.zeros(500), f, g, BAND)              # meadow: all at ground
    heights.accumulate(a, np.zeros(9, int), np.ones(9, int), np.full(9, 5.0), f[:9], g[:9], BAND)         # too few returns
    out = heights.summarize(a, 400, 30)
    assert out["all_mean"][0, 0] == 0 and out["all_max"][0, 0] == 0 and out["cover_gt2m_pct"][0, 0] == 0
    assert np.isnan(out["all_skew"][0, 0]) and np.isnan(out["gt2_mean"][0, 0])
    assert all(np.isnan(v[0, 1:]).all() for v in out.values())


def test_overlapping_tiles_merge_to_one_pass(tmp_path):
    ri, ci, h, first, ground = _points(); grid = dict(name="basin", epsg=26910, x0=0, y1=0, g=30, nrow=6, ncol=4)
    whole = heights.new_acc((6, 4)); heights.accumulate(whole, ri, ci, h, first, ground, BAND)
    files = []; side = np.random.default_rng(3).random(len(h)) < 0.5
    for i, (r0, m) in enumerate(((0, (ri < 2) | ((ri < 4) & side)), (2, (ri >= 4) | ((ri >= 2) & ~side)))):
        a = heights.new_acc((4, 4)); heights.accumulate(a, ri[m] - r0, ci[m], h[m], first[m], ground[m], BAND)
        p = tmp_path / f"{i}.npz"; files.append(p)
        np.savez(p, basin__off=np.array([r0, 0, 4, 4]), basin__sig=heights.signature(grid), **{f"basin__{k}": v for k, v in a.items()})
    want = heights.summarize(whole, 400, 30)
    for strip in (100, 1):
        got = heights.summarize_grid(files, grid, 400, 30, strip)
        assert set(got) == set(want) and all(np.allclose(got[k], want[k], equal_nan=True, atol=1e-6) for k in want)
    assert heights.current(files[0], [grid]) and not heights.current(files[0], [{**grid, "x0": 30}])


@pytest.mark.parametrize("epsg,x,y", [(5070, -2042000, 2033000), (26910, 755000, 4320000)])
def test_aspect_is_true_north(epsg, x, y):
    from osgeo import osr
    ct = osr.CoordinateTransformation(rio.srs(epsg), rio.srs(4326)); res = 30.0; n = 41
    lat = np.array([[ct.TransformPoint(x + (c + .5) * res, y - (r + .5) * res)[1] for c in range(n)] for r in range(n)])
    out = terrain.coarse_terrain(2000 + lat * 30000, res, x, y, epsg)          # rises due north, so it faces due south
    assert np.allclose(out["aspect_deg"][5:-5, 5:-5], 180, atol=0.5)      # Albers is not conformal: about 0.2 degrees remain of 14.7


def test_slope_position_signs_and_nodata():
    yy, xx = np.mgrid[0:80, 0:80]; dem = 2000 + 100 * np.cos(xx * 2 * np.pi / 40); dem[:5, :5] = np.nan
    std, raw = terrain.hierarchical_slope_position(dem)
    assert std[40, 40] > 100 and std[40, 20] < -100 and raw[40, 40] > raw[40, 20]      # ridge, then valley
    assert np.isnan(std[:5, :5]).all() and np.isfinite(std[40]).all()


def test_noise_blocks_pass_and_elevations_fail(tmp_path):
    laspy = pytest.importorskip("laspy")
    rng = np.random.default_rng(5); n = 40000; b = (755010.0, 4319710.0, 755110.0, 4319810.0)
    grid = dict(name="basin", epsg=26910, x0=755010, y1=4319810, g=30, nrow=4, ncol=4)

    def tile(name, base):
        las = laspy.LasData(laspy.LasHeader(point_format=6, version="1.4")); ground = np.arange(n) < n // 4; noise = np.arange(n) >= n // 2      # noise is the majority and comes last
        las.x = rng.uniform(b[0], b[2], n); las.y = rng.uniform(b[1], b[3], n)
        las.z = base + np.where(ground, 0.0, np.where(noise, 900.0, rng.uniform(2, 30, n)))
        las.classification = np.where(ground, 2, np.where(noise, 18, 1)).astype("uint8"); las.return_number = np.ones(n, "uint8"); las.number_of_returns = np.ones(n, "uint8")
        las.scan_angle = np.zeros(n, "int16"); las.write(tmp_path / name)
        return heights.tile_heights({"tile": name, "path": str(tmp_path / name), "bounds": b, "src_epsg": 26910, "grids": [grid], "out": str(tmp_path / (name + ".npz")),
                                     "ground_class": 2, "max_hag": 80, "band": BAND})
    good = tile("heights.laz", 0.0); assert good["status"] == "ok", good
    out = heights.summarize_grid([tmp_path / "heights.laz.npz"], grid); assert np.nanmax(out["all_max"]) <= 30.1
    bad = tile("elevations.laz", 1900.0); assert "not height above ground" in bad["status"] and not (tmp_path / "elevations.laz.npz").exists()
