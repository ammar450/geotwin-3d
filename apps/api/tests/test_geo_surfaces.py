"""Volumes, DEMs, registration and change detection on shapes with known answers."""

import json

import numpy as np
import pytest
from affine import Affine

from geotwin.geo import change, dem, glb, measure, registration, tiles3d, transform
from geotwin.geo.crs import parse_crs

UTM = parse_crs("25833")
RNG = np.random.default_rng(42)


def grid_of(f, size=100.0, cell=0.5):
    n = int(size / cell)
    x, y = np.meshgrid((np.arange(n) + 0.5) * cell, size - (np.arange(n) + 0.5) * cell)
    return dem.Grid(f(x, y), Affine(cell, 0, 0, 0, -cell, size), UTM)


def square(a, b):
    return {"type": "Polygon", "coordinates": [[[a, a], [b, a], [b, b], [a, b], [a, a]]]}


def test_cone_volume():
    r, h = 40.0, 20.0
    g = grid_of(lambda x, y: np.maximum(0, h * (1 - np.hypot(x - 50, y - 50) / r)))
    v = dem.volume_between(g.z, 0.0, dem.coverage(square(0, 100), g), g.cell_area)
    assert v["above_m3"] == pytest.approx(np.pi * r * r * h / 3, rel=5e-4)
    assert v["below_m3"] == 0
    assert v["data_coverage"] == 1


def test_cut_and_fill_of_offset_blocks():
    a = grid_of(lambda x, y: np.zeros_like(x))
    b = grid_of(lambda x, y: np.where(x < 50, 2.0, -3.0))
    v = dem.volume_between(b.z, a.z, dem.coverage(square(10, 90), a), a.cell_area)
    assert v["above_m3"] == pytest.approx(2 * 40 * 80)
    assert v["below_m3"] == pytest.approx(3 * 40 * 80)
    assert v["net_m3"] == pytest.approx(-3200)


def test_polygon_edges_use_partial_cells():
    g = grid_of(lambda x, y: np.ones_like(x), size=20, cell=1.0)
    v = dem.volume_between(g.z, 0.0, dem.coverage(square(2.4, 7.8), g), g.cell_area)
    assert v["net_m3"] == pytest.approx(5.4**2, rel=0.01)


def test_missing_cells_are_reported_not_filled():
    g = grid_of(lambda x, y: np.ones_like(x), size=10, cell=1.0)
    g.z[:5] = np.nan
    v = dem.volume_between(g.z, 0.0, dem.coverage(square(0, 10), g), g.cell_area)
    assert v["net_m3"] == pytest.approx(50)
    assert v["data_coverage"] == pytest.approx(0.5)
    g.z[:] = np.nan
    with pytest.raises(ValueError, match="no elevation data"):
        dem.volume_between(g.z, 0.0, dem.coverage(square(0, 10), g), g.cell_area)


def test_stockpile_on_a_slope_uses_perimeter_plane():
    def f(x, y):
        return 0.1 * x + 0.05 * y + np.maximum(0, 5 * (1 - np.hypot(x - 50, y - 50) / 20))

    g = grid_of(f)
    ring = np.array([[20, 20], [80, 20], [80, 80], [20, 80], [20, 20.0]])
    plane, rmse = dem.perimeter_plane(g, ring)
    v = dem.volume_between(g.z, plane, dem.coverage(square(20, 80), g), g.cell_area)
    assert rmse < 1e-6
    assert v["net_m3"] == pytest.approx(np.pi * 400 * 5 / 3, rel=2e-3)


def test_bilinear_sampling_is_exact_on_a_plane():
    g = grid_of(lambda x, y: 3 + 0.2 * x - 0.1 * y)
    xy = RNG.uniform(1, 99, (200, 2))
    assert dem.sample(g, xy) == pytest.approx(3 + 0.2 * xy[:, 0] - 0.1 * xy[:, 1], abs=1e-9)
    assert np.isnan(dem.sample(g, np.array([[-5.0, 5.0], [500.0, 5.0]]))).all()


def test_gridding_points():
    xy = RNG.uniform(0, 50, (200_000, 2))
    xyz = np.column_stack([xy, 0.1 * xy[:, 0] + 7])
    g, count = dem.grid_points(xyz, UTM, 1.0)
    assert count.sum() == len(xyz)
    x = g.transform.c + (np.arange(g.z.shape[1]) + 0.5) * 1.0
    assert np.nanmax(np.abs(g.z - (0.1 * x + 7))) < 0.03
    lo, _ = dem.grid_points(xyz, UTM, 1.0, "min")
    hi, _ = dem.grid_points(xyz, UTM, 1.0, "max")
    assert np.nanmean(hi.z - lo.z) == pytest.approx(0.1, abs=0.01)
    with pytest.raises(ValueError, match="limit"):
        dem.grid_points(xyz, UTM, 0.0001)


