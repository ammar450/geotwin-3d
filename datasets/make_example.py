"""Cuts the small Dresden example that ships with the application out of the full tiles.

    python datasets/fetch.py get --demo dresden && python datasets/make_example.py
"""

import os
import zipfile
from pathlib import Path

# A PostGIS installation may point these at its own, older database.
for name in ("PROJ_LIB", "PROJ_DATA", "GDAL_DATA"):
    os.environ.pop(name, None)

import numpy as np
import rasterio
from lxml import etree
from rasterio.shutil import copy as rio_copy
from rasterio.windows import from_bounds

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "apps/api/geotwin/example"
BOX = (411000, 5656000, 411900, 5656900)  # ETRS89 / UTM 33N: old town and river Elbe

with rasterio.open(next((HERE / "downloads/dresden-dgm1").glob("*.tif"))) as s:
    w = from_bounds(*BOX, s.transform).round_offsets().round_lengths()
    p = {k: s.profile[k] for k in ("dtype", "nodata")}
    # The tile names "ETRS89 / UTM zone 33N" without its code, which not every reader understands.
    assert "ETRS89 / UTM zone 33N" in s.crs.to_wkt()
    p["crs"] = "EPSG:25833"
    with rasterio.open(OUT / "terrain.tif", "w", driver="GTiff", count=1, width=w.width,
                       height=w.height, transform=s.window_transform(w), compress="deflate",
                       predictor=3, tiled=True, **p) as d:
        d.write(s.read(1, window=w), 1)

# The full tile has 20 cm pixels. They are kept; only JPEG compression is added to save space.
with rasterio.open(next((HERE / "downloads/dresden-dop20").glob("*.tif"))) as s:
    w = from_bounds(*BOX, s.transform).round_offsets().round_lengths()
    data, where = s.read(window=w), s.window_transform(w)
with rasterio.MemoryFile() as mem:
    with mem.open(driver="GTiff", count=3, dtype="uint8", width=w.width, height=w.height,
                  transform=where, crs="EPSG:25833") as d:
        d.write(data)
    with mem.open() as d:
        rio_copy(d, OUT / "orthophoto.tif", driver="COG", compress="JPEG", quality=85,
                 overview_resampling="average")

parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True)
tree = etree.parse(next((HERE / "downloads/dresden-lod2").glob("*.gml")), parser)
kept = 0
for m in tree.getroot().findall("{*}cityObjectMember"):
    c = np.concatenate([np.array(e.text.split(), float).reshape(-1, 3)
                        for e in m.iter("{*}posList")] or [np.zeros((1, 3))])
    x, y = c[:, 0].mean(), c[:, 1].mean()
    if BOX[0] < x < BOX[2] and BOX[1] < y < BOX[3]:
        kept += 1
    else:
        m.getparent().remove(m)
for corner, xy in (("lowerCorner", BOX[:2]), ("upperCorner", BOX[2:])):
    e = tree.getroot().find("{*}boundedBy/{*}Envelope/{*}" + corner)
    if e is not None:
        e.text = f"{xy[0]} {xy[1]} {e.text.split()[2]}"
with zipfile.ZipFile(OUT / "buildings.zip", "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
    z.writestr("buildings.gml", etree.tostring(tree, xml_declaration=True, encoding="UTF-8"))
print(kept, "city objects", {f.name: f.stat().st_size for f in OUT.iterdir()})
