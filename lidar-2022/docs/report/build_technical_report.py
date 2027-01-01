"""Builds the 2022 LiDAR technical report as a Word file: how each layer was made, what was found, known issues, and metadata for every layer.

    python docs\\report\\build_technical_report.py [out.docx]

Numbers come from results.json in this folder, which scripts/summarize_results.py makes after a run. Settings come from config.yaml and layer
descriptions from metadata.yaml. A sentence about roofs, or about a stage that has not been run, changes when results.json does. Numbers typed here are
from dated tests and one-time checks that a rerun does not repeat. The Word writing is in build_report.py.
"""
import json
import sys
from pathlib import Path
from xml.sax.saxutils import escape

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path[:0] = [str(HERE), str(ROOT / "scripts")]
import build_report as br
from build_report import bullets, code, date, h2, image, p
from write_metadata import describe

TITLE = "Lake Tahoe Basin 2022 LiDAR: Technical Report"
ROOFS_FROM = "2026-12-30"           # tiles processed from this day on have roofs left out of the canopy
CONFIG = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
META = yaml.safe_load((ROOT / "metadata.yaml").read_text(encoding="utf-8"))
SECTIONS = ["About this report", "Source data and tile selection", "Ground surface, top surface, and canopy height", "Clouds, smoke, and birds", "Roofs", "Slope, hillshade, and terrain",
            "Canopy cover, height, and understory share", "Height statistics", "Treetops and crowns", "Canopy gaps", "Ground change, 2010 to 2022", "Drainage", "Building and pavement tests",
            "Canopy fuels and the wildfire package", "Known issues", "Run record", "How to rerun or update", "References", "Appendix A. Layer catalog and metadata", "Appendix B. Settings", "Appendix C. Largest ground change places",
            "Appendix D. Point clouds, code, and how to run it again"]
R, tables = {}, [0]

n = lambda v: f"{v:,.0f}"
pct = lambda v: f"{v:.0f} percent"
share = lambda v: f"{v:.1f}%"
acres = lambda v: f"{v:,.0f} acres"


def roofs_out(stage="tiles"):
    """True when this stage ran on tiles that have no roofs in the canopy."""
    t, s = R["runs"].get("tiles"), R["runs"].get(stage); return bool(t and s and t["start"] >= ROOFS_FROM and (stage == "tiles" or s["start"] >= t["end"]))


def roof_note(stage):
    return "" if roofs_out(stage) else " These numbers were made before roofs were removed and will change slightly."


def table(rows, widths, title, keep=None):
    tables[0] += 1; br.table(rows, widths, f"Table {tables[0]}. {title}", keep)


def section(i):
    """Heading i of SECTIONS, with a bookmark the contents list links to."""
    t = SECTIONS[i]; k = len(br.body); p(t if t.startswith("Appendix") else f"{i + 1}. {t}", "Heading1", "<w:pageBreakBefore/>" if t.startswith(("Appendix A", "Appendix D")) else "")
    br.body[k] = br.body[k].replace("</w:pPr>", f'</w:pPr><w:bookmarkStart w:id="{100 + i}" w:name="s{i}"/>', 1).replace("</w:p>", f'<w:bookmarkEnd w:id="{100 + i}"/></w:p>')


def contents():
    for i, t in enumerate(SECTIONS):
        link = f'<w:hyperlink w:anchor="s{i}"><w:r><w:rPr><w:color w:val="0072CE"/></w:rPr><w:t xml:space="preserve">{escape(t if t.startswith("Appendix") else f"{i + 1}. {t}")}</w:t></w:r></w:hyperlink>'
        br.body.append(f'<w:p><w:pPr><w:spacing w:before="0" w:after="30"/></w:pPr>{link}</w:p>')


def brief(inputs, outputs, code, settings, *stages):
    ran = "; ".join(f"{s}, {date(R['runs'][s]['end'])}" for s in stages if s in R["runs"]); missing = [s for s in stages if s not in R["runs"]]
    if missing:
        ran += ("; " if ran else "") + ", ".join(missing) + ": not yet run on the server"
    table([["Item", "Details"], ["Inputs", inputs], ["Outputs", outputs], ["Code", code], ["Settings (Appendix B)", settings], ["Latest full run", ran]], [2000, 7360], "In brief: " + BRIEF[0])


BRIEF = [""]

# ---------------------------------------------------------------------------
# Known issues: key, section, name, what it affects, state, what to do
# ---------------------------------------------------------------------------
ISSUES = [
    ("gap", 1, "No 2022 data along the northeast and east edges", "Every layer except drainage. {missing} acres of land inside the TRPA boundary have no canopy data. Those tiles are not in any of the three USGS work units.", "Open", "Decide on another source for the gap. The 2010 LiDAR covers it."),
    ("archive", 1, "The TRPA archive is missing 36 tiles", "Nothing in these layers. The four tiles that were needed came from USGS, but other users of the archive will not have them.", "Open", "Copy source_laz_extra into the archive: 11SKD4208, 11SKD4109, 11SKD4152, and 11SKC4092. Download the other 32 (Appendix D)."),
    ("hag", 1, "The height-normalized point clouds come in two forms", "Anyone who opens LAZ_HAG. In the 170 largest files, Z is height above ground. In the other 982, Z is elevation and HeightAboveGround holds the height.", "Handled", "Check for the HeightAboveGround field before using a file. The processing here reads both."),
    ("grid", 1, "The 30-meter grid origin was not confirmed", "Lining up cell for cell with other modelers' 30-meter rasters. The wildfire package is not affected, because it uses LANDFIRE's grid.", "Open", "Compare the origin (730000, 4290000) with the partner grid before combining rasters. A change means rerunning every tile."),
    ("field", 6, "No layer has been checked in the field", "All forest layers. USGS tested its ground surface, not these products.", "Open", "Compare cover, height, and treetops with plots measured between about 2020 and 2024."),
    ("smooth", 2, "The ground surface was made for measuring height", "Terrain work with dtm_1m. It is lightly smoothed and filled up to 10 meters from ground points.", "By design", "Use the 2022 bare earth raster in SDE for general terrain work."),
    ("edge", 2, "False ground at slanted survey edges", "Ground, slope, and hillshade near Crystal Bay and Incline Village and along the outer edge. A flat band up to 10 meters wide covered real ground in the next tile.", "{edge}", "Nothing to do for layers made on or after Dec. 30, 2026. Do not use older copies."),
    ("clouds", 3, "Clouds, smoke, and birds were not marked by USGS", "Canopy height, maximum height, and treetops. Clouds looked like very tall trees.", "Fixed", "Ground that only one flight line covers cannot be judged, so a few false returns may remain."),
    ("max", 7, "Very high maximum heights are often false", "chm_1m and the max layers. Above about 60 meters, a wire, a bird, or a cliff edge is more likely than a tree.", "Handled", "Use the 95th percentile (p95_30m) for canopy height."),
    ("roofs", 4, "USGS did not mark buildings", "Cover, height, understory share, trees, and fuels in developed areas. Roofs read as flat, solid canopy.", "{roofs}", "Roofs under trees and the rims of some large roofs remain. Use the canopy layers for blocks and larger areas in neighborhoods."),
    ("objects", 6, "Decks, wires, and parked trucks can count as canopy", "Canopy layers in developed areas, one or a few cells at a time.", "Open", "Do not read single 1-meter cells as proof of a tree."),
    ("cover", 6, "The 30-meter and 1-meter cover layers do not average to the same value", "Any cutoff applied to cover. Across the Basin, 30-meter cover averages {cover_diff} points more than the 1-meter cells, because crowns catch more pulses than open ground.", "By design", "Pick one version before comparing with a standard, and say which one was used."),
    ("allgt2", 7, "The all-return statistics are lower than tree height", "Layers starting with all_. They include low returns near the ground.", "By design", "Use the gt2 layers to describe trees."),
    ("shape", 7, "Skewness and kurtosis are unstable in open cells", "The skew and kurt layers. A few tall returns in an open cell give very large values.", "By design", "Leave out open cells, or cap the values, before modeling."),
    ("aspect", 5, "Two aspect layers use different norths", "aspect_deg_10m is measured from UTM grid north, and the 30-meter aspect from true north. They differ by less than 2 degrees in the Basin.", "By design", "Do not mix them where 2 degrees matters."),
    ("hsp", 5, "Slope position comes in two versions", "Any model that uses slope position. A parenthesis in the published R code appears to be misplaced, and the two versions have very different ranges.", "Open", "Ask SIG which version its model expects."),
    ("tops", 8, "Treetops are not a count of trees", "TreeTops and TreeCrowns. Trees under the canopy are missed, touching crowns can merge, and the two sets of rules tested differ by about a factor of two.", "Open", "Do not report trees per acre until the layer is scored against field trees."),
    ("ofo", 8, "The tree rules were built on drone photos", "TreeTops and TreeCrowns. The Open Forest Observatory does not publish settings for airborne LiDAR.", "Open", "Tune the rules once field trees are available."),
    ("onroof", 8, "Some treetops sit on buildings", "{on_building} treetops fall on buildings mapped in 2019. Some are trees over a roof and some are parts of roofs.", "{onroof}", "Filter on the on_building field when counting trees in neighborhoods."),
    ("gaps", 9, "Canopy gaps include land that is naturally open", "CanopyGaps. Meadow, granite, shrubs, burned areas, and ski runs all count.", "By design", "Use acres and location to pick out openings within forest. The width and size cutoffs are TRPA starting points."),
    ("mosaic2010", 10, "The 2010 raster is joined from pieces 1 meter apart", "Ground change, and any other use of the 2010 bare earth on slopes. On a 30-degree slope, 1 meter sideways looks like 0.6 meters of cut or fill.", "Handled", "The offsets are taken out here. Other comparisons with the 2010 raster need the same step."),
    ("broken2010", 10, "The archive copy of the 2010 bare earth cannot be opened", "Anyone who opens the 2010 file in the archive. Its .ige and .rde data files are missing.", "Open", "Use the 2010 bare earth raster in SDE, and restore or remove the archive copy."),
    ("culverts2010", 10, "Culvert cuts in 2010 look like thin fill", "The 2-meter change raster. The 2010 surface has culverts cut through road fills, and 2022 does not.", "Handled", "They are left out of the mapped places but still show in the raster."),
    ("lookalike", 10, "Snow, brush, and cliffs can look like moved ground", "Ground change places. Snowbanks may also sit in the 2022 ground above about 2,900 meters.", "Handled", "These places are labeled Likely snow or Uncertain. Leave both out of totals."),
    ("hole2022", 10, "A cliff beside a hole in the 2022 ground can be labeled a slide", "Ground change places. One place on a cliff at about 3,000 meters (38.8657, -119.8858) sits against a hole in the 2022 ground. The final run labels it a possible slide. It does not look like one.", "Open", "Look at the 2022 ground for missing cells before trusting a possible slide on a cliff."),
    ("small", 10, "Small and narrow changes are missed", "Ground change places. Changes under about 0.5 meters deep or 6 meters wide are not found.", "By design", "Use a site survey for small projects."),
    ("leads", 10, "Ground change places are leads, not findings", "The cause of every place is a first guess. No geologist or permit reviewer has looked at them.", "Open", "Review {review} places, largest first, and fill in staff_review."),
    ("pipes", 11, "Flow lines leave out storm drains and some culverts", "Flow direction, accumulation, and flow lines, mostly in developed areas.", "Open", "Compare with TRPA's culvert and storm drain records. Check a crossing before relying on it."),
    ("edge2010", 11, "2010 ground fills the northeast edge", "Drainage near Incline Village. It lets creeks keep their headwaters, but it is 12 years older.", "By design", "Do not use the hydro-enforced surface for elevation there."),
    ("moved", 11, "Channels that were moved stay filled", "Drainage along the Upper Truckee River. The old channel is not opened, because the river was moved.", "By design", "None."),
    ("lakes", 11, "Flow lines cross lakes as straight lines", "Flow lines and stream order inside lakes and ponds other than Lake Tahoe. A lake is treated as flat, so each stream that enters one runs straight to the outlet beside the others.", "By design", "{lakes_do}"),
    ("paving", 12, "Laser strength alone does not separate pavement", "Any update of impervious surface. It was right about 72 percent of the time on the test tile.", "Open", "Add aerial imagery with a near-infrared band, taken close to 2022."),
    ("cbh", 13, "Canopy base height is not believable", "cbh_30m, cbh_landfire_units, and their difference layers. Most cells sit at the 2-meter minimum the method allows.", "Do not use", "Do not publish, share, or model with it. Use LANDFIRE."),
    ("fuelcal", 13, "Bulk density and fuel load are not calibrated", "The cbd and cfl layers. Leaf mass comes from conifers in the Pacific Northwest, and wood density is assumed.", "Open", "Treat them as patterns, not amounts, until they are compared with field fuel data."),
    ("lfdate", 13, "LANDFIRE is newer than the survey", "The difference layers. Fire and treatment after summer 2022 show up as differences.", "By design", "Read large differences together with fire and treatment records."),
]


