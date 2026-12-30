"""The technical report: every layer and field is in it, each number says which run it came from, and it changes by itself when the results do."""
import copy
import json
import re
import sys
import zipfile
from html import unescape
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "docs" / "report")]
import build_technical_report as tr

RESULTS = json.loads((ROOT / "docs" / "report" / "results.json").read_text(encoding="utf-8"))
META = yaml.safe_load((ROOT / "metadata.yaml").read_text(encoding="utf-8"))


def text(results, tmp_path):
    out = tmp_path / "t.docx"; tr.build(results, out); x = zipfile.ZipFile(out).read("word/document.xml").decode("utf-8")
    return unescape(re.sub(r"<[^>]+>", "", re.sub(r"</w:p>", "\n", x)))


@pytest.fixture(scope="module")
def now(tmp_path_factory):
    return text(RESULTS, tmp_path_factory.mktemp("now"))


def later(**tables):
    """The same results as if every stage had run again after roofs were removed."""
    r = copy.deepcopy(RESULTS); r["tiles"].update(roof=300_000_000, roof_tiles=368)
    for i, k in enumerate(["tiles", "merge", "terrain", "fuels", "heights", "basin1m", "structure1m", "trees", "gaps", "vegetation", "publish"]):
        r["runs"][k] = {"start": f"2026-12-30 {9 + i:02d}:00:00", "end": f"2026-12-30 {9 + i:02d}:30:00", "minutes": 30.0}
    r.update(tables); return r


def test_every_layer_and_every_field_is_in_the_catalog(now):
    words = set(re.findall(r"[\w]+", now)); layers = {n.removeprefix("lidar2022_") for f in RESULTS["files"].values() for n in f}
    fields = {k for v in META["layers"].values() if isinstance(v.get("fields"), dict) for k in v["fields"]}; features = {k for k, v in META["layers"].items() if v.get("fields")}
    assert len(layers) > 60 and not (layers | fields | features | {"dtm_hydro_1m", "flowdir_1m", "flowacc_1m", "lidar_ground_change_2010_2022_2m"}) - words


def test_it_reads_as_finished_text(now):
    for bad in ("\u2014", "{", "}", "**", "[]"):
        assert bad not in now, bad
    assert not {"None", "nan", "inf"} & set(now.split("\n"))
    assert not re.findall(r"\d%", "\n".join(l for l in now.split("\n") if len(l) > 200))          # percent is spelled out in sentences


def test_numbers_come_from_the_results(tmp_path):
    r = copy.deepcopy(RESULTS); r["trees"]["trees"] = 9_876_543; r["basin"]["cover"][0]["acres"] = 12_345; got = text(r, tmp_path)
    assert "9,876,543" in got and "12,345" in got and f"{RESULTS['trees']['trees']:,.0f}" not in got


def test_the_roof_warning_goes_away_after_the_last_run(tmp_path, now):
    if RESULTS["runs"]["trees"]["start"] < "2026-12-30":
        assert "before roofs were removed" in now
    got = text(later(), tmp_path)
    assert "before roofs were removed" not in got and "300 million" in got and "368" in got


def test_drainage_changes_from_a_test_to_basin_results(tmp_path, now):
    if not RESULTS["flow_lines"]:
        assert "has not been run for the whole Basin" in now
    r = later(flow_lines=[{"stream_order": 1, "miles": 4321.5}, {"stream_order": 2, "miles": 1000.0}]); r["runs"]["hydro"] = {"start": "2026-12-31 01:00:00", "end": "2026-12-31 05:00:00", "minutes": 240.0}; got = text(r, tmp_path)
    assert "has not been run for the whole Basin" not in got and "4,322" in got and "5,322 miles" in got


def test_each_issue_named_in_a_section_is_in_the_register(now):
    named = {int(n) for line in re.findall(r"Known issues: (.+)", now) for n in re.findall(r"(\d+) \(", line)}
    assert named and max(named) <= len(tr.ISSUES) and named == set(range(1, len(tr.ISSUES) + 1))
