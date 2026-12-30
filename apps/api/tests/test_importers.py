"""Every supported format through the real upload API, plus damaged and hostile input."""

import io
import json
import zipfile

import numpy as np
import pytest
import samples as S
from conftest import upload

from geotwin.importers import REGISTRY


def close(bounds, e, n):
    """The dataset's south-west corner is where the UTM coordinates say it is."""
    ((lon, lat, _),) = S.lonlat((e, n))
    assert bounds[0] == pytest.approx(lon, abs=2e-5) and bounds[1] == pytest.approx(lat, abs=2e-5)


@pytest.mark.parametrize("laz", [False, True])
def test_las_and_laz(owner, laz):
    xyz = S.terrain(5000)
    cls = np.where(np.arange(5000) % 2, 2, 6).astype("u1")
    rgb = np.full((5000, 3), 40000, dtype="u2")
    d = upload(owner, "scan.laz" if laz else "scan.las", S.las(xyz, cls=cls, rgb=rgb, laz=laz))
    assert d["status"] == "ready", d["error"]
    assert d["format"] == ("laz" if laz else "las")
    assert d["meta"]["points"] == 5000
    assert d["meta"]["classes"] == {"2": 2500, "6": 2500}
    assert d["crs"]["epsg"] == 25833 and d["crs_origin"] == "file"
    assert d["vertical_datum"] == "unknown"
    assert any("vertical datum" in w for w in d["meta"]["warnings"])
    close(d["render"]["bounds"], 0, 0)
    ts = owner.get(f"{owner.p}/datasets/{d['id']}/v1/files/tiles/tileset.json").json()
    tile = owner.get(f"{owner.p}/datasets/{d['id']}/v1/files/tiles/{ts['root']['content']['uri']}")
    assert tile.content[:4] == b"pnts"
    part = owner.get(
        f"{owner.p}/datasets/{d['id']}/v1/files/tiles/r.pnts", headers={"Range": "bytes=0-3"}
    )
    assert part.status_code == 206 and part.content == b"pnts"


def test_unknown_crs_is_never_assumed(owner):
    d = upload(owner, "nocrs.las", S.las(S.terrain(2000), epsg=None))
    assert d["status"] == "needs_crs" and d["crs"] is None and d["render"] == {}
    url = f"{owner.p}/datasets/{d['id']}"
    assert owner.get(f"{url}/v1/files/preview.bin").status_code == 200
    assert owner.post(f"{url}/georeference", json={}).status_code == 422
    assert (
        owner.post(f"{url}/georeference", json={"crs": "4326"}).status_code == 422
    )  # metres are no degrees
    assert owner.post(f"{url}/georeference", json={"crs": "nonsense"}).status_code == 422
    assert owner.get(url).json()["status"] == "needs_crs"
    r = owner.post(
        f"{url}/georeference",
        json={"crs": "25833", "vertical_offset_m": 42.5, "vertical_datum": "DHHN2016"},
    )
    assert r.status_code == 202, r.text
    d = owner.get(url).json()
    assert d["status"] == "ready" and d["crs_origin"] == "user" and d["source_crs"] is None
    assert d["render"]["bounds"][2] == pytest.approx(142.5, abs=0.1)
    steps = [p["step"] for p in d["provenance"]]
    assert steps == ["upload", "import", "georeference", "render"]


def test_ply_cloud_mesh_and_gaussians(owner):
    head = lambda props, n: (
        f"ply\nformat binary_little_endian 1.0\nelement vertex {n}\n{props}end_header\n".encode()
    )  # noqa: E731
    xyz = np.random.default_rng(0).uniform(0, 5, (300, 3)).astype("<f4")
    d = upload(
        owner,
        "a.ply",
        head("property float x\nproperty float y\nproperty float z\n", 300) + xyz.tobytes(),
    )
    assert (d["format"], d["status"], d["meta"]["points"]) == ("ply", "needs_crs", 300)
    names = [
        "x",
        "y",
        "z",
        "f_dc_0",
        "f_dc_1",
        "f_dc_2",
        "opacity",
        "scale_0",
        "scale_1",
        "scale_2",
        "rot_0",
        "rot_1",
        "rot_2",
        "rot_3",
    ]
    data = np.zeros((300, len(names)), "<f4")
    data[:, :3] = xyz
    g = upload(
        owner, "g.ply", head("".join(f"property float {n}\n" for n in names), 300) + data.tobytes()
    )
    assert g["format"] == "gsplat" and g["capabilities"] == ["pointcloud"]
    assert any("coloured centres" in w for w in g["meta"]["warnings"])
    import trimesh

    m = upload(owner, "m.ply", trimesh.creation.box((1, 2, 3)).export(file_type="ply"))
    assert m["format"] == "ply_mesh" and m["meta"]["triangles"] == 12


