"""Write ArcGIS metadata to every published 2022 LiDAR raster and feature class, from the text in metadata.yaml.

    python scripts\\write_metadata.py --dry-run          list every layer and write review XML to outputs\\metadata; changes no layer
    python scripts\\write_metadata.py                    write metadata to every layer in the published folders on F:
    python scripts\\write_metadata.py --folder basin_1m  one folder only (repeatable)

The rasters themselves are not changed: ArcGIS keeps a GeoTIFF's metadata in a .tif.xml file beside it, so copy those too.
Feature class metadata is kept inside the geodatabase. load_sde.py and load_sde_features.py use the same text for what they load.
XML element names follow dem-mosaic/scripts/write_metadata.py.
"""
import argparse
import datetime as dt      # not `from datetime import datetime`: importing arcpy overwrites that name in a running script
import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from xml.dom import minidom

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from src.io import load_config, get_logger

TOPICS = {"biota": "002", "elevation": "006", "environment": "007"}      # ISO 19115 topic category codes


def describe(M: dict, folder: str, stem: str) -> dict:
    """Title, text, units, and status for one layer. Raises KeyError when metadata.yaml does not cover it."""
    F = M["folders"][folder]; name = stem.removeprefix("lidar2022_"); head, _, tail = name.partition("_")
    if name in M["layers"]:
        d = dict(M["layers"][name])
    elif head in M["height_sets"] and tail in M["height_stats"]:
        s, t = M["height_sets"][head], M["height_stats"][tail]
        d = {"title": f"{t['name']}, {s['name']}", "units": t["units"], "topic": "biota", "tags": ["vegetation height", "height statistics", "forest"],
             "text": f"{t['text']} {s['text']}"}
    elif name.startswith("diff_lidar_minus_"):
        ver, key = name.removeprefix("diff_lidar_minus_").split("_"); t = M["landfire_diff"][key]
        d = {"title": f"{t['name']} Difference From LANDFIRE {ver[2:]}", "units": t["units"], "topic": "biota", "tags": ["LANDFIRE", "comparison", "fuels"],
             "status": t.get("status"), "how": M["landfire_diff_how"], "text": f"LiDAR value minus LANDFIRE {ver[2:]} value, in cells both sources call forest. Positive means LiDAR is higher. "
             "LANDFIRE is newer than the lidar, so some differences may be real change."}
    else:
        raise KeyError(f"{folder}/{stem} has no entry in metadata.yaml")
    d["short"] = d["title"]; d["title"] = f"Lake Tahoe Basin {d['title']}, {F.get('years', '2022 LiDAR')}" + (f", {F['grid']}" if F.get("grid") and not d.get("fields") else "")
    warn = M["status_text"][d["status"]] + " " if d.get("status") else ""
    if d.get("status"):
        d["title"] = f"{d['title']} ({d['status']})"
    units = f" Units: {d['units']}." if d.get("units") else ""
    d["summary"] = f"{warn}{d['text'].strip()}{units}"
    d["abstract"] = f"{warn}{d['text'].strip()}{units} {d.get('how', F['how']).strip()} Coordinate system: {F['crs']}."
    return d