def test_cog_round_trip_and_reprojection(tmp_path):
    g = grid_of(lambda x, y: 100 + 0.05 * x, size=256, cell=1.0)
    g.transform = Affine(1, 0, 411000, 0, -1, 5655256)
    dem.write_cog(g, tmp_path / "d.tif")
    same = dem.load(tmp_path / "d.tif", UTM)
    assert not same.resampled
    assert same.z == pytest.approx(g.z, abs=1e-4)
    other = dem.load(tmp_path / "d.tif", parse_crs("31469"))  # Gauss-Krueger zone 5
    assert other.resampled
    assert np.nanmin(other.z) == pytest.approx(100, abs=0.1)
    w = dem.bounds_wgs84(g)
    assert 13.7 < w[0] < w[2] < 13.8 and 51.0 < w[1] < w[3] < 51.1


def scene(n, seed, extra=None):
    """Ground with relief plus two boxes: enough structure to fix all six degrees of freedom."""
    r = np.random.default_rng(seed)
    xy = r.uniform(0, 60, (n, 2))
    ground = np.column_stack([xy, 1.5 * np.sin(xy[:, 0] / 9) + np.cos(xy[:, 1] / 7)])
    parts = [ground]
    for cx, cy, w, h in [(15, 20, 8, 9), (42, 38, 11, 6)]:
        m = n // 10
        u, v = r.uniform(-w / 2, w / 2, m), r.uniform(0, h, m)
        parts += [
            np.column_stack([cx + u, np.full(m, cy - w / 2), v]),
            np.column_stack([np.full(m, cx + w / 2), cy + u, v]),
            np.column_stack([cx + u, cy + r.uniform(-w / 2, w / 2, m), np.full(m, h)]),
        ]
    if extra is not None:
        parts.append(extra(r))
    out = np.vstack(parts)
    return out + r.normal(0, 0.01, out.shape) + [411000, 5655000, 100]


def test_registration_recovers_known_rigid_motion():
    target, source0 = scene(60_000, 1), scene(60_000, 2)
    c = source0.mean(0)
    true = transform.compose([0.8, -0.6, 0.35], [0.4, -0.3, 2.0], 1, c.tolist())
    source = transform.apply(true, source0)
    out = registration.register(target, source)
    back = transform.apply(out["matrix"], source)
    err = np.linalg.norm(back - source0, axis=1)
    assert err.max() < 0.03, err.max()
    assert out["rotation_deg"] == pytest.approx(2.06, abs=0.05)
    assert out["after"]["rmse_m"] < out["before"]["rmse_m"]
    assert out["confidence"] == "high"


def test_registration_flags_poor_overlap():
    a, b = scene(20_000, 1), scene(20_000, 2)
    out = registration.register(a, b[b[:, 0] > 411045] + [45, 0, 0], max_distance=2.0)
    assert out["confidence"] != "high"


def test_change_detects_added_removed_and_settlement():
    box = lambda r: np.column_stack(
        [r.uniform(28, 32, 4000), r.uniform(8, 12, 4000), np.full(4000, 6.0)]
    )  # noqa: E731,E501
    ref, new = scene(80_000, 3), scene(80_000, 4, box)
    out = change.compare(ref, new, 0.2)
    added = new[out["class_cmp"] == change.ADDED] - [411000, 5655000, 100]
    inside = (np.abs(added[:, 0] - 30) < 2.1) & (np.abs(added[:, 1] - 10) < 2.1)
    assert inside.sum() >= 3900
    assert (~inside).sum() < 0.01 * len(new)
    back = change.compare(new, ref, 0.2)
    assert back["stats"]["removed_points"] >= 3900
    # A uniform settlement of 5 cm shows up as a signed median.
    sunk = change.compare(ref, scene(80_000, 5) - [0, 0, 0.05], 0.2)
    assert sunk["stats"]["distances"]["median_m"] == pytest.approx(-0.05, abs=0.012)


def test_change_marks_unsurveyed_area_instead_of_calling_it_new():
    ref, new = scene(40_000, 6), scene(40_000, 7)
    ref = ref[ref[:, 0] < 411030]
    out = change.compare(ref, new, 0.3)
    far = new[:, 0] > 411036
    assert (out["class_cmp"][far] == change.NO_REFERENCE).all()
    assert out["stats"]["unrated_ratio_cmp"] > 0.3
    assert any("outside the old survey" in w for w in out["warnings"])