def issue_text(s):
    b = R["basin"]; g = R["ground_change"] or []
    return (s.replace("{missing}", n(b["land_acres"] - b["data_acres"])).replace("{cover_diff}", n(b["mean_all_cells"]["cover_30m"] - R["rasters"]["basin_1m/cover_1m"]["mean"])).replace("{on_building}", n(R["trees"]["trees_on_buildings"])).replace("{review}", n(sum(k["sites"] for k in g if to_review(k))))
            .replace("{edge}", "Fixed" if roofs_out("basin1m") else "Fixed in the code, final layers pending").replace("{roofs}", "Fixed" if roofs_out("merge") and roofs_out("vegetation") else "Fixed in the code, final layers pending")
            .replace("{onroof}", "Handled" if roofs_out("vegetation") else "Final layers pending")
            .replace("{lakes_do}", "Leave out the lines where in_lake is Yes before mapping streams, and subtract lake_ft before adding up their length." if marked() else "Erase the lines inside lake polygons before mapping streams or adding up their length."))


def marked():
    """Whether the flow line layer marks lake crossings, which it does from the first run of hydro or flowlines after Dec. 31, 2026."""
    return bool(R["flow_lines"]) and "lake_miles" in R["flow_lines"][0]


def issues(*keys):
    at = {k[0]: i + 1 for i, k in enumerate(ISSUES)}; p("**Known issues:** " + "; ".join(f"{at[k]} ({ISSUES[at[k] - 1][2][0].lower() + ISSUES[at[k] - 1][2][1:] if not ISSUES[at[k] - 1][2].startswith(('USGS', 'LANDFIRE', 'Clouds')) else ISSUES[at[k] - 1][2]})" for k in keys) + ".")


to_review = lambda k: not k["kind"].startswith(("Uncertain", "Likely snow"))


def lakes_check(f):
    """Flow line length inside lakes: from the layer once it marks them, and before that from the one-time check of Dec. 31, 2026."""
    if not marked():
        return "**Lakes add length.** About 155 miles of flow lines, 5 percent of the total, lie inside mapped lakes and ponds other than Lake Tahoe."
    total = lambda k: sum(x[k] for x in f); lake, on, miles = total("lake_miles"), total("marked_lake_miles"), (R.get("drainage") or {}).get("miles") or total("miles")
    return (f"**Lakes add length.** {n(lake)} miles of flow lines, {100 * lake / miles:.0f} percent of the total, lie inside mapped lakes and ponds other than Lake Tahoe. The in_lake field marks the {n(total('marked_lines'))} lines that are more than half inside one. "
            f"Those lines hold {n(on)} of the {n(lake)} miles, along with {n(total('marked_miles') - on)} miles outside a lake. The other {n(round(lake) - round(on))} miles are on lines that only start or end in a lake. The lake_ft field gives the feet inside a lake for every line.")


def class_rows(rows, unit):
    name = lambda c: f"Under {c['to']} {unit}" if not c["from"] else f"{c['from']} {unit} or more" if c["to"] is None else f"{c['from']} to {c['to']} {unit}"
    return [[name(c), n(c["acres"]), share(c["pct"])] for c in rows]


def stat(key):
    """Typical values of a raster, for the catalog."""
    r = R["rasters"].get(key)
    if not r:
        return ""
    f = lambda v: f"{v:,.0f}" if abs(v) >= 100 else f"{v:.3f}".rstrip("0").rstrip(".") if abs(v) < 1 else f"{v:.1f}"
    if "p10" in r:
        return f"{f(r['median'])} ({f(r['p10'])} to {f(r['p90'])})"
    if "min" in r:
        return f"{f(r['median'])} (all: {f(r['min'])} to {f(r['max'])})"
    if "p90" in r:
        return f"{f(r['median'])} (90th: {f(r['p90'])})"
    return f"Mean {f(r['mean'])}" if "mean" in r else ""


# ---------------------------------------------------------------------------
# Sections
# ---------------------------------------------------------------------------

def about():
    section(0)
    p("This report is for people who will use, check, or rerun TRPA's 2022 LiDAR layers. It records how each layer was made, what was found, how it was checked, and what is known to be wrong or uncertain. The shorter methods and results report is the better place to start for everyone else.")
    p("Each analysis has its own section with the same parts: inputs, outputs, settings, method, results, checks, and known issues. Section 15 lists every known issue in one table. Appendix A describes every layer. Appendix D says where the point clouds and the code are, and how to run it again.")
    late = roofs_out("vegetation") and roofs_out("merge")
    rows = [["Analysis", "Where the numbers come from", "State"],
            ["Ground, top surface, and terrain", when("basin1m", "terrain"), "Final" if roofs_out("basin1m") else "One more run will trim false ground at survey edges"],
            ["Canopy cover, height, and statistics", when("merge", "heights", "structure1m"), "Final" if late else "One more run will take roofs out"],
            ["Trees and canopy gaps", when("trees", "gaps"), "Preliminary until checked in the field" + ("" if late else ". One more run will take roofs out")],
            ["Ground change", when("change") if "change" in R["runs"] else "Full Basin run on a workstation, Dec. 29, 2026", "Screening only until staff review the places"],
            ["Drainage", when("hydro") if "hydro" in R["runs"] else "Test on one watershed, Dec. 29, 2026", "Preliminary" if "hydro" in R["runs"] else "Test only. The Basin run is next"],
            ["Buildings and pavement", "Test on one tile, Dec. 29, 2026", "Test only. No layer was made"],
            ["Canopy fuels", when("fuels"), "Experimental. Do not use base height"]]
    table(rows, [2900, 3560, 2900], "Where each analysis stands")
    p(f"Acres and percentages in the text cover land inside the TRPA boundary, without Lake Tahoe. Appendix A also gives typical values for each raster. Those cover every cell with data, including the 500-meter buffer outside the boundary, so they differ a little. Numbers from processing runs were read from the run logs and the rasters on {date(R['made'])}.")
    p("**Contents**", None, "<w:keepNext/><w:pageBreakBefore/>"); contents()


def when(*stages):
    d = sorted({R["runs"][s]["end"][:10] for s in stages if s in R["runs"]}); return "Server run of " + " and ".join(date(x) for x in d)


def source():
    section(1); BRIEF[0] = "source data"; b, t = R["basin"], R["tiles"]
    brief("USGS 3D Elevation Program point cloud, project CA_SierraNevada_B22, from the TRPA archive and USGS", "List of tiles to process, with their coordinate systems and point counts", "scripts/lidar_server.py preflight; scripts/fetch_extra_tiles.py; src/lidar.py", "lidar.aoi, lidar.aoi_buffer_m, crs.working", "check", "preflight")
    h2("Method")
    p("The header of every tile in the archive was read for its extent, coordinate system, and point count. Tiles that touch the TRPA boundary or a 500-meter buffer around it were kept. The buffer keeps crowns and slope calculations whole at the edge.")
    p("The Basin sits where two UTM zones meet, so tiles come in both. Points in each tile were moved to NAD83 UTM zone 10 North as they were read. The LAZ files themselves were not changed.")
    h2("Results")
    table([["Item", "Value"], ["Tiles checked", "17,464: 17,460 in the archive and 4 downloaded from USGS"], ["Tiles used", "1,643: 1,639 from the archive and 4 downloaded from USGS"], ["Size and points", "157.1 gigabytes; 33.2 billion points"],
           ["Coordinate systems", "979 tiles in UTM zone 10 (EPSG 6339) and 664 in zone 11 (EPSG 6340)"], ["Point density", "Median 21.8 points per square meter; 10th percentile 2.7; 90th percentile 40.7"], ["Ground points", "Median 11.4 percent of points, from a sample of 25 tiles"],
           ["Tiles with land results", f"{n(t['land_tiles'])}. The rest have too few ground points, mostly because they are open lake"], ["Land inside the TRPA boundary", acres(b["land_acres"])], ["Land with canopy data", f"{acres(b['data_acres'])} ({share(100 * b['data_acres'] / b['land_acres'])})"], ["Land without data", acres(b["land_acres"] - b["data_acres"])]],
          [3000, 6360], "Tiles, points, and coverage")
    bullets(["**The Basin was flown in summer.** USGS gives one range of dates for each work unit, and together they run from Nov. 2021 to Aug. 2022. Time stamps in the points of all 1,152 land tiles show the Basin itself was flown June 2 to Aug. 24, 2022. Deciduous trees should be in leaf, except perhaps at high elevation in early June.",
             "**Many places were flown more than once.** Of 26 tiles checked closely, 17 were flown on two or more days, up to 11 weeks apart. That overlap is what makes the cloud check in Section 4 possible.",
             "**Thirty-six tiles never reached the archive.** Four of them were needed. They added 347 acres of land, most of it just south of the lake. Appendix D has the details."])
    h2("Checks")
    p("The move from zone 11 to zone 10 was tested in every tile and was exact to less than 0.1 millimeters. The four downloads match the file sizes USGS publishes. The ground class and height units were confirmed on a sample of 25 tiles before the first run.")
    issues("gap", "archive", "hag", "grid")


