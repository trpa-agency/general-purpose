"""Tests for the server run: GDAL helpers, terrain math, and (when laspy is installed) the full synthetic chain."""
import importlib.util
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from osgeo import osr  # noqa: E402
from src import rio, terrain  # noqa: E402


def test_transformer_matches_osr_zone11_to_zone10():
    bounds = (240000.0, 4320000.0, 241000.0, 4321000.0)
    tr = rio.Transformer(26911, 26910, bounds)
    assert not tr.identity and tr.fit_err_m < 0.001
    rng = np.random.default_rng(0)
    x = rng.uniform(bounds[0], bounds[2], 2000); y = rng.uniform(bounds[1], bounds[3], 2000)
    fx, fy = tr.forward(x, y)
    ct = osr.CoordinateTransformation(rio.srs(26911), rio.srs(26910))
    ex = np.array(ct.TransformPoints(np.column_stack([x, y]).tolist()))
    assert np.abs(fx - ex[:, 0]).max() < 0.001 and np.abs(fy - ex[:, 1]).max() < 0.001
    bx, by = tr.inverse(fx, fy)
    assert np.abs(bx - x).max() < 0.002 and np.abs(by - y).max() < 0.002
    b = tr.bounds_dst(bounds)
    assert b[0] <= ex[:, 0].min() and b[2] >= ex[:, 0].max() and b[1] <= ex[:, 1].min() and b[3] >= ex[:, 1].max()


def test_tile_epsg_reads_3dep_compound_wkt():
    s = osr.SpatialReference(); s.SetFromUserInput("EPSG:6340+5703")

    class V: string = s.ExportToWkt()
    class H: vlrs = [V()]; evlrs = None
    assert rio.tile_epsg(H()) == 6340
    assert rio.Transformer(6340, 26910, (240000.0, 4320000.0, 241000.0, 4321000.0)).fit_err_m < 0.001


def test_source_tiles_first_folder_wins(tmp_path):
    sys.path.insert(0, str(ROOT / "scripts"))
    import lidar_server
    a, b = tmp_path / "archive", tmp_path / "extra"; (a / "sub").mkdir(parents=True); b.mkdir()
    for p in (a / "sub" / "t1.laz", a / "t2.laz", b / "T1.laz", b / "t3.laz", b / "t4.laz.part"):
        p.write_bytes(b"")
    assert lidar_server.source_tiles([a, b], "*.la[sz]") == [a / "sub" / "t1.laz", a / "t2.laz", b / "t3.laz"]


def test_transformer_identity():
    tr = rio.Transformer(26910, 26910, (0, 0, 1, 1))
    x, y = tr.forward(np.array([1.5]), np.array([2.5]))
    assert x[0] == 1.5 and y[0] == 2.5


def test_tif_roundtrip_and_rasterize(tmp_path):
    a = np.arange(12, dtype=float).reshape(3, 4)
    rio.write_tif(tmp_path / "a.tif", a, 760000, 4300000, 10, 26910, -9999)
    b, (x0, y1, res), epsg, nod = rio.read_tif(tmp_path / "a.tif")
    assert np.array_equal(a, b) and (x0, y1, res) == (760000, 4300000, 10) and epsg == 26910 and nod == -9999
    m = rio.rasterize([rio.box(760010, 4299980, 760030, 4300000)], (3, 4), 760000, 4300000, 10, 26910, all_touched=False)
    assert m.sum() == 4 and m[0, 1] and m[1, 2] and not m[2, 0]


def _plane(nr, nc, res, dzdx, dzdy):
    yy, xx = np.mgrid[0:nr, 0:nc]
    return 2000 + dzdx * xx * res - dzdy * yy * res            # rows run north to south


def test_percent_slope_is_rise_over_run(tmp_path):
    z = _plane(40, 40, 1.0, 0.0, 0.5) + 2000; rio.write_tif(tmp_path / "dem.tif", z.astype("float32"), 750000, 4300000, 1.0, 26910, -9999.0)       # rises 1 m in every 2 m
    rio.dem_cog(tmp_path / "dem.tif", tmp_path / "pct.tif", "slope_pct"); rio.dem_cog(tmp_path / "dem.tif", tmp_path / "deg.tif", "slope")
    a = rio.read_tif(tmp_path / "pct.tif")[0][2:-2, 2:-2]; b = rio.read_tif(tmp_path / "deg.tif")[0][2:-2, 2:-2]
    assert np.abs(a - 50).max() < 0.05 and np.abs(b - 26.565).max() < 0.05
    p = terrain.terrain_products(z, 1.0, 750000, 4300000, 26910, tpi_radii_m=(5,)); assert np.abs(p["slope_pct"][2:-2, 2:-2] - 50).max() < 0.05
    hole = z.copy(); hole[20, 20] = np.nan; q = terrain.terrain_products(hole, 1.0, 750000, 4300000, 26910, tpi_radii_m=(5,))
    assert np.array_equal(np.isnan(q["slope_pct"]), np.isnan(q["slope_deg"])) and np.isnan(q["slope_pct"][19, 19])