def test_e57(owner, tmp_path):
    import pye57

    p = tmp_path / "s.e57"
    e = pye57.E57(str(p), mode="w")
    pts = S.terrain(500)
    shift = np.array([S.E0, S.N0, 100.0])
    x, y, z = (pts - shift).T  # pye57 writes single precision, so keep the scan local
    e.write_scan_raw({"cartesianX": x, "cartesianY": y, "cartesianZ": z}, translation=shift)
    e.close()
    d = upload(owner, "s.e57", p.read_bytes())
    assert d["status"] == "needs_crs", d["error"]
    assert d["meta"]["points"] == 500 and d["meta"]["bounds"][0] == pytest.approx(
        pts[:, 0].min(), abs=1e-3
    )


def test_glb_and_obj_axes_units_and_placement(owner):
    import trimesh

    box = trimesh.creation.box((2, 4, 6))
    g = upload(owner, "b.glb", box.export(file_type="glb"))
    size = np.subtract(g["meta"]["bounds"][3:], g["meta"]["bounds"][:3])
    assert size == pytest.approx([2, 6, 4])  # glTF is Y-up, the platform is Z-up
    o = upload(owner, "b.obj", box.export(file_type="obj").encode(), options={"unit_to_m": 0.001})
    size = np.subtract(o["meta"]["bounds"][3:], o["meta"]["bounds"][:3])
    assert size == pytest.approx([0.002, 0.004, 0.006])
    # Place the GLB with control points and check where it lands.
    src = [[0, 0, 0], [10, 0, 0], [0, 10, 0], [0, 0, 10]]
    dst = [[S.E0, S.N0, 100], [S.E0, S.N0 + 10, 100], [S.E0 - 10, S.N0, 100], [S.E0, S.N0, 110]]
    fit = owner.post(
        f"{owner.p}/georeference/solve",
        json={"points": [{"source": s, "target": t} for s, t in zip(src, dst, strict=True)]},
    ).json()
    assert fit["rmse_m"] < 1e-6 and fit["scale"] == pytest.approx(1)
    r = owner.post(
        f"{owner.p}/datasets/{g['id']}/georeference",
        json={
            "crs": "25833",
            "transform": fit["matrix"],
            "method": "control_points",
            "quality": {"rmse_m": fit["rmse_m"]},
        },
    )
    assert r.status_code == 202, r.text
    d = owner.get(f"{owner.p}/datasets/{g['id']}").json()
    assert d["status"] == "ready" and d["render"]["placement_error_m"] < 0.001
    close(d["render"]["bounds"], -3, -1)


def test_ifc_components_and_map_conversion(owner):
    d = upload(owner, "house.ifc", S.ifc())
    assert d["status"] == "ready", d["error"]
    assert d["crs"]["epsg"] == 25833 and d["meta"]["components"] == 2
    lo, hi = np.array(d["meta"]["bounds"][:3]), np.array(d["meta"]["bounds"][3:])
    assert hi - lo == pytest.approx([4, 5.2, 3], abs=1e-6)  # metres although the file is in mm
    # The X axis points north, so walls extend north and the second wall lies to the west.
    close(d["render"]["bounds"], -5.2, 0)
    assert d["render"]["bounds"][2] == pytest.approx(112, abs=0.01)
    items = owner.get(f"{owner.p}/datasets/{d['id']}/components?q=wall b").json()["items"]
    assert len(items) == 1
    c = owner.get(f"{owner.p}/datasets/{d['id']}/components/{items[0]['id']}").json()
    assert c["props"]["ifc_class"] == "IfcWall" and c["props"]["container"] == "Ground floor"
    local = upload(owner, "local.ifc", S.ifc(False))
    assert local["status"] == "needs_crs" and any(
        "no map conversion" in w for w in local["meta"]["warnings"]
    )


def test_citygml(owner):
    d = upload(owner, "city.gml", S.CITYGML)
    assert d["status"] == "ready", d["error"]
    assert d["crs"]["epsg"] == 25833 and "DHHN2016" in d["vertical_datum"]
    c = owner.get(f"{owner.p}/datasets/{d['id']}/components/B1").json()
    assert (
        c["name"] == "Town hall" and c["props"]["measuredHeight"] == "10" and c["props"]["lod"] == 2
    )