def surfaces():
    section(2); BRIEF[0] = "surfaces"; r = R["rasters"]
    brief("LAZ tiles", "dtm_1m, dsm_1m, and chm_1m; height-normalized LAZ; 1-meter tiles", "scripts/lidar_server.py tiles and basin1m; src/lidar.py", "lidar.dtm_res_m, lidar.dtm_max_fill_m, lidar.max_hag_m", "tiles", "basin1m")
    h2("Method")
    bullets(["**Ground surface.** The average elevation of points USGS classified as ground, in each 1-meter cell. Empty cells take the value of the nearest ground point, and the surface is smoothed with a 3 by 3 average. Cells more than 10 meters from a ground point are left empty.",
             "**Survey edges.** Where the survey ends on a slant, the fill would run past the last points. The ground is cut back to where there are points of any kind.",
             "**Height above ground.** Each point's elevation minus the ground surface under it. Points classified as noise (classes 7 and 18) and points more than 80 meters up are dropped.",
             "**Top surface.** The highest first return in each cell, including roofs, bridges, and water.",
             "**Canopy height.** The highest first return above ground in each cell, without roofs, water, and bridges. An empty cell with at least five neighbors that have data takes their average.",
             "**Basin-wide rasters.** Tiles share one 1-meter grid, so they join without resampling."])
    h2("Results")
    p(f"Average canopy height over all 1-meter cells, open ground included, is {r['basin_1m/chm_1m']['mean']:.1f} meters. The ground surface is empty over open water and wherever the survey has no ground points nearby.")
    p("**One meter is the right cell size for this survey.** On three test tiles, 28 to 41 percent of half-meter cells had no ground point, against 5 to 15 percent of 1-meter cells. Treetops and roofs are found on half-meter surfaces, because more pulses reach the top of the canopy.")
    h2("Checks")
    bullets([(HERE / "elevation_check.txt").read_text(encoding="utf-8").strip(),
             "The false ground at survey edges showed up where a flat band in one tile covered real ground in the next. On the two-tile test of Dec. 30, 2026, 383 square meters were trimmed from one tile and none from the other."])
    issues("smooth", "edge")


def clouds():
    section(3); BRIEF[0] = "clouds, smoke, and birds"; t = R["tiles"]; tr_ = R["trees"]
    brief("Returns from overlapping flight lines", "False returns are marked as class 7 in the height-normalized LAZ and left out of every layer", "src/lidar.py, StrayReturns", "lidar.stray_returns", "tiles")
    p("**The problem.** The first Basin-wide tree run, on Dec. 28, 2026, mapped 34,525 treetops at 50 meters or taller and 22,059 at 60 meters or taller. Most were clouds or smoke that USGS had not marked as noise.")
    h2("Method")
    p("Flight lines overlap and cross the same ground at different times. A real treetop shows up in every line, and a cloud shows up in only one. A return is removed when all of these are true:")
    bullets(["It is at least 20 meters above ground.", "The other flight lines have at least 100 returns around that spot, in a block of 3 by 3 cells that are 2 meters wide.", "None of those returns is in the same 2-meter cube or one touching it."], 3)
    p("Clouds also reach down among the trees. A lower return is removed when it fails the same test and at least 10 returns from its own flight line were removed above it. Ground that only one flight line covers cannot be judged, so nothing is removed there. A height limit alone does not work, because it would leave the lower part of each cloud.")
    h2("Results")
    p(f"The check removed {n(t['stray'])} returns from {n(t['land_tiles'])} tiles, out of about {t['points_millions'] / 1000:.0f} billion. They are concentrated: {n(t['stray_tiles_over_1000'])} tiles lost more than 1,000 returns, and the most in one tile was {n(t['stray_most'])}.")
    table([["Treetops", "Before, Dec. 28", "After, latest run"], ["50 meters and taller", "34,525", n(tr_["trees_50m_and_up"])], ["60 meters and taller", "22,059", n(tr_["trees_60m_and_up"])]], [3700, 2800, 2860], "Very tall treetops before and after the cloud check")
    h2("Checks")
    p("Four tiles were compared before and after. On the one with the most cloud, 1-meter cells above 50 meters fell from 8,419 to 42. On a tile with real trees that tall, they went from 1,341 to 1,331, so real trees were kept.")
    issues("clouds", "max")


def roofs():
    section(4); BRIEF[0] = "roofs"; t = R["tiles"]; full = roofs_out()
    brief("Returns, and TRPA's 2019 impervious layer for building footprints", "Roof returns are marked as class 6 in the height-normalized LAZ and left out of every canopy layer", "src/roofs.py", "lidar.roofs, vegetation.buildings", "tiles")
    p("**The problem.** USGS classified no buildings in this delivery, so roofs counted as flat, solid canopy. In one South Lake Tahoe tile they raised average canopy cover from 37 to 48 percent.")
    h2("Method")
    p("A roof stops every pulse. A crown lets some through to the ground. Only tiles with a mapped building are checked, on half-meter cells:")
    bullets(["**Find solid patches.** The lowest last return in each cell must be at least 2 meters up and nearly level with its neighbors, within 1.2 meters of roughness over a 2.5-meter window.",
             "**Keep the ones on mapped buildings.** At least 30 percent of the patch must sit on a building footprint.",
             "**Be stricter elsewhere.** Where no building is mapped, a patch must also cover at least 30 square meters, average under 25 meters high, and have at least 60 percent single returns.",
             "**Remove the returns.** Returns within 1.5 meters of a roof patch, and up to 1.5 meters above it, are marked as building. Crowns that hang over a roof are higher than that and stay."])
    p("First returns from roofs still count in the total that cover is a share of. Leaving them out would call a mostly roofed cell fully covered by its one tree. The ground and top surfaces are not affected.")
    h2("Results")
    if full:
        p(f"The check marked {t['roof'] / 1e6:,.0f} million returns as building in {n(t['roof_tiles'])} tiles. {n(R['trees']['trees_on_buildings'])} treetops still fall on mapped buildings, against 227,990 in the run before.")
    else:
        p("The Basin-wide run with roofs removed started on Dec. 30, 2026. It redoes the roughly 370 tiles that have mapped buildings. On the two-tile test that morning, 1,706,438 returns were marked in a South Lake Tahoe tile and 576,380 in a Tahoe City tile. Until the new run is in, the canopy, tree, and gap numbers in this report still include roofs. Buildings cover about 1 percent of the land, so Basin averages should change little.")
    image("f_roofs_removed.png", 6.0, "Two maps of canopy cover in a South Lake Tahoe neighborhood. Before, roofs are shaded like trees. After, roofs are blank and the trees remain", "Figure 1. Canopy cover in South Lake Tahoe before and after roofs were removed. Red outlines are buildings from the 2019 impervious layer.")
    h2("Checks")
    bullets((["After the Basin-wide run, five built-up tiles were checked: Meyers (10SBJ3805), South Lake Tahoe (11SKD4415 and 11SKD4314), Kings Beach (10SGJ5647), and Dollar Point (10SGJ5041). In each, 80 to 86 percent of the area more than 2 meters inside a mapped building is blank in the canopy height layer. "
              "In the two looked at closely, the rest is mostly tree crowns over roofs, plus the rims of some large or stepped roofs, clearest near Heavenly Village."] if full else []) +
            ["The rules were set on the South Lake Tahoe tile (10SGJ5910) and then tested on the Tahoe City tile (10SGJ4639). In both, about 95 percent of the marked first returns were single returns, which is what a hard surface gives. For trees the share was about a third.",
             "Returns left on mapped buildings were 35 percent single in South Lake Tahoe, so nearly all are trees. In Tahoe City it was 48 percent, so more roof may remain there.",
             "Two forest tiles with few buildings had one false roof between them."])
    issues("roofs", "objects")


def terrain():
    section(5); BRIEF[0] = "terrain"; b, r = R["basin"], R["rasters"]
    brief("dtm_1m; National Hydrography Dataset streams and lakes; Lake Tahoe shoreline", "slope_1m, slope_pct_1m, and hillshade_1m; 10 rasters in terrain_10m; terrain layers in height_stats_30m and sig_package", "scripts/lidar_server.py basin1m, terrain, and heights; src/terrain.py", "terrain.res_m, terrain.tpi_radii_m, terrain.water", "basin1m", "terrain", "heights")
    h2("Method")
    bullets(["**Slope** uses Horn's method on a 3 by 3 window. The 1-meter slope comes from the 1-meter ground. The 10-meter and 30-meter slopes come from ground averaged to those cells first, which smooths over small banks and road cuts.",
             "**Hillshade** uses light from the northwest at 45 degrees.",
             "**Aspect** is the downhill direction, clockwise from north. Slopes under 1 degree are flat and get -1. Northness and eastness are its cosine and sine.",
             "**Heat load** follows equation 1 of McCune and Keon (2002), from slope, aspect, and latitude.",
             "**Topographic position** is elevation minus the average within 150 or 500 meters.",
             "**Slope position** follows Murphy, Evans, and Storfer (2010). It adds up how a 30-meter cell compares with square windows from 27 down to 3 cells wide. One version weights each window equally. The other repeats the arithmetic in the published R code, where the largest windows dominate.",
             "**Distance to water** is a straight line to the nearest mapped stream, lake, or Lake Tahoe. Streams include ones that flow only part of the year."])
    h2("Results")
    p(f"Median slope is {pct(b['slope_median'])} on the 10-meter layer. Slopes of 50 percent or more cover {pct(b['slope'][-1]['pct'])} of the land. Table {tables[0] + 1} uses the classes on TRPA's slope map service and covers the {acres(b['slope_acres'])} with ground data.")
    table([["Slope", "Acres", "Share of land with ground data"], *class_rows(b["slope"], "percent")], [3600, 2400, 3360], "Land by slope class, 10-meter cells")
    p(f"Average slope is nearly the same on both layers, {b['mean_all_cells']['slope_pct_10m']:.0f} percent at 10 meters and {pct(r['basin_1m/slope_pct_1m']['mean'])} at 1 meter. Single cells can differ a lot, so use one layer throughout when counting acres by slope class.")
    h2("Checks")
    bullets(["On two 600-meter test windows, the median slope in 2022 was within 1 point of TRPA's 2010 slope.", "Slope, aspect, heat load, and slope position are tested on made-up surfaces with known answers. The heat load constants were compared with the spatialEco R package, not with the original paper."])
    issues("aspect", "hsp")


