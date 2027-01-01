# Running the 2022 LiDAR processing on the server

One script, `scripts\lidar_server.py`, run one stage at a time. It reads the LAZ on vcenter2, works on the server's local disk, and saves products to F:. Paths and sizing are in `config.yaml`.

| What | Where |
|---|---|
| Source LAZ, about 2 TB, never written | `\\vcenter2\GIS_DATA\LiDAR\2022\LAZ` (`lidar.las_dir`) |
| Source tiles the archive lacks | `source_laz_extra` under the products folder (`lidar.extra_las_dirs`) |
| One staged tile per worker, deleted after use | `C:\lidar_scratch` (`lidar.local_scratch`) |
| Resume state, 1 m tiles, logs | the clone, under `data\processed`, `outputs`, and `logs` |
| Products | `F:\GIS\PROJECTS\ForestHealth_Intiative\LiDAR_2022` (`server.out_root`) |
| Height-normalized LAZ | `LAZ_HAG` under the products folder (`lidar.normalized_dir`; `null` skips it) |

## 1. Set up (once)

Put the clone on the server's local disk, not a network drive. The branch name contains an apostrophe, so keep the double quotes. In PowerShell:

```powershell
cd C:\GIS
git clone -b "Mason's-edits" https://github.com/trpa-agency/general-purpose.git
cd general-purpose\lidar-2022
$py = "C:\Program Files\ArcGIS\Pro\bin\Python\envs\arcgispro-py3\python.exe"
& $py -m pip install --no-deps --target .pkgs "laspy==2.7.0" "lazrs==0.8.2"
```

The two packages go into `.pkgs` inside the clone, so the ArcGIS Pro environment is not changed and no admin rights are needed. Keep the pins: laspy 2.7 does not accept lazrs 0.9. Set `$py` again in every new PowerShell window.

If the repo is already cloned: `git fetch`, `git switch "Mason's-edits"`, `git pull`.

## 2. Test the install (about a minute)

```powershell
& $py scripts\lidar_server.py all --synthetic
```

Four fake tiles in UTM 11N go through every stage, including real LAZ reading and writing. Nothing touches vcenter2 or F:. It should end with `Published to outputs\_synthetic\publish`.

## 3. Check the machine, then look at the archive

```powershell
& $py scripts\lidar_server.py check
& $py scripts\lidar_server.py preflight
```

`check` lists every problem with packages, paths, write access, and free space. `preflight` reads headers and a 25-tile sample, then writes `outputs\preflight_summary.txt` and `outputs\selected_tiles.gpkg`. Before going on, confirm:

- **Tile CRS.** Expected EPSG 6340 (UTM 11N). Points are transformed to EPSG 26910 tile by tile, so nothing needs reprojecting first. If tiles carry no CRS, set `lidar.tile_crs`.
- **Ground share.** Zero on a tile that is all lake is fine. Zero on land means the tiles are not ground classified; stop.
- **Elevation range.** Metres, not feet.
- **`lidar.grid_origin`.** Still a placeholder. It should be Shengli's covariate raster origin. Changing it after the next step means rerunning every tile.

## 4. Five tiles

```powershell
& $py scripts\lidar_server.py tiles --limit 5
```

Open the matching files in `data\processed\dtm_1m_tiles`, `chm_1m_tiles`, and `dsm_1m_tiles` in Pro. Use the seconds per tile in the log to estimate the full run: seconds per tile x tiles / workers. Watch memory; raise `lidar.workers` to 4 only if the server stays under 20 GB.

## 5. Full run

```powershell
& $py scripts\lidar_server.py tiles
& $py scripts\lidar_server.py merge
& $py scripts\lidar_server.py terrain
& $py scripts\lidar_server.py fuels
& $py scripts\lidar_server.py heights
& $py scripts\lidar_server.py basin1m
& $py scripts\lidar_server.py publish
```

`heights` reads the height-normalized LAZ on F:, so it needs `tiles` and `terrain` finished first. Time it with `heights --limit 6` before the full run. Stop `tiles` or `heights` with Ctrl+C at any time and rerun the same command; finished tiles are skipped and failed tiles are retried. Disconnecting an RDP session keeps it running, signing out does not. A scheduled task that runs while signed out does not see mapped drives, so give `server.out_root` and `lidar.normalized_dir` the UNC path behind F: in that case.

