"""
src/terrain.py - terrain predictors from the 2022 DTM, on one grid, for the DRI whitebark pine model and anything else.

    terrain_products(dem, res, x0, y1, epsg, water=None)  -> dict of float32 arrays

Inputs are the DTM resampled (cell mean) to `res` and an optional boolean water mask on the same grid. Outputs:
    elev_m           DTM elevation, metres (NAVD88 per the 3DEP delivery; confirm in the pre-flight)
    slope_deg        Horn (1981) 3x3 slope
    slope_pct        the same slope in percent, rise over run x 100
    aspect_deg       downslope azimuth, degrees clockwise from north; -1 on flats (slope under flat_deg)
    northness        cos(aspect); 0 on flats
    eastness         sin(aspect); 0 on flats
    hli              heat load index, McCune and Keon (2002) equation 1, latitude per grid row
    tpi_<r>m         topographic position: elevation minus mean elevation within an annulus out to r metres
    dist_water_m     Euclidean distance to the nearest water cell (only when a water mask is given)

NoData propagates: a cell with any NoData in its 3x3 has NoData slope, aspect, and HLI.
"""
from __future__ import annotations

import numpy as np
from scipy import ndimage

FLAT_DEG = 1.0


def horn_slope_aspect(dem, res):
    """Slope (deg) and aspect (deg clockwise from north, downslope) with Horn's 3x3 weights. Rows run north to south."""
    z = np.where(np.isfinite(dem), dem, np.nan)
    p = np.pad(z, 1, mode="edge")
    a, b, c = p[:-2, :-2], p[:-2, 1:-1], p[:-2, 2:]
    d, f = p[1:-1, :-2], p[1:-1, 2:]
    g, h, i = p[2:, :-2], p[2:, 1:-1], p[2:, 2:]
    dzdx = ((c + 2 * f + i) - (a + 2 * d + g)) / (8 * res)        # +x is east
    dzdy = ((a + 2 * b + c) - (g + 2 * h + i)) / (8 * res)        # +y is north (row 0 is the north edge)
    slope = np.where(np.isfinite(z), np.degrees(np.arctan(np.hypot(dzdx, dzdy))), np.nan)   # the weights skip the centre cell
    aspect = np.degrees(np.arctan2(-dzdx, -dzdy)) % 360.0         # direction of steepest descent
    flat = slope < FLAT_DEG
    aspect = np.where(flat, -1.0, aspect)
    return slope, aspect, flat


def heat_load_index(slope_deg, aspect_deg, lat_deg):
    """
    McCune and Keon (2002) equation 1, slopes capped at 60 degrees, with the folded aspect that makes the
    southwest the warmest exposure: A' = |180 - |aspect - 225||. Coefficients match equation 1
    in spatialEco::hli (checked Dec. 24, 2026); the paper itself was not checked.
    """
    S = np.radians(np.clip(slope_deg, 0, 60))
    asp = np.where(aspect_deg < 0, 0.0, aspect_deg)
    A = np.radians(np.abs(180.0 - np.abs(asp - 225.0)))
    L = np.radians(lat_deg)
    ln_hli = (-1.467 + 1.582 * np.cos(L) * np.cos(S) - 1.5 * np.cos(A) * np.sin(S) * np.sin(L)
              - 0.262 * np.sin(L) * np.sin(S) + 0.607 * np.sin(A) * np.sin(S))
    return np.exp(ln_hli)


def tpi(dem, res, radius_m):
    """Elevation minus the NoData-aware mean in a circular window of radius_m (centre excluded)."""
    r = max(1, int(round(radius_m / res)))
    yy, xx = np.mgrid[-r:r + 1, -r:r + 1]
    k = ((xx ** 2 + yy ** 2) <= r * r).astype(float)
    k[r, r] = 0
    from scipy.signal import fftconvolve                           # windows of thousands of cells: FFT, not direct
    fin = np.isfinite(dem)
    s = fftconvolve(np.where(fin, dem, 0.0), k, mode="same")
    n = np.rint(fftconvolve(fin.astype(float), k, mode="same"))
    with np.errstate(invalid="ignore", divide="ignore"):
        out = dem - s / n
    return np.where(fin & (n > 0.5 * k.sum()), out, np.nan)


def latitude_grid(shape, x0, y1, res, epsg):
    """Latitude of each row at the grid's centre column, as an (nrow, 1) column that broadcasts. Across the
    Basin's 35 km width a UTM row departs from a parallel by well under 0.01 degree, far below what moves HLI."""
    from osgeo import osr
    from src import rio
    nr, nc = shape
    ct = osr.CoordinateTransformation(rio.srs(epsg), rio.srs(4326))
    xs = np.full(nr, x0 + nc * res / 2.0); ys = y1 - (np.arange(nr) + 0.5) * res
    return np.array(ct.TransformPoints(np.column_stack([xs, ys]).tolist()))[:, 1][:, None]


