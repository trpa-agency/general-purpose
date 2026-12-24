"""Tests for treetops and crowns: synthetic trees at known positions, and a brute-force check of both window rules."""
import heapq
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src import trees  # noqa: E402
from src.io import load_config  # noqa: E402

M = load_config()["tree_test"]["methods"]


def _forest(res, spacing=9.0, size=120, seed=1):
    """Paraboloid crowns on a jittered grid. Returns chm, x, y, height with the origin at the upper left and y down."""
    rng = np.random.default_rng(seed); g = np.arange(spacing, size - spacing + 1, spacing)
    x, y = (v.ravel() + rng.uniform(-1, 1, v.size) for v in np.meshgrid(g, g)); h = rng.uniform(12, 40, x.size); rad = 1.2 + 0.07 * h
    yy, xx = (np.mgrid[0:int(size / res), 0:int(size / res)] + 0.5) * res; chm = np.zeros(xx.shape)
    for a, b, k, q in zip(x, y, h, rad):
        d2 = ((xx - a) ** 2 + (yy - b) ** 2) / q ** 2; chm = np.maximum(chm, np.where(d2 <= 1, k * (1 - 0.6 * d2), 0))
    return chm, x, y, h


@pytest.mark.parametrize("name", list(M))
def test_separate_trees_are_found_once(name):
    m = M[name]; res = m["res_m"]; chm, x, y, h = _forest(res); r, c, top = trees.find_tops(chm, res, m)
    assert len(r) == len(x)
    d = np.hypot((c[:, None] + .5) * res - x, (r[:, None] + .5) * res - y); i = d.argmin(1)
    assert d.min(1).max() < 1.5 and len(set(i)) == len(x) and np.abs(top - h[i]).max() < 2.5


@pytest.mark.parametrize("name", ["trpa_05m", "ofo_05m"])
def test_window_rules_match_brute_force(name):
    m = M[name]; res = 0.5; rng = np.random.default_rng(4)
    from scipy import ndimage
    chm = np.clip(ndimage.gaussian_filter(rng.normal(0, 1, (90, 90)), 2) * 60 + 18, 0, None); sm = trees.smooth(chm, res, m["smooth_sigma_m"])
    r, c, _ = trees.find_tops(chm, res, m); got = set(zip(r.tolist(), c.tolist())); want = set()
    for i in range(90):
        for j in range(90):
            h = sm[i, j]
            if h < m["min_height_m"]:
                continue
            ii, jj = np.ogrid[:90, :90]
            if "radius_abc" in m:
                a, b, k = m["radius_abc"]; near = np.hypot(ii - i, jj - j) <= max((a * h * h + b * h + k) / res, 1)
            else:
                half = max(round((next(w for u, w in sorted(m["window_m_by_height"].items()) if h < u) / res - 1) / 2), 1)
                near = (abs(ii - i) <= half) & (abs(jj - j) <= half)
            if h == sm[near].max():
                want.add((i, j))
    assert got == want and len(got) > 20


def _priority_flood(sm, tops, hmin):
    lab = np.zeros(sm.shape, int); q = []
    for k, (i, j) in enumerate(zip(*tops), 1):
        lab[i, j] = k; heapq.heappush(q, (-np.inf, k, i, j))
    n = len(q)
    while q:
        _, _, i, j = heapq.heappop(q)
        for a, b in ((i - 1, j), (i + 1, j), (i, j - 1), (i, j + 1)):
            if 0 <= a < sm.shape[0] and 0 <= b < sm.shape[1] and not lab[a, b] and sm[a, b] >= hmin:
                lab[a, b] = lab[i, j]; n += 1; heapq.heappush(q, (-sm[a, b], n, a, b))
    return lab


def test_crowns_match_a_priority_flood_watershed():
    from scipy import ndimage
    rng = np.random.default_rng(2); sm = np.clip(ndimage.gaussian_filter(rng.normal(0, 1, (150, 150)), 3) * 90 + 15, 0, None)
    r, c, _ = trees.find_tops(sm, 0.5, {**M["ofo_05m"], "smooth_sigma_m": 0}); mine = trees.grow_crowns(sm, (r, c), 5.0, step=0.02); ref = _priority_flood(sm, (r, c), 5.0)
    assert np.array_equal(mine > 0, ref > 0) and (mine == ref)[ref > 0].mean() > 0.97


def test_tie_floor_and_empty():
    flat = np.zeros((20, 20)); flat[8:10, 8:10] = 20.0; m = {**M["trpa_1m"], "smooth_sigma_m": 0}
    assert len(trees.find_tops(flat, 1.0, m)[0]) == 1                       # a flat top is one tree
    assert len(trees.find_tops(np.zeros((20, 20)), 1.0, m)[0]) == 0
    a = np.full((9, 9), 6.0); a[4, 4] = 20.0
    assert (trees.grow_crowns(a, ([4], [4]), 5.0) > 0).all() and (trees.grow_crowns(a, ([4], [4]), 5.0, 0.5) > 0).sum() == 1


def test_polygons_and_summary():
    chm, x, y, h = _forest(0.5); rows = trees.run_method(chm, 0.0, 120.0, 0.5, M["trpa_05m"], lambda a, b: np.ones(len(a), bool), 26910)
    assert len(rows) == len(x) and all(q[3] is not None for q in rows)
    s = trees.summarize(rows, 120 * 120 / 4046.856)
    assert s["tops_per_ac_5m"] == pytest.approx(len(x) / 3.558, rel=0.01) and s["pct_20m_tops_within_2m_of_another"] == 0
    assert 2 < s["median_crown_diam_m"] < 8 and 0 < s["crown_share_of_area_pct"] < 100


def test_pick_tiles_spans_cover_and_height():
    k = np.arange(100); sel = pd.DataFrame({"wxmin": (k % 10) * 90, "wymax": 900 - (k // 10) * 90}); sel["wxmax"] = sel.wxmin + 90; sel["wymin"] = sel.wymax - 90
    cover = np.repeat(np.repeat(np.tile(np.arange(10.) * 10, (10, 1)), 3, 0), 3, 1); p = np.repeat(np.repeat(np.tile(np.arange(10.)[:, None] * 4 + 2, (1, 10)), 3, 0), 3, 1)
    got = trees.pick_tiles(sel, cover, p, (0, 900, 30, 30, 30)); c = [q[1] for q in got]
    assert len({q[0] for q in got}) == 6 and max(c[:2]) < min(c[2:4]) and max(c[2:4]) < min(c[4:]) and got[0][2] < got[1][2]