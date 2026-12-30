"""
src/lidar.py — per-tile LAS/LAZ processing for the 2022 acquisition.

Built for a multi-terabyte LAZ archive on a network-attached drive:
  * one network read per tile (copy to local scratch, process locally, delete)
  * one decompression pass per tile when the tile fits in memory, chunked two-pass otherwise
  * every tile writes its own partial (.npz) so a run can be stopped and resumed, and
    tiles can be processed in parallel with a multiprocessing pool
  * p95 is carried as a per-cell height histogram, so partials from overlapping tiles merge exactly

Public pieces used by notebooks/00a_las_to_chm.ipynb:
    drive_inventory(root)                     what is on the drive, by folder and extension (no file opens)
    header_index(paths)                       extent, count, format per tile from headers only
    sample_classification(path, n)            share of ground / unclassified in a point sample
    process_tile(args)                        DTM -> HAG -> CHM tile + 30 m partial; safe for Pool.map
    merge_partials(partial_paths, grid)       sums partials into the 30 m metric arrays
"""
from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import ndimage

HIST_BIN_M = 0.5
HIST_MAX_M = 80.0
N_BINS = int(HIST_MAX_M / HIST_BIN_M)
N_LOW = int(2 / HIST_BIN_M)            # bins at or below 2 m, kept apart from hist so p95 stays a canopy percentile
NOISE_CLASSES = (7, 18)
STRAY_CLASS = 7                      # what a return found by StrayReturns becomes in the height-normalized LAZ
ROOF_CLASS = 6                       # and what a return found by src/roofs.py becomes
NONVEG_CLASSES = (6, 9, 17)          # building, water, bridge deck: never canopy. USGS left buildings unclassified, so class 6 comes from src/roofs.py


# ---------------------------------------------------------------------------
# Inventory
# ---------------------------------------------------------------------------

def drive_inventory(root: str | Path) -> pd.DataFrame:
    """Walk the drive once with os.scandir; return size and count by (folder, extension). Opens no files."""
    rows = {}
    for dirpath, _, files in os.walk(root):
        for f in files:
            ext = Path(f).suffix.lower()
            try:
                size = os.stat(os.path.join(dirpath, f)).st_size
            except OSError:
                continue
            k = (dirpath, ext)
            r = rows.setdefault(k, {"folder": dirpath, "ext": ext, "files": 0, "gb": 0.0})
            r["files"] += 1
            r["gb"] += size / 1e9
    return pd.DataFrame(rows.values()).sort_values("gb", ascending=False) if rows else pd.DataFrame(columns=["folder", "ext", "files", "gb"])


def header_index(paths: list[Path]) -> pd.DataFrame:
    """Header-only read per tile (fast even over the network)."""
    import laspy
    from src.rio import tile_epsg
    rows = []
    for p in paths:
        try:
            with laspy.open(p) as f:
                h = f.header
                try:
                    epsg = tile_epsg(h)
                except Exception:
                    epsg = None
                rows.append({"tile": p.name, "path": str(p), "points": h.point_count, "gb": p.stat().st_size / 1e9,
                             "xmin": h.mins[0], "ymin": h.mins[1], "xmax": h.maxs[0], "ymax": h.maxs[1],
                             "zmin": h.mins[2], "zmax": h.maxs[2],
                             "pts_per_m2": h.point_count / max((h.maxs[0] - h.mins[0]) * (h.maxs[1] - h.mins[1]), 1),
                             "point_format": h.point_format.id, "version": str(h.version), "epsg": epsg})
        except Exception as e:
            rows.append({"tile": p.name, "path": str(p), "error": str(e)})
    return pd.DataFrame(rows)


def sample_classification(path: Path, n: int = 1_000_000, ground_class: int = 2) -> dict:
    """Share of ground, unclassified, and first returns in the first n points."""
    import laspy
    with laspy.open(path) as f:
        pts = next(iter(f.chunk_iterator(n)))
    cls = np.asarray(pts.classification)
    rn = np.asarray(pts.return_number)
    return {"tile": path.name, "pct_ground": float((cls == ground_class).mean() * 100),
            "pct_unclassified": float(np.isin(cls, [0, 1]).mean() * 100), "pct_first": float((rn == 1).mean() * 100)}