def test_aspect_slope_conventions():
    res = 10.0
    s, a, flat = terrain.horn_slope_aspect(_plane(20, 20, res, 0.0, 0.5), res)   # rises to the north: faces south
    assert np.allclose(s[5:-5, 5:-5], np.degrees(np.arctan(0.5)), atol=1e-6)
    assert np.allclose(a[5:-5, 5:-5], 180.0, atol=1e-6)
    _, a, _ = terrain.horn_slope_aspect(_plane(20, 20, res, 0.3, 0.0), res)       # rises to the east: faces west
    assert np.allclose(a[5:-5, 5:-5], 270.0, atol=1e-6)
    _, _, flat = terrain.horn_slope_aspect(np.full((5, 5), 2000.0), res)
    assert flat.all()
    hole = _plane(9, 9, res, 0.0, 0.5); hole[4, 4] = np.nan
    s, *_ = terrain.horn_slope_aspect(hole, res)
    assert np.isnan(s[3:6, 3:6]).all() and np.isfinite(s[0:3]).all()                   # a hole takes its neighbours and itself


def test_hli_southwest_warmer_than_northeast():
    sw = terrain.heat_load_index(np.array(30.0), np.array(225.0), 39.0)
    ne = terrain.heat_load_index(np.array(30.0), np.array(45.0), 39.0)
    flat = terrain.heat_load_index(np.array(0.0), np.array(-1.0), 39.0)
    assert sw > flat > ne and 0 < ne < 1.5 and 0 < sw < 1.5


def test_terrain_products_plane(tmp_path):
    res = 10.0
    dem = _plane(80, 80, res, 0.0, 0.5)
    water = np.zeros_like(dem, dtype=bool); water[:, 0] = True
    p = terrain.terrain_products(dem, res, 760000, 4300000, 26910, water=water, tpi_radii_m=(50,))
    core = (slice(10, -10), slice(10, -10))
    assert np.allclose(p["northness"][core], -1, atol=1e-5) and np.allclose(p["eastness"][core], 0, atol=1e-5)
    assert np.abs(p["tpi_50m"][core]).max() < 1e-3                              # a plane has no relief
    assert p["dist_water_m"][0, 5] == pytest.approx(50.0)
    assert set(p) >= {"elev_m", "slope_deg", "aspect_deg", "northness", "eastness", "hli", "tpi_50m", "dist_water_m"}


