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