# ---------------------------------------------------------------------------
# Per-tile processing
# ---------------------------------------------------------------------------

def _build_dtm(xg, yg, zg, bounds, res, max_fill_m=None):
    """Mean class-2 elevation per cell, nearest-filled, 3x3 smoothed. The filled surface is what normalizes
    heights. Also returns a mask of cells farther than max_fill_m from any ground point (open water, building
    interiors, tile slivers); the published DTM carries NoData there instead of the interpolated value."""
    xmin, ymin, xmax, ymax = bounds
    nc = int(np.ceil((xmax - xmin) / res)) + 1
    nr = int(np.ceil((ymax - ymin) / res)) + 1
    ci = np.clip(((xg - xmin) / res).astype(int), 0, nc - 1)
    ri = np.clip(((ymax - yg) / res).astype(int), 0, nr - 1)
    s = np.zeros((nr, nc)); n = np.zeros((nr, nc))
    np.add.at(s, (ri, ci), zg); np.add.at(n, (ri, ci), 1)
    dtm = np.where(n > 0, s / np.maximum(n, 1), np.nan)
    far = np.zeros((nr, nc), dtype=bool)
    if np.isnan(dtm).any():
        dist, (ir, ic) = ndimage.distance_transform_edt(np.isnan(dtm), return_indices=True)
        dtm = dtm[ir, ic]
        if max_fill_m:
            far = dist * res > max_fill_m
    return ndimage.uniform_filter(dtm, 3, mode="nearest"), far


def _footprint_mask(tr, native_bounds, bounds, shape, res=1.0):
    """True for output pixels whose centres fall inside the tile's native footprint. With a CRS change the
    native square is slightly rotated in the working CRS, so the envelope has slivers this tile has no data for."""
    if tr.identity:
        return np.ones(shape, dtype=bool)
    nr, nc = shape
    cx = bounds[0] + (np.arange(nc) + 0.5) * res
    cy = bounds[3] - (np.arange(nr) + 0.5) * res
    gx, gy = np.meshgrid(cx, cy)
    ux, uy = tr.inverse(gx.ravel(), gy.ravel())
    xmin, ymin, xmax, ymax = native_bounds
    return ((ux >= xmin) & (ux < xmax) & (uy >= ymin) & (uy < ymax)).reshape(shape)


def has_points(dsm, reach=5):
    """True for the cells a tile's points cover, with gaps up to twice reach (cells) across closed. A tile's own edge counts as covered."""
    pad = 2 * reach; a = np.pad(np.isfinite(dsm), pad, mode="edge")
    near = ndimage.distance_transform_edt(~a) <= reach if a.any() else a
    inside = ndimage.distance_transform_edt(near) > reach if not near.all() else near
    return ndimage.binary_dilation(inside, np.ones((3, 3)))[pad:-pad, pad:-pad]


def trim_ground(paths):
    """Take the bare earth off a finished tile where the survey has no points, and return how many cells went. A tile with nothing to trim is not written.

    The bare earth is filled up to dtm_max_fill_m past the last ground point. Where the survey was cut on a slant, along 120 degrees west and at its
    outer edge, that fill is a flat band up to 10 m wide, and in the mosaic it covered the next tile's real ground. paths: the DTM and DSM tiles."""
    from src import rio
    dtm, dsm = paths
    if not Path(dtm).exists() or not Path(dsm).exists():
        return 0
    z, (x0, y1, res), epsg, nod = rio.read_tif(dtm); s, _, _, snod = rio.read_tif(dsm)
    drop = (z != nod) & ~has_points(np.where(s == snod, np.nan, s)); n = int(drop.sum())
    if n:
        z[drop] = nod; rio.write_tif(dtm, z, x0, y1, res, epsg, nod)
    return n


def _fill_holes(a, min_neighbours=5):
    """Fill empty cells that have at least min_neighbours finite cells in their 3x3 with the neighbour mean."""
    fin = np.isfinite(a)
    s = ndimage.convolve(np.where(fin, a, 0.0), np.ones((3, 3)), mode="constant")
    n = ndimage.convolve(fin.astype(float), np.ones((3, 3)), mode="constant")
    fill = ~fin & (n >= min_neighbours)
    out = a.copy()
    out[fill] = s[fill] / n[fill]
    return out


