"""
src/trees.py - treetops and crowns from a canopy height model, with numpy, scipy, and GDAL only.

    find_tops(chm, res, m)          variable-window local maxima -> rows, cols, heights
    grow_crowns(sm, tops, ...)      marker-controlled watershed -> label array
    test_tile(args)                 every method in the config on one tile, written to a GeoPackage

Two window rules. `window_m_by_height` is the TRPA rule in 00b_taos: a square window whose width steps up with height.
`radius_abc` is the rule the Open Forest Observatory publishes, after Popescu and Wynne (2004): a circle of radius
a*h^2 + b*h + c metres, never under one cell. Their defaults are a 0, b 0.0325, c 0.25, a 5 m minimum height, a 0.5 m
Gaussian blur, crowns by watershed down to 5 m, and a 0.2 m drone CHM. This is an independent implementation, not their code.
A treetop here is a detected canopy peak, not a stem: trees under the canopy are missed and touching crowns can merge.
"""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np
from scipy import ndimage

from src.lidar import NOISE_CLASSES, NONVEG_CLASSES, _fill_holes

EDGE_M = 15.0              # tops this close to the tile edge are left out, so no method is judged on cut crowns


def _peaks(sm, r, c, offsets):
    """Which candidates top every cell in `offsets`. Equal neighbours go to the first in raster order, so a tie gives one top."""
    pad = int(np.abs(offsets).max()) if len(offsets) else 0
    p = np.pad(sm, pad, constant_values=-np.inf); h = sm[r, c]; ok = np.ones(len(r), bool)
    for dr, dc in offsets:
        i = np.flatnonzero(ok)
        if not len(i):
            break
        v = p[r[i] + pad + dr, c[i] + pad + dc]
        ok[i] = (h[i] > v) if (dr, dc) < (0, 0) else (h[i] >= v)
    return ok


def _offsets(half, r2=None):
    o = [(i, j) for i in range(-half, half + 1) for j in range(-half, half + 1) if (i or j) and (r2 is None or i * i + j * j <= r2)]
    return np.array(sorted(o, key=lambda t: t[0] ** 2 + t[1] ** 2)).reshape(-1, 2)       # nearest first drops most candidates early


def smooth(chm, res, sigma_m):
    return ndimage.gaussian_filter(chm, sigma_m / res) if sigma_m else chm


def find_tops(chm, res, m, sm=None):
    """chm: heights in metres, 0 where there is no canopy. m: one method block from config tree_test.methods."""
    sm = smooth(chm, res, m["smooth_sigma_m"]) if sm is None else sm
    cross = ndimage.generate_binary_structure(2, 1)
    r, c = np.nonzero((sm >= m["min_height_m"]) & (sm == ndimage.maximum_filter(sm, footprint=cross)))
    h = sm[r, c]; keep = np.zeros(len(r), bool)
    if "radius_abc" in m:
        a, b, k = m["radius_abc"]
        group = np.floor(np.maximum((a * h * h + b * h + k) / res, 1.0) ** 2 + 1e-9).astype(int)      # cells are at integer squared distances
        rules = {g: _offsets(int(np.sqrt(g)), g) for g in np.unique(group)}
    else:
        steps = sorted((float(u), float(w)) for u, w in m["window_m_by_height"].items())
        group = np.minimum(np.searchsorted([u for u, _ in steps], h, side="right"), len(steps) - 1)
        rules = {g: _offsets(max(int(round((steps[g][1] / res - 1) / 2)), 1)) for g in np.unique(group)}
    for g, off in rules.items():
        i = np.flatnonzero(group == g); keep[i] = _peaks(sm, r[i], c[i], [tuple(o) for o in off])
    r, c = r[keep], c[keep]
    top = ndimage.maximum_filter(chm, 3)[r, c]                    # height from the unsmoothed model; smoothing lowers peaks
    ok = top >= m["min_height_m"]
    return r[ok], c[ok], top[ok]


