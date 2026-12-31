"""Terrain tiles, textured levels of detail, splats and base maps against known values."""

import gzip
import io
import json
import struct
import zipfile

import numpy as np
import pytest
import samples as S
from conftest import upload
from PIL import Image

from geotwin.geo import meshtiles, qmesh, splats
from geotwin.geo.crs import geographic_to_ecef


def decode(data):
    """Independent reader for quantized-mesh, written from the format specification."""
    lo, hi = struct.unpack_from("<2f", data, 24)
    centre, at = np.frombuffer(data, "<f8", 3), 88
    n = struct.unpack_from("<I", data, at)[0]
    at += 4

    def zz(k):
        a = np.frombuffer(data, "<u2", n, at + 2 * n * k).astype(int)
        return np.cumsum((a >> 1) ^ -(a & 1))

    u, v, h = zz(0), zz(1), zz(2)
    at += 6 * n
    t = struct.unpack_from("<I", data, at)[0]
    code = np.frombuffer(data, "<u2", 3 * t, at + 4)
    at += 4 + 6 * t
    idx, high = [], 0
    for c in code.tolist():
        idx.append(high - c)
        high += c == 0
    edges = []
    for _ in range(4):
        m = struct.unpack_from("<I", data, at)[0]
        edges.append(np.frombuffer(data, "<u2", m, at + 4))
        at += 4 + 2 * m
    ext, size = struct.unpack_from("<BI", data, at)
    assert ext == 1 and size == 2 * n and at + 5 + size == len(data)
    o = np.frombuffer(data, "u1", 2 * n, at + 5).reshape(-1, 2) / 127.5 - 1
    z = 1 - np.abs(o).sum(1)
    xy = np.where(z[:, None] < 0, (1 - np.abs(o[:, ::-1])) * np.where(o >= 0, 1, -1), o)
    normal = np.column_stack([xy, z])
    normal /= np.linalg.norm(normal, axis=1, keepdims=True)
    return {
        "u": u / 32767, "v": v / 32767, "h": lo + h / 32767 * (hi - lo), "centre": centre,
        "faces": np.array(idx).reshape(-1, 3), "edges": edges, "normal": normal,
    }  # fmt: skip


def slope(west, south, size, f):
    k = np.arange(-1, qmesh.POSTS + 1) * size / (qmesh.POSTS - 1)
    lon, lat = np.meshgrid(west + k, south + k)
    return f(lon, lat)


def test_quantized_mesh_reproduces_heights_positions_and_orientation():
    size, west, south = 180 / 2**14, 13.7, 51.05
    f = lambda lon, lat: 100 + (lon - 13.7) * 2000 + (lat - 51.05) * 500
    t = decode(qmesh.encode(slope(west, south, size, f), west, south, size))
    lon, lat = west + t["u"] * size, south + t["v"] * size
    assert np.abs(t["h"] - f(lon, lat)).max() < 0.002
    p = geographic_to_ecef(np.column_stack([lon, lat, t["h"]]))
    a, b, c = (p[t["faces"][:, i]] for i in range(3))
    up = p.mean(0) / np.linalg.norm(p.mean(0))
    assert (np.cross(b - a, c - a) @ up > 0).all()  # every triangle faces the sky
    assert (t["normal"] @ up > 0.9).all()
    west_edge, south_edge, east_edge, north_edge = t["edges"]
    assert (t["u"][west_edge] == 0).all() and (t["v"][south_edge] == 0).all()
    assert (t["u"][east_edge] == 1).all() and (t["v"][north_edge] == 1).all()


def test_neighbouring_terrain_tiles_have_no_seam():
    size = 180 / 2**15
    f = lambda lon, lat: 200 + 30 * np.sin(lon * 4000) * np.cos(lat * 3000)
    a, b = (decode(qmesh.encode(slope(w, 51, size, f), w, 51, size)) for w in (13.7, 13.7 + size))
    e, w = a["edges"][2], b["edges"][0]
    assert np.abs(a["h"][e] - b["h"][w]).max() < 0.003
    assert np.abs(a["normal"][e] - b["normal"][w]).max() < 0.02


