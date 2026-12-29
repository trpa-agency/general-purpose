"""
src/heights.py - height statistics from the height-normalized LAZ, on any number of 30 m grids in one pass.

    tile_heights(args)                   one tile -> <partials>/<tile>.npz with sums, maxima, and histograms per grid
    summarize_grid(partials, grid)       merged statistics for one grid

Two sets of statistics, both from non-ground returns (class 2, noise, building, water, and bridge deck left out):
    all_*   every remaining return, including unclassified returns at ground level
    gt2_*   returns at 2 m and above, the usual canopy definition
mean, sd, cv, skew, kurt, and max are exact. Percentiles come from 0.25 m bins with linear interpolation. Kurtosis is not
excess kurtosis: a normal distribution is 3, as in lidR. A grid is a dict: name, epsg, x0, y1, g, nrow, ncol.
"""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np

from src.lidar import NOISE_CLASSES, NONVEG_CLASSES, ROOF_CLASS

BIN_M = 0.25
MAX_M = 80.0
NB = int(MAX_M / BIN_M)
B2 = int(2 / BIN_M)
PCTS = (10, 25, 50, 75, 90)
SETS = ("all", "gt2")
COUNTS = ("n_ret", "n_first", "n_first_gt2", "n_gt05", "n_mid")
KEYS = COUNTS + tuple(f"{s}_{k}" for s in SETS for k in ("n", "s1", "s2", "s3", "s4"))


def signature(grid) -> np.ndarray:
    return np.array([grid[k] for k in ("epsg", "x0", "y1", "g", "nrow", "ncol")], dtype="float64")


def current(path, grids) -> bool:
    if not Path(path).exists():
        return False
    with np.load(path) as d:
        return all(f"{g['name']}__sig" in d.files and np.array_equal(d[f"{g['name']}__sig"], signature(g)) for g in grids)


def new_acc(shape):
    a = {k: np.zeros(shape) for k in KEYS}
    a.update({f"{s}_max": np.full(shape, -np.inf) for s in SETS})
    a["hist"] = np.zeros(shape + (NB,), dtype=np.uint32)
    return a


def accumulate(a, ri, ci, h, first, ground, band):
    """Add points to a. Heights are already filtered and clipped at 0; ri, ci index into a's cells."""
    nr, nc = a["n_ret"].shape; n = nr * nc
    ok = (ri >= 0) & (ri < nr) & (ci >= 0) & (ci < nc)
    cell, h, first, ground = ri[ok] * nc + ci[ok], h[ok].astype("float64"), first[ok], ground[ok]
    if not len(cell):
        return

    def add(key, m, w=None):
        a[key] += np.bincount(cell[m], None if w is None else w[m], minlength=n).reshape(nr, nc)
    every = np.ones(len(cell), dtype=bool)
    for key, m in (("n_ret", every), ("n_first", first), ("n_first_gt2", first & (h > 2)), ("n_gt05", h > 0.5),
                   ("n_mid", (h >= band[0]) & (h < band[1]))):
        add(key, m)
    for s, m in (("all", ~ground), ("gt2", ~ground & (h >= 2))):
        add(f"{s}_n", m)
        w = np.ones(len(h))
        for p in range(1, 5):
            w = w * h
            add(f"{s}_s{p}", m, w)
        np.maximum.at(a[f"{s}_max"].reshape(-1), cell[m], h[m])
    m = ~ground
    b = np.minimum((h[m] / BIN_M).astype(np.int64), NB - 1)
    a["hist"] += np.bincount(cell[m] * NB + b, minlength=n * NB).reshape(nr, nc, NB).astype(np.uint32)


def add_roofs(a, ri, ci):
    """First returns from roofs: no canopy, but part of the area that cover is a share of."""
    nr, nc = a["n_ret"].shape; ok = (ri >= 0) & (ri < nr) & (ci >= 0) & (ci < nc)
    a["n_first"] += np.bincount(ri[ok] * nc + ci[ok], minlength=nr * nc).reshape(nr, nc)


