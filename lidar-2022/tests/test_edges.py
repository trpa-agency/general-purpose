"""The bare earth of a tile stops where the survey stops, so its filled edge never covers the next tile's real ground."""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src import lidar, rio  # noqa: E402

N = 200


def _slanted():
    """Points stop on a slant, as they do along 120 degrees west. The bare earth runs 10 m past them, flat."""
    r, c = np.mgrid[0:N, 0:N]; edge = 100 + 0.03 * r; ground = 1900 + 0.5 * c.astype(float); dsm = np.where(c < edge, ground + 5, np.nan)
    return np.where(c < edge, ground, np.where(c < edge + 10, 1900 + 0.5 * edge, np.nan)), dsm, c, edge


def test_ground_past_the_last_points_is_dropped():
    dtm, dsm, c, edge = _slanted(); keep = lidar.has_points(dsm); left = np.isfinite(dtm) & keep
    assert left[c < edge - 1].all() and not left[c > edge + 3].any()


def test_small_gaps_between_points_keep_their_ground():
    dtm, dsm, c, edge = _slanted(); dsm[60:67, 30:37] = np.nan; dsm[100:140, 40:80] = np.nan; keep = lidar.has_points(dsm)
    assert keep[60:67, 30:37].all(), "a 7 m gap is filled ground"
    assert not keep[115:125, 55:65].any(), "the middle of a 40 m gap is not"


def test_a_tile_on_the_edge_of_the_data_keeps_its_own_edge():
    assert lidar.has_points(np.full((50, 60), 3.0)).all()


def test_finished_tiles_are_trimmed_once(tmp_path):
    dtm, dsm, c, edge = _slanted(); a, b = tmp_path / "t_dtm1m.tif", tmp_path / "t_dsm1m.tif"
    for p, z in ((a, dtm), (b, dsm)): rio.write_tif(p, np.where(np.isfinite(z), z, -9999), 750000, 4310000, 1, 26910, -9999)
    n = lidar.trim_ground((str(a), str(b))); z = rio.read_tif(a)[0]; t = a.stat().st_mtime_ns
    assert 1000 < n < 2000 and (z[c > edge + 3] == -9999).all() and np.allclose(z[c < edge - 1], dtm[c < edge - 1])
    assert lidar.trim_ground((str(a), str(b))) == 0 and a.stat().st_mtime_ns == t, "a trimmed tile is not written again, so nothing after it reruns"