def structure():
    section(6); BRIEF[0] = "canopy cover, height, and understory share"; b, r = R["basin"], R["rasters"]
    brief("Height-normalized returns", "7 rasters in metrics_30m; cover_1m, cover5m_1m, and midcanopy_1m", "scripts/lidar_server.py tiles, merge, and structure1m; src/lidar.py; src/structure.py", "lidar.canopy_height_threshold_m, lidar.cover_secondary_threshold_m, lidar.mid_canopy_band_m, structure_1m.min_returns", "merge", "structure1m")
    h2("Method")
    bullets(["**Canopy cover.** First returns more than 2 meters above ground, as a percent of all first returns. A second layer uses 5 meters, which leaves out most shrubs.",
             "**Canopy height (p95).** The height below which 95 percent of returns above 2 meters fall, from half-meter bins.",
             "**Understory share.** Returns from 2 to 8 meters, as a share of all returns above 0.5 meters. Higher values suggest more ladder fuel.",
             "**Solid surface share.** First returns above 2 meters that were the only return of their pulse. Values near 1 suggest a roof or rock.",
             "**One-meter versions.** Cover and understory share are also counted in each square meter. A cell with fewer than 3 returns to divide by is empty.",
             "**Tile edges.** Each tile keeps counts, not percentages, so cells that two tiles share are added up exactly."])
    h2("Results")
    p(f"Median canopy cover is {pct(b['cover_median'])}. Cover is at least 40 percent on {pct(b['cover_40_pct'])} of the land." + roof_note("merge"))
    table([["Canopy cover above 2 meters", "Acres", "Share of land with data"], *class_rows(b["cover"], "percent")], [3600, 2400, 3360], "Land by canopy cover")
    p(f"Height is summarized on the {acres(b['height_acres'])} with at least 10 percent cover, where the median is {b['height_median']:.1f} meters.")
    table([["Canopy height (p95)", "Acres", "Share of land with at least 10% cover"], *class_rows(b["height"], "meters")], [3600, 2400, 3360], "Land by canopy height")
    image("f_maps.png", 6.0, "Two maps of the Lake Tahoe Basin: canopy cover, highest on the west shore, and canopy height, tallest on the west shore and lowest in Desolation Wilderness", "Figure 2. Canopy cover and canopy height at 30 meters.")
    bullets([f"**Shrubs and small trees matter for cover.** Across all cells, median cover is {pct(r['metrics_30m/cover_30m']['median'])} above 2 meters and {pct(r['metrics_30m/cover5m_30m']['median'])} above 5 meters.",
             f"**The two grids give different averages.** Cover averages {pct(r['basin_1m/cover_1m']['mean'])} on the 1-meter layer. The 30-meter layer averages {pct(b['mean_all_cells']['cover_30m'])}.",
             f"**Understory share** has a median of {r['metrics_30m/midcanopy_30m']['median']:.2f}. In a tenth of cells it is {r['metrics_30m/midcanopy_30m']['p90']:.2f} or more."])
    h2("Checks")
    bullets([f"Cover was calculated twice, by separate steps. The medians were {r['metrics_30m/cover_30m']['median']:.1f} percent in metrics_30m and {r['height_stats_30m/cover_gt2m_pct']['median']:.1f} percent in height_stats_30m, which skips cells with under 400 returns. Median understory share was {r['metrics_30m/midcanopy_30m']['median']:.2f} and {r['height_stats_30m/understory_frac_2_8m']['median']:.2f}.",
             "The 1-meter cover was tested on a tile with a median of 27 first returns in each cell. Two random halves of its points gave values 3.7 points apart on average.",
             "A 1-meter p95 was tried and dropped. It repeats the canopy height raster (correlation 0.996)."])
    issues("field", "cover", "objects")


def heights():
    section(7); BRIEF[0] = "height statistics"; b, r = R["basin"], R["rasters"]
    brief("Height-normalized returns; dtm_1m", "30 rasters in height_stats_30m and the same 30 on LANDFIRE's grid in sig_package", "scripts/lidar_server.py heights; src/heights.py", "heights.min_returns, heights.min_returns_gt2m, heights.sig_grid", "heights")
    h2("Method")
    p("For each 30-meter cell, eleven statistics describe the heights of returns that are not ground, noise, building, water, or bridge: mean, median, maximum, standard deviation, coefficient of variation, skewness, kurtosis, and the 10th, 25th, 75th, and 90th percentiles. There are two sets:")
    bullets(["**all_** uses every such return, including unclassified returns near ground level.", "**gt2_** uses only returns at 2 meters and above. Use this set to describe trees."])
    p("Percentiles come from quarter-meter bins and are accurate to 0.25 meters. The other statistics are exact. Kurtosis is 3 for a normal curve. A cell needs 400 returns to be reported, and 30 at 2 meters or above for the gt2 set. Both grids were calculated from the points in the same pass, so neither is a resampled copy.")
    h2("Results")
    keys = ["mean", "median", "max", "sd", "p10", "p25", "p75", "p90"]; names = {k: META["height_stats"][k]["name"] for k in keys}
    table([["Statistic (meters)", "All returns: middle cell", "2 meters and above: middle cell", "2 meters and above: 10th to 90th percentile of cells"],
           *[[names[k], f"{r[f'height_stats_30m/all_{k}']['median']:.1f}", f"{r[f'height_stats_30m/gt2_{k}']['median']:.1f}", f"{r[f'height_stats_30m/gt2_{k}']['p10']:.1f} to {r[f'height_stats_30m/gt2_{k}']['p90']:.1f}"] for k in keys]], [2900, 1900, 2060, 2500], "Height statistics across all cells with data")
    p(f"Inside the TRPA boundary, the median height is {b['gt2_median']:.1f} meters in the gt2 set and {b['all_median']:.1f} meters in the all set. Low returns cause the whole difference." + roof_note("heights"))
    h2("Checks")
    p("The statistics match a direct calculation on made-up points, and points split between overlapping tiles give the same result as one tile. Cover and understory share repeat the check in Section 7.")
    issues("allgt2", "shape", "max")


def trees():
    section(8); BRIEF[0] = "treetops and crowns"; t = R["trees"]
    brief("Height-normalized LAZ; dtm_1m; TRPA boundary; 2019 buildings", "TreeTops_LiDAR_2022 and TreeCrowns_LiDAR_2022", "scripts/lidar_server.py trees and vegetation; src/trees.py; src/vegetation.py", "vegetation.method, tree_test.methods.ofo_05m", "trees", "vegetation")
    h2("Method")
    bullets(["**Surface.** Canopy height at half a meter, with small gaps filled and light smoothing (a Gaussian blur of 0.5 meters).",
             "**Treetops.** A cell is a treetop when nothing taller lies within a circle around it. The radius is 0.0325 times the height, plus 0.25 meters. A 30-meter tree gets a radius of about 1.2 meters. The minimum height is 5 meters.",
             "**Crowns.** Each crown grows down from its treetop until it meets a neighbor or drops below 5 meters.",
             "**Blocks.** The Basin was worked in 1-kilometer blocks, with a 25-meter margin so crowns at block edges stay whole. A tree belongs to the block its top is in."])
    p("These are the settings the Open Forest Observatory (OFO) publishes, after Popescu and Wynne (2004). TRPA wrote its own code for them.")
    h2("Why these rules")
    p("On Dec. 24, 2026, the OFO rules and TRPA's earlier rules were run on six tiles that span the Basin's range of cover and height.")
    table([["Measure", "TRPA, 1 m", "TRPA, 0.5 m", "OFO, 1 m", "OFO, 0.5 m"], ["Treetops per acre, 5 m and taller", "26", "28", "54", "56"], ["Treetops per acre, 20 m and taller", "14", "15", "25", "24"],
           ["Median crown diameter (m)", "7.0", "6.2", "5.5", "5.1"], ["Tall tops within 2 m of another", "0%", "0%", "10%", "2%"]], [3160, 1450, 1450, 1650, 1650], "Tree detection on six test tiles")
    p("The OFO rules find about twice as many trees. At half a meter they rarely put two tops on one crown, which is why TRPA chose them. The test shows how the rules differ, not which is right.")
    h2("Results")
    p(f"The latest run mapped {n(t['trees'])} treetops. The median height is {t['median_height_m']:.1f} meters, and the median crown is {t['median_crown_diam_m']:.1f} meters across. Crowns cover {acres(t['crown_acres'])}." + roof_note("trees"))
    rows = [["5 meters and taller", n(t["trees"]), "100%"], *[[f"{k} meters and taller", n(t[f"trees_{k}m_and_up"]), f"{100 * t[f'trees_{k}m_and_up'] / t['trees']:.{1 if k < 40 else 2 if k < 50 else 3}f}%"] for k in (10, 20, 30, 40, 50, 60)], ["On a mapped building", n(t["trees_on_buildings"]), share(100 * t["trees_on_buildings"] / t["trees"])]]
    table([["Treetops", "Count", "Share"], *rows], [4200, 2700, 2460], "Treetops by height")
    h2("Checks")
    bullets(["A block gives the same trees it would give in one Basin-wide run, and the run stops if any tree repeats or is missing.", "No crown reached the end of the 25-meter margin, so none was cut.", "Treetops are linked to crowns one to one by tree_id."])
    issues("tops", "ofo", "onroof", "field")


def gaps():
    section(9); BRIEF[0] = "canopy gaps"; t = R["trees"]; g = R["gap_sizes"]
    brief("chm_1m; mapped water, roads, driveways, and buildings; TRPA boundary", "CanopyGaps_LiDAR_2022", "scripts/lidar_server.py gaps and vegetation; src/vegetation.py", "vegetation.gaps", "gaps", "vegetation")
    h2("Method")
    p("An opening is where the canopy is under 2 meters tall. It must be wide enough to hold a circle 12 meters across and cover at least 0.1 acre. Mapped water, roads, driveways, buildings, and other paving are left out first.")
    p("The width rule matters because spaces between trees connect. On four test areas of about 990 acres each, the largest opening held 45 to 100 percent of the gap area without the rule, and 10 to 53 percent with it.")
    h2("Results")
    p(f"The run found {n(t['gaps'])} gaps on {acres(t['gap_acres'])}. Most are small, and a few very large ones hold much of the area." + roof_note("gaps"))
    total = sum(x["acres"] for x in g); size = lambda x: f"{x['from']:g} acres and larger" if x["to"] is None else f"{x['from']:g} to {x['to']:g} acres"
    table([["Gap size", "Gaps", "Acres", "Share of gap area"], *[[size(x), n(x["gaps"]), n(x["acres"]), share(100 * x["acres"] / total)] for x in g]], [3160, 1900, 2000, 2300], "Canopy gaps by size")
    p(f"The {n(g[-1]['gaps'])} gaps of 100 acres and larger hold {pct(100 * g[-1]['acres'] / total)} of the gap area. They are mostly granite, meadow, and burned land rather than openings within forest.")
    h2("Checks")
    p("On made-up openings, gap sizes are right and do not depend on how the Basin is cut into blocks. On real data, the width rule was tested on four 2-kilometer squares.")
    issues("gaps", "field")