def tile_heights(args: dict) -> dict:
    """Pool entry point; never raises. args: path, bounds (native), src_epsg, grids, out, ground_class, max_hag, band, tile."""
    t0 = time.time()
    try:
        out = Path(args["out"])
        if current(out, args["grids"]) and out.stat().st_mtime >= Path(args["path"]).stat().st_mtime:
            return {"tile": args["tile"], "status": "skipped (done)", "seconds": 0}
        n = _tile(args, out)
        return {"tile": args["tile"], "status": "ok", "points": n, "seconds": round(time.time() - t0, 1)}
    except Exception as e:
        return {"tile": args["tile"], "status": f"error: {type(e).__name__}: {e}", "seconds": round(time.time() - t0, 1)}


def check_heights(n_ground, n_near):
    """Ground returns sit near zero in a height-normalized tile and near 1,900 m in one that still holds elevations.
    Noise is ignored: a block of points over water can be nearly all high noise, which is dropped later anyway."""
    if not n_ground or n_near < 0.5 * n_ground:
        raise ValueError(f"not height above ground: {n_near:,} of {n_ground:,} ground returns are within 5 m of zero")


def _tile(args, out):
    import laspy
    from src import rio
    work = []
    for g in args["grids"]:
        tr = rio.Transformer(args["src_epsg"], g["epsg"], args["bounds"]); b = tr.bounds_dst(args["bounds"], pad=1)
        r0 = max(int(np.floor((g["y1"] - b[3]) / g["g"])), 0); c0 = max(int(np.floor((b[0] - g["x0"]) / g["g"])), 0)
        r1 = min(int(np.ceil((g["y1"] - b[1]) / g["g"])), g["nrow"]); c1 = min(int(np.ceil((b[2] - g["x0"]) / g["g"])), g["ncol"])
        if r1 > r0 and c1 > c0:
            work.append((g, tr, r0, c0, new_acc((r1 - r0, c1 - c0))))
    npts = n_ground = n_near = 0
    with laspy.open(args["path"]) as f:
        extra = "HeightAboveGround" in list(f.header.point_format.dimension_names)
        for pts in f.chunk_iterator(5_000_000):
            h = np.asarray(pts["HeightAboveGround"] if extra else pts.z, dtype="float64")
            cls = np.asarray(pts.classification); npts += len(h)
            g = h[cls == args["ground_class"]]; n_ground += len(g); n_near += int((np.abs(g) < 5).sum())
            keep = (h > -1) & (h <= args["max_hag"]) & ~np.isin(cls, NOISE_CLASSES + NONVEG_CLASSES)
            roof = (h > -1) & (h <= args["max_hag"]) & (cls == ROOF_CLASS) & (np.asarray(pts.return_number) == 1); rx, ry = np.asarray(pts.x)[roof], np.asarray(pts.y)[roof]
            x, y, h = np.asarray(pts.x)[keep], np.asarray(pts.y)[keep], np.clip(h[keep], 0, None)
            first, ground = np.asarray(pts.return_number)[keep] == 1, cls[keep] == args["ground_class"]
            for g, tr, r0, c0, a in work:
                X, Y = tr.forward(x, y)
                accumulate(a, np.floor((g["y1"] - Y) / g["g"]).astype(np.int64) - r0,
                           np.floor((X - g["x0"]) / g["g"]).astype(np.int64) - c0, h, first, ground, args["band"])
                if len(rx):
                    X, Y = tr.forward(rx, ry); add_roofs(a, np.floor((g["y1"] - Y) / g["g"]).astype(np.int64) - r0, np.floor((X - g["x0"]) / g["g"]).astype(np.int64) - c0)
    check_heights(n_ground, n_near)
    save = {f"{g['name']}__sig": signature(g) for g in args["grids"]}
    for g, _, r0, c0, a in work:
        save[f"{g['name']}__off"] = np.array([r0, c0, *a["n_ret"].shape])
        save.update({f"{g['name']}__{k}": v for k, v in a.items()})
    tmp = out.with_name(out.stem + ".tmp.npz")
    np.savez_compressed(tmp, **save)
    tmp.replace(out)
    return npts


