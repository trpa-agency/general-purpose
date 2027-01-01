"""Tests for metadata.yaml and the XML built from it. No arcpy and no network needed."""
import sys
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "scripts"))
import write_metadata as wm  # noqa: E402
from src import change, hydro  # noqa: E402
from src.io import load_config  # noqa: E402

M = load_config("metadata.yaml")
HEIGHTS = [f"{s}_{t}" for s in M["height_sets"] for t in M["height_stats"]]
TERRAIN = ["elev_m", "slope_deg", "aspect_deg", "hli", "hsp_standardized", "hsp_as_coded", "cover_gt2m_pct", "understory_frac_2_8m"]
PRODUCTS = {
    "basin_1m": ["chm_1m", "dsm_1m", "dtm_1m", "slope_1m", "slope_pct_1m", "hillshade_1m", "cover_1m", "cover5m_1m", "midcanopy_1m"],
    "metrics_30m": ["cover_30m", "cover5m_30m", "p95_30m", "midcanopy_30m", "return_density_30m", "ground_density_30m", "solid_frac_30m"],
    "height_stats_30m": HEIGHTS + TERRAIN, "sig_package": HEIGHTS + TERRAIN,
    "terrain_10m": ["elev_10m_mean", "slope_deg_10m", "slope_pct_10m", "aspect_deg_10m", "northness_10m", "eastness_10m", "hli_10m", "tpi_150m_10m", "tpi_500m_10m", "dist_water_m_10m"],
    "fuels_30m": ["cc_30m", "ch_30m", "cbd_30m", "cfl_30m", "cbh_30m"],
    "fuels_landfire_grid": ["cc_landfire_units", "ch_landfire_units", "cbd_landfire_units", "cbh_landfire_units", "elev_m", "slope_deg", "aspect_deg"]
                           + [f"diff_lidar_minus_LF{y}_{k}" for y in (2023, 2025) for k in M["landfire_diff"]],
    "hydro": ["dtm_hydro_1m", "flowdir_1m", "flowacc_1m"], "ground_change": ["lidar_ground_change_2010_2022_2m"],
}
ALL = [(f, n if n.startswith(("diff_", "lidar_")) else f"lidar2022_{n}") for f, names in PRODUCTS.items() for n in names]


@pytest.mark.parametrize("folder,stem", ALL)
def test_every_product_has_complete_metadata(folder, stem):
    root = ET.fromstring(wm.build_xml(M, folder, stem, datetime(2026, 12, 24)).encode("utf-8")); get = root.findtext
    assert ("2010 to 2022 LiDAR" if folder == "ground_change" else ", 2022 LiDAR") in get("dataIdInfo/idCitation/resTitle") and "Units:" in get("dataIdInfo/idPurp")
    for path in ("dataIdInfo/idAbs", "dataIdInfo/idCredit", "dataIdInfo/resConst/Consts/useLimit", "dataIdInfo/idPoC/rpCntInfo/cntAddress/eMailAdd", "dqInfo/dataLineage/statement"):
        assert get(path), path
    text = "".join(root.itertext()); assert "TODO" not in text and "\u2014" not in text


def test_titles_are_unique():
    titles = [wm.describe(M, f, s)["title"] for f, s in ALL]
    assert len(titles) == 110 and len(set(titles)) == len(titles), [t for t in titles if titles.count(t) > 1]


@pytest.mark.parametrize("folder,stem", [("fuels_30m", "lidar2022_cbh_30m"), ("fuels_landfire_grid", "lidar2022_cbh_landfire_units"), ("fuels_landfire_grid", "diff_lidar_minus_LF2025_cbh")])
def test_base_height_warning_leads(folder, stem):
    root = ET.fromstring(wm.build_xml(M, folder, stem, datetime(2026, 12, 24)).encode("utf-8"))
    for path in ("dataIdInfo/idAbs", "dataIdInfo/idPurp", "dataIdInfo/resConst/Consts/useLimit"):
        assert root.findtext(path).startswith("NOT FOR USE")


def test_unknown_layer_is_refused():
    with pytest.raises(KeyError):
        wm.describe(M, "basin_1m", "lidar2022_mystery_1m")


def test_load_list_matches_the_products_and_leaves_out_bare_earth_and_degrees():
    rows = load_config()["sde_load"]["rasters"]; names = [r["name"].lower() for r in rows]
    assert len(set(names)) == len(names) and {Path(r["source"]).stem.removeprefix("lidar2022_") for r in rows} == {n for f in ("basin_1m", "hydro", "ground_change") for n in PRODUCTS[f]}
    assert all(Path(r["source"]).stem.removeprefix("lidar2022_") in PRODUCTS[r.get("folder", "basin_1m")] for r in rows) and [r["source"] for r in rows if r.get("pyramid") == "NEAREST"] == ["lidar2022_flowdir_1m.tif"]
    assert {r["source"] for r in rows if not r.get("load", True)} == {"lidar2022_dtm_1m.tif", "lidar2022_slope_1m.tif"}
    loaded = [wm.describe(M, "basin_1m", Path(r["source"]).stem) for r in rows if r.get("load", True) and "slope" in r["source"]]
    assert [d["units"] for d in loaded] == ["percent"]              # SDE.SLOPE_LIDAR_2010 is in percent, so the two years compare