def change():
    section(10); BRIEF[0] = "ground change"; g = R["ground_change"]; rev = [k for k in g if to_review(k)]; moved = lambda k: k["cut_yd3"] + k["fill_yd3"]; vol = sum(map(moved, rev)); grade = next(k for k in g if "grading" in k["kind"]); slides = sum(k["sites"] for k in g if "slide" in k["kind"] or "debris" in k["kind"])
    brief("dtm_1m; DEM_BareEarth_LiDAR_2010 (2-meter cells, flown Aug. 2010); mapped buildings, paving, lakes, and streams; chm_1m", "lidar_ground_change_2010_2022_2m and GroundChange_LiDAR_2010_2022", "scripts/lidar_server.py change; src/change.py", "ground_change.rule", "change")
    h2("Method")
    bullets(["**Match the cells.** The 2022 ground is averaged to the 2-meter cells of the 2010 raster.",
             "**Line up the surveys.** An offset between two surveys shows up as height differences that follow the direction of the slope (Nuth and Kaab, 2011). The offset is measured in every 250-meter square. It averages 0.2 meters west and 0.4 meters north.",
             "**Take out the 2010 seams.** TRPA's 2010 raster was joined from rectangles that sit in one of four positions, exactly 1 meter apart. Each square is given its own position. Next to a seam, each cell takes the one that fits best.",
             "**Set the limit.** A cell counts when it changed at least 0.5 meters and at least four times the usual difference within about 100 meters. The usual difference is about 0.05 meters on flat ground and 0.5 meters on slopes over 30 degrees. Inside a large earthwork, the limit for that slope is used, so the work does not hide itself.",
             "**Group the cells.** Patches of at least 100 square meters that are within about 10 meters of each other form one place. A place needs 400 square meters and 200 cubic meters of cut plus fill.",
             "**Name a likely cause.** Slope, shape, roughness, vegetation, and nearby paving and streams give a first guess. A place that barely stands out from its surroundings is called uncertain. So is a place on rough rock, or one where at least 70 percent is under brush 1 to 6 meters tall."])
    h2("Results")
    table([["Likely cause", "Places", "Acres", "Cut (cubic yards)", "Fill (cubic yards)"], *[[k["kind"], n(k["sites"]), n(k["acres"]), n(k["cut_yd3"]), n(k["fill_yd3"])] for k in sorted(rev, key=lambda k: -moved(k)) + [k for k in g if not to_review(k)]]], [3760, 1000, 1000, 1800, 1800], "Every place found, by likely cause")
    p(f"Of {n(sum(k['sites'] for k in g))} places, {n(sum(k['sites'] for k in rev))} are worth a review. The rest are uncertain or look like snow. Likely grading makes up {pct(100 * moved(grade) / vol)} of the volume in the places to review.")
    bullets(["**The largest is northeast of Meyers.** About 20 acres changed, in the shape of an engineered cap. It may be the Meyers Landfill, which LT Info lists as capped in 2011 and 2012. The location still has to be confirmed.",
             "**Known projects show up.** The event center excavation in Stateline and the soil placed on the golf course match a June 2021 news report (Tahoe Daily Tribune, 2021). The Upper Truckee River beside the airport shows the old channel filled, and the dam at the former Incline Lake shows as removed.",
             f"**Slides are few and small.** Looking at all {n(slides)} possible slides, rockfalls, and debris flows by eye, four are convincing: near Luther Pass (38.8068, -119.9783), on the west shore (39.0517, -120.1261), in the southeast (38.8564, -119.9516), and on the west side (39.1361, -120.1813). The other {n(slides - 4)} may be errors in the 2010 or the 2022 surface."])
    p("Volumes are the difference between two surfaces. Soil that was dug up and put back at the same height does not count, and stockpiles do. Appendix C lists the largest places.")
    image("f_change_sites.png", 4.8, "Five rows of ground surfaces from 2010 and 2022 with a map of the change: a large graded site, an excavation, a filled river channel, a bluff failure, and a rock deposit", "Figure 3. Examples of ground change. Red is lower and blue is higher in 2022.")
    h2("Checks")
    bullets(["The largest places and every possible slide were looked at in both surfaces. That is how the 2010 seams, the thick alder, and the snowbanks were found and handled.", "The offset step recovers known shifts on made-up terrain, seams included.", "The places have not been compared with permits or visited."])
    issues("mosaic2010", "broken2010", "culverts2010", "lookalike", "hole2022", "small", "leads")


def drainage():
    section(11); BRIEF[0] = "drainage"; f = R["flow_lines"]
    brief("dtm_1m; DEM_BareEarth_LiDAR_2010; TRPA watersheds; mapped streams, lakes, and paving", "dtm_hydro_1m, flowdir_1m, flowacc_1m, and FlowLines_LiDAR_2022", "scripts/lidar_server.py hydro; src/hydro.py; ArcGIS Spatial Analyst", "hydro.rule, hydro.stream_acres", "hydro")
    h2("Method")
    p("LiDAR sees the top of a road, not the culvert under it, so every road fill acts like a dam. Each of TRPA's 64 watersheds is processed on its own, with a 150-meter buffer:")
    bullets(["**Reuse the 2010 culverts.** TRPA's 2010 surface already has culverts cut in. A cut is reused where 2022 still shows the fill, the cut is at least 0.5 meters deep, and part of it is on pavement. Short blockages on a mapped stream are opened too.",
             "**Leave moved channels alone.** A long filled channel means the stream was moved, so it stays filled.",
             "**Open what still ponds.** Ponds at least 0.15 meters deep and 20 square meters in area get a path out along the line with the least digging (Lindsay and Dhun, 2015). A path can be 60 meters long and cut through 6 meters of fill. It follows channels that were open in 2010.",
             "**Treat lakes as flat.** Streams run through lakes other than Lake Tahoe." + (" The flow line layer marks the lines that do, using the lakes, ponds, and reservoirs of the National Hydrography Dataset." if marked() else ""),
             "**Trace the water.** What is left is filled. Flow direction, flow accumulation, and stream order follow. A flow line starts where 5 acres drain to one path."])
    h2("Results")
    if f:
        miles = sum(x["miles"] for x in f); d = R.get("drainage") or {}; has = lambda *keys: all(d.get(k) is not None for k in keys)
        p((f"The Basin has {n(d['flow_lines'])} flow lines that total {n(d.get('miles') or miles)} miles." if has("flow_lines") else f"The Basin has {n(miles)} miles of flow lines.") + " They include ditches and swales, so this is not a count of stream miles."
          + (f" The run reused {n(d['culverts'])} culverts and other openings from the 2010 surface and cut {n(d['paths'])} more paths through road fills and other blockages." if has("culverts", "paths") else ""))
        if marked():
            table([["Stream order", "Miles", "Share", "Miles in lakes"], *[[str(int(x["stream_order"])), n(x["miles"]), share(100 * x["miles"] / miles), n(x["lake_miles"])] for x in f]], [2800, 2200, 2160, 2200], "Flow lines by stream order")
        else:
            table([["Stream order", "Miles", "Share"], *[[str(int(x["stream_order"])), n(x["miles"]), share(100 * x["miles"] / miles)] for x in f]], [3600, 2700, 3060], "Flow lines by stream order")
    else:
        p("This step has not been run for the whole Basin. It was tested on Wood Creek in Incline Village, where it reused about 330 culverts and other blockages from the 2010 surface, cut 270 more paths, and mapped about 21 miles of flow lines.")
    if f:
        image("f_flow_basin.png", 6.0, "Two maps of flow lines on shaded ground. Left, the whole Basin, with the larger streams drawn wider and an orange box around Wood Creek. Right, every flow line in the Wood Creek watershed, from its headwaters to the lake", "Figure 4. Flow lines across the Basin and in the Wood Creek watershed, Incline Village. The Basin map shows only lines that drain 40 acres or more.")
    else:
        image("f_flow.png", 6.0, "Two maps of flow lines on shaded ground. Left, the Wood Creek watershed from its headwaters to the lake. Right, the creek crossing SR 28 in its own channel, with smaller flow lines along streets", "Figure 4. Flow lines in the Wood Creek watershed, Incline Village.")
    h2("Checks")
    bullets(([  # one-time comparison of the Dec. 31, 2026 flow lines (23,857 lines) with NHD Flowline and the NHD lakes TRPA serves, on a 10-meter grid
             "**Mapped streams have a flow line.** On Dec. 31, 2026, the flow lines were compared with the NHD flowlines that TRPA serves, inside the 64 watersheds. Of 387 miles of perennial streams, 94 percent of the length has a flow line within 30 meters, and 98 percent within 60 meters. For 194 miles of named streams it is 93 and 98 percent. For 1,453 miles of ephemeral streams it is 65 and 80 percent. Trout Creek and Big Meadow Creek (77 percent within 30 meters) and Third Creek (81 percent) match least.",
             "**Most small flow lines are not in NHD.** Of the flow lines that drain more than 1 square mile, 86 percent of the length is within 30 meters of an NHD line. Of those that drain 5 to 40 acres, 48 percent is.",
             lakes_check(f)] if f else []) + [
             "On Wood Creek, an early version left the channel above SR 28, because fill blocked a short stretch beside lower ground. The rule for short blockages fixed it. The mapped flow now follows the creek to the lake.",
             "Flow accumulation is calculated by TRPA code because it is about 35 times faster. It gave the same value as ArcGIS in every cell compared."])
    issues("pipes", "edge2010", "moved", "lakes")


def buildings():
    section(12); p("Two tests on one South Lake Tahoe tile asked whether these points can update TRPA's 2019 impervious layer. No layer was made.")
    table([["Test", "Result"], ["Mapped buildings over 30 square meters", "716 in the tile; 44,739 buildings in the whole 2019 layer"], ["Roof found on at least a fifth of the footprint", "664 of 716 (93%)"], ["Roof found on at least half of the footprint", "506 of 716 (71%)"],
           ["Likely roofs not in the 2019 layer", "32"], ["Pavement sorted from other open ground by laser strength", "Right about 72% of the time"]], [5000, 4360], "Building and pavement tests")
    bullets(["**Buildings can be updated from the points.** Trees hide some roofs, and some buildings may be gone, so staff would review the changes.", "**Pavement needs aerial imagery too.** Laser strength alone is not good enough."])
    issues("paving")


