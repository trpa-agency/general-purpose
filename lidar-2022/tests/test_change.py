"""Tests for ground change between surveys: real cut and fill is found and sorted, and survey offsets, noise, and culvert cuts are not."""
import sys
from pathlib import Path

import numpy as np
from scipy import ndimage as nd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src import change  # noqa: E402

RES = 2.0
RULE = {"min_change_m": 0.5, "noise_times": 4, "min_patch_m2": 100, "link_m": 10, "min_site_m2": 400, "min_site_m3": 200, "paved_within_m": 15, "stream_within_m": 40,
        "stands_out": 6, "cliff_rough_m": 0.9, "snow": {"above_m": 2600, "max_rough_m": 0.3, "above_m_2010": 2500, "max_rough_m_2010": 0.5, "one_way": 0.9},
        "brush": {"low_m": 1, "high_m": 6, "share": 0.7, "stands_out": 12}, "earthwork": {"slope_deg": 15, "brush_share": 0.25}}


def _hill(slope_deg, n=300, seed=0):
    """Ground that falls to the south at one slope, with bumps a few meters high."""
    rng = np.random.default_rng(seed); r, c = np.mgrid[0:n, 0:n].astype(float); bumps = nd.gaussian_filter(rng.normal(0, 1, (n, n)), 12); return 2200 - np.tan(np.radians(slope_deg)) * r * RES + 3 * bumps / bumps.std()


def _run(old, new, paved=None, stream=None, skip=None):
    no = np.zeros(old.shape, bool); f = change.changed(old, new, RES, RULE, no if skip is None else skip)
    return change.sites(change.cells(f, old, new, RES, RULE, no if paved is None else paved, no if stream is None else stream), RES, RULE)


def test_survey_offset_is_measured_and_removed():
    old = _hill(12); moved = nd.shift(old, (0.3 / RES, 0.7 / RES), order=3, mode="nearest") - 0.05                    # the new survey sits 0.7 m east, 0.3 m south, and 5 cm low
    dx, dy, dz = change.fit_shift(old, moved, RES); assert abs(dx - 0.7) < 0.03 and abs(dy + 0.3) < 0.03 and abs(dz + 0.05) < 0.01
    a = change.align(moved, (dx, dy, dz), RES)[5:-5, 5:-5]; assert np.abs(a - old[5:-5, 5:-5]).max() < 0.05


def test_quiet_ground_has_no_sites_even_where_the_survey_is_rough():
    rng = np.random.default_rng(1); old = _hill(30); sd = np.where(np.arange(300)[None, :] < 150, 0.06, 0.6)             # half the hill is ten times noisier
    lab, rows = _run(old, old + rng.normal(0, 1, old.shape) * sd); assert not rows and not lab.any()


def test_grading_beside_a_road_reports_its_cut_and_fill():
    old = _hill(5); new = old.copy(); new[100:120, 100:130] -= 2; new[120:140, 100:130] += 1.5; paved = np.zeros(old.shape, bool); paved[141:145] = True
    lab, rows = _run(old, new + np.random.default_rng(2).normal(0, 0.05, old.shape), paved); assert len(rows) == 1; s = rows[0]
    assert s["kind"] == "Likely grading or construction" and abs(s["cut_m3"] - 20 * 30 * 4 * 2) < 250 and abs(s["fill_m3"] - 20 * 30 * 4 * 1.5) < 250 and abs(s["acres"] - 4800 / 4046.86) < 0.06


def test_a_very_large_earthwork_is_found_whole():
    """A site 400 m across is wider than the ground its limit is measured on. In the first Basin scan the largest one was outlined only at its corners."""
    old = _hill(5); new = old.copy(); lift = np.linspace(-6, 6, 200); new[50:250, 50:250] += np.where(np.abs(lift) < 1, np.sign(lift), lift)[None, :]
    lab, rows = _run(old, new + np.random.default_rng(4).normal(0, 0.05, old.shape)); assert len(rows) == 1 and 0.9 < rows[0]["acres"] * change.ACRE_M2 / (200 * 200 * RES ** 2) < 1.05, rows


def test_a_slide_loses_ground_above_and_gains_it_below():
    old = _hill(32); new = old.copy(); new[80:110, 140:165] -= 3; new[112:142, 138:168] += 2.4
    _, rows = _run(old, new); assert [s["kind"] for s in rows] == ["Possible slide or rockfall"] and rows[0]["loss_above_gain_m"] > 20


def test_a_long_narrow_scour_down_a_slope_is_a_possible_debris_flow():
    old = _hill(20); new = old.copy(); new[60:200, 150:156] -= 1.5; new[200:216, 142:164] += 2
    _, rows = _run(old, new); assert [s["kind"] for s in rows] == ["Possible debris flow or gully"] and rows[0]["drop_m"] > 80


