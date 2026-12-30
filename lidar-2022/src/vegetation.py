"""
src/vegetation.py - Basin-wide treetops, crowns, and canopy gaps, worked in square blocks so the whole Basin never sits in memory.

    tile_chm(job)        one height-normalized LAZ -> canopy height at 0.5 m, whole centimetres, gaps not filled yet
    detect_block(job)    trees whose top is inside one block, from the canopy of every tile it touches plus a margin
    geodatabase(path)    a file geodatabase to write into, saved only if everything worked
    write_trees(...)     all blocks -> two feature classes, linked by tree_id
    gap_block(job)       openings in one block, wide enough to hold a circle of min_width_m
    gap_polygons(...)    all gap blocks -> polygons, joined across block edges
    write_gaps(...)      gap polygons -> one feature class

Tree rules are in src/trees.py. A tree belongs to the block its top falls in, so no tree is counted twice. The margin is far wider
than anything the rules look at, so a block gives the same trees it would give in one Basin-wide run (tests/test_vegetation.py).
"""
from __future__ import annotations

import json
import os
import shutil
import time
from contextlib import contextmanager
from pathlib import Path

import numpy as np
from osgeo import gdal, ogr
from scipy import ndimage

from src import rio, trees
from src.lidar import _fill_holes

NODATA = -9999
ACRE_M2 = 4046.856


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _pool_job(work, job):
    """Run one block or tile for a worker pool. Never raises, so one bad block does not stop the rest."""
    t0 = time.time()
    try:
        return {"id": job["id"], **work(job), "seconds": round(time.time() - t0, 1)}
    except Exception as e:
        return {"id": job["id"], "status": f"error: {type(e).__name__}: {e}", "seconds": round(time.time() - t0, 1)}


def _newer(out, inputs):
    out = Path(out); return out.exists() and out.stat().st_mtime >= max((os.path.getmtime(p) for p in inputs if p), default=0)


def save_polygons(path, geoms, epsg):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True); path.unlink(missing_ok=True)
    ds = ogr.GetDriverByName("GPKG").CreateDataSource(str(path)); lyr = ds.CreateLayer("shapes", rio.srs(epsg), ogr.wkbUnknown); lyr.StartTransaction()
    for g in geoms:
        f = ogr.Feature(lyr.GetLayerDefn()); f.SetGeometry(g); lyr.CreateFeature(f)
    lyr.CommitTransaction(); ds = None


def _mask(path, bounds, res, epsg):
    """Cells whose centre is inside the polygons of a file from save_polygons."""
    ds = ogr.Open(str(path)); lyr = ds.GetLayer(0); lyr.SetSpatialFilterRect(*bounds); geoms = [f.GetGeometryRef().Clone() for f in lyr]
    shape = (int(round((bounds[3] - bounds[1]) / res)), int(round((bounds[2] - bounds[0]) / res)))
    return rio.rasterize(geoms, shape, bounds[0], bounds[3], res, epsg, all_touched=False) if geoms else np.zeros(shape, bool)


def _window(path, bounds):
    """The part of a raster inside bounds, on the raster's own cells; NaN where it has no data or does not reach."""
    ds = gdal.Open(str(path)); gt = ds.GetGeoTransform(); res = gt[1]; band = ds.GetRasterBand(1)
    c0, r0 = int(round((bounds[0] - gt[0]) / res)), int(round((gt[3] - bounds[3]) / res))
    nr, nc = int(round((bounds[3] - bounds[1]) / res)), int(round((bounds[2] - bounds[0]) / res)); out = np.full((nr, nc), np.nan)
    a, b, c, d = max(r0, 0), min(r0 + nr, ds.RasterYSize), max(c0, 0), min(c0 + nc, ds.RasterXSize)
    if a < b and c < d:
        v = band.ReadAsArray(c, a, d - c, b - a).astype(float); v[v == band.GetNoDataValue()] = np.nan; out[a - r0:b - r0, c - c0:d - c0] = v
    return out


# ---------------------------------------------------------------------------
# Canopy
# ---------------------------------------------------------------------------