def fuels():
    section(13); BRIEF[0] = "canopy fuels"; lf = {(x["landfire"], x["layer"]): x for x in R["landfire"]}; cut = CONFIG["fuels"]["cbh_trial_thresholds"]; bh = R["base_height"]
    brief("Height-normalized returns in 1-meter layers; LANDFIRE 2023 and 2025", "5 rasters in fuels_30m, 15 in fuels_landfire_grid, and 30 in sig_package", "scripts/lidar_server.py fuels; src/fuels.py", "fuels", "fuels")
    p("Spatial Informatics Group (SIG) is modeling wildfire for the Transportation Resilience Improvement Plan. These layers were made for that project and are not meant for other work.")
    h2("Method")
    bullets(["**Leaf and twig area.** For each 1-meter layer of a cell, the share of returns stopped there, out of those that reached it, gives plant area. The method is from Martin-Ducup and others (2025).",
             "**Fuel mass.** Plant area becomes mass with a leaf mass of 0.225 kilograms per square meter, based on western conifers in Berner and Law (2016), and an assumed wood density of 400 kilograms per cubic meter.",
             "**Bulk density** is the largest value in a 3-meter running average of the profile. **Fuel load** is the sum of the layers above canopy base height.",
             "**Canopy base height** is the lowest height, from 2 meters up, where bulk density reaches LANDFIRE's cutoff of 0.012 kilograms per cubic meter.",
             "**Forest** means at least 10 percent cover, LANDFIRE's rule. Other cells are 0."])
    p("Three things differ from the published R code. The scan angle comes from the point records, the running average leaves out layers under 2 meters, and base height uses LANDFIRE's definition.")
    h2("Comparison with LANDFIRE")
    label = {"cc": ("Canopy cover (%)", 1), "ch": ("Canopy height (m)", 1), "cbd": ("Canopy bulk density (kg/m³)", 3)}
    table([["Layer", "Version", "LiDAR average", "LANDFIRE average", "Average difference", "Typical size of difference"],
           *[[label[k][0], v[2:], f"{lf[v, k]['lidar_mean']:.{label[k][1]}f}", f"{lf[v, k]['landfire_mean']:.{label[k][1]}f}", f"{lf[v, k]['bias']:+.{label[k][1]}f}", f"{lf[v, k]['mae']:.{label[k][1]}f}"] for k in label for v in ("LF2023", "LF2025")]], [2560, 1000, 1400, 1500, 1400, 1500], "LiDAR and LANDFIRE where both map forest")
    c = lf["LF2025", "cc"]
    p(f"LiDAR classes {pct(c['pct_forest_lidar'])} of cells as forest and LANDFIRE 2025 classes {pct(c['pct_forest_landfire'])}. They agree on {pct(c['pct_forest_agree'])}. LiDAR shows more and taller canopy on average, but single cells differ in both directions. The comparison covers {n(c['cells'])} cells, including the buffer." + roof_note("fuels"))
    h2("Canopy base height does not work here")
    p("The result depends almost entirely on the cutoff. Raising it moves cells from the bottom of the canopy to the top without settling on a believable middle.")
    table([["Cutoff (kg/m³)", "Cells at the 2-meter minimum", "Median base height (m)", "Cells that never reach the cutoff"], *[[f"{k:.3f}" + (" (LANDFIRE)" if i == 0 else ""), f"{x['pct_at_floor']:.0f}%", f"{x['median_m']:.1f}", f"{x['pct_no_layer_reaches_it']:.0f}%"] for i, (k, x) in enumerate(zip(cut, bh))]], [2300, 2520, 2100, 2440], "Canopy base height at four cutoffs")
    h2("Checks")
    p("The equations recover a known fuel profile from made-up returns, and the grid lines up with LANDFIRE cell for cell. No fuel layer has been compared with field data.")
    issues("cbh", "fuelcal", "lfdate", "hsp")


def register():
    section(14); states = [issue_text(i[4]) for i in ISSUES]; count = lambda *s: sum(x.startswith(s) for x in states)
    p(f"This table lists all {len(ISSUES)} known issues, in the order of the sections above. **Open** means someone still has work to do. **Handled** means the processing allows for it, but users should know. **By design** means it follows from the method and will not change.")
    at = {k[0]: i + 1 for i, k in enumerate(ISSUES)}
    p(f"**The ones that matter most:** no field check ({at['field']}), canopy base height ({at['cbh']}), treetops used as tree counts ({at['tops']}), and the gap along the northeast and east edges ({at['gap']}). In all, {count('Open')} issues are open.")
    table([["No.", "Issue", "What it affects", "State", "What to do"], *[[str(k + 1), f"**{i[2]}** (Section {i[1] + 1})", issue_text(i[3]), states[k], issue_text(i[5])] for k, i in enumerate(ISSUES)]], [560, 2200, 3100, 1100, 2400], "Known issues")


STAGE_WORK = {"check": "Tests folders, software, and services", "preflight": "Reads tile headers and picks tiles", "tiles": "Makes surfaces and counts for each tile", "merge": "Joins 30-meter layers", "terrain": "Makes 10-meter terrain layers", "fuels": "Makes fuel layers and compares LANDFIRE",
              "heights": "Makes height statistics on two grids", "basin1m": "Joins 1-meter surfaces; makes slope and hillshade", "structure1m": "Makes 1-meter cover and understory share", "trees": "Finds treetops and crowns", "gaps": "Finds canopy gaps", "vegetation": "Writes the vegetation geodatabase",
              "change": "Compares 2010 and 2022 ground", "hydro": "Makes the drainage layers", "flowlines": "Joins the flow lines again and marks lakes", "publish": "Copies products to the project drive"}
ONLY_IF_RUN = {"flowlines"}          # hydro does this work itself, so a run without it is not missing a stage


def record():
    section(15); p("Processing ran on a TRPA server with 32 gigabytes of memory. Source tiles were only read, never changed."); f = R["flow_lines"]
    basin = [["Dec. 31", "Ground change and drainage for the whole Basin, on the server", f"{n(sum(k['sites'] for k in R['ground_change']))} places where the ground changed, and {n((R.get('drainage') or {}).get('miles') or sum(x['miles'] for x in f))} miles of flow lines"]] if f else []
    lakes = [["Jan. 1, 2027", "Flow lines joined again to mark the ones that cross lakes", f"{n(sum(x['marked_lines'] for x in f))} lines marked"]] if marked() and "flowlines" in R["runs"] else []
    table([["Date (2026)", "What ran", "What came of it"],
           ["Dec. 23 to 24", "First Basin-wide run, then fuels, height statistics, and the six-tile tree test", "Canopy base height failed its test. The OFO tree rules were chosen"],
           ["Dec. 28", "Added four tiles missing from the archive. First Basin-wide trees, gaps, and 1-meter cover", "Too many very tall trees, which turned out to be clouds"],
           ["Dec. 29", "Every land tile again with the cloud check. Slope in percent added", "Very tall treetops fell by about 90 percent. Roofs were still in the canopy"],
           ["Dec. 29", "Ground change for the Basin and drainage for Wood Creek, on a workstation", "Found the seams in the 2010 raster and false ground at survey edges"],
           ["Dec. 30", "Tiles with buildings again, with roofs removed and edges trimmed", "Finished" if roofs_out("vegetation") else "Running when this draft was written"], *basin, *lakes], [1400, 4300, 3660], "Run history")
    order = [s for s in STAGE_WORK if s in R["runs"]]
    table([["Stage", "What it does", "Latest full run finished", "Minutes"], *[[s, STAGE_WORK[s], f"{date(R['runs'][s]['end'])}, {R['runs'][s]['end'][11:16]}", f"{R['runs'][s]['minutes']:.0f}" if R["runs"][s]["minutes"] >= 1 else "Under 1"] for s in order]], [1400, 4260, 2600, 1100], "Latest full run of each stage")
    p("Finished tiles are reused, so a later run can take less time than a first one." + ("" if set(STAGE_WORK) - ONLY_IF_RUN <= set(R["runs"]) else " Not yet run on the server: " + ", ".join(s for s in STAGE_WORK if s not in R["runs"] and s not in ONLY_IF_RUN) + "."))
    v = {{"osgeo": "GDAL", "yaml": "PyYAML"}.get(k, k): x for k, x in R["packages"].items()}
    table([["Item", "Where or what"], ["Code, and how to run it", "Appendix D"], ["Software", "ArcGIS Pro Python, with " + ", ".join(f"{k} {x}".strip() for k, x in v.items())], ["Logs, tile lists, and settings of each run", "run_records in the product folder"], ["Numbers in this report", "run_records/results.json"], ["Automated tests", "The tests folder. They run on made-up data with known answers"]], [3200, 6160], "Code and records")


def rerun():
    section(16)
    p("Appendix D has the locations of the point clouds and the code, the commands to run, and a table of what to run after each kind of change. All settings are in config.yaml. Change them there, not in the code.")
    p("**Updating this report.** Its numbers and warnings come from results.json, so they change by themselves after a run. The wording was written for the numbers in this draft, so read the results sections again each time.")


def references():
    section(17)
    for t in ["Berner, L. T., and Law, B. E. (2016). Plant traits, productivity, biomass and soil properties from forest sites in the Pacific Northwest, 1999-2014. Scientific Data, 3, 160002. https://doi.org/10.1038/sdata.2016.2",
              "Lake Tahoe Info. Project 01.02.01.0030, Meyers Landfill. https://eip.laketahoeinfo.org/Project/FactSheet/01.02.01.0030",
              "Lindsay, J. B., and Dhun, K. (2015). Modelling surface drainage patterns in altered landscapes using LiDAR. International Journal of Geographical Information Science, 29(3), 397-411.",
              "Martin-Ducup, O., Dupuy, J.-L., Soma, M., and others (2025). Unlocking the potential of Airborne LiDAR for direct assessment of fuel bulk density and load distributions for wildfire hazard mapping. Agricultural and Forest Meteorology, 362, 110341. https://doi.org/10.1016/j.agrformet.2024.110341",
              "McCune, B., and Keon, D. (2002). Equations for potential annual direct incident radiation and heat load. Journal of Vegetation Science, 13, 603-606.",
              "Murphy, M. A., Evans, J. S., and Storfer, A. (2010). Quantifying Bufo boreas connectivity in Yellowstone National Park with landscape genetics. Ecology, 91(1), 252-261.",
              "Nuth, C., and Kaab, A. (2011). Co-registration and bias corrections of satellite elevation data sets for quantifying glacier thickness change. The Cryosphere, 5, 271-290.",
              "Open Forest Observatory. Individual tree detection tutorial. https://docs.openforestobservatory.org/tutorials/itd/1_detection/",
              "Popescu, S. C., and Wynne, R. H. (2004). Seeing the trees in the forest: Using lidar and multispectral data fusion with local filtering and variable window size for estimating tree height. Photogrammetric Engineering and Remote Sensing, 70(5), 589-604.",
              "Tahoe Daily Tribune (June 2, 2021). Events center excavation in South Tahoe has 'green' lining. https://www.tahoedailytribune.com/news/events-center-excavation-in-south-tahoe-has-green-lining/",
              "U.S. Geological Survey (2024). CA_SierraNevada_B22 project report. https://rockyweb.usgs.gov/vdelivery/Datasets/Staged/Elevation/metadata/CA_SierraNevada_B22/USGS_CA_SierraNevada_B22_Project_Report.pdf"]:
        p(t, "Reference")


STATUS = {"preliminary": "Preliminary", "screening": "Screening only", "experimental": "Experimental", "not for use": "Not for use"}


