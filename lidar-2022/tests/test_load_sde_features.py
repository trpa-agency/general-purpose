"""Name check in scripts/load_sde_features.py. The load itself is rehearsed on a local geodatabase with ArcGIS."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import load_sde_features as lf

NAMES = ["TreeTops_LiDAR_2022", "CanopyGaps_LiDAR_2022"]


@pytest.mark.parametrize("answer, expected", [
    (True, {}),                                                                              # ArcGIS returns True when a query finds nothing
    ("sde.TREETOPS_LIDAR_2022", {"TREETOPS_LIDAR_2022": "sde.TREETOPS_LIDAR_2022"}),         # and a bare value when it finds one
    ([["sde.TreeTops_LiDAR_2022"], ["dbo.CanopyGaps_LiDAR_2022"]], {"TREETOPS_LIDAR_2022": "sde.TreeTops_LiDAR_2022", "CANOPYGAPS_LIDAR_2022": "dbo.CanopyGaps_LiDAR_2022"}),
])
def test_names_taken_asks_the_database_only_about_our_names(answer, expected):
    asked = []
    assert lf.names_taken(NAMES, lambda sql: asked.append(sql) or answer) == expected
    assert len(asked) == 1 and asked[0].lower().startswith("select") and all(n.upper() in asked[0] for n in NAMES)
