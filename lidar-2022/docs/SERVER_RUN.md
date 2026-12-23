# Running the 2022 LiDAR processing on the server

One script, `scripts\lidar_server.py`, run one stage at a time. It reads the LAZ on vcenter2, works on the server's local disk, and saves products to F:. Paths and sizing are in `config.yaml`.

| What | Where |
|---|---|
| Source LAZ, about 2 TB, never written | `\\vcenter2\GIS_DATA\LiDAR\2022\LAZ` (`lidar.las_dir`) |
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
& $py scripts\lidar_server.py publish
```

Stop `tiles` with Ctrl+C at any time and rerun the same command; finished tiles are skipped and failed tiles are retried. Disconnecting an RDP session keeps it running, signing out does not. A scheduled task that runs while signed out does not see mapped drives, so give `server.out_root` and `lidar.normalized_dir` the UNC path behind F: in that case.

## Products

- `dtm_1m_tiles`, `dsm_1m_tiles`, `chm_1m_tiles`: 1 m tiles, each with a VRT to add to Pro. The DTM is NoData more than 10 m from a ground point, which leaves open water empty.
- `metrics_30m`: cover above 2 m and 5 m, p95 height, mid-canopy fraction, return and ground density, solid fraction.
- `terrain_10m`: elevation, slope, aspect, northness, eastness, heat load index, topographic position at 150 m and 500 m, and distance to water.
- `fuels_30m`: canopy bulk density, canopy base height, canopy fuel load, cover, and height, in physical units on the 30 m grid.
- `fuels_landfire_grid`: the package for the PROTECT fire modelers. Cover, height, base height, and bulk density in LANDFIRE integer units (percent, m x 10, m x 10, kg/m3 x 100), with elevation, slope, and aspect, all on LANDFIRE's own 30 m grid (EPSG 5070). Also `landfire_comparison.csv` and one difference raster per layer against LF2023 and LF2025.
- `run_records`: preflight summary, tile index, tile logs, and the config used.

All rasters are EPSG 26910 with heights in the delivery's vertical datum (expected NAVD88 GEOID18, metres; confirm for the metadata).

## Reading the fuel layers

- Bulk density and base height are modeled from the return profile, not measured, and are not calibrated to Tahoe plots. The method is Martin-Ducup et al. (LidarForFuel); equations and sources are in `src/fuels.py`, settings in the `fuels` block of `config.yaml`. In the published test, agreement with field data was moderate in simple stands and low in complex ones.
- Base height is searched from 2 m up so shrubs are not read as canopy. It can never be below 2 m, while LANDFIRE's median over the Basin is about 1.1 m, so expect LiDAR to read higher. `cbh_min_height_m` changes this.
- The LiDAR is summer 2022. LANDFIRE has no LF2022 image service, so later disturbance shows up as a difference. LANDFIRE cover and height are class midpoints.
- Roofs the vendor did not classify as buildings can read as canopy. Check `lidar2022_solid_frac_30m.tif` (near 1 = roof or rock) in developed areas.
- Changing a `fuels` setting only needs `fuels` and `publish` again, not the tiles. Tiles processed before this stage existed are redone the next time `tiles` runs.

Not in this script yet: tree tops and crowns. `00b_taos` and `src/c2t` do that from the CHM tiles, and need rasterio, geopandas, and scikit-image.

## When something fails

- `cannot read \\vcenter2\...`: test `Test-Path \\vcenter2\GIS_DATA\LiDAR\2022\LAZ` as the same user.
- `MemoryError` on tiles: lower `lidar.in_memory_max_points` to 25000000 or `lidar.workers` to 2, and rerun.
- `The 30 m grid changed`: the AOI or grid origin was edited after tiles were processed. The message says what to do.
- `Not enough room for the normalized LAZ`: set `lidar.normalized_dir: null` or point it at another drive.
- To redo one tile, delete its `.npz` in `data\processed\point_metrics_tiles`, and its `_hag.laz` if that should be rebuilt too.
