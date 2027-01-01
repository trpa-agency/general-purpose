"""The main report's Basin figures come from the results file, so a new run changes them without retyping."""
import copy
import json
import re
import sys
from pathlib import Path

REPORT = Path(__file__).resolve().parent.parent / "docs" / "report"
sys.path.insert(0, str(REPORT))
import build_report as br

RESULTS = json.loads((REPORT / "results.json").read_text(encoding="utf-8"))


def text(results):
    br.body.clear(); br.media.clear(); br.ELEV_BULLET = "x"; br.content(results)
    out = re.sub(r"<[^>]+>", "", "\n".join(br.body).replace("</w:p>", "\n")); br.body.clear(); br.media.clear(); return out


def test_basin_figures_come_from_the_results_file():
    r = copy.deepcopy(RESULTS); r["trees"].update(trees=9_876_543, trees_on_buildings=12_345, crown_acres=54_321, gaps=7_777); r["basin"].update(data_acres=150_000.0, land_acres=200_000.0, slope_acres=143_210.0)
    r["basin"]["cover"][0]["acres"] = 23_456; r["basin"]["slope"][0]["acres"] = 34_567; next(k for k in r["ground_change"] if "grading" in k["kind"])["sites"] = 1_187
    got = text(r)
    for want in ("9,876,543", "12,345", "54,321 acres", "7,777 gaps", "150,000 acres (75.0 percent)", "23,456", "34,567", "143,210", "1,187"):
        assert want in got, want


def test_nothing_is_left_from_before_roofs_came_out():
    now = text(RESULTS)
    for stale in ("11,067,202", "198,388", "before roofs", "final run will", "Rerun the 370 tiles", "A last update"):
        assert stale not in now, stale


def test_the_roof_check_is_reported_with_its_limit():
    now = text(RESULTS); assert "80 to 86 percent" in now and "rims" in now


def after_drainage(**drainage):
    """The results file as it will be once ground change and drainage have run on the server."""
    r = copy.deepcopy(RESULTS); r["flow_lines"] = [{"stream_order": 1, "miles": 1407.4}, {"stream_order": 2, "miles": 938.2}]
    r["drainage"] = {"watersheds": 64, "acres": 205610, "culverts": 5117, "acres_from_2010": 1302, "paths": 4065, "flow_lines": 12345, "miles": 2346, **drainage}
    r["runs"]["change"] = r["runs"]["hydro"] = {"start": "2026-12-31 13:00:00", "end": "2026-12-31 16:30:00", "minutes": 210.0}
    r["rasters"].update({"hydro/dtm_hydro_1m": {"gb": 2.3}, "hydro/flowdir_1m": {"gb": 0.4}, "hydro/flowacc_1m": {"gb": 1.7}}); return r


def test_drainage_is_reported_for_the_basin_once_it_has_run():
    got = text(after_drainage())
    for want in ("about 2,300 miles of flow lines", "2,346 miles of flow lines", "64 watersheds", "5,117", "4,065", "60 percent", "2.3 GB", "0.4 GB", "1.7 GB"):
        assert want in got, want
    for stale in ("1,302", "filled from the 2010", "come next", "Drainage, test area", "estimated from the test watershed", "GB*", "Run the ground change and drainage steps", "earlier run on a workstation"):
        assert stale not in got, stale


def test_drainage_counts_are_left_out_when_the_logs_cannot_give_them():
    said = lambda r: next(x for x in text(r).split("\n") if "miles of flow lines in" in x)
    r = after_drainage(culverts=None, paths=None, acres_from_2010=None); got = said(r); assert "2,346 miles of flow lines in 64 watersheds" in got and "None" not in got and "more paths" not in got and "filled from" not in got
    r["drainage"] = None; got = said(r); assert "2,346 miles of flow lines in 64 watersheds" in got and "None" not in got


def test_the_total_is_the_one_the_run_logged_not_the_sum_of_rounded_rows():
    assert "2,347 miles of flow lines in 64 watersheds" in text(after_drainage(miles=2347))


def test_drainage_stays_a_test_until_the_basin_run():
    r = copy.deepcopy(RESULTS); r["flow_lines"] = None; r.pop("drainage", None); r["runs"].pop("hydro", None)
    for k in [k for k in r["rasters"] if k.startswith("hydro/")]:
        del r["rasters"][k]
    got = text(r); assert "Drainage, test area" in got and "come next" in got and "1.4 GB*" in got and "estimated from the test watershed" in got


def test_the_slides_not_looked_at_follow_the_count():
    r = copy.deepcopy(RESULTS); slides = next(k for k in r["ground_change"] if "slide" in k["kind"]); debris = next(k for k in r["ground_change"] if "debris" in k["kind"]); slides["sites"], debris["sites"] = 13, 4
    assert "The other 13 may be errors in the 2010 or the 2022 surface" in text(r)


def test_the_basin_flow_map_and_the_stream_check_come_with_the_basin_run():
    got = text(after_drainage()); assert "Figure 8. Flow lines across the Basin" in got and "94 percent of the length of year-round streams" in got and "cross lakes and ponds as straight lines" in got
    r = copy.deepcopy(RESULTS); r["flow_lines"] = None; r.pop("drainage", None); got = text(r); assert "Figure 8. Flow lines in the Wood Creek watershed" in got and "year-round streams" not in got and "straight lines" not in got


MARKED = [{"stream_order": 1, "miles": 1407.4, "lake_miles": 80.2, "marked_lines": 500, "marked_miles": 85.0, "marked_lake_miles": 70.0}, {"stream_order": 2, "miles": 938.2, "lake_miles": 40.1, "marked_lines": 200, "marked_miles": 45.0, "marked_lake_miles": 38.0}]


def test_lake_crossings_are_counted_from_the_layer_once_it_marks_them():
    r = after_drainage(); typed = text(r); assert "Those make up about 155 miles, or 5 percent of the total." in typed and "The layer marks" not in typed
    r["flow_lines"] = MARKED; s = text(r)
    assert "Those make up 120 miles, or 5 percent of the total. The layer marks the lines that are mostly inside a lake or pond, so they can be left off a stream map." in s and "155 miles" not in s
