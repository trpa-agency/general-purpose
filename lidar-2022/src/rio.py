"""
src/rio.py - raster, CRS, and AOI helpers on GDAL/OGR/OSR only.

ArcGIS Pro's arcgispro-py3 ships GDAL (osgeo) but not rasterio, pyproj, or geopandas. Everything
the server run needs goes through this module so the only extra install on the server is laspy.

    epsg_of(crs)                         "EPSG:26910" or 26910 -> 26910
    srs(epsg)                            osr.SpatialReference with traditional x, y axis order
    tile_epsg(laspy_header)              EPSG from the LAS WKT or GeoTIFF key VLR, or None
    Transformer(src, dst, bounds)        fast per-tile point transform (quadratic fit to OSR, checked)
    write_tif(path, arr, x0, y1, res, epsg, nodata)
    read_tif(path) -> (arr, (x0, y1, res), epsg, nodata)
    build_vrt(vrt_path, tif_paths)
    warp(src, dst, epsg, res, bounds, resample, nodata)
    read_aoi(source, epsg, buffer_m) -> ogr.Geometry in epsg
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from osgeo import gdal, ogr, osr

gdal.UseExceptions()
ogr.UseExceptions()
osr.UseExceptions()

GTIFF_OPTS = ["TILED=YES", "COMPRESS=DEFLATE", "PREDICTOR=3", "BIGTIFF=IF_SAFER"]


def epsg_of(crs) -> int:
    return int(str(crs).split(":")[-1])


def _srs_epsg(s: osr.SpatialReference) -> int | None:
    """EPSG of a spatial reference: its own authority code, else what AutoIdentifyEPSG can recognise, else None."""
    for node in ("PROJCS", "GEOGCS", None):
        code = s.GetAuthorityCode(node)
        if code and (node != "GEOGCS" or not s.IsProjected()):
            return int(code)
    try:
        s.AutoIdentifyEPSG()
        code = s.GetAuthorityCode(None)
        if code:
            return int(code)
    except RuntimeError:
        pass
    try:                                        # GeoTIFFs written by some GDAL builds drop the authority node
        for m, conf in s.FindMatches() or []:
            if conf >= 90 and m.GetAuthorityName(None) == "EPSG":
                return int(m.GetAuthorityCode(None))
    except RuntimeError:
        pass
    return None


def srs(epsg: int) -> osr.SpatialReference:
    s = osr.SpatialReference()
    s.ImportFromEPSG(int(epsg))
    s.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return s


def tile_epsg(header) -> int | None:
    """Horizontal EPSG of a LAS tile from its VLRs, without pyproj. Compound CRS resolve to the horizontal part."""
    for v in list(header.vlrs) + list(getattr(header, "evlrs", None) or []):
        wkt = getattr(v, "string", None)
        if wkt:
            s = osr.SpatialReference()
            try:
                s.ImportFromWkt(wkt.strip("\x00"))
            except RuntimeError:
                continue
            if s.IsCompound():
                s.StripVertical()
            code = _srs_epsg(s)
            if code:
                return code
        keys = getattr(v, "geo_keys", None)
        if keys:
            for k in keys:
                if getattr(k, "id", None) == 3072 and k.value_offset not in (0, 32767):   # ProjectedCSTypeGeoKey
                    return int(k.value_offset)
    return None


class Transformer:
    """
    Point transform from the tile's CRS to the working CRS. Across one tile (a few km at most) a UTM zone
    change is a smooth, nearly rigid map, so a quadratic fitted to an 11 x 11 grid of exact OSR transforms
    reproduces OSR to well under a millimetre and runs at numpy speed on 40 M points. The fit residual is
    measured on a separate check grid and the class falls back to exact OSR, in chunks, if it exceeds
    max_err_m. `inverse` is fitted the same way so output pixels can be tested against the native footprint.
    """

    def __init__(self, src_epsg: int, dst_epsg: int, bounds, max_err_m: float = 0.005):
        self.identity = int(src_epsg) == int(dst_epsg)
        self.src_epsg, self.dst_epsg = int(src_epsg), int(dst_epsg)
        self.max_err_m = max_err_m
        if self.identity:
            self.fit_err_m = 0.0
            return
        self._ct = osr.CoordinateTransformation(srs(src_epsg), srs(dst_epsg))
        self._ct_inv = osr.CoordinateTransformation(srs(dst_epsg), srs(src_epsg))
        xmin, ymin, xmax, ymax = bounds
        self._fwd, e1 = self._fit(self._ct, xmin, ymin, xmax, ymax)
        dxmin, dymin, dxmax, dymax = self.bounds_dst(bounds, pad=0)
        self._inv, e2 = self._fit(self._ct_inv, dxmin, dymin, dxmax, dymax)
        self.fit_err_m = max(e1, e2)
        self.exact = self.fit_err_m > max_err_m

    @staticmethod
    def _design(x, y, cx, cy):
        u, v = x - cx, y - cy
        return np.column_stack([np.ones_like(u), u, v, u * u, u * v, v * v])

    def _fit(self, ct, xmin, ymin, xmax, ymax):
        cx, cy = (xmin + xmax) / 2, (ymin + ymax) / 2
        gx, gy = np.meshgrid(np.linspace(xmin, xmax, 11), np.linspace(ymin, ymax, 11))
        p = np.array(ct.TransformPoints(np.column_stack([gx.ravel(), gy.ravel()]).tolist()))[:, :2]
        A = self._design(gx.ravel(), gy.ravel(), cx, cy)
        coef, *_ = np.linalg.lstsq(A, p, rcond=None)
        hx, hy = np.meshgrid(np.linspace(xmin, xmax, 7) + (xmax - xmin) / 14, np.linspace(ymin, ymax, 7) + (ymax - ymin) / 14)
        q = np.array(ct.TransformPoints(np.column_stack([hx.ravel(), hy.ravel()]).tolist()))[:, :2]
        err = np.abs(self._design(hx.ravel(), hy.ravel(), cx, cy) @ coef - q).max()
        return (coef, cx, cy), float(err)

    def _apply(self, model, ct, x, y):
        if self.exact:
            out_x = np.empty(len(x)); out_y = np.empty(len(y))
            for s in range(0, len(x), 1_000_000):
                p = np.array(ct.TransformPoints(np.column_stack([x[s:s + 1_000_000], y[s:s + 1_000_000]]).tolist()))
                out_x[s:s + 1_000_000], out_y[s:s + 1_000_000] = p[:, 0], p[:, 1]
            return out_x, out_y
        coef, cx, cy = model
        out_x = np.empty(len(x)); out_y = np.empty(len(y))
        for s in range(0, len(x), 5_000_000):              # bounded temporaries on 40 M point tiles
            u = x[s:s + 5_000_000] - cx; v = y[s:s + 5_000_000] - cy
            uu, uv, vv = u * u, u * v, v * v
            for out, k in ((out_x, 0), (out_y, 1)):
                c = coef[:, k]
                out[s:s + 5_000_000] = c[0] + c[1] * u + c[2] * v + c[3] * uu + c[4] * uv + c[5] * vv
        return out_x, out_y

    def forward(self, x, y):
        if self.identity:
            return np.asarray(x, dtype=float), np.asarray(y, dtype=float)
        return self._apply(self._fwd, self._ct, np.asarray(x, dtype=float), np.asarray(y, dtype=float))

    def inverse(self, x, y):
        if self.identity:
            return np.asarray(x, dtype=float), np.asarray(y, dtype=float)
        return self._apply(self._inv, self._ct_inv, np.asarray(x, dtype=float), np.asarray(y, dtype=float))

    def bounds_dst(self, bounds, pad: float = 1.0):
        """Envelope of the tile in the working CRS, from a densified outline, snapped outward to whole metres."""
        xmin, ymin, xmax, ymax = bounds
        t = np.linspace(0, 1, 21)
        ox = np.concatenate([xmin + t * (xmax - xmin), np.full(21, xmax), xmax - t * (xmax - xmin), np.full(21, xmin)])
        oy = np.concatenate([np.full(21, ymin), ymin + t * (ymax - ymin), np.full(21, ymax), ymax - t * (ymax - ymin)])
        if self.identity:
            X, Y = ox, oy
        else:
            p = np.array(self._ct.TransformPoints(np.column_stack([ox, oy]).tolist()))
            X, Y = p[:, 0], p[:, 1]
        return (np.floor(X.min() - pad), np.floor(Y.min() - pad), np.ceil(X.max() + pad), np.ceil(Y.max() + pad))


def write_tif(path, arr, x0, y1, res, epsg, nodata, integer=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    arr = np.asarray(arr, dtype="int16" if integer else "float32")
    opts = [o if not integer else o.replace("PREDICTOR=3", "PREDICTOR=2") for o in GTIFF_OPTS]
    tmp = path.with_name(path.stem + ".tmp.tif")
    ds = gdal.GetDriverByName("GTiff").Create(str(tmp), arr.shape[1], arr.shape[0], 1, gdal.GDT_Int16 if integer else gdal.GDT_Float32, options=opts)
    ds.SetGeoTransform((float(x0), float(res), 0.0, float(y1), 0.0, -float(res)))
    ds.SetProjection(srs(epsg).ExportToWkt())
    b = ds.GetRasterBand(1)
    b.SetNoDataValue(float(nodata))
    b.WriteArray(arr)
    b.FlushCache()
    ds = None
    tmp.replace(path)


def read_tif(path):
    ds = gdal.Open(str(path))
    gt = ds.GetGeoTransform()
    b = ds.GetRasterBand(1)
    arr = b.ReadAsArray().astype("float64")
    nod = b.GetNoDataValue()
    s = osr.SpatialReference(wkt=ds.GetProjection())
    ds = None
    return arr, (gt[0], gt[3], gt[1]), _srs_epsg(s), nod


def tif_bounds(path):
    ds = gdal.Open(str(path)); gt = ds.GetGeoTransform()
    return (gt[0], gt[3] + gt[5] * ds.RasterYSize, gt[0] + gt[1] * ds.RasterXSize, gt[3])


def build_vrt(vrt_path, tif_paths):
    tif_paths = sorted(str(p) for p in tif_paths)
    if not tif_paths:
        return None
    Path(vrt_path).parent.mkdir(parents=True, exist_ok=True)
    gdal.BuildVRT(str(vrt_path), tif_paths)       # source nodata is transparent, so tile edges do not overwrite neighbours
    return Path(vrt_path)


def mosaic_cog(tif_paths, dst, nodata=-9999.0, threads=4, resample="AVERAGE"):
    """One compressed, tiled GeoTIFF with overviews (COG layout) from aligned tiles. Cells are copied, not resampled.
    Returns (columns, rows, min, max, mean); the statistics are read from an overview."""
    vrt = build_vrt(Path(dst).with_suffix(".tmp.vrt"), tif_paths)
    try:
        return to_cog(vrt, dst, nodata, threads, resample)
    finally:
        vrt.unlink(missing_ok=True)


def dem_cog(dem, dst, kind, threads=4):
    """Slope in degrees (Horn), slope_pct in percent (rise over run x 100), or hillshade (sun at 315 degrees azimuth, 45 degrees altitude; 1 to 255, 0 is NoData) from a DEM in metres."""
    dst = Path(dst); raw = dst.with_name(dst.stem + ".raw.tif")
    opts = ["TILED=YES", "COMPRESS=ZSTD" if "ZSTD" in gdal.GetDriverByName("GTiff").GetMetadataItem("DMD_CREATIONOPTIONLIST") else "COMPRESS=LZW",
            "BIGTIFF=YES", f"NUM_THREADS={int(threads)}"]
    try:
        gdal.DEMProcessing(str(raw), str(dem), kind.removesuffix("_pct"), computeEdges=True, creationOptions=opts, **({} if kind == "hillshade" else {"slopeFormat": "percent" if kind == "slope_pct" else "degree"}))
        return to_cog(raw, dst, 0 if kind == "hillshade" else -9999.0, threads)
    finally:
        raw.unlink(missing_ok=True)


def to_cog(src, dst, nodata=-9999.0, threads=4, resample="AVERAGE"):
    """resample is for the overviews only. Codes such as flow direction must use NEAREST."""
    dst = Path(dst); dst.parent.mkdir(parents=True, exist_ok=True); tmp = dst.with_name(dst.stem + ".tmp.tif")
    gdal.Translate(str(tmp), str(src), format="COG", noData=nodata,
                   creationOptions=["COMPRESS=DEFLATE", "PREDICTOR=YES", "BIGTIFF=YES", f"NUM_THREADS={int(threads)}", f"RESAMPLING={resample}"])
    ds = gdal.Open(str(tmp)); size = (ds.RasterXSize, ds.RasterYSize); q = ds.GetRasterBand(1).ComputeStatistics(True)
    ds = None
    Path(str(tmp) + ".aux.xml").unlink(missing_ok=True)
    tmp.replace(dst)
    return (*size, *q[:3])


def warp(src, dst, epsg, res, bounds, resample="average", nodata=-9999.0):
    """Resample a raster or VRT onto a grid aligned to `bounds` (xmin, ymin, xmax, ymax) at `res`."""
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    gdal.Warp(str(dst), str(src), dstSRS=f"EPSG:{int(epsg)}", xRes=res, yRes=res, outputBounds=bounds,
              resampleAlg=resample, dstNodata=nodata, outputType=gdal.GDT_Float32, creationOptions=GTIFF_OPTS, multithread=True)
    return Path(dst)


def fetch_geoms(source: str, epsg: int, where: str = "1=1") -> list:
    """Every geometry in a file (gpkg, shp, geojson) or an ArcGIS REST layer (paged), as OGR geometries in `epsg`."""
    target = srs(epsg)
    if str(source).lower().startswith("http"):
        import requests
        base = source.rstrip("/")
        page = int(requests.get(base, params={"f": "json"}, timeout=60).json().get("maxRecordCount", 1000))
        geoms, offset = [], 0
        while True:
            r = requests.get(base + "/query", params={"where": where, "outFields": "", "outSR": int(epsg), "f": "geojson",
                                                      "returnGeometry": "true", "resultOffset": offset,
                                                      "resultRecordCount": page}, timeout=300)
            r.raise_for_status()
            feats = r.json().get("features", [])
            geoms += [ogr.CreateGeometryFromJson(json.dumps(f["geometry"])) for f in feats if f.get("geometry")]
            offset += len(feats)
            if len(feats) < page:
                break
        for g in geoms:
            g.AssignSpatialReference(target)
        return geoms
    ds = ogr.Open(str(source))
    lyr = ds.GetLayer(0)
    if where and where != "1=1":
        lyr.SetAttributeFilter(where)
    src_srs = lyr.GetSpatialRef()
    ct = None
    if src_srs is not None:
        src_srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        if not src_srs.IsSame(target):
            ct = osr.CoordinateTransformation(src_srs, target)
    geoms = []
    for f in lyr:
        g = f.GetGeometryRef()
        if g is None:
            continue
        g = g.Clone()
        if ct is not None:
            g.Transform(ct)
        g.AssignSpatialReference(target)
        geoms.append(g)
    ds = None
    return geoms


def fetch_geoms_in(path, bounds) -> list:
    """The shapes of a file that touch bounds, in the file's own CRS."""
    ds = ogr.Open(str(path)); lyr = ds.GetLayer(0); lyr.SetSpatialFilterRect(*bounds)
    return [f.GetGeometryRef().Clone() for f in lyr]


