"""
src/fuels.py - canopy fuel layers for fire behavior modeling, from the tile partials of src/lidar.py.

    profile_strips(partials, grid)       return counts per 1 m layer, a strip of rows at a time (bounded memory)
    bulk_density_profile(counts, ...)    returns per layer -> plant area density -> bulk density (kg/m3)
    canopy_fuels(cbd, ...)               canopy bulk density, canopy base height, canopy fuel load
    encode_landfire(...)                 LANDFIRE integer units and caps
    fetch_landfire(url, grid)            clip of a LANDFIRE image service on its own 30 m grid
    compare(lidar, landfire)             agreement statistics

Method: Martin-Ducup et al., Agricultural and Forest Meteorology, S0168192324004544, and its R code
(github.com/oliviermartin7/LidarForFuel, fCBDprofile_fuelmetrics.R). For each 1 m layer, with Ni returns in it and
N returns in or below it:
    NRD = Ni / N                                    (Ni + 1) / (N + 2) when Ni is 0 or equals N
    PAD = -ln(1 - NRD) * cos(scan angle) / (G * omega * d)         m2/m3
    FMA = 1 / (0.51 / WMA + 0.49 / LMA),  WMA = wood density / 500                kg/m2
    CBD = PAD * FMA                                                kg/m3
Differences from the R code: the scan angle comes from the LAS record, not a rebuilt trajectory; the 3 m running mean
is centred and leaves out layers below cbh_min_height_m, so shrubs do not leak into the canopy; and canopy base height follows LANDFIRE (lowest height where bulk density reaches 0.012 kg/m3), searched
from cbh_min_height_m up so shrubs are not read as canopy. The result is a modeled estimate, not a measurement, and
has not been calibrated to Tahoe field plots.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from src.lidar import HIST_BIN_M, N_BINS, N_LOW

LANDFIRE_ORIGIN = (-2362395.0, 3267405.0)      # upper left of the CONUS grid, EPSG 5070, 30 m
LANDFIRE_EPSG = 5070
SCALE = {"cc": 1.0, "ch": 10.0, "cbh": 10.0, "cbd": 100.0}
CAP = {"cc": 100, "ch": 510, "cbh": 100, "cbd": 45}
PER_LAYER = int(round(1 / HIST_BIN_M))


def profile_strips(partials, grid, strip_rows: int = 300):
    """Yield (row0, counts[rows, cols, 1 m layers], cos_mean[rows, cols]). Reads only the partials that touch the strip."""
    _, _, _, nrow, ncol = grid
    index = []
    for p in partials:
        with np.load(p) as d:
            if "n_low" not in d.files:
                raise SystemExit(f"{Path(p).name} was made before the fuel layers existed; rerun the tiles stage")
            index.append((p, int(d["r_off"]), int(d["c_off"]), d["n_all"].shape))
    for r0 in range(0, nrow, strip_rows):
        r1 = min(r0 + strip_rows, nrow)
        half = np.zeros((r1 - r0, ncol, N_BINS), dtype=np.uint32)
        cos = np.zeros((r1 - r0, ncol)); n = np.zeros((r1 - r0, ncol))
        for p, ro, co, (h, w) in index:
            a, b = max(ro, r0), min(ro + h, r1)
            if a >= b:
                continue
            dst = (slice(a - r0, b - r0), slice(co, co + w)); src = slice(a - ro, b - ro)
            with np.load(p) as d:
                half[dst] += d["hist"][src]
                half[dst + (slice(0, N_LOW),)] += d["n_low"][src]
                cos[dst] += d["cos_sum"][src]; n[dst] += d["n_all"][src]
        counts = half.reshape(r1 - r0, ncol, N_BINS // PER_LAYER, PER_LAYER).sum(axis=3)
        yield r0, counts, np.where(n > 0, cos / np.maximum(n, 1), 1.0)


def bulk_density_profile(counts, cos_mean=1.0, lma=0.225, wood_density=400.0, omega=0.77, G=0.5, d=1.0):
    ni = np.asarray(counts, dtype="float64"); n = np.cumsum(ni, axis=-1)
    edge = (ni == 0) | (ni == n)
    nrd = np.where(edge, (ni + 1) / (n + 2), ni / np.maximum(n, 1))
    pad = -np.log(1 - nrd) * np.asarray(cos_mean)[..., None] / (G * omega * d)
    fma = 1 / (0.51 / (wood_density / 500.0) + 0.49 / lma)
    return pad * fma


def canopy_fuels(cbd, height, threshold=0.012, cbh_min_height_m=2, window=3):
    """cbd: [..., 1 m layers]; height: canopy top (m). Layers above the canopy top are empty and are ignored.
    Where no layer reaches the threshold, canopy base height is the canopy top: nothing there can carry a crown fire."""
    nl = cbd.shape[-1]; z = np.arange(nl)
    top = np.where(np.isfinite(height), height, 0)[..., None]
    prof = np.where(z < np.ceil(top), cbd, 0.0)
    pad = window // 2; use = (z >= cbh_min_height_m).astype(float)

    def running(v):
        cs = np.cumsum(np.concatenate([np.zeros(v.shape[:-1] + (pad + 1,)), v, np.zeros(v.shape[:-1] + (pad,))], axis=-1), axis=-1)
        return cs[..., window:] - cs[..., :-window]
    can = np.where(use > 0, running(prof * use) / np.maximum(running(use), 1), 0.0)
    hit = can >= threshold
    cbh = np.where(hit.any(axis=-1), hit.argmax(axis=-1), top[..., 0]).astype(float)
    cfl = np.where(z >= cbh[..., None], np.where(z >= cbh_min_height_m, prof, 0), 0).sum(axis=-1)
    return {"cbd": can.max(axis=-1), "cbh": cbh, "cfl": cfl}


def encode_landfire(name, a):
    """Float layer (NaN = no data, 0 = not forest) to LANDFIRE integers. Forest cells never round down to 0."""
    v = np.round(np.nan_to_num(a) * SCALE[name])
    v = np.where(np.nan_to_num(a) > 0, np.clip(v, 1, CAP[name]), 0)
    return np.where(np.isfinite(a), v, -9999)


def landfire_bounds(bounds, res=30.0):
    """Envelope snapped outward to LANDFIRE cell edges."""
    ox, oy = LANDFIRE_ORIGIN
    return (ox + np.floor((bounds[0] - ox) / res) * res, oy - np.ceil((oy - bounds[1]) / res) * res,
            ox + np.ceil((bounds[2] - ox) / res) * res, oy - np.floor((oy - bounds[3]) / res) * res)


def fetch_landfire(url, bounds, res=30.0):
    """Integer LANDFIRE values for bounds already snapped by landfire_bounds."""
    import requests
    from osgeo import gdal
    nc, nr = int(round((bounds[2] - bounds[0]) / res)), int(round((bounds[3] - bounds[1]) / res))
    r = requests.get(url.rstrip("/") + "/exportImage", timeout=300, params={
        "bbox": ",".join(f"{b:.0f}" for b in bounds), "bboxSR": LANDFIRE_EPSG, "imageSR": LANDFIRE_EPSG, "size": f"{nc},{nr}",
        "format": "tiff", "pixelType": "S16", "interpolation": "RSP_NearestNeighbor", "f": "image"})
    r.raise_for_status()
    if r.content[:2] not in (b"II", b"MM"):
        raise RuntimeError(f"{url} did not return a TIFF: {r.content[:200]!r}")
    gdal.FileFromMemBuffer("/vsimem/lf.tif", r.content)
    ds = gdal.Open("/vsimem/lf.tif"); gt = ds.GetGeoTransform(); a = ds.GetRasterBand(1).ReadAsArray().astype("float64")
    ds = None; gdal.Unlink("/vsimem/lf.tif")
    if a.shape != (nr, nc) or abs(gt[0] - bounds[0]) > 1 or abs(gt[3] - bounds[3]) > 1:
        raise RuntimeError(f"{url} returned a different grid: {a.shape}, origin {gt[0]}, {gt[3]}")
    a[a < 0] = np.nan
    return a


def compare(name, lid, lf, big):
    """Both in LANDFIRE integers with NaN no data. Statistics are over cells both call forest, in physical units."""
    s = SCALE[name]; ok = np.isfinite(lid) & np.isfinite(lf)
    a, b = lid[ok], lf[ok]; both = (a > 0) & (b > 0)
    row = {"layer": name, "cells": int(ok.sum()), "pct_forest_lidar": 100 * (a > 0).mean() if a.size else np.nan,
           "pct_forest_landfire": 100 * (b > 0).mean() if a.size else np.nan,
           "pct_forest_agree": 100 * ((a > 0) == (b > 0)).mean() if a.size else np.nan, "cells_both_forest": int(both.sum())}
    if both.any():
        x, y = a[both] / s, b[both] / s; d = x - y
        row.update(lidar_mean=x.mean(), landfire_mean=y.mean(), bias=d.mean(), mae=np.abs(d).mean(), rmse=np.sqrt((d ** 2).mean()),
                   big_difference=big, pct_big_difference=100 * (np.abs(d) >= big).mean())
    return row