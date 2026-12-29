"""Tests for the stray return filter: clouds, smoke, and birds that one flight line saw and the others did not."""
import importlib.util
import os
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import heights, lidar, rio  # noqa: E402

RULE = {"min_height_m": 20, "voxel_m": 2, "min_cover": 100, "min_overhead": 10}
BOUNDS = (1000.0, 5000.0, 1060.0, 5060.0)


def _scene(rng, lines=(1, 2)):
    """Ground and a 32 m tree seen by every line, a thin 28 m snag with 4 returns per line in its top 4 m, and a cloud only line 1 saw."""
    x, y, h, ln, what = [], [], [], [], []

    def add(X, Y, H, line, name):
        x.append(X); y.append(Y); h.append(H); ln.append(np.full(len(X), line)); what.append(np.full(len(X), name))
    for s in lines:
        n = 36_000; add(rng.uniform(1000, 1060, n), rng.uniform(5000, 5060, n), np.zeros(n), s, "ground")
        z = rng.uniform(5, 32, 3000); r = (32 - z) * 0.15; a = rng.uniform(0, 6.283, 3000); add(1015 + r * np.cos(a), 5015 + r * np.sin(a), z, s, "tree")
        z = np.concatenate([rng.uniform(4, 24, 25), rng.uniform(24, 28, 4)]); add(np.full(29, 1015.0), np.full(29, 5045.0), z, s, "snag")
    n = 1500; add(rng.uniform(1035, 1055, n), rng.uniform(5010, 5050, n), rng.uniform(40, 80, n), lines[0], "cloud")
    return tuple(np.concatenate(v) for v in (x, y, h, ln, what))


def _find(x, y, h, ln, step=None):
    f = lidar.StrayReturns(BOUNDS, RULE, 80); step = step or len(x)
    for i in range(0, len(x), step):
        f.add(x[i:i + step], y[i:i + step], h[i:i + step], ln[i:i + step])
    return np.concatenate([f.find(x[i:i + step], y[i:i + step], h[i:i + step], ln[i:i + step]) for i in range(0, len(x), step)])


def test_cloud_seen_by_one_line_goes_and_trees_and_snags_stay():
    x, y, h, ln, what = _scene(np.random.default_rng(0)); s = _find(x, y, h, ln)
    assert s[what == "cloud"].all() and not s[what != "cloud"].any()


def test_one_flight_line_alone_proves_nothing():
    x, y, h, ln, _ = _scene(np.random.default_rng(1), lines=(7,)); assert not _find(x, y, h, ln).any()


def test_low_returns_go_only_under_a_cloud():
    rng = np.random.default_rng(2); x, y, h, ln, what = _scene(rng); h = np.where(what == "cloud", h - 32, h)                       # the cloud now runs from 8 to 48 m
    n = 60; x, y, h, ln = (np.concatenate(v) for v in ((x, rng.uniform(1025, 1028, n)), (y, rng.uniform(5030, 5033, n)), (h, rng.uniform(8, 18, n)), (ln, np.full(n, 1))))     # branches only line 1 saw
    what = np.concatenate([what, np.full(n, "branch")]); s = _find(x, y, h, ln); assert s[what == "cloud"].all() and not s[what != "cloud"].any()


def test_chunks_give_the_same_answer_and_odd_heights_are_ignored():
    x, y, h, ln, _ = _scene(np.random.default_rng(3)); h = h.copy(); h[:3] = [np.nan, -50, 900]
    a = _find(x, y, h, ln); assert np.array_equal(a, _find(x, y, h, ln, 7001)) and not a[:3].any()


def test_partials_from_before_the_filter_are_made_again(tmp_path):
    p = tmp_path / "t.npz"; np.savez(p, n_low=1); assert not lidar.partial_current(p)
    np.savez(p, n_low=1, n_stray=0); assert lidar.partial_current(p)