def polygonize(mask, x0, y1, res, epsg):
    """One multipolygon around the True cells of a small grid."""
    ds = gdal.GetDriverByName("MEM").Create("", mask.shape[1], mask.shape[0], 1, gdal.GDT_Byte); ds.SetGeoTransform((float(x0), float(res), 0.0, float(y1), 0.0, -float(res))); band = ds.GetRasterBand(1); band.WriteArray(mask.astype("uint8"))
    mem = ogr.GetDriverByName("Memory").CreateDataSource(""); lyr = mem.CreateLayer("p", srs(epsg), ogr.wkbPolygon); gdal.Polygonize(band, band, lyr, -1); out = ogr.Geometry(ogr.wkbMultiPolygon)
    for f in lyr:
        out.AddGeometry(f.GetGeometryRef())
    return out


def read_aoi(source: str, epsg: int, buffer_m: float = 0.0, where: str = "1=1") -> ogr.Geometry:
    """Union of every polygon in a file or an ArcGIS REST layer, in `epsg`, buffered by buffer_m."""
    geoms = fetch_geoms(source, epsg, where)
    if not geoms:
        raise ValueError(f"AOI {source} has no geometry")
    u = geoms[0]
    for g in geoms[1:]:
        u = u.Union(g)
    u.AssignSpatialReference(srs(epsg))
    return u.Buffer(buffer_m) if buffer_m else u


