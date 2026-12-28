"""Tests for the Basin-wide vegetation layers: blocks agree with one big run, and what goes in the geodatabase is what was found."""
import sys
from pathlib import Path

import numpy as np
import pytest
from osgeo import ogr

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tests"))
from src import rio, vegetation as veg  # noqa: E402
from src.io import load_config  # noqa: E402

M = load_config()["tree_test"]["methods"]["ofo_05m"]
X0, Y1, SIZE = 750000.0, 4310300.0, 300


def _forest(res, spacing, size, seed=1):
    """Paraboloid crowns on a jittered grid, like tests/test_trees.py but painted a crown at a time so large areas are quick."""
    rng = np.random.default_rng(seed); g = np.arange(spacing, size - spacing + 1, spacing); n = int(size / res); chm = np.zeros((n, n))
    x, y = (v.ravel() + rng.uniform(-1, 1, v.size) for v in np.meshgrid(g, g)); h = rng.uniform(8, 40, x.size)
    for a, b, k in zip(x, y, h):
        q = 1.2 + 0.07 * k; r0, r1, c0, c1 = (int(max(v, 0)) for v in ((b - q) / res, (b + q) / res + 1, (a - q) / res, (a + q) / res + 1))
        yy, xx = np.ogrid[r0:min(r1, n), c0:min(c1, n)]; d2 = (((xx + .5) * res - a) ** 2 + ((yy + .5) * res - b) ** 2) / q ** 2
        w = chm[r0:r1, c0:c1]; np.maximum(w, np.where(d2 <= 1, k * (1 - 0.6 * d2), 0), out=w)
    return chm, x, y, h


def _write(path, a, x0, y1, res):
    rio.write_tif(path, np.where(np.isfinite(a), np.round(a * 100), -9999), x0, y1, res, 26910, -9999, integer=True)
    return (str(path), (x0, y1 - a.shape[0] * res, x0 + a.shape[1] * res, y1))


@pytest.fixture(scope="module")
def forest(tmp_path_factory):
    """A 300 m forest saved as two tiles that share a slanted edge, the way UTM 11 tiles meet on a UTM 10 grid."""
    d = tmp_path_factory.mktemp("chm"); chm, x, y, h = _forest(0.5, spacing=6.0, size=SIZE)       # crowns touch, so watershed lines matter
    n = chm.shape[0]; slant = np.arange(n)[None, :] < 290 + np.arange(n)[:, None] * 0.03
    seam = np.abs(np.arange(n)[None, :] - (290 + np.arange(n)[:, None] * 0.03)) < 1               # cells both tiles have points in
    a, b = np.where(slant | seam, chm, np.nan), np.where(~slant | seam, chm, np.nan); a[seam] *= 0.6
    files = [_write(d / "a.tif", a[:, :320], X0, Y1, .5), _write(d / "b.tif", b[:, 280:], X0 + 140, Y1, .5)]
    dtm = d / "dtm.tif"; rio.write_tif(dtm, np.add.outer(np.arange(300.), np.zeros(300)) + 2000, X0, Y1, 1, 26910, -9999)
    return {"dir": d, "files": files, "chm": chm, "x": X0 + x, "y": Y1 - y, "h": h, "dtm": str(dtm)}


def _job(f, bounds, out, **kw):
    return {"id": out.stem, "bounds": bounds, "files": f["files"], "out": str(out), "method": M, "margin_m": 25, "epsg": 26910,
            "dtm": f["dtm"], "boundary": None, "buildings": None, **kw}


def _run(f, bounds, out, **kw):
    r = veg.detect_block(_job(f, bounds, out, **kw)); assert r["status"] == "ok", r
    return veg.load_block(out)


def test_overlapping_tiles_keep_the_taller_value(forest):
    got = veg.read_mosaic(forest["files"], (X0, Y1 - SIZE, X0 + SIZE, Y1), 0.5)
    assert np.isfinite(got).all() and np.abs(got - forest["chm"]).max() <= 0.0051