def build_xml(M: dict, folder: str, stem: str, data_date: dt.datetime, details: str = "") -> str:
    """ArcGIS metadata XML for one raster or feature class."""
    C = M["common"]; F = M["folders"][folder]; d = describe(M, folder, stem); now = dt.datetime.now()
    clean = lambda s: " ".join(str(s).split())

    def sub(parent, tag, text=None, **attrs):
        e = ET.SubElement(parent, tag, attrs)
        if text is not None:
            e.text = clean(text)
        return e

    def contact(parent, tag, role):
        c = sub(parent, tag); sub(c, "rpIndName", C["contact_name"]); sub(c, "rpOrgName", C["organization"])
        sub(sub(sub(c, "rpCntInfo"), "cntAddress", addressType="both"), "eMailAdd", C["contact_email"])
        sub(sub(c, "role"), "RoleCd", value=role)

    root = ET.Element("metadata", {"xml:lang": "en"})
    esri = sub(root, "Esri")
    for tag, v in (("CreaDate", f"{now:%Y%m%d}"), ("CreaTime", f"{now:%H%M%S}00"), ("ArcGISFormat", "1.0"),
                   ("ArcGISstyle", "ISO 19139 Metadata Implementation Specification"), ("ArcGISProfile", "ISO19139"),
                   ("ModDate", f"{now:%Y%m%d}"), ("ModTime", f"{now:%H%M%S}00")):
        sub(esri, tag, v)
    did = sub(root, "dataIdInfo"); cit = sub(did, "idCitation")
    sub(cit, "resTitle", d["title"]); sub(sub(cit, "date"), "pubDate", f"{data_date:%Y-%m-%d}"); contact(cit, "citRespParty", "006")
    sub(did, "idAbs", d["abstract"]); sub(did, "idPurp", d["summary"]); sub(did, "idCredit", C["credits"])
    tags = list(dict.fromkeys([*C["tags"], *d["tags"]]))
    for group in ("searchKeys", "themeKeys"):
        g = sub(did, group)
        for k in tags:
            sub(g, "keyword", k)
    place = sub(did, "placeKeys")
    for k in ("Lake Tahoe", "California", "Nevada"):
        sub(place, "keyword", k)
    warn = M["status_text"][d["status"]] + " " if d.get("status") else ""
    sub(sub(sub(did, "resConst"), "Consts"), "useLimit", warn + C["use_limitations"])
    contact(did, "idPoC", "007")
    sub(sub(did, "dataLang"), "languageCode", value="eng"); sub(sub(did, "tpCat"), "TopicCatCd", value=TOPICS[d["topic"]])
    sub(sub(sub(did, "resMaint"), "maintFreq"), "MaintFreqCd", value="009"); sub(sub(did, "spatRpType"), "SpatRepTypCd", value="001" if d.get("fields") else "002")

    dq = sub(root, "dqInfo"); sub(sub(sub(dq, "dqScope"), "scpLvl"), "ScopeCd", value="005")
    lin = sub(dq, "dataLineage")
    sub(lin, "statement", f"Produced with lidar-2022/scripts/lidar_server.py in the TRPA general-purpose repository. {details}")
    ds = sub(lin, "dataSource"); sub(ds, "srcDesc", C["source"]); sub(sub(ds, "srcCitatn"), "resTitle", "USGS 3DEP CA_SierraNevada_B22 lidar point cloud")
    for i, s in enumerate(("Read the USGS tiles that touch the TRPA boundary and a 500 m buffer, and placed points in NAD83 UTM Zone 10N.",
                           "Built a 1 m bare earth from USGS ground points and subtracted it from every point to get height above ground. Removed noise, points more than 80 m above ground, and high points that one flight line recorded and the overlapping lines did not, such as clouds and birds.",
                           d.get("how", F["how"])), 1):
        st = sub(lin, "prcStep"); sub(st, "stepDesc", f"Step {i}: {s}"); sub(st, "stepDateTm", f"{data_date:%Y-%m-%d}")
    sub(sub(dq, "report", type="DQAbsExtPosAcc", dimension="vertical"), "measDesc", C["accuracy"])
    if d.get("fields"):
        table = sub(sub(root, "eainfo"), "detailed", Name=stem); sub(sub(table, "enttyp"), "enttypl", stem)
        for name, text in d["fields"].items():
            a = sub(table, "attr"); sub(a, "attrlabl", name); sub(a, "attrdef", text); sub(a, "attrdefs", C["organization"])
    contact(root, "mdContact", "007"); sub(root, "mdDateSt", f"{now:%Y%m%d}")
    sub(sub(root, "mdLang"), "languageCode", value="eng"); sub(sub(root, "mdHrLv"), "ScopeCd", value="005")
    return minidom.parseString(ET.tostring(root, encoding="unicode")).toprettyxml(indent="  ")


