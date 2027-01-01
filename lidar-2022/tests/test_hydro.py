"""Tests for hydro enforcement: water gets through road fills, and hills and ponds are left alone. No ArcGIS needed."""
import heapq
import sys
from pathlib import Path

import numpy as np
from osgeo import gdal, ogr

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src import hydro, rio  # noqa: E402

RULE = {"min_cut_m": 0.5, "min_cut_m2": 8, "max_cut_width_m": 12, "min_depth_m": 0.15, "min_pond_m2": 20, "max_length_m": 60, "max_height_m": 6, "stream_cut_m": 0.3, "stream_cut_length_m": 80, "stream_within_m": 15, "stream_fill_m2": 1000}


def _fill(z):
    """Priority flood; what arcpy's Fill does."""
    out = np.full(z.shape, np.inf); q = []; nr, nc = z.shape
    for r in range(nr):
        for c in range(nc):
            if r in (0, nr - 1) or c in (0, nc - 1):
                out[r, c] = z[r, c]; heapq.heappush(q, (z[r, c], r, c))
    while q:
        v, r, c = heapq.heappop(q)
        for i in range(max(r - 1, 0), min(r + 2, nr)):
            for j in range(max(c - 1, 0), min(c + 2, nc)):
                if out[i, j] == np.inf:
                    out[i, j] = max(z[i, j], v); heapq.heappush(q, (out[i, j], i, j))
    return out


def _valley(road=True, height=3.0):
    """A stream runs down the middle to the bottom edge. A road fill 8 m wide crosses it."""
    r, c = np.mgrid[0:120, 0:80].astype(float); z = 100 - 0.05 * r + 0.1 * np.abs(c - 40)
    if road:
        z[60:68] = np.maximum(z[60:68], 97 + height)
    return z


def test_2010_culverts_are_reused_only_where_2022_still_has_the_fill():
    z = _valley(); old = _valley(); old[59:69, 39:42] = _valley(False)[59:69, 39:42]           # 2010: same road, cut open at the culvert
    paved = np.zeros(z.shape, bool); paved[60:68] = True; a, n = hydro.reuse_cuts(z, old, paved, 1.0, RULE); assert n == 1 and np.allclose(a[60:68, 40], old[60:68, 40]) and np.array_equal(a[60:68, :30], z[60:68, :30])
    assert _fill(a)[40, 40] - a[40, 40] < 0.01 < _fill(z)[59, 40] - z[59, 40]
    gone = _valley(False); assert np.array_equal(hydro.reuse_cuts(gone, old, paved, 1.0, RULE)[0], gone)                 # the road was removed since: nothing to open


def test_a_cut_away_from_pavement_is_not_a_culvert():
    z = _valley(); old = _valley(); old[59:69, 39:42] = _valley(False)[59:69, 39:42]; a, n = hydro.reuse_cuts(z, old, np.zeros(z.shape, bool), 1.0, RULE); assert n == 0 and np.array_equal(a, z)