def test_terrain_service(owner):
    d = upload(owner, "dem.tif", S.dem(lambda x, y: 100 + 0.1 * x))
    base = f"{owner.p}/datasets/{d['id']}/v1/terrain"
    layer = owner.get(f"{base}/layer.json").json()
    z = len(layer["available"]) - 1
    assert layer["format"] == "quantized-mesh-1.0" and 16 <= z <= 21
    r = layer["available"][z][0]
    lon, lat, _ = S.lonlat((50, 50))[0]
    size = 180 / 2**z
    x, y = int((lon + 180) / size), int((lat + 90) / size)
    assert r["startX"] <= x <= r["endX"] and r["startY"] <= y <= r["endY"]
    t = decode(owner.get(f"{base}/{z}/{x}/{y}.terrain").content)
    # The centre of the test model is 100 + 0.1 * 50 metres high.
    at = np.hypot(-180 + (x + t["u"]) * size - lon, -90 + (y + t["v"]) * size - lat).argmin()
    assert t["h"][at] == pytest.approx(105, abs=0.15)
    assert owner.get(f"{base}/{z}/{x + 5000}/{y}.terrain").status_code == 200  # flat
    assert owner.get(f"{base}/2/99/0.terrain").status_code == 404
    g = f"{owner.p}/datasets/{d['id']}/georeference"
    assert owner.post(g, json={"vertical_offset_m": 40, "vertical_datum": "x"}).status_code == 202
    moved = decode(owner.get(f"{base}/{z}/{x}/{y}.terrain").content)
    assert moved["h"][at] == pytest.approx(145, abs=0.15)
    assert owner.get(f"{base}/layer.json").json()["tiles"] != layer["tiles"]


def test_orthophoto_keeps_colour_and_knows_its_depth(owner):
    import rasterio
    from rasterio.transform import from_origin

    img = np.zeros((3, 500, 500), "u1")
    img[0], img[1], img[2] = 200, 40, 90
    with rasterio.MemoryFile() as mem:
        with mem.open(
            driver="GTiff",
            width=500,
            height=500,
            count=3,
            dtype="uint8",
            crs="EPSG:25833",
            transform=from_origin(S.E0, S.N0 + 100, 0.2, 0.2),
        ) as w:
            w.write(img)  # fmt: skip
        data = mem.read()
    d = upload(owner, "ortho.tif", data)
    # 0.2 m at 51 degrees north needs 156543 * cos(lat) / 0.2 = 2^18.9.
    assert d["render"]["max_zoom"] == 19
    lon, lat, _ = S.lonlat((50, 50))[0]
    z = 19
    x = int((lon + 180) / 360 * 2**z)
    y = int((1 - np.arcsinh(np.tan(np.radians(lat))) / np.pi) / 2 * 2**z)
    r = owner.get(f"{owner.p}/datasets/{d['id']}/v1/tiles/{z}/{x}/{y}.png")
    a = np.asarray(Image.open(io.BytesIO(r.content)).convert("RGBA"))
    # Full photo tiles are sent as JPEG 92, so a colour may be off by a few steps of 255.
    seen = a[a[..., 3] > 0][:, :3].astype(int)
    assert len(seen) and np.abs(seen - [200, 40, 90]).max() <= 3
    big = owner.get(f"{owner.p}/datasets/{d['id']}/v1/tiles/{z - 1}/{x // 2}/{y // 2}.png?large=1")
    assert Image.open(io.BytesIO(big.content)).size == (512, 512)


def grid_mesh(n):
    k = np.linspace(0, 1, n)
    x, y = np.meshgrid(k, k)
    v = np.column_stack([x.ravel() * 40, y.ravel() * 40, 2 * np.sin(x.ravel() * 6)])
    a = (np.arange(n - 1)[:, None] * n + np.arange(n - 1)).ravel()
    f = np.vstack([np.column_stack([a, a + 1, a + n]), np.column_stack([a + 1, a + n + 1, a + n])])
    return v, f, np.column_stack([x.ravel(), y.ravel()])