@pytest.mark.skipif(importlib.util.find_spec("laspy") is None, reason="laspy not installed")
def test_full_synthetic_chain():
    sys.path.insert(0, str(ROOT / "scripts"))
    import lidar_server
    lidar_server.main(["all", "--synthetic"])
    out = ROOT / "outputs" / "_synthetic"
    pub = out / "publish"
    assert (out / "preflight_summary.txt").read_text().count("EPSG 26911") >= 1
    dtm_tiles = sorted((pub / "dtm_1m_tiles").glob("*_dtm1m.tif"))
    assert len(dtm_tiles) == 4 and (pub / "dtm_1m_tiles" / "dtm_2022_1m.vrt").exists()
    a, (x0, y1, res), epsg, nod = rio.read_tif(dtm_tiles[0])
    assert epsg == 26910 and res == 1 and x0 > 700000                          # reprojected from zone 11 to zone 10
    v = a[a != nod]
    assert v.size > 0.9 * a.size * 0.9 and 2350 < np.median(v) < 2500          # synthetic ground is about 2400 m
    chm, *_ = rio.read_tif(sorted((pub / "chm_1m_tiles").glob("*.tif"))[0])
    assert 5 < np.percentile(chm[chm != nod], 90) < 40
    dsm, *_ = rio.read_tif(sorted((pub / "dsm_1m_tiles").glob("*.tif"))[0])
    assert np.median(dsm[dsm != nod]) > np.median(v)
    for name in ("dtm", "dsm", "chm"):                                         # every tile cell is in the Basin raster, unchanged
        big, (bx, by, br), epsg, bn = rio.read_tif(pub / "basin_1m" / f"lidar2022_{name}_1m.tif"); used = 0
        assert epsg == 26910 and br == 1
        for t in (pub / f"{name}_1m_tiles").glob("*.tif"):
            a, (tx, ty, _), _, n = rio.read_tif(t); r, c = int(by - ty), int(tx - bx); ok = a != n; used += ok.sum()
            assert np.array_equal(big[r:r + a.shape[0], c:c + a.shape[1]][ok], a[ok])
        assert used == (big != bn).sum()                                       # and tiles do not overlap
    dem, _, _, dn = rio.read_tif(pub / "basin_1m" / "lidar2022_dtm_1m.tif"); dem[dem == dn] = np.nan
    sl, _, epsg, sn = rio.read_tif(pub / "basin_1m" / "lidar2022_slope_1m.tif"); want, *_ = terrain.horn_slope_aspect(dem, 1.0)
    ok = np.isfinite(want); ok[[0, -1]] = False; ok[:, [0, -1]] = False
    assert epsg == 26910 and sl.shape == dem.shape and ok.sum() > 1e5 and np.abs(sl[ok] - want[ok]).max() < 0.05
    pc, _, epsg, pn = rio.read_tif(pub / "basin_1m" / "lidar2022_slope_pct_1m.tif"); full = 100 * np.tan(np.radians(want))       # the same slope in percent
    assert epsg == 26910 and pn == sn and ((pc == pn) == (sl == sn)).all() and (np.abs(pc[ok] - full[ok]) / np.maximum(full[ok], 1)).max() < 0.01
    hs, _, _, hn = rio.read_tif(pub / "basin_1m" / "lidar2022_hillshade_1m.tif")
    assert hn == 0 and hs.shape == dem.shape and hs.max() <= 255 and (hs[ok] > 0).all() and not list((out / "basin_1m").glob("*.raw*"))
    chm, corner, _, bn = rio.read_tif(pub / "basin_1m" / "lidar2022_chm_1m.tif"); lay = {}
    for k in ("cover", "cover5m", "midcanopy"):                                # 1 m structure: same cells as the canopy height, whole percents
        a, at, epsg, nod = rio.read_tif(pub / "basin_1m" / f"lidar2022_{k}_1m.tif"); v = a[a != nod]; lay[k] = np.where(a == nod, np.nan, a)
        assert epsg == 26910 and a.shape == chm.shape and at == corner and v.size > 1e4 and v.min() >= 0 and v.max() <= 100 and (v == np.rint(v)).all() and not (chm[a != nod] == bn).any()
    ok = np.isfinite(lay["cover"]); assert (lay["cover5m"][ok] <= lay["cover"][ok]).all() and ((lay["cover"] > 0) == (chm > 2))[ok].mean() > 0.995       # canopy where the tallest return is canopy
    for f in lidar_server.METRIC_NAMES.values():
        assert (pub / "metrics_30m" / f).exists()
    for k in ("slope_deg", "northness", "eastness", "hli", "tpi_150m"):
        assert (pub / "terrain_10m" / f"lidar2022_{k}_10m.tif").exists()
    f30, *_ = rio.read_tif(pub / "fuels_30m" / "lidar2022_cbd_30m.tif"); f30 = f30[f30 > 0]
    assert f30.size > 500 and 0.01 < np.median(f30) < 1
    cc, (fx, fy, fr), epsg, nod = rio.read_tif(pub / "fuels_landfire_grid" / "lidar2022_cc_landfire_units.tif")
    assert epsg == 5070 and fr == 30 and (fx + 2362395) % 30 == 0 and (3267405 - fy) % 30 == 0 and nod == -9999
    el, *_ = rio.read_tif(pub / "fuels_landfire_grid" / "lidar2022_elev_m.tif")
    assert el.shape == cc.shape and 2350 < np.median(el[el > 0]) < 2550
    for folder, code in (("height_stats_30m", 26910), ("sig_package", 5070)):
        names = {p.stem.replace("lidar2022_", "") for p in (pub / folder).glob("*.tif")}
        assert names >= {f"{s}_{k}" for s in ("all", "gt2") for k in ("mean", "median", "sd", "cv", "max", "skew", "kurt", "p10", "p25", "p75", "p90")}
        assert names >= {"cover_gt2m_pct", "understory_frac_2_8m", "elev_m", "slope_deg", "aspect_deg", "hli", "hsp_standardized", "hsp_as_coded"}
        m, _, epsg, nod = rio.read_tif(pub / folder / "lidar2022_gt2_mean.tif"); hi, *_ = rio.read_tif(pub / folder / "lidar2022_gt2_max.tif")
        ok = m != nod
        assert epsg == code and ok.sum() > 500 and (m[ok] >= 2).all() and (m[ok] <= hi[ok]).all()
    ours, *_ = rio.read_tif(pub / "height_stats_30m" / "lidar2022_cover_gt2m_pct.tif"); merged, *_ = rio.read_tif(pub / "metrics_30m" / "lidar2022_cover_30m.tif")
    both = (ours >= 0) & (merged >= 0)
    assert both.sum() > 500 and np.abs(ours[both] - merged[both]).max() < 0.01           # the LAZ on F: gives the same cover as the tile run


