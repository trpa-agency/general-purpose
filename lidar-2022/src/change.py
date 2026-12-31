"""
src/change.py - finds where the ground moved between two bare earth surveys, and sorts the places by what they look like.

    fit_shift(old, new, res)      how far the new survey sits from the old one: east, north, up, in meters
    align(new, shift, res)        the new survey moved back onto the old one
    offset_map(squares)           the offset across the Basin, and which parts of the old raster sit a whole meter away from the rest
    align_parts(old, new, big, m, res)    align, with the right offset on each side of every seam
    site_brush(job)               how much of a place is under brush, from the 2022 canopy height
    changed(old, new, res, rule, skip)    the change in each cell that really moved, 0 elsewhere
    sites(cells, res, rule)       those cells grouped into places, with a row for each

A cell changed when the difference is over min_change_m and over noise_times the usual difference around it, so rough, steep, or densely wooded ground
needs a larger change to count. Patches of cut and fill close together are one site. The kinds are first guesses from slope, shape, and what is nearby.
They are for staff to look at, not findings.

TRPA's 2010 raster was joined from rectangles that sit in one of four positions exactly 1 m apart, east to west and north to south. On a 30 degree slope that is
0.6 m of false cut or fill. So the offset is measured in 250 m squares, each square is given its position, and next to a seam each cell takes the position that fits best.

block_offsets and change_block do this for one block of the Basin in a worker process; write_sites saves the outlines.
"""
from __future__ import annotations

import numpy as np
from osgeo import gdal, ogr
from scipy import ndimage as nd

from src import rio
from src.vegetation import _layer, _mask, _newer, _pool_job, _window

ACRE_M2 = 4046.8564224
SQUARE_M = 250
MOVED_M = 1.0                                # a 20 m square that went up or down by this much, all of it one way, is earthwork and not survey noise
QUIET = ((0, 30), (0.05, 0.5))               # slope in degrees, and the usual difference in meters where nothing moved
YD3_PER_M3 = 1.3079506
FT_PER_M = 3.2808399
KINDS = ("Likely grading or construction", "Stream channel change or restoration", "Possible debris flow or gully", "Possible slide or rockfall", "Other ground change", "Likely snow in one survey",
         "Uncertain, cliff, brush, or rough ground")


def _filled(a):
    bad = ~np.isfinite(a)
    return a if not bad.any() else a[tuple(nd.distance_transform_edt(bad, return_distances=False, return_indices=True))]


def fit_shift(old, new, res, rounds=3):
    """Least squares on ground that did not change. A sideways offset shows as height differences that follow the slope direction (Nuth and Kaab, 2011)."""
    total = np.zeros(3); gy, gx = np.gradient(_filled(old), res); gy = -gy; moved = new
    for _ in range(rounds):
        d = moved - old; mid = np.nanmedian(d); ok = np.isfinite(d) & (np.abs(d - mid) < 1) & (np.hypot(gx, gy) < 1.2)
        q = np.linalg.lstsq(np.column_stack([-gx[ok], -gy[ok], np.ones(ok.sum())]), d[ok], rcond=None)[0]; r = np.abs(d[ok] - np.column_stack([-gx[ok], -gy[ok], np.ones(ok.sum())]) @ q)
        k = np.flatnonzero(ok)[r < 3 * 1.4826 * np.median(r) + 1e-6]; A = np.column_stack([-gx.flat[k], -gy.flat[k], np.ones(len(k))]); total += np.linalg.lstsq(A, d.flat[k], rcond=None)[0]; moved = align(new, total, res)
    return tuple(float(v) for v in total)


def align(new, shift, res):
    dx, dy, dz = shift; bad = ~np.isfinite(new); by = (dy / res, -dx / res)
    out = nd.shift(_filled(new), by, order=1, mode="nearest") - dz
    if bad.any():
        out[nd.shift(bad.astype("float32"), by, order=1, mode="nearest") > 0.01] = np.nan
    return out