def test_polygon_with_hole_keeps_its_area():
    from geotwin.importers.mesh import triangulate

    outer = np.array([[0, 0, 5], [10, 0, 5], [10, 10, 5], [0, 10, 5.0]])
    hole = np.array([[4, 4, 5], [4, 6, 5], [6, 6, 5], [6, 4, 5.0]])
    v, f = triangulate([outer, hole])
    n = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])
    assert np.linalg.norm(n, axis=1).sum() / 2 == pytest.approx(96)
    assert (n[:, 2] > 0).all()


def test_vector_formats(owner, tmp_path):
    import geopandas as gpd
    from shapely.geometry import LineString, Point

    d = upload(
        owner,
        "p.geojson",
        S.geojson(
            [([13.7, 51.05], {"name": "A", "n": 1}), ([13.8, 51.06], {"name": "B", "n": None})]
        ),
    )
    assert d["status"] == "ready" and d["crs"]["epsg"] == 4326
    fc = owner.get(f"{owner.p}/datasets/{d['id']}/features").json()
    assert fc["total"] == 2 and fc["features"][0]["properties"]["attributes"]["n"] == 1
    assert (
        owner.get(f"{owner.p}/datasets/{d['id']}/features?bbox=13.75,51,13.9,51.1").json()["total"]
        == 1
    )
    z, x, y = 10, 551, 342
    assert len(owner.get(f"{owner.p}/datasets/{d['id']}/v1/mvt/{z}/{x}/{y}.pbf").content) > 20

    g = gpd.GeoDataFrame(
        {"name": ["L"]}, geometry=[LineString([(S.E0, S.N0), (S.E0 + 100, S.N0)])], crs=25833
    )
    g.to_file(tmp_path / "r.gpkg", driver="GPKG", layer="roads")
    d = upload(owner, "r.gpkg", (tmp_path / "r.gpkg").read_bytes())
    assert d["status"] == "ready", d["error"]
    assert d["meta"]["layer"] == "roads"
    close(d["render"]["bounds"], 0, 0)

    g.to_file(tmp_path / "s.shp")
    files = {p.name: p.read_bytes() for p in tmp_path.glob("s.*")}
    d = upload(owner, "s.zip", S.zipped(files))
    assert d["format"] == "shapefile" and d["status"] == "ready"
    files.pop("s.prj")
    d = upload(owner, "noprj.zip", S.zipped(files))
    assert d["status"] == "needs_crs"
    assert (
        owner.post(f"{owner.p}/datasets/{d['id']}/georeference", json={"crs": "25833"}).status_code
        == 202
    )
    d = owner.get(f"{owner.p}/datasets/{d['id']}").json()
    assert d["status"] == "ready" and d["render"]["features_loaded"] == 1

    kml = b'<?xml version="1.0"?><kml xmlns="http://www.opengis.net/kml/2.2"><Document><Placemark><name>K</name><Point><coordinates>13.7,51.05,5</coordinates></Point></Placemark></Document></kml>'
    d = upload(owner, "k.kml", kml)
    assert d["status"] == "ready", d["error"]
    assert Point is not None


def test_csv_needs_confirmation_and_handles_bad_rows(owner):
    d = upload(owner, "s.csv", b"id;lon;lat;height\n1;13.7;51.05;110,5\n2;x;51.0;1\n")
    assert d["status"] == "needs_crs" and d["meta"]["crs_suggestion"] == "4326"
    assert any("1 rows" in w for w in d["meta"]["warnings"])
    owner.post(f"{owner.p}/datasets/{d['id']}/georeference", json={"crs": "4326"})
    f = owner.get(f"{owner.p}/datasets/{d['id']}/features").json()["features"][0]
    assert f["geometry"]["coordinates"] == pytest.approx([13.7, 51.05, 110.5])
    bad = upload(owner, "n.csv", b"a,b\n1,2\n")
    assert bad["status"] == "failed" and "No coordinate columns" in bad["error"]


