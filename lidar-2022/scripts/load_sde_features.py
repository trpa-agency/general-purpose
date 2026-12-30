"""Load the treetops, tree crowns, and canopy gaps into the vector enterprise geodatabase, check them, and write their metadata.

    python scripts\\load_sde_features.py                                       dry run: checks everything, writes nothing
    python scripts\\load_sde_features.py --load --connection C:\\...\\x.sde      load the feature classes listed under sde_load_features in config.yaml
    python scripts\\load_sde_features.py --load --connection C:\\...\\x.sde --only CanopyGaps_LiDAR_2022

Same rules as load_sde.py: it only creates new feature classes, never overwrites or deletes, and skips what is already loaded and correct.
Tree crowns are by far the largest. If they draw slowly for people, load the other two with --only and keep crowns on F:.
"""
import argparse
import os
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "scripts"))
os.chdir(ROOT)

from src.io import load_config, get_logger


def names_taken(names: list, execute) -> dict:
    """{NAME: owner.name} for the names already used in the database. One query, because listing a large geodatabase takes many minutes."""
    got = execute("select schema_name(schema_id) + '.' + name from sys.objects where type in ('U', 'V') and upper(name) in (" + ", ".join(f"'{n.upper()}'" for n in names) + ")")
    found = [got] if isinstance(got, str) else [r[0] for r in got] if isinstance(got, list) else []
    return {f.split(".")[-1].upper(): f for f in found}


def numbers(path: str) -> dict:
    """What must be the same after loading: count, shape type, coordinate system, and the total of every number column."""
    import arcpy
    d = arcpy.Describe(path); kinds = ("Double", "Single", "Integer", "SmallInteger")
    cols = [f.name for f in d.fields if f.type in kinds and not f.name.lower().startswith("shape") and f.name.lower() not in ("objectid", "fid")]
    total, n = np.zeros(len(cols)), 0
    with arcpy.da.SearchCursor(path, cols) as cur:
        for row in cur:
            n += 1; total += [v or 0 for v in row]
    return {"count": n, "shape": d.shapeType, "epsg": d.spatialReference.factoryCode, **{c.lower(): float(v) for c, v in zip(cols, total)}}


def shapes(path: str, ids: list) -> dict:
    """{id: (x, y, area)} for the features with these ids."""
    import arcpy
    key = next(f.name for f in arcpy.ListFields(path) if f.name.lower() in ("tree_id", "gap_id", "line_id", "site_id"))
    with arcpy.da.SearchCursor(path, [key, "SHAPE@XY", "SHAPE@AREA"], f"{key} IN ({','.join(map(str, ids))})") as cur:
        return {k: (*xy, a) for k, xy, a in cur}


