"""
scripts/lidar_server.py - run the 2022 LiDAR processing on the server, one stage at a time.

Run from the lidar-2022 folder of the server's clone, with the Python that has laspy (see docs/SERVER_RUN.md):

    python scripts\\lidar_server.py check                packages, paths, write access, and free space on this machine
    python scripts\\lidar_server.py preflight            minutes: what is on the drive, CRS, AOI tiles, ground share
    python scripts\\lidar_server.py tiles --limit 5      5 random AOI tiles, to time a tile and look at the output
    python scripts\\lidar_server.py tiles                every AOI tile; resumable, finished tiles are skipped
    python scripts\\lidar_server.py merge                30 m metric rasters from the tile partials
    python scripts\\lidar_server.py terrain              DTM-derived predictors at terrain.res_m
    python scripts\\lidar_server.py fuels                canopy fuels for fire modeling, and a comparison to LANDFIRE
    python scripts\\lidar_server.py heights              height statistics and 30 m terrain on our grid and SIG's
    python scripts\\lidar_server.py basin1m              Basin-wide 1 m DTM, DSM, CHM, slope in degrees and percent, and hillshade
    python scripts\\lidar_server.py structure1m          1 m canopy cover and understory share from the points; resumable
    python scripts\\lidar_server.py treetest             compare treetop and crown methods on six tiles (not part of all)
    python scripts\\lidar_server.py trees                treetops and crowns for the whole Basin; resumable
    python scripts\\lidar_server.py gaps                 canopy openings from the 1 m canopy height
    python scripts\\lidar_server.py vegetation           trees, crowns, and gaps into one file geodatabase
    python scripts\\lidar_server.py publish              copy products, VRTs, logs, and a config snapshot to server.out_root
    python scripts\\lidar_server.py all                  every stage but check and treetest, in order

    --synthetic     fake tiles in UTM 11N under data/, nothing read from or written to the share or F:
    --workers N     override lidar.workers for the tiles stage
    --tiles A,B     process only these tile names (stems or file names)

Everything a stage needs from an earlier stage is a file in outputs/ (or outputs/_synthetic/), so stages can be
run on different days, and `tiles` can be stopped and rerun at any time.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))          # module level so spawned tile workers can import src
if (ROOT / ".pkgs").exists():
    sys.path.append(str(ROOT / ".pkgs"))   # laspy and lazrs, pip-installed here so arcgispro-py3 stays untouched
os.chdir(ROOT)

import numpy as np
import pandas as pd

from src.io import load_config, get_logger
from src import lidar, rio

METRIC_NAMES = {"cover": "lidar2022_cover_30m.tif", "cover5": "lidar2022_cover5m_30m.tif", "p95": "lidar2022_p95_30m.tif",
                "mid_canopy_frac": "lidar2022_midcanopy_30m.tif", "return_density": "lidar2022_return_density_30m.tif",
                "ground_density": "lidar2022_ground_density_30m.tif", "solid_frac": "lidar2022_solid_frac_30m.tif"}
TILE_SETS = [("chm", "chm_tiles_dir", "chm_2022_1m.vrt"), ("dtm", "dtm_tiles_dir", "dtm_2022_1m.vrt"),
             ("dsm", "dsm_tiles_dir", "dsm_2022_1m.vrt")]


# ---------------------------------------------------------------------------
# Paths and state
# ---------------------------------------------------------------------------

def setup(synthetic: bool):
    cfg = load_config()
    L = cfg["lidar"]
    if synthetic:
        base = Path("data/processed/_synthetic")
        st = {"out": Path("outputs/_synthetic"), "publish": Path("outputs/_synthetic/publish"),
              "las_dir": Path("data/raw/las_2022_synthetic"), "extra_las_dirs": [], "scratch": None, "normalized": base / "laz_hag",
              "partials": base / "point_metrics_tiles", "chm_tiles_dir": base / "chm_1m_tiles",
              "dtm_tiles_dir": base / "dtm_1m_tiles", "dsm_tiles_dir": base / "dsm_1m_tiles"}
    else:
        st = {"out": Path(cfg["paths"]["outputs"]), "publish": Path(cfg["server"]["out_root"]),
              "las_dir": Path(L["las_dir"]), "extra_las_dirs": [Path(p) for p in L.get("extra_las_dirs") or []], "scratch": L.get("local_scratch"), "normalized": L.get("normalized_dir"),
              "partials": Path(L["partials_dir"]), "chm_tiles_dir": Path(L["chm_tiles_dir"]),
              "dtm_tiles_dir": Path(L["dtm_tiles_dir"]), "dsm_tiles_dir": Path(L["dsm_tiles_dir"])}
    for k in ("out", "partials", "chm_tiles_dir", "dtm_tiles_dir", "dsm_tiles_dir"):
        Path(st[k]).mkdir(parents=True, exist_ok=True)
    st["synthetic"] = synthetic
    return cfg, st


def save_grid(st, grid):
    (st["out"] / "grid.json").write_text(json.dumps({"x0": grid[0], "y1": grid[1], "g": grid[2], "nrow": grid[3], "ncol": grid[4]}))


def load_grid(st):
    p = st["out"] / "grid.json"
    if not p.exists():
        raise SystemExit("No grid.json: run the preflight stage first")
    d = json.loads(p.read_text())
    return (d["x0"], d["y1"], d["g"], d["nrow"], d["ncol"])


# ---------------------------------------------------------------------------
# Synthetic tiles (UTM 11N, so the zone 11 to zone 10 transform is exercised)
# ---------------------------------------------------------------------------

SYNTHETIC_IN_MEMORY_MAX = 350_000      # tile 0 is larger than this, so both the in-memory and chunked paths run


def write_synthetic_tiles(las_dir: Path, log, n_side=2, size=500):
    import laspy
    from laspy.vlrs.known import WktCoordinateSystemVlr
    las_dir.mkdir(parents=True, exist_ok=True)
    wkt = rio.srs(26911).ExportToWkt()
    rng = np.random.default_rng(3)
    ox, oy = 240000.0, 4320000.0                      # UTM 11N just east of 120 W, near the Basin
    k = 0
    for i in range(n_side):
        for j in range(n_side):
            out = las_dir / f"synthetic_11N_{k}.laz"; n = 400_000 if k == 0 else 300_000; k += 1
            if out.exists():
                continue
            x = rng.uniform(ox + i * size, ox + (i + 1) * size, n); y = rng.uniform(oy + j * size, oy + (j + 1) * size, n)
            ground_z = 2400 + 0.08 * (x - ox) + 15 * np.sin((y - oy) / 200)
            stand_h = np.clip(10 + 12 * np.sin(x / 90) * np.cos(y / 70) + rng.normal(0, 2, n), 0, 40)
            is_ground = rng.random(n) < 0.35
            hag = np.where(is_ground, 0.0, stand_h * rng.beta(4, 1.5, n))
            hdr = laspy.LasHeader(point_format=6, version="1.4")
            hdr.offsets = [ox, oy, 2000]; hdr.scales = [0.01, 0.01, 0.01]
            hdr.global_encoding.wkt = True
            hdr.vlrs.append(WktCoordinateSystemVlr(wkt))
            las = laspy.LasData(hdr); las.x = x; las.y = y; las.z = ground_z + hag
            las.classification = np.where(is_ground, 2, 1).astype("uint8")
            nret = np.where(is_ground, np.where(rng.random(n) < 0.5, 2, 1), np.where(rng.random(n) < 0.75, 3, 1)).astype("uint8")
            las.number_of_returns = nret
            las.return_number = np.where(is_ground, nret, 1).astype("uint8")
            las.scan_angle = (rng.uniform(-15, 15, n) / 0.006).astype("int16")
            las.write(out)
    log.info(f"Synthetic tiles (EPSG 26911) in {las_dir}")


# ---------------------------------------------------------------------------
# Stages
# ---------------------------------------------------------------------------

def _free_gb(path) -> float:
    p = Path(path).absolute()
    while not p.exists() and p != p.parent:
        p = p.parent
    return shutil.disk_usage(p).free / 1e9 if p.exists() else float("nan")


def source_tiles(folders, pattern):
    """LAS/LAZ files in every source folder. When a tile name is in two folders, the first folder wins."""
    seen, tiles = set(), []
    for d in folders:
        found = sorted(p for p in Path(d).rglob(pattern) if p.stem.lower() not in seen)
        tiles += found; seen |= {p.stem.lower() for p in found}
    return tiles


def stage_check(cfg, st, log, args):
    """Everything that can be wrong with the machine, reported at once instead of one failure per run."""
    import importlib
    L = cfg["lidar"]; bad = []
    for m in ("numpy", "pandas", "scipy", "yaml", "requests", "osgeo", "laspy", "lazrs"):
        try:
            mod = importlib.import_module(m)
            log.info(f"ok    package {m} {getattr(mod, '__version__', '')}")
        except Exception as e:
            bad.append(f"package {m}: {e}")
    if not st["las_dir"].exists():
        if not st["synthetic"]:
            bad.append(f"cannot read {st['las_dir']} (share not reachable for this user)")
    else:
        log.info(f"ok    source {st['las_dir']}")
    for d in st["extra_las_dirs"]:
        if d.exists():
            log.info(f"ok    extra source {d}, {len(source_tiles([d], L['las_glob']))} tiles")
        else:
            bad.append(f"cannot read extra source {d}")
    targets = {"publish": st["publish"], "normalized LAZ": st["normalized"], "scratch": st["scratch"], "clone": ROOT}
    for name, p in targets.items():
        if not p:
            continue
        try:
            Path(p).mkdir(parents=True, exist_ok=True)
            t = Path(p) / f"_write_test_{os.getpid()}.tmp"
            t.write_text("x"); t.unlink()
            log.info(f"ok    {name} {p} is writable, {_free_gb(p):,.0f} GB free")
        except OSError as e:
            bad.append(f"{name} {p}: {e}")
    if not st["synthetic"] and str(L.get("aoi", "")).startswith("http"):
        try:
            n = len(rio.fetch_geoms(L["aoi"], rio.epsg_of(cfg["crs"]["working"])))
            log.info(f"ok    AOI service returned {n} feature(s)")
        except Exception as e:
            bad.append(f"AOI service: {e}")
    for b in bad:
        log.error(f"FAIL  {b}")
    if bad:
        raise SystemExit(f"{len(bad)} problem(s) above; fix them before preflight")


def stage_preflight(cfg, st, log, args):
    L = cfg["lidar"]; wepsg = rio.epsg_of(cfg["crs"]["working"]); g = cfg["crs"]["lidar_grid_m"]
    out = st["out"]; las_dir = st["las_dir"]
    if st["synthetic"]:
        write_synthetic_tiles(las_dir, log)
    if not las_dir.exists():
        raise SystemExit(f"Cannot see {las_dir}. Is the share reachable from this machine and this user?")
    for d in st["extra_las_dirs"]:
        if not d.exists():
            raise SystemExit(f"Cannot see {d} (lidar.extra_las_dirs)")

    t0 = time.time()
    inv = lidar.drive_inventory(las_dir)
    inv.to_csv(out / "drive_inventory.csv", index=False)
    log.info(f"Inventory of {las_dir}: {int(inv['files'].sum()):,} files, {inv['gb'].sum():,.1f} GB, {time.time() - t0:,.0f} s")
    for ext, r in inv.groupby("ext")[["files", "gb"]].sum().sort_values("gb", ascending=False).head(8).iterrows():
        log.info(f"    {ext or '(none)':8s} {int(r['files']):>7,} files {r['gb']:>9,.1f} GB")

    tiles = source_tiles([las_dir, *st["extra_las_dirs"]], L["las_glob"])
    log.info(f"{len(tiles):,} LAS/LAZ files; reading headers with {cfg['server']['header_threads']} threads")
    t0 = time.time()
    n_thr = int(cfg["server"]["header_threads"])
    chunks = [tiles[i::n_thr] for i in range(n_thr)]
    with ThreadPoolExecutor(n_thr) as ex:
        idx = pd.concat([d for d in ex.map(lidar.header_index, chunks) if len(d)], ignore_index=True)
    log.info(f"Headers read in {time.time() - t0:,.0f} s")
    if "error" in idx:
        bad = idx[idx["error"].notna()]
        if len(bad):
            log.warning(f"{len(bad)} tiles failed to open (listed in las_tile_index.csv); first: {bad['tile'].head(3).tolist()}")
        idx = idx[idx["error"].isna()].copy()

    # tile CRS: header, or forced by lidar.tile_crs
    forced = None if str(L.get("tile_crs", "auto")).lower() == "auto" else rio.epsg_of(L["tile_crs"])
    if forced:
        idx["epsg"] = forced
    counts = idx["epsg"].fillna(-1).astype(int).value_counts()
    log.info("Tile CRS: " + ", ".join(f"EPSG {k if k > 0 else 'none'}: {v:,}" for k, v in counts.items()))
    if (idx["epsg"].isna()).any():
        log.warning(f"{int(idx['epsg'].isna().sum())} tiles carry no CRS; they will be treated as EPSG {wepsg}. "
                    "Set lidar.tile_crs if that is wrong.")
    idx["epsg"] = idx["epsg"].fillna(wepsg).astype(int)

    # working-CRS footprint of every tile
    wb = []
    for r in idx.itertuples():
        tr = rio.Transformer(r.epsg, wepsg, (r.xmin, r.ymin, r.xmax, r.ymax))
        wb.append(tr.bounds_dst((r.xmin, r.ymin, r.xmax, r.ymax), pad=0))
    idx[["wxmin", "wymin", "wxmax", "wymax"]] = np.array(wb)

    # AOI
    if st["synthetic"] or not L.get("aoi"):
        idx["in_aoi"] = True
        log.info("No AOI filter (synthetic run or lidar.aoi empty)")
    else:
        aoi = rio.read_aoi(L["aoi"], wepsg, buffer_m=float(L.get("aoi_buffer_m", 0)))
        idx["in_aoi"] = [aoi.Intersects(rio.box(r.wxmin, r.wymin, r.wxmax, r.wymax)) for r in idx.itertuples()]
        log.info(f"AOI {L['aoi']} buffered {L.get('aoi_buffer_m', 0)} m: {int(idx['in_aoi'].sum()):,} of {len(idx):,} tiles intersect")
    sel = idx[idx["in_aoi"]].copy()
    if sel.empty:
        raise SystemExit("No tiles intersect the AOI; check lidar.aoi and the tile CRS")

    # classification sample
    n_s = min(int(L["classification_sample_tiles"]), len(sel))
    samp = sel.sample(n_s, random_state=1)
    cls = pd.DataFrame([lidar.sample_classification(Path(p), ground_class=L["ground_class"]) for p in samp["path"]])
    sel = sel.merge(cls, on="tile", how="left")
    log.info(f"Classification sample ({n_s} tiles): ground median {cls['pct_ground'].median():.1f}% "
             f"(min {cls['pct_ground'].min():.1f}), unclassified median {cls['pct_unclassified'].median():.1f}%, "
             f"first returns {cls['pct_first'].median():.1f}%")
    if cls["pct_ground"].min() < 1:
        log.warning("Some sampled tiles have no ground class. Do not run the tiles stage until that is understood.")

    # 30 m grid snapped to lidar.grid_origin, covering the selected tiles in the working CRS
    ox, oy = L["grid_origin"]
    x0 = ox + np.floor((sel["wxmin"].min() - ox) / g) * g
    y1 = oy + np.ceil((sel["wymax"].max() - oy) / g) * g
    ncol = int(np.ceil((sel["wxmax"].max() - x0) / g)); nrow = int(np.ceil((y1 - sel["wymin"].min()) / g))
    grid = (float(x0), float(y1), float(g), nrow, ncol)
    if (out / "grid.json").exists() and load_grid(st) != grid and any(Path(st["partials"]).glob("*.npz")):
        raise SystemExit(f"The 30 m grid changed (was {load_grid(st)}, now {grid}) but tiles are already processed on the old one. "
                         f"Restore the old AOI and grid_origin, or delete {st['partials']} to start over.")
    save_grid(st, grid)

    idx.to_csv(out / "las_tile_index.csv", index=False)
    sel.to_csv(out / "selected_tiles.csv", index=False)
    _write_tile_gpkg(sel, out / "selected_tiles.gpkg", wepsg)

    gb, pts = sel["gb"].sum(), sel["points"].sum()
    hist_gb = nrow * ncol * lidar.N_BINS * 4 / 1e9
    hours = gb * 1e3 / 60 / 3600
    lines = [
        f"Preflight {datetime.now():%Y-%m-%d %H:%M}  ({'synthetic' if st['synthetic'] else las_dir})",
        f"Selected tiles: {len(sel):,} of {len(idx):,}; {gb:,.1f} GB; {pts / 1e9:,.2f} billion points",
        f"Density: median {sel['pts_per_m2'].median():.1f} pts/m2 (p10 {sel['pts_per_m2'].quantile(.1):.1f}, p90 {sel['pts_per_m2'].quantile(.9):.1f})",
        f"Largest tile: {sel['points'].max() / 1e6:,.0f} M points (in-memory limit {L['in_memory_max_points'] / 1e6:,.0f} M)",
        f"Elevation range in headers: {sel['zmin'].min():,.0f} to {sel['zmax'].max():,.0f} (Basin terrain is about 1,900 to 3,320 m; values near 6,200 to 10,900 mean feet)",
        "Tile CRS (selected): " + ", ".join(f"EPSG {k}: {v:,}" for k, v in sel["epsg"].value_counts().items()) + f"; working CRS EPSG {wepsg}",
        f"Ground share (sample of {n_s}): median {cls['pct_ground'].median():.1f}%, min {cls['pct_ground'].min():.1f}%",
        f"30 m grid: {ncol} x {nrow} from origin {L['grid_origin']}; merge needs about {hist_gb:.1f} GB RAM",
        f"Read time at 60 MB/s: about {hours:.1f} h per pass",
        "Before `tiles`: confirm lidar.grid_origin (Shengli's raster origin). Changing it later means rerunning every tile.",
    ]
    (out / "preflight_summary.txt").write_text("\n".join(lines) + "\n")
    for s in lines:
        log.info(s)


def _write_tile_gpkg(df, path, epsg):
    from osgeo import ogr
    if path.exists():
        path.unlink()
    ds = ogr.GetDriverByName("GPKG").CreateDataSource(str(path))
    lyr = ds.CreateLayer("tiles", rio.srs(epsg), ogr.wkbPolygon)
    cols = [("tile", ogr.OFTString), ("points", ogr.OFTInteger64), ("gb", ogr.OFTReal), ("pts_per_m2", ogr.OFTReal),
            ("epsg", ogr.OFTInteger), ("pct_ground", ogr.OFTReal)]
    for c, t in cols:
        lyr.CreateField(ogr.FieldDefn(c, t))
    for r in df.itertuples():
        f = ogr.Feature(lyr.GetLayerDefn())
        for c, _ in cols:
            v = getattr(r, c, None)
            if v is not None and not (isinstance(v, float) and np.isnan(v)):
                f.SetField(c, v.item() if hasattr(v, "item") else v)
        f.SetGeometry(rio.box(r.wxmin, r.wymin, r.wxmax, r.wymax))
        lyr.CreateFeature(f)
    ds = None


def stage_tiles(cfg, st, log, args):
    from multiprocessing import get_context
    L = cfg["lidar"]; grid = load_grid(st)
    sel = pd.read_csv(st["out"] / "selected_tiles.csv")
    if args.tiles:
        want = {Path(t).stem for t in args.tiles.split(",")}
        sel = sel[sel["tile"].map(lambda t: Path(t).stem in want)]
    if args.limit:
        sel = sel.sample(min(args.limit, len(sel)), random_state=1)     # same tiles every time, spread over the Basin
    norm = st["normalized"]
    if norm:
        Path(norm).mkdir(parents=True, exist_ok=True)
    if st["scratch"]:
        Path(st["scratch"]).mkdir(parents=True, exist_ok=True)
    from src import roofs
    epsg = rio.epsg_of(cfg["crs"]["working"]); V = cfg["vegetation"]; mapped = _map_layer(st, "buildings", [V["buildings"]] if L.get("roofs") and V["buildings"] else [], epsg, log)

    def buildings(r):
        """The building polygons when one is mapped in the tile, else None: no roofs to look for."""
        b = (r.xmin, r.ymin, r.xmax, r.ymax); return mapped if mapped and roofs.any_in(mapped, rio.Transformer(int(r.epsg), epsg, b).bounds_dst(b)) else None
    jobs = [{"path": r.path, "grid": grid, "cfg_lidar": L, "wcrs": cfg["crs"]["working"], "src_epsg": int(r.epsg), "buildings": buildings(r),
             "chm_dir": str(st["chm_tiles_dir"]), "dtm_dir": str(st["dtm_tiles_dir"]), "dsm_dir": str(st["dsm_tiles_dir"]),
             "partial_dir": str(st["partials"]), "scratch": st["scratch"], "in_memory_max_points": SYNTHETIC_IN_MEMORY_MAX if st["synthetic"] else L["in_memory_max_points"],
             "normalized_dir": str(norm) if norm else None} for r in sel.itertuples()]
    workers = args.workers or (2 if st["synthetic"] else int(L["workers"]))
    done_before = sum(lidar.partial_current(Path(st["partials"]) / (Path(j["path"]).stem + ".npz"), bool(j["buildings"])) for j in jobs)
    total_gb = sel["gb"].sum()
    log.info(f"{len(jobs):,} tiles queued ({total_gb:,.1f} GB), {done_before:,} already done, {workers} workers, "
             f"normalized LAZ {'to ' + str(norm) if norm else 'off'}")

    if norm:
        todo = [r.gb for r in sel.itertuples() if not (Path(norm) / (Path(r.path).stem + "_hag.laz")).exists()]
        need = 1.3 * sum(todo); free = _free_gb(norm)
        log.info(f"Normalized LAZ needs up to {need:,.0f} GB; {free:,.0f} GB free")
        if need > free:
            raise SystemExit("Not enough room for the normalized LAZ. Set lidar.normalized_dir to null to skip it, or to another drive.")

    results, t0, gb_done = [], time.time(), 0.0
    with get_context("spawn").Pool(workers) as pool:
        for i, r in enumerate(pool.imap_unordered(lidar.process_tile, jobs), 1):
            results.append(r)
            if r["status"] == "ok":
                gb_done += r.get("gb", 0)
                log.info(f"[{i}/{len(jobs)}] {r['tile']}: {r['points'] / 1e6:,.1f} M pts, {r['stray']:,} stray, {r['roof']:,} roof, EPSG {r['tile_epsg']} "
                         f"(fit {r['transform_fit_mm']} mm), copy {r['copy_seconds']} s, total {r['seconds']} s")
            elif "skipped" not in r["status"]:
                log.warning(f"[{i}/{len(jobs)}] {r['tile']}: {r['status']}")
            if gb_done and (i in (3, 10, 25, 50) or i % 100 == 0):
                rate = gb_done / max(time.time() - t0, 1)
                log.info(f"Throughput {rate * 3600:,.1f} GB/h; about {(total_gb - gb_done) / rate / 3600:,.1f} h left")
    res = pd.DataFrame(results)
    res.to_csv(st["out"] / f"tile_log_{datetime.now():%Y%m%d_%H%M}.csv", index=False)
    ok = (res["status"] == "ok").sum(); sk = res["status"].str.contains("skipped").sum()
    log.info(f"Tiles done: {ok} ok, {sk} skipped, {len(res) - ok - sk} other, {(time.time() - t0) / 3600:,.2f} h")
    if ok:
        q = res["stray"].dropna(); log.info(f"Stray returns left out: {q.sum():,.0f}. Tiles with more than 1,000: {(q > 1000).sum():,}; the most in one tile: {q.max():,.0f}")
        q = res["roof"].dropna(); log.info(f"Roof returns left out of the canopy: {q.sum():,.0f}, in {(q > 0).sum():,} tiles")
    err = res[res["status"].str.startswith("error")]
    if len(err):
        log.warning(f"{len(err)} tiles errored; rerun the same command to retry them: {err['tile'].head(10).tolist()}")
        if len(err) == len(res):
            raise SystemExit("Every tile errored; see the messages above")


def stage_merge(cfg, st, log, args):
    L = cfg["lidar"]; grid = load_grid(st); wepsg = rio.epsg_of(cfg["crs"]["working"])
    parts = sorted(Path(st["partials"]).glob("*.npz"))
    if not parts:
        raise SystemExit("No partials: run the tiles stage first")
    log.info(f"Merging {len(parts):,} partials onto {grid[4]} x {grid[3]} cells")
    m = lidar.merge_partials(parts, grid, percentile=L["height_percentile"])
    d = st["out"] / "metrics_30m"
    for key, fname in METRIC_NAMES.items():
        arr = np.where(np.isfinite(m[key]), m[key], L["nodata"])
        rio.write_tif(d / fname, arr, grid[0], grid[1], grid[2], wepsg, L["nodata"])
        v = m[key][np.isfinite(m[key])]
        if v.size:
            log.info(f"{fname}: n={v.size:,} median {np.median(v):.2f} p90 {np.percentile(v, 90):.2f} max {v.max():.2f}")


def stage_terrain(cfg, st, log, args):
    from src import terrain
    T = cfg["terrain"]; L = cfg["lidar"]; wepsg = rio.epsg_of(cfg["crs"]["working"]); grid = load_grid(st)
    res = float(T["res_m"]); nod = L["nodata"]
    tiles = sorted(Path(st["dtm_tiles_dir"]).glob("*.tif"))
    if not tiles:
        raise SystemExit("No DTM tiles: run the tiles stage first")
    d = st["out"] / f"terrain_{int(res)}m"
    vrt = rio.build_vrt(st["out"] / "dtm_2022_1m_local.vrt", tiles)
    x0, y1, g, nrow, ncol = grid                     # same extent and origin as the 30 m grid, so the two stack
    bounds = (x0, y1 - nrow * g, x0 + ncol * g, y1)
    dem_path = rio.warp(vrt, d / f"lidar2022_elev_{int(res)}m_mean.tif", wepsg, res, bounds, "average", nod)
    dem, (tx0, ty1, _), _, _ = rio.read_tif(dem_path)
    dem[dem == nod] = np.nan
    log.info(f"DTM averaged to {res:g} m: {dem.shape[1]} x {dem.shape[0]}, {np.isfinite(dem).mean():.1%} of cells with data")

    water = None
    if T.get("water") and not st["synthetic"]:
        geoms = []
        for w in T["water"]:
            gg = rio.fetch_geoms(w["source"], wepsg, w.get("where", "1=1"))
            log.info(f"water: {len(gg):,} features from {w['source']}")
            geoms += gg
        water = rio.rasterize(geoms, dem.shape, tx0, ty1, res, wepsg)
    prods = terrain.terrain_products(dem, res, tx0, ty1, wepsg, water=water, tpi_radii_m=T.get("tpi_radii_m", (150, 500)))
    for k, a in prods.items():
        if k == "elev_m":
            continue                                  # already written as the averaged DTM
        rio.write_tif(d / f"lidar2022_{k}_{int(res)}m.tif", np.where(np.isfinite(a), a, nod), tx0, ty1, res, wepsg, nod)
        v = a[np.isfinite(a)]
        log.info(f"{k}: median {np.median(v):.3f}, range {v.min():.3f} to {v.max():.3f}")


def stage_fuels(cfg, st, log, args):
    """Canopy fuels on the 30 m grid, the same layers plus topography on LANDFIRE's grid, and a comparison to LANDFIRE."""
    from src import fuels, terrain
    F = cfg["fuels"]; L = cfg["lidar"]; wepsg = rio.epsg_of(cfg["crs"]["working"]); grid = load_grid(st); nod = L["nodata"]
    x0, y1, g, nrow, ncol = grid
    parts = sorted(Path(st["partials"]).glob("*.npz")); m30 = st["out"] / "metrics_30m"
    dem_path = st["out"] / f"terrain_{int(cfg['terrain']['res_m'])}m" / f"lidar2022_elev_{int(cfg['terrain']['res_m'])}m_mean.tif"
    need = [m30 / METRIC_NAMES["cover"], m30 / METRIC_NAMES["p95"], dem_path]
    if not parts or not all(p.exists() for p in need):
        raise SystemExit("Run the tiles, merge, and terrain stages first")

    def load(p):
        a = rio.read_tif(p)[0]
        if a.shape != (nrow, ncol):
            raise SystemExit(f"{p.name} is on an older grid; rerun merge")
        return np.where(a == nod, np.nan, a)
    cover, height = load(need[0]), load(need[1])
    lay = {k: np.full((nrow, ncol), np.nan) for k in ("cbd", "cbh", "cfl")}
    n_all = np.zeros((nrow, ncol)); trial = {t: np.full((nrow, ncol), np.nan) for t in F["cbh_trial_thresholds"]}
    for r0, counts, cos in fuels.profile_strips(parts, grid):
        s = slice(r0, r0 + counts.shape[0])
        cbd = fuels.bulk_density_profile(counts, cos, lma=F["leaf_mass_per_area_kg_m2"], wood_density=F["wood_density_kg_m3"],
                                         omega=F["clumping_omega"], G=F["leaf_projection_g"])
        for k, v in fuels.canopy_fuels(cbd, height[s], F["cbh_threshold_kg_m3"], F["cbh_min_height_m"], F["smooth_window_m"]).items():
            lay[k][s] = v
        for t in trial:
            trial[t][s] = fuels.canopy_fuels(cbd, height[s], t, F["cbh_min_height_m"], F["smooth_window_m"])["cbh"]
        n_all[s] = counts.sum(axis=2)
    lay.update(cc=cover, ch=height)
    seen = np.isfinite(cover) & (n_all >= F["min_returns_per_cell"])
    forest = seen & (cover >= F["forest_min_cover_pct"])
    for k in lay:
        lay[k] = np.where(forest, lay[k], np.where(seen, 0.0, np.nan))
    d = st["out"] / "fuels_30m"; units = {"cc": "percent", "ch": "m", "cbh": "m", "cbd": "kg/m3", "cfl": "kg/m2"}
    for k, a in lay.items():
        rio.write_tif(d / f"lidar2022_{k}_30m.tif", np.where(np.isfinite(a), a, nod), x0, y1, g, wepsg, nod)
        if forest.any():
            q = np.percentile(a[forest], [10, 50, 90])
            log.info(f"{k} ({units[k]}), forest cells: p10 {q[0]:.3f}, median {q[1]:.3f}, p90 {q[2]:.3f}")
    if forest.any():
        log.info(f"Forest cells {forest.sum():,} of {seen.sum():,}; canopy base at the {F['cbh_min_height_m']} m search floor in "
                 f"{100 * (lay['cbh'][forest] <= F['cbh_min_height_m']).mean():.0f}%")
        rows = [{"threshold_kg_m3": t, "pct_at_floor": 100 * (c[forest] <= F["cbh_min_height_m"]).mean(), **dict(zip(("p10_m", "median_m", "p90_m"), np.percentile(c[forest], [10, 50, 90]))),
                 "pct_no_layer_reaches_it": 100 * (c[forest] >= height[forest]).mean()} for t, c in trial.items()]
        pd.DataFrame(rows).round(2).to_csv(d / "cbh_threshold_trial.csv", index=False)
        log.info("Canopy base height by threshold:\n" + pd.DataFrame(rows).round(2).to_string(index=False))

    # LANDFIRE's grid (EPSG 5070, 30 m) and integer units; nearest neighbour keeps the four layers of a cell together
    tr = rio.Transformer(wepsg, fuels.LANDFIRE_EPSG, (x0, y1 - nrow * g, x0 + ncol * g, y1))
    b = fuels.landfire_bounds(tr.bounds_dst((x0, y1 - nrow * g, x0 + ncol * g, y1)))
    e = st["out"] / "fuels_landfire_grid"; enc = {}
    for k in ("cc", "ch", "cbh", "cbd"):
        tmp = rio.warp(d / f"lidar2022_{k}_30m.tif", e / f"_{k}.tif", fuels.LANDFIRE_EPSG, 30, b, "near", nod)
        a = rio.read_tif(tmp)[0]; tmp.unlink()
        enc[k] = fuels.encode_landfire(k, np.where(a == nod, np.nan, a))
        rio.write_tif(e / f"lidar2022_{k}_landfire_units.tif", enc[k], b[0], b[3], 30, fuels.LANDFIRE_EPSG, -9999, integer=True)
        log.info(f"{k}: {100 * (enc[k] >= fuels.CAP[k]).sum() / max((enc[k] > 0).sum(), 1):.1f}% of forest cells at the LANDFIRE cap")
    tmp = rio.warp(dem_path, e / "_elev.tif", fuels.LANDFIRE_EPSG, 30, b, "average", nod)
    dem = rio.read_tif(tmp)[0]; tmp.unlink(); dem[dem == nod] = np.nan
    slope, aspect, flat = terrain.horn_slope_aspect(dem, 30.0)
    aspect = terrain.true_aspect(aspect, dem.shape, b[0], b[3], 30.0, fuels.LANDFIRE_EPSG)      # this grid is tilted about 15 degrees here
    for k, a in {"elev_m": dem, "slope_deg": slope, "aspect_deg": np.where(flat, -1, np.round(aspect) % 360)}.items():
        a = np.where(np.isfinite(a) & np.isfinite(dem), np.round(a), -9999)
        rio.write_tif(e / f"lidar2022_{k}.tif", a, b[0], b[3], 30, fuels.LANDFIRE_EPSG, -9999, integer=True)

    if st["synthetic"] or not F.get("landfire"):
        log.info("LANDFIRE comparison skipped (synthetic run or fuels.landfire empty)")
        return
    rows = []
    for ver, urls in F["landfire"].items():
        for k, url in urls.items():
            try:
                lf = fuels.fetch_landfire(url, b)
            except Exception as err:                  # the layers above are already saved; rerun this stage for the comparison
                log.warning(f"LANDFIRE {ver} {k} not compared: {err}")
                continue
            lid = np.where(enc[k] == -9999, np.nan, enc[k])
            rows.append({"landfire": ver, **fuels.compare(k, lid, lf, F["big_difference"][k])})
            both = (lid > 0) & (lf > 0)
            rio.write_tif(e / f"diff_lidar_minus_{ver}_{k}.tif", np.where(both, (lid - lf) / fuels.SCALE[k], nod), b[0], b[3], 30, fuels.LANDFIRE_EPSG, nod)
            r = rows[-1]
            if "bias" in r:
                log.info(f"{ver} {k}: LiDAR mean {r['lidar_mean']:.2f}, LANDFIRE mean {r['landfire_mean']:.2f}, bias {r['bias']:+.2f}; "
                         f"{r['pct_big_difference']:.0f}% of shared forest cells differ by {r['big_difference']} or more")
    if rows:
        pd.DataFrame(rows).round(3).to_csv(e / "landfire_comparison.csv", index=False)


