"""Tests for the roof filter: roofs leave the canopy layers, and the trees beside and over them stay."""
import importlib.util
import os
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import heights, lidar, rio, roofs, structure, vegetation  # noqa: E402

RULE = {"cell_m": 0.5, "min_height_m": 2, "max_rough_m": 1.2, "min_seen": 0.2, "grow_m": 1.5, "above_m": 1.5, "unmapped": {"min_m2": 30, "min_single": 0.6, "max_height_m": 25}}
BOUNDS = (1000.0, 5000.0, 1080.0, 5080.0)
HOUSE, GONE, TOWER = (1010, 5010, 1022, 5020), (1050, 5010, 1062, 5020), (1010, 5055, 1022, 5067)     # xmin, ymin, xmax, ymax of the mapped buildings


def _scene(rng):
    """x, y, height, return number, number of returns, and what each return hit. 20 pulses per square meter, two returns from a tree."""
    out = []

    def add(x, y, h, rn, nr, what):
        out.append((x, y, h, np.full(len(x), rn), np.full(len(x), nr), np.full(len(x), what, dtype="<U12")))

    def roof(b, z, what):
        n = int((b[2] - b[0]) * (b[3] - b[1]) * 20); x, y = rng.uniform(b[0], b[2], n), rng.uniform(b[1], b[3], n); add(x, y, z(x, y) + rng.normal(0, 0.03, n), 1, 1, what)

    def tree(cx, cy, r, base, top, what, n=1500):
        a, d = rng.uniform(0, 6.283, n), r * np.sqrt(rng.random(n)); x, y = cx + d * np.cos(a), cy + d * np.sin(a); z = top - (top - base) * (d / r) * 0.8
        add(x, y, z - rng.exponential(0.8, n), 1, 2, what); add(x, y, np.maximum(z - rng.uniform(2, 14, n), 0), 2, 2, what)
    x, y = rng.uniform(1000, 1080, 128_000), rng.uniform(5000, 5080, 128_000); under = np.zeros(len(x), bool)
    for b in (HOUSE, TOWER, (1050, 5055, 1058, 5063)):
        under |= (x > b[0]) & (x < b[2]) & (y > b[1]) & (y < b[3])
    add(x[~under], y[~under], np.abs(rng.normal(0, 0.05, (~under).sum())), 1, 1, "ground")
    roof(HOUSE, lambda x, y: 6 - 0.5 * np.abs(y - 5015), "house")                   # a ridge along the middle
    roof(TOWER, lambda x, y: np.full(len(x), 60.0), "tower")
    roof((1050, 5055, 1058, 5063), lambda x, y: np.full(len(x), 4.0), "new building")
    tree(1023, 5015, 4, 9, 18, "over roof"); tree(1035, 5040, 4, 4, 20, "tree"); tree(1056, 5015, 3, 3, 15, "on empty lot")
    return tuple(np.concatenate(v) for v in zip(*out))


def _polygons(tmp_path, boxes=(HOUSE, GONE, TOWER)):
    p = tmp_path / "buildings.gpkg"; vegetation.save_polygons(p, [rio.box(*b) for b in boxes], 26910); return str(p)


def _find(path, x, y, h, rn, nr, step=None):
    f = roofs.RoofReturns(BOUNDS, RULE, path, 26910); step = step or len(x); s = [slice(i, i + step) for i in range(0, len(x), step)]
    for p in s:
        f.add(x[p], y[p], h[p], rn[p], nr[p])
    return np.concatenate([f.find(x[p], y[p], h[p]) for p in s])


def test_roofs_go_and_trees_stay(tmp_path):
    x, y, h, rn, nr, what = _scene(np.random.default_rng(0)); m = _find(_polygons(tmp_path), x, y, h, rn, nr)
    for roof in ("house", "tower", "new building"):
        assert m[what == roof].mean() > 0.99, roof
    assert not m[(what == "tree") | (what == "on empty lot") | (what == "ground")].any()              # a mapped building that is gone marks nothing
    high = (what == "over roof") & (h > 8); assert high.sum() > 500 and not m[high].any()              # the crown hanging over the house


def test_only_low_solid_patches_count_where_no_building_is_mapped(tmp_path):
    x, y, h, rn, nr, what = _scene(np.random.default_rng(1)); m = _find(_polygons(tmp_path, [(1070, 5070, 1072, 5072)]), x, y, h, rn, nr)
    assert m[what == "new building"].all() and not m[what == "tower"].any()                            # a flat top 60 m up needs a map to call it a roof


def test_pieces_give_the_same_answer_and_odd_heights_are_ignored(tmp_path):
    x, y, h, rn, nr, _ = _scene(np.random.default_rng(2)); h = h.copy(); h[:3] = [np.nan, -50, 900]; p = _polygons(tmp_path)
    a = _find(p, x, y, h, rn, nr); assert np.array_equal(a, _find(p, x, y, h, rn, nr, 7001)) and not a[:3].any()


def test_only_tiles_with_a_mapped_building_are_made_again(tmp_path):
    p = tmp_path / "t.npz"; np.savez(p, n_low=1, n_stray=0); assert lidar.partial_current(p) and not lidar.partial_current(p, roofs=True)
    np.savez(p, n_low=1, n_stray=0, n_roof=0); assert lidar.partial_current(p, roofs=True)
    b = _polygons(tmp_path); assert roofs.any_in(b, BOUNDS) and not roofs.any_in(b, (0, 0, 10, 10))