def grow_crowns(sm, tops, min_height, floor_frac=0.0, step=0.1):
    """
    Watershed from the tops on the inverted CHM, 4-connected. Canopy is flooded from high to low in `step` metre levels, so
    a cell joins the crown it touches at the highest level. Cells under floor_frac of the crown's own top are then dropped.
    """
    nr, nc = sm.shape; w = nc + 2
    z = np.pad(sm, 1, constant_values=-np.inf).ravel(); lab = np.zeros(z.size, np.int32)
    seeds = (np.asarray(tops[0]) + 1) * w + np.asarray(tops[1]) + 1; lab[seeds] = np.arange(1, len(seeds) + 1)
    cells = np.flatnonzero((z >= min_height) & (lab == 0)); level = np.floor(z[cells] / step).astype(np.int64)
    order = np.argsort(-level, kind="stable"); cells, level = cells[order], level[order]
    cut = np.flatnonzero(np.diff(level)) + 1; near = np.array([-w, -1, 1, w]); wait = np.empty(0, np.int64)
    for new in np.split(cells, cut):
        wait = np.concatenate([wait, new])
        while len(wait):
            nb = wait[:, None] + near; zn = np.where(lab[nb] > 0, z[nb], -np.inf); j = zn.argmax(1); k = np.arange(len(wait))
            hit = np.isfinite(zn[k, j])
            if not hit.any():
                break
            got = lab[nb[k, j][hit]]; lab[wait[hit]] = got; wait = wait[~hit]
    if floor_frac and len(seeds):
        top = np.concatenate([[0.0], z[seeds]]); lab[z < floor_frac * top[lab]] = 0
    return lab.reshape(nr + 2, w)[1:-1, 1:-1]


def chm_from_laz(path, src_epsg, native, epsg, res, max_hag, fill=True):
    """Highest vegetation return per cell from a height-normalized tile, with small gaps filled. Returns (chm, x0, y1, transformer)."""
    import laspy
    from src import rio
    tr = rio.Transformer(src_epsg, epsg, native); b = tr.bounds_dst(native)
    nr, nc = int(round((b[3] - b[1]) / res)), int(round((b[2] - b[0]) / res)); a = np.full(nr * nc, -np.inf, "float32")
    with laspy.open(path) as f:
        extra = "HeightAboveGround" in list(f.header.point_format.dimension_names)
        for pts in f.chunk_iterator(5_000_000):
            h = np.asarray(pts["HeightAboveGround"] if extra else pts.z, dtype="float32")
            keep = (h > -1) & (h <= max_hag) & ~np.isin(np.asarray(pts.classification), NOISE_CLASSES + NONVEG_CLASSES)
            X, Y = tr.forward(np.asarray(pts.x)[keep], np.asarray(pts.y)[keep])
            r, c = np.floor((b[3] - Y) / res).astype(int), np.floor((X - b[0]) / res).astype(int)
            ok = (r >= 0) & (r < nr) & (c >= 0) & (c < nc)
            np.maximum.at(a, r[ok] * nc + c[ok], np.maximum(h[keep][ok], 0))
    a = a.reshape(nr, nc).astype("float64"); a[~np.isfinite(a)] = np.nan
    return _fill_holes(_fill_holes(a)) if fill else a, b[0], b[3], tr


def crown_polygons(labels, tops_xy, x0, y1, res, epsg):
    """{label: polygon} keeping, for each crown, the piece that holds its top."""
    from osgeo import gdal, ogr
    from src import rio
    nr, nc = labels.shape; ds = gdal.GetDriverByName("MEM").Create("", nc, nr, 1, gdal.GDT_Int32)
    ds.SetGeoTransform((x0, res, 0, y1, 0, -res)); band = ds.GetRasterBand(1); band.WriteArray(labels)     # no NoData value: setting 0 blanks a MEM band
    mem = ogr.GetDriverByName("Memory").CreateDataSource(""); lyr = mem.CreateLayer("c", rio.srs(epsg), ogr.wkbPolygon)
    lyr.CreateField(ogr.FieldDefn("v", ogr.OFTInteger)); gdal.Polygonize(band, band, lyr, 0); lyr.ResetReading()
    out = {}
    for f in lyr:
        v = f.GetField(0); g = f.GetGeometryRef(); x, y = tops_xy[v - 1]; e = g.GetEnvelope()
        if e[0] <= x <= e[1] and e[2] <= y <= e[3]:
            p = ogr.Geometry(ogr.wkbPoint); p.AddPoint_2D(x, y)
            if g.Contains(p):
                out[v] = g.Clone()
    if len(out) != len(tops_xy):
        raise RuntimeError(f"{len(tops_xy) - len(out)} of {len(tops_xy)} tops have no crown polygon")
    return out