def layer_rows(folder, names):
    out = []
    for name in names:
        d = describe(META, folder, name); short = name.removeprefix("lidar2022_"); key = f"{folder}/{short}"; mb = R["files"].get(folder, {}).get(name); head, _, tail = short.partition("_")
        gb = R["rasters"].get(key, {}).get("gb"); mb = gb * 1000 if gb else mb; text = META["height_stats"][tail]["text"] if head in META["height_sets"] and tail in META["height_stats"] else d["text"].strip()
        out.append([short, (f"**{STATUS[d['status']]}.** " if d.get("status") else "") + text, d.get("units", ""), stat(key), "Not yet made" if mb is None and key not in R["rasters"] else "Next copy" if mb is None else f"{mb / 1000:.1f} GB" if mb >= 100 else f"{mb:.1f} MB"])
    return out


def catalog():
    section(18); m = META["common"]
    for r in CONFIG["sde_load"]["rasters"]:                               # layers a coming run will make
        if r.get("folder"):
            R["files"].setdefault(r["folder"], {}).setdefault(Path(r["source"]).stem, None)
    for key in R["rasters"]:
        f, short = key.split("/"); R["files"].setdefault(f, {}).setdefault(f"lidar2022_{short}", None)
    shared = sorted(R["files"]["height_stats_30m"]); total = sum(len(v) for v in R["files"].values()); features = [k for k, v in META["layers"].items() if v.get("fields")]
    p(f"There are {total} rasters and {len(features)} feature classes. The same text is written into each layer as ArcGIS metadata by scripts/write_metadata.py, from metadata.yaml.")
    table([["Item", "Text"], ["Organization and contact", f"{m['organization']}; {m['contact_name']}; {m['contact_email']}"], ["Credits", " ".join(m["credits"].split())], ["Source", " ".join(m["source"].split())], ["Accuracy", " ".join(m["accuracy"].split())], ["Use limits", " ".join(m["use_limitations"].split())],
           ["Tags", ", ".join(m["tags"])], ["Empty cells", "-9999, or 0 for hillshade and flow direction"], *[[STATUS[k], v] for k, v in META["status_text"].items()]], [2000, 7360], "Metadata shared by every layer")
    p("In the tables below, **typical value** is the middle cell, with the 10th to 90th percentile in parentheses unless it says otherwise. It covers every cell with data, including the buffer. Forest cells only for fuels_30m. Raster names start with lidar2022, except the ground change raster.")
    head = ["Layer", "What it holds", "Units", "Typical value", "Size"]
    for folder in ("basin_1m", "metrics_30m", "height_stats_30m", "terrain_10m", "fuels_30m", "fuels_landfire_grid", "ground_change", "hydro"):
        F = META["folders"][folder]; names = sorted(R["files"].get(folder, {})); both = folder == "height_stats_30m"
        h2(folder + (" and sig_package" if both else "")); p(f"**{F['grid'][0].upper() + F['grid'][1:]}, {F['crs']}.** {F['how']}" + (f" The sig_package folder holds the same {len(shared)} layers in {META['folders']['sig_package']['crs']}. {META['folders']['sig_package']['how']} Values and sizes below are for height_stats_30m." if both else ""))
        if both:
            p(" ".join(f"**{k}_**: {META['height_sets'][k]['text']}" for k in ("all", "gt2")))
        rows = [head, *layer_rows(folder, names)]; w = [2060, 3600, 1300, 1500, 900]
        if not any(r[3] for r in rows[1:]):                                # no values yet: leave the column out
            rows = [r[:3] + r[4:] for r in rows]; w = [3000, 3700, 1700, 960]
        table(rows, w, f"Rasters in {folder}", keep=False)
    h2("Feature classes")
    where = {k: next(f for f in ("ground_change", "hydro", "vegetation") if META["folders"][f]["geodatabase"].startswith({"G": "Ground", "F": "Hydro"}.get(k[0] if not k.startswith("C") else "", "Vegetation"))) for k in features}
    for k in features:
        d = describe(META, where[k], k); L = META["layers"][k]; p(f"**{k}** ({where[k]}/{META['folders'][where[k]]['geodatabase']})", None, "<w:keepNext/>")
        p(f"{META['status_text'][d['status']]} {' '.join(L['text'].split())} {' '.join(L['how'].split())}")
        table([["Field", "Meaning"], *[[f, t] for f, t in L["fields"].items()]], [2000, 7360], f"Fields of {k}")


SETTINGS = [("crs.working", "Coordinate system of every UTM product"), ("lidar.aoi_buffer_m", "Buffer around the TRPA boundary, meters"), ("lidar.grid_origin", "Corner the 30-meter grid is snapped to"), ("lidar.dtm_res_m", "Ground surface cell, meters"), ("lidar.dtm_max_fill_m", "Farthest a ground cell can be from a ground point, meters"),
            ("lidar.max_hag_m", "Highest return kept, meters above ground"), ("lidar.stray_returns", "Cloud, smoke, and bird check"), ("lidar.roofs", "Roof check"), ("lidar.min_ground_points_per_tile", "Ground points a tile needs to be processed"), ("lidar.canopy_height_threshold_m", "Canopy starts here, meters"),
            ("lidar.cover_secondary_threshold_m", "Second canopy cutoff, meters"), ("lidar.height_percentile", "Percentile used for canopy height"), ("lidar.mid_canopy_band_m", "Understory band, meters"), ("structure_1m.min_returns", "Returns a 1-meter cell needs"), ("heights.min_returns", "Returns a 30-meter cell needs"),
            ("heights.min_returns_gt2m", "Returns at 2 meters and above needed for gt2 layers"), ("terrain.res_m", "Terrain cell, meters"), ("terrain.tpi_radii_m", "Topographic position distances, meters"), ("vegetation.method", "Tree rules used"), ("tree_test.methods.ofo_05m", "Those rules"), ("vegetation.block_m", "Working block, meters"),
            ("vegetation.margin_m", "Margin around a block, meters"), ("vegetation.gaps.canopy_under_m", "A gap has canopy under this, meters"), ("vegetation.gaps.min_width_m", "Narrowest gap, meters"), ("vegetation.gaps.min_acres", "Smallest gap, acres"), ("ground_change.res_m", "Ground change cell, meters"), ("ground_change.rule", "Ground change limits"),
            ("hydro.buffer_m", "Buffer around each watershed, meters"), ("hydro.stream_acres", "Acres that start a flow line"), ("hydro.rule", "Culvert and pond limits"), ("fuels.leaf_mass_per_area_kg_m2", "Leaf mass per area"), ("fuels.wood_density_kg_m3", "Wood density, assumed"), ("fuels.clumping_omega", "Clumping, method default"),
            ("fuels.leaf_projection_g", "Leaf projection, method default"), ("fuels.cbh_threshold_kg_m3", "Base height cutoff"), ("fuels.cbh_min_height_m", "Base height search starts here, meters"), ("fuels.forest_min_cover_pct", "Cover that counts as forest, percent"), ("fuels.min_returns_per_cell", "Returns a 30-meter cell needs for fuels")]


def settings():
    section(19); p("These are the values in config.yaml that change a result. The file also explains each part of the longer entries.")

    def show(v):
        return "; ".join(f"{k} {show(x)}" if not isinstance(x, dict) else f"{k}: {show(x)}" for k, x in v.items()) if isinstance(v, dict) else ", ".join(map(show, v)) if isinstance(v, list) else str(v)
    rows = [["Setting", "Value", "What it does"]]
    for key, what in SETTINGS:
        v = CONFIG
        for k in key.split("."):
            v = v[k]
        rows.append([key, show(v), what])
    table(rows, [3000, 3560, 2800], "Settings")


def places():
    section(20); top = R["places"][:25]
    p(f"These are the 25 largest of the {n(len(R['places']))} places to review, by cut plus fill. All of them are in GroundChange_LiDAR_2010_2022, with a blank field for the reviewer. Numbers can change if the layer is rebuilt.")
    table([["Place", "Likely cause", "Latitude, longitude", "Acres", "Cut (yd³)", "Fill (yd³)", "Deepest cut, highest fill (ft)"], *[[str(x["site_id"]), x["kind"], f"{x['lat']:.4f}, {x['lon']:.4f}", f"{x['acres']:.1f}", n(x["cut_yd3"]), n(x["fill_yd3"]), f"{x['max_cut_ft']:.0f}, {x['max_fill_ft']:.0f}"] for x in top]],
          [700, 2700, 1900, 760, 1000, 1000, 1300], "Largest places to review")


LAZ, PRODUCTS, REPO = CONFIG["lidar"]["las_dir"], CONFIG["server"]["out_root"].replace("/", "\\"), "github.com/trpa-agency/general-purpose"
BRANCH = "Mason's-edits"            # change this, and the note on it below, once the code is merged into main


