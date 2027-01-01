"""The flowlines stage rebuilds the flow line layer from the lines each watershed already has, so a change to how lines are marked does not need drainage to run again."""
import logging
import sys
from pathlib import Path

import pandas as pd
import pytest
from osgeo import ogr

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import lidar_server as ls  # noqa: E402
from src import hydro, rio, vegetation as veg  # noqa: E402
from src.io import load_config  # noqa: E402

EPSG = 26910


def _path(*xy):
    g = ogr.Geometry(ogr.wkbLineString)
    for x, y in xy:
        g.AddPoint_2D(float(x), float(y))
    return g


@pytest.fixture
def made(tmp_path, monkeypatch):
    """Two watersheds with their lines already made. One line crosses a pond. Another ends inside Lake Tahoe as a second map draws it, which is not a lake crossing."""
    cfg = load_config(); st = {"partials": tmp_path / "work" / "partials", "out": tmp_path / "out", "synthetic": False}; d = tmp_path / "work" / "ground" / "hydro"; d.mkdir(parents=True)
    sheds = [("w01_00_a_creek", "A Creek", rio.box(0, 0, 3000, 1000)), ("w02_01_b_creek", "B Creek", rio.box(0, 1000, 6000, 2000))]
    hydro._save_lines(d / "w01_00_a_creek_lines_out.gpkg", [(_path((0, 500), (900, 500)), 1, 10.0, 900.0, 9.0), (_path((900, 500), (2100, 500)), 2, 50.0, 1200.0, 0.0)], "A Creek", EPSG)
    hydro._save_lines(d / "w02_01_b_creek_lines_out.gpkg", [(_path((4500, 1500), (6000, 1500)), 1, 7.0, 1500.0, 3.0)], "B Creek", EPSG)
    lakes, tahoe = tmp_path / "lakes.gpkg", tmp_path / "tahoe.gpkg"; veg.save_polygons(lakes, [rio.box(1000, 0, 2000, 1000), rio.box(4990, 0, 9000, 4000)], EPSG); veg.save_polygons(tahoe, [rio.box(5000, 0, 9000, 4000)], EPSG)
    monkeypatch.setattr(ls, "_ground_layers", lambda cfg, st, log, *names: ("dtm.tif", EPSG, {"lake_tahoe": str(tahoe)})); monkeypatch.setattr(ls, "_watersheds", lambda *a: sheds)
    monkeypatch.setattr(ls, "_map_layer", lambda st, name, sources, epsg, log: str(lakes) if name == "lakes" else None)
    return cfg, st, d


def test_the_layer_is_rebuilt_with_lake_crossings_marked(made):
    cfg, st, d = made; ls.stage_flowlines(cfg, st, logging.getLogger("t"), None); out = st["out"] / "hydro"
    ds = ogr.Open(str(out / cfg["hydro"]["geodatabase"])); rows = [(f["line_id"], f["watershed"], f["in_lake"]) for f in ds.GetLayerByName(cfg["hydro"]["name"])]
    assert rows == [(1, "A Creek", "No"), (2, "A Creek", "Yes"), (3, "B Creek", "No")]
    t = pd.read_csv(out / "flow_lines_summary.csv"); assert list(t.columns) == ["stream_order", "miles", "lake_miles", "marked_lines", "marked_miles", "marked_lake_miles"]
    assert list(t["stream_order"]) == [1, 2] and list(t["marked_lines"]) == [0, 1] and list(t["lake_miles"]) == [0.0, 0.6] and abs(t["miles"].sum() - 3600 * 3.2808399 / 5280) < 0.11


def test_it_stops_when_a_watershed_has_no_lines_yet(made):
    cfg, st, d = made; (d / "w02_01_b_creek_lines_out.gpkg").unlink()
    with pytest.raises(SystemExit, match="Run hydro first"):
        ls.stage_flowlines(cfg, st, logging.getLogger("t"), None)
    assert not (st["out"] / "hydro" / cfg["hydro"]["geodatabase"]).exists()


def test_flowlines_runs_only_when_named():
    assert "flowlines" in ls.STAGES and "flowlines" in ls.ONLY_BY_NAME