def _snowbank(up, deposit=False):
    """Rocky ground, with a smooth bank 2 m deep on it in 2010 that is gone in 2022."""
    rock = np.random.default_rng(3).normal(0, 0.25, (300, 300)); new = _hill(32) + up + rock; old = new.copy(); r, c = np.mgrid[0:300, 0:300]; bank = np.clip(1 - ((r - 120) / 14.0) ** 2 - ((c - 150) / 40.0) ** 2, 0, 1)
    smooth = nd.gaussian_filter(new, 4); old = np.where(bank > 0, smooth + 1 + 1.5 * bank, new)
    if deposit:
        new = new.copy(); new[136:160, 120:180] += 2
    return old, new


def test_a_smooth_bank_gone_from_high_ground_is_likely_old_snow():
    _, rows = _run(*_snowbank(700)); assert [s["kind"] for s in rows] == ["Likely snow in one survey"]
    _, rows = _run(*_snowbank(0)); assert [s["kind"] for s in rows] == ["Possible slide or rockfall"], "the same loss on low ground is not snow"
    _, rows = _run(*_snowbank(700, deposit=True)); assert [s["kind"] for s in rows] == ["Possible slide or rockfall"], "snow leaves no deposit"


def test_cliffs_and_ground_the_surveys_disagree_on_are_uncertain():
    rng = np.random.default_rng(4); old = _hill(50) + rng.normal(0, 1.6, (300, 300)); new = old.copy(); new[100:130, 100:140] -= 3
    _, rows = _run(old, new); assert [s["kind"] for s in rows] == ["Uncertain, cliff, brush, or rough ground"]
    old = _hill(28); noise = nd.gaussian_filter(rng.normal(0, 1, old.shape), 1.5); new = old + 0.3 * noise / noise.std(); new[100:130, 100:140] -= 1.5
    _, rows = _run(old, new); assert [s["kind"] for s in rows] == ["Uncertain, cliff, brush, or rough ground"], "the change is under six times what is usual there"


def test_vegetation_tells_slides_from_brush_and_earthwork_from_the_rest():
    """In the Basin scan the middle "slide" was 94 percent covered by brush 1 to 6 m tall: alder that one survey took for ground. Bare, gentle ground away from roads and streams that moved was nearly all earthwork."""
    hill = dict(stands_out=8, rough_m=0.2, bank_rough_m=0.4, stream_share=0, paved_share=0, slope_deg=28, elev_m=2100, cut_m3=900, fill_m3=700, length_to_width=2, drop_m=12); kind = lambda **k: change._kind({**hill, **k}, RULE)
    assert kind(brush_share=0.9) == change.KINDS[6] and kind(brush_share=0.1) == kind() == change.KINDS[3] and kind(brush_share=0.9, stands_out=20) == change.KINDS[3]
    assert kind(slope_deg=6, brush_share=0.05) == change.KINDS[0] and kind(slope_deg=6, brush_share=0.5) == kind(slope_deg=6) == change.KINDS[4] and kind(slope_deg=6, brush_share=0.05, stream_share=1) == change.KINDS[1]
    assert kind(slope_deg=6, brush_share=0.9, stream_share=1) == change.KINDS[6] and kind(slope_deg=6, brush_share=0.9, paved_share=1) == change.KINDS[0]


def test_2010_snow_reached_lower_than_2022_snow():
    """2010 followed a late spring and 2022 a dry winter. The rock deposit near Luther Pass, at 2,526 m, is real and must not be called snow."""
    bank = dict(stands_out=12, rough_m=0.2, bank_rough_m=0.37, stream_share=0, paved_share=0, slope_deg=28, elev_m=2530, cut_m3=2000, fill_m3=0, length_to_width=2, drop_m=12, brush_share=0.05); kind = lambda **k: change._kind({**bank, **k}, RULE)
    assert kind() == change.KINDS[5] and kind(elev_m=2300) == change.KINDS[3] and kind(fill_m3=1500) == change.KINDS[3]
    assert kind(cut_m3=0, fill_m3=2200) == change.KINDS[3] and kind(cut_m3=0, fill_m3=2200, elev_m=3000, bank_rough_m=0.1) == change.KINDS[5]


def test_a_very_lumpy_bank_is_uncertain():
    """Lumps gone or new in one survey are trees or boulders taken for ground, not a slide."""
    lumps = dict(stands_out=12, rough_m=0.5, bank_rough_m=1.4, stream_share=0, paved_share=0, slope_deg=35, elev_m=2100, cut_m3=0, fill_m3=1800, length_to_width=2, drop_m=12, brush_share=0.4)
    assert change._kind(lumps, RULE) == change.KINDS[6] and change._kind({**lumps, "bank_rough_m": 0.6}, RULE) == change.KINDS[3]


