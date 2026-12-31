"""Redraw the two canopy figures the reports share, from the published layers.

    python docs\\report\\draw_figures.py                     reads the products folder (server.out_root) and docs\\report\\results.json
    python docs\\report\\draw_figures.py --published D:\\x    another copy of the products folder

    figures\\f_maps.png      canopy cover and canopy height at 30 meters, on Basin land
    figures\\f_height.png    the canopy height classes in results.json, the same numbers the reports print

Run it after summarize_results.py and before the report builders. The other figures show test areas and single tiles; a new run does not change what they show.
"""
import argparse
import json
import sys
from pathlib import Path

import matplotlib
import numpy as np

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

from src import rio

BLUE, NAVY, FOREST, ICE = "#0072CE", "#003B71", "#4A6118", "#B4CBE8"
GREENS = LinearSegmentedColormap.from_list("greens", ["#F3EFD9", "#B5A64C", "#7E8F33", FOREST, "#22330A"])
BLUES = LinearSegmentedColormap.from_list("blues", ["#EAF1F9", ICE, "#4C9BDD", BLUE, NAVY])
PANELS = (("cover_30m", GREENS, 80, "Canopy cover above 2 m", "Percent"), ("p95_30m", BLUES, 45, "Canopy height, 95th percentile", "Meters"))
HEIGHTS = ["Under 10", "10 to 20", "20 to 30", "30 to 40", "Over 40"]
plt.rcParams.update({"font.family": ["Calibri", "DejaVu Sans"], "font.size": 10, "text.color": NAVY, "axes.labelcolor": NAVY, "xtick.color": NAVY, "ytick.color": NAVY, "axes.edgecolor": "#BBBBBB"})


def rings(g, outer=False) -> list:
    """Each ring of a polygon or multipolygon as rows of x, y. outer leaves out the holes."""
    if g.GetGeometryName() == "LINEARRING":
        return [np.array(g.GetPoints())[:, :2]]
    parts = [g.GetGeometryRef(i) for i in range(g.GetGeometryCount())]
    return [r for part in (parts[:1] if outer and g.GetGeometryName() == "POLYGON" else parts) for r in rings(part, outer)]


def maps(pub, boundary: list, lake: list, epsg: int, dst) -> dict:
    """Cover and height side by side with the boundary, the lake, a scale bar, and north. Returns the cells drawn: blank in the lake and past the boundary, as in results.basin."""
    edge, water = [r for g in boundary for r in rings(g)], [r for g in lake for r in rings(g, outer=True)]; pad = 1200
    xl, yl = [(min(r[:, k].min() for r in edge) - pad, max(r[:, k].max() for r in edge) + pad) for k in (0, 1)]; km = 10 if xl[1] - xl[0] > 30000 else 0.1
    fig, axs = plt.subplots(1, 2, figsize=(7.4, 6)); shown = {}
    for ax, (name, colors, top, title, unit) in zip(axs, PANELS):
        a, (x0, y1, res), *_ = rio.read_tif(Path(pub) / "metrics_30m" / f"lidar2022_{name}.tif"); a = a.astype("float32"); a[a == -9999] = np.nan
        land = rio.rasterize(boundary, a.shape, x0, y1, res, epsg, all_touched=False) & ~rio.rasterize(lake, a.shape, x0, y1, res, epsg, all_touched=False); shown[name] = np.where(land, a, np.nan)
        im = ax.imshow(shown[name], extent=(x0, x0 + a.shape[1] * res, y1 - a.shape[0] * res, y1), cmap=colors, vmin=0, vmax=top, interpolation="nearest")
        for r in water:
            ax.fill(r[:, 0], r[:, 1], color=ICE, zorder=1.5)
        for r in edge:
            ax.plot(r[:, 0], r[:, 1], color=NAVY, lw=1, zorder=3)
        ax.set_xlim(xl); ax.set_ylim(yl); ax.set_aspect("equal"); ax.axis("off"); ax.set_title(title, fontsize=12, fontweight="bold", color=NAVY, y=1.0, pad=8)          # y is set so the north arrow does not push one title higher than the other
        x, y, w, h = xl[0] + pad, yl[0] + pad, km * 1000, yl[1] - yl[0]; ax.plot([x, x + w], [y, y], color=NAVY, lw=2.5, zorder=4); ax.text(x + w / 2, y + 0.01 * h, f"{km:g} km", ha="center", va="bottom", fontsize=9, zorder=4)
        ax.annotate("N", (xl[1] - 2 * pad, yl[1] - 0.02 * h), (xl[1] - 2 * pad, yl[1] - 0.09 * h), ha="center", arrowprops=dict(arrowstyle="-|>", color=NAVY), fontsize=11, fontweight="bold")
        bar = fig.colorbar(im, ax=ax, orientation="horizontal", fraction=0.035, pad=0.02, extend="max"); bar.set_label(unit); bar.outline.set_visible(False)
    fig.tight_layout(); fig.savefig(dst, dpi=200, bbox_inches="tight"); plt.close(fig); return shown


def height_chart(basin: dict, dst) -> list:
    """Share of the area with at least 10 percent cover in each canopy height class. Returns the labels on the bars."""
    shares = [h["pct"] for h in basin["height"]]; labels = [f"{v:.0f}%" for v in shares]; fig, ax = plt.subplots(figsize=(6.3, 2.7))
    ax.bar_label(ax.bar(HEIGHTS, shares, color=FOREST, width=0.65), labels, padding=2, color=NAVY); ax.set_xlabel("95th percentile canopy height (meters)"); ax.set_ylabel("Share of area"); ax.set_yticks([])
    ax.spines[["top", "right", "left"]].set_visible(False); fig.tight_layout(); fig.savefig(dst, dpi=200); plt.close(fig); return labels


def main(argv=None):
    from src.io import load_config
    from summarize_results import shapes
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--published", help="products folder (default: server.out_root in config.yaml)"); args = ap.parse_args(argv)
    cfg = load_config(); out = HERE / "figures"; maps(args.published or cfg["server"]["out_root"], *shapes(cfg), out / "f_maps.png")
    height_chart(json.loads((HERE / "results.json").read_text(encoding="utf-8"))["basin"], out / "f_height.png"); print(f"{out / 'f_maps.png'}\n{out / 'f_height.png'}")


if __name__ == "__main__":
    main()
