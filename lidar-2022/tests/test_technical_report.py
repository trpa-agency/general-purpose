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


CODE = r'<w:p><w:pPr><w:pStyle w:val="Code"/>.*?</w:p>'


def xml(results, tmp_path):
    out = tmp_path / "t.docx"; tr.build(results, out); return zipfile.ZipFile(out).read("word/document.xml").decode("utf-8")


def plain(x):
    return unescape(re.sub(r"<[^>]+>", "", re.sub(r"</w:p>", "\n", x)))


def text(results, tmp_path):
    """What a reader sees, without the commands to copy."""
    return plain(re.sub(CODE, "", xml(results, tmp_path)))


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
    r = later(flow_lines=[{"stream_order": 1, "miles": 4321.5}, {"stream_order": 2, "miles": 1000.0}], drainage=None); r["runs"]["hydro"] = {"start": "2026-12-31 01:00:00", "end": "2026-12-31 05:00:00", "minutes": 240.0}; got = text(r, tmp_path)
    assert "has not been run for the whole Basin" not in got and "4,322" in got and "5,322 miles" in got


def test_each_issue_named_in_a_section_is_in_the_register(now):
    named = {int(n) for line in re.findall(r"Known issues: (.+)", now) for n in re.findall(r"(\d+) \(", line)}
    assert named and max(named) <= len(tr.ISSUES) and named == set(range(1, len(tr.ISSUES) + 1))


@pytest.fixture(scope="module")
def how_to(tmp_path_factory):
    """Appendix D: its text with the commands, and the commands alone."""
    x = xml(RESULTS, tmp_path_factory.mktemp("how")); x = x[x.rindex("Appendix D. "):]
    return plain(x), [plain(c).rstrip("\n") for c in re.findall(CODE, x)]


def test_the_appendix_says_where_the_code_and_points_are(how_to, now):
    t, L = how_to[0], yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8")); assert now.count("Appendix D. ") >= 2      # in the contents list too
    here = lambda p: str(p).replace("/", "\\")
    for place in (L["lidar"]["las_dir"], L["server"]["out_root"], Path(L["lidar"]["normalized_dir"]).name, Path(L["lidar"]["extra_las_dirs"][0]).name, "github.com/trpa-agency/general-purpose", "selected_tiles.csv"):
        assert here(place) in here(t), place
    assert not re.findall(r"\d+\.\d+\.\d+\.\d+", t)                                             # the repository is public: no server addresses


def test_every_file_stage_and_setting_the_appendix_names_exists(how_to):
    t, code = how_to; config = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8")); server = (ROOT / "scripts" / "lidar_server.py").read_text(encoding="utf-8")
    files = {f.replace("\\", "/").rstrip(".") for f in re.findall(r"(?<![\w\\/])(?:scripts|src|docs|tests|lidar-download)[\\/][\w.\\/-]+", t)}
    assert len(files) > 10 and not [f for f in files if not (ROOT / f).exists() and not (ROOT.parent / f).exists()]
    known = set(re.findall(r'"(\w+)": stage_', server)) | {"all"}; runs = "\n".join(code)
    used = set(re.findall(r"lidar_server\.py (\w+)", runs)) | {s for loop in re.findall(r"in ([^)]+)\)", runs, re.S) for s in re.findall(r'"(\w+)"', loop)}
    assert used <= known and known - used <= {"treetest"}                                          # and no stage is left out
    for key in re.findall(r"\b(?:lidar|server|hydro|ground_change|vegetation)\.[a-z_0-9]+\b(?!\.py)", t):
        v = config
        if not key.endswith(".py"):
            for k in key.split("."):
                assert k in v, key
                v = v[k]


def test_the_appendix_lists_every_file_with_the_survey_year_typed_in(how_to):
    typed = [f"{d}/{f.name}" for d in ("src", "scripts") for f in (ROOT / d).glob("*.py") if "lidar2022" in f.read_text(encoding="utf-8") and not f.name.startswith("build_")]
    assert len(typed) >= 3 and not [f for f in typed if f not in how_to[0].split("Use it for another survey")[1]]


def test_commands_fit_on_the_page(how_to):
    assert len(how_to[1]) > 12 and max(map(len, how_to[1])) <= 94


def test_each_numbered_list_starts_at_one(tmp_path):
    x = xml(RESULTS, tmp_path); found = [re.search(r'<w:numId w:val="(\d+)"', p) for p in re.findall(r"<w:p>.*?</w:p>", x)]; ids = [m[1] if m else None for m in found]
    starts = [b for a, b in zip([None] + ids, ids) if b and b != a and b != "1"]          # 1 is the bullet list
    assert len(starts) >= 3 and len(starts) == len(set(starts)), starts


def test_the_issues_that_matter_most_have_the_right_numbers(now):
    at = {k[0]: i + 1 for i, k in enumerate(tr.ISSUES)}; line = re.search(r"The ones that matter most: (.+)", now)[1]
    for words, key in (("no field check", "field"), ("canopy base height", "cbh"), ("tree counts", "tops"), ("east edges", "gap")):
        assert f"{words} ({at[key]})" in line, words


def test_the_roof_check_is_reported_once_the_last_run_is_in(tmp_path):
    got = text(later(), tmp_path); assert "80 to 86 percent" in got and "rims of some large" in got
    before = copy.deepcopy(RESULTS); before["runs"]["tiles"] = {"start": "2026-12-29 09:00:00", "end": "2026-12-29 15:00:00", "minutes": 360.0}
    assert "80 to 86 percent" not in text(before, tmp_path)