def test_a_roof_counts_as_ground_without_canopy_in_cover():
    """Leaving roofs out of the count entirely would call a lot that is nine tenths roof and one tenth tree 100 percent covered."""
    h, first = np.r_[np.full(10, 9.0), np.zeros(10)], np.ones(20, bool); c = np.zeros(20, int)
    a = heights.new_acc((1, 1)); heights.accumulate(a, c, c, h, first, np.zeros(20, bool), (2, 8)); heights.add_roofs(a, np.zeros(80, int), np.zeros(80, int))
    assert a["n_first"][0, 0] == 100 and a["n_first_gt2"][0, 0] == 10 and a["n_ret"][0, 0] == 20
    n = structure.new_counts(1); structure.add_points(n, c, h, first, (2, 8)); structure.add_roofs(n, np.zeros(80, int)); assert structure.percents(n, 3)["cover"][0] == 10


@pytest.mark.skipif(importlib.util.find_spec("laspy") is None, reason="laspy not installed")
@pytest.mark.parametrize("in_memory", [True, False])
def test_a_tile_without_its_roofs(tmp_path, in_memory):
    """Roofs leave the canopy height and stay in the surface model. Ground and surface tiles that are already there are kept, so nothing made from them is redone."""
    import laspy
    x, y, h, rn, nr, what = _scene(np.random.default_rng(4)); hdr = laspy.LasHeader(point_format=6, version="1.4"); hdr.offsets = [1000, 5000, 1900]; hdr.scales = [0.001] * 3
    las = laspy.LasData(hdr); las.x, las.y, las.z = x, y, 1900 + h; las.classification = np.where(what == "ground", 2, 1).astype("uint8"); las.point_source_id = np.ones(len(x), "uint16")
    las.return_number = rn.astype("uint8"); las.number_of_returns = nr.astype("uint8"); las.scan_angle = np.zeros(len(x), "int16"); src = tmp_path / "t.laz"; las.write(src)
    L = {"nodata": -9999, "dtm_res_m": 1, "ground_class": 2, "mid_canopy_band_m": [2, 8], "point_metrics_use_first_returns_for_cover": True, "max_hag_m": 80, "min_ground_points_per_tile": 10, "normalized_write_extra_dim": True, "roofs": RULE,
         "stray_returns": {"min_height_m": 20, "voxel_m": 2, "min_cover": 100, "min_overhead": 10}}
    d = {k: tmp_path / k for k in ("chm", "dtm", "dsm", "part", "hag")}; [p.mkdir() for p in d.values()]
    job = {"path": str(src), "grid": (990, 5090, 30, 4, 4), "cfg_lidar": L, "wcrs": "EPSG:26910", "src_epsg": 26910, "chm_dir": str(d["chm"]), "dtm_dir": str(d["dtm"]), "dsm_dir": str(d["dsm"]), "partial_dir": str(d["part"]),
           "scratch": None, "normalized_dir": str(d["hag"]), "in_memory_max_points": 10**9 if in_memory else 10, "buildings": None}
    house = (slice(61, 69), slice(12, 18)); chm, dsm, dtm = d["chm"] / "t_chm1m.tif", d["dsm"] / "t_dsm1m.tif", d["dtm"] / "t_dtm1m.tif"          # rows count down from y = 5080
    r = lidar.process_tile(job); assert r["status"] == "ok" and r["roof"] == 0 and 3 < rio.read_tif(chm)[0][house].min()                         # as made before the filter
    with np.load(d["part"] / "t.npz") as z:
        n_first, n_gt2 = z["n_first"].sum(), z["n_first_gt2"].sum(); np.savez(d["part"] / "t.npz", **{k: z[k] for k in z.files if k != "n_roof"})
    assert lidar.process_tile(job)["status"].startswith("skipped"); job["buildings"] = _polygons(tmp_path); old = 1_000_000_000; [os.utime(p, (old, old)) for p in (dsm, dtm)]
    r = lidar.process_tile(job); assert r["status"] == "ok" and r["roof"] > 0.99 * np.isin(what, ["house", "tower", "new building"]).sum()
    a = rio.read_tif(chm)[0]; assert (a[house] == -9999).mean() > 0.95 and a.max() < 21 and rio.read_tif(dsm)[0].max() > 1959 and dsm.stat().st_mtime == dtm.stat().st_mtime == old
    with np.load(d["part"] / "t.npz") as z:
        assert z["n_first"].sum() == n_first and int(z["n_roof"]) == r["roof"] and n_gt2 - z["n_first_gt2"].sum() == r["roof"] - _second(d, laspy)
    with laspy.open(d["hag"] / "t_hag.laz") as f:
        c = np.concatenate([np.asarray(p.classification) for p in f.chunk_iterator(10**6)])
    assert (c[np.isin(what, ["house", "tower", "new building"])] == 6).mean() > 0.99 and not (c[what == "tree"] == 6).any() and lidar.process_tile(job)["status"].startswith("skipped")


def _second(d, laspy):
    """Roof returns that are not first returns, or are 2 m up or lower: marked, but never part of canopy cover."""
    with laspy.open(d["hag"] / "t_hag.laz") as f:
        extra = "HeightAboveGround" in list(f.header.point_format.dimension_names); n = 0
        for p in f.chunk_iterator(10**6):
            h = np.asarray(p["HeightAboveGround"] if extra else p.z); n += int(((np.asarray(p.classification) == 6) & ((np.asarray(p.return_number) != 1) | (h <= 2))).sum())
    return n