def test_area_outside_every_tile_is_empty(forest):
    got = veg.read_mosaic(forest["files"], (X0 - 10, Y1 - 10, X0 + 10, Y1 + 10), 0.5)
    assert got.shape == (40, 40) and np.isnan(got[:20]).all() and np.isnan(got[:, :20]).all() and np.isfinite(got[20:, 20:]).all()


def test_blocks_give_exactly_the_trees_of_one_big_run(forest, tmp_path):
    whole = _run(forest, (X0, Y1 - SIZE, X0 + SIZE, Y1), tmp_path / "whole.npz"); parts = []
    for i in range(3):
        for j in range(3):
            b = (X0 + 100 * j, Y1 - 100 * (i + 1), X0 + 100 * (j + 1), Y1 - 100 * i)
            parts.append(_run(forest, b, tmp_path / f"b{i}{j}.npz"))
    key = lambda t: {(x, y): (round(float(h), 3), float(a), w) for x, y, h, a, w in zip(t["x"], t["y"], t["height_m"], t["crown_m2"], t["wkb"])}
    joined = {}
    for p in parts:
        k = key(p); assert not joined.keys() & k.keys(); joined.update(k)
    assert len(joined) > 1000 and joined.keys() == key(whole).keys()
    same = [joined[k][:2] == v[:2] and ogr.CreateGeometryFromWkb(joined[k][2]).Equals(ogr.CreateGeometryFromWkb(v[2])) for k, v in key(whole).items()]
    assert all(same)


def test_each_crown_holds_its_own_top_and_crowns_do_not_overlap(forest, tmp_path):
    t = _run(forest, (X0 + 100, Y1 - 200, X0 + 200, Y1 - 100), tmp_path / "c.npz"); polys = [ogr.CreateGeometryFromWkb(w) for w in t["wkb"]]
    total = ogr.Geometry(ogr.wkbMultiPolygon)
    for x, y, a, g in zip(t["x"], t["y"], t["crown_m2"], polys):
        p = ogr.Geometry(ogr.wkbPoint); p.AddPoint_2D(float(x), float(y)); assert g.Contains(p) and g.GetArea() == pytest.approx(a); total.AddGeometry(g)
    assert total.UnionCascaded().GetArea() == pytest.approx(t["crown_m2"].sum())


def test_ground_elevation_comes_from_the_cell_under_the_top(forest, tmp_path):
    t = _run(forest, (X0, Y1 - 100, X0 + 100, Y1), tmp_path / "e.npz")
    assert np.array_equal(t["elev_m"], 2000 + np.floor(Y1 - t["y"]))


def test_boundary_drops_trees_and_buildings_only_flag_them(forest, tmp_path):
    area = (X0, Y1 - 100, X0 + 100, Y1); every = _run(forest, area, tmp_path / "all.npz")
    edge, roof = tmp_path / "edge.gpkg", tmp_path / "roof.gpkg"
    veg.save_polygons(edge, [rio.box(X0, Y1 - 100, X0 + 50, Y1)], 26910); veg.save_polygons(roof, [rio.box(X0, Y1 - 30, X0 + 30, Y1)], 26910)
    t = _run(forest, area, tmp_path / "cut.npz", boundary=str(edge), buildings=str(roof))
    assert len(t["x"]) == (every["x"] < X0 + 50).sum() > 20 and (t["x"] < X0 + 50).all()
    assert np.array_equal(t["on_building"], ((t["x"] < X0 + 30) & (t["y"] > Y1 - 30)).astype(int)) and t["on_building"].any()
    assert not every["on_building"].any()


def test_finished_block_is_skipped_until_settings_or_canopy_change(forest, tmp_path):
    import os
    out = tmp_path / "s.npz"; job = _job(forest, (X0, Y1 - 100, X0 + 100, Y1), out)
    assert [veg.detect_block(job)["status"] for _ in range(2)] == ["ok", "skipped"]
    assert veg.detect_block({**job, "method": {**M, "min_height_m": 20.0}})["status"] == "ok"
    assert veg.detect_block({**job, "method": {**M, "min_height_m": 20.0}})["status"] == "skipped"
    os.utime(out, (1, 1)); assert veg.detect_block({**job, "method": {**M, "min_height_m": 20.0}})["status"] == "ok"      # canopy is now newer