def run_again():
    """Counts, sizes, and dates here were checked against the archive and USGS on Dec. 30, 2026."""
    section(21)
    p("Everything needed to repeat this work is in three places: the point cloud archive, one GitHub folder, and one product folder. This appendix says where they are, how the points were downloaded, and how to run the code again. File counts and sizes were checked on Dec. 30, 2026.")
    h2("Where the point clouds are")
    table([["Points", "Where", "Files", "GB", "Used here"],
           ["USGS work unit 5", LAZ + r"\LAZ_downloads\SierraNevada_5_2022_LAZ", "6,008", "917", "941"], ["USGS work unit 6", LAZ + r"\LAZ_downloads\SierraNevada_6_2022_LAZ", "5,601", "697", "38"], ["USGS work unit 8", LAZ + r"\LAZ_downloads\SierraNevada_8_2022_LAZ", "5,851", "678", "660"],
           ["Tiles missing from that archive", PRODUCTS + r"\source_laz_extra", "4", "0.5", "4"], ["**Basin land tiles with height above ground**", PRODUCTS + r"\LAZ_HAG", "1,152", "215", "All"],
           ["2018 nearshore survey", r"\\vcenter2\GIS_DATA\LiDAR\2018\Nearshore_LiDAR\Points", "723", "", "Not used"], ["2010 Basin survey", "OpenTopography, https://doi.org/10.5069/G9PN93H2. The 2010 folder on vcenter2 has a raster and contours, but no points", "", "", "Not used"]],
          [1700, 5360, 800, 600, 900], "Point cloud locations")
    bullets(["**Use LAZ_HAG for vegetation work.** It has only the Basin's land tiles, with height above ground already worked out. Clouds, smoke, and birds are marked as class 7, and roofs as class 6. The original tiles do not have those corrections.",
             "**Check each LAZ_HAG file for a field named HeightAboveGround.** In 982 files it holds the height in meters, and Z is still elevation. The 170 largest files do not have the field, and their Z is the height above ground.",
             r"**To find a tile,** open run_records\selected_tiles.gpkg in ArcGIS Pro. It shows the 1,643 tiles used, with the full path of each. The same list is in selected_tiles.csv. The end of a file name, such as 10SGJ5910, is a 1-kilometer square of the U.S. National Grid.",
             "**Coordinates are the original ones,** so a tile is in UTM zone 10 or zone 11. Read the zone from the file. Never edit or move the original tiles."])
    h2("How the 2022 points were downloaded")
    bullets(["The survey is USGS project CA_SierraNevada_B22, found with the USGS LiDAR Explorer (https://apps.nationalmap.gov/lidar-explorer). Work units 5, 6, and 8 reach the Basin.",
             f"USGS keeps a list of download links, 0_file_download_links.txt, in the folder of each work unit under https://rockyweb.usgs.gov/vdelivery/Datasets/Staged/Elevation/LPC/Projects/CA_SierraNevada_B22. The three lists were saved on July 9, 2025, with 17,496 links in all. Copies are in {LAZ}.",
             "The notebook lidar-download/usgs_lidar_download.ipynb read each list and saved every tile, from July 10 to 18, 2025. Its last cell is the one for point clouds. Set the directory line at the top of that cell to the folder with the lists.",
             "On Dec. 28, 2026, scripts/fetch_extra_tiles.py downloaded the four missing tiles this work needed, and checked the size of each against USGS."], 4)
    p("**The archive is not complete.** Of the 17,496 tiles listed, 36 never arrived, all from work unit 8. Six of them touch the Basin or its buffer. Four were needed and have been downloaded. Of the other two, 11SKD4143 is all lake, and neighboring tiles cover 10SBJ3802. The notebook moves on after a failed download, and it skips a file that is already there, even a partial one. After any download, list what is missing:")
    code(r"""
$laz = "\\vcenter2\GIS_DATA\LiDAR\2022\LAZ"
$have = Get-ChildItem "$laz\LAZ_downloads\SierraNevada_8_2022_LAZ" -Name
Get-Content "$laz\0_file_download_links_SierraNevada_8_2022_LAZ.txt" |
  Split-Path -Leaf | Where-Object { $_ -notin $have }
""")
    p("Run the notebook again to get the missing ones. For a few tiles, use fetch_extra_tiles.py, because it checks file sizes. List the tiles and their sizes under lidar.extra_tiles in config.yaml first.")
    h2("Where the code is")
    table([["Item", "Where"], ["Repository", f"https://{REPO}. It is public, so keep passwords, connection files, and data out of it"], ["Folder", "lidar-2022"], ["Branch", f"{BRANCH}. The main branch has only the early notebooks, as of Dec. 30, 2026"],
           ["Settings", "config.yaml"], ["Full run guide", "docs/SERVER_RUN.md"], ["Products", PRODUCTS + " (the path is spelled this way)"], ["Logs, tile lists, and the settings of each run", "run_records in the product folder"]], [2800, 6560], "Code and settings")
    table([["File or folder", "What it does"], ["scripts/lidar_server.py", "Runs every processing stage, one at a time"], ["src", "The methods, one file for each analysis: lidar.py, roofs.py, terrain.py, structure.py, heights.py, trees.py, vegetation.py, change.py, hydro.py, and fuels.py"],
           ["scripts/write_metadata.py", "Writes ArcGIS metadata to every product, from the text in metadata.yaml"], ["scripts/summarize_results.py", "Collects the numbers for this report"], ["docs/report", "Builds this report and the methods and results report"],
           ["scripts/load_sde.py and scripts/load_sde_features.py", "Load rasters and feature classes into SDE"], ["scripts/box_upload.py", "Checks a delivery and sends it to Box"], ["scripts/fetch_extra_tiles.py", "Downloads single tiles from USGS"], ["tests", "Automated tests on made-up data"], ["notebooks", "Early versions and tools for small areas. The Basin layers were not made with them"]], [3600, 5760], "What each part of the code does")
    h2("What you need")
    bullets(["A Windows computer with ArcGIS Pro and about 32 gigabytes of memory. The drainage stage also needs a Spatial Analyst license.", "Permission to read the tiles on vcenter2 and to write to the F: drive. LAZ_HAG alone takes 215 gigabytes there.",
             "An internet connection, for TRPA's map services and LANDFIRE.", "For ground change, permission to read the 2010 bare earth in SDE. The processing never writes to SDE."])
    h2("Set up, once")
    p("Open PowerShell on the computer that will do the work, and go to a folder on its own disk, not a network drive.")
    code(rf"""
git clone -b "{BRANCH}" https://{REPO}.git
cd general-purpose\lidar-2022
$py = "C:\Program Files\ArcGIS\Pro\bin\Python\envs\arcgispro-py3\python.exe"
& $py -m pip install --no-deps --target .pkgs "laspy==2.7.0" "lazrs==0.8.2"
& $py scripts\lidar_server.py all --synthetic
""")
    p("The fourth line adds two packages to this folder only, so the Python in ArcGIS Pro does not change. The last line tests the main stages on made-up tiles. It takes about a minute and ends with \u201cPublished to.\u201d In every new PowerShell window, go to this folder and enter the $py line again.")
    h2("Run it")
    p("Check the computer, read the tile headers, and try five tiles:")
    code(r"""
& $py scripts\lidar_server.py check
& $py scripts\lidar_server.py preflight
& $py scripts\lidar_server.py tiles --limit 5
""")
    p(r"Open the five tiles in ArcGIS Pro, from dtm_1m_tiles, dsm_1m_tiles, and chm_1m_tiles in data\processed. If they look right, run the main stages. A first full run took about 13 hours. Press Ctrl+C to stop, and enter the same lines to pick up where it left off.")
    code(r"""
foreach ($stage in "tiles","merge","terrain","fuels","heights","basin1m","structure1m",
                   "trees","gaps","vegetation","publish") {
  & $py scripts\lidar_server.py $stage
  if ($LASTEXITCODE) { "STOPPED at $stage"; break }
}
""")
    p("Ground change and drainage are separate. Run them after the main stages:")
    code(r"""
foreach ($stage in "change","hydro","publish") {
  & $py scripts\lidar_server.py $stage
  if ($LASTEXITCODE) { "STOPPED at $stage"; break }
}
""")
    p("The flow line layer can be rebuilt on its own from the watersheds already done, for example after changing hydro.lake_share, which sets when a line counts as crossing a lake. It takes about a minute:")
    code(r"""
& $py scripts\lidar_server.py flowlines
& $py scripts\lidar_server.py publish
""")
    p("Then write the metadata and collect the numbers for the reports:")
    code(r"""
& $py scripts\write_metadata.py
& $py scripts\summarize_results.py
""")
    p(r"To update the reports, copy results.json from run_records into docs\report and run these three lines. The first redraws the cover and height maps and the height chart from the products. Both reports take their Basin figures from results.json. The descriptions of single sites and test areas are written by hand, so check those.")
    code(r"""
& $py docs\report\draw_figures.py
& $py docs\report\build_technical_report.py
& $py docs\report\build_report.py
""")
    p("The commands for SDE and Box are in docs/SERVER_RUN.md. Those scripts only check until they are told to load or upload.")
    h2("What to run after a change")
    table([["What changed", "What to do", "Time"], ["A new tile", "Run check, preflight, the main stages, then change, hydro, and publish. Only new tiles are read point by point", "About an hour, plus the new tiles, change, and hydro"],
           ["A replaced tile", r"Delete its .npz file in data\processed\point_metrics_tiles and its file in LAZ_HAG. Then do the same as for a new tile", "The same"], ["A fuel setting", "Run fuels and publish", "Minutes"], ["A tree rule", "Run trees, vegetation, and publish", "Up to 2 hours"],
           ["A gap rule", "Run gaps, vegetation, and publish", "Under 30 minutes"], ["A ground change rule", "Run change and publish", "Not timed on the server yet"], ["Where flow lines start (hydro.stream_acres)", r"Delete the files ending in _out in data\processed\ground\hydro. Then run hydro and publish", "Not timed on the server yet"],
           ["The 30-meter grid (lidar.grid_origin)", r"Delete the data\processed\point_metrics_tiles folder. Then run preflight and every stage", "About 13 hours"], ["Metadata text", "Edit metadata.yaml, then run scripts/write_metadata.py", "Minutes"]], [2700, 4660, 2000], "Steps and time for each kind of change")
    h2("Use it for another survey")
    bullets(["Tag the current code in GitHub, so the 2022 layers can always be made again.", "Copy lidar-2022 to a new folder named for the survey. Leave out data, outputs, and logs, so no 2022 tiles are reused.", "Download the points as described above. The ground must be classified, and heights must be in meters.",
             "In config.yaml, change lidar.las_dir, lidar.extra_las_dirs, lidar.extra_tiles, lidar.normalized_dir, and server.out_root. Change the geodatabase, SDE, and Box names there too.",
             "Replace lidar2022 in file names. It is typed in config.yaml, scripts/lidar_server.py, scripts/write_metadata.py, and src/results.py. The report builders and metadata.yaml also have text about this survey.",
             "Use building and pavement maps from close to the survey date. The current ones are from 2019.", "Set ground_change.dem_2010 to the earlier ground surface to compare with. File and layer names there also have the years typed in.",
             "Test on made-up tiles, then on five real ones, before the full run. The cloud check needs places that were flown more than once. The tree rules were chosen for this survey, so test them again."], 5)
    h2("Common problems")
    table([["What happens", "What to do"], ["It cannot read vcenter2 or F:", "Open the same folder in File Explorer, signed in as the same person. Ask for access if it does not open"], ["MemoryError while processing tiles", "In config.yaml, lower lidar.in_memory_max_points to 25000000 or lidar.workers to 2, and run the same line again"],
           ["A file is open in another program", "Close the layer or geodatabase in ArcGIS Pro, then run publish again"], ["The 30 m grid changed", "The boundary or grid origin was edited after tiles were made. Put it back, or start the tiles over"], ["It stopped when someone signed out", "Disconnect from the server instead of signing out. Run the same line again to continue"]], [3200, 6160], "Problems and fixes")


def build(results, out):
    R.clear(); R.update(json.loads(json.dumps(results))); br.body.clear(); br.media.clear(); tables[0] = 0
    image("logo.png", 1.5, "Tahoe Regional Planning Agency logo", jc="left", keep=False)
    p("Lake Tahoe Basin 2022 LiDAR", "Title"); p("Technical report: methods, results, known issues, and metadata for every layer", "Subtitle"); p(f"Tahoe Regional Planning Agency. Draft for review, {date(R['made'])}.", "Byline")
    for f in (about, source, surfaces, clouds, roofs, terrain, structure, heights, trees, gaps, change, drainage, buildings, fuels, register, record, rerun, references, catalog, settings, places, run_again):
        f()
    br.save(out, TITLE, "2022 LiDAR technical report, draft")


if __name__ == "__main__":
    build(json.loads((HERE / "results.json").read_text(encoding="utf-8")), Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "TRPA_2022_LiDAR_Technical_Report_DRAFT.docx")