def _sig_grid(cfg, base):
    """The grid SIG wants: LANDFIRE's, or the grid of a raster named in heights.sig_grid, covering the Basin grid."""
    from osgeo import gdal, osr
    from src import fuels
    want = str(cfg["heights"].get("sig_grid") or "landfire")
    b0 = (base["x0"], base["y1"] - base["nrow"] * base["g"], base["x0"] + base["ncol"] * base["g"], base["y1"])
    if want.lower() == "landfire":
        epsg = fuels.LANDFIRE_EPSG
        b = fuels.landfire_bounds(rio.Transformer(base["epsg"], epsg, b0).bounds_dst(b0)); g = 30.0
    else:                                              # exactly the raster's own cells and extent
        ds = gdal.Open(want); gt = ds.GetGeoTransform(); epsg = rio._srs_epsg(osr.SpatialReference(wkt=ds.GetProjection()))
        if not epsg or gt[2] or gt[4] or abs(gt[1] + gt[5]) > 1e-6:
            raise SystemExit(f"{want}: need square, unrotated cells and a CRS with an EPSG code (found EPSG {epsg}, {gt})")
        g = gt[1]; b = (gt[0], gt[3] + gt[5] * ds.RasterYSize, gt[0] + g * ds.RasterXSize, gt[3])
    return {"name": "sig", "epsg": epsg, "x0": float(b[0]), "y1": float(b[3]), "g": float(g),
            "nrow": int(round((b[3] - b[1]) / g)), "ncol": int(round((b[2] - b[0]) / g))}