def test_block_without_trees_is_saved_empty(forest, tmp_path):
    t = _run(forest, (X0 + 1000, Y1 - 100, X0 + 1100, Y1), tmp_path / "none.npz")
    assert len(t["x"]) == 0 and t["wkb"] == []


def test_a_broken_block_reports_instead_of_raising(forest, tmp_path):
    r = veg.detect_block({**_job(forest, (X0, Y1 - 100, X0 + 100, Y1), tmp_path / "x.npz"), "files": [("missing.tif", (X0, Y1 - 50, X0 + 50, Y1))]})
    assert r["status"].startswith("error") and not (tmp_path / "x.npz").exists()


def test_blocks_cover_every_tile_once():
    tiles = [("a", (X0 + 10, Y1 - 900, X0 + 1500, Y1 - 5)), ("b", (X0 + 4990, Y1 - 3100, X0 + 5900, Y1 - 2950))]
    got = veg.block_list((X0, Y1), tiles, 1000, 25)
    assert [b["id"] for b in got] == ["r000_c000", "r000_c001", "r002_c004", "r002_c005", "r003_c004", "r003_c005"]
    assert got[1]["bounds"] == (X0 + 1000, Y1 - 1000, X0 + 2000, Y1) and [f[0] for f in got[1]["files"]] == ["a"]


def test_geodatabase_links_every_crown_to_its_top(forest, tmp_path):
    outs = []
    for j in range(3):
        outs.append(tmp_path / f"g{j}.npz"); _run(forest, (X0 + 100 * j, Y1 - 100, X0 + 100 * (j + 1), Y1), outs[-1])
    gdb = tmp_path / "t.gdb"
    with veg.geodatabase(gdb) as db:
        n = veg.write_trees(db, outs, 26910, "Tops", "Crowns")
    ds = ogr.Open(str(gdb)); tops, crowns = ds.GetLayer("Tops"), ds.GetLayer("Crowns")
    assert tops.GetFeatureCount() == crowns.GetFeatureCount() == n > 300 and rio._srs_epsg(tops.GetSpatialRef()) == 26910
    fields = ["tree_id", "height_m", "crown_m2", "crown_diam_m", "elev_m", "on_building"]
    assert [tops.GetLayerDefn().GetFieldDefn(i).GetName() for i in range(6)] == fields
    poly = {f["tree_id"]: (f.GetGeometryRef().Clone(), f["height_m"]) for f in crowns}; assert sorted(poly) == list(range(1, n + 1))
    for f in tops:
        g, h = poly[f["tree_id"]]; assert g.Contains(f.GetGeometryRef()) and h == f["height_m"]


def test_failed_build_leaves_the_last_geodatabase_alone(forest, tmp_path):
    out = tmp_path / "f.npz"; _run(forest, (X0, Y1 - 100, X0 + 100, Y1), out); gdb = tmp_path / "keep.gdb"
    with veg.geodatabase(gdb) as db:
        n = veg.write_trees(db, [out], 26910, "Tops", "Crowns")
    with pytest.raises(OSError):
        with veg.geodatabase(gdb) as db:
            veg.write_trees(db, [tmp_path / "missing.npz"], 26910, "Tops", "Crowns")
    assert ogr.Open(str(gdb)).GetLayer("Tops").GetFeatureCount() == n and [p.name for p in tmp_path.glob("*.gdb")] == ["keep.gdb"]


def test_adding_a_tile_redoes_the_block(forest, tmp_path):
    job = _job(forest, (X0 + 100, Y1 - 100, X0 + 200, Y1), tmp_path / "n.npz")
    one = veg.detect_block({**job, "files": forest["files"][:1]}); both = veg.detect_block(job)
    assert (one["status"], both["status"]) == ("ok", "ok") and both["trees"] > one["trees"]

def _folder(p, text):
    p.mkdir(); (p / "a.gdbtable").write_text(text); return p


