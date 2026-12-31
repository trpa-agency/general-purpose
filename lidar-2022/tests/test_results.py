"""The summary the technical report reads: full runs only, the newest value of each number, and acres counted on Basin land."""
import json
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
from src import results, rio

L = " | INFO | lidar_server | "


def log(stage, day, *lines, done=True):
    return "\n".join([f"{day} 10:00:00{L}---- {stage} ----", *(x if x.startswith("    ") else f"{day} 10:01:00{L}{x}" for x in lines), *([f"{day} 10:02:00{L}---- {stage} done in 2.0 min ----"] if done else [])])


def test_newest_full_run_wins_over_a_later_trial_and_a_later_failure():
    text = "\n".join([log("trees", "2026-12-28", "11,108,570 trees in 1,197 blocks; 0 crowns reach the end of the margin and may be cut"),
                      log("trees", "2026-12-29", "11,067,202 trees in 1,197 blocks; 0 crowns reach the end of the margin and may be cut"),
                      log("trees", "2026-12-30", "50,466 trees in 24 blocks; 0 crowns", "Trial on part of the Basin; the vegetation stage needs a full run"),
                      log("trees", "2026-12-31", "9 trees in 1 blocks; 0 crowns", done=False)])
    run = results.latest(results.stage_runs(text))["trees"]
    assert run["end"] == "2026-12-29 10:02:00" and run["minutes"] == 2.0 and "11,067,202" in run["lines"][0]


def test_a_two_tile_test_is_not_the_tiles_run():
    text = "\n".join([log("tiles", "2026-12-29", "1,643 tiles queued (157.1 GB), 2 already done, 3 workers"), log("tiles", "2026-12-30", "2 tiles queued (0.2 GB), 0 already done, 3 workers")])
    assert results.latest(results.stage_runs(text))["tiles"]["end"].startswith("2026-12-29")


def test_raster_numbers_from_each_kind_of_line():
    text = "\n".join([log("merge", "2026-12-29", "lidar2022_cover_30m.tif: n=1,132,153 median 38.95 p90 69.71 max 100.00"),
                      log("terrain", "2026-12-29", "tpi_150m: median -0.441, range -57.374 to 93.680"),
                      log("fuels", "2026-12-29", "cbd (kg/m3), forest cells: p10 0.023, median 0.046, p90 0.083"),
                      log("heights", "2026-12-29", "gt2_skew: n=1,014,434 p10 -0.28, median 0.22, p90 0.89"),
                      log("basin1m", "2026-12-29", "lidar2022_chm_1m.tif: 34,703 x 69,003 cells, 4.4 GB, mean 6.5 m, smoothed range 0.0 to 23.5 m, 4.4 min"),
                      log("structure1m", "2026-12-29", "lidar2022_cover_1m.tif: 34,703 x 69,003 cells, 0.9 GB, mean 30.0 percent, 2.8 min")])
    r = results.rasters(results.latest(results.stage_runs(text)))
    assert r["metrics_30m/cover_30m"] == {"n": 1132153, "median": 38.95, "p90": 69.71, "max": 100.0}
    assert r["terrain_10m/tpi_150m_10m"] == {"median": -0.441, "min": -57.374, "max": 93.68}
    assert r["fuels_30m/cbd_30m"] == {"p10": 0.023, "median": 0.046, "p90": 0.083}
    assert r["height_stats_30m/gt2_skew"] == {"n": 1014434, "p10": -0.28, "median": 0.22, "p90": 0.89}
    assert r["basin_1m/chm_1m"] == {"gb": 4.4, "mean": 6.5} and r["basin_1m/cover_1m"] == {"gb": 0.9, "mean": 30.0}


def test_each_tile_counts_once_with_its_newest_numbers():
    t = "USGS_LPC_CA_SierraNevada_B22_"
    text = "\n".join([log("tiles", "2026-12-29", f"[1/2] {t}10SGJ5910.laz: 20.0 M pts, 69 stray, EPSG 6339 (fit 0.0 mm)", f"[2/2] {t}11SKD5004.laz: 30.0 M pts, 2,000 stray, EPSG 6340 (fit 0.0 mm)"),
                      log("tiles", "2026-12-30", f"[1/1] {t}10SGJ5910.laz: 20.0 M pts, 70 stray, 1,706,438 roof, EPSG 6339 (fit 0.0 mm)")])
    assert results.tiles(results.stage_runs(text)) == {"land_tiles": 2, "points_millions": 50.0, "stray": 2070, "stray_tiles_over_1000": 1, "stray_most": 2000, "roof": 1706438, "roof_tiles": 1}


def test_gap_sizes_come_from_the_log():
    text = log("gaps", "2026-12-29", "    0.1 to 0.25 acres:   27,535 gaps,      4,145 acres", f"2026-12-29 10:01:00{L}41,034 gaps, 30,734 acres; median 0.18, largest 3,522 acres, which is 11 percent of the total",
               "    100 to inf acres:       24 gaps,     10,385 acres")
    assert results.gap_sizes(results.latest(results.stage_runs(text))) == [{"from": 0.1, "to": 0.25, "gaps": 27535, "acres": 4145}, {"from": 100, "to": None, "gaps": 24, "acres": 10385}]