### Rerun after a change to the points

Changing `lidar.stray_returns`, or pulling the version that added it, means every tile is redone once. `tiles` sees that on its own, and every later stage redoes what depends on it. Close `Vegetation_LiDAR_2022.gdb` in Pro first. Test two tiles, one small and one large enough for the chunked path, then run the rest in one go:

```powershell
& $py scripts\lidar_server.py tiles --tiles USGS_LPC_CA_SierraNevada_B22_10SGJ5610,USGS_LPC_CA_SierraNevada_B22_10SBJ3903
foreach ($stage in "tiles","merge","terrain","fuels","heights","basin1m","structure1m","trees","gaps","vegetation","publish") { & $py scripts\lidar_server.py $stage; if ($LASTEXITCODE) { "STOPPED at $stage"; break } }
```

The log gives the stray returns in each tile. Expect about 14,700 in 10SGJ5610, which has a cloud over forest, and about 5,200 in 10SBJ3903. Allow 12 to 14 hours for the loop. If it stops, run the same line again and finished tiles are skipped. Then write the metadata (step 6).

### Take the roofs out, and trim the tile edges

Buildings have no class in these points, so roofs counted as canopy in runs before Dec. 30, 2026. `tiles` now finds them and redoes only the tiles that hold a building on TRPA's 2019 map, about 370 of the 1,152. The points are not read again for the rest.

`tiles` also trims the bare earth tiles to where there are points. Before, a tile's ground was filled up to 10 m past its last point. Where the survey was cut on a slant, that fill covered the next tile's real ground with a flat band about 10 m wide. The longest one crosses about 5 km of land near Crystal Bay and Incline Village and ends in a false step, usually about 2 m and at most 6 m. Others follow the outer edge of the survey. They are in the 1 m bare earth, slope, and hillshade and in the terrain layers for SIG. `terrain` and everything after it has to run again.

Wait for any run in progress to finish, close `Vegetation_LiDAR_2022.gdb` in Pro, then test a South Lake Tahoe tile and a Tahoe City tile:

```powershell
git pull
& $py scripts\lidar_server.py tiles --tiles USGS_LPC_CA_SierraNevada_B22_10SGJ5910,USGS_LPC_CA_SierraNevada_B22_10SGJ4639
```

Expect about 1.7 million roof returns in 10SGJ5910 and about 580,000 in 10SGJ4639. Then run the rest:

```powershell
foreach ($stage in "tiles","merge","terrain","fuels","heights","basin1m","structure1m","trees","gaps","vegetation","publish") { & $py scripts\lidar_server.py $stage; if ($LASTEXITCODE) { "STOPPED at $stage"; break } }
```

The queue line should say about 780 tiles already done. If it says 0, stop and check. Near the end, `tiles` should say the bare earth was trimmed. Then write the metadata (step 6).

## 5b. Trees, crowns, and canopy gaps

Needs `tiles` and `basin1m` finished. Try a few tiles first, then run it all:

```powershell
& $py scripts\lidar_server.py trees --limit 6
foreach ($stage in "trees","gaps","vegetation","publish") { & $py scripts\lidar_server.py $stage; if ($LASTEXITCODE) { "STOPPED at $stage"; break } }
```

- `trees` reads every height-normalized tile on F: into a 0.5 m canopy model on the local disk, then finds treetops and crowns in 1 km blocks. This is the long stage, and the log gives a time estimate from the third tile on. Stop it with Ctrl+C at any time; finished tiles and blocks are kept.
- `gaps` finds openings in the 1 m canopy height and logs how many there are by size. Rerun it after changing `vegetation.gaps` in `config.yaml`.
- `vegetation` checks that no tree is in twice, writes `vegetation_summary.csv`, and saves one file geodatabase. It is built in memory, so allow about 5 GB.
- `publish` copies the geodatabase to `vegetation` on F:. Close it in ArcGIS Pro first. If a raster on F: is open somewhere, `publish` copies everything else, tries that one again after a minute, and names it if it is still open.

A tree belongs to the block its top falls in, and every block sees 25 m of canopy past its edge, so the result is the same as one Basin-wide run. Boundary, building, and water polygons are fetched once into `data\processed\vegetation`; delete a file there to fetch it again.

## 5c. Forest structure at 1 m

