"""Synthetic files with known content, built in memory. Coordinates are near Dresden (EPSG:25833)."""

import io
import json
import zipfile

import numpy as np

E0, N0 = 411000.0, 5655000.0


def las(xyz, epsg=25833, cls=None, rgb=None, version="1.4", fmt=7, laz=False):
    import laspy
    from pyproj import CRS

    h = laspy.LasHeader(version=version, point_format=fmt)
    h.scales, h.offsets = [0.001] * 3, np.floor(xyz.min(0))
    if epsg:
        h.add_crs(CRS.from_epsg(epsg))
    d = laspy.LasData(h)
    d.x, d.y, d.z = xyz.T
    if cls is not None:
        d.classification = cls
    if rgb is not None:
        d.red, d.green, d.blue = rgb.T
    b = io.BytesIO()
    d.write(b, do_compress=laz)
    return b.getvalue()


def terrain(n=20_000, seed=0, size=40.0, noise=0.0, f=None):
    r = np.random.default_rng(seed)
    xy = r.uniform(0, size, (n, 2))
    z = 100 + 0.05 * xy[:, 0] if f is None else f(xy[:, 0], xy[:, 1])
    return np.column_stack([xy[:, 0] + E0, xy[:, 1] + N0, z + r.normal(0, noise, n)])


def dem(f, size=100, cell=1.0, epsg=25833, nodata=-9999.0):
    from affine import Affine
    from rasterio.io import MemoryFile

    n = int(size / cell)
    x, y = np.meshgrid((np.arange(n) + 0.5) * cell, size - (np.arange(n) + 0.5) * cell)
    with MemoryFile() as m:
        kw = {"crs": f"EPSG:{epsg}"} if epsg else {}
        with m.open(
            driver="GTiff",
            width=n,
            height=n,
            count=1,
            dtype="float32",
            nodata=nodata,
            transform=Affine(cell, 0, E0, 0, -cell, N0 + size),
            **kw,
        ) as d:
            d.write(f(x, y).astype("float32"), 1)
        return m.read()


def lonlat(*en, z=0.0):
    from pyproj import Transformer

    t = Transformer.from_crs(25833, 4326, always_xy=True)
    return [[*t.transform(E0 + e, N0 + n), z] for e, n in en]


def polygon(*en, z=0.0):
    c = lonlat(*en, z=z)
    return {"type": "Polygon", "coordinates": [[*c, c[0]]]}


def geojson(points):
    return json.dumps(
        {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": p,
                    "geometry": {"type": "Point", "coordinates": c},
                }
                for c, p in points
            ],
        }
    ).encode()


