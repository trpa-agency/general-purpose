"""
src/roofs.py - finds building returns, which USGS left unclassified, so roofs do not count as canopy.

    RoofReturns(bounds, rule, polygons, epsg)   add every return of a tile, then find() says which ones are building
    any_in(polygons, bounds)                    True when a mapped building touches the tile

A roof stops every pulse, so its lowest last return is well above ground and nearly level with its neighbors'. A crown lets some pulses through.
Patches like that are roofs where a building is mapped. Elsewhere a patch also has to be large, low, and made of single returns.
A return is building when it is within grow_m of a roof patch, or on a mapped footprint where a roof was found, and no more than above_m higher than
the roof. Crowns over a roof are higher than that and stay. A mapped building that is gone, or fully hidden by trees, marks nothing.

Checked Dec. 29, 2026. In South Lake Tahoe (10SGJ5910) 94 percent of the marked first returns were single returns, against 31 percent for trees. The returns
left on mapped buildings were 35 percent single, so nearly all are trees. The same settings gave 95, 36, and 48 percent in Tahoe City (10SGJ4639).
"""
from __future__ import annotations

import numpy as np
from osgeo import ogr
from scipy import ndimage as nd

from src.vegetation import _mask

FILL_M = 1.5             # a cell with no last return takes its neighbor's height this far away; farther is open water or a gap in the data
FOOTPRINT_EDGE_M = 1.0   # eaves, and small offsets between the map and the points
FOOTPRINT_REACH_M = 4.0  # on a footprint, a roof found this close speaks for the rest
WINDOW_M = 2.5           # roughness window, and the narrowest roof kept
LOWEST_M = 1.0           # lower returns are never marked


def any_in(polygons, bounds) -> bool:
    ds = ogr.Open(str(polygons)); lyr = ds.GetLayer(0); lyr.SetSpatialFilterRect(*bounds)
    return lyr.GetFeatureCount() > 0


class RoofReturns:
    """Add every return first, in any number of pieces, then call find. Heights that are NaN are ignored."""

    def __init__(self, bounds, rule, polygons, epsg, max_hag=80):
        self.rule, self.res, self.max_hag = rule, float(rule["cell_m"]), max_hag; self.x0, self.y1 = bounds[0], bounds[3]
        self.mapped = _mask(polygons, bounds, self.res, epsg); self.shape = self.mapped.shape; n = self.mapped.size
        self.low = np.full(n, np.inf, "float32"); self.high_n = np.zeros(n, np.int64); self.high_single = np.zeros(n, np.int64); self.limit = None

    def _cell(self, x, y):
        r, c = (np.clip(np.floor(v / self.res).astype(np.int64), 0, n - 1) for v, n in zip((self.y1 - y, x - self.x0), self.shape))
        return r * self.shape[1] + c

    def _ok(self, h):
        return np.flatnonzero((h > -1) & (h <= self.max_hag))

    def add(self, x, y, h, return_number, number_of_returns):
        i = self._ok(h); cell, h, rn, nr = self._cell(x[i], y[i]), h[i], return_number[i], number_of_returns[i]; n = self.low.size
        m = rn == nr; np.minimum.at(self.low, cell[m], h[m].astype("float32"))
        m = h > self.rule["min_height_m"]; self.high_n += np.bincount(cell[m], minlength=n); self.high_single += np.bincount(cell[m & (nr == 1)], minlength=n)

    def _patches(self, top):
        """Cells on a roof."""
        R = self.rule; k = int(round(WINDOW_M / self.res)) | 1; mean = nd.uniform_filter(top, k); rough = np.sqrt(np.maximum(nd.uniform_filter(top ** 2, k) - mean ** 2, 0))
        lab, n = nd.label(nd.binary_opening((top > R["min_height_m"]) & (rough < R["max_rough_m"]), np.ones((k, k))))
        if not n:
            return np.zeros(self.shape, bool)
        total = lambda a: np.bincount(lab.ravel(), np.asarray(a, "float64").ravel(), n + 1)
        size = total(np.ones(self.shape)); mapped = total(self._grown(self.mapped, FOOTPRINT_EDGE_M)) / size >= 0.3; u = R["unmapped"]
        other = (size * self.res ** 2 >= u["min_m2"]) & (total(self.high_single) >= u["min_single"] * np.maximum(total(self.high_n), 1)) & (total(top) / size < u["max_height_m"])
        keep = mapped | other; keep[0] = False
        return keep[lab]

    def _grown(self, a, meters):
        return nd.binary_dilation(a, iterations=max(int(round(meters / self.res)), 1))

    def _decide(self):
        """The height under which a return counts as building, per cell."""
        low = self.low.reshape(self.shape).astype("float64"); have = np.isfinite(low); self.limit = np.full(self.low.size, -np.inf, "float32"); self.low = None
        if not have.any():
            return
        far, near = nd.distance_transform_edt(~have, return_indices=True); top = np.where(far * self.res <= FILL_M, low[tuple(near)], 0); roof = self._patches(top)
        if not roof.any():
            return
        lab, n = nd.label(self.mapped); seen = np.bincount(lab.ravel(), roof.ravel(), n + 1) / np.maximum(np.bincount(lab.ravel(), minlength=n + 1), 1); seen[0] = 0
        away, near = nd.distance_transform_edt(~roof, return_indices=True); away = away * self.res
        zone = (away <= self.rule["grow_m"]) | (self._grown((seen >= self.rule["min_seen"])[lab], FOOTPRINT_EDGE_M) & (away <= FOOTPRINT_REACH_M))
        self.limit = np.where(zone, top[tuple(near)] + self.rule["above_m"], -np.inf).astype("float32").ravel()

    def find(self, x, y, h):
        if self.limit is None:
            self._decide()
        out = np.zeros(len(x), bool); i = self._ok(h); out[i] = (h[i] > LOWEST_M) & (h[i] <= self.limit[self._cell(x[i], y[i])])
        return out