def apply(target: str, xml_text: str) -> None:
    """Write the XML to a dataset, let ArcGIS add extent, cell size, and field types, then read it back to be sure the text is there."""
    import arcpy
    md = arcpy.metadata.Metadata(str(target))
    if md.isReadOnly:
        raise IOError("metadata is read only (locked, or no permission)")
    md.xml = xml_text; md.save(); md.synchronize("ALWAYS"); md.save()
    want = ET.fromstring(xml_text.encode("utf-8")); got = arcpy.metadata.Metadata(str(target))
    if got.title != want.findtext("dataIdInfo/idCitation/resTitle") or got.summary != want.findtext("dataIdInfo/idPurp") or not got.accessConstraints:
        raise IOError(f"metadata did not save as written (title is now {got.title!r})")
    pairs = lambda r: {a.findtext("attrlabl"): a.findtext("attrdef") for a in r.iterfind("eainfo/detailed/attr") if a.findtext("attrdef")}
    lost = pairs(want).items() - pairs(ET.fromstring(got.xml.encode("utf-8"))).items()
    if lost:
        raise IOError(f"field descriptions did not save: {sorted(k for k, _ in lost)}")


def published_layers(M: dict, pub: Path, folder: str) -> list:
    """[(name in metadata.yaml, what ArcGIS opens, date it was made)] for one published folder."""
    F = M["folders"][folder]
    rasters = [(p.stem, p, dt.datetime.fromtimestamp(p.stat().st_mtime)) for p in sorted((pub / folder).glob("*.tif"))]
    if not F.get("geodatabase") or not (gdb := pub / folder / F["geodatabase"]).exists():
        return rasters
    from osgeo import ogr
    ogr.UseExceptions()
    made = dt.datetime.fromtimestamp(next((pub / folder).glob("*_summary.csv")).stat().st_mtime); ds = ogr.Open(str(gdb))      # the geodatabase's own date changes when metadata is written
    return rasters + [(ds.GetLayer(i).GetName(), gdb / ds.GetLayer(i).GetName(), made) for i in range(ds.GetLayerCount())]


def run_details(published: Path) -> str:
    """Tile and point counts from the run that made the products."""
    import pandas as pd
    p = published / "run_records" / "selected_tiles.csv"
    if not p.exists():
        return ""
    t = pd.read_csv(p); return f"Source: {len(t):,} USGS tiles with {t['points'].sum() / 1e9:.1f} billion points."


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true"); ap.add_argument("--folder", action="append")
    ap.add_argument("--published", help="products folder (default: server.out_root in config.yaml)")
    args = ap.parse_args(argv); log = get_logger("write_metadata"); cfg = load_config(); M = load_config("metadata.yaml")
    pub = Path(args.published or cfg["server"]["out_root"]); folders = args.folder or list(M["folders"])
    if not pub.exists():
        raise SystemExit(f"Cannot see {pub}")
    todo, missing = [], []
    for f in folders:
        for name, p, made in published_layers(M, pub, f):
            try:
                describe(M, f, name); todo.append((f, name, p, made))
            except KeyError as e:
                missing.append(str(e.args[0]))
    if missing:
        raise SystemExit("Add these to metadata.yaml first:\n  " + "\n  ".join(missing))
    if not todo:
        raise SystemExit(f"No layers found in {pub}")
    details = run_details(pub); review = Path(cfg["paths"]["outputs"]) / "metadata"; bad = []
    log.info(f"{len(todo)} layers in {pub}{' (dry run: no layer is changed)' if args.dry_run else ''}")
    for f, name, p, made in todo:
        xml = build_xml(M, f, name, made, details)
        (review / f).mkdir(parents=True, exist_ok=True); (review / f / f"{p.name}.xml").write_text(xml, encoding="utf-8")
        if not args.dry_run:
            try:
                apply(str(p), xml)
            except Exception as e:
                bad.append(p.name); log.error(f"{f}/{p.name}: {e}"); continue
        log.info(f"{f}/{p.name}: {describe(M, f, name)['title']}")
    if bad:
        raise SystemExit(f"{len(bad)} layers failed; rerun the same command: {bad}")
    log.info(f"{'Review XML' if args.dry_run else 'Metadata written. Review XML'} is in {review}")


if __name__ == "__main__":
    main()
