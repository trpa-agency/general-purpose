"""Builds the 2022 LiDAR methods and results report as a Word file, with the standard library and Pillow only."""
import json
import re
import sys
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from PIL import Image

HERE = Path(__file__).resolve().parent
FIG = HERE / "figures"
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "TRPA_2022_LiDAR_Methods_and_Results_DRAFT.docx"
W = 9360
body, media = [], []


def runs(t, extra=""):
    out = []
    for i, s in enumerate(re.split(r"\*\*", t)):
        if s:
            rp = extra + ("<w:b/>" if i % 2 else "")
            out.append(f'<w:r>{"<w:rPr>" + rp + "</w:rPr>" if rp else ""}<w:t xml:space="preserve">{escape(s)}</w:t></w:r>')
    return "".join(out)


def p(t, style=None, ppr=""):
    s = f'<w:pStyle w:val="{style}"/>' if style else ""
    body.append(f"<w:p><w:pPr>{s}{ppr}</w:pPr>{runs(t)}</w:p>")


def h1(t): p(t, "Heading1")
def h2(t): p(t, "Heading2")


def bullets(items, num=1):
    for t in items:
        p(t, "ListParagraph", f'<w:numPr><w:ilvl w:val="0"/><w:numId w:val="{num}"/></w:numPr>')


def code(lines):
    """Commands to copy, one paragraph for each line so they paste cleanly. Kept on one page."""
    lines = lines.strip("\n").split("\n")
    for i, t in enumerate(lines):
        body.append(f'<w:p><w:pPr><w:pStyle w:val="Code"/>{"<w:keepNext/>" if i < len(lines) - 1 else ""}</w:pPr><w:r><w:t xml:space="preserve">{escape(t)}</w:t></w:r></w:p>')
    body.append('<w:p><w:pPr><w:spacing w:before="0" w:after="60"/></w:pPr></w:p>')


def table(rows, widths, caption=None, keep=None):
    """keep=True holds the table on one page, False lets it break between rows. Short tables are held by default."""
    assert sum(widths) == W, sum(widths); last = len(rows) - 1 if (len(rows) < 13 if keep is None else keep) else 1
    if caption:
        p(caption, "Caption", "<w:keepNext/>")
    x = [f'<w:tbl><w:tblPr><w:tblStyle w:val="TRPA"/><w:tblW w:w="{W}" w:type="dxa"/><w:tblLayout w:type="fixed"/><w:tblLook w:val="0420" w:firstRow="1" w:lastRow="0" w:firstColumn="0" w:lastColumn="0" w:noHBand="0" w:noVBand="1"/></w:tblPr><w:tblGrid>'
         + "".join(f'<w:gridCol w:w="{w}"/>' for w in widths) + "</w:tblGrid>"]
    for i, r in enumerate(rows):
        x.append("<w:tr><w:trPr><w:cantSplit/>" + ("<w:tblHeader/>" if i == 0 else "") + "</w:trPr>")
        for w, c in zip(widths, r):
            x.append(f'<w:tc><w:tcPr><w:tcW w:w="{w}" w:type="dxa"/></w:tcPr><w:p><w:pPr><w:pStyle w:val="TableText"/>{"<w:keepNext/>" if i < last else ""}</w:pPr>{runs(str(c))}</w:p></w:tc>')
        x.append("</w:tr>")
    body.append("".join(x) + "</w:tbl>")
    body.append('<w:p><w:pPr><w:spacing w:before="0" w:after="60"/></w:pPr></w:p>')