def test_levels_of_detail_keep_shape_and_texture_coordinates(tmp_path):
    v, f, uv = grid_mesh(300)
    up = np.column_stack([-0.3 * np.cos(v[:, 0] * 0.15), np.zeros(len(v)), np.ones(len(v))])
    up /= np.linalg.norm(up, axis=1, keepdims=True)
    m = meshtiles.Textured(v, f, uv, up, np.zeros(len(v), int), np.zeros(len(v), int))
    small, error = meshtiles.simplify(m, 5000)
    assert len(small.f) < 8000 and error < 0.05
    # The surface is known, so position and UV can both be checked everywhere.
    assert np.abs(small.v[:, 2] - 2 * np.sin(small.v[:, 0] / 40 * 6)).max() < 0.05
    assert np.abs(small.uv * 40 - small.v[:, :2]).max() < 0.6
    buf = io.BytesIO()
    Image.new("RGB", (2048, 2048), (10, 120, 200)).save(buf, "JPEG")
    tree = meshtiles.build_textured(tmp_path, m, [meshtiles.Material(buf.getvalue())], [("a", "A")])
    leaves, errors = [], []

    def walk(t, parent=np.inf):
        assert t["geometricError"] < parent
        errors.append(t["geometricError"])
        for c in t.get("children", []):
            walk(c, t["geometricError"])
        if "children" not in t:
            leaves.append(t["content"]["uri"])

    walk(tree["root"])
    assert tree["levels"] == 3 and len(leaves) == 4 and tree["coarsest_triangles"] <= 100_000
    total = 0
    for u in leaves:
        raw = (tmp_path / u.removeprefix("../")).read_bytes()
        g = json.loads(raw[20 : 20 + struct.unpack_from("<I", raw, 12)[0]])
        total += g["accessors"][g["meshes"][0]["primitives"][0]["indices"]]["count"] // 3
        assert g["images"][0]["uri"] == "../textures/0_0.jpg"
    assert total == len(f)  # nothing lost at full detail
    assert (tmp_path / "textures/0_0.jpg").read_bytes() == buf.getvalue()


def obj_zip():
    tex = io.BytesIO()
    Image.new("RGB", (512, 512), (180, 90, 30)).save(tex, "JPEG")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("m.obj", "mtllib m.mtl\nusemtl a\nv 0 0 0\nv 10 0 0\nv 10 10 0\nv 0 10 5\n"
                            "vt 0 0\nvt 1 0\nvt 1 1\nvt 0 1\nf 1/1 2/2 3/3\nf 1/1 3/3 4/4\n")  # fmt: skip
        z.writestr("m.mtl", "newmtl a\nmap_Kd t.jpg\n")
        z.writestr("t.jpg", tex.getvalue())
    return out.getvalue(), tex.getvalue()


def test_textured_obj_in_other_units_keeps_its_texture_and_parts(owner):
    data, tex = obj_zip()
    d = upload(owner, "m.zip", data, options={"unit_to_m": 0.5})
    assert d["meta"]["textured"] and d["meta"]["pickable_components"]
    b = d["meta"]["bounds"]
    assert b[3] - b[0] == pytest.approx(5) and b[5] - b[2] == pytest.approx(2.5)
    g = f"{owner.p}/datasets/{d['id']}"
    p = [[1, 0, 0, S.E0], [0, 1, 0, S.N0], [0, 0, 1, 0], [0, 0, 0, 1]]
    assert owner.post(f"{g}/georeference", json={"crs": "25833", "transform": p}).status_code == 202
    ts = owner.get(f"{g}/v1/files/tiles/tileset.json").json()
    tile = owner.get(f"{g}/v1/files/{ts['root']['content']['uri'].removeprefix('../')}").content
    j = json.loads(tile[20 : 20 + struct.unpack_from("<I", tile, 12)[0]])
    assert "KHR_materials_unlit" in j["materials"][0]["extensions"]
    r = owner.get(f"{g}/v1/files/lod/{j['images'][0]['uri']}".replace("lod/../", ""))
    assert r.headers["content-type"] == "image/jpeg" and r.content == tex


def some_splats(n=500, degree=1):
    g = np.random.default_rng(4)
    q = g.normal(size=(n, 4))
    return splats.Splats(
        g.uniform(-20, 20, (n, 3)), g.uniform(-1.5, 1.5, (n, 3)), g.uniform(0.05, 1, n),
        g.uniform(-6, 0, (n, 3)), q / np.linalg.norm(q, axis=1, keepdims=True),
        g.uniform(-0.9, 0.9, (n, splats.SH_COEFFICIENTS[degree], 3)),
    )  # fmt: skip


@pytest.mark.parametrize("degree", [0, 1, 3])
def test_spz_round_trip_stays_within_its_quantisation(degree):
    s = some_splats(degree=degree)
    r = splats.decode_spz(splats.encode_spz(s), 10_000)
    assert np.abs(r.xyz - s.xyz).max() < 0.001
    assert np.abs(r.color - s.color).max() < 0.014 and np.abs(r.alpha - s.alpha).max() < 0.002
    assert np.abs(r.scale - s.scale).max() < 0.032
    assert (np.abs((r.rotation * s.rotation).sum(1)) > 0.99999).all()  # q and -q turn alike
    assert degree == 0 or np.abs(r.sh - s.sh).max() < 0.0045


def test_spz_refuses_damage_and_bombs():
    good = splats.encode_spz(some_splats(50))
    for bad in (good[:60], b"\x1f\x8b" + b"x" * 50, gzip.compress(b"\0" * 5000)):
        with pytest.raises(ValueError):
            splats.decode_spz(bad, 1000)
    with pytest.raises(ValueError, match="limit"):
        splats.decode_spz(good, 10)