@pytest.mark.skipif(importlib.util.find_spec("laspy") is None, reason="laspy not installed")
def test_tree_methods_on_synthetic_tiles():
    """Runs on the files the full synthetic chain leaves behind."""
    import pandas as pd
    from osgeo import ogr
    out = ROOT / "outputs" / "_synthetic"
    if not (out / "basin_1m" / "lidar2022_chm_1m.tif").exists():
        pytest.skip("run the full synthetic chain first")
    sys.path.insert(0, str(ROOT / "scripts"))
    import lidar_server
    lidar_server.main(["treetest", "--synthetic", "--limit", "2"])
    t = pd.read_csv(out / "tree_test" / "tree_test_summary.csv")
    assert len(t) == 2 * 4 and (t["tops_per_ac_5m"] > 0).all() and t["median_crown_diam_m"].notna().all()
    at_1m = t["method"].str.endswith("_1m")
    assert (t["crown_share_of_area_pct"][at_1m] > 40).all() and (t["pct_cells_empty"][at_1m] < 30).all()
    assert (t["pct_cells_empty"][~at_1m] > 30).all()                     # about 1 return per m2 is too sparse for 0.5 m, and the table says so
    ds = ogr.Open(str(out / "tree_test" / f"{t['tile'].iloc[0]}_trees.gpkg"))
    for m in t["method"].unique():
        assert ds.GetLayer(f"tops_{m}").GetFeatureCount() == ds.GetLayer(f"crowns_{m}").GetFeatureCount() > 0


@pytest.mark.skipif(importlib.util.find_spec("laspy") is None, reason="laspy not installed")
def test_vegetation_layers_on_synthetic_tiles():
    """Runs on the files the full synthetic chain leaves behind."""
    import pandas as pd
    from osgeo import ogr
    out = ROOT / "outputs" / "_synthetic"; gdb = "vegetation/Vegetation_LiDAR_2022.gdb"
    if not (out / "publish" / gdb).exists():
        pytest.skip("run the full synthetic chain first")
    ds = ogr.Open(str(out / "publish" / gdb)); names = ("TreeTops_LiDAR_2022", "TreeCrowns_LiDAR_2022", "CanopyGaps_LiDAR_2022")
    tops, crowns, gaps = (ds.GetLayer(n) for n in names); assert tops.GetFeatureCount() == crowns.GetFeatureCount() > 500 and gaps is not None
    t = np.array([(f.GetGeometryRef().GetX(), f.GetGeometryRef().GetY(), f["height_m"], f["elev_m"], f["crown_m2"]) for f in tops], dtype=float); assert len(np.unique(t[:, :2], axis=0)) == len(t)
    chm, (x0, y1, _), _, nod = rio.read_tif(out / "basin_1m" / "lidar2022_chm_1m.tif"); chm[chm == nod] = np.nan
    r, c = (y1 - t[:, 1]).astype(int), (t[:, 0] - x0).astype(int); near = np.nanmax([chm[np.clip(r + i, 0, len(chm) - 1), np.clip(c + j, 0, chm.shape[1] - 1)] for i in (-1, 0, 1) for j in (-1, 0, 1)], axis=0)
    assert np.median(np.abs(near - t[:, 2])) < 0.5 and (t[:, 2] >= 5).all() and 2350 < np.nanmedian(t[:, 3]) < 2500 and np.isnan(t[:, 3]).mean() < 0.02        # heights agree with the 1 m canopy raster
    s = pd.read_csv(out / "publish" / "vegetation" / "vegetation_summary.csv").set_index("measure")["value"]; assert int(s["trees"]) == len(t)
    sys.path.insert(0, str(ROOT / "scripts"))
    import lidar_server
    done = sorted((ROOT / "data" / "processed" / "_synthetic" / "vegetation" / "blocks").glob("*.npz")); before = [p.stat().st_mtime_ns for p in done]
    lidar_server.main(["trees", "--synthetic"]); assert done and [p.stat().st_mtime_ns for p in done] == before              # finished work is kept