def test_classes_put_an_edge_value_in_the_upper_class():
    c = results.classes(np.array([0, 9.9, 10, 25, 100.0]), results.ACRE_M2, [0, 10, 25, None])
    assert [x["acres"] for x in c] == [2, 1, 2] and [x["pct"] for x in c] == [40.0, 20.0, 40.0]


@pytest.fixture
def published(tmp_path):
    """10 by 10 cells of 30 m, the left half in the Basin and the top two rows of that in the lake."""
    for f, name, a in (("metrics_30m", "cover_30m", np.full((10, 10), 50.0)), ("metrics_30m", "p95_30m", np.full((10, 10), 25.0)), ("height_stats_30m", "gt2_median", np.full((10, 10), 12.0)),
                       ("height_stats_30m", "all_median", np.full((10, 10), 5.0)), ("terrain_10m", "slope_pct_10m", np.full((30, 30), 40.0))):
        (tmp_path / f).mkdir(exist_ok=True)
        if name == "cover_30m":
            a[9, :] = -9999; a[8, :] = 5
        rio.write_tif(tmp_path / f / f"lidar2022_{name}.tif", a.astype("float32"), 760000, 4320300, 30 if len(a) == 10 else 10, 26910, -9999)
    return tmp_path, [rio.box(760000, 4320000, 760150, 4320300)], [rio.box(760000, 4320240, 760150, 4320300)]


def test_acres_leave_out_the_lake_and_land_past_the_boundary(published):
    b = results.basin(*published, 26910); cell = 900 / results.ACRE_M2
    assert b["land_acres"] == pytest.approx(40 * cell) and b["data_acres"] == pytest.approx(35 * cell)
    assert [c["pct"] for c in b["cover"]] == pytest.approx([100 / 7, 0, 0, 600 / 7, 0]) and b["cover_median"] == 50
    assert b["height_acres"] == pytest.approx(30 * cell) and [c["pct"] for c in b["height"]] == [0, 0, 100, 0, 0]      # only where cover is at least 10 percent
    assert b["mean_all_cells"] == {"cover_30m": pytest.approx(45), "slope_pct_10m": 40}          # the buffer counts here
    assert b["slope_acres"] == pytest.approx(40 * cell) and [c["pct"] for c in b["slope"]] == [0, 0, 0, 100, 0]


def test_the_script_writes_one_file_from_the_published_folder(published, monkeypatch):
    import summarize_results as s
    pub, land, lake = published; (pub / "run_records" / "logs").mkdir(parents=True); (pub / "vegetation").mkdir()
    (pub / "run_records" / "logs" / "lidar_server_2026-12-29_100000.log").write_text(log("merge", "2026-12-29", "lidar2022_cover_30m.tif: n=5 median 50.00 p90 50.00 max 50.00"), encoding="utf-8")
    (pub / "vegetation" / "vegetation_summary.csv").write_text("measure,value\ntrees,11067202.0\n"); monkeypatch.setattr(s, "shapes", lambda cfg: (land, lake, 26910))
    s.main(["--published", str(pub)]); r = json.loads((pub / "run_records" / "results.json").read_text(encoding="utf-8"))
    assert r["trees"] == {"trees": 11067202.0} and r["runs"]["merge"]["end"] == "2026-12-29 10:02:00" and r["basin"]["cover_median"] == 50 and r["ground_change"] is None


def test_software_versions_come_from_the_check_stage():
    text = log("check", "2026-12-28", "ok    package numpy 2.3.5", "ok    package lazrs ", "ok    source x")
    assert results.packages(results.latest(results.stage_runs(text))) == {"numpy": "2.3.5", "lazrs": ""}


def test_inventory_lists_rasters_and_their_sizes_by_folder(published):
    pub, *_ = published; (pub / "metrics_30m" / "lidar2022_cover_30m.tif.xml").write_text("x")
    got = results.inventory(pub, ["metrics_30m", "hydro"])
    assert list(got) == ["metrics_30m"] and list(got["metrics_30m"]) == ["lidar2022_cover_30m", "lidar2022_p95_30m"] and got["metrics_30m"]["lidar2022_p95_30m"] > 0


