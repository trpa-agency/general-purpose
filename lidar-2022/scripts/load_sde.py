"""Load the Basin-wide 1 m rasters into the sde_imagery geodatabase, check them, and write their metadata.

    python scripts\\load_sde.py                                       dry run: checks everything, writes nothing
    python scripts\\load_sde.py --load --connection C:\\...\\x.sde      load the rasters listed under sde_load in config.yaml
    python scripts\\load_sde.py --load --connection C:\\...\\x.sde --only SlopePercent_LiDAR_2022_1M

It only ever creates new rasters. If a name is already taken it stops there and never overwrites or deletes the raster.
Rasters already loaded and verified are skipped, so rerun the same command after a failure.
A local file geodatabase also works as the connection, for a rehearsal.
"""
import argparse
import datetime as dt      # not `from datetime import datetime`: importing arcpy overwrites that name in a running script
import os
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "scripts"))
os.chdir(ROOT)

from src.io import load_config, get_logger


def target_info(conn: str) -> dict:
    """Database, user, and free space behind a connection, read only. A file geodatabase returns database None."""
    import arcpy
    if conn.lower().endswith(".gdb"):
        return {"database": None, "user": None}
    c = arcpy.ArcSDESQLExecute(conn)
    db, login, user = c.execute("select db_name(), suser_sname(), user_name()")[0]
    info = {"database": db, "login": login, "user": user, "can_create": bool(c.execute("select has_perms_by_name(db_name(),'DATABASE','CREATE TABLE')"))}
    try:
        size, used = c.execute("select sum(cast(size as bigint))/128, sum(cast(fileproperty(name,'SpaceUsed') as bigint))/128 from sys.database_files where type=0")[0]
        disk = c.execute("select min(v.available_bytes)/1048576 from sys.database_files f cross apply sys.dm_os_volume_stats(db_id(),f.file_id) v where f.type=0")
        info["free_gb"] = (size - used + int(disk)) / 1024
    except Exception:                                    # needs a server permission some logins lack
        info["free_gb"] = None
    return info


def check_target(conn: str, S: dict, log, what: str) -> tuple:
    """Log what the connection opens. Returns (target_info, problems that must be fixed before loading)."""
    import arcpy
    if not arcpy.Exists(conn):
        raise SystemExit(f"Cannot open {conn}")
    t = target_info(conn); problems = []
    if t["database"] is None:
        log.info(f"Target: {conn} (local file geodatabase, a rehearsal)"); return t, problems
    log.info(f"Target: database {t['database']}, signed in as {t['login']}, database user {t['user']}, "
             + (f"about {t['free_gb']:,.0f} GB free" if t["free_gb"] else "free space not visible to this login"))
    if t["database"].lower() != S["database"].lower():
        problems.append(f"this connection opens {t['database']}, not {S['database']}")
    if t["user"].lower() != S["owner"].lower():
        problems.append(f"{what} would belong to {t['user'].upper()}, but the ones already there belong to {S['owner'].upper()}; connect as {S['owner']}")
    if not t["can_create"]:
        problems.append(f"this login cannot create {what}")
    return t, problems


def facts(path: str) -> dict:
    import arcpy
    d = arcpy.Describe(path); e = d.extent
    return {"columns": d.width, "rows": d.height, "cell": round(d.meanCellWidth, 6), "type": d.pixelType, "epsg": d.spatialReference.factoryCode,
            "left": round(e.XMin, 3), "top": round(e.YMax, 3)}


def same_cells(src: str, dst: str, blocks: int = 24, size: int = 256, seed: int = 1) -> tuple:
    """Compare random blocks cell by cell. Returns (cells with data compared, cells that differ)."""
    import arcpy
    f = facts(src); rng = np.random.default_rng(seed); n = bad = tries = done = 0
    src, dst = arcpy.Raster(src), arcpy.Raster(dst)      # open each once; reading by path reopens it for every block
    bottom = f["top"] - f["rows"] * f["cell"]; w, h = min(size, f["columns"]), min(size, f["rows"]); nod = 0 if f["type"] == "U8" else -32768      # 0 is a real value in every raster but the hillshade
    while done < blocks and tries < blocks * 15:         # blocks with no data in the source do not count
        tries += 1
        c, r = int(rng.integers(0, f["columns"] - w + 1)), int(rng.integers(0, f["rows"] - h + 1))
        at = arcpy.Point(f["left"] + c * f["cell"], bottom + r * f["cell"])
        a = arcpy.RasterToNumPyArray(src, at, w, h, nod)
        if not (a != nod).any():
            continue
        b = arcpy.RasterToNumPyArray(dst, at, w, h, nod); done += 1
        n += int((a != nod).sum()); bad += a.size if a.shape != b.shape else int((a != b).sum())
    return n, bad


def has_statistics(path: str) -> bool:
    import arcpy
    try:
        return np.isfinite(float(arcpy.management.GetRasterProperties(path, "MEAN")[0]))
    except (arcpy.ExecuteError, ValueError):
        return False