def percentiles(hist, pcts, start=0):
    """Percentiles from the last axis of hist, using bins from `start` up. NaN where there are no returns."""
    h = hist[..., start:].astype("float64"); c = np.cumsum(h, axis=-1); n = c[..., -1]
    out = []
    for p in pcts:
        t = np.maximum(n * p / 100.0, 1e-9)[..., None]
        i = (c >= t - 1e-9).argmax(axis=-1)[..., None]
        inb = np.take_along_axis(h, i, -1); prev = np.take_along_axis(c, i, -1) - inb
        v = (start + i + (t - prev) / np.maximum(inb, 1)) * BIN_M
        out.append(np.where(n > 0, v[..., 0], np.nan))
    return out


def summarize(a, min_all, min_gt2):
    """Merged accumulators to named layers."""
    out = {}
    with np.errstate(invalid="ignore", divide="ignore"):
        for s, need, start in (("all", min_all, 0), ("gt2", min_gt2, B2)):
            n = a[f"{s}_n"]; m1, m2, m3, m4 = (a[f"{s}_s{p}"] / n for p in range(1, 5))
            v = np.maximum(m2 - m1 ** 2, 0); sd = np.sqrt(v); some = sd > 0.01          # shape is undefined with no spread
            lay = {"mean": m1, "sd": sd, "cv": sd / m1, "max": a[f"{s}_max"],
                   "skew": np.where(some, (m3 - 3 * m1 * m2 + 2 * m1 ** 3) / sd ** 3, np.nan),
                   "kurt": np.where(some, (m4 - 4 * m1 * m3 + 6 * m1 ** 2 * m2 - 3 * m1 ** 4) / v ** 2, np.nan)}
            for p, q in zip(PCTS, percentiles(a["hist"], PCTS, start)):
                lay["median" if p == 50 else f"p{p}"] = np.minimum(q, a[f"{s}_max"])
            for k, x in lay.items():
                out[f"{s}_{k}"] = np.where((n >= need) & np.isfinite(x), x, np.nan)
        seen = a["n_ret"] >= min_all
        out["cover_gt2m_pct"] = np.where(seen & (a["n_first"] > 0), 100 * a["n_first_gt2"] / a["n_first"], np.nan)
        out["understory_frac_2_8m"] = np.where(seen & (a["n_gt05"] > 0), a["n_mid"] / a["n_gt05"], np.nan)
    return out


def summarize_grid(partials, grid, min_all=400, min_gt2=30, strip_rows=100):
    name, nrow, ncol = grid["name"], grid["nrow"], grid["ncol"]; index = []; res = {}
    for p in partials:
        with np.load(p) as d:
            if f"{name}__off" in d.files:
                index.append((p, *[int(v) for v in d[f"{name}__off"]]))
    for r0 in range(0, nrow, strip_rows):
        r1 = min(r0 + strip_rows, nrow); a = new_acc((r1 - r0, ncol))
        for p, ro, co, h, w in index:
            i, j = max(ro, r0), min(ro + h, r1)
            if i >= j:
                continue
            dst = (slice(i - r0, j - r0), slice(co, co + w)); src = slice(i - ro, j - ro)
            with np.load(p) as d:
                for k in KEYS + ("hist",):
                    a[k][dst] += d[f"{name}__{k}"][src]
                for s in SETS:
                    a[f"{s}_max"][dst] = np.maximum(a[f"{s}_max"][dst], d[f"{name}__{s}_max"][src])
        for k, v in summarize(a, min_all, min_gt2).items():
            res.setdefault(k, np.full((nrow, ncol), np.nan))[r0:r1] = v
    return res