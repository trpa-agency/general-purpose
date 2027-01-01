"""
src/hydro.py - opens road fills in a bare earth surface so water can run through them, as it does through culverts and under bridges.

    reuse_cuts(z, old, paved, res, rule, stream)   lowers z where the hydro-enforced 2010 ground is cut through a fill that z still shows
    breach(z, filled, res, rule)           cuts a path out of what still ponds, along the line with the least digging
    cells_for_acres(acres, res)
    accumulate(direction)                  how many cells drain through each cell, from D8 flow direction

LiDAR sees the top of a road, not the culvert under it, so in raw ground every road is a dam. Filling the ponds behind them spills water over
the lowest point of the road, which is often not where the culvert is. TRPA's 2010 bare earth already has culverts cut in, so those come first.
The cheapest path is the least-cost breach of Lindsay and Dhun (2015): digging depth added along the path, from the bottom of a pond to the first lower ground.
What neither step opens, such as real ponds and deep basins, is filled before flow direction is made.

The second half of the file runs this for the Basin: culverts in blocks, then one TRPA watershed at a time. Each watershed is cut out with a buffer, so its
ridge is inside, and lakes other than Lake Tahoe are given a flat surface so streams run through them. Fill, flow direction, stream order, and lines are ArcGIS
Spatial Analyst; accumulation is done here because it is many times faster and gives the same numbers.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from osgeo import gdal, ogr
from scipy import ndimage as nd
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra

from src import rio
from src.change import old_onto_new
from src.vegetation import _layer, _mask, _newer, _pool_job, _window

ACRE_M2 = 4046.8564224
STREAM_LOOK_M = 100


def cells_for_acres(acres, res) -> int:
    return int(round(acres * ACRE_M2 / res ** 2))


def _disk(radius_cells):
    r = max(int(round(radius_cells)), 1); y, x = np.mgrid[-r:r + 1, -r:r + 1]
    return x * x + y * y <= r * r + r


def reuse_cuts(z, old, paved, res, rule, stream=None):
    """A copy of z with the 2010 cuts in it, and how many. A cut is narrow in 2010, 2022 is still higher there by min_cut_m, and part of it is on pavement.
    Without the pavement rule, one 4 square km window near the airport gave 5,373 cuts, nearly all noise and old ditches. With it, 23, all at road crossings.
    stream is True close to a mapped stream. There a cut needs no pavement and may run on through shallower stretches (stream_cut_m), because a creek that is blocked beside lower ground
    just leaves its channel: no pond forms and breach() has nothing to act on. A cut longer than stream_cut_length_m, or with more than
    stream_fill_m2 of fill along the stream within STREAM_LOOK_M of it, is part of a creek that was moved, and stays filled. Around true blockages on Wood Creek there was at most 755 m2 of fill, and at least 1,772 along the old Upper Truckee channel."""
    ok = np.isfinite(z) & np.isfinite(old); low = float(np.nanmin(old[ok])) if ok.any() else 0.0; a = np.where(np.isfinite(old), old, low - 100)
    k = _disk(rule["max_cut_width_m"] / res / 2); closed = nd.grey_closing(a, footprint=k)                              # narrow cuts closed over
    deep = lambda m: ok & (closed - a >= m) & (z - old >= m) & (np.abs(z - closed) <= np.maximum(m, 0.5 * (closed - a)))
    cut = deep(rule["min_cut_m"]); lab, n = nd.label(cut, np.ones((3, 3))); size = np.bincount(lab.ravel(), minlength=n + 1); on = np.bincount(lab.ravel(), paved.ravel(), n + 1)
    good = (size * res * res >= rule["min_cut_m2"]) & (on * res * res >= rule["min_cut_m2"] / 2); good[0] = False; keep = good[lab]
    if stream is not None and stream.any():
        lab, n = nd.label(deep(rule["stream_cut_m"]) & stream, np.ones((3, 3))); full = np.bincount(lab.ravel(), cut.ravel(), n + 1) * res * res >= rule["min_cut_m2"]; full[0] = False; fill = ok & stream & (z - old >= rule["stream_cut_m"]); look = int(STREAM_LOOK_M / res)
        for i, s in enumerate(nd.find_objects(lab), 1):
            full[i] &= np.hypot(s[0].stop - s[0].start, s[1].stop - s[1].start) * res <= rule["stream_cut_length_m"] and fill[tuple(slice(max(q.start - look, 0), q.stop + look) for q in s)].sum() * res * res <= rule["stream_fill_m2"]
        keep |= full[lab]
    grown = nd.binary_dilation(keep, np.ones((3, 3))) & ok & (old < z); out = z.copy(); out[grown] = old[grown]
    return out, int(nd.label(keep, np.ones((3, 3)))[1])


def _path_out(z, start, res, rule, guide=None):
    """With a guide (the 2010 ground), digging costs nothing where the guide is already low enough, so the path follows a channel or culvert that is open there. Cells of the cheapest path from start to the first lower ground in the window z, with the elevations to cut to. None when it is too long or too deep."""
    nr, nc = z.shape; s = start[0] * nc + start[1]; floor = z[start]; low = z if guide is None else np.fmin(z, guide); dig = np.where(np.isfinite(z), np.maximum(low - floor, 0), 1e6).ravel(); i = np.arange(nr * nc).reshape(nr, nc); rows, cols, cost = [], [], []
    for dr, dc in ((0, 1), (1, 0), (1, 1), (1, -1)):
        a = i[:nr - dr, max(-dc, 0):nc - max(dc, 0)].ravel(); b = i[dr:, max(dc, 0):nc + min(dc, 0)].ravel(); w = res * np.hypot(dr, dc)
        rows += [a, b]; cols += [b, a]; cost += [w * (dig[b] + 0.001), w * (dig[a] + 0.001)]                          # 1 mm a meter breaks ties by length
    d, back = dijkstra(csr_matrix((np.concatenate(cost), (np.concatenate(rows), np.concatenate(cols))), shape=(nr * nc, nr * nc)), indices=s, return_predecessors=True)
    goal = np.where((z.ravel() < floor - 0.01) & np.isfinite(z.ravel()), d, np.inf); g = int(goal.argmin())
    if not np.isfinite(goal[g]):
        return None
    path = [g]
    while path[-1] != s:
        path.append(int(back[path[-1]]))
    path = np.array(path[::-1]); r, c = np.divmod(path, nc); run = np.r_[0, np.cumsum(res * np.hypot(np.diff(r), np.diff(c)))]; dug = z[r, c] - floor
    if (run[-1] - run[np.flatnonzero(dug > 0.05)[0]] if (dug > 0.05).any() else 0) > rule["max_length_m"] or dug.max() > rule["max_height_m"]:
        return None
    return r, c, floor + (z[r[-1], c[-1]] - floor) * run / run[-1]


def breach(z, filled, res, rule, core=None, guide=None):
    """A copy of z with a path cut out of each pond that is deep and large enough, and one row per cut: row, column, length in m, deepest cut in m.
    core (first row, end row, first column, end column) limits it to ponds whose lowest point is there."""
    out = z.copy(); pond = np.nan_to_num(filled - z) > 0.01; lab, n = nd.label(pond, np.ones((3, 3))); cuts = []
    if not n:
        return out, cuts
    depth = np.where(pond, np.nan_to_num(filled - z), 0); idx = np.arange(1, n + 1); deep = nd.maximum(depth, lab, idx); size = np.bincount(lab.ravel(), minlength=n + 1)[1:] * res * res
    todo = idx[(deep >= rule["min_depth_m"]) & (size >= rule["min_pond_m2"])]; pits = nd.minimum_position(np.where(pond, z, np.inf), lab, todo) if len(todo) else []
    reach = int(np.ceil(1.5 * rule["max_length_m"] / res))
    if core:
        pits = [p for p in pits if core[0] <= p[0] < core[1] and core[2] <= p[1] < core[3]]
    for r, c in sorted(pits, key=lambda p: -z[p]):                                                                    # from the top of the watershed down
        r0, c0 = max(r - reach, 0), max(c - reach, 0); w = out[r0:r + reach + 1, c0:c + reach + 1]; p = _path_out(w, (r - r0, c - c0), res, rule, None if guide is None else guide[r0:r + reach + 1, c0:c + reach + 1])
        if p is not None:
            pr, pc, to = p; before = w[pr, pc].copy(); w[pr, pc] = np.minimum(before, to); d = before - w[pr, pc]
            if d.max() > 0.01:
                cuts.append((r, c, float((d > 0.05).sum() * res), float(d.max())))
    return out, cuts


STEP = {1: (0, 1), 2: (1, 1), 4: (1, 0), 8: (1, -1), 16: (0, -1), 32: (-1, -1), 64: (-1, 0), 128: (-1, 1)}          # ArcGIS D8 codes


def accumulate(direction):
    """Cells upstream of each cell, not counting itself, as ArcGIS counts them. 0 or NoData codes and flow off the edge end there.
    Works down from the ridges: a cell passes its count on once everything above it has arrived."""
    nr, nc = direction.shape; down = np.full(nr * nc, -1, np.int32); r = np.arange(nr, dtype=np.int32)[:, None]; c = np.arange(nc, dtype=np.int32)[None, :]; valid = np.isin(direction, list(STEP))
    for code, (dr, dc) in STEP.items():
        m = (direction == code) & (r + dr >= 0) & (r + dr < nr) & (c + dc >= 0) & (c + dc < nc); i = np.flatnonzero(m); to = i + dr * nc + dc; down[i] = np.where(valid.ravel()[to], to, -1)
    waiting = np.bincount(down[down >= 0], minlength=nr * nc).astype(np.uint8); total = np.zeros(nr * nc, np.int32); front = np.flatnonzero((waiting == 0) & valid.ravel())
    while len(front):
        front = front[down[front] >= 0]; to = down[front]; o = np.argsort(to, kind="stable"); to = to[o]; first = np.flatnonzero(np.r_[True, to[1:] != to[:-1]]) if len(to) else np.zeros(0, int)
        if not len(first):
            break
        u = to[first]; total[u] += np.add.reduceat(total[front[o]] + 1, first); waiting[u] -= np.diff(np.r_[first, len(to)]).astype(np.uint8); front = u[waiting[u] == 0]
    return total.reshape(nr, nc)


# ---------------------------------------------------------------------------
# The Basin: blocks and watersheds
# ---------------------------------------------------------------------------

NODATA = -9999


def _old(path, bounds):
    """The 2010 ground on 1 m cells, NaN where it has none."""
    ds = gdal.Warp("", str(path), format="MEM", outputBounds=bounds, xRes=1, yRes=1, resampleAlg="near", dstNodata=NODATA, outputType=gdal.GDT_Float32); a = ds.GetRasterBand(1).ReadAsArray().astype("float64"); a[a == NODATA] = np.nan; return a


def cut_block(job):
    """job: id, bounds, dtm, old, offsets (from change.offset_map), paved, water, streams, rule, epsg, out. Bare earth of the block with the 2010 culverts cut in.
    Where 2022 has no ground, 2010 fills it, moved onto 2022. That is mostly the northeast edge of the Basin, where the headwaters of several creeks lie."""
    def work(j):
        if _newer(j["out"], [j["dtm"], j["old"], j["paved"], j["water"], j["streams"]]):
            return {"status": "skipped"}
        b, m = j["bounds"], 150; big = (b[0] - m, b[1] - m, b[2] + m, b[3] + m); z = _window(j["dtm"], big); n = 0
        old = _old(j["old"], big)
        gap = np.zeros(z.shape, bool)
        if np.isfinite(old).any():
            moved = old_onto_new(old, big, j["offsets"], 1.0); gap = ~np.isfinite(z) & np.isfinite(moved)
            if np.isfinite(z).any():
                line = _mask(j["streams"], big, 1.0, j["epsg"]); near = nd.distance_transform_edt(~line) <= j["rule"]["stream_within_m"] if line.any() else line
                z, n = reuse_cuts(z, moved, _mask(j["paved"], big, 1.0, j["epsg"]), 1.0, j["rule"], near)
            if gap.any():
                gap &= ~_mask(j["water"], big, 1.0, j["epsg"]); z = np.where(gap, moved, z)
        z = z[m:-m, m:-m]; rio.write_tif(j["out"], np.where(np.isfinite(z), z, NODATA), b[0], b[3], 1.0, j["epsg"], NODATA)
        return {"status": "ok", "cuts": n, "from_2010": int(gap[m:-m, m:-m].sum())}
    return _pool_job(work, job)


def _burn(geom, shape, x0, y1, epsg):
    return rio.rasterize([geom], shape, x0, y1, 1.0, epsg, all_touched=False)


def watershed_ground(dtm, polygon, lake, buffer_m, epsg, out):
    """Ground inside a watershed and its buffer, without Lake Tahoe. Gaps in the ground inside it, which are lakes and large roofs, are set to the lowest point on their edge."""
    zone = polygon.Buffer(buffer_m); a, b, c, d = zone.GetEnvelope(); x0, y1 = np.floor(a), np.ceil(d); bounds = (x0, np.floor(c), np.ceil(b), y1); z = _window(dtm, bounds).astype("float32")
    use = _burn(zone, z.shape, x0, y1, epsg)
    if lake is not None and lake.Intersects(zone):
        use &= ~_burn(lake, z.shape, x0, y1, epsg)
    z[~use] = np.nan; gap = use & ~np.isfinite(z); lab, n = nd.label(gap, np.ones((3, 3))); outside = nd.binary_dilation(~use, np.ones((3, 3)))
    edge = np.zeros(n + 1, bool); edge[np.unique(lab[outside | (np.pad(np.zeros((z.shape[0] - 2, z.shape[1] - 2), bool), 1, constant_values=True))])] = True
    for i, s in enumerate(nd.find_objects(lab), 1):
        if edge[i]:
            continue                                                                                                 # open to the lake or the edge: water leaves here
        s = tuple(slice(max(q.start - 1, 0), q.stop + 1) for q in s); here = lab[s] == i; ring = nd.binary_dilation(here, np.ones((3, 3))) & ~here; z[s][here] = np.nanmin(z[s][ring])
    rio.write_tif(out, np.where(np.isfinite(z), z, NODATA), x0, y1, 1.0, epsg, NODATA)


def breach_block(job):
    """job: id, bounds, ground, filled, old, offsets, rule, out. Finds the cuts for ponds whose lowest point is in the block; saves the lowered cells only."""
    def work(j):
        if _newer(j["out"], [j["ground"], j["filled"]]):
            return {"status": "skipped"}
        b, m = j["bounds"], 100; big = (b[0] - m, b[1] - m, b[2] + m, b[3] + m); z, f = _window(j["ground"], big), _window(j["filled"], big); r = c = v = np.zeros(0); cuts = []
        if np.isfinite(z).any():
            old = _old(j["old"], big) if j["old"] else None; guide = old_onto_new(old, big, j["offsets"], 1.0) if old is not None and np.isfinite(old).any() else None; out, cuts = breach(z, f, 1.0, j["rule"], core=(m, z.shape[0] - m, m, z.shape[1] - m), guide=guide); r, c = np.nonzero(np.nan_to_num(z - out) > 0.001); v = out[r, c]
        np.savez_compressed(j["out"], x=big[0] + c + 0.5, y=big[3] - r - 0.5, z=v); return {"status": "ok", "cuts": len(cuts)}
    return _pool_job(work, job)


def _read(path):
    ds = gdal.Open(str(path)); gt = ds.GetGeoTransform(); return ds.GetRasterBand(1).ReadAsArray(), gt[0], gt[3]


def lower(ground, cuts, epsg, out):
    """Ground with every saved cut in it. Where two cuts share a cell the lower one stays."""
    z, x0, y1 = _read(ground)
    for p in cuts:
        q = np.load(p); r, c = (y1 - q["y"]).astype(int), (q["x"] - x0).astype(int); ok = (r >= 0) & (r < z.shape[0]) & (c >= 0) & (c < z.shape[1]); np.minimum.at(z, (r[ok], c[ok]), q["z"][ok].astype("float32"))
    rio.write_tif(out, z, x0, y1, 1.0, epsg, NODATA)


def arc(work):
    """arcpy.sa with its scratch files in the work folder. Stops with a plain message when Spatial Analyst cannot be used."""
    import arcpy
    if arcpy.CheckExtension("Spatial") != "Available" or arcpy.CheckOutExtension("Spatial") != "CheckedOut":
        raise SystemExit("ArcGIS Spatial Analyst is not available to this user on this machine")
    arcpy.env.parallelProcessingFactor = "0"          # helper processes hung once on Flow Direction with no error, and one watershed is quick without them
    arcpy.env.overwriteOutput = True; arcpy.env.workspace = arcpy.env.scratchWorkspace = str(Path(work).resolve()); return arcpy


def fill(arcpy, ground, out):
    arcpy.sa.Fill(str(Path(ground).resolve())).save(str(Path(out).resolve()))


def flow(arcpy, ground, polygon, name, stream_acres, work, epsg, outs):
    """Flow direction, accumulation, and lines for one watershed. outs: ground, direction, accumulation (rasters cut to the watershed) and lines (gpkg)."""
    work = Path(work).resolve(); sa = arcpy.sa; full, fdir, facc, shp = (work / f"{name}_{k}" for k in ("filled.tif", "fdir.tif", "facc.tif", "lines.shp")); fill(arcpy, ground, full); sa.FlowDirection(str(full)).save(str(fdir))
    d, x0, y1 = _read(fdir); a = accumulate(d); known = np.isin(d, list(STEP)); a[~known] = NODATA; _write_int(facc, a, x0, y1, epsg); need = cells_for_acres(stream_acres, 1.0)
    order = sa.StreamOrder(sa.SetNull(sa.Raster(str(facc)) < need, 1), str(fdir)); sa.StreamToFeature(order, str(fdir), str(shp), "NO_SIMPLIFY"); z, _, _ = _read(ground); rows = []; src = ogr.Open(str(shp)); lyr = src.GetLayer(0); field = lyr.GetLayerDefn().GetFieldIndex("grid_code")
    for f in lyr:
        g = f.GetGeometryRef(); n = g.Length()
        if n < 1 or not polygon.Contains(g.Value(n / 2)):
            continue
        at = lambda dist: (lambda p: (min(max(int(y1 - p.GetY()), 0), a.shape[0] - 1), min(max(int(p.GetX() - x0), 0), a.shape[1] - 1)))(g.Value(dist)); top, end = z[at(0)], z[at(n)]
        rows.append((g.Simplify(0.75), int(f.GetField(field)), float(a[at(max(n - 1, n / 2))]) / ACRE_M2, n, float(max(top - end, 0)) if min(top, end) > NODATA else 0.0))
    src = lyr = None; _save_lines(outs["lines"], rows, name, epsg); keep = _burn(polygon, a.shape, x0, y1, epsg); z[~keep] = NODATA; a[~keep] = NODATA; d = np.where(keep & known, d, 0)
    rio.write_tif(outs["ground"], z, x0, y1, 1.0, epsg, NODATA); _write_int(outs["direction"], d, x0, y1, epsg, gdal.GDT_Byte, 0); _write_int(outs["accumulation"], a, x0, y1, epsg)
    for p in work.glob(f"{name}_*"):
        if p.name.split(".")[0] in {q.stem for q in (full, fdir, facc, shp)}:
            p.unlink(missing_ok=True)
    return len(rows), sum(r[3] for r in rows)


def _write_int(path, a, x0, y1, epsg, kind=gdal.GDT_Int32, nodata=NODATA):
    ds = gdal.GetDriverByName("GTiff").Create(str(path), a.shape[1], a.shape[0], 1, kind, options=["TILED=YES", "COMPRESS=LZW", "PREDICTOR=2", "BIGTIFF=IF_SAFER"]); ds.SetGeoTransform((float(x0), 1.0, 0.0, float(y1), 0.0, -1.0))
    ds.SetProjection(rio.srs(epsg).ExportToWkt()); b = ds.GetRasterBand(1); b.SetNoDataValue(nodata); b.WriteArray(a); b.FlushCache(); ds = None


LINE_FIELDS = [("line_id", "int"), ("watershed", "text"), ("stream_order", "short"), ("drains_acres", "float"), ("length_ft", "float"), ("drop_ft", "float"), ("slope_pct", "float")]


def _save_lines(path, rows, name, epsg):
    path = Path(path); path.unlink(missing_ok=True); ds = ogr.GetDriverByName("GPKG").CreateDataSource(str(path)); lyr = _layer(ds, "lines", ogr.wkbLineString, epsg, LINE_FIELDS); lyr.StartTransaction()
    for g, order, acres, n, drop in rows:
        f = ogr.Feature(lyr.GetLayerDefn()); f.SetGeometry(g)
        for k, v in {"watershed": name, "stream_order": order, "drains_acres": round(acres, 1), "length_ft": round(n * 3.2808399, 1), "drop_ft": round(drop * 3.2808399, 1), "slope_pct": round(100 * drop / n, 1)}.items():
            f.SetField(k, v)
        lyr.CreateFeature(f)
    lyr.CommitTransaction(); ds = None


LAKE_FIELDS = [("in_lake", "text"), ("lake_ft", "float")]          # added when the watersheds' lines are joined, so a change to them does not need drainage to run again


def lake_boxes(lakes):
    """The extent of each lake as (xmin, xmax, ymin, ymax), to find the few lakes near a line quickly."""
    return np.array([g.GetEnvelope() for g in lakes], dtype=float).reshape(-1, 4)


def lake_share(line, lakes, boxes):
    """Share of a line's length that lies inside the lake polygons, 0 to 1."""
    n = line.Length()
    if n <= 0 or not len(lakes):
        return 0.0
    a, b, c, d = line.GetEnvelope(); near = np.nonzero((boxes[:, 0] <= b) & (boxes[:, 1] >= a) & (boxes[:, 2] <= d) & (boxes[:, 3] >= c))[0]
    return min(sum(line.Intersection(lakes[i]).Length() for i in near if line.Intersects(lakes[i])) / n, 1.0)