def test_geotiff_dem_tiles_and_terrain(owner):
    d = upload(owner, "dem.tif", S.dem(lambda x, y: 100 + 0.1 * x))
    assert d["status"] == "ready", d["error"]
    assert d["meta"]["role"] == "dem" and d["meta"]["min"] == pytest.approx(100.05, abs=1e-3)
    from PIL import Image

    lon, lat, _ = S.lonlat((50, 50))[0]
    z = 17
    x = int((lon + 180) / 360 * 2**z)
    y = int((1 - np.arcsinh(np.tan(np.radians(lat))) / np.pi) / 2 * 2**z)
    for style in ("color", "hillshade"):
        r = owner.get(f"{owner.p}/datasets/{d['id']}/v1/tiles/{z}/{x}/{y}.png?style={style}")
        assert r.status_code == 200, r.text
        alpha = np.asarray(Image.open(io.BytesIO(r.content)).convert("RGBA"))[..., 3]
        assert 0 < (alpha > 0).sum() < alpha.size
    zt = 16
    size = 180 / 2**zt
    t = owner.get(
        f"{owner.p}/datasets/{d['id']}/v1/terrain/{zt}/{int((lon + 180) / size)}/{int((90 - lat) / size)}"
    )
    h = np.frombuffer(t.content, "<f4").reshape(65, 65)
    assert h.max() == pytest.approx(110, abs=0.3) and (h[h > 0] > 99.9).all()
    nocrs = upload(owner, "n.tif", S.dem(lambda x, y: x, epsg=None))
    assert nocrs["status"] == "needs_crs"
    assert (
        owner.post(
            f"{owner.p}/datasets/{nocrs['id']}/georeference", json={"crs": "25833"}
        ).status_code
        == 202
    )
    n = owner.get(f"{owner.p}/datasets/{nocrs['id']}").json()
    assert n["status"] == "ready", n["error"]
    # UTM north is not true north here, so the north-west corner is the westernmost point.
    west = S.lonlat((0, 100))[0][0]
    assert n["render"]["bounds"][0] == pytest.approx(west, abs=1e-7)


def tileset(uri="a.glb", **root):
    return json.dumps(
        {
            "asset": {"version": "1.1"},
            "geometricError": 10,
            "root": {
                "boundingVolume": {"region": [0.2391, 0.891, 0.2392, 0.8911, 0, 50]},
                "geometricError": 0,
                "content": {"uri": uri},
                **root,
            },
        }
    )


def test_3d_tiles_package(owner):
    d = upload(owner, "t.zip", S.zipped({"set/tileset.json": tileset(), "set/a.glb": b"glTF"}))
    assert d["status"] == "ready", d["error"]
    assert d["render"]["tileset"] == "tiles/set/tileset.json"
    assert owner.get(f"{owner.p}/datasets/{d['id']}/v1/files/tiles/set/a.glb").content == b"glTF"
    assert (
        "missing" in upload(owner, "m.zip", S.zipped({"tileset.json": tileset("b.glb")}))["error"]
    )
    assert (
        "external"
        in upload(owner, "e.zip", S.zipped({"tileset.json": tileset("http://10.0.0.1/x.glb")}))[
            "error"
        ]
    )


def test_photos(owner):
    d = upload(
        owner,
        "p.zip",
        S.zipped(
            {"1.jpg": S.photo(13.7, 51.05), "2.jpg": S.photo(), "3.jpg": b"\xff\xd8\xffbroken"}
        ),
    )
    assert d["status"] == "ready", d["error"]
    assert d["meta"]["photos"] == 1
    f = owner.get(f"{owner.p}/datasets/{d['id']}/features").json()["features"][0]
    assert f["geometry"]["coordinates"] == pytest.approx([13.7, 51.05, 120], abs=1e-6)
    assert (
        owner.get(
            f"{owner.p}/datasets/{d['id']}/v1/files/{f['properties']['attributes']['thumbnail']}"
        ).headers["content-type"]
        == "image/jpeg"
    )


