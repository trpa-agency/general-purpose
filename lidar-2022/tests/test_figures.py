"""The two canopy figures are drawn from the published layers and the results file, so a new run redraws them."""
import sys
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "docs" / "report")]
import draw_figures as figures
from test_results import published          # a made-up products folder: 40 cells of Basin land, 35 of them with cover


def test_the_maps_show_basin_land_only(published, tmp_path):
    pub, land, lake = published; shown = figures.maps(pub, land, lake, 26910, tmp_path / "m.png")
    assert np.isfinite(shown["cover_30m"]).sum() == 35 and np.isfinite(shown["p95_30m"]).sum() == 40 and np.isnan(shown["cover_30m"][:2]).all() and np.isnan(shown["cover_30m"][:, 5:]).all()
    assert Image.open(tmp_path / "m.png").size[0] > 1000


def test_the_height_chart_shows_the_shares_in_the_results_file(tmp_path):
    b = {"height": [{"pct": v} for v in (3.6, 25.4, 52.6, 17.2, 1.2)]}
    assert figures.height_chart(b, tmp_path / "h.png") == ["4%", "25%", "53%", "17%", "1%"] and Image.open(tmp_path / "h.png").size[0] > 1000