def splat_file(s):
    r = np.zeros(len(s), [("p", "<f4", 3), ("s", "<f4", 3), ("c", "u1", 4), ("r", "u1", 4)])
    r["p"], r["s"] = s.xyz, np.exp(s.scale)
    r["c"][:, :3], r["c"][:, 3] = 128, s.alpha * 255
    r["r"] = s.rotation[:, [3, 0, 1, 2]] * 127 + 128
    return r.tobytes()


@pytest.mark.parametrize("ext", ["spz", "splat"])
def test_splat_files_become_native_splat_tiles(owner, ext, monkeypatch):
    monkeypatch.setattr(splats, "MAX_PER_TILE", 100)
    s = some_splats()
    d = upload(owner, f"scene.{ext}", splats.encode_spz(s) if ext == "spz" else splat_file(s))
    assert d["kind"] == "splat" and d["capabilities"] == ["splats"] and d["meta"]["splats"] == 500
    assert d["status"] == "needs_crs"
    g = f"{owner.p}/datasets/{d['id']}"
    p = [[1, 0, 0, S.E0], [0, 1, 0, S.N0], [0, 0, 1, 50], [0, 0, 0, 1]]
    assert owner.post(f"{g}/georeference", json={"crs": "25833", "transform": p}).status_code == 202
    ts = owner.get(f"{g}/v1/files/tiles/tileset.json").json()
    need = ts["extensions"]["3DTILES_content_gltf"]["extensionsRequired"]
    assert need == splats.EXTENSIONS
    found = []

    def walk(t):
        raw = owner.get(f"{g}/v1/files/tiles/{t['content']['uri']}").content
        n = struct.unpack_from("<I", raw, 12)[0]
        found.append(splats.decode_spz(raw[28 + n :].rstrip(b"\0") + b"\0" * 4, 1000).xyz)
        for c in t.get("children", []):
            walk(c)

    walk(ts["root"])
    got = np.vstack(found)
    assert len(got) == 500  # every splat exactly once
    # Tile axes -> Earth: compare with an independent conversion of the source coordinates.
    m = np.array(ts["root"]["transform"]).reshape(4, 4).T
    y_up = np.column_stack([got[:, 0], -got[:, 2], got[:, 1], np.ones(500)])
    world = (m @ y_up.T).T[:, :3]
    llh = np.array(S.lonlat(*(tuple(x) for x in s.xyz[:, :2])))
    llh[:, 2] = s.xyz[:, 2] + 50
    want = geographic_to_ecef(llh)
    from scipy.spatial import cKDTree

    assert cKDTree(want).query(world)[0].max() < 0.01


def test_base_maps(owner, member, new_client):
    r = owner.get(f"{owner.p}/basemaps").json()
    ids = [b["id"] for b in r["basemaps"]]
    assert "osm" in ids and "sentinel2" in ids and "file:dresden-streets:light" in ids
    assert r["google_key"] is None and r["ion_token"] is None
    local = next(b for b in r["basemaps"] if b["kind"] == "pmtiles")
    assert local["bounds"][0] == pytest.approx(13.68, abs=0.01)
    part = owner.get(local["url"], headers={"Range": "bytes=0-6"})
    assert part.status_code == 206 and part.content == b"PMTiles"
    assert new_client().get(local["url"]).status_code == 401
    assert owner.get("/api/basemaps/..%2f__init__.pmtiles").status_code == 404
    s = {"name": "Photo", "type": "wms", "url": "https://geodienste.sachsen.de/x/guest",
         "layer": "a", "attribution": "GeoSN"}  # fmt: skip
    made = owner.post(f"{owner.p}/basemaps", json=s)
    assert made.status_code == 201 and "BBOX={bbox}" in made.json()["url"]
    assert owner.get(f"{owner.p}/basemaps").json()["basemaps"][0]["name"] == "Photo"
    bad = owner.post(f"{owner.p}/basemaps", json=s | {"url": "http://169.254.169.254/latest"})
    assert bad.status_code == 422 and "GEOTWIN_MAP_HOSTS" in bad.text
    xyz = s | {"type": "xyz", "url": "https://tile.openstreetmap.org/tiles"}
    assert owner.post(f"{owner.p}/basemaps", json=xyz).status_code == 422
    assert owner.delete(f"{owner.p}/basemaps/Photo").status_code == 204
    assert owner.delete(f"{owner.p}/basemaps/Photo").status_code == 404
