"""The executive summary is read on its own, so its counts must match the results file and it must not claim more than the work shows."""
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
    br.body.clear(); br.media.clear(); br.executive_summary(results); out = re.sub(r"<[^>]+>", "", "\n".join(br.body).replace("</w:p>", "\n")); br.body.clear(); return out


def test_counts_come_from_the_results_file():
    review = sum(k["sites"] for k in RESULTS["ground_change"] if not k["kind"].startswith(("Uncertain", "Likely snow")))
    now = text(RESULTS); assert f"{review:,} places" in now and "97 percent" in now
    changed = copy.deepcopy(RESULTS)
    next(k for k in changed["ground_change"] if "grading" in k["kind"])["sites"] += 1000; changed["basin"]["data_acres"] = changed["basin"]["land_acres"] * .5
    then = text(changed); assert f"{review + 1000:,} places" in then and "50 percent" in then


def test_the_2010_price_is_not_called_savings():
    s = text(RESULTS); assert "$399,960" in s and "not a savings figure" in s and not re.search(r"\bsaved\b", s)


def test_it_says_what_is_not_settled_and_is_short():
    s = text(RESULTS); assert "checked in the field" in s and "threshold status" in s
    assert len(s.split()) < 400 and "\u2014" not in s and "%" not in s and "**" not in s


def test_drainage_is_a_test_until_the_basin_run():
    assert "one watershed" in text({**RESULTS, "flow_lines": None})
    assert "one watershed" not in text({**RESULTS, "flow_lines": [{"stream_order": 1, "miles": 10.0}]})