def test_brush_is_measured_under_the_place_and_not_around_it(tmp_path):
    h = np.zeros((200, 200)); h[50:100] = 3; h[100:150] = 20; h[0:50] = 3; f = _tif(tmp_path / "chm.tif", h, 1.0); c = np.arange(41, 80, 2.0); at = lambda r0, r1: [v.ravel() for v in np.meshgrid(760000 + c, 4310000 - np.arange(r0 + 1, r1, 2.0))]
    for (r0, r1), want in (((60, 90), 1.0), ((80, 120), 0.5), ((160, 190), 0.0)):
        x, y = at(r0, r1); got = change.site_brush({"id": 3, "chm": f, "x": x, "y": y, "res": 2.0, "low": 1, "high": 6}); assert got["status"] == "ok" and abs(got["share"] - want) < 0.02, got


def test_a_moved_channel_on_flat_ground_is_stream_change():
    old = _hill(1); new = old.copy(); new[50:250, 100:107] += 1.2; new[50:250, 130:137] -= 1.2; stream = np.zeros(old.shape, bool); stream[:, 115] = True
    _, rows = _run(old, new, stream=stream); assert {s["kind"] for s in rows} == {"Stream channel change or restoration"}


def test_a_site_split_between_blocks_is_one_site():
    old = _hill(5); new = old.copy(); new[100:140, 130:170] -= 2; no = np.zeros(old.shape, bool); f = change.changed(old, new, RES, RULE, no); a = change.cells(f, old, new, RES, RULE, no, no)
    left, right = a[a[:, 1] < 150], a[a[:, 1] >= 150]; assert len(left) and len(right); _, rows = change.sites(np.vstack([right, left]), RES, RULE); assert len(rows) == 1 and abs(rows[0]["cut_m3"] - 40 * 40 * 4 * 2) < 400


def test_culvert_cuts_in_2010_buildings_and_water_are_left_out():
    old = _hill(3); new = old.copy(); road = slice(100, 106); new[road] += 2; old[road] += 2; old[98:108, 150:153] -= 2.5             # 2010 has the culvert cut in; the road itself did not change
    new[200:220, 200:220] += 4; skip = np.zeros(old.shape, bool); skip[198:222, 198:222] = True
    _, rows = _run(old, new, skip=skip); assert not rows


def _tif(path, a, res, x0=760000.0, y1=4310000.0):
    from src import rio
    rio.write_tif(path, np.where(np.isfinite(a), a, -9999), x0, y1, res, 26910, -9999); return str(path)


def test_blocks_give_one_outline_for_a_pad_on_a_block_edge(tmp_path):
    """Files in, geodatabase out: 1 m ground in 2022, 2 m ground in 2010, two blocks, and a graded pad across their shared edge."""
    from osgeo import ogr
    from src import vegetation as veg
    old = _hill(5, n=400); new = old.copy(); new[150:190, 190:230] -= 2; corner = (760000.0, 4310000.0); jobs = []
    old_tif, new_tif = _tif(tmp_path / "old.tif", old, 2.0), _tif(tmp_path / "new.tif", np.kron(new, np.ones((2, 2))), 1.0)
    for k in range(2):
        jobs.append({"id": f"b{k}", "bounds": (760000.0 + 400 * k, 4309200.0, 760400.0 + 400 * k, 4310000.0), "old": old_tif, "new": new_tif, "res": 2.0, "epsg": 26910, "rule": RULE, "offsets": None,
                     "skip": None, "paved": None, "streams": None, "corner": corner, "out": str(tmp_path / f"d{k}.tif"), "cells": str(tmp_path / f"c{k}.npz")})
    got = [change.block_offsets(j) for j in jobs]; assert [g["status"] for g in got] == ["ok", "ok"]; m = change.offset_map([p for g in got for p in g["squares"]]); assert np.abs(m["base"]).max() < 0.05 and set(m["part"].ravel()) == {0}
    for j in jobs:
        j["offsets"] = m
    done = [change.change_block(j) for j in jobs]; assert [r["status"] for r in done] == ["ok", "ok"], done; assert change.change_block(jobs[0])["status"] == "skipped"
    q = np.vstack([np.load(j["cells"])["q"] for j in jobs]).astype(float); number, rows = change.sites(q, 2.0, RULE); assert len(rows) == 1
    with veg.geodatabase(tmp_path / "g.gdb") as ds:
        assert change.write_sites(ds, "GroundChange", q, number, rows, corner, 2.0, 26910) == 1
    ds = ogr.Open(str(tmp_path / "g.gdb")); f = next(iter(ds.GetLayerByName("GroundChange"))); g = f.GetGeometryRef(); x0, x1, y0, y1 = g.GetEnvelope()
    assert abs(g.GetArea() - 40 * 40 * 4) < 700 and abs(x0 - 760380) <= 4 and abs(x1 - 760460) <= 4 and abs(y1 - 4309700) <= 4 and abs(y0 - 4309620) <= 4
    assert abs(f["cut_yd3"] - 40 * 40 * 4 * 2 * 1.308) < 900 and f["net_yd3"] == -f["cut_yd3"] and f["staff_review"] is None