def check(src: str, dst: str) -> str:
    """Empty when the loaded raster matches its source, otherwise what is wrong."""
    a, b = facts(src), facts(dst); off = [f"{k} {a[k]} became {b[k]}" for k in a if a[k] != b[k]]
    if off:
        return "; ".join(off)
    n, bad = same_cells(src, dst)
    return "" if n and not bad else f"{bad:,} of {n:,} sampled cells differ" if n else "no cells with data were found to compare"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--load", action="store_true"); ap.add_argument("--connection"); ap.add_argument("--only", action="append")
    ap.add_argument("--source", help="folder with the rasters (default: basin_1m in the products folder)")
    args = ap.parse_args(argv); log = get_logger("load_sde"); cfg = load_config(); S = cfg["sde_load"]; pub = Path(cfg["server"]["out_root"])
    src_dir = Path(args.source or pub / "basin_1m"); conn = args.connection or S["read_connection"]
    if args.load and not args.connection:
        raise SystemExit("--load needs --connection: the .sde file you load with. The saved ones in F:\\GIS\\DB_CONNECT are for reading.")
    log.info("Loading ArcGIS (a minute or so)"); import arcpy
    import write_metadata as wm
    M = load_config("metadata.yaml")

    # 1. the database
    t, problems = check_target(conn, S, log, "rasters"); local = t["database"] is None

    # 2. the rasters
    arcpy.env.workspace = conn; taken = {r.split(".")[-1].upper(): r for r in arcpy.ListRasters() or []}
    jobs, need = [], 0.0; newest = pub / "run_records" / "selected_tiles.csv"
    for r in S["rasters"]:
        folder = r.get("folder", "basin_1m"); p = (src_dir if folder == "basin_1m" or args.source else pub / folder) / r["source"]; name = r["name"]
        if args.only and name.lower() not in {o.lower() for o in args.only}:
            continue
        if not r.get("load", True):
            log.info(f"skip  {r['source']}: {r['why']}"); continue
        if not p.exists():
            if folder != "basin_1m":                      # made after the main set, so it does not hold up the rest
                log.info(f"skip  {r['source']}: not made yet"); continue
            problems.append(f"{p} is missing"); continue
        wm.describe(M, folder, p.stem)                    # stops here if the raster has no metadata text
        if not args.source and newest.exists() and p.stat().st_mtime < newest.stat().st_mtime:
            problems.append(f"{p.name} is older than the last tile run; run basin1m, structure1m, and publish first")
        f = facts(str(p)); gb = p.stat().st_size / 1e9; need += gb
        log.info(f"ready {r['source']} -> {name}: {f['columns']:,} x {f['rows']:,} cells, {f['type']}, EPSG {f['epsg']}, {gb:.1f} GB, made {dt.datetime.fromtimestamp(p.stat().st_mtime):%b %d %H:%M}"
                 + (f" (name exists as {taken[name.upper()]})" if name.upper() in taken else ""))
        if f["epsg"] != 26910:
            problems.append(f"{p.name} is EPSG {f['epsg']}, expected 26910")
        jobs.append((p, name, folder, r.get("pyramid", "BILINEAR")))
    if not local and t["free_gb"] and need * 2 > t["free_gb"]:
        problems.append(f"needs up to {need * 2:,.0f} GB and {t['free_gb']:,.0f} GB is free")
    for b in problems:
        log.warning(f"PROBLEM  {b}")
    if not args.load:
        log.info(f"Dry run finished: {len(jobs)} rasters, {need:.1f} GB, {len(problems)} problem(s). Nothing was written."); return
    if problems:
        raise SystemExit("Fix the problems above, then run it again. Nothing was written.")
    if not jobs:
        raise SystemExit("Nothing to load")

    # 3. load, check, describe
    arcpy.env.compression = S["compression"]; arcpy.env.overwriteOutput = False
    arcpy.env.rasterStatistics = "STATISTICS 1 1"
    details = wm.run_details(pub); bad = []
    for p, name, folder, how in jobs:
        arcpy.env.pyramid = f"PYRAMIDS -1 {how} LZ77 75"          # built during the copy, which is much faster
        dst = taken.get(name.upper()); dst = f"{conn}\\{dst}" if dst else f"{conn}\\{name}"; t0 = time.time(); fresh = name.upper() not in taken; good = False
        try:
            if fresh:
                log.info(f"{name}: copying"); arcpy.management.CopyRaster(str(p), dst)
                log.info(f"{name}: copied in {(time.time() - t0) / 60:.0f} min; checking against the source")
            else:
                log.info(f"{name}: already there; checking against the source")
            wrong = check(str(p), dst)
            if wrong:
                raise IOError(f"does not match its source: {wrong}")
            good = True; log.info(f"{name}: matches the source")
            if not fresh or not has_statistics(dst):     # an earlier load may have stopped partway
                arcpy.management.BuildPyramids(dst, resample_technique=how, skip_existing="SKIP_EXISTING")
                if not has_statistics(dst):
                    arcpy.management.CalculateStatistics(dst)
            wm.apply(dst, wm.build_xml(M, folder, p.stem, dt.datetime.fromtimestamp(p.stat().st_mtime), details))
            for who in S.get("grant_view_to") or []:
                if not local:
                    arcpy.management.ChangePrivileges(dst, who, "GRANT", "AS_IS")
            log.info(f"{name}: loaded, checked, and described in {(time.time() - t0) / 60:.0f} min")
        except Exception as e:
            bad.append(name); log.error(f"{name}: {e}")
            if good:
                log.error(f"{name}: the raster is loaded and correct, but a later step failed. Run the same command again to finish it.")
            elif arcpy.Exists(dst):
                log.error(f"{name}: the raster in the database is unfinished or not this one. Look at it in ArcGIS Pro. If it can go, delete it there, then load again.")
    if bad:
        raise SystemExit(f"{len(bad)} rasters need attention: {bad}")
    log.info(f"All {len(jobs)} rasters are loaded and match their sources")


if __name__ == "__main__":
    main()
