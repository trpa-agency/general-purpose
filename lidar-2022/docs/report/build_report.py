"""Builds the 2022 LiDAR methods and results report as a Word file, with the standard library and Pillow only."""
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


def table(rows, widths, caption=None):
    assert sum(widths) == W, sum(widths)
    if caption:
        p(caption, "Caption", "<w:keepNext/>")
    x = [f'<w:tbl><w:tblPr><w:tblStyle w:val="TRPA"/><w:tblW w:w="{W}" w:type="dxa"/><w:tblLayout w:type="fixed"/><w:tblLook w:val="0420" w:firstRow="1" w:lastRow="0" w:firstColumn="0" w:lastColumn="0" w:noHBand="0" w:noVBand="1"/></w:tblPr><w:tblGrid>'
         + "".join(f'<w:gridCol w:w="{w}"/>' for w in widths) + "</w:tblGrid>"]
    for i, r in enumerate(rows):
        x.append("<w:tr><w:trPr><w:cantSplit/>" + ("<w:tblHeader/>" if i == 0 else "") + "</w:trPr>")
        for w, c in zip(widths, r):
            x.append(f'<w:tc><w:tcPr><w:tcW w:w="{w}" w:type="dxa"/></w:tcPr><w:p><w:pPr><w:pStyle w:val="TableText"/>{"<w:keepNext/>" if len(rows) < 13 and i < len(rows) - 1 else ""}</w:pPr>{runs(str(c))}</w:p></w:tc>')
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