def scan_cos(pts, n):
    """Cosine of the scan angle per point. LAS 1.4 formats store 0.006 degree steps, older formats whole degrees."""
    for name, step in (("scan_angle", 0.006), ("scan_angle_rank", 1.0)):
        try:
            a = np.asarray(getattr(pts, name), dtype="float32")
        except AttributeError:
            continue
        return np.cos(np.radians(a * step))
    return np.ones(n, dtype="float32")


def _box(a, axes):
    """Sum of each cell and its neighbours along the given axes."""
    for ax in axes:
        a = np.moveaxis(a, ax, 0); b = a.copy(); b[1:] += a[:-1]; b[:-1] += a[1:]; a = np.moveaxis(b, 0, ax)
    return a


class StrayReturns:
    """Finds returns from clouds, smoke, and birds that USGS left unclassified. Flight lines cross the same ground at different times, so a
    treetop shows up in every line and a cloud in only one. A return is stray when it is above min_height_m, the other lines have at least
    min_cover returns around that spot (3 by 3 voxels), and none of theirs is in its own or a touching voxel. Below min_height_m, branches
    seen from one side pass the same test, so a low return is stray only with min_overhead stray returns of its own line above that spot.
    Ground that only one line covers cannot be judged and is left alone.
    Add every return of the tile first, in any number of pieces, then call find. Heights that are NaN are ignored."""

    def __init__(self, bounds, rule, max_hag):
        self.v, self.low, self.cover, self.above, self.top = float(rule["voxel_m"]), float(rule["min_height_m"]), int(rule["min_cover"]), int(rule["min_overhead"]), float(max_hag)
        self.x0, self.y1 = bounds[0], bounds[3]; self.base = int(np.ceil((self.low + 1) / self.v))                    # voxel layers below min_height_m
        self.shape = tuple(int(np.ceil(d / self.v)) + 1 for d in (bounds[3] - bounds[1], bounds[2] - bounds[0])) + (self.base + int(np.ceil((self.top - self.low) / self.v)) + 1,)
        self.lines, self.stray = {}, None

    def _cell(self, x, y, h):
        i = [np.clip(np.floor(a / self.v).astype(np.int64), 0, n - 1) for a, n in zip((self.y1 - y, x - self.x0, h - self.low + self.base * self.v), self.shape)]
        return (i[0] * self.shape[1] + i[1]) * self.shape[2] + i[2]

    def add(self, x, y, h, line):
        ok = (h > -1) & (h <= self.top); c = self._cell(x[ok], y[ok], h[ok]); line = line[ok]
        for s in np.unique(line):
            n = np.bincount(c[line == s], minlength=int(np.prod(self.shape))).astype(np.int32); self.lines[s] = self.lines[s] + n if s in self.lines else n

    def _decide(self):
        total = sum(self.lines.values()); self.stray = {}
        for s, own in self.lines.items():
            other = (total - own).reshape(self.shape)
            alone = (_box(other, (0, 1, 2)) == 0) & (_box(other.sum(2), (0, 1)) >= self.cover)[:, :, None]
            overhead = _box((own.reshape(self.shape) * alone)[:, :, self.base:].sum(2), (0, 1)); alone[:, :, :self.base] &= (overhead >= self.above)[:, :, None]; self.stray[s] = alone.ravel()
        self.lines = {}

    def find(self, x, y, h, line):
        if self.stray is None:
            self._decide()
        out = np.zeros(len(x), bool); i = np.flatnonzero((h > -1) & (h <= self.top)); c = self._cell(x[i], y[i], h[i])
        for s in np.unique(line[i]):
            m = line[i] == s; out[i[m]] = self.stray[s][c[m]]
        return out


def partial_current(p, roofs=False) -> bool:
    """True when a tile's partial exists, carries the counts the fuels stage needs, and was made with the stray return filter, and the roof filter if roofs."""
    if not Path(p).exists():
        return False
    with np.load(p) as d:
        return "n_low" in d.files and "n_stray" in d.files and (not roofs or "n_roof" in d.files)


