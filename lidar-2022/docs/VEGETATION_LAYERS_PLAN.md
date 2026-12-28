# Vegetation feature classes from the 2022 LiDAR

Plan, Dec. 28, 2026. **Built the same day** with the 0.5 m OFO rules; run steps are in `SERVER_RUN.md`, section 5b. Methods follow Derek Young's group, the Open Forest Observatory (OFO), where their methods apply to LiDAR.

## Recommendation

Build two feature classes now: **treetops** and **tree crowns**, with OFO's published rules on a 0.5 m canopy height model. Add **canopy gaps** from the same run. Label all three preliminary until they are compared with field-measured trees.

## Layers

| Layer | Geometry | How | Whose method |
|---|---|---|---|
| `TreeTops_LiDAR_2022` | Points, roughly 10 million | A cell is a treetop when nothing taller lies within a search circle that widens with height: radius = 0.0325 x height + 0.25 m, 5 m minimum height, 0.5 m smoothing | OFO defaults |
| `TreeCrowns_LiDAR_2022` | Polygons, one per treetop | Each top grows downhill until it meets a neighbor or drops under 5 m (watershed) | OFO |
| `CanopyGaps_LiDAR_2022` | Polygons | Areas with canopy under 2 m, at least 12 m wide everywhere and at least 0.1 acre, leaving out water, roads, and buildings | Ours. OFO does not publish a gap method; all three cutoffs are starting points to review. The width rule was added in the build because spaces between trees connect. Checked Dec. 28 on four real 2 km windows (15, 30, 45, and 60 percent cover): the largest opening held 100, 98, 45, and 46 percent of the gap area without the rule, and 53, 45, 39, and 10 percent at 12 m, with a median gap near 0.2 acre |

Fields on treetops and crowns: `tree_id`, `height_m`, `crown_m2`, `crown_diam_m`, `elev_m`, and `on_building` (the top falls on a building TRPA mapped in 2019, so it is often a roof).

Large trees are a filter on treetops (`height_m >= 30` or `>= 40`), not another dataset to maintain. Tall trees per acre can be a 30 m raster from the same points.

The point count comes from the six-tile test, 56 tops per acre on 198,000 acres. Those tiles were picked to span the range of cover, so treat it as a size estimate.

## What LiDAR alone cannot give us

- **Species, and live or dead.** OFO classifies each tree from the original overlapping drone photos and camera positions. We have neither. A live or dead flag from 4-band aerial imagery is possible but is a separate pilot.
- **Trunk diameter and biomass.** The OFO tutorials do not cover them. They need an equation built from local field trees.
- **Trees under the canopy.** A top-down surface only sees peaks. Do not report treetops per acre as trees per acre.

OFO built and tested these rules on drone photo canopy models. Their pages do not mention airborne LiDAR, so the field check matters more here.

## Steps

1. **Pick the rules.** Open the six `*_trees.gpkg` files in `outputs\tree_test` over the 0.5 m canopy model and check crowns in dense, open, and tall stands. `ofo_05m` is the front-runner: twice the trees of our old rules, and only 2 percent of tall tops within 2 m of another.
2. **Add a `trees` stage** to `scripts\lidar_server.py`. First pass: a 0.5 m canopy model per tile from `LAZ_HAG`. Second pass: detect on each tile plus a 25 m margin from its neighbors, and keep only trees whose top is inside the tile, so edge crowns are whole and no tree is counted twice.
3. **Run it.** About 1,150 tiles have land results. The test took about 45 seconds per tile for all four methods, so one method on 3 workers should take 5 hours or less.
4. **Check it.** No duplicate tops along tile edges, one crown per top, heights that match `chm_1m`, and counts by cover class.
5. **Write a file geodatabase**, add metadata with the `metadata.yaml` approach, and load to the `sde` database. Crowns are the heavy layer; if they draw slowly, load treetops and keep crowns on F:.
6. **Compare with field trees** using OFO's scoring rules, below, and drop the preliminary label if they hold up.

## Field check

OFO's published scoring: use field trees over 10 m tall and at least 5 m inside the plot edge, line the plot up with the canopy model first, match the closest pairs first, and allow more distance for taller trees. Report the share of field trees found, the share of detections that are real, and height error.

This needs plots with tree locations or good plot centers, tree heights, and dates near 2020 to 2024. We have not identified a set yet. OFO also publishes field and drone data, so check their catalog for plots in or near the Basin.

## Sources

- Tree detection: https://docs.openforestobservatory.org/tutorials/itd/1_detection/
- Species and live or dead: https://docs.openforestobservatory.org/tutorials/itd/2_classification/
- Scoring: https://docs.openforestobservatory.org/tutorials/itd-eval/2_evaluation/
- The paper OFO cites for matching: https://doi.org/10.1111/2041-210X.13860
- Our implementation: `src/trees.py`, written independently from the published rules