def rasterize(geoms: list, shape, x0, y1, res, epsg, all_touched: bool = True) -> np.ndarray:
    """Burn polygons and lines into a boolean grid (in memory)."""
    nr, nc = shape
    ds = gdal.GetDriverByName("MEM").Create("", nc, nr, 1, gdal.GDT_Byte)
    ds.SetGeoTransform((float(x0), float(res), 0.0, float(y1), 0.0, -float(res)))
    ds.SetProjection(srs(epsg).ExportToWkt())
    mem = ogr.GetDriverByName("Memory").CreateDataSource("")
    lyr = mem.CreateLayer("g", srs(epsg))
    for g in geoms:
        f = ogr.Feature(lyr.GetLayerDefn()); f.SetGeometry(g); lyr.CreateFeature(f)
    gdal.RasterizeLayer(ds, [1], lyr, burn_values=[1], options=["ALL_TOUCHED=TRUE"] if all_touched else [])
    out = ds.GetRasterBand(1).ReadAsArray().astype(bool)
    ds = None; mem = None
    return out


def box(xmin, ymin, xmax, ymax) -> ogr.Geometry:
    ring = ogr.Geometry(ogr.wkbLinearRing)
    for x, y in [(xmin, ymin), (xmax, ymin), (xmax, ymax), (xmin, ymax), (xmin, ymin)]:
        ring.AddPoint_2D(float(x), float(y))
    p = ogr.Geometry(ogr.wkbPolygon)
    p.AddGeometry(ring)
    return p