Needs `tiles`, `merge`, and `basin1m` finished. Try six tiles, then run it all:

```powershell
& $py scripts\lidar_server.py structure1m --limit 6
foreach ($stage in "structure1m","publish") { & $py scripts\lidar_server.py $stage; if ($LASTEXITCODE) { "STOPPED at $stage"; break } }
```

Writes `lidar2022_cover_1m`, `lidar2022_cover5m_1m`, and `lidar2022_midcanopy_1m` to `basin_1m`, in whole percents, on the same cells as the canopy height. It reads every height-normalized tile on F:, like `heights`, so run it when `trees` is done, not beside it. Stop it with Ctrl+C at any time; finished tiles are kept. The last log line compares the 30 m cover with the average of its 1 m cells. Expect the 30 m layer to be a few points higher, because crowns catch more pulses than open ground.

Height at 1 m is the canopy height raster. The fuel layers and height statistics stay at 30 m, because one square meter does not hold enough returns for them.

## 5d. Ground change, 2010 to 2022

Needs `basin1m` finished after the tile edges are trimmed. It uses the bare earth, and the canopy height to tell brush from slides. It is not part of `all`, and it should not hold up the SIG delivery.

```powershell
& $py scripts\lidar_server.py change --limit 12
& $py scripts\lidar_server.py change
```

- The first run copies `SDE.DEM_BAREEARTH_LIDAR_2010` (2 m, 2.4 GB) from `Raster.sde` to `data\processed\ground\dem2010.tif`. It only reads SDE. If the copy does not move, make a GeoTIFF of that raster some other way and give its path as `ground_change.dem_2010` in `config.yaml`.
- The survey offset is measured in 250 m squares and taken out. Expect about 0.2 m west and 0.4 m north in the log. The 2010 raster was joined from rectangles that sit exactly 1 m apart, so the log also lists four positions, such as (0, 0) and (1, -1), and how much of the Basin is in each. Next to a seam, each cell takes the position that fits best. `offsets.npy` is kept for `hydro`.
- A cell counts as changed at 0.5 m or more and at least 4 times the usual difference around it. Inside a very large earthwork, the usual difference for that slope is used instead, or the site would hide itself. Settings are under `ground_change.rule`.
- Expect about 800 places. A run on the workstation gave 187 likely grading, 71 stream, 14 slide or debris flow, 27 other, 87 likely snow, and 420 uncertain. The largest should be 38.8745, -119.9871, about 20 acres.
- `kind` is a first guess from slope, shape, vegetation, paving, and streams. Nobody has checked it. `staff_review` is empty for that purpose. Two kinds are there so false ones can be set aside: `Likely snow in one survey` and `Uncertain, cliff, brush, or rough ground`. Most of the uncertain ones are alder thickets that one survey took for ground. `times_usual` says how far a place stands out from what is around it.
- The 2010 raster has culverts cut through roads and the 2022 one does not. Those narrow cuts are taken out of the places, but they still show in the raster as thin lines of false fill.

## 5e. Hydro-enforced ground, flow direction, accumulation, and flow lines

Needs `basin1m` finished and a Spatial Analyst license on the server. The stage checks for the license first and stops with a plain message if there is none. Try the two smallest watersheds, then run it all:

```powershell
& $py scripts\lidar_server.py hydro --limit 2
foreach ($stage in "hydro","publish") { & $py scripts\lidar_server.py $stage; if ($LASTEXITCODE) { "STOPPED at $stage"; break } }
```

- Runs one TRPA watershed at a time, 64 in all, so stop it with Ctrl+C at any time and rerun the same command. Finished watersheds are kept in `data\processed\ground\hydro`.
- Road fills are opened where the 2010 raster has a culvert cut in on pavement, then along the easiest path out of what still ponds. That path follows any channel the 2010 raster shows open. A short blockage on a mapped stream is opened too, unless there is more than 1,000 square meters of fill along that stream nearby, which means the creek was moved. Settings are under `hydro.rule`.
- `stream_acres` sets where a flow line starts, 5 acres by default. After changing it, delete the `_out` files in that folder and rerun.
- Where 2022 has no ground, 2010 fills it. That is mostly the northeast edge, where Incline, Third, and Wood Creeks start. The log gives the acres.
- Flow stops at Lake Tahoe. Other lakes are flat, and lines run through them as straight paths. The layer marks those lines: `in_lake` is Yes where more than half of a line is inside a mapped lake or pond (`hydro.lake_share`), and `lake_ft` is the feet inside one for every line.
- To rebuild only the flow line layer from the watersheds already done, for example after changing `hydro.lake_share`, run `flowlines` and then `publish`. It takes about a minute and does not need Spatial Analyst:

```powershell
& $py scripts\lidar_server.py flowlines
```

## 6. Metadata

After `publish` finishes:

```powershell
& $py scripts\write_metadata.py --dry-run
& $py scripts\write_metadata.py
```

The dry run lists every layer, 106 rasters and 3 feature classes, or 110 and 5 once `change` and `hydro` are published, and writes review copies to `outputs\metadata`. The second command writes ArcGIS metadata to every layer on F:. The text is in `metadata.yaml`; edit it there and rerun. A raster with no entry stops the script. ArcGIS keeps a GeoTIFF's metadata in a `.tif.xml` file beside it, so copy those to Box too.

## 6b. Numbers for the reports

After every `publish`, including the one after `change` and `hydro`:

```powershell
& $py scripts\summarize_results.py
```

It reads the products on F: and writes `run_records\results.json` beside them. It changes no product. On the workstation, copy that file over `docs\report\results.json`, then run `draw_figures.py`, `build_technical_report.py`, and `build_report.py` in `docs\report`. The first redraws the cover and height maps and the height chart from the products on F:. Both reports take their Basin figures from `results.json`, including the drainage counts once `hydro` has run for the Basin. The descriptions of single sites and test areas in the main report are written by hand, so check those against the layers.

## 7. Load the 1 m rasters to sde_imagery

```powershell
& $py scripts\load_sde.py
```

This is a dry run: it checks the files, the database, the login, and the free space, and writes nothing. It uses `Raster.sde`, which signs in as you and maps to the database user DBO. The rasters already there belong to SDE, so the real load needs a connection file that signs in to `sde_imagery` as `sde`. Make one in ArcGIS Pro and keep it out of the repo, because it holds the password. Then:

```powershell
& $py scripts\load_sde.py --connection C:\path\to\your_sde_imagery.sde
& $py scripts\load_sde.py --connection C:\path\to\your_sde_imagery.sde --load
```

It loads the rasters listed under `sde_load` in `config.yaml`: canopy height, top surface, slope in percent, hillshade, canopy cover above 2 m and 5 m, and understory share. The bare earth is left out because `SDE.DEM_BareEarth_LiDAR_2022_1M` already matches it, and slope in degrees because `SDE.SLOPE_LIDAR_2010` is in percent. The 2010 rasters stay as they are. The hydro and ground change rasters are on the list too, and are skipped until they have been made. Each raster is copied with pyramids and statistics, compared with its source cell by cell in 24 random blocks, and given its metadata. The script never overwrites or deletes: a name that is taken by a different raster is reported and left alone. Rerun the same command after a failure.

## 8. Load the feature classes to sde

```powershell
& $py scripts\load_sde_features.py
& $py scripts\load_sde_features.py --load --connection C:\path\to\your_sde.sde
```

The first line is a dry run with `Vector.sde`. The second loads treetops, crowns, and gaps, plus flow lines and ground change places once they have been made, with the same rules as the rasters: it checks counts, column totals, and 500 random shapes against the source, adds an index on the id and the metadata, and never overwrites or deletes. Crowns are the heavy layer. To leave them on F:, name the other two with `--only`.

## 9. Cached map services

Publish these from ArcGIS Pro once the SDE layers are loaded. The report lists each expected service, its source, and its settings (Appendix C, Tables 11 to 13). In short: one cached service for each layer and year, read from SDE, in the same Web Mercator tile scheme and zoom levels (8 to 19) as `Tahoe_Elevation`. Keep the 2010 services and their addresses, and put the year in every layer name and portal title.

## 10. Send to Box

```powershell
& $py scripts\box_upload.py sig
& $py scripts\box_upload.py sig --folder "https://trpa.app.box.com/folder/..." --upload --limit 1
& $py scripts\box_upload.py sig --folder "https://trpa.app.box.com/folder/..." --upload
```