# --- feature classes ---

FEATURES = list(load_config()["vegetation"]["names"].values())
HOME = {**{n: "vegetation" for n in FEATURES}, load_config()["hydro"]["name"]: "hydro", load_config()["ground_change"]["name"]: "ground_change"}
COLUMNS = {"TreeTops_LiDAR_2022": ["tree_id", "height_m", "crown_m2", "crown_diam_m", "elev_m", "on_building"], "CanopyGaps_LiDAR_2022": ["gap_id", "acres"]}
COLUMNS["TreeCrowns_LiDAR_2022"] = COLUMNS["TreeTops_LiDAR_2022"]
COLUMNS["FlowLines_LiDAR_2022"] = [f for f, _ in hydro.LINE_FIELDS + hydro.LAKE_FIELDS]; COLUMNS["GroundChange_LiDAR_2010_2022"] = [f for f, _ in change.SITE_FIELDS]


@pytest.mark.parametrize("name", list(HOME))
def test_feature_classes_are_described_down_to_their_fields(name):
    root = ET.fromstring(wm.build_xml(M, HOME[name], name, datetime(2026, 12, 28)).encode("utf-8")); get = root.findtext
    assert get("dataIdInfo/idCitation/resTitle").startswith("Lake Tahoe Basin ") and "None" not in "".join(root.itertext()) and "\u2014" not in "".join(root.itertext())
    for path in ("dataIdInfo/idAbs", "dataIdInfo/idPurp", "dataIdInfo/resConst/Consts/useLimit"):
        assert get(path).startswith("SCREENING ONLY" if HOME[name] == "ground_change" else "PRELIMINARY")
    assert root.find("dataIdInfo/spatRpType/SpatRepTypCd").get("value") == "001"                     # vector, not grid
    attrs = {a.findtext("attrlabl"): a.findtext("attrdef") for a in root.iterfind("eainfo/detailed/attr")}
    assert list(attrs) == COLUMNS[name] and all(attrs.values())


def test_rasters_have_no_field_list():
    root = ET.fromstring(wm.build_xml(M, "basin_1m", "lidar2022_chm_1m", datetime(2026, 12, 28)).encode("utf-8"))
    assert root.find("eainfo") is None and root.find("dataIdInfo/spatRpType/SpatRepTypCd").get("value") == "002"


def test_tree_metadata_states_the_rules_that_were_used():
    m = load_config()["tree_test"]["methods"][load_config()["vegetation"]["method"]]; text = wm.describe(M, "vegetation", "TreeTops_LiDAR_2022")["abstract"]
    for v in (f"{m['res_m']:g} m", f"{m['min_height_m']:g} m", f"{m['radius_abc'][1]:g}", f"{m['radius_abc'][2]:g} m", "Open Forest Observatory"):
        assert v in text, v
    g = load_config()["vegetation"]["gaps"]; text = wm.describe(M, "vegetation", "CanopyGaps_LiDAR_2022")["abstract"]
    for v in (f"{g['canopy_under_m']} m", f"{g['min_width_m']} m", f"{g['min_acres']} acre"):
        assert v in text, v


def test_every_new_feature_class_is_on_the_load_list():
    S = load_config()["sde_load_features"]; assert S["features"] == list(HOME) and S["database"] == "sde" and S["owner"] == "sde"


def test_change_and_flow_metadata_state_the_rules_that_were_used():
    C = load_config(); r = C["ground_change"]["rule"]; text = wm.describe(M, "ground_change", C["ground_change"]["name"])["abstract"]; fields = M["layers"][C["ground_change"]["name"]]["fields"]
    for v in (f"{r['min_change_m']} m", f"{r['noise_times']} times", f"{r['min_patch_m2']} square meters", f"{r['link_m']} m", f"{r['min_site_m2']} square meters", f"{r['min_site_m3']} cubic meters"):
        assert v in text, v
    assert all(k in fields["kind"] for k in change.KINDS) and f"{r['paved_within_m']} m" in fields["paved_pct"] and f"{r['stream_within_m']} m" in fields["stream_pct"]
    assert f"{C['hydro']['stream_acres']} acres" in wm.describe(M, "hydro", C["hydro"]["name"])["abstract"]