@pytest.mark.parametrize(
    ("name", "data", "message"),
    [
        ("a.las", b"\x00" * 100, "not recognised"),
        ("a.exe", b"MZ" + b"\0" * 100, "not recognised"),
        ("a.dwg", b"AC1032", "proprietary"),
        ("a.tif", S.geojson([]), "not recognised"),
        ("a.zip", b"PK\x03\x04garbage", "damaged"),
        ("a.zip", S.zipped({"readme.txt": "hi"}), "no supported data"),
    ],
    ids=["las", "exe", "dwg", "tif", "zip", "emptyzip"],
)
def test_wrong_content_is_refused_at_upload(owner, name, data, message):
    assert message in upload(owner, name, data, expect=422)["detail"]


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("trunc.las", S.las(S.terrain(2000))[:3000]),
        ("trunc.laz", S.las(S.terrain(2000), laz=True)[:3000]),
        ("bad.tif", S.dem(lambda x, y: x)[:900]),
        ("bad.glb", b"glTF" + b"\1" * 200),
        ("bad.gml", S.CITYGML[:1500]),
        ("bad.ifc", b"ISO-10303-21;\nHEADER;garbage"),
        ("bad.geojson", b'{"type":"FeatureCollection","features":[{'),
        ("bad.gpkg", b"SQLite format 3\0" + b"\0" * 500),
        ("bad.ply", b"ply\nformat ascii 1.0\nelement vertex 9\nproperty float x\nend_header\n1\n"),
        ("bad.e57", b"ASTM-E57" + b"\0" * 200),
    ],
    ids=["las", "laz", "tif", "glb", "gml", "ifc", "geojson", "gpkg", "ply", "e57"],
)
def test_damaged_files_fail_with_a_message_not_a_crash(owner, name, data):
    d = upload(owner, name, data)
    # A truncated LAS may still hold complete points; then the loss must be reported.
    if d["status"] in ("ready", "needs_crs"):
        assert any("left out" in w for w in d["meta"]["warnings"]), d["meta"]
    else:
        assert d["status"] == "failed" and d["error"] and "Internal error" not in d["error"], d[
            "error"
        ]


def test_archive_attacks(owner, tmp_path, monkeypatch):
    from geotwin.config import get_settings
    from geotwin.storage import StorageError, extract_zip

    def attempt(files, match):
        p = tmp_path / "x.zip"
        p.write_bytes(S.zipped(files))
        with pytest.raises(StorageError, match=match):
            extract_zip(p, tmp_path / "out")

    attempt({"../../evil.txt": "x"}, "escapes")
    attempt({"/etc/passwd": "x"}, "absolute")
    attempt({"C:/x": "x"}, "absolute")
    attempt({"zeros": b"\0" * 30_000_000}, "ratio")
    monkeypatch.setattr(get_settings(), "max_archive_files", 2)
    attempt({str(i): "x" for i in range(3)}, "more than 2")
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        i = zipfile.ZipInfo("link")
        i.external_attr = 0o120777 << 16
        z.writestr(i, "/etc/passwd")
    (tmp_path / "l.zip").write_bytes(b.getvalue())
    with pytest.raises(StorageError, match="symbolic"):
        extract_zip(tmp_path / "l.zip", tmp_path / "o2")


def test_xml_entities_are_not_expanded(owner):
    evil = (
        b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY s SYSTEM "file:///etc/passwd">]>'
        + S.CITYGML.split(b"?>", 1)[1].replace(b"Town hall", b"&s;")
    )
    d = upload(owner, "x.gml", evil)
    text = json.dumps(d) + owner.get(f"{owner.p}/datasets/{d['id']}/components?q=").text
    assert "root:" not in text


def test_catalog_is_honest(owner):
    f = owner.get("/api/formats").json()
    assert {x["key"] for x in f["supported"]} == set(REGISTRY)
    assert any(x["extension"] == ".splat" for x in f["unsupported"])
    assert owner.get("/api/crs/search?q=25833").json()[0]["name"] == "ETRS89 / UTM zone 33N"
    assert owner.get("/api/crs/search?q=dresden").status_code == 200
    assert any(
        c["code"] == "25833" for c in owner.get("/api/crs/search?q=ETRS89 UTM zone 33N").json()
    )


@pytest.mark.parametrize(
    ("name", "code"),
    [
        ("urn:ogc:def:crs,crs:EPSG:6.12:25833,crs:EPSG:6.12:7837", "25833+7837"),
        ("urn:ogc:def:crs,crs:EPSG::25833,crs:EPSG::7837", "25833+7837"),
        ("urn:ogc:def:crs:EPSG::28992", "28992"),
        ("http://www.opengis.net/def/crs/EPSG/0/7415", "7415"),
        ("http://www.opengis.net/gml/srs/epsg.xml#4326", None),
        ("EPSG:25832", "25832"),
        ("urn:adv:crs:ETRS89_UTM33*DE_DHHN2016_NH", "25833+7837"),
        ("urn:adv:crs:ETRS89_UTM33*DE_UNKNOWN", None),
    ],
)
def test_gml_reference_systems(name, code):
    from geotwin.importers.mesh import gml_crs

    assert gml_crs(name) == code