def test_replacing_a_folder_waits_for_a_file_that_is_briefly_held(tmp_path):
    import threading
    import time
    new, dst = _folder(tmp_path / "x.copying", "new"), _folder(tmp_path / "x.gdb", "old"); held = open(new / "a.gdbtable")
    threading.Thread(target=lambda: (time.sleep(1), held.close())).start(); veg.replace_folder(new, dst, wait_s=10)
    assert (dst / "a.gdbtable").read_text() == "new" and [p.name for p in tmp_path.iterdir()] == ["x.gdb"]


@pytest.mark.parametrize("busy", ["x.copying", "x.gdb"])
def test_replacing_a_folder_that_stays_in_use_keeps_the_old_one(tmp_path, busy):
    new, dst = _folder(tmp_path / "x.copying", "new"), _folder(tmp_path / "x.gdb", "old")
    with open(tmp_path / busy / "a.gdbtable"):
        with pytest.raises(OSError, match="in use"):
            veg.replace_folder(new, dst, wait_s=1)
    assert (dst / "a.gdbtable").read_text() == "old"

# --- gaps ---------------------------------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def openings(tmp_path_factory):
    """Solid 20 m canopy with openings of known size: 60 x 40 m across a block edge, 30 x 30 m joined to it by a 4 m lane, and 15 x 15 m."""
    d = tmp_path_factory.mktemp("gap"); a = np.full((300, 300), 20.0)
    a[80:120, 70:130] = 0.5; a[85:115, 200:230] = 0; a[98:102, 130:200] = 0; a[200:215, 50:65] = 0; a[230:290, 230:290] = 0
    a[0:20] = np.nan; chm = d / "chm.tif"; rio.write_tif(chm, np.where(np.isfinite(a), a, -9999), X0, Y1, 1, 26910, -9999)
    lake = d / "lake.gpkg"; veg.save_polygons(lake, [rio.box(X0 + 230, Y1 - 290, X0 + 290, Y1 - 230)], 26910)
    return {"chm": str(chm), "exclude": str(lake)}


def _gaps(o, tmp_path, size, **rule):
    rule = {"canopy_under_m": 2, "min_width_m": 12, "min_acres": 0.1, **rule}; n = SIZE // size; files = []
    for i in range(n):
        for j in range(n):
            b = (X0 + size * j, Y1 - size * (i + 1), X0 + size * (j + 1), Y1 - size * i); out = tmp_path / f"m{size}_{i}{j}.tif"
            r = veg.gap_block({"id": out.stem, "bounds": b, "chm": o["chm"], "exclude": o["exclude"], "boundary": None, "rule": rule, "epsg": 26910, "out": str(out)})
            assert r["status"] == "ok", r; files.append(out)
    return veg.gap_polygons(files, tmp_path / f"m{size}.vrt", rule["min_acres"], 26910)


def test_gaps_have_the_right_size_and_a_narrow_lane_does_not_join_them(openings, tmp_path):
    g = _gaps(openings, tmp_path, 300); area = sorted(p.GetArea() for p in g)
    assert len(g) == 2 and area[0] == pytest.approx(900, rel=0.06) and area[1] == pytest.approx(2400, rel=0.06)         # rounded corners, lake and small opening left out


def test_gaps_do_not_depend_on_the_blocks(openings, tmp_path):
    one, many = (sorted(_gaps(openings, tmp_path, s), key=lambda p: p.GetArea()) for s in (300, 100))
    assert len(one) == len(many) and all(a.Equals(b) for a, b in zip(one, many))


def test_gap_width_rule_joins_openings_when_the_lane_is_wide_enough(openings, tmp_path):
    g = _gaps(openings, tmp_path, 300, min_width_m=4); assert len(g) == 1 and g[0].GetArea() == pytest.approx(2400 + 900 + 280, rel=0.02)


def test_gaps_are_written_with_their_size(openings, tmp_path):
    g = _gaps(openings, tmp_path, 300); gdb = tmp_path / "gaps.gdb"
    with veg.geodatabase(gdb) as db:
        assert veg.write_gaps(db, g, 26910, "Gaps") == 2
    ds = ogr.Open(str(gdb)); lyr = ds.GetLayer("Gaps")
    for f in lyr:
        assert f["acres"] == pytest.approx(f.GetGeometryRef().GetArea() / 4046.856, abs=0.0006)