def _patched(seam, n=1000, slope=28):
    """2010 and 2022 ground on 2 m cells. East of the seam the 2010 raster sits 1 m east and 1 m south of where it should, as parts of the real one do."""
    rng = np.random.default_rng(5); r, c = np.mgrid[0:n, 0:n].astype(float); z = 2200 - np.tan(np.radians(slope)) * r * RES * 0.5 + 6 * (b := nd.gaussian_filter(rng.normal(0, 1, (n, n)), 10)) / b.std()
    old = np.where(c < seam, z, nd.shift(z, (0.5, 0.5), order=3, mode="nearest")); new = nd.shift(z, (-0.2 / RES, 0.3 / RES), order=3, mode="nearest") - 0.1; return old, new + rng.normal(0, 0.03, z.shape)


def test_parts_of_the_2010_raster_a_meter_apart_are_not_change(tmp_path):
    """The 2010 raster was joined from pieces that sit whole meters apart. Taking out one offset for the block leaves false cut and fill on every steep slope on one side."""
    old, new = _patched(560); new[300:330, 545:575] -= 2; corner = (760000.0, 4310000.0)                             # and a real pit, right on the seam
    j = {"id": "b", "bounds": (760000.0, 4308000.0, 762000.0, 4310000.0), "old": _tif(tmp_path / "old.tif", old, 2.0), "new": _tif(tmp_path / "new.tif", new, 2.0), "res": 2.0, "epsg": 26910, "rule": RULE,
         "skip": None, "paved": None, "streams": None, "corner": corner, "out": str(tmp_path / "d.tif"), "cells": str(tmp_path / "c.npz")}
    m = change.offset_map(change.block_offsets(j)["squares"]); assert len(m["parts"]) == 2, m["parts"]
    one = change.align(new, change.fit_shift(old, new, 2.0), 2.0) - old; assert np.abs(one[20:-20, 700:-20]).mean() > 0.15            # what one offset leaves behind
    r = change.change_block({**j, "offsets": m}); assert r["status"] == "ok", r; d = rio_read(j["out"]); assert np.nanmedian(np.abs(d[20:-20, 20:-20])) < 0.05
    _, rows = change.sites(np.load(j["cells"])["q"].astype(float), 2.0, RULE); assert len(rows) == 1 and abs(rows[0]["cut_m3"] - 30 * 30 * 4 * 2) < 500, rows


def rio_read(path):
    from osgeo import gdal
    a = gdal.Open(path).ReadAsArray().astype(float); a[a == -9999] = np.nan; return a


def test_flat_ground_does_not_decide_which_part_it_is_in():
    """A lake bed or meadow gives no hold on a sideways offset, so those squares take the answer of their neighbors."""
    x, y = np.meshgrid(np.arange(8) * 250 + 125.0, 5000 - np.arange(8) * 250 - 125.0); east = x > 1000; rng = np.random.default_rng(3)
    p = np.column_stack([x.ravel(), y.ravel(), np.where(east, 0.75, -0.25).ravel(), np.full(64, 0.3), np.full(64, -0.1), np.full(64, 0.2)]); flat = np.flatnonzero((x.ravel() > 1250) & (y.ravel() > 4400)); p[flat, 2:4] = rng.uniform(-1, 1, (len(flat), 2)); p[flat, 5] = 0.001
    m = change.offset_map(p); assert len(m["parts"]) == 2; dx = m["base"][0] + np.array([m["parts"][k][0] for k in m["part"].ravel()]).reshape(m["part"].shape); assert np.allclose(dx[:, :4], -0.25, atol=0.02) and np.allclose(dx[:, 4:], 0.75, atol=0.02)


def test_a_dead_flat_pond_beside_rough_ground_has_no_roughness_and_is_not_blank():
    """The moving average carries a rounding error out of rough ground, and where the ground has no roughness at all, as on a pond drawn flat, the error can fall below
    zero. Its square root was blank, and one blank cell made the roughness of the whole place blank, so the place could only be called uncertain or grading."""
    rng = np.random.default_rng(3); z = np.full((60, 240), 1902.59); z[:, :120] += rng.normal(0, 3, (60, 120))          # float64, as the blocks are read
    r = change._rough(z); assert np.isfinite(r).all() and r[:, 130:].max() < 1e-3 and r[:, :110].min() > 1