def grid_north_azimuth(shape, x0, y1, res, epsg):
    """True azimuth (degrees) of the grid's up direction at its centre: about -14.7 in EPSG 5070 at Tahoe, +1.9 in UTM 10N."""
    from osgeo import osr
    from src import rio
    ct = osr.CoordinateTransformation(rio.srs(epsg), rio.srs(4326))
    x, y = x0 + shape[1] * res / 2.0, y1 - shape[0] * res / 2.0
    (lon0, lat0, _), (lon1, lat1, _) = ct.TransformPoint(x, y), ct.TransformPoint(x, y + 1000.0)
    return float(np.degrees(np.arctan2((lon1 - lon0) * np.cos(np.radians(lat0)), lat1 - lat0)))


def true_aspect(aspect, shape, x0, y1, res, epsg):
    """Grid aspect to true-north aspect; flats stay -1."""
    return np.where(aspect < 0, -1.0, (aspect + grid_north_azimuth(shape, x0, y1, res, epsg)) % 360.0)


def hierarchical_slope_position(dem, windows=range(27, 2, -4)):
    """
    Topographic position summed over square windows of 27 down to 3 cells, after Murphy, Evans, and Storfer (2010) and
    spatialEco::hsp. Returns (standardized, as_coded). `standardized` adds 100 * (d - mean) / sd at each scale, where d is
    elevation minus the window mean. `as_coded` adds 100 * (d - mean / sd), which is what the R function computes because of
    where its parentheses sit; large windows dominate it. Window means skip NoData (the R code returns NA there) and need
    half the window. High values are ridges, low values are valley bottoms.
    """
    fin = np.isfinite(dem); base = np.nanmean(dem); z = np.where(fin, dem - base, 0.0)
    std = np.zeros(dem.shape); raw = np.zeros(dem.shape)
    for w in windows:
        n = ndimage.uniform_filter(fin.astype(float), w, mode="constant")
        s = ndimage.uniform_filter(z, w, mode="constant")
        with np.errstate(invalid="ignore", divide="ignore"):
            d = np.where(fin & (n >= 0.5), z - s / n, np.nan)
        m, sd = np.nanmean(d), np.nanstd(d)
        std += 100 * (d - m) / sd; raw += 100 * (d - m / sd)
    return std, raw


def coarse_terrain(dem, res, x0, y1, epsg):
    """Terrain set for a 30 m grid, with aspect and heat load corrected to true north."""
    slope, aspect, _ = horn_slope_aspect(dem, res)
    aspect = true_aspect(aspect, dem.shape, x0, y1, res, epsg)
    std, raw = hierarchical_slope_position(dem)
    bad = ~np.isfinite(slope) | ~np.isfinite(dem)
    out = {"elev_m": dem, "slope_deg": slope, "aspect_deg": aspect,
           "hli": heat_load_index(slope, aspect, latitude_grid(dem.shape, x0, y1, res, epsg)), "hsp_standardized": std, "hsp_as_coded": raw}
    return {k: (v if k == "elev_m" else np.where(bad, np.nan, v)) for k, v in out.items()}


def terrain_products(dem, res, x0, y1, epsg, water=None, tpi_radii_m=(150, 500)):
    dem = np.where(np.isfinite(dem), dem, np.nan).astype("float64")
    slope, aspect, flat = horn_slope_aspect(dem, res)
    a = np.radians(np.where(flat, 0.0, aspect))
    out = {
        "elev_m": dem,
        "slope_deg": slope,
        "slope_pct": 100 * np.tan(np.radians(slope)),
        "aspect_deg": aspect,
        "northness": np.where(flat, 0.0, np.cos(a)),
        "eastness": np.where(flat, 0.0, np.sin(a)),
        "hli": heat_load_index(slope, aspect, latitude_grid(dem.shape, x0, y1, res, epsg)),
    }
    for r in tpi_radii_m:
        out[f"tpi_{int(r)}m"] = tpi(dem, res, r)
    bad = ~np.isfinite(slope)
    for k in ("slope_deg", "slope_pct", "aspect_deg", "northness", "eastness", "hli"):
        out[k] = np.where(bad, np.nan, out[k])
    if water is not None and water.any():
        out["dist_water_m"] = np.where(np.isfinite(dem), ndimage.distance_transform_edt(~water) * res, np.nan)
    return {k: v.astype("float32") for k, v in out.items()}