def content():
    image("logo.png", 1.5, "Tahoe Regional Planning Agency logo", jc="left", keep=False)
    p("2022 LiDAR Forest Structure and Terrain", "Title")
    p("Methods and results for the Lake Tahoe Basin", "Subtitle")
    p("Tahoe Regional Planning Agency. Draft for review, Dec. 29, 2026.", "Byline")

    h1("Summary")
    p("TRPA processed the 2022 U.S. Geological Survey (USGS) airborne LiDAR into a consistent set of maps of forest structure and terrain for the Lake Tahoe Basin. The set includes 1-meter surfaces for detailed mapping, 30-meter forest and terrain layers for analysis, and a package on the grid used by Spatial Informatics Group (SIG) for wildfire modeling.")
    bullets([
        "**Coverage is nearly complete.** The data cover 96.8 percent of the land inside the TRPA boundary, or about 198,400 acres. Most of the gap is along the northeast and east edges, which are not in the USGS delivery for the Basin.",
        "**Half of the land with data has canopy cover above about 43 percent.** Where cover is at least 10 percent, 71 percent of the area has a canopy height of 20 meters (66 feet) or more.",
        "**LiDAR shows more and taller canopy than LANDFIRE.** Where both sources map forest, LiDAR cover averages 8 percentage points higher and canopy height averages 2.8 meters higher. The two sources agree on what is forest in 77 percent of cells.",
        "**Canopy base height is not usable.** No reasonable setting gave a believable result, so TRPA recommends leaving it out of all deliveries. Canopy bulk density is experimental.",
        "**Roofs are counted as canopy in developed areas.** The points do not separate buildings from trees. Do not use the canopy layers in neighborhoods or town centers until roofs are removed.",
        "**No layer has been checked against field plots.** Cover and height are direct measurements from a high-density survey. Field comparison is still the most important next step.",
    ])

    h1("Purpose and source data")
    p("The work supports three needs: forest health monitoring at TRPA, the wildfire modeling SIG is doing for the Transportation Resilience Improvement Plan, and a current 1-meter terrain and canopy base for agency mapping.")
    p("LiDAR measures distance with laser pulses from an aircraft. Some pulses reflect from leaves and branches and others reach the ground, so one survey describes both the forest and the land under it. The source is the USGS 3D Elevation Program survey of the Sierra Nevada.")
    table([["Item", "Value"],
           ["Survey", "USGS 3D Elevation Program, project CA_SierraNevada_B22, work units 5 and 8"],
           ["Flown over the Basin", "June 2 to Aug. 24, 2022, by NV5 Geospatial, the summer after the 2021 Caldor Fire"],
           ["Dates of both work units", "Nov. 12, 2021, to Aug. 25, 2022, including areas outside the Basin"],
           ["USGS quality level", "Quality Level 1; both work units meet USGS requirements"],
           ["Tested ground elevation accuracy", "5.0 centimeters RMSE in open areas; 24.7 centimeters at the 95th percentile under vegetation"],
           ["Elevation reference", "NAVD88 heights in meters, GEOID18"],
           ["Original map projection", "NAD83(2011) UTM zones 10 North and 11 North"],
           ["Tiles used", "1,643 that touch the Basin and a 500-meter buffer: 1,639 from the TRPA archive and 4 downloaded from USGS; 157.1 gigabytes and 33 billion points"],
           ["Tiles with land results", "1,152; the other 491 have too few ground points to process, mostly because they are open lake"],
           ["Point density", "Median of 21.8 points per square meter across the selected tiles"]],
          [2700, 6660], "Table 1. Source data")
    p("USGS gives one date range for each work unit, but every point also carries a time stamp. Stamps read from all 1,152 land tiles show that the Basin was flown in summer, so deciduous trees should be in leaf. The earliest flights, on June 2, may have come before full leaf at high elevations. Of 26 tiles checked more closely, 17 were flown on two or more days, up to 11 weeks apart.")
    image("f_extent.png", 2.1, "Shaded relief map of the ground surface around Lake Tahoe with the TRPA boundary, showing gaps along the northeast and east edges", "Figure 1. The 2022 ground surface and the TRPA boundary. White areas inside the boundary have no data: the northeast and east edges, and smaller lakes.")

    h1("Methods")
    h2("From points to surfaces")
    p("Each tile was processed the same way, and all results were placed in NAD83 UTM zone 10 North so the two source projections line up.")
    bullets([
        "**Ground surface.** The average elevation of points USGS classified as ground, in 1-meter cells, with gaps filled from the nearest ground point and light smoothing. Cells more than 10 meters from any ground point are left empty.",
        "**Height above ground.** Each point's elevation minus the ground surface below it. Points classified as noise and points more than 80 meters above ground were removed.",
        "**Clouds and birds.** Some tiles held patches of cloud or smoke that USGS had not marked as noise. Left in, they look like very tall trees. Flight lines overlap and cross the same ground at different times, so a real treetop shows up in each of them and a cloud in only one. High points that the overlapping lines should have seen but did not were removed, along with the points beneath them that belonged to the same cloud.",
        "**Top surface.** The highest first return in each 1-meter cell, including buildings.",
        "**Canopy height.** The highest first return above ground in each 1-meter cell, leaving out points classified as water and bridges, with small pits filled. Roofs are still included, because the tiles checked have no building class.",
        "**Slope and hillshade.** Calculated from the 1-meter ground surface. Slope is given in percent and in degrees.",
        "**Canopy cover and understory share.** The 30-meter measures described below, counted in each square meter. They show single crowns and openings. Averages of the 1-meter cells do not match the 30-meter layers, because crowns catch more laser pulses than open ground. On one test tile, 30-meter cover was 4 points higher.",
    ], 2)
    image("f_detail.png", 6.3, "Three views of the same 600-meter square: smooth ground surface, bumpy top surface with trees, and canopy height colored from zero to 40 meters", "Figure 2. The same 600-meter square in three 1-meter products. Height above ground is what turns the first two into a map of trees.")
    h2("Forest structure at 30 meters")
    p("Thirty-meter layers were calculated from the points, not from the 1-meter rasters. This keeps information about the lower and middle canopy that a top-down surface loses.")
    bullets([
        "**Canopy cover.** The share of first returns more than 2 meters above ground. A second version uses 5 meters.",
        "**Canopy height.** The height below which 95 percent of returns above 2 meters fall. This is steadier than the single highest point.",
        "**Understory share.** Returns from 2 to 8 meters as a share of all returns above 0.5 meters. Higher values suggest more ladder fuel.",
        "**Height statistics.** Mean, median, maximum, spread, shape, and five percentiles, as requested by SIG. A cell needs at least 400 returns to be reported.",
    ])
    p("Height statistics come in two sets. Layers starting with **all** use every return that is not classified as ground, including low returns near ground level. Layers starting with **gt2** use only returns at 2 meters and above. **Use the gt2 layers to describe trees.** Low returns pull the all-return median down from 12.5 meters to 5.1 meters across the Basin.")
    h2("Terrain")
    p("Terrain layers describe slope, aspect, heat load, and position on the slope at 10 and 30 meters. Heat load follows McCune and Keon (2002) and estimates how warm a site is from its slope, aspect, and latitude. Slope position follows Murphy, Evans, and Storfer (2010) and compares each cell with its surroundings at several distances. The published code for slope position appears to contain a misplaced parenthesis, so two versions were made: one with each distance weighted equally and one that reproduces the code. SIG needs to confirm which one its model expects.")
    h2("Canopy fuels")
    p("Canopy bulk density and base height were estimated from the vertical pattern of returns with the method of Martin-Ducup and others (2025). The method converts the share of pulses stopped in each 1-meter layer into leaf area, then into fuel mass. Leaf values are based on western conifers in Berner and Law (2016). These are modeled estimates, not measurements, and they are not calibrated to Tahoe forests.")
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
    ])

    h1("Results")
    p("Basin figures in this section cover land inside the TRPA boundary, leaving out Lake Tahoe. Smaller lakes are included and count as having no canopy.")
    h2("Coverage")
    p("Of 204,948 acres of land, 198,388 acres (96.8 percent) have results and 6,561 acres do not. Nearly all of the gap is along the northeast and east edges. Those tiles were not found in either USGS work unit, so other data would be needed there, such as the 2010 LiDAR. Four tiles that USGS published were missing from the TRPA archive and were downloaded for this work: 11SKD4208, 11SKD4109, 11SKD4152, and 11SKC4092. They added 347 acres of land, most of it just south of the lake, and should be copied into the archive.")
    h2("Canopy cover and height")
    p("Median canopy cover is 43 percent. Cover is at least 40 percent on 54 percent of the land and below 10 percent on 13 percent.")
    table([["Canopy cover", "Acres", "Share of land with data"],
           ["Under 10 percent", "26,576", "13.4%"], ["10 to 25 percent", "26,595", "13.4%"], ["25 to 40 percent", "38,039", "19.2%"],
           ["40 to 60 percent", "61,727", "31.1%"], ["60 percent or more", "45,450", "22.9%"]], [3600, 2400, 3360], "Table 2. Canopy cover above 2 meters")
    image("f_maps.png", 6.0, "Two maps of the Lake Tahoe Basin: canopy cover, highest on the west shore, and canopy height, tallest on the west shore and lowest in Desolation Wilderness", "Figure 3. Canopy cover and canopy height at 30 meters. Both are lowest in the high granite country southwest of the lake.")
    p("Height was summarized on the 171,811 acres with at least 10 percent cover. Just over half has a canopy height of 20 to 30 meters. About 1 percent, or 1,598 acres, is taller than 40 meters (131 feet).")
    image("f_height.png", 5.4, "Bar chart of canopy height: under 10 meters 4 percent, 10 to 20 meters 25 percent, 20 to 30 meters 53 percent, 30 to 40 meters 17 percent, over 40 meters 1 percent", "Figure 4. Canopy height where canopy cover is at least 10 percent.")
    h2("Comparison with LANDFIRE")
    p("LANDFIRE is the national fuels dataset SIG uses for canopy fuels. The comparison below uses LANDFIRE 2025. Results against LANDFIRE 2023 are nearly the same. It covers every cell with data, including the 500-meter buffer.")
    table([["Layer", "LiDAR average", "LANDFIRE average", "Average difference", "Typical size of difference"],
           ["Canopy cover (%)", "49.4", "41.5", "+7.8", "14.3"], ["Canopy height (m)", "24.3", "21.5", "+2.8", "6.3"],
           ["Canopy bulk density (kg/m³)", "0.053", "0.076", "-0.023", "0.031"]], [2760, 1500, 1700, 1700, 1700],
          "Table 3. LiDAR and LANDFIRE 2025 where both map forest (689,905 cells)")
    p("LiDAR classes 83 percent of cells as forest, using LANDFIRE's rule of 10 percent cover, while LANDFIRE classes 66 percent. Single cells differ more than the averages do: the typical cover difference is 14 percentage points in either direction. LANDFIRE is suited to landscape-scale work, and LiDAR is the better guide to a particular stand in 2022. The LANDFIRE version is also newer than the survey, so some differences may be real change.")
    image("f_landfire.png", 5.6, "Two histograms of LiDAR minus LANDFIRE. Cover differences center near plus 8 points and height differences near plus 3 meters, both with wide spread", "Figure 5. LiDAR minus LANDFIRE 2025, by cell. Values past each end are grouped into the last bar.")
    h2("Canopy base height")
    p("Canopy base height is the lowest height with enough fuel to carry fire into the crowns. It depends on a cutoff for how much fuel is enough. With LANDFIRE's cutoff, 82 percent of forest cells fall at the 2-meter minimum the method allows. Raising the cutoff moves cells from the bottom of the canopy to the top without settling on a believable middle.")
    table([["Cutoff (kg/m³)", "Cells at the 2-meter minimum", "Median base height", "Cells that never reach the cutoff"],
           ["0.012 (LANDFIRE)", "82%", "2.0 m", "1%"], ["0.020", "66%", "2.0 m", "6%"], ["0.030", "47%", "3.0 m", "19%"], ["0.050", "22%", "16.3 m", "57%"]],
          [2100, 2520, 2100, 2640], "Table 4. Canopy base height at four cutoffs")
    p("**Recommendation: do not publish or share this layer.** SIG already uses LANDFIRE for base height, so its work is not affected.")
    h2("Tree detection, preliminary")
    p("Before mapping treetops and crowns across the Basin, TRPA compared two sets of rules on six tiles averaging 220 acres: the existing TRPA settings and the OFO defaults, which build on Popescu and Wynne (2004).")
    table([["Measure", "TRPA, 1 m", "TRPA, 0.5 m", "OFO, 1 m", "OFO, 0.5 m"],
           ["Treetops per acre, 5 m and taller", "26", "28", "54", "56"], ["Treetops per acre, 20 m and taller", "14", "15", "25", "24"],
           ["Median crown diameter (m)", "7.0", "6.2", "5.5", "5.1"], ["Tall tops within 2 m of another", "0%", "0%", "10%", "2%"]],
          [3160, 1450, 1450, 1650, 1650], "Table 5. Tree detection on six test tiles")
    p("The rules matter much more than the cell size. The OFO rules find about twice as many trees, and at 0.5 meters they rarely place two tops on one crown. TRPA chose the OFO rules at 0.5 meters for this reason, but the counts do not show which is right. That takes field-measured trees. Every method will miss small trees under the canopy, so treetop counts should not be reported as trees per acre. Basin-wide results will be added to this report when processing is finished.")

    h1("Accuracy and limits")
    bullets([
        "**No field validation yet.** No layer has been compared with field-measured trees or plots. The accuracy in Table 1 is what USGS tested for its own ground surface. It does not describe the forest layers.",
        "**The data show 2022.** Later fire, treatment, growth, and tree death are not included. Delayed mortality from the Caldor Fire may not be fully captured.",
        "**Cover depends on how it is counted.** Thirty-meter cover is a share of laser pulses, not of ground area, and it runs higher than the average of the 1-meter cells. Choose one version before comparing cover with a cutoff, such as the 40 and 50 percent lines between open and closed canopy in the TRPA forest health standards.",
        "**Roofs are counted as canopy in developed areas.** None of the three developed tiles checked has a building class. In one South Lake Tahoe tile, 19 percent of the canopy returns land on mapped buildings. Leaving those returns out lowers average 30-meter cover from about 47 to 37 percent. Buildings cover about 1 percent of the land with data, so Basin-wide averages change little.",
        "**Extreme values can be false.** Clouds and birds can only be found where flight lines overlap, so a few may remain. A maximum height above about 60 meters is more likely to be a wire, a bird, or a cliff edge than a tree. Use the 95th percentile for canopy height.",
        "**Water and edges are incomplete.** Terrain layers cover slightly less area than canopy layers because they need nearby ground points.",
        "**Shape statistics are sensitive.** Skewness and kurtosis can be very large in open cells with few tall returns.",
    ])

    h1("Products and recommended use")
    table([["Folder", "Contents", "Grid", "Recommended use"],
           ["basin_1m", "Ground surface, top surface, canopy height, slope, hillshade, canopy cover, and understory share", "1 m, UTM 10N", "Share; load to SDE as listed in Appendix C"],
           ["metrics_30m", "Cover, height, understory share, and density", "30 m, UTM 10N", "Share; use for stands and larger areas"],
           ["height_stats_30m", "Height statistics and terrain", "30 m, UTM 10N", "Share; use the gt2 layers for trees"],
           ["terrain_10m", "Elevation, slope, aspect, heat load, slope position, and distance to water", "10 m, UTM 10N", "Share"],
           ["sig_package", "Height statistics and terrain on the LANDFIRE grid", "30 m, Albers", "Deliver to SIG"],
           ["fuels_30m", "Cover, height, bulk density, fuel load, and base height", "30 m, UTM 10N", "Internal; do not share base height"],
           ["fuels_landfire_grid", "Fuels in LANDFIRE units and difference maps", "30 m, Albers", "Internal; do not share base height"],
           ["vegetation", "Treetops, tree crowns, and canopy gaps in one file geodatabase", "Features, UTM 10N", "Staff only until compared with field trees"],
           ["LAZ_HAG", "Point clouds with height above ground", "Points", "Internal; source for tree mapping"],
           ["source_laz_extra", "The four tiles downloaded from USGS", "Points", "Copy into the LiDAR archive"]],
          [1960, 3500, 1500, 2400], "Table 6. Product folders")
    p("Files are GeoTIFF rasters with heights in meters and a NoData value of -9999, or 0 for hillshade. ArcGIS metadata with each raster gives its units, method, and limits. SIG's grid matches the LANDFIRE grid cell for cell, but SIG's rasters extend 50 kilometers past the Basin and these do not.")

    h1("Next steps")
    h2("Finish this project")
    bullets([
        "Finish the Basin-wide treetop, crown, and canopy gap layers and add their results to this report.",
        "Remove roofs from the canopy layers. About one third of the land tiles have mapped buildings and would need to be rerun.",
        "Compare cover, height, and treetops with field plots measured between about 2020 and 2024.",
        "Confirm with SIG which slope position version to use, whether height statistics should include low returns, and which heat load measure its model expects.",
        "Decide how to fill the northeast and east gap.",
        "Deliver the final files through Box, load the layers to SDE, and publish the map services. Appendix C has the plan.",
    ], 3)
    h2("Update the impervious surface layer")
    p("**Buildings can be updated from these points.** TRPA's 2019 impervious layer maps 44,739 buildings. In a test on one South Lake Tahoe tile, the points showed roof on at least a fifth of the footprint for 664 of the 716 mapped buildings over 30 square meters, and on at least half for 506. Trees hide some roofs, and some buildings may be gone. The test also found 32 likely roofs that are not in the 2019 layer. They may be new, or the layer may have missed them.")
    image("f_roofs.png", 4.5, "Map of a South Lake Tahoe neighborhood showing roofs found in the LiDAR points, 2019 building outlines, and likely roofs missing from the 2019 layer", "Figure 6. Roof test in South Lake Tahoe. Most roofs match the 2019 outlines, and a few are not in the layer.")
    p("**Pavement needs aerial imagery too.** In the same tile, the strength of the laser return sorted pavement from other open ground correctly about 72 percent of the time. That is not good enough on its own. Aerial imagery with a near-infrared band, taken close to 2022, should improve it.")
    p("The practical approach is to start with the 2019 layer, flag likely changes, and have staff review them. The result would support planning and tracking. It would not replace a coverage verification on a parcel.")
    h2("Build a 3D model")
    p("These data can support a 3D scene of the Basin, but not a photo-realistic mesh, which is built from overlapping aerial photos. A scene would have three parts:")
    bullets([
        "**Ground.** A mesh of the 1-meter ground surface with aerial imagery draped over it.",
        "**Buildings.** Models with roof shapes, made from the points and building footprints.",
        "**Trees.** Symbols sized by the height and crown width of each mapped tree.",
    ])
    p("TRPA should start with one town center. The scene could show how a proposed building compares with its neighbors and the trees around it.")
    h2("Other products for planning")
    p("Table 7 lists other products this survey could support. Buildings, change since 2010, and the parcel summary should come first, because they would serve the most programs. All of them show conditions in 2022.")
    table([["Product", "What it would help with", "What it needs"],
           ["Building footprints and heights", "Town center height and massing, and changes since 2019", "Staff review. Heights are for screening, because TRPA measures from natural ground, which LiDAR cannot see under a building"],
           ["Canopy and ground change, 2010 to 2022", "Effects of fire and thinning, forest health standards, and large grading", "The public 2010 LiDAR points, matched to this survey"],
           ["Parcel summary", "Canopy cover, tree count, slope class, and building height for each parcel", "Roofs removed from the canopy layers"],
           ["Trees near buildings and roads", "Defensible space and evacuation routes", "Roofs removed, and trees checked in the field"],
           ["Stream channels, drainage paths, and low wet ground", "Stream environment zones, stormwater, and culverts", "Culvert locations and field checks"],
           ["Steep slope hazard screening", "Landslide, debris flow, rockfall, and avalanche exposure for roads and buildings", "Specialist review before any rating is used"],
           ["Views from the lake and roads", "Scenic review of shoreline and ridgeline projects", "Viewpoints from the scenic program"],
           ["Road and trail grades", "Trail planning, accessibility, and erosion from old roads", "Field checks under dense canopy"],
           ["Sun and shade", "Rooftop solar and icy road segments", "Building models"]],
          [2560, 3500, 3300], "Table 7. Products to consider next")

    h1("References")
    for t in ["Berner, L. T., and Law, B. E. (2016). Plant traits, productivity, biomass and soil properties from forest sites in the Pacific Northwest, 1999-2014. Scientific Data, 3, 160002. https://doi.org/10.1038/sdata.2016.2",
              "Martin-Ducup, O., Dupuy, J.-L., Soma, M., and others (2025). Unlocking the potential of Airborne LiDAR for direct assessment of fuel bulk density and load distributions for wildfire hazard mapping. Agricultural and Forest Meteorology, 362, 110341. https://doi.org/10.1016/j.agrformet.2024.110341",
              "McCune, B., and Keon, D. (2002). Equations for potential annual direct incident radiation and heat load. Journal of Vegetation Science, 13, 603-606.",
              "Murphy, M. A., Evans, J. S., and Storfer, A. (2010). Quantifying Bufo boreas connectivity in Yellowstone National Park with landscape genetics. Ecology, 91(1), 252-261.",
              "Open Forest Observatory. Individual tree detection tutorial. https://docs.openforestobservatory.org/tutorials/itd/1_detection/",
              "OpenTopography. Lake Tahoe Basin Lidar, collected August 2010. https://portal.opentopography.org/datasetMetadata?otCollectionID=OT.032011.26910.1",
              "Popescu, S. C., and Wynne, R. H. (2004). Seeing the trees in the forest: Using lidar and multispectral data fusion with local filtering and variable window size for estimating tree height. Photogrammetric Engineering and Remote Sensing, 70(5), 589-604.",
              "Tahoe Regional Planning Agency. Impervious surface, 2019. https://maps.trpa.org/server/rest/services/Impervious_Surface_2019/MapServer",
              "U.S. Geological Survey (2024). CA_SierraNevada_B22 project report. https://rockyweb.usgs.gov/vdelivery/Datasets/Staged/Elevation/metadata/CA_SierraNevada_B22/USGS_CA_SierraNevada_B22_Project_Report.pdf",
              "U.S. Geological Survey. 3D Elevation Program, CA_SierraNevada_B22 lidar point cloud. https://rockyweb.usgs.gov/vdelivery/Datasets/Staged/Elevation/LPC/Projects/CA_SierraNevada_B22/"]:
        p(t, "Reference")

    p("Appendix A. Data dictionary", "Heading1", "<w:pageBreakBefore/>")
    p("Raster file names start with lidar2022. The 30-meter statistics and terrain layers have the same names in height_stats_30m and sig_package. The last five rows are fields of the tree and gap layers.")
    table([["Layer", "Meaning", "Units"],
           ["chm_1m", "Canopy height", "Meters"], ["dtm_1m", "Ground surface elevation", "Meters, NAVD88"], ["dsm_1m", "Top surface elevation, including buildings", "Meters, NAVD88"],
           ["slope_pct_1m, slope_1m", "Slope of the ground; 100 percent is 45 degrees", "Percent; degrees"], ["hillshade_1m", "Shaded relief of the ground", "0 to 255"],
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
           ["gap_id, acres", "Number of the canopy gap, largest first, and its area", "None; acres"]],
          [3100, 4460, 1800])
    p("Appendix B. Main settings", "Heading1")
    table([["Setting", "Value"], ["Working projection", "EPSG 26910; SIG package in EPSG 5070"], ["Buffer around the TRPA boundary", "500 meters"], ["Highest height kept", "80 meters"],
           ["Cloud and bird check", "2-meter cells; from 20 meters up, or lower beneath a cloud; needs 100 points from other flight lines"],
           ["Point classes removed from canopy", "Noise (7 and 18), buildings (6), water (9), and bridges (17)"], ["Minimum returns for a 30-meter cell", "400 for height statistics; 30 above 2 meters for gt2 layers"],
           ["Leaf mass per area", "0.225 kilograms per square meter"], ["Wood density", "400 kilograms per cubic meter, assumed"], ["Clumping and leaf projection", "0.77 and 0.5, defaults from the published method"],
           ["Code", "github.com/trpa-agency/general-purpose, folder lidar-2022"]], [3700, 5660])

    p("Appendix C. SDE and map service plan", "Heading1", "<w:pageBreakBefore/>")
    p("This appendix is the plan for TRPA's databases and map server. Nothing in the 2022 columns has been loaded or published yet, except the bare earth raster, which was already in SDE.")
    h2("SDE layers")
    p("Rasters go to the sde_imagery database and feature classes go to sde. All are owned by SDE and use NAD83 UTM zone 10 North. Every 2010 layer stays.")
    table([["Layer", "2010, keep", "2022, new"],
           ["Bare earth", "DEM_BareEarth_LiDAR_2010", "DEM_BareEarth_LiDAR_2022_1M (already loaded)"],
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
          [1560, 2900, 4900], "Table 8. Expected SDE layers by year")
    p("The seven new rasters should add about 15 gigabytes to sde_imagery, which now holds about 300. **Slope is loaded in percent** because the 2010 slope and TRPA's slope classes are in percent. The 2010 slope has 2-meter cells. On two test areas, the median slope of the two years was within 1 point.")
    h2("Cached map services")
    p("The 2022 layers people will want on a map each get their own cached map service on maps.trpa.org. Canopy cover above 5 meters stays in SDE only. A cached service is drawn ahead of time as one picture, so two years in one service would cover each other and could not be turned on and off separately.")
    p("The slope service uses the same classes as the 2010 service: 0 to 5, 5 to 15, 15 to 30, 30 to 50, and over 50 percent. One-meter detail is fully drawn by zoom level 17. Levels 18 and 19 add no detail, but they keep a layer visible when someone zooms in to a parcel.")
    table([["Layer", "2010 service, keep", "2022 service, new", "Drawn as"],
           ["Elevation", "Tahoe_Elevation", "Tahoe_Elevation_2022_Cached", "Elevation classes"],
           ["Slope", "Slope_Class_Cached", "Tahoe_Slope_Percent_2022_Cached", "Five slope classes"],
           ["Hillshade", "Tahoe_Hillshade_Cached", "Tahoe_Hillshade_2022_Cached", "Gray shading"],
           ["Canopy hillshade", "Tahoe_Canopy_Hillshade_Cached", "Tahoe_Canopy_Hillshade_2022_Cached", "Gray shading"],
           ["Canopy height", "None", "Tahoe_Canopy_Height_2022_Cached", "Height classes"],
           ["Canopy cover", "None", "Tahoe_Canopy_Cover_2022_Cached", "Table 2 classes"],
           ["Understory share", "None", "Tahoe_Understory_Share_2022_Cached", "Percent classes"],
           ["Trees", "Large_Trees_Reference", "Tahoe_Trees_2022_Cached", "Crowns and tops"],
           ["Canopy gaps", "None", "Tahoe_Canopy_Gaps_2022_Cached", "Filled outlines"]],
          [1480, 2850, 3350, 1680], "Table 9. Expected map services by year")
    table([["Setting", "Value"],
           ["Source", "The SDE layers in Table 8, not the files on the project drive"],
           ["Tile scheme", "Web Mercator, the same as TRPA's other cached services"],
           ["Zoom levels", "8 to 19 (1:2,311,162 to 1:1,128), like Tahoe_Elevation; trees and gaps from 15 (1:18,056)"],
           ["Tile format", "PNG for color classes; Mixed for shaded layers"],
           ["Operations", "Map, Query, and Data, so a click returns the cell value or tree height. Map only for the two hillshades"],
           ["Cache size", "Up to about 330,000 tiles and 10 gigabytes for each Basin-wide service, estimated from the 2010 canopy hillshade tiles"],
           ["Sharing", "Public, except trees and gaps, which stay with staff until they are compared with field measurements"]],
          [1560, 7800], "Table 10. Recommended settings for the 2022 services")
    h2("Labels by year")
    p("Every raster and service should say its year where people see it. Keep the 2010 raster names and service addresses as they are, because existing maps and apps point to them. Change the layer names and portal titles instead.")
    bullets([
        "**Needs a year:** the layer named Slope in Slope_Class_Cached, the layer named Trees > 36\" in Large_Trees_Reference, the layer named Terrestrial Hillshade in Tahoe_Hillshade_Cached, and the raster Slope_Reclassified. The classes in Slope_Reclassified match the 2010 slope in every one of 180,000 cells compared. Confirm that Terrestrial Hillshade draws the 2010 raster first.",
        "**Already labeled 2010:** the bare earth layer in Tahoe_Elevation, the canopy hillshade service, and the other 2010 rasters in Table 8.",
        "**Pattern for all titles:** the layer, then the year and source, such as Slope in Percent, 2022 LiDAR and Slope Classes, 2010 LiDAR.",
    ])


def style(i, name, rpr="", ppr="", based="Normal", nxt=None, typ="paragraph"):
    return (f'<w:style w:type="{typ}" w:styleId="{i}"><w:name w:val="{name}"/>' + (f'<w:basedOn w:val="{based}"/>' if based else "") + (f'<w:next w:val="{nxt}"/>' if nxt else "")
            + f"<w:qFormat/><w:pPr>{ppr}</w:pPr><w:rPr>{rpr}</w:rPr></w:style>")


def build(elev):
    global ELEV_BULLET
    ELEV_BULLET = elev; content()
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
           + '<w:style w:type="table" w:styleId="TRPA"><w:name w:val="TRPA Table"/><w:basedOn w:val="TableNormal"/><w:tblPr><w:tblStyleRowBandSize w:val="1"/><w:tblBorders><w:top w:val="single" w:sz="4" w:color="B4CBE8"/><w:bottom w:val="single" w:sz="4" w:color="B4CBE8"/><w:insideH w:val="single" w:sz="4" w:color="D9E4F2"/></w:tblBorders></w:tblPr>'
           '<w:tblStylePr w:type="firstRow"><w:rPr><w:b/><w:color w:val="FFFFFF"/></w:rPr><w:tcPr><w:shd w:val="clear" w:color="auto" w:fill="003B71"/></w:tcPr></w:tblStylePr></w:style></w:styles>')
    lvl = lambda fmt, txt: f'<w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="{fmt}"/><w:lvlText w:val="{txt}"/><w:lvlJc w:val="left"/><w:pPr><w:ind w:left="450" w:hanging="300"/></w:pPr></w:lvl>'
    num = f'{X}<w:numbering {NS}>' + "".join(f'<w:abstractNum w:abstractNumId="{i}"><w:multiLevelType w:val="singleLevel"/>{lvl(*a)}</w:abstractNum>' for i, a in ((1, ("bullet", "\u2022")), (2, ("decimal", "%1.")), (3, ("decimal", "%1.")))) + "".join(f'<w:num w:numId="{i}"><w:abstractNumId w:val="{i}"/></w:num>' for i in (1, 2, 3)) + "</w:numbering>"
    foot = f'{X}<w:ftr {NS}><w:p><w:pPr><w:tabs><w:tab w:val="right" w:pos="{W}"/></w:tabs><w:spacing w:after="0"/></w:pPr>{runs("2022 LiDAR methods and results, draft", chr(60) + "w:color w:val=" + chr(34) + "666666" + chr(34) + "/><w:sz w:val=" + chr(34) + "18" + chr(34) + "/>")}<w:r><w:tab/></w:r><w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r><w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>1</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r></w:p></w:ftr>'
    R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"; PR = '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    rel = f'{X}{PR}' + "".join(f'<Relationship Id="{i}" Type="{R}{t}" Target="{g}"/>' for i, t, g in [("rSty", "styles", "styles.xml"), ("rNum", "numbering", "numbering.xml"), ("rFoot", "footer", "footer1.xml")] + [(f"rImg{n}", "image", f"media/image{n}.png") for n in range(1, len(media) + 1)]) + "</Relationships>"
    CT = "application/vnd.openxmlformats-officedocument.wordprocessingml."
    ct = f'{X}<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Default Extension="png" ContentType="image/png"/><Override PartName="/word/document.xml" ContentType="{CT}document.main+xml"/><Override PartName="/word/styles.xml" ContentType="{CT}styles+xml"/><Override PartName="/word/numbering.xml" ContentType="{CT}numbering+xml"/><Override PartName="/word/footer1.xml" ContentType="{CT}footer+xml"/><Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/></Types>'
    core = f'{X}<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>2022 LiDAR Forest Structure and Terrain: Methods and Results</dc:title><dc:creator>Tahoe Regional Planning Agency</dc:creator></cp:coreProperties>'
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", f'{X}{PR}<Relationship Id="r1" Type="{R}officeDocument" Target="word/document.xml"/><Relationship Id="r2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/></Relationships>')
        for n, t in (("document", doc), ("styles", sty), ("numbering", num), ("footer1", foot)):
            z.writestr(f"word/{n}.xml", t)
        z.writestr("word/_rels/document.xml.rels", rel); z.writestr("docProps/core.xml", core)
        for n, f in enumerate(media, 1):
            z.write(f, f"word/media/image{n}.png")


if __name__ == "__main__":
    e = HERE / "elevation_check.txt"
    build(e.read_text(encoding="utf-8").strip())
    print(OUT)