def other_lakes(lakes, tahoe):
    """The lakes and ponds that are not Lake Tahoe. Drainage stops at Lake Tahoe's shore, and a second map of the lake draws that shore a little differently."""
    out = []
    for g in lakes:
        g = g if g.IsValid() else g.Buffer(0)
        if g.Intersection(tahoe).GetArea() < 0.5 * g.GetArea():
            out.append(g)
    return out


def write_lines(ds, files, name, epsg, lakes=(), share=0.5):
    """Every watershed's lines in one layer. A lake is flat, so lines cross it as straight paths that are not channels: a line with more than `share` of its length inside the
    lakes gets in_lake Yes, and lake_ft is the part of every line's length_ft that is inside them.
    Returns the count, and by stream order: miles, lake_miles, and the count, miles, and lake miles of the marked lines."""
    lyr = _layer(ds, name, ogr.wkbLineString, epsg, LINE_FIELDS + LAKE_FIELDS); defn = lyr.GetLayerDefn(); n = 0; by = {}; lakes = list(lakes); boxes = lake_boxes(lakes)
    for p in files:
        src = ogr.Open(str(p))
        for f in src.GetLayer(0):
            n += 1; shape = f.GetGeometryRef(); g = ogr.Feature(defn); g.SetGeometry(shape); g.SetField("line_id", n)
            for k, _ in LINE_FIELDS[1:]:
                g.SetField(k, f.GetField(k))
            part = lake_share(shape, lakes, boxes); ft = f.GetField("length_ft"); yes = part > share; g.SetField("in_lake", "Yes" if yes else "No"); g.SetField("lake_ft", round(ft * part, 1)); lyr.CreateFeature(g)
            t = by.setdefault(f.GetField("stream_order"), {"miles": 0.0, "lake_miles": 0.0, "marked_lines": 0, "marked_miles": 0.0, "marked_lake_miles": 0.0}); mi = ft / 5280
            t["miles"] += mi; t["lake_miles"] += mi * part; t["marked_lines"] += int(yes); t["marked_miles"] += mi * yes; t["marked_lake_miles"] += mi * part * yes
    return n, by