def _accumulate(acc, hist, low, x, y, hag, first, cls, nret, cosang, grid, band, ground_class, use_first):
    x0, y1, g, nrow, ncol = grid
    ci = np.floor((x - x0) / g).astype(int); ri = np.floor((y1 - y) / g).astype(int)
    ok = (ri >= 0) & (ri < nrow) & (ci >= 0) & (ci < ncol)
    ri, ci, h, fr, cl, nr = ri[ok], ci[ok], hag[ok], first[ok], cls[ok], nret[ok]
    np.add.at(acc["cos_sum"], (ri, ci), cosang[ok])
    m = h <= 2; np.add.at(low, (ri[m], ci[m], np.minimum((h[m] / HIST_BIN_M).astype(int), N_LOW - 1)), 1)
    # penetrability: above 2 m, a single-return pulse means a solid surface (roof, rock); canopy yields several returns
    m = fr & (h > 2); np.add.at(acc["n_gt2_first"], (ri[m], ci[m]), 1)
    m = m & (nr == 1); np.add.at(acc["n_gt2_single"], (ri[m], ci[m]), 1)
    base = fr if use_first else np.ones_like(fr, dtype=bool)
    np.add.at(acc["n_first"], (ri[base], ci[base]), 1)
    m = base & (h > 2); np.add.at(acc["n_first_gt2"], (ri[m], ci[m]), 1)
    m = base & (h > 5); np.add.at(acc["n_first_gt5"], (ri[m], ci[m]), 1)
    np.add.at(acc["n_all"], (ri, ci), 1)
    m = h > 0.5; np.add.at(acc["n_all_gt05"], (ri[m], ci[m]), 1)
    m = (h >= band[0]) & (h < band[1]); np.add.at(acc["n_mid"], (ri[m], ci[m]), 1)
    m = cl == ground_class; np.add.at(acc["n_ground"], (ri[m], ci[m]), 1)
    m = h > 2
    b = np.minimum((h[m] / HIST_BIN_M).astype(int), N_BINS - 1)
    np.add.at(hist, (ri[m], ci[m], b), 1)


def _write_normalized_inmemory(las, x, y, z, dtm, bounds, res, src, args, L, changed):
    """AOI-filtered, height-normalized copy of the tile. Keeps z and adds HeightAboveGround (float32),
    or replaces z with HAG when normalized_write_extra_dim is false. Written straight to the share.
    A copy that is already there is kept when there is nothing new to mark in it."""
    import laspy
    out = Path(args["normalized_dir"]) / (src.stem + "_hag.laz")
    if out.exists() and not changed:
        return
    dr = np.clip(((bounds[3] - y) / res).astype(int), 0, dtm.shape[0] - 1)
    dc = np.clip(((x - bounds[0]) / res).astype(int), 0, dtm.shape[1] - 1)
    hag = (z - dtm[dr, dc]).astype("float32")
    if L.get("normalized_write_extra_dim", True):
        las.add_extra_dim(laspy.ExtraBytesParams(name="HeightAboveGround", type=np.float32, description="z minus DTM (class 2 mean, 1 m)"))
        las.HeightAboveGround = hag
    else:
        las.z = hag
    tmp = out.with_suffix(".tmp.laz")
    las.write(tmp)
    tmp.replace(out)


def process_tile(args: dict) -> dict:
    """
    Pool entry point. Never raises: a bad tile comes back as status "error: ..." so one corrupt file cannot end
    a multi-day run, and the staged copy is always removed. Tiles with no ground (open lake) leave a marker in
    partial_dir so reruns skip them; errors leave nothing, so reruns retry them.
    """
    src = Path(args["path"])
    marker = Path(args["partial_dir"]) / (src.stem + ".noground")
    if marker.exists():
        return {"tile": src.name, "status": "skipped (no ground)", "seconds": 0}
    t0 = time.time()
    try:
        r = _process_tile(args)
        if r["status"].startswith("no ground"):
            marker.write_text(r["status"])
        return r
    except Exception as e:
        return {"tile": src.name, "status": f"error: {type(e).__name__}: {e}", "seconds": round(time.time() - t0, 1)}
    finally:
        if args.get("scratch"):
            for p in (Path(args["scratch"]) / src.name, Path(args["scratch"]) / (src.name + ".part")):
                try: p.unlink(missing_ok=True)
                except OSError: pass