The first line only checks: every file is from the last run, every raster has its metadata, and canopy base height is not in it. The second sends one raster and its metadata as a trial, and the third sends the rest. Open the folder in Box and copy its address into `--folder`. The deliveries are `sig`, `trpa`, `dri`, `hydro`, and `report`, listed under `box` in `config.yaml`.

- **Token.** A script cannot use the browser's sign-in. In the same browser, open https://app.box.com/developers/console. The first time, choose New App, then User, then Create, and on the Configuration tab turn on writing files under Application Scopes and save. Each time, press Generate Developer Token on that tab. The token works for an hour with your own Box access. Paste it with a right-click when the script asks, not Ctrl+V, which the PowerShell window does not treat as a paste at a hidden prompt; it does not show, and it is never saved or logged. A paste that is empty or garbled is asked for again. Box means these tokens for occasional use, so do not schedule this script.
- **If Box does not allow the app,** add `--open` to the first line and drag the files from File Explorer into Box.
- Files with the same content are skipped, so rerun the same command after a failure. A different file of the same name is left alone and named at the end. `--new-version` adds the new one as a version.

## Adding source tiles later

List USGS tiles in `lidar.extra_tiles` and run `& $py scripts\fetch_extra_tiles.py`, or put the LAZ in a folder listed in `lidar.extra_las_dirs`. Then run `check`, `preflight`, and every stage in step 5. `tiles` and `heights` process only the new tiles; the other stages rebuild the Basin-wide layers.

## Products

- `basin_1m`: one Basin-wide 1 m GeoTIFF each for bare earth (`dtm`), surface (`dsm`), and canopy height (`chm`), identical to the tiles, plus `slope` in degrees, `slope_pct` in percent, and `hillshade` (sun from the northwest at 45 degrees) from the bare earth, and canopy cover above 2 m (`cover`) and 5 m (`cover5m`) and understory share (`midcanopy`) in percent. All have overviews. These are the ones to share and load. Rerunning `basin1m` keeps rasters that are already current.
- `dtm_1m_tiles`, `dsm_1m_tiles`, `chm_1m_tiles`: 1 m tiles, each with a VRT to add to Pro. The DTM is NoData more than 10 m from a ground point, which leaves open water empty.
- `metrics_30m`: cover above 2 m and 5 m, p95 height, mid-canopy fraction, return and ground density, solid fraction.
- `terrain_10m`: elevation, slope in degrees (`slope_deg`) and percent (`slope_pct`), aspect, northness, eastness, heat load index, topographic position at 150 m and 500 m, and distance to water.
- `fuels_30m`: canopy bulk density, canopy base height, canopy fuel load, cover, and height, in physical units on the 30 m grid.
- `fuels_landfire_grid`: the package for the PROTECT fire modelers. Cover, height, base height, and bulk density in LANDFIRE integer units (percent, m x 10, m x 10, kg/m3 x 100), with elevation, slope, and aspect, all on LANDFIRE's own 30 m grid (EPSG 5070). Also `landfire_comparison.csv` and one difference raster per layer against LF2023 and LF2025.
- `height_stats_30m`: height statistics from non-ground returns on our 30 m grid, plus 30 m terrain. `all_` layers use every non-ground return, including unclassified returns at ground level; `gt2_` layers use returns at 2 m and above. Each has mean, median, sd, cv, max, skew, kurt, p10, p25, p75, and p90. Also cover above 2 m, understory share (returns at 2 to 8 m over returns above 0.5 m), elevation, slope, aspect, heat load index, and hierarchical slope position.
- `sig_package`: the same layers for SIG, computed from the points on their grid, not resampled. The grid is `heights.sig_grid`: LANDFIRE's 30 m grid by default, or the path to a SIG raster to copy its cells and extent.
- `vegetation`: `Vegetation_LiDAR_2022.gdb` with `TreeTops_LiDAR_2022`, `TreeCrowns_LiDAR_2022` (same `tree_id`), and `CanopyGaps_LiDAR_2022`, plus `vegetation_summary.csv`. Preliminary until compared with field trees. A treetop is a canopy peak, not a stem.
- `ground_change`: `lidar_ground_change_2010_2022_2m.tif` (meters, positive is higher in 2022), `GroundChange_LiDAR_2010_2022.gdb` with one outline for each place that changed, and `ground_change_summary.csv`. For screening until staff check the places.
- `hydro`: `lidar2022_dtm_hydro_1m.tif` (for drainage work only), `lidar2022_flowdir_1m.tif` (ArcGIS D8 codes), `lidar2022_flowacc_1m.tif` (cells, each 1 square meter), `Hydro_LiDAR_2022.gdb` with `FlowLines_LiDAR_2022`, and `flow_lines_summary.csv`.
- `run_records`: preflight summary, tile index, tile logs, and the config used.