def _hag_tiles(st, args):
    """Selected tiles that have ground, each with its height-normalized LAZ."""
    if not st["normalized"]:
        raise SystemExit("lidar.normalized_dir is null, so there is no height-normalized LAZ to read")
    sel = pd.read_csv(st["out"] / "selected_tiles.csv"); sel["stem"] = [Path(t).stem for t in sel["tile"]]
    if args.tiles:
        sel = sel[sel["stem"].isin({Path(t).stem for t in args.tiles.split(",")})]
    sel = sel[[not (Path(st["partials"]) / f"{s}.noground").exists() for s in sel["stem"]]].copy()
    sel["hag"] = [str(Path(st["normalized"]) / f"{s}_hag.laz") for s in sel["stem"]]
    missing = [r.stem for r in sel.itertuples() if not Path(r.hag).exists()]
    if missing:
        raise SystemExit(f"{len(missing)} tiles have no height-normalized LAZ; run the tiles stage first. First few: {missing[:5]}")
    return sel.iloc[:: max(len(sel) // args.limit, 1)][:args.limit] if args.limit else sel


def stage_heights(cfg, st, log, args):
    """Height statistics and 30 m terrain on our grid and on SIG's, from the height-normalized LAZ."""
    from multiprocessing import get_context
    from src import heights, terrain
    H = cfg["heights"]; L = cfg["lidar"]; nod = L["nodata"]; x0, y1, g, nrow, ncol = load_grid(st)
    dem_path = st["out"] / f"terrain_{int(cfg['terrain']['res_m'])}m" / f"lidar2022_elev_{int(cfg['terrain']['res_m'])}m_mean.tif"
    if not dem_path.exists():
        raise SystemExit("Run the terrain stage first")
    ours = {"name": "basin", "epsg": rio.epsg_of(cfg["crs"]["working"]), "x0": x0, "y1": y1, "g": g, "nrow": nrow, "ncol": ncol}
    grids = [ours, _sig_grid(cfg, ours)]
    log.info(f"SIG grid: EPSG {grids[1]['epsg']}, {grids[1]['g']:g} m, {grids[1]['ncol']} x {grids[1]['nrow']}, upper left {grids[1]['x0']:.0f}, {grids[1]['y1']:.0f}")
    parts = Path(st["partials"]).parent / "height_partials"; parts.mkdir(parents=True, exist_ok=True)
    jobs = [{"tile": r.stem, "path": r.hag, "bounds": (r.xmin, r.ymin, r.xmax, r.ymax), "src_epsg": int(r.epsg), "grids": grids,
             "out": str(parts / f"{r.stem}.npz"), "ground_class": L["ground_class"], "max_hag": L["max_hag_m"], "band": tuple(L["mid_canopy_band_m"])}
            for r in _hag_tiles(st, args).itertuples()]
    workers = args.workers or (2 if st["synthetic"] else min(int(H["workers"]), max(os.cpu_count() - 1, 1))); t0 = time.time(); bad = []; new = 0
    log.info(f"{len(jobs):,} tiles, {workers} workers")
    with get_context("spawn").Pool(workers) as pool:
        for i, r in enumerate(pool.imap_unordered(heights.tile_heights, jobs), 1):
            if r["status"].startswith("error"):
                bad.append(r["tile"]); log.warning(f"[{i}/{len(jobs)}] {r['tile']}: {r['status']}")
            elif r["status"] == "ok":
                new += 1
                if new in (3, 10, 25) or new % 100 == 0:
                    log.info(f"[{i}/{len(jobs)}] {r['tile']}: {r['seconds']} s; about {(time.time() - t0) / new * (len(jobs) - i) / 60:,.0f} min left")
    if bad:
        raise SystemExit(f"{len(bad)} tiles errored; rerun the same command to retry them")
    if args.limit or args.tiles:
        log.info(f"{new} tiles read in {(time.time() - t0) / 60:.1f} min; rasters are written on the full run"); return
    files = [Path(j["out"]) for j in jobs]
    for grd, folder in ((ours, "height_stats_30m"), (grids[1], "sig_package")):
        d = st["out"] / folder; gx, gy, res, epsg = grd["x0"], grd["y1"], grd["g"], grd["epsg"]
        lay = heights.summarize_grid(files, grd, H["min_returns"], H["min_returns_gt2m"])
        tmp = rio.warp(dem_path, d / "_elev.tif", epsg, res, (gx, gy - grd["nrow"] * res, gx + grd["ncol"] * res, gy), "average", nod)
        dem = rio.read_tif(tmp)[0]; tmp.unlink(); dem[dem == nod] = np.nan
        lay.update(terrain.coarse_terrain(dem, res, gx, gy, epsg))
        for k, a in lay.items():
            rio.write_tif(d / f"lidar2022_{k}.tif", np.where(np.isfinite(a), a, nod), gx, gy, res, epsg, nod)
            v = a[np.isfinite(a)]
            if v.size and grd is ours:
                q = np.percentile(v, [10, 50, 90]); log.info(f"{k}: n={v.size:,} p10 {q[0]:.2f}, median {q[1]:.2f}, p90 {q[2]:.2f}")
        log.info(f"{folder}: {len(lay)} layers written")


def stage_basin1m(cfg, st, log, args):
    """Basin-wide 1 m rasters: bare earth, surface, and canopy height from the tiles, then slope (degrees and percent) and hillshade from bare earth.
    A raster newer than what it is made from is kept."""
    d = st["out"] / "basin_1m"; sets = {name: sorted(Path(st[key]).glob("*.tif")) for name, key, _ in TILE_SETS}
    counts = {k: len(v) for k, v in sets.items()}
    if not all(counts.values()) or len(set(counts.values())) > 1:
        raise SystemExit(f"Tile counts should match and not be zero: {counts}. Rerun tiles first.")
    need = 4 * sum(f.stat().st_size for v in sets.values() for f in v) / 1e9; free = _free_gb(st["out"])
    log.info(f"{counts}; needs up to {need:,.0f} GB, {free:,.0f} GB free")
    if need > free:
        raise SystemExit("Not enough room on the local disk for the Basin-wide rasters")
    dtm = d / "lidar2022_dtm_1m.tif"
    for name in [*sets, "slope", "slope_pct", "hillshade"]:            # dtm is written before the three made from it
        t0 = time.time(); f = d / f"lidar2022_{name}_1m.tif"; src = sets.get(name, [dtm])
        if f.exists() and f.stat().st_mtime >= max(s.stat().st_mtime for s in src):
            log.info(f"{f.name}: already built"); continue
        w, h, lo, hi, mean = rio.mosaic_cog(src, f, cfg["lidar"]["nodata"]) if name in sets else rio.dem_cog(dtm, f, name)
        unit = {"slope": " degrees", "slope_pct": " percent", "hillshade": ""}.get(name, " m")
        log.info(f"{f.name}: {w:,} x {h:,} cells, {f.stat().st_size / 1e9:.1f} GB, mean {mean:.1f}{unit}, smoothed range {lo:.1f} to {hi:.1f}{unit}, {(time.time() - t0) / 60:.1f} min")


def stage_structure1m(cfg, st, log, args):
    """Canopy cover above 2 m and 5 m, and understory share, for every 1 m cell. Made per tile from the height-normalized LAZ, then joined."""
    from src import structure
    L = cfg["lidar"]; nod = L["nodata"]; epsg = rio.epsg_of(cfg["crs"]["working"]); d = Path(st["partials"]).parent / "structure_1m"; out = st["out"] / "basin_1m"
    workers = args.workers or (2 if st["synthetic"] else min(int(cfg["structure_1m"]["workers"]), max(os.cpu_count() - 1, 1)))
    jobs = [{"id": r.stem, "laz": r.hag, "native": (r.xmin, r.ymin, r.xmax, r.ymax), "epsg_src": int(r.epsg), "epsg": epsg, "chm": str(Path(st["chm_tiles_dir"]) / f"{r.stem}_chm1m.tif"),
             "max_hag": L["max_hag_m"], "band": tuple(L["mid_canopy_band_m"]), "min_returns": cfg["structure_1m"]["min_returns"], "nodata": nod,
             "out": {k: str(d / k / f"{r.stem}.tif") for k in structure.SHARES}} for r in _hag_tiles(st, args).itertuples()]
    _pool(structure.tile_structure, jobs, workers, log, "structure tiles")
    if args.limit or args.tiles:
        log.info(f"Trial on part of the Basin; the tiles are in {d}. The Basin-wide rasters are written on the full run"); return
    grid = load_grid(st); x0, y1, g, nrow, ncol = grid; bounds = (x0, y1 - nrow * g, x0 + ncol * g, y1)
    for k in structure.SHARES:
        t0 = time.time(); src = [j["out"][k] for j in jobs]; f = out / f"lidar2022_{k}_1m.tif"
        if f.exists() and f.stat().st_mtime >= max(os.path.getmtime(p) for p in src):
            log.info(f"{f.name}: already built"); continue
        w, h, _, _, mean = rio.mosaic_cog(src, f, nod)
        log.info(f"{f.name}: {w:,} x {h:,} cells, {f.stat().st_size / 1e9:.1f} GB, mean {mean:.1f} percent, {(time.time() - t0) / 60:.1f} min")
    big = st["out"] / "metrics_30m" / METRIC_NAMES["cover"]
    if big.exists():
        tmp = rio.warp(out / "lidar2022_cover_1m.tif", d / "cover_mean_30m.tif", epsg, g, bounds, "average", nod); a, b = rio.read_tif(tmp)[0], rio.read_tif(big)[0]
        ok = (a != nod) & (b != nod); v = (b - a)[ok]; q = np.percentile(v, [10, 50, 90])
        log.info(f"30 m cover minus the average of its 1 m cells, {ok.sum():,} cells: mean {v.mean():+.1f} points, p10 {q[0]:+.1f}, median {q[1]:+.1f}, p90 {q[2]:+.1f}")

def stage_treetest(cfg, st, log, args):
    """Treetop and crown methods side by side on a few tiles, for picking one before a Basin-wide run."""
    from multiprocessing import get_context
    from src import trees
    grid = load_grid(st); L = cfg["lidar"]; nod = L["nodata"]; d = st["out"] / "tree_test"; m30 = st["out"] / "metrics_30m"
    chm = st["out"] / "basin_1m" / "lidar2022_chm_1m.tif"
    if not chm.exists() or not (m30 / METRIC_NAMES["cover"]).exists():
        raise SystemExit("Run merge and basin1m first")
    if not st["normalized"]:
        raise SystemExit("lidar.normalized_dir is null, so there is no height-normalized LAZ to read")
    sel = pd.read_csv(st["out"] / "selected_tiles.csv")
    sel = sel[[(Path(st["normalized"]) / f"{Path(t).stem}_hag.laz").exists() for t in sel["tile"]]]
    cover, p95 = (np.where((a := rio.read_tif(m30 / METRIC_NAMES[k])[0]) == nod, np.nan, a) for k in ("cover", "p95"))
    if args.tiles:
        want = {Path(t).stem for t in args.tiles.split(",")}; chosen = sel[[Path(t).stem in want for t in sel["tile"]]]
    else:
        picked = trees.pick_tiles(sel, cover, p95, grid, args.limit or 6); chosen = sel.loc[[k for k, *_ in picked]]
        for k, c, h in picked:
            log.info(f"{sel.at[k, 'tile']}: cover {c:.0f} percent, p95 height {h:.0f} m, centre {(sel.at[k, 'wxmin'] + sel.at[k, 'wxmax']) / 2:.0f}, {(sel.at[k, 'wymin'] + sel.at[k, 'wymax']) / 2:.0f}")
    if chosen.empty:
        raise SystemExit("No tiles to test")
    d.mkdir(parents=True, exist_ok=True)
    jobs = [{"tile": Path(t.tile).stem, "laz": str(Path(st["normalized"]) / f"{Path(t.tile).stem}_hag.laz"), "native": (t.xmin, t.ymin, t.xmax, t.ymax),
             "epsg_src": int(t.epsg), "epsg": rio.epsg_of(cfg["crs"]["working"]), "chm_1m": str(chm), "out": str(d), "methods": cfg["tree_test"]["methods"],
             "max_hag": L["max_hag_m"]} for t in chosen.itertuples()]
    rows, bad = [], []
    with get_context("spawn").Pool(min(args.workers or (2 if st["synthetic"] else int(L["workers"])), len(jobs))) as pool:
        for r in pool.imap_unordered(trees.test_tile, jobs):
            log.info(f"{r['tile']}: {r['status']}, {r['seconds']} s"); rows += r["rows"]
            if r["status"] != "ok":
                bad.append(r["tile"])
    if rows:
        t = pd.DataFrame(rows).sort_values(["tile", "method"]); t.round(2).to_csv(d / "tree_test_summary.csv", index=False)
        log.info("Mean over tiles, tops of 5 m and up:\n" + t.drop(columns="tile").groupby("method").mean().round(1).T.to_string())
        log.info("Tops of 5 m and up per acre, by tile:\n" + t.pivot(index="tile", columns="method", values="tops_per_ac_5m").round(0).to_string())
        log.info(f"Points, crowns, and canopy models are in {d}")
    if bad:
        raise SystemExit(f"{len(bad)} tiles errored: {bad}")


def _pool(work, jobs, workers, log, what):
    """Run jobs in worker processes with a time estimate. Finished ones are kept, so the same command picks up where it stopped."""
    from multiprocessing import get_context
    t0 = time.time(); done, bad, new = [], [], 0; log.info(f"{what}: {len(jobs):,} to do or check, {workers} workers")
    with get_context("spawn").Pool(workers) as pool:
        for i, r in enumerate(pool.imap_unordered(work, jobs), 1):
            done.append(r)
            if r["status"].startswith("error"):
                bad.append(r["id"]); log.warning(f"[{i}/{len(jobs)}] {r['id']}: {r['status']}")
            elif r["status"] == "ok":
                new += 1
                if new in (3, 10, 25) or new % 100 == 0:
                    log.info(f"[{i}/{len(jobs)}] {r['id']}: {r['seconds']} s; about {(time.time() - t0) / new * (len(jobs) - i) / 60:,.0f} min left")
    if bad:
        raise SystemExit(f"{len(bad)} {what} errored; rerun the same command to retry them. First few: {bad[:5]}")
    log.info(f"{what}: {new:,} made, {len(done) - new:,} already done, {(time.time() - t0) / 60:.1f} min")
    return done


def _map_layer(st, name, sources, epsg, log):
    """Polygons from map services, saved once in the work folder. None on a synthetic run. Delete the file to fetch them again."""
    from src import vegetation as veg
    if st["synthetic"] or not sources:
        return None
    p = Path(st["partials"]).parent / "vegetation" / f"{name}.gpkg"
    if not p.exists():
        geoms = []
        for s in sources:
            g = rio.fetch_geoms(s["source"], epsg, s.get("where", "1=1")); log.info(f"{name}: {len(g):,} features from {s['source']}"); geoms += g
        if not geoms:
            raise SystemExit(f"No features came back for {name}")
        veg.save_polygons(p, geoms, epsg)
    return str(p)


def stage_trees(cfg, st, log, args):
    """Treetops and crowns: a canopy model per tile at the method's cell size, then detection in blocks that share a margin."""
    from src import vegetation as veg
    V = cfg["vegetation"]; m = cfg["tree_test"]["methods"][V["method"]]; res = float(m["res_m"]); epsg = rio.epsg_of(cfg["crs"]["working"]); x0, y1, *_ = load_grid(st)
    dtm = st["out"] / "basin_1m" / "lidar2022_dtm_1m.tif"; d = Path(st["partials"]).parent / "vegetation"; workers = args.workers or (2 if st["synthetic"] else min(int(V["workers"]), max(os.cpu_count() - 1, 1)))
    if not dtm.exists():
        raise SystemExit("Run basin1m first")
    boundary = _map_layer(st, "boundary", [{"source": V["boundary"]}] if V["boundary"] else [], epsg, log)
    buildings = _map_layer(st, "buildings", [V["buildings"]] if V["buildings"] else [], epsg, log)
    chms = [{"id": r.stem, "laz": r.hag, "native": (r.xmin, r.ymin, r.xmax, r.ymax), "epsg_src": int(r.epsg), "epsg": epsg, "res": res, "max_hag": cfg["lidar"]["max_hag_m"],
             "out": str(d / f"chm_{res:g}m" / f"{r.stem}.tif")} for r in _hag_tiles(st, args).itertuples()]
    log.info(f"Method {V['method']}: {m}"); (d / f"chm_{res:g}m").mkdir(parents=True, exist_ok=True)
    _pool(veg.tile_chm, chms, workers, log, "canopy tiles")
    files = [(j["out"], rio.tif_bounds(j["out"])) for j in chms]; blocks = veg.block_list((x0, y1), files, V["block_m"], V["margin_m"])
    jobs = [{**b, "out": str(d / "blocks" / f"{b['id']}.npz"), "method": m, "margin_m": V["margin_m"], "epsg": epsg, "dtm": str(dtm), "boundary": boundary, "buildings": buildings} for b in blocks]
    got = {r["id"]: r for r in _pool(veg.detect_block, jobs, workers, log, "blocks")}
    n = sum(r["trees"] for r in got.values()); log.info(f"{n:,} trees in {len(jobs):,} blocks; {sum(r['cut'] for r in got.values()):,} crowns reach the end of the margin and may be cut")
    if args.limit or args.tiles:
        log.info("Trial on part of the Basin; the vegetation stage needs a full run"); return
    pd.DataFrame([{"block": j["id"], "file": j["out"], "trees": got[j["id"]]["trees"]} for j in jobs]).to_csv(d / "blocks.csv", index=False)


def stage_gaps(cfg, st, log, args):
    """Canopy openings from the Basin-wide 1 m canopy height. Quick enough to rerun after changing a rule."""
    from src import vegetation as veg
    V = cfg["vegetation"]; rule = V["gaps"]; epsg = rio.epsg_of(cfg["crs"]["working"]); x0, y1, *_ = load_grid(st); d = Path(st["partials"]).parent / "vegetation"
    chm = st["out"] / "basin_1m" / "lidar2022_chm_1m.tif"; workers = args.workers or (2 if st["synthetic"] else min(int(V["workers"]), max(os.cpu_count() - 1, 1)))
    if not chm.exists():
        raise SystemExit("Run basin1m first")
    boundary = _map_layer(st, "boundary", [{"source": V["boundary"]}] if V["boundary"] else [], epsg, log); exclude = _map_layer(st, "not_gaps", rule["exclude"], epsg, log)
    tiles = [(str(p), rio.tif_bounds(p)) for p in sorted(Path(st["chm_tiles_dir"]).glob("*.tif"))]; out = d / "gap_blocks"; shutil.rmtree(out, ignore_errors=True); out.mkdir(parents=True)
    jobs = [{"id": b["id"], "bounds": b["bounds"], "chm": str(chm), "exclude": exclude, "boundary": boundary, "rule": rule, "epsg": epsg, "out": str(out / f"{b['id']}.tif")}
            for b in veg.block_list((x0, y1), tiles, V["block_m"], 0)]
    _pool(veg.gap_block, jobs, workers, log, "gap blocks")
    g = veg.gap_polygons([j["out"] for j in jobs], out / "gaps.vrt", rule["min_acres"], epsg); veg.save_polygons(d / "gaps.gpkg", g, epsg)
    a = np.sort([q.GetArea() / veg.ACRE_M2 for q in g])[::-1]
    if len(a):
        log.info(f"{len(a):,} gaps, {a.sum():,.0f} acres; median {np.median(a):.2f}, largest {a[0]:,.0f} acres, which is {100 * a[0] / a.sum():.0f} percent of the total")
        for lo, hi in ((0.1, 0.25), (0.25, 1), (1, 5), (5, 25), (25, 100), (100, np.inf)):
            k = (a >= lo) & (a < hi); log.info(f"    {lo:g} to {hi:g} acres: {k.sum():>8,} gaps, {a[k].sum():>10,.0f} acres")


def stage_vegetation(cfg, st, log, args):
    """Trees, crowns, and gaps into one file geodatabase, with a count that no tree is in it twice."""
    from src import vegetation as veg
    V = cfg["vegetation"]; N = V["names"]; epsg = rio.epsg_of(cfg["crs"]["working"]); d = Path(st["partials"]).parent / "vegetation"; out = st["out"] / "vegetation"
    if not (d / "blocks.csv").exists() or not (d / "gaps.gpkg").exists():
        raise SystemExit("Run trees and gaps first, each for the whole Basin")
    blocks = pd.read_csv(d / "blocks.csv"); files = blocks["file"].tolist(); out.mkdir(parents=True, exist_ok=True)
    x, y, h, area, roof = (np.concatenate(v) for v in zip(*([z[k] for k in ("x", "y", "height_m", "crown_m2", "on_building")] for z in map(np.load, files))))
    if len(x) != blocks["trees"].sum() or len(np.unique(np.column_stack([np.round(x * 4), np.round(y * 4)]).astype(np.int64), axis=0)) != len(x):
        raise SystemExit("The blocks hold repeated or missing trees. Delete the vegetation/blocks folder and rerun trees.")
    gaps = rio.fetch_geoms(str(d / "gaps.gpkg"), epsg); ga = np.array([g.GetArea() for g in gaps]) / veg.ACRE_M2
    rows = [("trees", len(x)), ("trees_on_buildings", int(roof.sum())), ("median_height_m", round(float(np.median(h)), 1)), ("median_crown_diam_m", round(float(np.median(2 * np.sqrt(area / np.pi))), 1)),
            ("crown_acres", round(area.sum() / veg.ACRE_M2)), *[(f"trees_{lo}m_and_up", int((h >= lo).sum())) for lo in (10, 20, 30, 40, 50, 60)],
            ("gaps", len(gaps)), ("gap_acres", round(float(ga.sum()))), *[(f"gaps_{lo:g}_acres_and_up", int((ga >= lo).sum())) for lo in (0.25, 1, 5, 25, 100)]]
    pd.DataFrame(rows, columns=["measure", "value"]).to_csv(out / "vegetation_summary.csv", index=False); log.info("Summary:\n" + "\n".join(f"    {k}: {v:,}" for k, v in rows)); t0 = time.time()

    def progress(k, n):
        if k % 200 == 0:
            log.info(f"[{k}/{len(files)} blocks] {n:,} trees written; about {(time.time() - t0) / k * (len(files) - k) / 60:.0f} min left")
    with veg.geodatabase(out / V["geodatabase"]) as ds:
        veg.write_trees(ds, files, epsg, N["tops"], N["crowns"], progress); veg.write_gaps(ds, gaps, epsg, N["gaps"])
    log.info(f"{out / V['geodatabase']}: {sum(p.stat().st_size for p in (out / V['geodatabase']).iterdir()) / 1e9:.2f} GB, {(time.time() - t0) / 60:.1f} min")


def stage_publish(cfg, st, log, args):
    pub = Path(st["publish"]); out = st["out"]
    try:
        pub.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise SystemExit(f"Cannot create {pub}: {e}. Is F: mapped for this user on this machine?")
    n_new = 0

    def copy(src: Path, dst: Path):
        nonlocal n_new
        dst.parent.mkdir(parents=True, exist_ok=True)
        if not dst.exists() or dst.stat().st_mtime < src.stat().st_mtime or dst.stat().st_size != src.stat().st_size:
            shutil.copy2(src, dst); n_new += 1

    for sub in ["metrics_30m", "fuels_30m", "fuels_landfire_grid", "height_stats_30m", "sig_package", "basin_1m"] + [p.name for p in out.glob("terrain_*m") if p.is_dir()]:
        for f in list((out / sub).glob("*.tif")) + list((out / sub).glob("*.csv")):
            copy(f, pub / sub / f.name)
    for name, key, vrt_name in TILE_SETS:
        src_dir = Path(st[key]); dst_dir = pub / f"{name}_1m_tiles"
        tifs = list(src_dir.glob("*.tif"))
        for f in tifs:
            copy(f, dst_dir / f.name)
        if tifs:
            rio.build_vrt(dst_dir / vrt_name, dst_dir.glob("*.tif"))
    gdb = out / "vegetation" / cfg["vegetation"]["geodatabase"]
    if gdb.exists():
        from src import vegetation as veg
        dst = pub / "vegetation" / gdb.name; newest = lambda f: max(p.stat().st_mtime for p in f.iterdir())
        if not dst.exists() or newest(dst) < newest(gdb):            # metadata written on the published copy makes it newer, so it is kept
            tmp = dst.with_name(dst.stem + ".copying"); shutil.rmtree(tmp, ignore_errors=True); shutil.copytree(gdb, tmp); veg.replace_folder(tmp, dst); n_new += 1
        copy(out / "vegetation" / "vegetation_summary.csv", pub / "vegetation" / "vegetation_summary.csv")
    meta = pub / "run_records"
    for f in ["preflight_summary.txt", "drive_inventory.csv", "las_tile_index.csv", "selected_tiles.csv", "selected_tiles.gpkg", "grid.json"]:
        if (out / f).exists():
            copy(out / f, meta / f)
    for f in out.glob("tile_log_*.csv"):
        copy(f, meta / f.name)
    for f in Path("logs").glob("lidar_server_*.log"):
        copy(f, meta / "logs" / f.name)
    shutil.copy2("config.yaml", meta / f"config_{datetime.now():%Y%m%d_%H%M}.yaml")
    log.info(f"Published to {pub}: {n_new} new or changed files, VRTs rebuilt")


STAGES = {"check": stage_check, "preflight": stage_preflight, "tiles": stage_tiles, "merge": stage_merge, "terrain": stage_terrain,
          "fuels": stage_fuels, "heights": stage_heights, "basin1m": stage_basin1m, "structure1m": stage_structure1m, "treetest": stage_treetest,
          "trees": stage_trees, "gaps": stage_gaps, "vegetation": stage_vegetation, "publish": stage_publish}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("stage", choices=list(STAGES) + ["all"])
    ap.add_argument("--synthetic", action="store_true")
    ap.add_argument("--workers", type=int)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--tiles")
    args = ap.parse_args(argv)
    cfg, st = setup(args.synthetic)
    log = get_logger("lidar_server")
    log.info(f"stage={args.stage} synthetic={args.synthetic} python={sys.executable}")
    stages = [s for s in STAGES if s != "treetest"] if args.stage == "all" else [args.stage]
    for s in stages:
        t0 = time.time()
        log.info(f"---- {s} ----")
        try:
            STAGES[s](cfg, st, log, args)
        except SystemExit:
            raise
        except Exception:
            log.exception(f"{s} failed; fix and rerun the same command (finished tiles are kept)")
            raise
        log.info(f"---- {s} done in {(time.time() - t0) / 60:,.1f} min ----")


if __name__ == "__main__":
    main()