def _process_tile(args: dict) -> dict:
    """
    One tile: stage locally (optional), transform x, y to the working CRS, DTM from ground class, HAG,
    1 m CHM, DSM, and DTM tiles, and the 30 m partial.
    args keys: path, grid (x0, y1, g, nrow, ncol), cfg_lidar, wcrs, chm_dir, partial_dir,
               scratch (or None), in_memory_max_points, normalized_dir (or None), dtm_dir (or None),
               dsm_dir (or None), src_epsg (tile CRS; None means already in wcrs), buildings (polygon file, or None when none is mapped in the tile)
    Returns a small dict of stats; writes <partial_dir>/<tile>.npz and <chm_dir>/<tile>_chm1m.tif, plus DTM and DSM tiles.
    Normalized LAZ copies keep the tile's native x, y and CRS; only heights are added.
    """
    import laspy
    from src import rio

    t0 = time.time()
    src = Path(args["path"]); L = args["cfg_lidar"]; grid = args["grid"]
    x0, y1, g, nrow, ncol = grid
    wepsg = rio.epsg_of(args["wcrs"]); nodata = L["nodata"]
    partial = Path(args["partial_dir"]) / (src.stem + ".npz")
    chm_out = Path(args["chm_dir"]) / (src.stem + "_chm1m.tif")
    dtm_dir = Path(args["dtm_dir"]) if args.get("dtm_dir") else None
    dtm_out = dtm_dir / (src.stem + "_dtm1m.tif") if dtm_dir else None
    dsm_dir = Path(args["dsm_dir"]) if args.get("dsm_dir") else None
    dsm_out = dsm_dir / (src.stem + "_dsm1m.tif") if dsm_dir else None
    find_roofs = bool(L.get("roofs") and args.get("buildings"))
    made = partial_current(partial) and chm_out.exists() and all(p is None or p.exists() for p in (dtm_out, dsm_out))
    if made and partial_current(partial, find_roofs):
        return {"tile": src.name, "status": "skipped (done)", "seconds": 0}
    # past this line, made means only the roofs are missing: the ground and surface tiles stay as they are, so nothing built from them is redone

    # stage locally: one network read instead of two decompression passes over the wire
    local = src
    if args.get("scratch"):
        local = Path(args["scratch"]) / src.name
        if not local.exists() or local.stat().st_size != src.stat().st_size:     # a killed copy leaves a short file
            part = local.with_name(local.name + ".part")
            shutil.copyfile(src, part)
            part.replace(local)
    read_s = time.time() - t0

    with laspy.open(local) as f:
        h = f.header
        n_pts = h.point_count
        native = (float(h.mins[0]), float(h.mins[1]), float(h.maxs[0]), float(h.maxs[1]))
        tile_epsg = args.get("src_epsg") or rio.tile_epsg(h) or wepsg
    tr = rio.Transformer(tile_epsg, wepsg, native)
    bounds = tr.bounds_dst(native, pad=1.0) if not tr.identity else \
        (np.floor(native[0]), np.floor(native[1]), np.ceil(native[2]), np.ceil(native[3]))
    res = L["dtm_res_m"]; gc = L["ground_class"]; band = tuple(L["mid_canopy_band_m"])
    use_first = L["point_metrics_use_first_returns_for_cover"]

    # local 30 m sub-grid covering this tile (+1 cell), accumulated then placed in the partial with an offset
    r_off = max(int(np.floor((y1 - bounds[3]) / g)), 0); c_off = max(int(np.floor((bounds[0] - x0) / g)), 0)
    r_end = min(int(np.ceil((y1 - bounds[1]) / g)), nrow); c_end = min(int(np.ceil((bounds[2] - x0) / g)), ncol)
    sub_rows, sub_cols = r_end - r_off, c_end - c_off
    if sub_rows <= 0 or sub_cols <= 0:
        return {"tile": src.name, "status": "outside grid", "seconds": time.time() - t0}
    sub_grid = (x0 + c_off * g, y1 - r_off * g, g, sub_rows, sub_cols)
    keys = ["n_first", "n_first_gt2", "n_first_gt5", "n_all", "n_all_gt05", "n_mid", "n_ground", "n_gt2_first", "n_gt2_single", "cos_sum"]
    acc = {k: np.zeros((sub_rows, sub_cols), dtype=np.float64) for k in keys}
    hist = np.zeros((sub_rows, sub_cols, N_BINS), dtype=np.uint32)
    low = np.zeros((sub_rows, sub_cols, N_LOW), dtype=np.uint32)
    cw = int(bounds[2] - bounds[0]); ch = int(bounds[3] - bounds[1])
    chm = np.full((ch, cw), -1.0, dtype="float32")
    dsm = np.full((ch, cw), -np.inf, dtype="float64")

    def handle_points(x, y, z, rn, cls, nret, cosang, dtm):
        dr = np.clip(((bounds[3] - y) / res).astype(int), 0, dtm.shape[0] - 1)
        dc = np.clip(((x - bounds[0]) / res).astype(int), 0, dtm.shape[1] - 1)
        hag = z - dtm[dr, dc]
        valid = (hag > -1.0) & (hag <= L["max_hag_m"]) & ~np.isin(cls, NOISE_CLASSES)
        # DSM: highest first return of any non-noise class (roofs, water, and bridges included), absolute elevation
        f = valid & (rn == 1)
        cr = np.clip((bounds[3] - y[f]).astype(int), 0, ch - 1); cc = np.clip((x[f] - bounds[0]).astype(int), 0, cw - 1)
        np.maximum.at(dsm, (cr, cc), z[f])
        roof = valid & (cls == ROOF_CLASS) & ((rn == 1) | (not use_first))                    # no canopy here, but still part of the area cover is a share of
        ri, ci = np.floor((sub_grid[1] - y[roof]) / g).astype(int), np.floor((x[roof] - sub_grid[0]) / g).astype(int); ok = (ri >= 0) & (ri < sub_rows) & (ci >= 0) & (ci < sub_cols)
        np.add.at(acc["n_first"], (ri[ok], ci[ok]), 1)
        keep = valid & ~np.isin(cls, NONVEG_CLASSES)
        x, y, hag, rn, cls, nret = x[keep], y[keep], np.clip(hag[keep], 0, None), rn[keep], cls[keep], nret[keep]
        cosang = cosang[keep]
        first = rn == 1
        cr = np.clip((bounds[3] - y[first]).astype(int), 0, ch - 1); cc = np.clip((x[first] - bounds[0]).astype(int), 0, cw - 1)
        np.maximum.at(chm, (cr, cc), hag[first].astype("float32"))
        _accumulate(acc, hist, low, x, y, hag, first, cls, nret, cosang, sub_grid, band, gc, use_first)

    def heights_of(x, y, z, cls, dtm):
        """Height above ground, NaN for returns USGS already marked as noise."""
        r = np.clip(((bounds[3] - y) / res).astype(int), 0, dtm.shape[0] - 1); c = np.clip(((x - bounds[0]) / res).astype(int), 0, dtm.shape[1] - 1)
        return np.where(np.isin(cls, NOISE_CLASSES), np.nan, z - dtm[r, c])

    n_ground = n_stray = n_roof = 0
    strays = StrayReturns(bounds, L["stray_returns"], L["max_hag_m"]) if L.get("stray_returns") else None
    roofs = None
    if find_roofs:
        from src.roofs import RoofReturns
        roofs = RoofReturns(bounds, L["roofs"], args["buildings"], wepsg, L["max_hag_m"])
    max_fill = L.get("dtm_max_fill_m", 10)
    if n_pts <= args.get("in_memory_max_points", 60_000_000):
        las = laspy.read(local)                       # single decompression
        x, y = tr.forward(np.asarray(las.x), np.asarray(las.y)); z = np.asarray(las.z)
        cls = np.asarray(las.classification); rn = np.asarray(las.return_number); nret = np.asarray(las.number_of_returns)
        cosang = scan_cos(las, len(x))
        gm = cls == gc; n_ground = int(gm.sum())
        if n_ground < L["min_ground_points_per_tile"]:
            return {"tile": src.name, "status": f"no ground ({n_ground})", "seconds": time.time() - t0}
        dtm, far = _build_dtm(x[gm], y[gm], z[gm], bounds, res, max_fill)
        parts = [slice(s, s + 5_000_000) for s in range(0, len(x), 5_000_000)]
        if strays:
            line = np.asarray(las.point_source_id); cls = np.array(cls)
            for p in parts:
                strays.add(x[p], y[p], heights_of(x[p], y[p], z[p], cls[p], dtm), line[p])
            m = np.concatenate([strays.find(x[p], y[p], heights_of(x[p], y[p], z[p], cls[p], dtm), line[p]) for p in parts])
            n_stray = int(m.sum()); cls[m] = STRAY_CLASS
        if roofs:
            cls = np.array(cls)
            for p in parts:
                roofs.add(x[p], y[p], heights_of(x[p], y[p], z[p], cls[p], dtm), rn[p], nret[p])
            m = np.concatenate([roofs.find(x[p], y[p], heights_of(x[p], y[p], z[p], cls[p], dtm)) for p in parts]) & (cls != gc)
            n_roof = int(m.sum()); cls[m] = ROOF_CLASS
        if n_stray or n_roof:
            las.classification = cls
        for s in range(0, len(x), 5_000_000):
            e = s + 5_000_000
            handle_points(x[s:e], y[s:e], z[s:e], rn[s:e], cls[s:e], nret[s:e], cosang[s:e], dtm)
        if args.get("normalized_dir"):
            _write_normalized_inmemory(las, x, y, z, dtm, bounds, res, src, args, L, n_roof if made else n_stray + n_roof)
        del las, x, y, z, cls, rn, nret, cosang
    else:                                              # chunked two-pass for very large tiles
        gx, gy, gz = [], [], []
        with laspy.open(local) as f:
            for pts in f.chunk_iterator(5_000_000):
                m = np.asarray(pts.classification) == gc
                tx, ty = tr.forward(np.asarray(pts.x)[m], np.asarray(pts.y)[m])
                gx.append(tx); gy.append(ty); gz.append(np.asarray(pts.z)[m])
        gx, gy, gz = map(np.concatenate, (gx, gy, gz)); n_ground = len(gz)
        if n_ground < L["min_ground_points_per_tile"]:
            return {"tile": src.name, "status": f"no ground ({n_ground})", "seconds": time.time() - t0}
        dtm, far = _build_dtm(gx, gy, gz, bounds, res, max_fill)
        del gx, gy, gz
        if strays or roofs:                            # one more read, because every return has to be counted before any is judged
            with laspy.open(local) as f:
                for pts in f.chunk_iterator(5_000_000):
                    px, py = tr.forward(np.asarray(pts.x), np.asarray(pts.y))
                    hh = heights_of(px, py, np.asarray(pts.z), np.asarray(pts.classification), dtm)
                    if strays:
                        strays.add(px, py, hh, np.asarray(pts.point_source_id))
                    if roofs:
                        roofs.add(px, py, hh, np.asarray(pts.return_number), np.asarray(pts.number_of_returns))
        writer = None
        if args.get("normalized_dir"):
            out_laz = Path(args["normalized_dir"]) / (src.stem + "_hag.laz"); tmp_laz = out_laz.with_suffix(".tmp.laz")
            with laspy.open(local) as f:
                hdr = f.header
            writer = laspy.open(tmp_laz, mode="w", header=hdr)
        with laspy.open(local) as f:
            for pts in f.chunk_iterator(5_000_000):
                px, py = tr.forward(np.asarray(pts.x), np.asarray(pts.y)); cls = np.array(pts.classification)
                if strays:
                    m = strays.find(px, py, heights_of(px, py, np.asarray(pts.z), cls, dtm), np.asarray(pts.point_source_id)); n_stray += int(m.sum()); cls[m] = STRAY_CLASS
                if roofs:
                    m = roofs.find(px, py, heights_of(px, py, np.asarray(pts.z), cls, dtm)) & (cls != gc); n_roof += int(m.sum()); cls[m] = ROOF_CLASS
                pts.classification = cls
                handle_points(px, py, np.asarray(pts.z),
                              np.asarray(pts.return_number), cls, np.asarray(pts.number_of_returns), scan_cos(pts, len(px)), dtm)
                if writer is not None:                 # chunked path: z becomes height above ground; x, y stay native
                    dr = np.clip(((bounds[3] - py) / res).astype(int), 0, dtm.shape[0] - 1)
                    dc = np.clip(((px - bounds[0]) / res).astype(int), 0, dtm.shape[1] - 1)
                    pts.z = np.asarray(pts.z) - dtm[dr, dc]
                    writer.write_points(pts)
        if writer is not None:
            writer.close(); tmp_laz.unlink() if made and out_laz.exists() and not n_roof else tmp_laz.replace(out_laz)

    # 1 m tiles are masked to the tile's own footprint so a reprojected tile's envelope slivers stay NoData
    foot = _footprint_mask(tr, native, bounds, (ch, cw))

    # bare earth: the DTM used for normalization, cropped to the tile, NoData beyond dtm_max_fill_m from ground
    if dtm_out is not None and not made:
        d = dtm[:ch, :cw].astype("float32")
        d[far[:ch, :cw] | ~foot] = nodata
        rio.write_tif(dtm_out, d, bounds[0], bounds[3], res, wepsg, nodata)

    # DSM: small holes filled from neighbours, NoData elsewhere
    if dsm_out is not None and not made:
        s = _fill_holes(np.where(np.isfinite(dsm), dsm, np.nan))
        s[~np.isfinite(s) | ~foot] = nodata
        rio.write_tif(dsm_out, s, bounds[0], bounds[3], 1, wepsg, nodata)

    # CHM pit fill and write
    nod = chm < 0
    med = ndimage.median_filter(np.where(nod, 0, chm), 3)
    chm = np.where(nod & (med > 2), med, chm); chm[chm < 0] = nodata
    chm[~foot] = nodata
    if n_roof or not made:
        rio.write_tif(chm_out, chm, bounds[0], bounds[3], 1, wepsg, nodata)
    np.savez_compressed(partial, r_off=r_off, c_off=c_off, hist=hist, n_low=low, n_stray=n_stray, n_roof=n_roof, **acc)

    return {"tile": src.name, "status": "ok", "points": n_pts, "ground": n_ground, "stray": n_stray, "roof": n_roof, "gb": src.stat().st_size / 1e9,
            "tile_epsg": tile_epsg, "transform_fit_mm": round(tr.fit_err_m * 1000, 3),
            "copy_seconds": round(read_s, 1), "seconds": round(time.time() - t0, 1)}