def test_change_warns_about_density_mismatch():
    out = change.compare(scene(80_000, 8), scene(4_000, 9), 0.3)
    assert any("density" in w for w in out["warnings"])
    # Sparse sampling alone must not look like widespread change.
    assert out["stats"]["changed_ratio"] < 0.05


def test_cloud_to_mesh_distances_to_a_unit_cube():
    import trimesh

    cube = trimesh.creation.box((2, 2, 2))
    pts = np.array([[0, 0, 3.0], [0, 0, 0.5], [2, 2, 0], [1, 0, 0]])
    d = change.cloud_to_mesh(np.asarray(cube.vertices), np.asarray(cube.faces), pts)
    assert d == pytest.approx([2, -0.5, np.sqrt(2), 0], abs=1e-9)


def test_polyline_clearance():
    line = np.array([[0, 0, 10], [100, 0, 10.0]])
    pts = np.array([[50, 3, 6], [-3, 0, 14], [120, 0, 10.0]])
    assert measure.points_to_polyline(pts, line) == pytest.approx([5, 5, 20])
    assert measure.points_to_polyline(pts, line[:1])[2] == pytest.approx(120)


def read_pnts(path):
    b = path.read_bytes()
    head = np.frombuffer(b[4:28], "<u4")
    assert b[:4] == b"pnts" and head[1] == len(b)
    fj, fb, bj, bb = (int(v) for v in head[2:])
    ft = json.loads(b[28 : 28 + fj])
    body = b[28 + fj : 28 + fj + fb]
    assert (28 + fj) % 8 == 0 and fb % 8 == 0
    n = ft["POINTS_LENGTH"]
    xyz = np.frombuffer(body, "<f4", n * 3).reshape(-1, 3) + np.array(ft["RTC_CENTER"])
    bt = json.loads(b[28 + fj + fb : 28 + fj + fb + bj]) if bj else {}
    start = 28 + fj + fb + bj
    cls = None
    if "Classification" in bt:
        off = start + bt["Classification"]["byteOffset"]
        cls = np.frombuffer(b[off : off + n], "u1")
    return xyz, cls


def test_tileset_keeps_every_point_once_and_inside_its_box(tmp_path):
    n = 300_000
    xyz = RNG.normal(0, [80, 50, 5], (n, 3))
    cls = (np.arange(n) % 7).astype("u1")
    info = tiles3d.write_pointcloud(
        tmp_path,
        xyz,
        np.eye(4),
        rgb=np.zeros((n, 3), "u1"),
        props={"Classification": cls, "Elevation": xyz[:, 2].astype("f4")},
    )
    ts = json.loads((tmp_path / "tileset.json").read_text())
    seen, classes = [], []

    def walk(t, parent_error):
        assert t["geometricError"] <= parent_error
        pts, c = read_pnts(tmp_path / t["content"]["uri"])
        box = np.array(t["boundingVolume"]["box"])
        half = np.array([box[3], box[7], box[11]])
        assert (np.abs(pts - box[:3]) <= half + 1e-2).all()
        seen.append(pts)
        classes.append(c)
        for k in t.get("children", []):
            walk(k, t["geometricError"])

    walk(ts["root"], ts["geometricError"])
    got = np.vstack(seen)
    assert len(got) == n == info["points"]
    o1, o2 = np.lexsort(got.round(3).T), np.lexsort(xyz.round(3).T)
    assert np.abs(got[o1].mean(0) - xyz[o2].mean(0)).max() < 1e-4
    assert np.bincount(np.concatenate(classes)).tolist() == np.bincount(cls).tolist()


def test_tiler_survives_duplicate_points_and_rejects_empty(tmp_path):
    out = tiles3d.write_pointcloud(tmp_path / "a", np.zeros((90_000, 3)), np.eye(4))
    assert out["points"] == 90_000
    with pytest.raises(ValueError, match="empty"):
        tiles3d.write_pointcloud(tmp_path / "b", np.empty((0, 3)), np.eye(4))


def test_feature_glb_is_valid_and_y_up():
    import io

    import trimesh

    v = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 5.0]])
    f = np.array([[0, 1, 2], [0, 1, 3]])
    data = glb.write_feature_glb(
        v, f, np.array([0, 1]), np.full((2, 4), 200, "u1"), ["a", "ü"], ["A", ""]
    )
    scene_ = trimesh.load(io.BytesIO(data), file_type="glb")
    assert scene_.bounds[1] == pytest.approx([1, 5, 0], abs=1e-6)
    js = json.loads(data[20 : 20 + int(np.frombuffer(data[12:16], "<u4")[0])])
    assert js["extensions"]["EXT_structural_metadata"]["propertyTables"][0]["count"] == 2
