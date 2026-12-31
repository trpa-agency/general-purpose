"""Collect the numbers for the technical report into run_records/results.json, from the published logs, summaries, and rasters.

    python scripts\\summarize_results.py                     after publish; reads the products folder on F: and takes about a minute
    python scripts\\summarize_results.py --published D:\\x    another copy of the products folder

Changes no product. docs/report/build_technical_report.py reads the file it writes.
"""
import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from src import results, rio
from src.io import load_config

LOCAL_LOGS = ROOT / "logs"            # publish copies its own log to F: before its last line is written, so the copy on the machine that ran it is the whole one
TABLES = {"landfire": "fuels_landfire_grid/landfire_comparison.csv", "base_height": "fuels_30m/cbh_threshold_trial.csv", "ground_change": "ground_change/ground_change_summary.csv", "flow_lines": "hydro/flow_lines_summary.csv"}


def shapes(cfg: dict):
    """The TRPA boundary, Lake Tahoe, and the coordinate system the products are in."""
    epsg = rio.epsg_of(cfg["crs"]["working"]); lake = cfg["ground_change"]["layers"]["lake_tahoe"][0]
    return rio.fetch_geoms(cfg["vegetation"]["boundary"], epsg), rio.fetch_geoms(lake["source"], epsg, lake["where"]), epsg


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--published", help="products folder (default: server.out_root in config.yaml)"); args = ap.parse_args(argv)
    cfg = load_config(); pub = Path(args.published or cfg["server"]["out_root"]); logs = sorted((pub / "run_records" / "logs").glob("lidar_server_*.log"))
    if not logs:
        raise SystemExit(f"No run logs in {pub / 'run_records' / 'logs'}. Run publish first.")
    whole = lambda p: q if (q := LOCAL_LOGS / p.name).exists() and q.stat().st_size > p.stat().st_size else p
    runs = results.stage_runs("\n".join(whole(p).read_text(encoding="utf-8", errors="replace") for p in logs)); new = results.latest(runs); veg = pub / "vegetation" / "vegetation_summary.csv"; gdb = pub / "ground_change" / cfg["ground_change"]["geodatabase"]
    out = {"made": f"{datetime.now():%Y-%m-%d %H:%M}", "runs": {k: {x: r[x] for x in ("start", "end", "minutes")} for k, r in new.items()}, "tiles": results.tiles(runs), "rasters": results.rasters(new), "gap_sizes": results.gap_sizes(new), "drainage": results.drainage(runs),
           "trees": pd.read_csv(veg).set_index("measure")["value"].to_dict() if veg.exists() else None,
           **{k: json.loads(pd.read_csv(pub / f).to_json(orient="records")) if (pub / f).exists() else None for k, f in TABLES.items()}, "basin": results.basin(pub, *shapes(cfg)), "packages": results.packages(new),
           "files": results.inventory(pub, list(load_config("metadata.yaml")["folders"])), "places": results.places(gdb, cfg["ground_change"]["name"]) if gdb.exists() else None}
    dst = pub / "run_records" / "results.json"; dst.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(f"{dst}\nStages: " + ", ".join(f"{k} {r['end'][:10]}" for k, r in out["runs"].items()) + f"\nLayers with numbers: {len(out['rasters'])}. Not made yet: {', '.join(k for k in ('trees', *TABLES) if out[k] is None) or 'nothing'}")


if __name__ == "__main__":
    main()