# ---------------------------------------------------------------------------
# Merge
# ---------------------------------------------------------------------------

def merge_partials(partial_paths: list[Path], grid, percentile: float = 95) -> dict:
    x0, y1, g, nrow, ncol = grid
    keys = ["n_first", "n_first_gt2", "n_first_gt5", "n_all", "n_all_gt05", "n_mid", "n_ground", "n_gt2_first", "n_gt2_single"]
    acc = {k: np.zeros((nrow, ncol)) for k in keys}
    hist = np.zeros((nrow, ncol, N_BINS), dtype=np.uint32)
    for p in partial_paths:
        d = np.load(p)
        r, c = int(d["r_off"]), int(d["c_off"])
        h = d["hist"]; rr, cc = h.shape[:2]
        hist[r:r + rr, c:c + cc] += h
        for k in keys:
            if k in d.files:
                acc[k][r:r + rr, c:c + cc] += d[k]
    cum = np.cumsum(hist, axis=2)
    tot = cum[:, :, -1]
    target = np.ceil(tot * percentile / 100.0)
    idx = (cum >= target[:, :, None]).argmax(axis=2)
    p95 = np.where(tot > 0, (idx + 0.5) * HIST_BIN_M, np.nan)
    with np.errstate(invalid="ignore", divide="ignore"):
        out = {
            "cover": np.where(acc["n_first"] > 0, acc["n_first_gt2"] / acc["n_first"] * 100, np.nan),
            "cover5": np.where(acc["n_first"] > 0, acc["n_first_gt5"] / acc["n_first"] * 100, np.nan),
            "mid_canopy_frac": np.where(acc["n_all_gt05"] > 0, acc["n_mid"] / acc["n_all_gt05"], np.nan),
            "return_density": np.where(acc["n_all"] > 0, acc["n_all"] / (g * g), np.nan),
            "ground_density": np.where(acc["n_all"] > 0, acc["n_ground"] / (g * g), np.nan),
            "p95": p95,
            # solid fraction: share of above-2 m first returns that were single-return pulses. ~1 = roof or rock, forest well below.
            "solid_frac": np.where(acc["n_gt2_first"] >= 20, acc["n_gt2_single"] / np.maximum(acc["n_gt2_first"], 1), np.nan),
        }
    return out