def check(src: str, dst: str, sample: int = 500) -> str:
    """Empty when the loaded feature class matches its source, otherwise what is wrong."""
    a, b = numbers(src), numbers(dst)
    same = lambda u, v: abs(u - v) <= 1e-6 * abs(u) + 0.1 if isinstance(u, float) and isinstance(v, float) else u == v       # totals of rounded decimals
    off = [f"{k} {a[k]} became {b.get(k)}" for k in a if not same(a[k], b.get(k))]
    if off:
        return "; ".join(off)
    if not a["count"]:
        return "the source is empty"
    ids = sorted({int(i) for i in np.random.default_rng(1).integers(1, a["count"] + 1, sample)}); p, q = shapes(src, ids), shapes(dst, ids)
    bad = [i for i in ids if i not in p or i not in q or np.abs(np.subtract(p[i], q[i])).max() > 0.01]
    return f"{len(bad)} of {len(ids)} sampled shapes differ" if bad else ""


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--load", action="store_true"); ap.add_argument("--connection"); ap.add_argument("--only", action="append")
    ap.add_argument("--published", help="products folder (default: server.out_root in config.yaml)")
    args = ap.parse_args(argv); log = get_logger("load_sde_features"); cfg = load_config(); S = cfg["sde_load_features"]
    pub = Path(args.published or cfg["server"]["out_root"]); conn = args.connection or S["read_connection"]
    if args.load and not args.connection:
        raise SystemExit("--load needs --connection: the .sde file you load with. The saved one in the config is for the dry run.")
    log.info("Loading ArcGIS (a minute or so)"); import arcpy
    import write_metadata as wm
    from load_sde import check_target
    M = load_config("metadata.yaml"); t, problems = check_target(conn, S, log, "feature classes"); local = t["database"] is None
    made, home = {}, {}
    for folder in ("vegetation", "hydro", "ground_change"):
        for name, path, when in wm.published_layers(M, pub, folder):
            made[name] = (str(path), when); home[name] = folder
    if local:
        taken = {n.upper(): n for n in S["features"] if arcpy.Exists(f"{conn}\\{n}")}
    else:
        taken = names_taken(S["features"], arcpy.ArcSDESQLExecute(conn).execute)
    jobs = []
    for name in S["features"]:
        if args.only and name.lower() not in {o.lower() for o in args.only}:
            continue
        if name not in made and name in (cfg["hydro"]["name"], cfg["ground_change"]["name"]):      # made after the main set, so it does not hold up the rest
            log.info(f"skip  {name}: not made yet"); continue
        if name not in made:
            problems.append(f"{name} is not in {pub / 'vegetation'}; run trees, gaps, vegetation, and publish first"); continue
        wm.describe(M, home[name], name); n = int(arcpy.management.GetCount(made[name][0])[0]); jobs.append(name)
        log.info(f"ready {name}: {n:,} features, made {made[name][1]:%b %d %H:%M}" + (f" (name exists as {taken[name.upper()]})" if name.upper() in taken else ""))
    if jobs and not local and t["free_gb"]:
        need = 6 * sum(p.stat().st_size for p in Path(made[jobs[0]][0]).parent.iterdir()) / 1e9          # shapes take more room in SQL Server, plus indexes
        if need > t["free_gb"]:
            problems.append(f"may need {need:,.0f} GB and {t['free_gb']:,.0f} GB is free")
    for b in problems:
        log.warning(f"PROBLEM  {b}")
    if not args.load:
        log.info(f"Dry run finished: {len(jobs)} feature classes, {len(problems)} problem(s). Nothing was written."); return
    if problems:
        raise SystemExit("Fix the problems above, then run it again. Nothing was written.")
    if not jobs:
        raise SystemExit("Nothing to load")

    details = wm.run_details(pub); bad = []; arcpy.env.overwriteOutput = False
    for name in jobs:
        src, when = made[name]; fresh = name.upper() not in taken; dst = f"{conn}\\{taken.get(name.upper(), name)}"; t0 = time.time(); good = False
        mins = lambda: f"{(time.time() - t0) / 60:.0f} min"
        try:
            if fresh:
                log.info(f"{name}: copying"); arcpy.management.CopyFeatures(src, dst); log.info(f"{name}: copied in {mins()}; checking against the source")
            else:
                log.info(f"{name}: already there; checking against the source")
            wrong = check(src, dst)
            if wrong:
                raise IOError(f"does not match its source: {wrong}")
            good = True; log.info(f"{name}: matches the source")
            key = {cfg["vegetation"]["names"]["gaps"]: "gap_id", cfg["hydro"]["name"]: "line_id", cfg["ground_change"]["name"]: "site_id"}.get(name, "tree_id")
            if not any(i.fields and i.fields[0].name.lower() == key for i in arcpy.ListIndexes(dst)):          # makes joining crowns to treetops quick
                arcpy.management.AddIndex(dst, key, f"IX_{name.split('_')[0]}_{key}")
            wm.apply(dst, wm.build_xml(M, home[name], name, when, details))
            for who in S.get("grant_view_to") or []:
                if not local:
                    arcpy.management.ChangePrivileges(dst, who, "GRANT", "AS_IS")
            log.info(f"{name}: loaded, checked, and described in {mins()}")
        except Exception as e:
            bad.append(name); log.error(f"{name}: {e}")
            if good:
                log.error(f"{name}: the feature class is loaded and correct, but a later step failed. Run the same command again to finish it.")
            elif arcpy.Exists(dst):
                log.error(f"{name}: the feature class in the database is unfinished or not this one. Look at it in ArcGIS Pro. If it can go, delete it there, then load again.")
    if bad:
        raise SystemExit(f"{len(bad)} feature classes need attention: {bad}")
    log.info(f"All {len(jobs)} feature classes are loaded and match their sources")


if __name__ == "__main__":
    main()
