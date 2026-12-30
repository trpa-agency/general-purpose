"""Publish keeps copying when one file on the shared drive is open in another program."""
import logging
import os
import stat
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import lidar_server as ls


@pytest.fixture
def run(tmp_path, monkeypatch):
    out, pub = tmp_path / "out", tmp_path / "pub"
    for sub, name in (("basin_1m", "a_slope.tif"), ("basin_1m", "b_after.tif"), ("terrain_10m", "c_last.tif")):
        (out / sub).mkdir(parents=True, exist_ok=True); (out / sub / name).write_bytes(b"new version")
    (out / "grid.json").write_text("{}"); monkeypatch.chdir(tmp_path); Path("config.yaml").write_text("x: 1"); monkeypatch.setattr(ls, "TILE_SETS", []); monkeypatch.setattr(ls, "BUSY_WAIT_S", 0, raising=False)
    cfg = {k: {"geodatabase": "none.gdb"} for k in ("vegetation", "ground_change", "hydro")}
    return pub, lambda: ls.stage_publish(cfg, {"publish": str(pub), "out": out}, logging.getLogger("t"), None)


def test_a_busy_file_does_not_stop_the_others(run):
    pub, publish = run; busy = pub / "basin_1m" / "a_slope.tif"; busy.parent.mkdir(parents=True); busy.write_bytes(b"old"); os.chmod(busy, stat.S_IREAD)
    try:
        with pytest.raises(SystemExit) as e:
            publish()
    finally:
        os.chmod(busy, stat.S_IWRITE | stat.S_IREAD)
    assert (pub / "basin_1m" / "b_after.tif").exists() and (pub / "terrain_10m" / "c_last.tif").exists()
    assert "a_slope.tif" in str(e.value) and "b_after" not in str(e.value)          # says which file, and does not end as if all went well
    publish(); assert busy.read_bytes() == b"new version"


def test_nothing_busy_ends_normally(run):
    pub, publish = run; publish()
    assert sorted(p.name for p in pub.rglob("*.tif")) == ["a_slope.tif", "b_after.tif", "c_last.tif"]