def zipped(files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        for k, v in files.items():
            z.writestr(k, v)
    return b.getvalue()


CITYGML = f"""<?xml version="1.0" encoding="UTF-8"?>
<core:CityModel xmlns:core="http://www.opengis.net/citygml/2.0" xmlns:bldg="http://www.opengis.net/citygml/building/2.0" xmlns:gml="http://www.opengis.net/gml">
<gml:boundedBy><gml:Envelope srsName="urn:ogc:def:crs,crs:EPSG::25833,crs:EPSG::7837" srsDimension="3"><gml:lowerCorner>{E0} {N0} 110</gml:lowerCorner><gml:upperCorner>{E0 + 10} {N0 + 10} 120</gml:upperCorner></gml:Envelope></gml:boundedBy>
<core:cityObjectMember><bldg:Building gml:id="B1"><gml:name>Town hall</gml:name><bldg:measuredHeight>10</bldg:measuredHeight>
<bldg:boundedBy><bldg:RoofSurface><bldg:lod2MultiSurface><gml:MultiSurface><gml:surfaceMember><gml:Polygon>
<gml:exterior><gml:LinearRing><gml:posList>{E0} {N0} 120 {E0 + 10} {N0} 120 {E0 + 10} {N0 + 10} 120 {E0} {N0 + 10} 120 {E0} {N0} 120</gml:posList></gml:LinearRing></gml:exterior>
<gml:interior><gml:LinearRing><gml:posList>{E0 + 4} {N0 + 4} 120 {E0 + 4} {N0 + 6} 120 {E0 + 6} {N0 + 6} 120 {E0 + 6} {N0 + 4} 120 {E0 + 4} {N0 + 4} 120</gml:posList></gml:LinearRing></gml:interior>
</gml:Polygon></gml:surfaceMember></gml:MultiSurface></bldg:lod2MultiSurface></bldg:RoofSurface></bldg:boundedBy>
<bldg:boundedBy><bldg:WallSurface><bldg:lod2MultiSurface><gml:MultiSurface><gml:surfaceMember><gml:Polygon>
<gml:exterior><gml:LinearRing><gml:posList>{E0} {N0} 110 {E0 + 10} {N0} 110 {E0 + 10} {N0} 120 {E0} {N0} 120 {E0} {N0} 110</gml:posList></gml:LinearRing></gml:exterior>
</gml:Polygon></gml:surfaceMember></gml:MultiSurface></bldg:lod2MultiSurface></bldg:WallSurface></bldg:boundedBy>
</bldg:Building></core:cityObjectMember></core:CityModel>""".encode()


def ifc(georeferenced=True):
    import ifcopenshell
    import ifcopenshell.api.aggregate
    import ifcopenshell.api.context
    import ifcopenshell.api.geometry
    import ifcopenshell.api.georeference
    import ifcopenshell.api.root
    import ifcopenshell.api.spatial
    import ifcopenshell.api.unit

    f = ifcopenshell.api.run("project.create_file", version="IFC4")
    api = ifcopenshell.api
    project = api.root.create_entity(f, ifc_class="IfcProject", name="P")
    api.unit.assign_unit(f)  # millimetres
    model = api.context.add_context(f, context_type="Model")
    body = api.context.add_context(
        f, context_type="Model", context_identifier="Body", target_view="MODEL_VIEW", parent=model
    )
    site = api.root.create_entity(f, ifc_class="IfcSite", name="Site")
    storey = api.root.create_entity(f, ifc_class="IfcBuildingStorey", name="Ground floor")
    api.aggregate.assign_object(f, products=[site], relating_object=project)
    api.aggregate.assign_object(f, products=[storey], relating_object=site)
    for i, name in enumerate(["Wall A", "Wall B"]):
        w = api.root.create_entity(f, ifc_class="IfcWall", name=name)
        m = np.eye(4)
        m[1, 3] = i * 5
        api.geometry.edit_object_placement(f, product=w, matrix=m)
        rep = api.geometry.add_wall_representation(
            f, context=body, length=4, height=3, thickness=0.2
        )
        api.geometry.assign_representation(f, product=w, representation=rep)
        api.spatial.assign_container(f, products=[w], relating_structure=storey)
    if georeferenced:
        api.georeference.add_georeferencing(f)
        api.georeference.edit_georeferencing(
            f,
            projected_crs={"Name": "EPSG:25833"},
            coordinate_operation={
                "Eastings": E0 * 1000,
                "Northings": N0 * 1000,
                "OrthogonalHeight": 112000.0,
                "XAxisAbscissa": 0.0,
                "XAxisOrdinate": 1.0,
                "Scale": 1.0,
            },
        )
    return f.to_string().encode()


def photo(lon=None, lat=None, alt=120.0):
    from PIL import Image

    im = Image.new("RGB", (64, 48), (90, 120, 80))
    e = im.getexif()
    if lon is not None:
        dms = lambda v: (int(v), int(v * 60 % 60), round(v * 3600 % 60, 4))  # noqa: E731
        g = e.get_ifd(0x8825)
        g.update({1: "N", 2: dms(lat), 3: "E", 4: dms(lon), 5: b"\x00", 6: alt})
    b = io.BytesIO()
    im.save(b, "JPEG", exif=e)
    return b.getvalue()