def image(name, inches, alt, caption=None, jc="center", keep=True):
    f = FIG / name; iw, ih = Image.open(f).size; media.append(f); n = len(media)
    cx, cy = int(inches * 914400), int(inches * 914400 * ih / iw)
    body.append(f'<w:p><w:pPr>{"<w:keepNext/>" if keep else ""}<w:spacing w:before="120" w:after="60" w:line="240" w:lineRule="auto"/><w:jc w:val="{jc}"/></w:pPr><w:r><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0"><wp:extent cx="{cx}" cy="{cy}"/>'
                f'<wp:docPr id="{n}" name="Picture {n}" descr="{escape(alt, {chr(34): "&quot;"})}"/><a:graphic xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
                f'<pic:pic xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:nvPicPr><pic:cNvPr id="{n}" name="{name}"/><pic:cNvPicPr/></pic:nvPicPr><pic:blipFill><a:blip r:embed="rImg{n}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
                f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>')
    if caption:
        p(caption, "Caption")


def date(s):
    """A day the TRPA way, from text that starts with year-month-day: Dec. 30, 2026."""
    y, m, d = map(int, s[:10].split("-")); return f"{['Jan.', 'Feb.', 'March', 'April', 'May', 'June', 'July', 'Aug.', 'Sept.', 'Oct.', 'Nov.', 'Dec.'][m - 1]} {d}, {y}"


def executive_summary(results):
    """One page for leadership: what the work is for, what it cost, and what is not settled. Costs and dates are from LT Info, project 04.01.02.0005 and indicator 123."""
    b, g = results["basin"], results["ground_change"]; count = lambda word: sum(k["sites"] for k in g if word in k["kind"]); review = sum(k["sites"] for k in g if not k["kind"].startswith(("Uncertain", "Likely snow")))
    h1("Executive summary")
    p(f"TRPA staff turned the 2022 federal LiDAR survey, flown with airborne lasers, into maps of the forest, the ground, and the way water drains. They cover {100 * b['data_acres'] / b['land_acres']:.0f} percent of the land in the Basin. TRPA and the USDA Forest Service can use them as one baseline for work both agencies have to do.")
    h2("What it is for")
    table([["Work that has to be done", "What this adds", "Where it stands"],
           ["**Forest health thresholds**", "Basin-wide canopy height and cover, measured instead of modeled, to pair with 120 to 150 new field plots", "Maps made. Plots planned for 2027"],
           ["**Impervious cover thresholds**", "A way for staff to update buildings on the current map, which uses 2018 and 2019 data", "Tested. Pavement needs aerial imagery"],
           ["**Grading and streams**", f"{review:,} places where the ground changed from 2010 to 2022: {count('grading'):,} look like grading, and {count('Stream'):,} are along streams", "Ready for staff review"],
           ["**Water quality**", "Maps of where water flows, including through culverts", "Made for the Basin. Culverts need checking" if results["flow_lines"] else "Tested on one watershed"],
           ["**Wildfire and evacuation**", "Canopy and terrain layers for wildfire modeling in the Transportation Resilience Improvement Plan", "Package built"],
           ["**Forest Service restoration and monitoring**", "A baseline for Caldor Fire restoration, Lake Tahoe West, and the monitoring review due every two years", "Ready to share after final checks"]], [2460, 4700, 2200])
    h2("What it cost")
    p("The main cost was staff time. TRPA used public data, equipment it already had, and no consultant. For comparison, the Basin's 2010 LiDAR project cost $399,960 in federal funds. That included the flight, so it is a reference point and not a savings figure. Staff can rerun the process after the next flight.")
    h2("What is left to do")
    p("No layer has been checked in the field, and LiDAR cannot measure trunk size, which the forest standards depend on. These maps should not be used to report threshold status until the field plots are in.")
    p(f"Next, TRPA should agree with the Forest Service on one baseline for both agencies, and have permit and restoration staff review the {review:,} places where the ground changed, largest first.")


def content(results=None):
    R = results or json.loads((HERE / "results.json").read_text(encoding="utf-8")); b, t, g = R["basin"], R["trees"], R["ground_change"]; n = lambda v: f"{v:,.0f}"; near = lambda v, to: f"{round(v, to):,.0f}"
    covered = 100 * b["data_acres"] / b["land_acres"]; tall = sum(h["pct"] for h in b["height"] if h["from"] >= 20); on_roof = near(t["trees_on_buildings"], -3); feet = lambda m: f"{m:.1f} meters ({m * 3.28084:.0f} feet)"
    kind = lambda word: next(k for k in g if word in k["kind"]); review = [k for k in g if not k["kind"].startswith(("Uncertain", "Likely snow"))]; to_review = n(sum(k["sites"] for k in review)); moved = lambda k: k["cut_yd3"] + k["fill_yd3"]
    flow, dr = R["flow_lines"], R.get("drainage") or {}; flow_miles = (dr.get("miles") or sum(x["miles"] for x in flow)) if flow else 0; lake = sum(x["lake_miles"] for x in flow) if flow and "lake_miles" in flow[0] else None;  ran = lambda *stages: all(s in R["runs"] for s in stages)
    size = lambda key, typed: f"{R['rasters'][key]['gb']:.1f} GB" if R["rasters"].get(key, {}).get("gb") else typed; has = lambda *keys: all(dr.get(k) is not None for k in keys)
    grading = [moved(x) for x in R["places"] if "grading" in x["kind"]]; classes = lambda rows, names: [[name, n(c["acres"]), f"{c['pct']:.1f}%"] for name, c in zip(names, rows)]
    image("logo.png", 1.5, "Tahoe Regional Planning Agency logo", jc="left", keep=False)
    p("Lake Tahoe Basin 2022 LiDAR", "Title")
    p("Methods and results for forest structure, terrain, ground change, and hydrology", "Subtitle")
    p(f"Tahoe Regional Planning Agency. Draft for review, {date(R['made'])}.", "Byline")

    executive_summary(R)

    p("Key findings", "Heading1", "<w:pageBreakBefore/>")
    p("TRPA turned the 2022 U.S. Geological Survey (USGS) airborne LiDAR into a set of map layers for the Lake Tahoe Basin. The core is 12 rasters with 1-meter cells: ground and top surfaces, slope, shading, canopy height and cover, and water flow. Coarser layers, mapped trees, and a comparison with TRPA's 2010 LiDAR build on the same points.")
    bullets([
        f"**Coverage is nearly complete.** The data cover {covered:.1f} percent of the land inside the TRPA boundary, or about {near(b['data_acres'], -2)} acres. Most of the gap is along the northeast and east edges, which are not in the USGS delivery for the Basin.",
        f"**Half of the land with data has canopy cover above about {b['cover_median']:.0f} percent.** Where cover is at least 10 percent, {tall:.0f} percent of the area has a canopy height of 20 meters (66 feet) or more.",
        f"**The first Basin-wide tree map has about {t['trees'] / 1e6:.1f} million treetops.** They are 5 meters or taller. Openings of at least 0.1 acre cover about {near(t['gap_acres'], -2)} acres, much of it naturally open.",
        f"**Roofs have been taken out of the canopy.** USGS did not mark buildings, so TRPA found roofs in the points and removed them. In one South Lake Tahoe tile, average canopy cover fell from 48 to 37 percent. Across the Basin, treetops on mapped buildings fell from about 228,000 to about {on_roof}.",
        f"**Ground moved in several hundred places between 2010 and 2022.** A first comparison found {n(kind('grading')['sites'])} places that are likely grading or construction, {n(kind('Stream')['sites'])} where a stream channel changed, and {n(kind('slide')['sites'] + kind('debris')['sites'])} possible slides, rockfalls, or debris flows. These are leads for staff to review.",
        (f"**Water can now be traced across the ground surface.** TRPA opened culverts and other blockages in a copy of the ground surface, then mapped about {near(flow_miles, -2)} miles of flow lines across the Basin. The lines include ditches and swales, and the culverts still need checking against TRPA's records." if flow else
         "**Water can now be traced across the ground surface.** TRPA opened culverts and other blockages in a copy of the ground surface and tested it on Wood Creek in Incline Village, where the mapped flow follows the creek to the lake. Flow direction, flow accumulation, and flow lines for the whole Basin come next."),
        "**Wildfire modeling has its own package.** A set of 30-meter layers was made from the same points for one project. Appendix D covers it, and explains why canopy base height should not be used.",
        "**No layer has been checked against field plots.** Cover and height are direct measurements from a high-density survey. Field comparison is still the most important next step.",
    ])

    h1("Purpose and source data")
    p("This work gives TRPA a current base for mapping, planning, and forest health monitoring. The same points also support wildfire modeling for the Transportation Resilience Improvement Plan. That package is a side product for one project, and Appendix D describes it.")
    p("LiDAR measures distance with laser pulses from an aircraft. Some pulses reflect from leaves and branches and others reach the ground, so one survey describes both the forest and the land under it. The source is the USGS 3D Elevation Program survey of the Sierra Nevada.")
    table([["Item", "Value"],
           ["Survey", "USGS 3D Elevation Program, project CA_SierraNevada_B22, work units 5, 6, and 8"],
           ["Flown over the Basin", "June 2 to Aug. 24, 2022, by NV5 Geospatial, the summer after the 2021 Caldor Fire"],
           ["Dates of the three work units", "Nov. 3, 2021, to Aug. 25, 2022, including areas outside the Basin"],
           ["USGS quality level", "Quality Level 1; all three work units meet USGS requirements"],
           ["Tested ground elevation accuracy", "5.0 centimeters RMSE in open areas; 24.7 centimeters at the 95th percentile under vegetation"],
           ["Elevation reference", "NAVD88 heights in meters, GEOID18"],
           ["Original map projection", "NAD83(2011) UTM zones 10 North and 11 North"],
           ["Tiles used", "1,643 that touch the Basin and a 500-meter buffer: 1,639 from the TRPA archive and 4 downloaded from USGS; 157.1 gigabytes and 33 billion points"],
           ["Tiles with land results", "1,152; the other 491 have too few ground points to process, mostly because they are open lake"],
           ["Point density", "Median of 21.8 points per square meter across the selected tiles"]],
          [2700, 6660], "Table 1. Source data")
    p("USGS gives one date range for each work unit, but every point also carries a time stamp. Stamps read from all 1,152 land tiles show that the Basin was flown in summer, so deciduous trees should be in leaf. The earliest flights, on June 2, may have come before full leaf at high elevations. Of 26 tiles checked more closely, 17 were flown on two or more days, up to 11 weeks apart.")
    image("f_extent.png", 2.1, "Shaded relief map of the ground surface around Lake Tahoe with the TRPA boundary, showing gaps along the northeast and east edges", "Figure 1. The 2022 ground surface and the TRPA boundary. White areas inside the boundary have no data: the northeast and east edges, and smaller lakes.")

    h2("What this report covers")
    table([["Topic", "What was made", "Where it stands"],
           ["Terrain", "Ground and top surfaces, slope, and hillshade at 1 meter; slope position, heat load, and aspect at 10 meters", "Basin-wide. False ground at the survey edge has been trimmed"],
           ["Forest structure", "Canopy height, canopy cover, and understory share at 1 and 30 meters", "Basin-wide, with roofs removed"],
           ["Trees and canopy gaps", "Treetops, crowns, and openings as features", "Basin-wide, with roofs removed. Not compared with field trees"],
           ["Ground change", "Elevation change from 2010 to 2022, and places where earth moved", "Basin-wide. Places need staff review"],
           ["Hydrology", "Hydro-enforced ground, flow direction, flow accumulation, and flow lines", "Tested on one watershed. The Basin-wide run is next"],
           ["Buildings and impervious surface", "Roofs found in the points, compared with TRPA's 2019 layer", "Tested on one tile. No updated layer yet"],
           ["Wildfire modeling", "Fuels and height statistics on the LANDFIRE grid", "One project only. See Appendix D"]], [2100, 4060, 3200], "Table 2. Topics and status")

    h1("Products")
    h2("One-meter rasters")
    p("These 12 rasters share one grid: 1-meter cells in NAD83 UTM zone 10 North, with elevations and heights in meters. File names start with lidar2022, then the name in the table. The last three are in the hydro folder and the rest are in basin_1m. Figure 2 shows each one at the same place.")
    table([["Layer", "File", "What each cell holds", "Good for", "Size"],
           ["Ground surface", "dtm_1m", "Average ground elevation (NAVD88)", "Heights above ground. For other terrain work, use the bare earth raster already in SDE", size("basin_1m/dtm_1m", "2.1 GB")],
           ["Top surface", "dsm_1m", "Highest elevation hit, including trees and buildings", "Views, shading, and roof elevations", size("basin_1m/dsm_1m", "2.6 GB")],
           ["Hillshade", "hillshade_1m", "Shaded relief of the ground, 0 to 255", "Map backgrounds, not measurement", size("basin_1m/hillshade_1m", "0.7 GB")],
           ["Slope, percent", "slope_pct_1m", "Steepness of the ground; 100 percent is 45 degrees", "TRPA's slope classes and comparison with the 2010 slope", size("basin_1m/slope_pct_1m", "4.0 GB")],
           ["Slope, degrees", "slope_1m", "The same slope in degrees", "Tools and models that expect degrees", size("basin_1m/slope_1m", "3.9 GB")],
           ["Canopy height", "chm_1m", "Height of the tallest vegetation above ground", "Single trees, stands, and openings", size("basin_1m/chm_1m", "4.4 GB")],
           ["Canopy cover above 2 meters", "cover_1m", "Percent of first returns above 2 meters", "Crowns and openings, including tall shrubs", size("basin_1m/cover_1m", "0.9 GB")],
           ["Canopy cover above 5 meters", "cover5m_1m", "Percent of first returns above 5 meters", "Tree cover with most shrubs left out", size("basin_1m/cover5m_1m", "0.8 GB")],
           ["Understory share", "midcanopy_1m", "Returns from 2 to 8 meters, as a percent of returns above 0.5 meters", "Patterns of ladder fuel and young trees", size("basin_1m/midcanopy_1m", "0.9 GB")],
           ["Hydro-enforced ground", "dtm_hydro_1m", "Ground elevation, with roads opened where water passes under", "Drainage work only", size("hydro/dtm_hydro_1m", "1.4 GB*")],
           ["Flow direction", "flowdir_1m", "Which of eight neighbors the cell drains to", "Watershed and flow path tools in ArcGIS", size("hydro/flowdir_1m", "0.2 GB*")],
           ["Flow accumulation", "flowacc_1m", "Cells that drain through this one; divide by 4,047 for acres", "Drainage area at a crossing, ditch, or outlet", size("hydro/flowacc_1m", "1.1 GB*")]],
          [1600, 1460, 2900, 2500, 900], "Table 3. The 12 one-meter rasters." + ("" if all(R["rasters"].get(f"hydro/{k}", {}).get("gb") for k in ("dtm_hydro_1m", "flowdir_1m", "flowacc_1m")) else " An asterisk marks a size estimated from the test watershed"))
    image("f_one_meter.png", 6.3, "Eleven views of the same 300-meter square with a creek, a winding road, and forest: ground, top surface, hillshade, slope, canopy height, two versions of canopy cover, understory share, hydro-enforced ground, flow direction, and flow accumulation", "Figure 2. The 1-meter rasters at one place in the Wood Creek watershed.")
    p("**Why 1 meter.** The limit is ground points under trees. On three test tiles, 28 to 41 percent of half-meter cells had no ground point, so much of a half-meter surface would be filled in. At 1 meter, 5 to 15 percent had none. Cover also needs several returns in a cell. Three or more first returns landed in 57 to 84 percent of half-meter cells and in 98 to 99 percent of 1-meter cells. Files would be up to four times larger.")
    p("Half-meter surfaces are used where they help. Treetops and roofs come from them, because more pulses reach the top of the canopy than the ground. A half-meter canopy height or top surface could be made for a town center or project site.")
    h2("Coarser rasters and features")
    table([["Folder", "Contents", "Grid", "Recommended use"],
           ["metrics_30m", "Cover, height, understory share, and density", "30 m, UTM 10N", "Share; use for stands and larger areas"],
           ["height_stats_30m", "Height statistics and terrain", "30 m, UTM 10N", "Share; use the gt2 layers for trees"],
           ["terrain_10m", "Elevation, slope, aspect, heat load, slope position, and distance to water", "10 m, UTM 10N", "Share"],
           ["vegetation", "Treetops, tree crowns, and canopy gaps in one file geodatabase", "Features, UTM 10N", "Staff only until compared with field trees"],
           ["ground_change", "Elevation change from 2010 to 2022, and outlines of places where the ground changed", "2 m and features, UTM 10N", "Staff only until reviewed"],
           ["hydro", "Flow lines, with the three 1-meter flow rasters from Table 3", "1 m and features, UTM 10N", "Internal; check culverts before design use"],
           ["LAZ_HAG", "Point clouds with height above ground", "Points", "Internal; source for tree mapping"],
           ["source_laz_extra", "The four tiles downloaded from USGS", "Points", "Copy into the LiDAR archive"]],
          [1960, 3500, 1500, 2400], "Table 4. Other product folders")
    p("Files are GeoTIFF rasters or file geodatabases. The NoData value is -9999, or 0 for hillshade. ArcGIS metadata with each layer gives its units, method, and limits. Appendix A lists every layer and field, and Appendix C has the plan for SDE and map services.")

    h1("Methods")

    h2("From points to surfaces")
    p("Each tile was processed the same way, and all results were placed in NAD83 UTM zone 10 North so the two source projections line up.")
    bullets([
        "**Ground surface.** The average elevation of points USGS classified as ground, in 1-meter cells, with gaps filled from the nearest ground point and light smoothing. Cells more than 10 meters from any ground point are left empty, and so is anything past the last points at the edge of the survey.",
        "**Height above ground.** Each point's elevation minus the ground surface below it. Points classified as noise and points more than 80 meters above ground were removed.",
        "**Clouds and birds.** Some tiles held patches of cloud or smoke that USGS had not marked as noise. Left in, they look like very tall trees. Flight lines overlap and cross the same ground at different times, so a real treetop shows up in each of them and a cloud in only one. High points that the overlapping lines should have seen but did not were removed, along with the points beneath them that belonged to the same cloud.",
        "**Top surface.** The highest first return in each 1-meter cell, including buildings.",
        "**Canopy height.** The highest first return above ground in each 1-meter cell, leaving out points classified as water and bridges, with small pits filled.",
        "**Roofs.** USGS did not mark buildings, so a roof can look like a flat tree. Every pulse stops at a roof, while a tree lets some through. Solid, nearly level patches were removed from the canopy layers where TRPA's 2019 impervious layer maps a building. Where none is mapped, a patch also had to be large and low. Trees hanging over a roof stay. The ground and top surfaces are not affected.",
        "**Slope and hillshade.** Calculated from the 1-meter ground surface. Slope is given in percent and in degrees.",
        "**Canopy cover and understory share.** The 30-meter measures described below, counted in each square meter. They show single crowns and openings. Averages of the 1-meter cells do not match the 30-meter layers, because crowns catch more laser pulses than open ground. Across the Basin, 30-meter cover averages 7 points higher.",
    ], 2)

    h2("Forest structure at 30 meters")
    p("Thirty-meter layers were calculated from the points, not from the 1-meter rasters. This keeps information about the lower and middle canopy that a top-down surface loses.")
    bullets([
        "**Canopy cover.** The share of first returns more than 2 meters above ground. A second version uses 5 meters.",
        "**Canopy height.** The height below which 95 percent of returns above 2 meters fall. This is steadier than the single highest point.",
        "**Understory share.** Returns from 2 to 8 meters as a share of all returns above 0.5 meters. Higher values suggest more ladder fuel.",
        "**Height statistics.** Mean, median, maximum, spread, shape, and five percentiles. A cell needs at least 400 returns to be reported.",
    ])
    p("Height statistics come in two sets. Layers starting with **all** use every return that is not classified as ground, including low returns near ground level. Layers starting with **gt2** use only returns at 2 meters and above. **Use the gt2 layers to describe trees.** Low returns pull the all-return median down from 12.5 meters to 5.1 meters across the Basin.")

    h2("Terrain")
    p("Terrain layers describe slope, aspect, heat load, and position on the slope at 10 and 30 meters. Heat load follows McCune and Keon (2002) and estimates how warm a site is from its slope, aspect, and latitude. Slope position follows Murphy, Evans, and Storfer (2010) and compares each cell with its surroundings at several distances. The published code for slope position appears to contain a misplaced parenthesis, so two versions were made: one with each distance weighted equally and one that reproduces the code.")

    h2("Trees, crowns, and canopy gaps")
    p("TRPA is using the same points to map individual treetops, tree crowns, and canopy gaps across the Basin. These layers are preliminary until they are compared with trees measured in the field.")
    bullets([
        "**Treetops.** A canopy height surface was made at 0.5 meters and lightly smoothed. A cell is a treetop when nothing taller lies within a circle around it. The circle grows with tree height, using the settings published by the Open Forest Observatory (OFO) for trees 5 meters and taller. OFO developed them on drone photos, so they are a starting point for LiDAR.",
        "**Crowns.** Each crown grows down from its treetop until it meets a neighbor or drops below 5 meters.",
        "**Canopy gaps.** Openings where the canopy is under 2 meters, at least 12 meters wide, and at least 0.1 acre, leaving out mapped water, roads, and buildings. A gap can be an opening within forest or land that is naturally open, such as granite, meadow, shrubs, and burned areas. The largest ones are mostly naturally open. The cutoffs are TRPA starting points, not a published standard. The width rule matters because spaces between trees connect. On four test areas of about 990 acres, the largest opening held 45 to 100 percent of the gap area without the rule and 10 to 53 percent with it.",
    ])

    h2("Quality checks")
    bullets([
        "The processing code has automated tests that run on made-up data with known answers.",
        "Cover and understory share were calculated twice by separate steps, across every cell with data, including the 500-meter buffer. Median cover was about 39 percent in one and 40 percent in the other, which skips cells with few returns. Median understory share was 0.21 in both.",
        ELEV_BULLET,
        "The cloud and bird check was tested on four tiles. On the tile with the most cloud, 1-meter cells above 50 meters fell from 8,419 to 42. On a tile with real trees that tall, they went from 1,341 to 1,331.",
        "The roof check was set up on a South Lake Tahoe tile and then tested on a Tahoe City tile. In both, about 95 percent of the points it removed were single returns, which is what a hard surface gives. For trees the share was about a third. Two forest tiles had one false roof between them.",
    ])
    image("f_roofs_removed.png", 6.0, "Two maps of canopy cover in a South Lake Tahoe neighborhood. Before, roofs are shaded like trees. After, roofs are blank and the trees remain", "Figure 3. Canopy cover in South Lake Tahoe before and after roofs were removed. Red outlines are buildings from the 2019 impervious layer.")

    h2("Ground change, 2010 to 2022")
    p("TRPA compared the 2022 ground surface with its 2010 LiDAR ground surface to find places where earth was moved, washed away, or built up. Most small differences between two surveys are not real, so several steps came first:")
    bullets([
        "**Line up the surveys.** The two surveys sit about 0.4 meters apart. TRPA's 2010 raster also turned out to be joined from pieces that sit exactly 1 meter apart. On a 30-degree slope, 1 meter sideways looks like 0.6 meters of cut or fill. The offset was measured every 250 meters and removed (Nuth and Kaab, 2011).",
        "**Set a limit.** A place counts only where the ground changed by at least 0.5 meters and by at least four times the usual difference nearby, over at least 100 square meters. Inside a very large earthwork, the usual difference for that slope is used, so the site does not hide itself.",
        "**Leave out what is not ground change.** Mapped buildings, lakes, and the culverts that were cut into the 2010 surface were left out.",
        "**Sort the places.** Patches within about 10 meters of each other became one place. Each place got a first guess at its cause from its slope, shape, and vegetation, and any roads or streams nearby. Places that look like old snow, thick brush taken for ground, or rough rock are labeled that way and kept apart.",
    ])

    h2("Drainage")
    p("On a plain ground surface, a road fill acts like a dam and a mapped creek runs along the road. TRPA made a version that water can pass through, which is called hydro-enforced:")
    bullets([
        "**Culverts.** Culverts already cut into the 2010 surface were reused where the road fill is still there. Where water was still trapped, a narrow path was cut along the easiest way out, following channels that were open in 2010 (Lindsay and Dhun, 2015). Short blockages on a mapped stream were opened too. Long filled channels were left alone, because the stream was probably moved.",
        "**Missing ground.** The 2010 surface fills the northeast edge, which 2022 does not cover, so creeks there keep their headwaters.",
        "**Flow.** Flow direction shows which neighboring cell each cell drains to. Flow accumulation counts the cells that drain through it. Flow lines start where at least 5 acres drain to one path.",
    ])

    h1("Results")
    p(f"Basin figures in this section cover land inside the TRPA boundary, leaving out Lake Tahoe. Smaller lakes are included and count as having no canopy. Canopy, tree, and gap figures are from the run of {date(R['runs']['tiles']['start'])}, after roofs, clouds, and birds were removed." + ("" if "change" in R["runs"] else " Ground change figures are from an earlier run on a workstation."))

    h2("Coverage")
    p(f"Of {n(b['land_acres'])} acres of land, {n(b['data_acres'])} acres ({covered:.1f} percent) have results and {n(b['land_acres'] - b['data_acres'])} acres do not. Nearly all of the gap is along the northeast and east edges. Those tiles are not in any of the three USGS work units, so other data would be needed there, such as the 2010 LiDAR. Four tiles that USGS published were needed but missing from the TRPA archive, and were downloaded for this work: 11SKD4208, 11SKD4109, 11SKD4152, and 11SKC4092. They added 347 acres of land, most of it just south of the lake, and should be copied into the archive.")

    h2("Canopy cover and height")
    p(f"Median canopy cover is {b['cover_median']:.0f} percent. Cover is at least 40 percent on {b['cover_40_pct']:.0f} percent of the land and below 10 percent on {b['cover'][0]['pct']:.0f} percent.")
    table([["Canopy cover", "Acres", "Share of land with data"], *classes(b["cover"], ["Under 10 percent", "10 to 25 percent", "25 to 40 percent", "40 to 60 percent", "60 percent or more"])], [3600, 2400, 3360], "Table 5. Canopy cover above 2 meters")
    image("f_maps.png", 6.0, "Two maps of the Lake Tahoe Basin: canopy cover, highest on the west shore, and canopy height, tallest on the west shore and lowest in Desolation Wilderness", "Figure 4. Canopy cover and canopy height at 30 meters. Both are lowest in the high granite country southwest of the lake.")
    p(f"Height was summarized on the {n(b['height_acres'])} acres with at least 10 percent cover. Just over half has a canopy height of 20 to 30 meters. About 1 percent, or {n(b['height'][-1]['acres'])} acres, is taller than 40 meters (131 feet).")
    image("f_height.png", 5.4, "Bar chart of canopy height: " + ", ".join(f"{name} {h['pct']:.0f} percent" for name, h in zip(["under 10 meters", "10 to 20 meters", "20 to 30 meters", "30 to 40 meters", "over 40 meters"], b["height"])), "Figure 5. Canopy height where canopy cover is at least 10 percent.")

    h2("Trees, crowns, and canopy gaps, preliminary")
    p(f"The Basin-wide run mapped about {t['trees'] / 1e6:.1f} million treetops at least 5 meters tall. Removing roofs cut the treetops on mapped buildings from about 228,000 to about {on_roof}, which is {100 * t['trees_on_buildings'] / t['trees']:.1f} percent of all treetops. Those that remain have not been checked, and each is marked in the on_building field.")
    table([["Measure", "Result"],
           ["Treetops, 5 meters and taller", f"{n(t['trees'])}, including {n(t['trees_on_buildings'])} on mapped buildings"], *[[f"Treetops, {m} meters and taller", n(t[f"trees_{m}m_and_up"])] for m in (20, 30, 40, 50)],
           ["Median treetop height", feet(t["median_height_m"])], ["Median crown diameter", feet(t["median_crown_diam_m"])], ["Land under crowns", f"{n(t['crown_acres'])} acres"],
           ["Canopy gaps, 0.1 acre and larger", f"{n(t['gaps'])} gaps on {n(t['gap_acres'])} acres"], ["Canopy gaps, 1 acre and larger", f"{n(t['gaps_1_acres_and_up'])} gaps"],
           ["Canopy gaps, 100 acres and larger", f"{n(t['gaps_100_acres_and_up'])} gaps on {n(R['gap_sizes'][-1]['acres'])} acres"]], [4200, 5160], "Table 6. Trees and canopy gaps")
    p("**How the rules were chosen.** Before the Basin-wide run, TRPA compared two sets of rules on six tiles averaging 220 acres: the existing TRPA settings and the OFO defaults, which build on Popescu and Wynne (2004).")
    table([["Measure", "TRPA, 1 m", "TRPA, 0.5 m", "OFO, 1 m", "OFO, 0.5 m"],
           ["Treetops per acre, 5 m and taller", "26", "28", "54", "56"], ["Treetops per acre, 20 m and taller", "14", "15", "25", "24"],
           ["Median crown diameter (m)", "7.0", "6.2", "5.5", "5.1"], ["Tall tops within 2 m of another", "0%", "0%", "10%", "2%"]],
          [3160, 1450, 1450, 1650, 1650], "Table 7. Tree detection on six test tiles")
    p("The rules matter much more than the cell size. The OFO rules find about twice as many trees, and at 0.5 meters they rarely place two tops on one crown. TRPA chose the OFO rules at 0.5 meters for this reason, but the counts do not show which is right. That takes field-measured trees. Every method will miss small trees under the canopy, so treetop counts should not be reported as trees per acre.")

    h2("Slope")
    p(f"Half of the land is steeper than about {b['slope_median']:.0f} percent. Table 8 uses the classes on TRPA's slope map service. It comes from the 10-meter layer and covers the {n(b['slope_acres'])} acres with ground data.")
    table([["Slope", "Acres", "Share of land with ground data"], *classes(b["slope"], ["0 to 5 percent", "5 to 15 percent", "15 to 30 percent", "30 to 50 percent", "Over 50 percent"])],
          [3600, 2400, 3360], "Table 8. Land by slope class")

    h2("Ground change, 2010 to 2022")
    p(f"The comparison found {n(sum(k['sites'] for k in g))} places where the ground changed. More than half are not useful leads: {n(kind('Uncertain')['sites'])} are uncertain, mostly thick brush or rough rock, and {n(kind('snow')['sites'])} look like old snow. That leaves {to_review} to review. "
      f"About {100 * moved(kind('grading')) / sum(map(moved, review)):.0f} percent of the volume in those {to_review} places looks like grading or construction.")
    table([["Likely cause", "Places", "Acres", "Ground lost (cubic yards)", "Ground gained (cubic yards)"],
           *[[k["kind"], n(k["sites"]), n(k["acres"]), near(k["cut_yd3"], -3), near(k["fill_yd3"], -3)] for k in map(kind, ("grading", "Stream", "slide", "debris", "Other"))]], [3360, 1100, 1100, 1900, 1900], "Table 9. Places to review, by likely cause")
    p("Volumes are the difference between the two surfaces, so soil that was dug up and put back at the same height does not count. Stockpiles do. Losses and gains do not balance, because material also comes into the Basin and leaves it.")
    p(f"**Large grading.** Of the grading places, {sum(v > 5000 for v in grading)} moved more than 5,000 cubic yards each, and {sum(v > 1000 for v in grading)} moved more than 1,000. The largest are:")
    bullets([
        "**Northeast of Meyers (38.8745, -119.9871).** About 20 acres, with 227,000 cubic yards lost and 176,000 gained. The surface looks like an engineered cap. It may be the Meyers Landfill, which LT Info lists as capped in 2011 and 2012, but the location still has to be confirmed.",
        "**Yard west of the airport (38.9021, -120.0070).** Large stockpiles, about 86,000 cubic yards more than in 2010.",
        "**Quarry near Kingsbury Grade (38.9769, -119.9013).** About 66,000 cubic yards gained and 13,000 lost.",
        "**Stateline (38.9624, -119.9373).** About 44,000 cubic yards lost where the event center was built, and 40,000 gained on the golf course next to US 50. The Tahoe Daily Tribune reported in June 2021 that more than 50,000 cubic yards were being excavated, with soil going to the golf course and to a second project. The match is a useful check on the method.",
    ])
    p("**Streams.** On the Upper Truckee River beside the airport, the old straight channel was filled and the river now follows a winding one. The dam at the former Incline Lake also shows as removed, with a cut 22 feet deep.")
    p(f"**Slides and debris flows.** The survey found few, and all are small. Looking at each one by eye, four are convincing: a rock deposit near Luther Pass (38.8068, -119.9783), a bluff on the west shore that stepped back about 30 feet (39.0517, -120.1261), a gully that got deeper in the southeast (38.8564, -119.9516), and a stream bank failure on the west side (39.1361, -120.1813). The other {n(kind('slide')['sites'] + kind('debris')['sites'] - 4)} may be errors in the 2010 or the 2022 surface. Slides older than 2010 would need a different method, because they do not show as change.")
    image("f_change_map.png", 4.2, "Map of the Lake Tahoe Basin with places where the ground changed. Grading clusters around Stateline, South Lake Tahoe, Meyers, Incline Village, Kings Beach, and Tahoe City. Slides and debris flows are few and mostly in the southwest and south", "Figure 6. Places where the ground changed between 2010 and 2022. Larger symbols mean more soil. Snow, uncertain, and other places are not shown.")
    image("f_change_sites.png", 5.0, "Five rows of ground surfaces from 2010 and 2022 with a map of the change: a large graded site, an excavation, a filled river channel, a bluff failure, and a rock deposit", "Figure 7. Examples of ground change. Red is lower and blue is higher in 2022. Gray has no data or is a building. Outlines are the mapped places.")

    if flow:
        first = sum(x["miles"] for x in flow if int(x["stream_order"]) == 1); h2("Drainage")
        p(f"The Basin-wide run mapped {n(flow_miles)} miles of flow lines in {dr.get('watersheds') or 64} watersheds. About {100 * first / sum(x["miles"] for x in flow):.0f} percent is first order, the smallest paths. The lines include ditches and swales, so this is not a count of stream miles."
          + (f" The run reused {n(dr['culverts'])} culverts and other openings from the 2010 surface and cut {n(dr['paths'])} more paths through road fills and other blockages." if has("culverts", "paths") else ""))
        p("On Dec. 31, 2026, the lines were compared with the streams TRPA already maps. About 94 percent of the length of year-round streams has a flow line within 30 meters. The flow lines also cross lakes and ponds as straight lines, which are not real channels. "
          + (f"Those make up {n(lake)} miles, or {100 * lake / flow_miles:.0f} percent of the total. The layer marks the lines that are mostly inside a lake or pond, so they can be left off a stream map." if lake is not None else "Those make up about 155 miles, or 5 percent of the total."))
        p("The steps were first tested on the Wood Creek watershed in Incline Village. In an earlier version, the creek left its channel above SR 28 because fill blocked a short stretch. With that fixed, the mapped flow follows the creek under the highway to the lake. The Basin-wide lines have not yet been compared with culvert and storm drain records.")
    else:
        h2("Drainage, test area")
        p("The drainage steps were tested on the Wood Creek watershed in Incline Village. The test opened about 330 culverts and other blockages taken from the 2010 surface and cut 270 more paths. It mapped about 21 miles of flow lines. In an earlier version, the creek left its channel above SR 28 because fill blocked a short stretch. With that fixed, the mapped flow follows the creek under the highway to the lake.")
    if flow:
        image("f_flow_basin.png", 5.3, "Two maps of flow lines on shaded ground. Left, the whole Basin, with the larger streams drawn wider and an orange box around Wood Creek. Right, every flow line in the Wood Creek watershed, from its headwaters to the lake", "Figure 8. Flow lines across the Basin and in the Wood Creek watershed, Incline Village. The Basin map shows only lines that drain 40 acres or more. Wider lines drain more land.")
    else:
        image("f_flow.png", 6.3, "Two maps of flow lines on shaded ground. Left, the Wood Creek watershed from its headwaters to the lake. Right, the creek crossing SR 28 in its own channel, with smaller flow lines along streets", "Figure 8. Flow lines in the Wood Creek watershed, Incline Village. Wider lines drain more land. Many small lines in the neighborhood follow streets and ditches.")

    h2("Buildings and impervious surface, test area")
    p("**Buildings can be updated from these points.** TRPA's 2019 impervious layer maps 44,739 buildings. In a test on one South Lake Tahoe tile, the points showed roof on at least a fifth of the footprint for 664 of the 716 mapped buildings over 30 square meters, and on at least half for 506. Trees hide some roofs, and some buildings may be gone. The test also found 32 likely roofs that are not in the 2019 layer. They may be new, or the layer may have missed them.")
    image("f_roofs.png", 4.5, "Map of a South Lake Tahoe neighborhood showing roofs found in the LiDAR points, 2019 building outlines, and likely roofs missing from the 2019 layer", "Figure 9. Roof test in South Lake Tahoe. Most roofs match the 2019 outlines, and a few are not in the layer.")
    p("**Pavement needs aerial imagery too.** In the same tile, the strength of the laser return sorted pavement from other open ground correctly about 72 percent of the time. That is not good enough on its own. Aerial imagery with a near-infrared band, taken close to 2022, should improve it.")

    h1("Accuracy and limits")
    bullets([
        "**No field validation yet.** No layer has been compared with field-measured trees or plots. The accuracy in Table 1 is what USGS tested for its own ground surface. It does not describe the forest layers.",
        "**The data show 2022.** Later fire, treatment, growth, and tree death are not included. Delayed mortality from the Caldor Fire may not be fully captured.",
        "**Cover depends on how it is counted.** Thirty-meter cover is a share of laser pulses, not of ground area, and it runs higher than the average of the 1-meter cells. Choose one version before comparing cover with a cutoff, such as the 40 and 50 percent lines between open and closed canopy in the TRPA forest health standards.",
        "**Some roof remains in the canopy.** In five built-up tiles checked after the run, 80 to 86 percent of the area well inside mapped buildings is blank in the canopy height layer. In the two looked at closely, the rest is mostly tree crowns over roofs, plus the rims of some large or stepped roofs. Decks, power lines, and parked trucks can also count as canopy. In neighborhoods, use the canopy layers for blocks and larger areas.",
        "**Ground change places are leads, not findings.** No geologist has looked at them, and they have not been compared with permits. Changes smaller than about half a meter, or narrower than about 6 meters, are missed. Old snow, thick brush, and cliffs can look like change.",
        "**Flow lines come from the shape of the land.** They do not show whether water is there. Storm drain pipes are not included, and some culverts are missing, so check a crossing before relying on it.",
        "**Extreme values can be false.** Clouds and birds can only be found where flight lines overlap, so a few may remain. A maximum height above about 60 meters is more likely to be a wire, a bird, or a cliff edge than a tree. Use the 95th percentile for canopy height.",
        "**Water and edges are incomplete.** Terrain layers cover slightly less area than canopy layers because they need nearby ground points.",
        "**Shape statistics are sensitive.** Skewness and kurtosis can be very large in open cells with few tall returns.",
    ])

    h1("Next steps")

    h2("Finish this project")
    bullets([
        *([] if ran("change", "hydro") else ["Run the ground change and drainage steps on the server. The ground change results here came from a full run on a workstation, and drainage has been run on one watershed."]),
        f"Review the {to_review} ground change places with a geologist and with permit staff, largest first.",
        "Compare the flow lines with TRPA's culvert and storm drain records.",
        "Compare cover, height, and treetops with field plots measured between about 2020 and 2024.",
        "Decide how to fill the northeast and east gap for the other layers.",
        "Deliver the final files through Box, load the layers to SDE, and publish the map services. Appendix C has the plan.",
    ], 3)

    h2("Update the impervious surface layer")
    p("The test shows that buildings can be updated from the points, and that pavement needs aerial imagery too. The practical approach is to start with the 2019 layer, flag likely changes, and have staff review them. The result would support planning and tracking. It would not replace a coverage verification on a parcel.")

    h2("Build a 3D model")
    p("These data can support a 3D scene of the Basin, but not a photo-realistic mesh, which is built from overlapping aerial photos. A scene would have three parts:")
    bullets([
        "**Ground.** A mesh of the 1-meter ground surface with aerial imagery draped over it.",
        "**Buildings.** Models with roof shapes, made from the points and building footprints.",
        "**Trees.** Symbols sized by the height and crown width of each mapped tree.",
    ])
    p("TRPA should start with one town center. The scene could show how a proposed building compares with its neighbors and the trees around it.")

    h2("Other products for planning")
    p("Table 10 lists other products this survey could support. Buildings, canopy change, and the parcel summary should come first, because they would serve the most programs. All of them show conditions in 2022.")
    table([["Product", "What it would help with", "What it needs"],
           ["Building footprints and heights", "Town center height and massing, and changes since 2019", "Staff review. Heights are for screening, because TRPA measures from natural ground, which LiDAR cannot see under a building"],
           ["Canopy change, 2010 to 2022", "Effects of fire and thinning, and forest health standards", "The public 2010 LiDAR points, matched to this survey"],
           ["Parcel summary", "Canopy cover, tree count, slope class, and building height for each parcel", "The final canopy layers, with roofs removed"],
           ["Trees near buildings and roads", "Defensible space and evacuation routes", "Trees checked in the field"],
           ["Low wet ground and channel shape", "Stream environment zones and stream restoration", "The new flow layers, and field checks"],
           ["Steep slope hazard screening", "Landslide, debris flow, rockfall, and avalanche exposure for roads and buildings", "Specialist review before any rating is used"],
           ["Views from the lake and roads", "Scenic review of shoreline and ridgeline projects", "Viewpoints from the scenic program"],
           ["Road and trail grades", "Trail planning, accessibility, and erosion from old roads", "Field checks under dense canopy"],
           ["Sun and shade", "Rooftop solar and icy road segments", "Building models"]],
          [2560, 3500, 3300], "Table 10. Products to consider next")

    h1("References")
    for t in ["Berner, L. T., and Law, B. E. (2016). Plant traits, productivity, biomass and soil properties from forest sites in the Pacific Northwest, 1999-2014. Scientific Data, 3, 160002. https://doi.org/10.1038/sdata.2016.2",
              "Lake Tahoe Info. Project 01.02.01.0030, Meyers Landfill. https://eip.laketahoeinfo.org/Project/FactSheet/01.02.01.0030",
              "Lake Tahoe Info. Project 04.01.02.0005, LiDAR and Multi-spectral Geospatial Data Acquisition for the Lake Tahoe Basin. https://eip.laketahoeinfo.org/projects/fact-sheet/04.01.02.0005",
              "Lindsay, J. B., and Dhun, K. (2015). Modelling surface drainage patterns in altered landscapes using LiDAR. International Journal of Geographical Information Science, 29(3), 397-411.",
              "Martin-Ducup, O., Dupuy, J.-L., Soma, M., and others (2025). Unlocking the potential of Airborne LiDAR for direct assessment of fuel bulk density and load distributions for wildfire hazard mapping. Agricultural and Forest Meteorology, 362, 110341. https://doi.org/10.1016/j.agrformet.2024.110341",
              "McCune, B., and Keon, D. (2002). Equations for potential annual direct incident radiation and heat load. Journal of Vegetation Science, 13, 603-606.",
              "Murphy, M. A., Evans, J. S., and Storfer, A. (2010). Quantifying Bufo boreas connectivity in Yellowstone National Park with landscape genetics. Ecology, 91(1), 252-261.",
              "Nuth, C., and Kaab, A. (2011). Co-registration and bias corrections of satellite elevation data sets for quantifying glacier thickness change. The Cryosphere, 5, 271-290.",
              "Open Forest Observatory. Individual tree detection tutorial. https://docs.openforestobservatory.org/tutorials/itd/1_detection/",
              "OpenTopography. Lake Tahoe Basin Lidar, collected August 2010. https://portal.opentopography.org/datasetMetadata?otCollectionID=OT.032011.26910.1",
              "Popescu, S. C., and Wynne, R. H. (2004). Seeing the trees in the forest: Using lidar and multispectral data fusion with local filtering and variable window size for estimating tree height. Photogrammetric Engineering and Remote Sensing, 70(5), 589-604.",
              "Tahoe Daily Tribune (June 2, 2021). Events center excavation in South Tahoe has 'green' lining. https://www.tahoedailytribune.com/news/events-center-excavation-in-south-tahoe-has-green-lining/",
              "Tahoe Regional Planning Agency. Impervious surface, 2019. https://maps.trpa.org/server/rest/services/Impervious_Surface_2019/MapServer",
              "U.S. Geological Survey (2024). CA_SierraNevada_B22 project report. https://rockyweb.usgs.gov/vdelivery/Datasets/Staged/Elevation/metadata/CA_SierraNevada_B22/USGS_CA_SierraNevada_B22_Project_Report.pdf",
              "U.S. Geological Survey. 3D Elevation Program, CA_SierraNevada_B22 lidar point cloud. https://rockyweb.usgs.gov/vdelivery/Datasets/Staged/Elevation/LPC/Projects/CA_SierraNevada_B22/"]:
        p(t, "Reference")

    p("Appendix A. Data dictionary", "Heading1", "<w:pageBreakBefore/>")
    p("Raster file names start with lidar2022. The 30-meter statistics and terrain layers have the same names in height_stats_30m and sig_package. The layers from cc to cbh belong to the package in Appendix D. The rows after cbh are fields of the tree, gap, flow line, and ground change layers.")
    table([["Layer", "Meaning", "Units"],
           ["chm_1m", "Canopy height", "Meters"], ["dtm_1m", "Ground surface elevation", "Meters, NAVD88"], ["dsm_1m", "Top surface elevation, including buildings", "Meters, NAVD88"],
           ["slope_pct_1m, slope_1m", "Slope of the ground; 100 percent is 45 degrees", "Percent; degrees"], ["hillshade_1m", "Shaded relief of the ground", "0 to 255"],
           ["dtm_hydro_1m", "Ground surface that water can pass through. For drainage work only", "Meters, NAVD88"], ["flowdir_1m", "Neighbor each cell drains to, in ArcGIS codes: 1 is east, 4 south, 16 west, 64 north", "Code"],
           ["flowacc_1m", "Cells that drain through each cell; divide by 4,047 for acres", "Cells of 1 square meter"], ["ground_change_2010_2022_2m", "2022 ground minus 2010 ground; positive is higher in 2022", "Meters"],
           ["cover_1m, cover5m_1m", "First returns above 2 meters, and above 5 meters, in each square meter", "Percent"], ["midcanopy_1m", "Returns from 2 to 8 meters over returns above 0.5 meters, in each square meter", "Percent"],
           ["cover_30m, cover5m_30m", "First returns above 2 meters, and above 5 meters", "Percent"], ["p95_30m", "95th percentile height of returns above 2 meters", "Meters"],
           ["midcanopy_30m, understory_frac_2_8m", "Returns from 2 to 8 meters over returns above 0.5 meters", "Share, 0 to 1"],
           ["solid_frac_30m", "First returns above 2 meters that were the only return; near 1 suggests a roof or rock", "Share, 0 to 1"],
           ["return_density_30m, ground_density_30m", "Returns used, and ground returns", "Per square meter"],
           ["all_ or gt2_ mean, median, max, sd", "Average, middle, highest, and standard deviation of height", "Meters"],
           ["all_ or gt2_ p10, p25, p75, p90", "Height percentiles; the median is the 50th", "Meters"],
           ["all_ or gt2_ cv, skew, kurt", "Coefficient of variation, skewness, and kurtosis (a normal curve is 3)", "None"],
           ["cover_gt2m_pct", "Canopy cover, with the 400-return minimum", "Percent"],
           ["elev_m, slope_deg", "Elevation and slope", "Meters; degrees"], ["slope_pct", "Slope at 10 meters, in percent", "Percent"], ["aspect_deg", "Downhill direction clockwise from north; -1 is flat. True north at 30 meters, grid north at 10 meters", "Degrees"],
           ["northness, eastness", "Aspect as north to south and east to west", "-1 to 1"], ["hli", "Heat load index; higher is warmer", "Index"],
           ["hsp_standardized, hsp_as_coded", "Slope position, equal weights and published code; high is ridge, low is valley", "Index"],
           ["tpi_150m, tpi_500m", "Elevation compared with surroundings within 150 and 500 meters", "Meters"], ["dist_water_m", "Distance to the nearest mapped stream or lake", "Meters"],
           ["cc, ch", "Canopy cover and height for fuels; 0 where cover is under 10 percent", "Percent; meters"],
           ["cbd, cfl", "Canopy bulk density and fuel load; experimental", "kg/m³; kg/m²"], ["cbh", "Canopy base height; not for use", "Meters"],
           ["tree_id", "Number shared by a treetop and its crown", "None"], ["height_m, elev_m", "Height of the treetop above ground, and ground elevation under it", "Meters; meters, NAVD88"],
           ["crown_m2, crown_diam_m", "Crown area seen from above, and the diameter of a circle that size", "Square meters; meters"], ["on_building", "1 where the treetop falls on a mapped building, often a roof and not a tree", "0 or 1"],
           ["gap_id, acres", "Number of the canopy gap, largest first, and its area", "None; acres"],
           ["stream_order, drains_acres", "Strahler order of a flow line, and the land that drains to its lower end", "None; acres"], ["in_lake, lake_ft", "Whether a flow line is mostly inside a lake or pond, and the length of it that is", "Yes or No; feet"], ["kind, staff_review", "First guess at the cause of a ground change, and a blank for the reviewer", "Text"],
           ["cut_yd3, fill_yd3, net_yd3", "Volume lost, volume gained, and gained minus lost", "Cubic yards"], ["brush_pct", "Share of the place under vegetation 1 to 6 meters tall", "Percent"], ["times_usual", "Change compared with the usual difference around it; under 6 is weak evidence", "Ratio"]],
          [3100, 4460, 1800])

    p("Appendix B. Main settings", "Heading1")
    table([["Setting", "Value"], ["Working projection", "EPSG 26910; SIG package in EPSG 5070"], ["Buffer around the TRPA boundary", "500 meters"], ["Highest height kept", "80 meters"],
           ["Cloud and bird check", "2-meter cells; from 20 meters up, or lower beneath a cloud; needs 100 points from other flight lines"],
           ["Point classes removed from canopy", "Noise (7 and 18), buildings (6), water (9), and bridges (17)"],
           ["Roof check", "Half-meter cells; roofs at least 2 meters high. Where no building is mapped, at least 30 square meters, no higher than 25 meters, and at least 60 percent single returns"],
           ["Ground change", "At least 0.5 meters and 4 times the usual difference nearby; patches of 100 square meters; places of 400 square meters and 200 cubic meters. Brush means at least 70 percent covered by vegetation 1 to 6 meters tall"],
           ["Drainage", "Ponds at least 0.15 meters deep and 20 square meters are opened, by cuts up to 60 meters long and 6 meters high; blockages on mapped streams up to 80 meters long; flow lines start at 5 acres"], ["Minimum returns for a 30-meter cell", "400 for height statistics; 30 above 2 meters for gt2 layers"],
           ["Leaf mass per area", "0.225 kilograms per square meter"], ["Wood density", "400 kilograms per cubic meter, assumed"], ["Clumping and leaf projection", "0.77 and 0.5, defaults from the published method"],
           ["Code", "github.com/trpa-agency/general-purpose, folder lidar-2022. The technical report, Appendix D, has the steps to run it again"]], [3700, 5660])

    p("Appendix C. SDE and map service plan", "Heading1", "<w:pageBreakBefore/>")
    p("This appendix is the plan for TRPA's databases and map server. Nothing in the 2022 columns has been loaded or published yet, except the bare earth raster, which was already in SDE.")

    h2("SDE layers")
    p("Rasters go to the sde_imagery database and feature classes go to sde. All are owned by SDE and use NAD83 UTM zone 10 North. Every 2010 layer stays.")
    table([["Layer", "2010, keep", "2022, new"],
           ["Bare earth", "DEM_BareEarth_LiDAR_2010", "DEM_BareEarth_LiDAR_2022_1M (already loaded)"],
           ["Hydro-enforced bare earth", "DEM_BareEarth_LiDAR_2010 is hydro-enforced", "DEM_BareEarth_HydroEnforced_LiDAR_2022_1M"],
           ["Flow", "None", "FlowDirection_LiDAR_2022_1M, FlowAccumulation_LiDAR_2022_1M, FlowLines_LiDAR_2022"],
           ["Ground change", "Compares both years", "GroundChange_LiDAR_2010_2022_2M (raster), GroundChange_LiDAR_2010_2022 (places)"],
           ["Top surface", "None", "DSM_LiDAR_2022_1M"],
           ["Slope, percent", "Slope_LiDAR_2010", "SlopePercent_LiDAR_2022_1M"],
           ["Slope classes", "Slope_Reclassified", "None; the map service draws classes from percent slope"],
           ["Hillshade", "Hillshade_LiDAR_2010", "Hillshade_LiDAR_2022_1M"],
           ["Canopy hillshade", "Hillshade_Canopy_LiDAR_2010", "None; the map service shades the top surface"],
           ["Canopy height", "None", "CanopyHeight_LiDAR_2022_1M"],
           ["Canopy cover", "None", "CanopyCover2m_LiDAR_2022_1M, CanopyCover5m_LiDAR_2022_1M"],
           ["Understory share", "None", "UnderstoryShare_LiDAR_2022_1M"],
           ["Trees", "Trees_36in_TAO_2010", "TreeTops_LiDAR_2022, TreeCrowns_LiDAR_2022"],
           ["Canopy gaps", "None", "CanopyGaps_LiDAR_2022"]],
          [1560, 2900, 4900], "Table 11. Expected SDE layers by year")
    p("The 11 new rasters should add about 18 gigabytes to sde_imagery, which now holds about 300. **Slope is loaded in percent** because the 2010 slope and TRPA's slope classes are in percent. The 2010 slope has 2-meter cells. On two test areas, the median slope of the two years was within 1 point.")

    h2("Cached map services")
    p("The 2022 layers people will want on a map each get their own cached map service on maps.trpa.org. Canopy cover above 5 meters stays in SDE only. A cached service is drawn ahead of time as one picture, so two years in one service would cover each other and could not be turned on and off separately.")
    p("The slope service uses the same classes as the 2010 service: 0 to 5, 5 to 15, 15 to 30, 30 to 50, and over 50 percent. One-meter detail is fully drawn by zoom level 17. Levels 18 and 19 add no detail, but they keep a layer visible when someone zooms in to a parcel.")
    table([["Layer", "2010 service, keep", "2022 service, new", "Drawn as"],
           ["Elevation", "Tahoe_Elevation", "Tahoe_Elevation_2022_Cached", "Elevation classes"],
           ["Slope", "Slope_Class_Cached", "Tahoe_Slope_Percent_2022_Cached", "Five slope classes"],
           ["Hillshade", "Tahoe_Hillshade_Cached", "Tahoe_Hillshade_2022_Cached", "Gray shading"],
           ["Canopy hillshade", "Tahoe_Canopy_Hillshade_Cached", "Tahoe_Canopy_Hillshade_2022_Cached", "Gray shading"],
           ["Canopy height", "None", "Tahoe_Canopy_Height_2022_Cached", "Height classes"],
           ["Canopy cover", "None", "Tahoe_Canopy_Cover_2022_Cached", "Table 5 classes"],
           ["Understory share", "None", "Tahoe_Understory_Share_2022_Cached", "Percent classes"],
           ["Trees", "Large_Trees_Reference", "Tahoe_Trees_2022_Cached", "Crowns and tops"],
           ["Canopy gaps", "None", "Tahoe_Canopy_Gaps_2022_Cached", "Filled outlines"],
           ["Flow lines", "None", "Tahoe_Flow_Lines_2022_Cached", "Lines by order"]],
          [1480, 2850, 3350, 1680], "Table 12. Expected map services by year")
    table([["Setting", "Value"],
           ["Source", "The SDE layers in Table 11, not the files on the project drive"],
           ["Tile scheme", "Web Mercator, the same as TRPA's other cached services"],
           ["Zoom levels", "8 to 19 (1:2,311,162 to 1:1,128), like Tahoe_Elevation; trees and gaps from 15 (1:18,056)"],
           ["Tile format", "PNG for color classes; Mixed for shaded layers"],
           ["Operations", "Map, Query, and Data, so a click returns the cell value or tree height. Map only for the two hillshades"],
           ["Cache size", "Up to about 330,000 tiles and 10 gigabytes for each Basin-wide service, estimated from the 2010 canopy hillshade tiles"],
           ["Sharing", "Public, except trees and gaps, which stay with staff until they are compared with field measurements"]],
          [1560, 7800], "Table 13. Recommended settings for the 2022 services")

    h2("Labels by year")
    p("Every raster and service should say its year where people see it. Keep the 2010 raster names and service addresses as they are, because existing maps and apps point to them. Change the layer names and portal titles instead.")
    bullets([
        "**Needs a year:** the layer named Slope in Slope_Class_Cached, the layer named Trees > 36\" in Large_Trees_Reference, the layer named Terrestrial Hillshade in Tahoe_Hillshade_Cached, and the raster Slope_Reclassified. The classes in Slope_Reclassified match the 2010 slope in every one of 180,000 cells compared. Confirm that Terrestrial Hillshade draws the 2010 raster first.",
        "**Already labeled 2010:** the bare earth layer in Tahoe_Elevation, the canopy hillshade service, and the other 2010 rasters in Table 11.",
        "**Pattern for all titles:** the layer, then the year and source, such as Slope in Percent, 2022 LiDAR and Slope Classes, 2010 LiDAR.",
    ])

    p("Appendix D. Wildfire modeling package", "Heading1", "<w:pageBreakBefore/>")
    p("Spatial Informatics Group (SIG) is modeling wildfire for the Transportation Resilience Improvement Plan. Its model runs on the 30-meter LANDFIRE grid, so TRPA made a separate set of layers from the same points. The height statistics were calculated directly on that grid, not resampled from TRPA's rasters. Use the TRPA layers for other work.")
    table([["Folder", "Contents", "Grid", "Recommended use"],
           ["sig_package", "Height statistics and terrain on the LANDFIRE grid", "30 m, Albers", "Deliver to SIG"],
           ["fuels_30m", "Cover, height, bulk density, fuel load, and base height", "30 m, UTM 10N", "Internal; do not share base height"],
           ["fuels_landfire_grid", "Fuels in LANDFIRE units and difference maps", "30 m, Albers", "Internal; do not share base height"]],
          [1960, 3500, 1500, 2400], "Table 14. Wildfire modeling folders")
    p("SIG's grid matches the LANDFIRE grid cell for cell. SIG's rasters extend 50 kilometers past the Basin, and these do not.")
    h2("How canopy fuels were estimated")
    p("Canopy bulk density and base height were estimated from the vertical pattern of returns with the method of Martin-Ducup and others (2025). The method converts the share of pulses stopped in each 1-meter layer into leaf area, then into fuel mass. Leaf values are based on western conifers in Berner and Law (2016). These are modeled estimates, not measurements, and they are not calibrated to Tahoe forests.")
    h2("Comparison with LANDFIRE")
    p("LANDFIRE is the national fuels dataset SIG already uses. LiDAR shows more and taller canopy. The comparison below uses LANDFIRE 2025. Results against LANDFIRE 2023 are nearly the same. It covers every cell with data, including the 500-meter buffer.")
    table([["Layer", "LiDAR average", "LANDFIRE average", "Average difference", "Typical size of difference"],
           ["Canopy cover (%)", "49.4", "41.5", "+7.8", "14.3"], ["Canopy height (m)", "24.3", "21.5", "+2.8", "6.3"],
           ["Canopy bulk density (kg/m³)", "0.053", "0.076", "-0.023", "0.031"]], [2760, 1500, 1700, 1700, 1700],
          "Table 15. LiDAR and LANDFIRE 2025 where both map forest (689,905 cells)")
    p("LiDAR classes 83 percent of cells as forest, using LANDFIRE's rule of 10 percent cover, while LANDFIRE classes 66 percent. Single cells differ more than the averages do: the typical cover difference is 14 percentage points in either direction. LANDFIRE is suited to landscape-scale work, and LiDAR is the better guide to a particular stand in 2022. The LANDFIRE version is also newer than the survey, so some differences may be real change.")
    image("f_landfire.png", 5.6, "Two histograms of LiDAR minus LANDFIRE. Cover differences center near plus 8 points and height differences near plus 3 meters, both with wide spread", "Figure 10. LiDAR minus LANDFIRE 2025, by cell. Values past each end are grouped into the last bar.")
    h2("Canopy base height")
    p("Canopy base height is the lowest height with enough fuel to carry fire into the crowns. It depends on a cutoff for how much fuel is enough. With LANDFIRE's cutoff, 82 percent of forest cells fall at the 2-meter minimum the method allows. Raising the cutoff moves cells from the bottom of the canopy to the top without settling on a believable middle.")
    table([["Cutoff (kg/m³)", "Cells at the 2-meter minimum", "Median base height", "Cells that never reach the cutoff"],
           ["0.012 (LANDFIRE)", "82%", "2.0 m", "1%"], ["0.020", "66%", "2.0 m", "6%"], ["0.030", "47%", "3.0 m", "19%"], ["0.050", "22%", "16.3 m", "57%"]],
          [2100, 2520, 2100, 2640], "Table 16. Canopy base height at four cutoffs")
    p("**Recommendation: do not publish or share this layer.** SIG already uses LANDFIRE for base height, so its work is not affected.")
    h2("Questions for SIG")
    bullets([
        "Which version of slope position does the model expect: equal weights, or the published code?",
        "Should height statistics include the low returns near the ground?",
        "Which measure of heat load does the model use?",
    ])


def style(i, name, rpr="", ppr="", based="Normal", nxt=None, typ="paragraph"):
    return (f'<w:style w:type="{typ}" w:styleId="{i}"><w:name w:val="{name}"/>' + (f'<w:basedOn w:val="{based}"/>' if based else "") + (f'<w:next w:val="{nxt}"/>' if nxt else "")
            + f"<w:qFormat/><w:pPr>{ppr}</w:pPr><w:rPr>{rpr}</w:rPr></w:style>")


def save(out, title, footer):
    """Write everything added so far by p, table, and image as one Word file. build_technical_report.py uses this too."""
    NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"'
    X = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'; F = '<w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Calibri" w:eastAsia="Calibri"/>'
    sect = '<w:sectPr><w:footerReference w:type="default" r:id="rFoot"/><w:pgSz w:w="12240" w:h="15840"/><w:pgMar w:top="1440" w:right="1440" w:bottom="1260" w:left="1440" w:header="720" w:footer="600" w:gutter="0"/></w:sectPr>'
    doc = f"{X}<w:document {NS}><w:body>{''.join(body)}{sect}</w:body></w:document>"
    sty = (f'{X}<w:styles {NS}><w:docDefaults><w:rPrDefault><w:rPr>{F}<w:color w:val="003B71"/><w:sz w:val="22"/><w:szCs w:val="22"/><w:lang w:val="en-US"/></w:rPr></w:rPrDefault><w:pPrDefault><w:pPr><w:spacing w:before="0" w:after="140" w:line="276" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>'
           '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/></w:style><w:style w:type="table" w:default="1" w:styleId="TableNormal"><w:name w:val="Normal Table"/><w:tblPr><w:tblInd w:w="0" w:type="dxa"/><w:tblCellMar><w:left w:w="108" w:type="dxa"/><w:right w:w="108" w:type="dxa"/></w:tblCellMar></w:tblPr></w:style>'
           + style("Title", "Title", '<w:b/><w:sz w:val="48"/>', '<w:spacing w:before="200" w:after="40" w:line="240" w:lineRule="auto"/>') + style("Subtitle", "Subtitle", '<w:color w:val="0072CE"/><w:sz w:val="28"/>', '<w:spacing w:after="80"/>')
           + style("Byline", "Byline", '<w:color w:val="666666"/><w:sz w:val="20"/>', '<w:pBdr><w:bottom w:val="single" w:sz="12" w:space="8" w:color="0072CE"/></w:pBdr><w:spacing w:after="200"/>')
           + style("Heading1", "heading 1", '<w:b/><w:color w:val="0072CE"/><w:sz w:val="32"/>', '<w:keepNext/><w:keepLines/><w:spacing w:before="320" w:after="100"/><w:outlineLvl w:val="0"/>', nxt="Normal")
           + style("Heading2", "heading 2", '<w:b/><w:sz w:val="25"/>', '<w:keepNext/><w:keepLines/><w:spacing w:before="220" w:after="80"/><w:outlineLvl w:val="1"/>', nxt="Normal")
           + style("Caption", "caption", '<w:color w:val="555555"/><w:sz w:val="19"/>', '<w:keepLines/><w:spacing w:before="60" w:after="120" w:line="240" w:lineRule="auto"/>') + style("ListParagraph", "List Paragraph", "", '<w:spacing w:after="80"/>')
           + style("TableText", "Table Text", '<w:sz w:val="19"/>', '<w:spacing w:before="40" w:after="40" w:line="240" w:lineRule="auto"/>') + style("Reference", "Reference", '<w:sz w:val="20"/>', '<w:spacing w:after="80" w:line="240" w:lineRule="auto"/><w:ind w:left="360" w:hanging="360"/>')
           + style("Code", "Code", '<w:rFonts w:ascii="Consolas" w:hAnsi="Consolas" w:cs="Consolas"/><w:noProof/><w:sz w:val="17"/>', '<w:keepLines/><w:shd w:val="clear" w:color="auto" w:fill="EEF4FA"/><w:spacing w:before="0" w:after="0" w:line="264" w:lineRule="auto"/>')
           + '<w:style w:type="table" w:styleId="TRPA"><w:name w:val="TRPA Table"/><w:basedOn w:val="TableNormal"/><w:tblPr><w:tblStyleRowBandSize w:val="1"/><w:tblBorders><w:top w:val="single" w:sz="4" w:color="B4CBE8"/><w:bottom w:val="single" w:sz="4" w:color="B4CBE8"/><w:insideH w:val="single" w:sz="4" w:color="D9E4F2"/></w:tblBorders></w:tblPr>'
           '<w:tblStylePr w:type="firstRow"><w:rPr><w:b/><w:color w:val="FFFFFF"/></w:rPr><w:tcPr><w:shd w:val="clear" w:color="auto" w:fill="003B71"/></w:tcPr></w:tblStylePr></w:style></w:styles>')
    lvl = lambda fmt, txt: f'<w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="{fmt}"/><w:lvlText w:val="{txt}"/><w:lvlJc w:val="left"/><w:pPr><w:ind w:left="450" w:hanging="300"/></w:pPr></w:lvl>'
    num = f'{X}<w:numbering {NS}>' + "".join(f'<w:abstractNum w:abstractNumId="{i}"><w:multiLevelType w:val="singleLevel"/>{lvl(*a)}</w:abstractNum>' for i, a in ((1, ("bullet", "\u2022")), (2, ("decimal", "%1.")), (3, ("decimal", "%1.")), (4, ("decimal", "%1.")), (5, ("decimal", "%1.")))) + "".join(f'<w:num w:numId="{i}"><w:abstractNumId w:val="{i}"/></w:num>' for i in range(1, 6)) + "</w:numbering>"
    foot = f'{X}<w:ftr {NS}><w:p><w:pPr><w:tabs><w:tab w:val="right" w:pos="{W}"/></w:tabs><w:spacing w:after="0"/></w:pPr>{runs(footer, chr(60) + "w:color w:val=" + chr(34) + "666666" + chr(34) + "/><w:sz w:val=" + chr(34) + "18" + chr(34) + "/>")}<w:r><w:tab/></w:r><w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r><w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>1</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r></w:p></w:ftr>'
    R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"; PR = '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    rel = f'{X}{PR}' + "".join(f'<Relationship Id="{i}" Type="{R}{t}" Target="{g}"/>' for i, t, g in [("rSty", "styles", "styles.xml"), ("rNum", "numbering", "numbering.xml"), ("rFoot", "footer", "footer1.xml")] + [(f"rImg{n}", "image", f"media/image{n}.png") for n in range(1, len(media) + 1)]) + "</Relationships>"
    CT = "application/vnd.openxmlformats-officedocument.wordprocessingml."
    ct = f'{X}<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Default Extension="png" ContentType="image/png"/><Override PartName="/word/document.xml" ContentType="{CT}document.main+xml"/><Override PartName="/word/styles.xml" ContentType="{CT}styles+xml"/><Override PartName="/word/numbering.xml" ContentType="{CT}numbering+xml"/><Override PartName="/word/footer1.xml" ContentType="{CT}footer+xml"/><Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/></Types>'
    core = f'{X}<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>{escape(title)}</dc:title><dc:creator>Tahoe Regional Planning Agency</dc:creator></cp:coreProperties>'
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", f'{X}{PR}<Relationship Id="r1" Type="{R}officeDocument" Target="word/document.xml"/><Relationship Id="r2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/></Relationships>')
        for n, t in (("document", doc), ("styles", sty), ("numbering", num), ("footer1", foot)):
            z.writestr(f"word/{n}.xml", t)
        z.writestr("word/_rels/document.xml.rels", rel); z.writestr("docProps/core.xml", core)
        for n, f in enumerate(media, 1):
            z.write(f, f"word/media/image{n}.png")


if __name__ == "__main__":
    ELEV_BULLET = (HERE / "elevation_check.txt").read_text(encoding="utf-8").strip()
    content(); save(OUT, "Lake Tahoe Basin 2022 LiDAR: Methods and Results", "2022 LiDAR methods and results, draft")
    print(OUT)