def test_places_keep_the_kinds_to_review_with_coordinates(tmp_path):
    from src import vegetation as veg
    from osgeo import ogr
    with veg.geodatabase(tmp_path / "g.gdb") as ds:
        lyr = ds.CreateLayer("Places", rio.srs(26910), ogr.wkbPolygon)
        for n, t in (("site_id", ogr.OFTInteger), ("kind", ogr.OFTString), ("cut_yd3", ogr.OFTReal), ("fill_yd3", ogr.OFTReal), ("acres", ogr.OFTReal), ("max_cut_ft", ogr.OFTReal), ("max_fill_ft", ogr.OFTReal)):
            lyr.CreateField(ogr.FieldDefn(n, t))
        for i, (kind, cut) in enumerate((("Likely grading or construction", 500), ("Uncertain, cliff, brush, or rough ground", 900), ("Possible slide or rockfall", 50), ("Likely snow in one survey", 80))):
            f = ogr.Feature(lyr.GetLayerDefn()); f["site_id"], f["kind"], f["cut_yd3"], f["fill_yd3"], f["acres"], f["max_cut_ft"], f["max_fill_ft"] = i + 1, kind, cut, 10, 1, 3, 2; f.SetGeometry(rio.box(761000, 4307000, 761100, 4307100)); lyr.CreateFeature(f)
        f = lyr = None
    p = results.places(tmp_path / "g.gdb", "Places")
    assert [x["site_id"] for x in p] == [1, 3] and p[0]["cut_yd3"] == 500 and p[0]["lat"] == pytest.approx(38.873, abs=0.01) and p[0]["lon"] == pytest.approx(-119.99, abs=0.01)


def test_a_rerun_of_some_tiles_is_a_full_run():
    text = "\n".join([log("tiles", "2026-12-29", "1,643 tiles queued (157.1 GB), 2 already done, 3 workers"), log("tiles", "2026-12-30", "1,643 tiles queued (157.1 GB), 1,273 already done, 3 workers")])
    assert results.latest(results.stage_runs(text))["tiles"]["end"].startswith("2026-12-30")


def test_the_run_that_published_the_logs_still_counts_as_finished(published, monkeypatch, tmp_path_factory):
    """publish copies its own log to the products folder before its last line is written; the copy on the machine that ran it is whole."""
    import summarize_results as s
    pub, land, lake = published; (pub / "run_records" / "logs").mkdir(parents=True); here = tmp_path_factory.mktemp("logs"); name = "lidar_server_2026-12-30_135430.log"
    (pub / "run_records" / "logs" / name).write_text(log("publish", "2026-12-30", "copying", done=False), encoding="utf-8"); (here / name).write_text(log("publish", "2026-12-30", "copying"), encoding="utf-8")
    (here / "lidar_server_2026-12-31_090000.log").write_text(log("merge", "2026-12-31"), encoding="utf-8")          # never published, so its products are not on F: and it does not count
    monkeypatch.setattr(s, "shapes", lambda cfg: (land, lake, 26910)); monkeypatch.setattr(s, "LOCAL_LOGS", here, raising=False)
    s.main(["--published", str(pub)]); r = json.loads((pub / "run_records" / "results.json").read_text(encoding="utf-8"))
    assert r["runs"].get("publish", {}).get("end") == "2026-12-30 10:02:00" and "merge" not in r["runs"]


CULVERTS = "{} culverts cut in from the 2010 bare earth, and {} acres 2022 does not cover filled from it"
PATHS = "{} more paths cut through road fills and other dams"
LINES = "12,345 flow lines, 2,346 miles: order 1 1,407, order 2 938"


def test_drainage_counts_add_up_over_the_trial_and_the_full_run():
    """A block's culverts and cuts are logged by the run that made it, and the full run keeps the blocks a trial made."""
    trial = log("hydro", "2026-12-31", "2 of 64 watersheds, 661 acres", "culvert blocks: 8 made, 0 already done, 0.3 min", CULVERTS.format(117, 2), "breach blocks: 6 made, 0 already done, 0.2 min", PATHS.format(65),
                "[2/2] Bliss Creek: 39 flow lines, 4.4 miles, 13 s", "Trial on 2 watersheds; look at them in data. The Basin-wide rasters are written on the full run")
    full = log("hydro", "2026-12-31", "64 of 64 watersheds, 205,610 acres", "culvert blocks: 340 made, 8 already done, 12.0 min", CULVERTS.format("5,000", "1,300"), "breach blocks: 600 made, 6 already done, 9.0 min", PATHS.format("4,000"),
               "[3/64] Lake Forest Creek: 41 flow lines, 5.0 miles, 14 s", LINES)
    assert results.drainage(results.stage_runs(trial + "\n" + full)) == {"watersheds": 64, "acres": 205610, "culverts": 5117, "acres_from_2010": 1302, "paths": 4065, "flow_lines": 12345, "miles": 2346}
    assert results.drainage(results.stage_runs(trial)) is None


def test_drainage_counts_are_left_out_when_a_block_was_made_twice():
    """Then the logs hold its cuts twice, and no sum of them is the Basin's. A rerun that makes every block again stands on its own."""
    run = lambda made, done, k: log("hydro", "2026-12-31", "64 of 64 watersheds, 205,610 acres", f"culvert blocks: {made} made, {done} already done, 1.0 min", CULVERTS.format(k, 10), f"breach blocks: {made} made, {done} already done, 1.0 min", PATHS.format(k), LINES)
    d = results.drainage(results.stage_runs(run(348, 0, 5000) + "\n" + run(100, 248, 900)))
    assert d["culverts"] is None and d["paths"] is None and d["acres_from_2010"] is None and d["flow_lines"] == 12345 and d["miles"] == 2346
    assert results.drainage(results.stage_runs(run(348, 0, 5000) + "\n" + run(348, 0, 5100)))["culverts"] == 5100
