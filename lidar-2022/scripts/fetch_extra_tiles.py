"""Download the source tiles in config.yaml lidar.extra_tiles from USGS into the first folder of lidar.extra_las_dirs.

    python scripts\\fetch_extra_tiles.py

Run it on the server, which is close to F:. A file keeps a .part name until its size matches, so the pipeline never
reads half a tile. Finished files are skipped, so rerun the same command after any failure.
"""
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from src.io import load_config, get_logger


def fetch(url: str, dst: Path, size: int) -> str:
    """Download url to dst and check it against the expected size in bytes."""
    if dst.exists() and dst.stat().st_size == size:
        return "already here"
    part = dst.with_name(dst.name + ".part"); t0 = time.time()
    with requests.get(url, stream=True, timeout=60) as r:
        r.raise_for_status()
        with open(part, "wb") as f:
            for block in r.iter_content(1 << 20):
                f.write(block)
    got = part.stat().st_size
    if got != size:
        raise IOError(f"got {got:,} bytes, expected {size:,}")
    with open(part, "rb") as f:
        if f.read(4) != b"LASF":
            raise IOError("not a LAS/LAZ file")
    part.replace(dst)
    return f"downloaded {size / 1e6:,.0f} MB in {time.time() - t0:,.0f} s"


def main():
    log = get_logger("fetch_extra_tiles"); L = load_config()["lidar"]
    X = L["extra_tiles"]; folder = Path(L["extra_las_dirs"][0]); folder.mkdir(parents=True, exist_ok=True)
    log.info(f"{len(X['bytes'])} tiles, {sum(X['bytes'].values()) / 1e6:,.0f} MB, to {folder}")
    bad = 0
    with ThreadPoolExecutor(4) as ex:
        jobs = {t: ex.submit(fetch, X["url"].format(tile=t), folder / X["url"].format(tile=t).rsplit("/", 1)[1], n) for t, n in X["bytes"].items()}
        for t, j in jobs.items():
            try:
                log.info(f"{t}: {j.result()}")
            except Exception as e:
                bad += 1; log.error(f"{t}: {e}")
    if bad:
        raise SystemExit(f"{bad} tiles failed; rerun the same command")
    log.info("All tiles are in place")


if __name__ == "__main__":
    main()