def offset_map(squares):
    """squares: rows of x, y, east, north, up, grip (how firmly the slopes pin the offset). The offset is one base for the Basin plus whole meters for each part of the old raster."""
    p = np.asarray(squares, float); ok = p[:, 5] > 0.03; ok = ok if ok.any() else np.ones(len(p), bool)
    base = np.angle(np.exp(2j * np.pi * p[ok, 2:4]).mean(0)) / (2 * np.pi); step = np.round(p[:, 2:4] - base); ok &= (np.abs(p[:, 2:4] - base - step) < 0.3).all(1) & (np.abs(step) <= 2).all(1)
    if not ok.any():
        raise ValueError("No square gave a clear offset; check that both rasters cover the same ground")
    x0, y1 = p[:, 0].min() - SQUARE_M / 2, p[:, 1].max() + SQUARE_M / 2; r, c = ((y1 - p[:, 1]) // SQUARE_M).astype(int), ((p[:, 0] - x0) // SQUARE_M).astype(int); grid = np.full((3, r.max() + 1, c.max() + 1), np.nan)
    grid[0, r[ok], c[ok]], grid[1, r[ok], c[ok]], grid[2, r[ok], c[ok]] = step[ok, 0], step[ok, 1], p[ok, 4]; e, n, up = (_filled(g) for g in grid)
    e, n = (nd.median_filter(a, 3, mode="nearest").astype(int) for a in (e, n)); parts, part = np.unique(np.column_stack([e.ravel(), n.ravel()]), axis=0, return_inverse=True)
    return {"x0": float(x0), "y1": float(y1), "base": [float(b) for b in base], "parts": [tuple(int(v) for v in k) for k in parts], "part": part.reshape(e.shape).astype("int16"), "up": nd.median_filter(up, 9, mode="nearest").astype("float32")}


def _squares_at(big, m, shape, res):
    """Row and column in the offset map for each row and column of a window."""
    r = np.clip((m["y1"] - big[3] + (np.arange(shape[0]) + 0.5) * res) // SQUARE_M, 0, m["part"].shape[0] - 1).astype(int); return r, np.clip((big[0] - m["x0"] + (np.arange(shape[1]) + 0.5) * res) // SQUARE_M, 0, m["part"].shape[1] - 1).astype(int)


def align_parts(old, new, big, m, res):
    r, c = _squares_at(big, m, old.shape, res); up = nd.gaussian_filter(m["up"][np.ix_(r, c)], 60 / res, mode="nearest"); best = None; around = m["part"][max(r[0] - 1, 0): r[-1] + 2, max(c[0] - 1, 0): c[-1] + 2]
    for k in np.unique(around):
        dx, dy = (b + s for b, s in zip(m["base"], m["parts"][k])); a = align(new, (dx, dy, 0), res) - up
        if best is None:
            best = a
            if (around == k).all():
                return best
            low = np.full(old.shape, np.inf)
        d = np.abs(a - old); misfit = nd.uniform_filter(np.where(np.isfinite(d), np.minimum(d, 0.5), 0.5), int(round(60 / res)) | 1, mode="nearest")
        misfit[~nd.maximum_filter(m["part"] == k, 3)[np.ix_(r, c)]] = np.inf; take = misfit < low; best = np.where(take, a, best); low = np.where(take, misfit, low)         # only positions seen in this square or one beside it
    return best


def old_onto_new(old, big, m, res):
    """The other way around: the old ground moved onto the new, each square by its own offset. Close enough for finding culvert cuts."""
    r, c = _squares_at(big, m, old.shape, res); part = m["part"][np.ix_(r, c)]; out = np.full(old.shape, np.nan)
    for k in np.unique(part):
        dx, dy = (b + s for b, s in zip(m["base"], m["parts"][k])); out = np.where(part == k, align(old, (-dx, -dy, 0), res), out)
    return out + m["up"][np.ix_(r, c)]


def _usual(d, res, percentile):
    """The difference between the surveys that percentile of the cells within about 100 m stay under."""
    n = max(int(round(20 / res)), 1); nr, nc = d.shape; pad = np.full((-(-nr // n) * n, -(-nc // n) * n), np.nan, "float32"); pad[:nr, :nc] = np.abs(d)
    b = pad.reshape(pad.shape[0] // n, n, -1, n).swapaxes(1, 2).reshape(pad.shape[0] // n, -1, n * n); have = np.isfinite(b).sum(2) >= n * n // 4; m = np.full(have.shape, np.nan)
    if have.any():
        m[have] = np.nanpercentile(b[have], percentile, axis=1)
        m = nd.median_filter(_filled(m), 9, mode="nearest")
    return np.kron(np.nan_to_num(m), np.ones((n, n)))[:nr, :nc]


def _limit(d, z, res, rule):
    """The change each cell must pass: min_change_m, or noise_times the usual difference around it. z is the 2010 ground.
    Inside a very large earthwork the difference around a cell is the earthwork itself. So within reach of ground that moved as one block, the usual difference is no more than quiet ground has at that slope."""
    u = _usual(d, res, 50); n = int(round(20 / res)); ok = np.isfinite(d); v = np.where(ok, d, 0).astype("float32"); part = np.maximum(nd.uniform_filter(ok.astype("float32"), n), 1e-3)
    whole = (np.abs(nd.uniform_filter(np.sign(v), n)) >= 0.95 * part) & (np.abs(nd.uniform_filter(v, n)) >= MOVED_M * part) & (part >= 0.5)
    if whole.any():
        gy, gx = np.gradient(nd.gaussian_filter(_filled(z), 10 / res), res); quiet = np.interp(np.degrees(np.arctan(np.hypot(gx, gy))), *QUIET); u = np.where(nd.distance_transform_edt(~whole) * res <= 100, np.minimum(u, quiet), u)
    return np.maximum(rule["min_change_m"], rule["noise_times"] * 1.4826 * u)


def _rough(z):
    """How far the ground sits from the average of the 5 by 5 cells around it, as a root mean square over the same cells. A plain slope has none.
    On dead flat ground, such as a pond drawn flat, the moving average can round to just below zero; that is zero, not a blank."""
    z = _filled(z); return np.sqrt(np.maximum(nd.uniform_filter((z - nd.uniform_filter(z, 5)) ** 2, 5), 0))


def _narrow_cuts(old, new, res):
    """2010 has culverts cut through road fills. Those are edits, not change."""
    a = _filled(old); k = int(round(14 / res)) | 1; closed = nd.grey_closing(a, size=(k, k)); return (closed - a > 0.4) & (new - old > 0.4) & (np.abs(new - closed) <= np.maximum(0.4, 0.5 * (closed - a)))


def _kind(s, rule):
    """brush_share is the part of the place under vegetation 1 to 6 m tall. Alder and willow can be thick enough that one survey took their tops for ground, so brushy places must stand out more."""
    brush, snow, work = s.get("brush_share"), rule["snow"], rule["earthwork"]; thick = brush is not None and brush >= rule["brush"]["share"]
    clear = s["stands_out"] >= (rule["brush"]["stands_out"] if thick else rule["stands_out"]) and s["bank_rough_m"] < rule["cliff_rough_m"]
    if clear and s["stream_share"] >= 0.5 and s["slope_deg"] < 10:
        return KINDS[1]
    if s["paved_share"] >= (0.1 if s["slope_deg"] < 22 else 0.5):             # a slide can reach a road, so steep ground needs more of it beside one
        return KINDS[0]
    if not clear:
        return KINDS[6]
    y = "_2010" if s["cut_m3"] > s["fill_m3"] else ""                            # the survey the bank is in: ground lost since 2010 was there in 2010
    if s["elev_m"] >= snow["above_m" + y] and max(s["cut_m3"], s["fill_m3"]) >= snow["one_way"] * (s["cut_m3"] + s["fill_m3"]) and s["bank_rough_m"] <= snow["max_rough_m" + y]:
        return KINDS[5]                                                          # a slide leaves a deposit, and the ground it leaves is not smooth
    if s["slope_deg"] < work["slope_deg"] and brush is not None and brush < work["brush_share"]:
        return KINDS[0]                                                          # bare, gentle ground away from streams does not move by itself
    if s["slope_deg"] >= 10 and s["length_to_width"] >= 4 and s["drop_m"] >= 20:
        return KINDS[2]
    if s["slope_deg"] >= 22:
        return KINDS[3]
    return KINDS[4]


def changed(old, new, res, rule, skip):
    """old and new on one grid, already aligned. skip: buildings and water. Meters of change where it passes the limit and the patch is large enough, else 0."""
    d = new - old; ok = np.isfinite(d) & ~skip & ~nd.binary_dilation(_narrow_cuts(old, new, res), iterations=2); d = np.where(ok, d, np.nan); lim = _limit(d, old, res, rule)
    f = nd.median_filter(np.nan_to_num(d).astype("float32"), 3); big = ok & (np.abs(f) > lim); keep = np.zeros(big.shape, bool); eight = np.ones((3, 3))
    for side in (big & (f < 0), big & (f > 0)):
        lab, n = nd.label(nd.binary_opening(side, eight), eight); size = np.bincount(lab.ravel(), minlength=n + 1) * res * res; size[0] = 0; keep |= (size >= rule["min_patch_m2"])[lab]
    return np.where(keep, f, 0).astype("float32")


def cells(f, old, new, res, rule, paved, stream):
    """One row per changed cell: row, column, change, 2010 elevation, slope of the ground around it, whether paving or a mapped stream is close, how many times the
    usual difference the change is, the roughness of the smoother survey, and the roughness of the survey with the higher ground."""
    r, c = np.nonzero(f); a, b = _rough(old), _rough(new); gy, gx = np.gradient(nd.gaussian_filter(_filled(old), 10 / res), res); near = lambda a, m: (nd.distance_transform_edt(~a) * res <= m)[r, c] if a.any() else np.zeros(len(r))
    return np.column_stack([r, c, f[r, c], old[r, c], np.degrees(np.arctan(np.hypot(gx, gy)))[r, c], near(paved, rule["paved_within_m"]), near(stream, rule["stream_within_m"]),
                            (np.abs(f) / np.maximum(_usual(np.where(nd.binary_dilation(f != 0, iterations=2), np.nan, new - old), res, 75), 0.05))[r, c], np.minimum(a, b)[r, c], np.where(f < 0, a, b)[r, c]]).astype("float64")


def sites(q, res, rule):
    """Groups cells no more than link_m apart, whatever block they came from. Returns the site number of each cell (0 = too small to report) and one row per site."""
    if not len(q):
        return np.zeros(0, np.int32), []
    k = max(int(round(rule["link_m"] / res)), 1); a = (q[:, :2] // k).astype(np.int64); a -= a.min(0); grid = np.zeros(a.max(0) + 1, bool); grid[a[:, 0], a[:, 1]] = True
    lab, n = nd.label(grid, np.ones((3, 3))); g = lab[a[:, 0], a[:, 1]]; order = np.argsort(g, kind="stable"); start = np.searchsorted(g[order], np.arange(n + 2)); cell = res * res; rows = []; out = np.zeros(len(q), np.int32)
    for i in range(1, n + 1):
        w = order[start[i]:start[i + 1]]; r, c, dv, z, slope, pav, stm, out_by, rough, bank = q[w].T; lose, gain = dv < 0, dv > 0; cut, fill = -dv[lose].sum() * cell, dv[gain].sum() * cell
        if len(w) * cell < rule["min_site_m2"] or cut + fill < rule["min_site_m3"]:
            continue
        e = np.linalg.eigvalsh(np.cov(np.vstack([c * res, r * res])) + np.eye(2) * cell / 12)
        s = {"cut_m3": cut, "fill_m3": fill, "acres": len(w) * cell / ACRE_M2, "max_cut_m": max(-dv.min(), 0), "max_fill_m": max(dv.max(), 0), "slope_deg": np.median(slope), "drop_m": np.ptp(z), "length_to_width": np.sqrt(e[1] / e[0]),
             "loss_above_gain_m": z[lose].mean() - z[gain].mean() if lose.any() and gain.any() else 0.0, "paved_share": pav.mean(), "stream_share": stm.mean(), "elev_m": np.median(z), "stands_out": np.median(out_by), "rough_m": np.median(rough),
             "bank_rough_m": np.median(bank), "row": r.mean(), "col": c.mean()}
        s = {a: float(b) for a, b in s.items()}; s["kind"] = _kind(s, rule); rows.append(s); out[w] = len(rows)
    return out, rows


# ---------------------------------------------------------------------------
# One block of the Basin at a time
# ---------------------------------------------------------------------------

def _pair(j, margin):
    """2010 and 2022 ground on the 2010 cells, with a margin around the block. 1 m cells are averaged to the 2010 cell size."""
    b, res = j["bounds"], j["res"]; big = (b[0] - margin, b[1] - margin, b[2] + margin, b[3] + margin); old = _window(j["old"], big)
    ds = gdal.Warp("", str(j["new"]), format="MEM", outputBounds=big, xRes=res, yRes=res, resampleAlg="average", dstNodata=-9999, outputType=gdal.GDT_Float32)
    new = ds.GetRasterBand(1).ReadAsArray().astype("float64"); new[new == -9999] = np.nan
    return old, new, big


def block_offsets(job):
    """job: id, bounds, old, new, res. The survey offset in each 250 m square of the block, as rows for offset_map."""
    def work(j):
        old, new, b = _pair(j, 0); res = j["res"]; k = int(SQUARE_M / res); out = []
        for r in range(0, old.shape[0], k):
            for c in range(0, old.shape[1], k):
                a, z = old[r:r + k, c:c + k], new[r:r + k, c:c + k]; ok = np.isfinite(a) & np.isfinite(z)
                if ok.sum() < 0.5 * k * k:
                    continue
                gy, gx = np.gradient(_filled(a), res); grip = float(np.sqrt(max(np.linalg.eigvalsh(np.cov(gx[ok], gy[ok]))[0], 0))); out.append((b[0] + (c + k / 2) * res, b[3] - (r + k / 2) * res, *fit_shift(a, z, res), grip))
        return {"status": "ok", "squares": out}
    return _pool_job(work, job)


def change_block(job):
    """job: id, bounds, old, new, res, epsg, offsets (from offset_map), rule, skip, paved, streams, corner, out (raster), cells (npz). The raster holds 2022 minus 2010 with the offset taken out."""
    def work(j):
        if _newer(j["out"], [j["old"], j["new"], j["skip"], j["paved"]]) and _newer(j["cells"], [j["old"]]):
            return {"status": "skipped"}
        res, m = j["res"], 200; old, new, big = _pair(j, m); new = align_parts(old, new, big, j["offsets"], res); k = int(round(m / res)); core = (slice(k, -k), slice(k, -k)); none = np.zeros(old.shape, bool)
        skip = nd.binary_dilation(_mask(j["skip"], big, res, j["epsg"]), iterations=2) if j["skip"] else none; paved = _mask(j["paved"], big, res, j["epsg"]) if j["paved"] else none
        streams = rio.rasterize(rio.fetch_geoms_in(j["streams"], big), old.shape, big[0], big[3], res, j["epsg"]) if j["streams"] else none
        f = changed(old, new, res, j["rule"], skip); q = cells(f, old, new, res, j["rule"], paved, streams); q = q[(q[:, 0] >= k) & (q[:, 0] < old.shape[0] - k) & (q[:, 1] >= k) & (q[:, 1] < old.shape[1] - k)]
        d = (new - old)[core]; rio.write_tif(j["out"], np.where(np.isfinite(d), d, -9999), j["bounds"][0], j["bounds"][3], res, j["epsg"], -9999)
        q[:, 0] += round((j["corner"][1] - big[3]) / res); q[:, 1] += round((big[0] - j["corner"][0]) / res); np.savez_compressed(j["cells"], q=q.astype("float32"))
        return {"status": "ok", "cells": len(q)}
    return _pool_job(work, job)


def site_brush(job):
    """job: id, chm, x, y (centers of the changed cells), res, low, high. The part of the place where the 2022 vegetation is between low and high meters tall."""
    def work(j):
        x, y, h = np.asarray(j["x"]), np.asarray(j["y"]), j["res"] / 2; b = (np.floor(x.min() - h), np.floor(y.min() - h), np.ceil(x.max() + h), np.ceil(y.max() + h)); a = _window(j["chm"], b)
        v = np.concatenate([a[np.clip((b[3] - y - dy).astype(int), 0, a.shape[0] - 1), np.clip((x + dx - b[0]).astype(int), 0, a.shape[1] - 1)] for dx in (-0.5, 0.5) for dy in (-0.5, 0.5)]); v = v[np.isfinite(v)]
        return {"status": "ok", "share": float(((v > j["low"]) & (v <= j["high"])).mean()) if len(v) else 0.0}
    return _pool_job(work, job)


SITE_FIELDS = [("site_id", "int"), ("kind", "text"), ("cut_yd3", "float"), ("fill_yd3", "float"), ("net_yd3", "float"), ("acres", "float"), ("max_cut_ft", "float"), ("max_fill_ft", "float"), ("slope_deg", "float"),
               ("drop_ft", "float"), ("length_to_width", "float"), ("paved_pct", "float"), ("stream_pct", "float"), ("brush_pct", "float"), ("times_usual", "float"), ("staff_review", "text")]


def write_sites(ds, name, q, number, rows, corner, res, epsg):
    """Outline and row for each site, largest volume moved first. staff_review is left empty for whoever checks the site. Returns the count."""
    lyr = _layer(ds, name, ogr.wkbMultiPolygon, epsg, SITE_FIELDS); defn = lyr.GetLayerDefn(); order = np.argsort(number, kind="stable"); start = np.searchsorted(number[order], np.arange(len(rows) + 2))
    for n, i in enumerate(sorted(range(len(rows)), key=lambda i: -(rows[i]["cut_m3"] + rows[i]["fill_m3"])), 1):
        s = rows[i]; w = order[start[i + 1]:start[i + 2]]; r, c = q[w, 0].astype(int), q[w, 1].astype(int); r0, c0 = r.min() - 1, c.min() - 1; a = np.zeros((np.ptp(r) + 3, np.ptp(c) + 3), bool); a[r - r0, c - c0] = True
        f = ogr.Feature(defn); f.SetGeometryDirectly(rio.polygonize(a, corner[0] + c0 * res, corner[1] - r0 * res, res, epsg))
        v = {"site_id": n, "kind": s["kind"], "cut_yd3": round(s["cut_m3"] * YD3_PER_M3), "fill_yd3": round(s["fill_m3"] * YD3_PER_M3), "net_yd3": round(s["fill_m3"] * YD3_PER_M3) - round(s["cut_m3"] * YD3_PER_M3), "acres": round(s["acres"], 2),
             "max_cut_ft": round(s["max_cut_m"] * FT_PER_M, 1), "max_fill_ft": round(s["max_fill_m"] * FT_PER_M, 1), "slope_deg": round(s["slope_deg"], 1), "drop_ft": round(s["drop_m"] * FT_PER_M), "length_to_width": round(s["length_to_width"], 1),
             "paved_pct": round(100 * s["paved_share"]), "stream_pct": round(100 * s["stream_share"]), "brush_pct": round(100 * s.get("brush_share", 0)), "times_usual": round(s["stands_out"], 1)}
        for k, x in v.items():
            f.SetField(k, x)
        lyr.CreateFeature(f)
    return len(rows)