def test_heights_are_read_again_when_the_points_change(tmp_path, monkeypatch):
    grid = {"name": "basin", "epsg": 26910, "x0": 0, "y1": 0, "g": 30, "nrow": 1, "ncol": 1}; laz, out = tmp_path / "a.laz", tmp_path / "a.npz"; laz.write_bytes(b""); reads = []
    np.savez(out, basin__sig=heights.signature(grid)); monkeypatch.setattr(heights, "_tile", lambda a, o: reads.append(1) or 5); job = {"tile": "a", "path": str(laz), "out": str(out), "grids": [grid]}
    t = out.stat().st_mtime; os.utime(laz, (t - 9, t - 9)); assert heights.tile_heights(job)["status"].startswith("skipped") and not reads
    os.utime(laz, (t + 9, t + 9)); assert heights.tile_heights(job)["status"] == "ok" and reads


@pytest.mark.skipif(importlib.util.find_spec("laspy") is None, reason="laspy not installed")
@pytest.mark.parametrize("in_memory", [True, False])
def test_a_tile_without_its_cloud(tmp_path, in_memory):
    """The cloud is left out of every raster and is class 7 in the height-normalized LAZ, so the stages that read that file drop it too."""
    import laspy
    from src import trees
    x, y, h, ln, what = _scene(np.random.default_rng(4)); ln = ln.astype("uint16"); hdr = laspy.LasHeader(point_format=6, version="1.4"); hdr.offsets = [1000, 5000, 1900]; hdr.scales = [0.001] * 3
    las = laspy.LasData(hdr); las.x, las.y, las.z = x, y, 1900 + h; las.classification = np.where(what == "ground", 2, 1).astype("uint8"); las.point_source_id = ln
    las.return_number = np.ones(len(x), "uint8"); las.number_of_returns = np.ones(len(x), "uint8"); las.scan_angle = np.zeros(len(x), "int16"); src = tmp_path / "t.laz"; las.write(src)
    L = {"nodata": -9999, "dtm_res_m": 1, "ground_class": 2, "mid_canopy_band_m": [2, 8], "point_metrics_use_first_returns_for_cover": True, "max_hag_m": 80, "min_ground_points_per_tile": 10, "normalized_write_extra_dim": True, "stray_returns": RULE}
    d = {k: tmp_path / k for k in ("chm", "dtm", "dsm", "part", "hag")}; [p.mkdir() for p in d.values()]
    job = {"path": str(src), "grid": (990, 5070, 30, 3, 3), "cfg_lidar": L, "wcrs": "EPSG:26910", "src_epsg": 26910, "chm_dir": str(d["chm"]), "dtm_dir": str(d["dtm"]), "dsm_dir": str(d["dsm"]), "partial_dir": str(d["part"]),
           "scratch": None, "normalized_dir": str(d["hag"]), "in_memory_max_points": 10**9 if in_memory else 10}
    (d["hag"] / "t_hag.laz").write_bytes(b"left by the run before the filter")
    r = lidar.process_tile(job); assert r["status"] == "ok" and r["stray"] == 1500
    chm = rio.read_tif(d["chm"] / "t_chm1m.tif")[0]; dsm = rio.read_tif(d["dsm"] / "t_dsm1m.tif")[0]; assert 30 < chm.max() < 33 and 1930 < dsm.max() < 1933
    with np.load(d["part"] / "t.npz") as z:
        assert int(z["n_stray"]) == 1500 and z["hist"][..., int(35 / lidar.HIST_BIN_M):].sum() == 0
    with laspy.open(d["hag"] / "t_hag.laz") as f:
        c = np.concatenate([np.asarray(p.classification) for p in f.chunk_iterator(10**6)])
    assert np.array_equal(c == 7, what == "cloud") and not list(d["hag"].glob("*.tmp*"))
    a, *_ = trees.chm_from_laz(d["hag"] / "t_hag.laz", 26910, (1000, 5000, 1060, 5060), 26910, 0.5, 80); assert np.nanmax(a) < 33
    assert lidar.process_tile(job)["status"].startswith("skipped")