def run_method(chm, x0, y1, res, m, inside, epsg):
    """One method on one CHM: rows for the tops that `inside(x, y)` keeps, each with its crown polygon."""
    z = np.nan_to_num(np.clip(chm, 0, None)); sm = smooth(z, res, m["smooth_sigma_m"])
    r, c, h = find_tops(z, res, m, sm)
    lab = grow_crowns(sm, (r, c), m["min_height_m"], m.get("crown_floor_frac", 0.0))
    x, y = x0 + (c + 0.5) * res, y1 - (r + 0.5) * res; keep = inside(x, y) if len(x) else np.zeros(0, bool)
    poly = crown_polygons(lab, np.column_stack([x, y]), x0, y1, res, epsg)
    return [(float(x[i]), float(y[i]), float(h[i]), poly.get(i + 1)) for i in np.flatnonzero(keep)]


def summarize(rows, acres):
    """Counts per acre and shape numbers for one tile and method. Heights of 5 m and up, so methods compare like for like."""
    from scipy.spatial import cKDTree
    t = [q for q in rows if q[2] >= 5]; h = np.array([q[2] for q in t]); xy = np.array([q[:2] for q in t]).reshape(-1, 2)
    area = np.array([q[3].GetArea() if q[3] is not None else np.nan for q in t]); diam = 2 * np.sqrt(area / np.pi)
    near = cKDTree(xy).query(xy, k=2)[0][:, 1] if len(xy) > 1 else np.full(len(xy), np.nan); tall = h >= 20
    med = lambda v: float(np.nanmedian(v)) if np.isfinite(v).any() else np.nan
    return {"acres": acres, "tops_per_ac_5m": len(t) / acres, "tops_per_ac_20m": tall.sum() / acres, "tops_per_ac_30m": (h >= 30).sum() / acres,
            "median_height_m": med(h), "median_crown_diam_m": med(diam), "median_crown_diam_20m": med(diam[tall]),
            "pct_20m_tops_within_2m_of_another": 100 * float((near[tall] < 2).mean()) if tall.any() else np.nan,
            "crown_share_of_area_pct": 100 * float(np.nansum(area)) / (acres * 4046.856)}


def write_gpkg(path, layers, epsg):
    """layers: {name: (geometry type, [(field, 'real' or 'text')], [(ogr geometry, values)])}"""
    from osgeo import ogr
    from src import rio
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True); path.unlink(missing_ok=True)
    ds = ogr.GetDriverByName("GPKG").CreateDataSource(str(path))
    for name, (kind, fields, feats) in layers.items():
        lyr = ds.CreateLayer(name, rio.srs(epsg), kind); lyr.StartTransaction()
        for f, t in fields:
            lyr.CreateField(ogr.FieldDefn(f, ogr.OFTReal if t == "real" else ogr.OFTString))
        for g, vals in feats:
            f = ogr.Feature(lyr.GetLayerDefn()); f.SetGeometry(g)
            for i, v in enumerate(vals):
                f.SetField(i, v)
            lyr.CreateFeature(f)
        lyr.CommitTransaction()
    ds = None


def test_tile(args: dict) -> dict:
    """Pool entry point; never raises. args: tile, laz, native, epsg_src, epsg, chm_1m, out, methods, max_hag."""
    t0 = time.time()
    try:
        return {"tile": args["tile"], "status": "ok", "rows": _test_tile(args), "seconds": round(time.time() - t0, 1)}
    except Exception as e:
        return {"tile": args["tile"], "status": f"error: {type(e).__name__}: {e}", "rows": [], "seconds": round(time.time() - t0, 1)}