Rasters are EPSG 26910 except `fuels_landfire_grid` and `sig_package`, with heights in the delivery's vertical datum (expected NAVD88 GEOID18, metres; confirm for the metadata).

## Reading the fuel layers

- Bulk density and base height are modeled from the return profile, not measured, and are not calibrated to Tahoe plots. The method is Martin-Ducup et al. (LidarForFuel); equations and sources are in `src/fuels.py`, settings in the `fuels` block of `config.yaml`. In the published test, agreement with field data was moderate in simple stands and low in complex ones.
- Base height is searched from 2 m up so shrubs are not read as canopy. It can never be below 2 m, while LANDFIRE's median over the Basin is about 1.1 m, so expect LiDAR to read higher. `cbh_min_height_m` changes this. `fuels_30m\cbh_threshold_trial.csv` compares base height at several density thresholds; if most cells sit at 2 m, the layer reflects the setting and should not be shared.
- The Basin was flown June 2 to Aug. 24, 2022, from the time stamps in the points. USGS lists Nov. 3, 2021 to Aug. 25, 2022 for the three whole work units. LANDFIRE has no LF2022 image service, so later disturbance shows up as a difference. LANDFIRE cover and height are class midpoints.
- Roofs: found by `src/roofs.py`, because USGS left buildings unclassified. Some remain, mostly under trees. Check `lidar2022_solid_frac_30m.tif` (near 1 = roof or rock) in developed areas.
- Changing a `fuels` setting only needs `fuels` and `publish` again, not the tiles. Tiles processed before this stage existed are redone the next time `tiles` runs.

## Tree test

```powershell
& $py scripts\lidar_server.py treetest
```

Runs four treetop and crown methods on six tiles that span the Basin's cover and height, and writes `outputs\tree_test`: one GeoPackage per tile with a `tops_` and `crowns_` layer per method, the 0.5 m canopy model, and `tree_test_summary.csv`. Needs `merge` and `basin1m`, and no extra packages. `--tiles A,B` picks the tiles, for example ones with field plots. Methods are in `tree_test` in `config.yaml`.

`pct_cells_empty` should be near zero over land; a high value at 0.5 m means too few returns for that cell size. The summary shows how the methods differ, not which is right; that takes field-measured trees. It is not published and not part of `all`. The Basin-wide layers use the method named in `vegetation.method`.

## Reading the SIG layers

- The heat load index is McCune and Keon (2002) equation 1. Confirm with SIG that this is what they mean by environmental cooling capacity.
- Hierarchical slope position comes in two versions. `hsp_standardized` weights every scale equally. `hsp_as_coded` reproduces the arithmetic in the published R function (`spatialEco::hsp`), which differs because of where a parenthesis sits. Ask SIG which they use.
- Aspect and heat load on the 30 m grids are relative to true north. LANDFIRE's grid is tilted about 15 degrees at Tahoe. The `terrain_10m` aspect is relative to UTM grid north, within 2 degrees of true.
- Kurtosis is not excess kurtosis: a normal distribution is 3. Percentiles are accurate to 0.25 m. Cells with under 400 returns, or under 30 returns above 2 m for the `gt2_` layers, are NoData.

## When something fails

- `cannot read \\vcenter2\...`: test `Test-Path \\vcenter2\GIS_DATA\LiDAR\2022\LAZ` as the same user.
- `MemoryError` on tiles: lower `lidar.in_memory_max_points` to 25000000 or `lidar.workers` to 2, and rerun.
- `The 30 m grid changed`: the AOI or grid origin was edited after tiles were processed. The message says what to do.
- `Not enough room for the normalized LAZ`: set `lidar.normalized_dir: null` or point it at another drive.
- To redo one tile, delete its `.npz` in `data\processed\point_metrics_tiles`, and its `_hag.laz` if that should be rebuilt too.