def test_basin_drainage_reports_its_culverts_and_cuts_when_the_logs_give_them(tmp_path):
    r = later(flow_lines=[{"stream_order": 1, "miles": 4321.5}, {"stream_order": 2, "miles": 1000.0}]); r["runs"]["hydro"] = {"start": "2026-12-31 01:00:00", "end": "2026-12-31 05:00:00", "minutes": 240.0}
    r["drainage"] = {"watersheds": 64, "acres": 205610, "culverts": 5117, "acres_from_2010": 1302, "paths": 4065, "flow_lines": 12345, "miles": 5322}; got = text(r, tmp_path)
    assert "12,345 flow lines that total 5,323 miles" in text({**r, "drainage": {**r["drainage"], "miles": 5323}}, tmp_path)          # the total the run logged, not the sum of rounded rows
    assert "5,117 culverts" in got and "4,065 more paths" in got and "12,345 flow lines that total 5,322 miles" in got and "1,302" not in got          # the acres filled from 2010 cover whole blocks, not the watersheds, so they are not printed
    r["drainage"] = {**r["drainage"], "culverts": None, "paths": None, "acres_from_2010": None}; got = next(x for x in text(r, tmp_path).split("\n") if "The Basin has" in x)
    assert "5,322 miles" in got and "None" not in got and "more paths" not in got and "filled from" not in got


def test_the_slides_looked_at_follow_the_count_and_the_cliff_beside_a_gap_is_a_known_issue(tmp_path, now):
    r = later(); slides = next(k for k in r["ground_change"] if "slide" in k["kind"]); debris = next(k for k in r["ground_change"] if "debris" in k["kind"]); slides["sites"], debris["sites"] = 13, 4; got = text(r, tmp_path)
    assert "all 17 possible slides" in got and "The other 13 may be errors in the 2010 or the 2022 surface" in got and "A cliff beside a hole in the 2022 ground can be labeled a slide" in now


def test_the_stream_comparison_and_the_basin_flow_map_come_with_the_basin_run(tmp_path, now):
    r = later(flow_lines=[{"stream_order": 1, "miles": 4321.5}, {"stream_order": 2, "miles": 1000.0}]); got = text(r, tmp_path)
    assert "94 percent of the length has a flow line within 30 meters" in got and "155 miles" in got and "Figure 4. Flow lines across the Basin" in got and "Flow lines cross lakes as straight lines" in now
    got = text(later(flow_lines=None), tmp_path); assert "perennial streams" not in got and "155 miles" not in got and "Figure 4. Flow lines in the Wood Creek watershed" in got


MARKED = [{"stream_order": 1, "miles": 1407.4, "lake_miles": 80.2, "marked_lines": 500, "marked_miles": 85.0, "marked_lake_miles": 70.0}, {"stream_order": 2, "miles": 938.2, "lake_miles": 40.1, "marked_lines": 200, "marked_miles": 45.0, "marked_lake_miles": 38.0}]


def test_lake_crossings_come_from_the_layer_once_it_marks_them(tmp_path):
    got = text(later(flow_lines=MARKED, drainage=None), tmp_path)
    assert "120 miles of flow lines, 5 percent of the total, lie inside mapped lakes and ponds other than Lake Tahoe" in got and "155 miles" not in got
    assert "The in_lake field marks the 700 lines that are more than half inside one" in got and "Those lines hold 108 of the 120 miles, along with 22 miles outside a lake" in got and "lake_ft" in got
    assert "Miles in lakes" in got and "Leave out the lines where in_lake is Yes" in got and "Erase the lines inside lake polygons" not in got
    plain_run = text(later(flow_lines=[{"stream_order": 1, "miles": 4321.5}]), tmp_path); assert "Erase the lines inside lake polygons" in plain_run and "Miles in lakes" not in plain_run and "The in_lake field marks" not in plain_run


def test_the_appendix_shows_how_to_rebuild_the_flow_lines_alone(how_to):
    t, code = how_to; assert any("lidar_server.py flowlines" in c for c in code)


def test_the_lake_miles_add_up_as_a_reader_would_add_them(tmp_path):
    rows = [{"stream_order": 1, "miles": 3028.5, "lake_miles": 156.5, "marked_lines": 891, "marked_miles": 155.8, "marked_lake_miles": 136.9}]
    got = text(later(flow_lines=rows, drainage=None), tmp_path); assert "Those lines hold 137 of the 156 miles" in got and "The other 19 miles are on lines" in got          # 137 and 19 make 156


def test_the_run_record_reaches_the_basin_runs_and_the_lake_marks(tmp_path):
    r = later(flow_lines=MARKED, drainage=None); r["runs"]["flowlines"] = {"start": "2027-01-01 08:09:45", "end": "2027-01-01 08:10:12", "minutes": 0.4}; got = text(r, tmp_path); places = sum(k["sites"] for k in r["ground_change"])
    assert f"Dec. 31\nGround change and drainage for the whole Basin, on the server\n{places:,} places where the ground changed, and 2,346 miles of flow lines" in got
    assert "Jan. 1, 2027\nFlow lines joined again to mark the ones that cross lakes\n700 lines marked" in got and "flowlines\nJoins the flow lines again and marks lakes\nJan. 1, 2027, 08:10\nUnder 1" in got
    del r["runs"]["flowlines"]; got = text(r, tmp_path)          # a later full run marks lakes in hydro itself, so this step is not one that is missing
    assert "Flow lines joined again" not in got and "flowlines\nJoins" not in got and "Not yet run on the server" not in got
    assert "for the whole Basin, on the server" not in text(later(flow_lines=None), tmp_path)