def tile_chm(job):
    """job: id, laz, native bounds, epsg_src, epsg, res, max_hag, out."""
    def work(j):
        if _newer(j["out"], [j["laz"]]):
            return {"status": "skipped"}
        a, x0, y1, _ = trees.chm_from_laz(j["laz"], j["epsg_src"], j["native"], j["epsg"], j["res"], j["max_hag"], fill=False)
        rio.write_tif(j["out"], np.where(np.isfinite(a), np.round(a * 100), NODATA), x0, y1, j["res"], j["epsg"], NODATA, integer=True)
        return {"status": "ok"}
    return _pool_job(work, job)


def read_mosaic(files, bounds, res):
    """Canopy in metres from every tile that touches bounds. Where tiles share a cell the higher value wins, as if they were one tile."""
    out = np.full((int(round((bounds[3] - bounds[1]) / res)), int(round((bounds[2] - bounds[0]) / res))), np.nan)
    for path, _ in files:
        out = np.fmax(out, _window(path, bounds) / 100)
    return out


def block_list(corner, files, size, margin):
    """Square blocks counted from the grid's upper left corner, each with the tiles that reach it or its margin."""
    x0, y1 = corner; own = set()
    for _, (a, b, c, d) in files:
        own |= {(i, j) for i in range(int((y1 - d) // size), int(-((b - y1) // size))) for j in range(int((a - x0) // size), int(-((x0 - c) // size)))}
    blocks = []
    for i, j in sorted(own):
        b = (x0 + j * size, y1 - (i + 1) * size, x0 + (j + 1) * size, y1 - i * size)
        near = [(p, t) for p, t in files if t[0] < b[2] + margin and t[2] > b[0] - margin and t[1] < b[3] + margin and t[3] > b[1] - margin]
        blocks.append({"id": f"r{i:03d}_c{j:03d}", "bounds": b, "files": near})
    return blocks


# ---------------------------------------------------------------------------
# Trees
# ---------------------------------------------------------------------------

FIELDS = ("x", "y", "height_m", "crown_m2", "elev_m", "on_building")


def detect_block(job):
    """job: id, bounds, files, method, margin_m, epsg, dtm, boundary, buildings, out. Finished blocks are skipped until an input or a setting changes."""
    return _pool_job(_detect, job)


def _detect(j):
    m = j["method"]; res = float(m["res_m"]); pad = j["margin_m"]; out = Path(j["out"])
    settings = json.dumps({"method": m, "margin_m": pad, "boundary": bool(j["boundary"]), "buildings": bool(j["buildings"]),
                           "tiles": sorted(Path(p).name for p, _ in j["files"])}, sort_keys=True)
    if _newer(out, [p for p, _ in j["files"]] + [j["dtm"], j["boundary"], j["buildings"]]):
        with np.load(out) as z:
            if str(z["settings"]) == settings:
                return {"status": "skipped", "trees": len(z["x"]), "cut": int(z["cut"])}
    b = j["bounds"]; big = (b[0] - pad, b[1] - pad, b[2] + pad, b[3] + pad)
    chm = np.nan_to_num(_fill_holes(_fill_holes(read_mosaic(j["files"], big, res)))); sm = trees.smooth(chm, res, m["smooth_sigma_m"])
    r, c, h = trees.find_tops(chm, res, m, sm); lab = trees.grow_crowns(sm, (r, c), m["min_height_m"], m.get("crown_floor_frac", 0.0))
    x, y = big[0] + (c + 0.5) * res, big[3] - (r + 0.5) * res; keep = (x > b[0]) & (x < b[2]) & (y > b[1]) & (y < b[3])
    if j["boundary"] and keep.any():
        keep &= _mask(j["boundary"], big, res, j["epsg"])[r, c]
    i = np.flatnonzero(keep); new = np.zeros(len(r) + 1, np.int32); new[i + 1] = np.arange(1, len(i) + 1); lab = new[lab]
    r, c, x, y, h = r[i], c[i], x[i], y[i], h[i]; rim = np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))
    poly = trees.crown_polygons(lab, np.column_stack([x, y]), big[0], big[3], res, j["epsg"]) if len(i) else {}
    wkb = [bytes(poly[k].ExportToWkb()) for k in range(1, len(i) + 1)]
    g = _window(j["dtm"], (np.floor(big[0]), np.floor(big[1]), np.ceil(big[2]), np.ceil(big[3])))
    elev = g[np.floor(np.ceil(big[3]) - y).astype(int), np.floor(x - np.floor(big[0])).astype(int)] if len(i) else np.empty(0)
    roof = _mask(j["buildings"], big, res, j["epsg"])[r, c] if j["buildings"] and len(i) else np.zeros(len(i), bool)
    out.parent.mkdir(parents=True, exist_ok=True); tmp = out.with_name(out.stem + ".tmp.npz"); cut = int((rim > 0).sum())
    np.savez_compressed(tmp, settings=settings, cut=cut, x=x, y=y, height_m=np.round(h, 2), crown_m2=np.bincount(lab.ravel(), minlength=len(i) + 1)[1:] * res * res,
                        elev_m=np.round(elev, 1), on_building=roof.astype("int16"), wkb=np.frombuffer(b"".join(wkb), "uint8"), ends=np.cumsum([len(w) for w in wkb], dtype="int64"))
    tmp.replace(out)
    return {"status": "ok", "trees": len(i), "cut": cut}


def load_block(path):
    with np.load(path) as z:
        t = {k: z[k] for k in FIELDS}; raw = z["wkb"].tobytes(); ends = z["ends"].tolist()
    t["wkb"] = [raw[a:b] for a, b in zip([0, *ends], ends)]
    return t


@contextmanager
def geodatabase(path):
    """A new file geodatabase, built in memory and then saved. Writing it straight to disk is about 40 times slower.
    An existing one is replaced only after the new one is complete."""
    path = Path(path); mem = f"/vsimem/{os.getpid()}_{path.name}"; ds = ogr.GetDriverByName("OpenFileGDB").CreateDataSource(mem); tmp = path.with_name(path.stem + ".saving")
    try:
        try:
            yield ds
        finally:
            ds.Close()          # before its files in memory go away, also when the build failed
        shutil.rmtree(tmp, ignore_errors=True); tmp.mkdir(parents=True)
        for n in gdal.ReadDir(mem):
            if n not in (".", "..") and gdal.CopyFile(f"{mem}/{n}", str(tmp / n)) != 0:
                raise OSError(f"could not save {n} to {tmp}")
        replace_folder(tmp, path)
    finally:
        gdal.RmdirRecursive(mem); shutil.rmtree(tmp, ignore_errors=True)


def replace_folder(new, path, wait_s=60):
    """Put a finished folder where the old one was. Windows can hold new files for a few seconds (virus scan), so moves are retried.
    If something keeps a folder open, such as ArcGIS Pro, the old one stays where it is."""
    new, path = Path(new), Path(path); old = path.with_name(path.stem + ".old")

    def move(a, b):
        end = time.time() + wait_s
        while True:
            try:
                return a.rename(b)
            except OSError as e:
                if time.time() > end:
                    raise OSError(f"{a} is in use. Close it in ArcGIS Pro and run this again ({e})") from e
                time.sleep(0.5)
    had = path.exists()
    if had:
        shutil.rmtree(old, ignore_errors=True); move(path, old)
    try:
        move(new, path)
    except OSError:
        if had:
            move(old, path)
        raise
    shutil.rmtree(old, ignore_errors=True)


def _layer(ds, name, kind, epsg, fields):
    """fields: [(name, 'int' | 'short' | 'float' | 'text')]"""
    lyr = ds.CreateLayer(name, rio.srs(epsg), kind)
    for f, t in fields:
        d = ogr.FieldDefn(f, {"float": ogr.OFTReal, "text": ogr.OFTString}.get(t, ogr.OFTInteger))
        if t == "text":
            d.SetWidth(60)
        elif t != "int":
            d.SetSubType(ogr.OFSTFloat32 if t == "float" else ogr.OFSTInt16)
        lyr.CreateField(d)
    return lyr


TREE_FIELDS = [("tree_id", "int"), ("height_m", "float"), ("crown_m2", "float"), ("crown_diam_m", "float"), ("elev_m", "float"), ("on_building", "short")]


def write_trees(ds, blocks, epsg, tops_name, crowns_name, progress=None):
    """Points and crowns with the same tree_id and fields. Blocks are read in order, so a rerun on the same trees gives the same ids. Returns the count."""
    tops, crowns = _layer(ds, tops_name, ogr.wkbPoint, epsg, TREE_FIELDS), _layer(ds, crowns_name, ogr.wkbMultiPolygon, epsg, TREE_FIELDS)
    dt, dc = tops.GetLayerDefn(), crowns.GetLayerDefn(); n = 0
    for k, p in enumerate(blocks, 1):
        t = load_block(p); diam = np.round(2 * np.sqrt(t["crown_m2"] / np.pi), 2)
        rows = zip(t["x"].tolist(), t["y"].tolist(), t["height_m"].tolist(), t["crown_m2"].tolist(), diam.tolist(), t["elev_m"].tolist(), t["on_building"].tolist(), t["wkb"])
        for x, y, h, a, d, e, roof, w in rows:
            n += 1; pt = ogr.Geometry(ogr.wkbPoint); pt.AddPoint_2D(x, y)
            for lyr, defn, g in ((tops, dt, pt), (crowns, dc, ogr.ForceToMultiPolygon(ogr.CreateGeometryFromWkb(w)))):
                f = ogr.Feature(defn); f.SetField(0, n); f.SetField(1, h); f.SetField(2, a); f.SetField(3, d)
                if e == e:                              # no ground elevation there: leave it empty
                    f.SetField(4, e)
                f.SetField(5, roof); f.SetGeometryDirectly(g); lyr.CreateFeature(f)
        if progress:
            progress(k, n)
    return n


# ---------------------------------------------------------------------------
# Canopy gaps
# ---------------------------------------------------------------------------

def gap_block(job):
    """job: id, bounds, chm (Basin-wide 1 m), exclude, boundary, rule, epsg, out. Writes a 0 or 1 raster of the block."""
    return _pool_job(_gaps, job)


def _gaps(j):
    rule = j["rule"]; radius = rule["min_width_m"] / 2; pad = int(np.ceil(2 * radius)) + 2; b = j["bounds"]; big = (b[0] - pad, b[1] - pad, b[2] + pad, b[3] + pad)
    chm = _window(j["chm"], big); low = np.isfinite(chm) & (np.nan_to_num(chm, nan=99) < rule["canopy_under_m"])
    if j["exclude"]:
        low &= ~_mask(j["exclude"], big, 1.0, j["epsg"])
    if j["boundary"]:
        low &= _mask(j["boundary"], big, 1.0, j["epsg"])
    core = ndimage.distance_transform_edt(low) >= radius if not low.all() else low             # centres where the circle fits
    gap = ndimage.distance_transform_edt(~core) < radius if core.any() else core               # everything those circles cover
    gap = gap[pad:-pad, pad:-pad]; rio.write_tif(j["out"], gap, b[0], b[3], 1.0, j["epsg"], NODATA, integer=True)
    return {"status": "ok", "acres": float(gap.sum() / ACRE_M2)}


def gap_polygons(files, vrt, min_acres, epsg):
    """Openings of at least min_acres. Polygons are traced on all blocks at once, so one that crosses a block edge stays whole."""
    rio.build_vrt(vrt, files); ds = gdal.Open(str(vrt)); band = ds.GetRasterBand(1)
    mem = ogr.GetDriverByName("Memory").CreateDataSource(""); lyr = mem.CreateLayer("g", rio.srs(epsg), ogr.wkbPolygon)
    lyr.CreateField(ogr.FieldDefn("v", ogr.OFTInteger)); gdal.Polygonize(band, band, lyr, 0); lyr.ResetReading()
    return [f.GetGeometryRef().Clone() for f in lyr if f["v"] == 1 and f.GetGeometryRef().GetArea() >= min_acres * ACRE_M2]


def write_gaps(ds, polygons, epsg, name):
    """Largest first. Returns the count."""
    lyr = _layer(ds, name, ogr.wkbMultiPolygon, epsg, [("gap_id", "int"), ("acres", "float")]); defn = lyr.GetLayerDefn()
    for n, g in enumerate(sorted(polygons, key=lambda q: -q.GetArea()), 1):
        f = ogr.Feature(defn); f.SetField(0, n); f.SetField(1, round(g.GetArea() / ACRE_M2, 3)); f.SetGeometryDirectly(ogr.ForceToMultiPolygon(g.Clone())); lyr.CreateFeature(f)
    return len(polygons)
