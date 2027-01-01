"""src/results.py - the numbers behind the technical report, read from the run logs and the published rasters.

    stage_runs(text)        every stage run in the logs, in order
    latest(runs)            the newest finished full run of each stage; trials on a few tiles do not count
    rasters(latest)         {folder/layer: median, percentiles, size}, as each stage logged them
    tiles(runs)             points, stray returns, and roof returns, each tile once with its newest numbers
    gap_sizes(latest)       canopy gaps by size class
    basin(root, ...)        acres by cover, height, and slope class on land inside the TRPA boundary, without Lake Tahoe

No number is typed in here, so a rerun followed by scripts/summarize_results.py updates all of them.
"""
import re
from pathlib import Path

import numpy as np

from src import rio

ACRE_M2 = 4046.856
COVER, HEIGHT, SLOPE = [0, 10, 25, 40, 60, None], [0, 10, 20, 30, 40, None], [0, 5, 15, 30, 50, None]
FOREST_COVER = 10          # canopy height is summarized where cover is at least this
_LINE = re.compile(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) \| \w+ \| \w+ \| (.*)")
_N = r"(-?[\d,]*\.?\d+)"
_num = lambda s: float(s.replace(",", ""))


def stage_runs(text: str) -> list:
    """[{stage, start, end, minutes, trial, lines}] in the order they ran. end is None when the run did not finish. Lines without a time stamp belong to the line above."""
    runs, run = [], None
    for raw in text.splitlines():
        m = _LINE.search(raw); when, msg = m.groups() if m else (None, raw)
        if m and (g := re.fullmatch(r"---- (\w+) ----", msg)):
            run = {"stage": g[1], "start": when, "end": None, "minutes": None, "trial": False, "lines": []}; runs.append(run)
        elif run and m and (g := re.fullmatch(rf"---- {run['stage']} done in {_N} min ----", msg)):
            run["end"], run["minutes"] = when, _num(g[1]); run = None
        elif run and msg.strip():
            run["lines"].append(msg); run["trial"] |= bool(re.search(r"^Trial on|written on the full run", msg))
    queued = lambda r: max([int(_num(g[1])) for x in r["lines"] if (g := re.match(rf"{_N} tiles queued", x))], default=0)
    most = max((queued(r) for r in runs if r["stage"] == "tiles"), default=0)
    for r in runs:
        r["trial"] |= r["stage"] == "tiles" and queued(r) < most
    return runs


def latest(runs: list) -> dict:
    return {r["stage"]: r for r in runs if r["end"] and not r["trial"]}


def rasters(run: dict) -> dict:
    out = {}

    def scan(stage, pattern, key, names):
        for x in run.get(stage, {"lines": []})["lines"]:
            if g := re.match(pattern, x):
                out[key.format(g[1])] = {k: int(_num(v)) if k == "n" else _num(v) for k, v in zip(names, g.groups()[1:])}
    scan("merge", rf"lidar2022_(\w+)\.tif: n={_N} median {_N} p90 {_N} max {_N}", "metrics_30m/{}", ("n", "median", "p90", "max"))
    scan("terrain", rf"(\w+): median {_N}, range {_N} to {_N}", "terrain_10m/{}_10m", ("median", "min", "max"))
    scan("fuels", rf"(\w+) \([^)]*\), forest cells: p10 {_N}, median {_N}, p90 {_N}", "fuels_30m/{}_30m", ("p10", "median", "p90"))
    scan("heights", rf"(\w+): n={_N} p10 {_N}, median {_N}, p90 {_N}", "height_stats_30m/{}", ("n", "p10", "median", "p90"))
    for stage in ("basin1m", "structure1m"):
        scan(stage, rf"lidar2022_(\w+)\.tif: [\d,]+ x [\d,]+ cells, {_N} GB, mean {_N}", "basin_1m/{}", ("gb", "mean"))
    scan("hydro", rf"lidar2022_(\w+)\.tif: {_N} GB", "hydro/{}", ("gb",))
    return out


def tiles(runs: list) -> dict:
    got = {}
    for r in runs:
        for x in r["lines"] if r["stage"] == "tiles" else ():
            if g := re.search(rf"\] (USGS_\w+)\.laz: {_N} M pts, {_N} stray(?:, {_N} roof)?", x):
                got[g[1]] = [_num(v or "0") for v in g.groups()[1:]]
    if not got:
        return {}
    pts, stray, roof = np.array(list(got.values())).T
    return {"land_tiles": len(got), "points_millions": round(float(pts.sum()), 1), "stray": int(stray.sum()), "stray_tiles_over_1000": int((stray > 1000).sum()), "stray_most": int(stray.max()),
            "roof": int(roof.sum()), "roof_tiles": int((roof > 0).sum())}


def gap_sizes(run: dict) -> list:
    rows = [re.match(rf"\s*{_N} to (inf|{_N}) acres:\s+{_N} gaps,\s+{_N} acres", x) for x in run.get("gaps", {"lines": []})["lines"]]
    return [{"from": _num(g[1]), "to": None if g[2] == "inf" else _num(g[2]), "gaps": int(_num(g[4])), "acres": int(_num(g[5]))} for g in rows if g]


