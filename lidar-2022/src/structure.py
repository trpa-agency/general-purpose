"""
src/structure.py - forest structure at 1 m, counted from the lidar returns in each square meter.

    cover        first returns more than 2 m above ground, percent of first returns
    cover5m      the same above 5 m
    midcanopy    returns from 2 to 8 m, percent of returns above 0.5 m (understory share)

    tile_structure(job)   one height-normalized LAZ -> one raster per layer, on the cells of that tile's 1 m canopy height

The definitions are those of the 30 m layers. The 30 m layers are not averages of these: they count every return in the 30 m cell once,
and crowns catch more pulses than open ground, so 30 m cover runs a few points higher than the average of its 1 m cells.
There is no 1 m height percentile because it repeats the 1 m canopy height: on tile 10SGJ5504 the 95th percentile was 0.06 m lower at the
median, correlation 0.996. That tile has a median of 27 first returns per cell, and two random halves of its points gave cover values 3.7
points apart on average.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from src import rio
from src.lidar import NOISE_CLASSES, NONVEG_CLASSES, ROOF_CLASS
from src.vegetation import _newer, _pool_job

SHARES = {"cover": ("first_2m", "first"), "cover5m": ("first_5m", "first"), "midcanopy": ("mid", "above_half")}
COUNTS = ("first", "first_2m", "first_5m", "above_half", "mid")


def new_counts(cells):
    return {k: np.zeros(cells, np.int64) for k in COUNTS}


def add_points(n, cell, h, first, band):
    """Add returns to the counts. Heights are already filtered and clipped at 0."""
    for k, m in (("first", first), ("first_2m", first & (h > 2)), ("first_5m", first & (h > 5)),
                 ("above_half", h > 0.5), ("mid", (h >= band[0]) & (h < band[1]))):
        n[k] += np.bincount(cell[m], minlength=len(n[k]))


def add_roofs(n, cell):
    """First returns from roofs: no canopy, but part of the area that cover is a share of."""
    n["first"] += np.bincount(cell, minlength=len(n["first"]))


def percents(n, min_returns):
    """Percent per cell; NaN where fewer than min_returns returns are in the denominator."""
    return {k: np.where(n[whole] >= min_returns, 100 * n[part] / np.maximum(n[whole], 1), np.nan) for k, (part, whole) in SHARES.items()}


def tile_structure(job):
    """job: id, laz, native bounds, epsg_src, epsg, chm (the tile's 1 m canopy height), max_hag, band, min_returns, nodata, out (layer: path)."""
    return _pool_job(_tile, job)


def _tile(j):
    import laspy
    if all(_newer(p, [j["laz"], j["chm"]]) for p in j["out"].values()):
        return {"status": "skipped"}
    chm, (x0, y1, _), _, nod = rio.read_tif(j["chm"]); nr, nc = chm.shape; n = new_counts(nr * nc); tr = rio.Transformer(j["epsg_src"], j["epsg"], j["native"])
    with laspy.open(j["laz"]) as f:
        extra = "HeightAboveGround" in list(f.header.point_format.dimension_names)
        for pts in f.chunk_iterator(5_000_000):
            h = np.asarray(pts["HeightAboveGround"] if extra else pts.z, dtype="float64")
            valid = (h > -1) & (h <= j["max_hag"]); cls, first = np.asarray(pts.classification), np.asarray(pts.return_number) == 1

            def cells(m):
                X, Y = tr.forward(np.asarray(pts.x)[m], np.asarray(pts.y)[m]); r, c = np.floor(y1 - Y).astype(int), np.floor(X - x0).astype(int); ok = (r >= 0) & (r < nr) & (c >= 0) & (c < nc)
                return r[ok] * nc + c[ok], ok
            keep = valid & ~np.isin(cls, NOISE_CLASSES + NONVEG_CLASSES); cell, ok = cells(keep); roof = valid & (cls == ROOF_CLASS) & first
            add_points(n, cell, np.clip(h[keep][ok], 0, None), first[keep][ok], j["band"])
            if roof.any():
                add_roofs(n, cells(roof)[0])
    for k, a in percents(n, j["min_returns"]).items():
        a = a.reshape(nr, nc); a[chm == nod] = np.nan                    # edge cells that belong to the next tile, roofs, and water
        Path(j["out"][k]).parent.mkdir(parents=True, exist_ok=True)
        rio.write_tif(j["out"][k], np.where(np.isfinite(a), np.rint(a), j["nodata"]), x0, y1, 1, j["epsg"], j["nodata"], integer=True)
    return {"status": "ok"}