def _creek_beside_a_lot(blocked):
    """A creek in a channel 5 m wide, by turns 1 m and 0.4 m deep. In the blocked rows 2022 shows it level with the ground beside it, which falls away, so water leaves and no pond forms."""
    r, c = np.mgrid[0:200, 0:80].astype(float); z = 100 - 0.05 * r - 0.01 * np.abs(c - 40); old = z.copy()
    for k in range(200):
        old[k, 38:43] -= 0.4 if (k // 8) % 2 else 1.0
    new = old.copy(); new[blocked[0]:blocked[1]] = z[blocked[0]:blocked[1]]
    near = np.zeros(z.shape, bool); near[:, 25:56] = True; return new, old, near


def test_a_short_blockage_on_a_mapped_stream_is_opened_whole():
    z, old, near = _creek_beside_a_lot((60, 100)); none = np.zeros(z.shape, bool); a, n = hydro.reuse_cuts(z, old, none, 1.0, RULE, near)
    assert n == 1 and np.allclose(a[62:98, 38:43], old[62:98, 38:43]) and np.array_equal(a[:, :30], z[:, :30])            # the shallow stretches too, or water still leaves between the deep ones
    a, n = hydro.reuse_cuts(z, old, none, 1.0, RULE, none); assert n == 0 and np.array_equal(a, z)                       # the same ground with no stream mapped is left alone


def test_a_long_filled_creek_was_moved_and_stays_filled():
    z, old, near = _creek_beside_a_lot((20, 180)); a, n = hydro.reuse_cuts(z, old, np.zeros(z.shape, bool), 1.0, RULE, near); assert n == 0 and np.array_equal(a, z)


def test_a_moved_creek_filled_in_pieces_stays_filled():
    """Parts of the old Upper Truckee channel near the airport were filled after 2010. Low spots left in the fill split it into short pieces, and each one alone looks like a blockage."""
    r, c = np.mgrid[0:400, 0:80].astype(float); z = 100 - 0.05 * r - 0.01 * np.abs(c - 40); old = z.copy(); old[:, 36:45] -= 1.0
    for k in range(40, 400, 50):
        z[k:k + 6, 36:45] = old[k:k + 6, 36:45]
    near = np.zeros(z.shape, bool); near[:, 25:56] = True; a, n = hydro.reuse_cuts(z, old, np.zeros(z.shape, bool), 1.0, RULE, near); assert np.array_equal(a[:300], z[:300])      # past row 300 the grid ends inside the 100 m that is looked at


def test_a_filled_channel_is_not_a_culvert():
    """A wide old channel filled in since 2010 is real change. Reopening it would send water down a path that is gone."""
    z = np.full((100, 100), 50.0); old = z.copy(); old[:, 40:60] = 48
    a, n = hydro.reuse_cuts(z, old, np.ones(z.shape, bool), 1.0, RULE); assert n == 0 and np.array_equal(a, z)


def test_a_road_with_no_2010_cut_is_opened_at_the_cheapest_place():
    z = _valley(); z[60:68, 50:54] -= 0.4                                                     # a low spot in the fill beside the stream does not win: the stream line is still less digging
    a, cuts = hydro.breach(z, _fill(z), 1.0, RULE); f = _fill(a); low = np.argwhere(a < z - 0.01)
    assert len(cuts) == 1 and (f - a).max() < 0.15 and 58 <= low[:, 0].min() and low[:, 0].max() <= 69 and np.ptp(low[:, 1]) <= 14 and (a <= z).all()


def test_hills_ponds_and_deep_holes_are_left_to_filling():
    z = _valley(height=12.0); a, cuts = hydro.breach(z, _fill(z), 1.0, RULE); assert not cuts and np.array_equal(a, z)       # deeper than any culvert this rule allows
    z = _valley(False); z[30, 40] -= 0.1; a, cuts = hydro.breach(z, _fill(z), 1.0, RULE); assert not cuts                    # a dimple


def test_stream_order_and_drainage_units():
    assert hydro.cells_for_acres(10, 1.0) == 40469 and hydro.cells_for_acres(10, 2.0) == 10117


def _steepest(z):
    """D8 codes on ground with no flats or pits inside; edge cells drain off the grid."""
    nr, nc = z.shape; d = np.zeros(z.shape, np.uint8)
    for r in range(nr):
        for c in range(nc):
            best = 0
            for code, (dr, dc) in hydro.STEP.items():
                i, j = r + dr, c + dc; s = (z[r, c] - z[i, j]) / np.hypot(dr, dc) if 0 <= i < nr and 0 <= j < nc else (1e-9 if r in (0, nr - 1) or c in (0, nc - 1) else -1)
                if s > best:
                    best = s; d[r, c] = code
    return d


def test_accumulation_matches_following_every_drop():
    rng = np.random.default_rng(0); z = _fill(rng.random((40, 50)) + np.add.outer(np.arange(40) * 0.05, np.arange(50) * 0.02)); z += 1e-6 * np.add.outer(np.arange(40), np.arange(50)); d = _steepest(z); want = np.zeros(z.shape, int)
    for r in range(40):
        for c in range(50):
            i, j, seen = r, c, 0
            while d[i, j] and seen < 5000:
                dr, dc = hydro.STEP[int(d[i, j])]; i, j, seen = i + dr, j + dc, seen + 1
                if not (0 <= i < 40 and 0 <= j < 50) or not d[i, j]:
                    break
                want[i, j] += 1
    got = hydro.accumulate(d); assert want.max() > 50 and np.array_equal(got[d > 0], want[d > 0])


def _write(path, a, x0=760000.0, y1=4310000.0):
    from src import rio
    rio.write_tif(path, np.where(np.isfinite(a), a, -9999), x0, y1, 1.0, 26910, -9999); return str(path)


def test_lakes_get_a_surface_and_lake_tahoe_stays_out(tmp_path):
    from src import rio
    z = np.add.outer(np.arange(200) * -0.1, np.zeros(150)) + 2000; z[60:80, 60:90] = np.nan; z[170:] = np.nan; dtm = _write(tmp_path / "dtm.tif", z); ws = rio.box(760010, 4309825, 760140, 4309990); tahoe = rio.box(759000, 4309000, 761000, 4309830)
    hydro.watershed_ground(dtm, ws, tahoe, 5, 26910, tmp_path / "g.tif"); g, (x0, y1, _), _, _ = rio.read_tif(tmp_path / "g.tif"); at = lambda x, y: g[int(y1 - y), int(x - x0)]
    assert at(760075, 4309930) == np.float32(np.nanmin(z[59:81, 59:91])) and at(760075, 4309827) == -9999 and at(760075, 4309900) != -9999 and at(760140 + 4, 4309900) != -9999


def test_cuts_from_two_blocks_open_a_road_fill_on_their_edge(tmp_path):
    from src import rio
    z = _valley(); g = _write(tmp_path / "g.tif", z); f = _write(tmp_path / "f.tif", _fill(z)); jobs = [{"id": k, "bounds": b, "ground": g, "filled": f, "old": None, "offsets": None, "rule": RULE, "out": str(tmp_path / f"{k}.npz")}
                                                                                                         for k, b in (("a", (760000, 4309940, 760080, 4310000)), ("b", (760000, 4309880, 760080, 4309940)))]
    done = [hydro.breach_block(j) for j in jobs]; assert [r["status"] for r in done] == ["ok", "ok"] and sum(r["cuts"] for r in done) == 1, done
    hydro.lower(g, [j["out"] for j in jobs], 26910, tmp_path / "e.tif"); e = rio.read_tif(tmp_path / "e.tif")[0]; assert (_fill(e) - e).max() < 0.15 < (_fill(z) - z).max()


def test_culverts_come_through_when_2010_sits_to_one_side(tmp_path):
    """Files in, file out: 2010 is 0.75 m east, 0.7 m south, and 0.2 m high of 2022. The one real culvert is cut in at its true place, and the steep road bank makes no false ones."""
    from scipy import ndimage as nd
    n = 400; r, c = np.mgrid[0:n, 0:n].astype(float); z = 100 + 0.5 * np.abs(c - 200) + 0.01 * (n - r); z[190:202] = np.maximum(z[190:202], 108); cut = z.copy(); cut[186:206, 199:202] = (100 + 0.01 * (n - r))[186:206, 199:202]
    z[:, 330:] += np.clip((c[:, 330:] - 330) * 1.2, 0, 12); cut[:, 330:] += np.clip((c[:, 330:] - 330) * 1.2, 0, 12); paved = np.zeros(z.shape, "float32"); paved[192:200] = 1; paved[:, 326:334] = 1
    old = nd.shift(cut, (0.7, 0.75), order=1, mode="nearest") + 0.2; f = {k: str(tmp_path / f"{k}.tif") for k in ("dtm", "old")}; rio.write_tif(f["dtm"], z, 760000.0, 4310000.0, 1.0, 26910, -9999); rio.write_tif(f["old"], old, 760000.0, 4310000.0, 1.0, 26910, -9999)
    lanes = str(tmp_path / "p.gpkg"); ds = ogr.GetDriverByName("GPKG").CreateDataSource(lanes); lay = ds.CreateLayer("p", rio.srs(26910), ogr.wkbPolygon)
    for g in (rio.box(760000, 4309800, 760400, 4309808), rio.box(760326, 4309600, 760334, 4310000)):
        q = ogr.Feature(lay.GetLayerDefn()); q.SetGeometry(g); lay.CreateFeature(q)
    ds = lay = None; m = {"x0": 760000.0, "y1": 4310000.0, "base": [-0.75, 0.7], "parts": [(0, 0)], "part": np.zeros((2, 2), "int16"), "up": np.full((2, 2), -0.2, "float32")}
    j = {"id": "a", "bounds": (760000.0, 4309600.0, 760400.0, 4310000.0), "dtm": f["dtm"], "old": f["old"], "offsets": m, "paved": lanes, "water": lanes, "streams": lanes, "rule": RULE, "epsg": 26910, "out": str(tmp_path / "o.tif")}
    got = hydro.cut_block(j); assert got["status"] == "ok" and got["cuts"] == 1, got; a = gdal.Open(j["out"]).ReadAsArray(); assert a[195, 200] < 103 and np.array_equal(a[:, 300:], z[:, 300:].astype("float32")) and np.array_equal(a[:, :150], z[:, :150].astype("float32"))


def test_ground_the_2022_survey_missed_comes_from_2010(tmp_path):
    """USGS stopped short of the Basin line in the northeast. 2010 fills that in at 2022's height, and a lake with no 2022 ground is left alone."""
    n = 300; r, c = np.mgrid[0:n, 0:n].astype(float); z = 100 + 0.3 * (n - r) + 0.1 * c; new = z.copy(); new[:80] = np.nan; new[200:240, 200:240] = np.nan
    f = {k: str(tmp_path / f"{k}.tif") for k in ("dtm", "old")}; rio.write_tif(f["dtm"], np.where(np.isfinite(new), new, -9999), 760000.0, 4310000.0, 1.0, 26910, -9999); rio.write_tif(f["old"], z + 0.2, 760000.0, 4310000.0, 1.0, 26910, -9999)
    shapes = {"paved": rio.box(760000, 4309750, 760001, 4309751), "streams": rio.box(760000, 4309750, 760001, 4309751), "water": rio.box(760200, 4309760, 760240, 4309800)}; p = {}
    for k, g in shapes.items():
        p[k] = str(tmp_path / f"{k}.gpkg"); ds = ogr.GetDriverByName("GPKG").CreateDataSource(p[k]); lay = ds.CreateLayer("p", rio.srs(26910), ogr.wkbPolygon); q = ogr.Feature(lay.GetLayerDefn()); q.SetGeometry(g); lay.CreateFeature(q); ds = lay = q = None
    m = {"x0": 760000.0, "y1": 4310000.0, "base": [0, 0], "parts": [(0, 0)], "part": np.zeros((2, 2), "int16"), "up": np.full((2, 2), -0.2, "float32")}
    j = {"id": "a", "bounds": (760000.0, 4309700.0, 760300.0, 4310000.0), "dtm": f["dtm"], "old": f["old"], "offsets": m, **p, "rule": RULE, "epsg": 26910, "out": str(tmp_path / "o.tif")}
    got = hydro.cut_block(j); a = gdal.Open(j["out"]).ReadAsArray().astype(float); assert got["status"] == "ok" and got["from_2010"] == 80 * n, got
    assert np.allclose(a[2:78, 2:-2], z[2:78, 2:-2], atol=0.02) and (a[205:235, 205:235] == -9999).all() and np.allclose(a[90:190], z[90:190], atol=1e-3)


def _covered_channel():
    """A creek 1.5 m deep runs south and is covered for 35 m. Beside the cover the bank is low, so the shortest way out is sideways into a lower lot. 2010 has the channel open."""
    n = 220; r, c = np.mgrid[0:n, 0:n].astype(float); land = 110 - 0.01 * r - np.where(c > 118, np.clip((c - 118) * 0.4, 0, 2.2), 0); bed = np.abs(c - 100) <= 2; open_ = np.where(bed, 108.5 - 0.01 * r, land); covered = open_.copy()
    s = bed & (r >= 90) & (r < 125); covered[s] = land[s]; return covered, open_


def test_a_blocked_creek_follows_the_channel_2010_shows_open():
    z, open_ = _covered_channel(); a, cuts = hydro.breach(z, _fill(z), 1.0, RULE); assert len(cuts) == 1 and np.array_equal(a[100:115, 98:103], z[100:115, 98:103]), "on its own the cut goes sideways into the lot"
    b, cuts = hydro.breach(z, _fill(z), 1.0, RULE, guide=open_); assert len(cuts) == 1 and b[90:125, 98:103].min(1).max() < 108, "with 2010 to guide it, the cut follows the creek"
    assert np.array_equal(b[:, 110:], z[:, 110:])


def test_2010_changes_nothing_where_water_is_not_blocked():
    n = 150; r, c = np.mgrid[0:n, 0:n].astype(float); z = 100 - 0.05 * r; old = z.copy(); old[:, 40:44] -= 2                 # an old channel, filled in since
    a, cuts = hydro.breach(z, _fill(z), 1.0, RULE, guide=old); assert not cuts and np.array_equal(a, z)


# --- lines that cross lakes ---

def _path(*xy):
    g = ogr.Geometry(ogr.wkbLineString)
    for x, y in xy:
        g.AddPoint_2D(float(x), float(y))
    return g


def test_the_share_of_a_line_inside_lakes_is_by_length():
    lakes = [rio.box(100, 0, 200, 100), rio.box(300, 0, 350, 100)]; boxes = hydro.lake_boxes(lakes)
    assert abs(hydro.lake_share(_path((0, 50), (400, 50)), lakes, boxes) - 0.375) < 1e-9                    # 100 m and 50 m of 400 m
    assert hydro.lake_share(_path((110, 10), (190, 90)), lakes, boxes) == 1.0 and hydro.lake_share(_path((0, 500), (400, 500)), lakes, boxes) == 0.0
    assert hydro.lake_share(_path((0, 50), (400, 50)), [], hydro.lake_boxes([])) == 0.0


def test_lake_tahoe_is_not_one_of_the_lakes():
    tahoe = rio.box(0, 0, 1000, 1000); pond, tahoe_from_another_map, lagoon = rio.box(2000, 0, 2100, 100), rio.box(-20, -20, 1010, 1010), rio.box(900, 400, 1300, 600)
    assert [g.GetEnvelope() for g in hydro.other_lakes([pond, tahoe_from_another_map, lagoon], tahoe)] == [pond.GetEnvelope(), lagoon.GetEnvelope()]


def _three_lines(path):
    """A creek, a line that runs 1,000 of its 1,200 m across a lake, and a creek whose last 200 of 800 m are in the lake. Rows: shape, order, acres, meters along the cells, drop."""
    rows = [(_path((0, 500), (900, 500)), 1, 10.0, 900.0, 9.0), (_path((900, 500), (1300, 500), (2100, 500)), 2, 50.0, 1320.0, 0.0), (_path((400, 100), (1000, 100), (1200, 100)), 1, 8.0, 800.0, 4.0)]
    hydro._save_lines(path, rows, "A Creek", 26910); return rio.box(1000, 0, 2000, 1000)


def test_flow_lines_that_are_mostly_in_a_lake_are_marked_and_every_line_gets_its_lake_feet(tmp_path):
    lake = _three_lines(tmp_path / "a.gpkg"); ds = ogr.GetDriverByName("GPKG").CreateDataSource(str(tmp_path / "out.gpkg")); n, by_order = hydro.write_lines(ds, [tmp_path / "a.gpkg"], "FlowLines", 26910, [lake], 0.5)
    rows = [(f["line_id"], f["in_lake"], f["lake_ft"], f["length_ft"]) for f in ds.GetLayerByName("FlowLines")]; ft = 3.2808399
    assert n == 3 and [r[:2] for r in rows] == [(1, "No"), (2, "Yes"), (3, "No")]
    assert np.allclose([r[2] for r in rows], [0.0, 1320 * ft * 1000 / 1200, 800 * ft * 200 / 800], atol=0.2)           # the share of the shape, times the length along the cells
    one, two = by_order[1], by_order[2]; mi = ft / 5280
    assert np.isclose(one["miles"], 1700 * mi, atol=1e-4) and np.isclose(one["lake_miles"], 200 * mi, atol=1e-4) and (one["marked_lines"], one["marked_miles"], one["marked_lake_miles"]) == (0, 0, 0)
    assert two["marked_lines"] == 1 and np.isclose(two["marked_miles"], 1320 * mi) and np.isclose(two["marked_lake_miles"], 1100 * mi, atol=1e-4) and np.isclose(two["lake_miles"], 1100 * mi, atol=1e-4)


def test_with_no_lakes_no_line_is_marked(tmp_path):
    _three_lines(tmp_path / "a.gpkg"); ds = ogr.GetDriverByName("GPKG").CreateDataSource(str(tmp_path / "out.gpkg")); n, by_order = hydro.write_lines(ds, [tmp_path / "a.gpkg"], "FlowLines", 26910)
    assert {(f["in_lake"], f["lake_ft"]) for f in ds.GetLayerByName("FlowLines")} == {("No", 0.0)} and sum(v["lake_miles"] for v in by_order.values()) == 0 and np.isclose(by_order[2]["miles"], 1320 * 3.2808399 / 5280)