def drainage(runs: list):
    """Basin-wide drainage numbers from the hydro logs, or None before a full run has finished. A block's culverts and cuts are logged only by the run that made it, and a later run keeps
    the blocks a trial or a stopped run made. So those counts are added back through the runs until every block of the last full run is accounted for, and are None when the logs do not
    account for each block exactly once. acres_from_2010 is counted over whole 2 km blocks, so it takes in ground outside the watersheds; the reports do not print it."""
    mine = [r for r in runs if r["stage"] == "hydro"]; last = max((i for i, r in enumerate(mine) if r["end"] and not r["trial"]), default=None)
    if last is None:
        return None
    find = lambda r, pattern: next((g for x in r["lines"] if (g := re.match(pattern, x))), None)

    def added(blocks, pattern, k):
        need, got, total = None, 0, [0.0] * k
        for r in reversed(mine[: last + 1]):
            b, c = find(r, rf"{blocks}: {_N} made, {_N} already done"), find(r, pattern)
            if not (b and c):
                if need is None:
                    break
                continue
            need = _num(b[1]) + _num(b[2]) if need is None else need; got += _num(b[1]); total = [t + _num(c[i + 1] or "0") for i, t in enumerate(total)]
            if got >= need:
                break
        return [int(round(t)) for t in total] if need is not None and got == need else [None] * k
    (culverts, old), (paths,) = added("culvert blocks", rf"{_N} culverts cut in from the 2010 bare earth(?:, and {_N} acres 2022 does not cover filled from it)?", 2), added("breach blocks", rf"{_N} more paths cut", 1)
    sheds, lines = find(mine[last], rf"{_N} of {_N} watersheds, {_N} acres"), find(mine[last], rf"{_N} flow lines, {_N} miles:"); whole = lambda g, i: int(_num(g[i])) if g else None
    return {"watersheds": whole(sheds, 1), "acres": whole(sheds, 3), "culverts": culverts, "acres_from_2010": old, "paths": paths, "flow_lines": whole(lines, 1), "miles": whole(lines, 2)}


def classes(v: np.ndarray, cell_m2: float, edges: list) -> list:
    """Acres and percent in each class. A value on an edge goes to the class above it."""
    out = []
    for lo, hi in zip(edges, edges[1:]):
        k = int(((v >= lo) & (v < (np.inf if hi is None else hi))).sum()); out.append({"from": lo, "to": hi, "acres": k * cell_m2 / ACRE_M2, "pct": 100 * k / max(v.size, 1)})
    return out


def basin(root, boundary: list, lake: list, epsg: int) -> dict:
    """Acres and medians from the published 30 m and 10 m rasters."""
    def read(folder, name):
        a, (x0, y1, res), *_ = rio.read_tif(Path(root) / folder / f"lidar2022_{name}.tif"); a = a.astype("float32"); a[a == -9999] = np.nan
        land = rio.rasterize(boundary, a.shape, x0, y1, res, epsg, all_touched=False) & ~rio.rasterize(lake, a.shape, x0, y1, res, epsg, all_touched=False)
        return a, land, res * res
    cover, land, m2 = read("metrics_30m", "cover_30m"); p95 = read("metrics_30m", "p95_30m")[0]; slope, land10, m2_10 = read("terrain_10m", "slope_pct_10m")
    c = cover[land & np.isfinite(cover)]; h = p95[land & (cover >= FOREST_COVER) & np.isfinite(p95)]; s = slope[land10 & np.isfinite(slope)]
    med = lambda name: float(np.nanmedian(np.where(land, read("height_stats_30m", name)[0], np.nan)))
    return {"land_acres": land.sum() * m2 / ACRE_M2, "data_acres": c.size * m2 / ACRE_M2, "cover_median": float(np.median(c)), "cover_40_pct": 100 * float((c >= 40).mean()), "cover": classes(c, m2, COVER),
            "height_acres": h.size * m2 / ACRE_M2, "height_median": float(np.median(h)), "height": classes(h, m2, HEIGHT), "slope_acres": s.size * m2_10 / ACRE_M2, "slope_median": float(np.median(s)), "slope": classes(s, m2_10, SLOPE),
            "mean_all_cells": {"cover_30m": float(np.nanmean(cover)), "slope_pct_10m": float(np.nanmean(slope))}, "gt2_median": med("gt2_median"), "all_median": med("all_median")}


def packages(run: dict) -> dict:
    """{package: version} from the check stage."""
    return {g[1]: (g[2] or "").strip() for x in run.get("check", {"lines": []})["lines"] if (g := re.match(r"ok\s+package (\S+)(.*)", x))}


def inventory(root, folders: list) -> dict:
    """{folder: {raster: megabytes}} for the folders that exist."""
    return {f: {p.stem: round(p.stat().st_size / 1e6, 3) for p in sorted((Path(root) / f).glob("*.tif"))} for f in folders if (Path(root) / f).is_dir()}


def places(gdb, layer: str) -> list:
    """Ground change places worth a review, largest first, each with the latitude and longitude of its middle. Snow and uncertain places are left out."""
    from osgeo import ogr, osr
    ds = ogr.Open(str(gdb)); lyr = ds.GetLayerByName(layer); src = lyr.GetSpatialRef(); src.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER); ll = osr.CoordinateTransformation(src, rio.srs(4326)); out = []
    for f in lyr:
        if not f["kind"].startswith(("Uncertain", "Likely snow")):
            x, y, _ = ll.TransformPoint(*f.GetGeometryRef().Centroid().GetPoint_2D())
            out.append({"site_id": f["site_id"], "kind": f["kind"], "lat": round(y, 4), "lon": round(x, 4), **{k: round(f[k], 1) for k in ("acres", "cut_yd3", "fill_yd3", "max_cut_ft", "max_fill_ft")}})
    return sorted(out, key=lambda r: -(r["cut_yd3"] + r["fill_yd3"]))