def _test_tile(args):
    from osgeo import gdal, ogr
    from src import rio
    nat = args["native"]; epsg = args["epsg"]; out = Path(args["out"]); chms = {}; rows = []; layers = {}
    fine = sorted({float(m["res_m"]) for m in args["methods"].values()} - {1.0})
    for res in fine:
        chms[res] = chm_from_laz(args["laz"], args["epsg_src"], nat, epsg, res, args["max_hag"])
        a, x0, y1, _ = chms[res]
        rio.write_tif(out / f"{args['tile']}_chm_{res:g}m.tif", np.where(np.isfinite(a), a, -9999), x0, y1, res, epsg, -9999)
    tr = rio.Transformer(args["epsg_src"], epsg, nat); b = tr.bounds_dst(nat)
    ds = gdal.Open(args["chm_1m"]); gt = ds.GetGeoTransform(); c0, r0 = int(round(b[0] - gt[0])), int(round(gt[3] - b[3]))
    c1, r1 = min(int(round(b[2] - gt[0])), ds.RasterXSize), min(int(round(gt[3] - b[1])), ds.RasterYSize); c0, r0 = max(c0, 0), max(r0, 0)
    a = ds.GetRasterBand(1).ReadAsArray(c0, r0, c1 - c0, r1 - r0).astype("float64"); a[a == ds.GetRasterBand(1).GetNoDataValue()] = np.nan
    chms[1.0] = (a, gt[0] + c0, gt[3] - r0, tr); ds = None

    def inside(x, y):
        u, v = tr.inverse(np.asarray(x), np.asarray(y))
        return (u > nat[0] + EDGE_M) & (u < nat[2] - EDGE_M) & (v > nat[1] + EDGE_M) & (v < nat[3] - EDGE_M)
    gx, gy = np.meshgrid(chms[1.0][1] + np.arange(a.shape[1]) + 0.5, chms[1.0][2] - np.arange(a.shape[0]) - 0.5)
    acres = float((inside(gx.ravel(), gy.ravel()) & np.isfinite(a).ravel()).sum() / 4046.856)
    if acres < 1:
        raise ValueError("under an acre of canopy model inside the tile")
    for name, m in args["methods"].items():
        t = time.time(); res = float(m["res_m"]); chm, x0, y1, _ = chms[res]
        got = run_method(chm, x0, y1, res, m, inside, epsg)
        yy, xx = np.mgrid[0:chm.shape[0]:4, 0:chm.shape[1]:4]; ins = inside(x0 + (xx.ravel() + 0.5) * res, y1 - (yy.ravel() + 0.5) * res)
        empty = 100 * float(np.isnan(chm[::4, ::4]).ravel()[ins].mean())       # empty cells read as ground and break crowns up
        rows.append({"tile": args["tile"], "method": name, **summarize(got, acres), "pct_cells_empty": empty, "seconds": round(time.time() - t, 1)})
        pts, crowns = [], []
        for i, (x, y, h, g) in enumerate(got, 1):
            p = ogr.Geometry(ogr.wkbPoint); p.AddPoint_2D(x, y); area = g.GetArea() if g is not None else 0.0
            vals = (f"{args['tile']}-{i}", round(h, 2), round(area, 2), round(2 * float(np.sqrt(area / np.pi)), 2)); pts.append((p, vals))
            if g is not None:
                crowns.append((g, vals))
        fields = [("tree_id", "text"), ("height_m", "real"), ("crown_m2", "real"), ("crown_diam_m", "real")]
        layers[f"tops_{name}"] = (ogr.wkbPoint, fields, pts); layers[f"crowns_{name}"] = (ogr.wkbPolygon, fields, crowns)
    write_gpkg(out / f"{args['tile']}_trees.gpkg", layers, epsg)
    return rows


def pick_tiles(sel, cover, p95, grid, n=6):
    """Tiles that span the Basin's range of cover and height: low, middle, and high cover, each at shorter and taller canopy."""
    x0, y1, g, nrow, ncol = grid; rows = []
    for t in sel.itertuples():
        r0, r1 = max(int((y1 - t.wymax) / g), 0), min(int((y1 - t.wymin) / g), nrow); c0, c1 = max(int((t.wxmin - x0) / g), 0), min(int((t.wxmax - x0) / g), ncol)
        c, h = cover[r0:r1, c0:c1], p95[r0:r1, c0:c1]; ok = np.isfinite(c)
        if c.size and ok.mean() > 0.9 and np.isfinite(h).mean() > 0.5:
            rows.append((t.Index, c[ok].mean(), np.nanmean(h)))
    if not rows:
        return []
    k, c, h = (np.array(v) for v in zip(*rows)); rank = lambda v: v.argsort().argsort() / max(len(v) - 1, 1)
    picked = []
    for tc, th in [(0.2, 0.3), (0.2, 0.8), (0.5, 0.3), (0.5, 0.8), (0.85, 0.4), (0.85, 0.9)][:n]:
        d = (rank(c) - tc) ** 2 + (rank(h) - th) ** 2
        for i in np.argsort(d):
            if k[i] not in [q[0] for q in picked]:
                picked.append((k[i], c[i], h[i])); break
    return picked