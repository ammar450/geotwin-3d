"""Analysis tools through the API, checked against closed-form answers."""

import json

import numpy as np
import pytest
import samples as S
from conftest import run, upload


@pytest.fixture
def two_dems(owner):
    a = upload(owner, "before.tif", S.dem(lambda x, y: np.full_like(x, 100.0)))
    b = upload(owner, "after.tif", S.dem(lambda x, y: 100 + np.where(x < 50, 2.0, -3.0)))
    return a["id"], b["id"]


def add(c, code, *en, z=0.0, kind="Point", **kw):
    co = S.lonlat(*en, z=z)
    geo = {"type": kind, "coordinates": co[0] if kind == "Point" else co}
    r = c.post(f"{c.p}/assets", json={"code": code, "name": code, "geometry": geo, **kw})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_volume_of_a_cone(owner):
    cone = upload(
        owner,
        "cone.tif",
        S.dem(lambda x, y: 100 + np.maximum(0, 10 * (1 - np.hypot(x - 50, y - 50) / 30)), cell=0.5),
    )
    area = S.polygon((10, 10), (90, 10), (90, 90), (10, 90))
    for base in ("perimeter_plane", "lowest_edge"):
        r = run(owner, "volume", dataset_id=cone["id"], area=area, base=base)
        assert r["values"]["net_m3"] == pytest.approx(np.pi * 900 * 10 / 3, rel=2e-3)
    r = run(owner, "volume", dataset_id=cone["id"], area=area, base="fixed", base_height_m=99)
    assert r["values"]["net_m3"] == pytest.approx(np.pi * 3000 + 6400, rel=2e-3)
    assert any("No survey accuracy" in w for w in r["warnings"])
    assert (
        "base height"
        in run(owner, "volume", expect="failed", dataset_id=cone["id"], area=area, base="fixed")[
            "error"
        ]
    )
    far = S.polygon((900, 900), (950, 900), (950, 950), (900, 950))
    assert (
        "no elevation data"
        in run(
            owner,
            "volume",
            expect="failed",
            dataset_id=cone["id"],
            area=far,
            base="fixed",
            base_height_m=1,
        )["error"]
    )


def test_cut_fill_and_difference_raster(owner, two_dems):
    a, b = two_dems
    r = run(
        owner,
        "cut_fill",
        before_id=a,
        after_id=b,
        area=S.polygon((10, 10), (90, 10), (90, 90), (10, 90)),
    )
    v = r["values"]
    assert v["fill_m3"] == pytest.approx(2 * 40 * 80, rel=1e-3) and v["cut_m3"] == pytest.approx(
        3 * 40 * 80, rel=1e-3
    )
    r = run(owner, "dem_diff", before_id=a, after_id=b, threshold_m=2.5)
    assert r["values"]["fill_m3"] == 0 and r["values"]["cut_m3"] == pytest.approx(15000)
    lon, lat, _ = S.lonlat((50, 50))[0]
    z = 16
    x, y = (
        int((lon + 180) / 360 * 2**z),
        int((1 - np.arcsinh(np.tan(np.radians(lat))) / np.pi) / 2 * 2**z),
    )
    assert len(owner.get(f"{owner.p}/results/{r['id']}/tiles/{z}/{x}/{y}.png").content) > 200
    assert (
        "two different" in run(owner, "dem_diff", expect="failed", before_id=a, after_id=a)["error"]
    )


def test_uncertainty_uses_recorded_accuracy(owner, two_dems):
    s = owner.post(
        f"{owner.p}/surveys", json={"name": "s", "captured_on": "2024-01-01", "accuracy_m": 0.05}
    ).json()["id"]
    for d in two_dems:
        assert owner.patch(f"{owner.p}/datasets/{d}", json={"survey_id": s}).status_code == 200
    v = run(owner, "dem_diff", before_id=two_dems[0], after_id=two_dems[1])["values"]
    assert v["volume_uncertainty_95_m3"] == pytest.approx(
        1.96 * np.sqrt(2) * 0.05 * 10_000, rel=1e-6
    )


def test_profile_on_dem_and_cloud(owner):
    f = lambda x, y: 100 + 0.1 * x  # noqa: E731
    d = upload(owner, "d.tif", S.dem(f))
    c = upload(owner, "c.las", S.las(S.terrain(60_000, f=f, size=100)))
    ll = S.lonlat((5, 50), (95, 50))
    r = run(
        owner,
        "profile",
        dataset_ids=[d["id"], c["id"]],
        line={"type": "LineString", "coordinates": ll},
    )
    assert r["values"]["length_m"] == pytest.approx(90, abs=1e-3)
    dem, cloud = r["series"]["lines"]
    assert np.array(dem["y"]) == pytest.approx(100.5 + 0.1 * np.array(dem["x"]), abs=1e-3)
    ok = np.array([y is not None for y in cloud["y"]])
    got = np.array([y for y in cloud["y"] if y is not None])
    assert ok.mean() > 0.9 and np.abs(got - (100.5 + 0.1 * np.array(cloud["x"])[ok])).max() < 0.06
    csv = owner.get(f"{owner.p}/results/{r['id']}/export?format=csv").text
    assert csv.count("\n") > 100


def test_cross_section(owner):
    c = upload(owner, "c.las", S.las(S.terrain(60_000, f=lambda x, y: 100 + 0.2 * y, size=50)))
    r = run(
        owner,
        "cross_section",
        dataset_id=c["id"],
        thickness_m=1.0,
        line={"type": "LineString", "coordinates": S.lonlat((25, 5), (25, 45))},
    )
    x, z = np.array(r["series"]["lines"][0]["x"]), np.array(r["series"]["lines"][0]["y"])
    assert z == pytest.approx(101 + 0.2 * x, abs=2e-3)
    assert r["values"]["points"] == pytest.approx(60_000 * 40 / 2500, rel=0.15)


def test_dem_from_points_becomes_a_dataset(owner):
    cls = np.r_[np.full(20_000, 2), np.full(20_000, 5)].astype("u1")
    xyz = np.vstack(
        [
            S.terrain(20_000, 1, f=lambda x, y: 100 + 0 * x),
            S.terrain(20_000, 2, f=lambda x, y: 115 + 0 * x),
        ]
    )
    c = upload(owner, "c.las", S.las(xyz, cls=cls))
    r = run(owner, "grid_points", dataset_id=c["id"], cell_m=1, classes=[2])
    d = owner.get(f"{owner.p}/datasets/{r['values']['dataset_id']}").json()
    assert d["status"] == "ready", d["error"]
    assert d["meta"]["max"] == pytest.approx(100, abs=1e-3)  # vegetation was filtered out
    assert d["provenance"][0]["from_sha256"] == c["sha256"] and "volume" in d["capabilities"]


def test_registration_is_reviewed_then_applied(owner):
    from test_geo_surfaces import scene

    from geotwin.geo import transform

    a, b = scene(40_000, 1), scene(40_000, 2)
    m = transform.compose([0.5, -0.4, 0.2], [0, 0, 1.0], 1, b.mean(0).tolist())
    da = upload(owner, "a.las", S.las(a))
    db = upload(owner, "b.las", S.las(transform.apply(m, b)))
    before = run(owner, "cloud_change", before_id=da["id"], after_id=db["id"], threshold_m=0.1)[
        "values"
    ]
    r = run(owner, "register", target_id=da["id"], source_id=db["id"])
    v = r["values"]
    assert (
        v["after"]["rmse_m"] < 0.03
        and v["confidence"] == "high"
        and r["artifacts"]["applies_to"] == db["id"]
    )
    q = owner.post(
        f"{owner.p}/datasets/{db['id']}/georeference",
        json={"transform": v["matrix"], "method": "registration", "quality": v["after"]},
    )
    assert q.status_code == 202, q.text
    after = run(owner, "cloud_change", before_id=da["id"], after_id=db["id"], threshold_m=0.1)[
        "values"
    ]
    assert before["changed_ratio"] > 0.3 and after["changed_ratio"] < 0.02
    inline = run(owner, "cloud_change", before_id=da["id"], after_id=db["id"], align_first=True)[
        "values"
    ]
    assert inline["registration"]["confidence"] == "high"


def test_cloud_to_model(owner):
    ifc = upload(owner, "h.ifc", S.ifc())
    # A surveyed wall face, bulging 3 cm: wall A's face lies at E = 0 and runs north.
    r = np.random.default_rng(0)
    n = 5000
    pts = np.column_stack(
        [np.full(n, S.E0 + 0.03), S.N0 + r.uniform(0.2, 3.8, n), 112 + r.uniform(0.2, 2.8, n)]
    )
    c = upload(owner, "w.las", S.las(pts))
    v = run(owner, "cloud_to_mesh", dataset_id=c["id"], model_id=ifc["id"], tolerance_m=0.05)
    assert abs(v["values"]["median_m"]) == pytest.approx(0.03, abs=0.002)
    assert v["values"]["within_tolerance_ratio"] == 1


def test_clearance_to_cloud(owner):
    ground = upload(owner, "g.las", S.las(S.terrain(40_000, f=lambda x, y: 100 + 0 * x)))
    line = {"type": "LineString", "coordinates": S.lonlat((5, 20), (35, 20), z=106)}
    r = run(owner, "clearance", dataset_id=ground["id"], line=line, required_m=5)
    assert r["values"]["minimum_m"] == pytest.approx(6, abs=0.01) and r["values"]["compliant"]
    r = run(owner, "clearance", dataset_id=ground["id"], line=line, required_m=7)
    assert not r["values"]["compliant"] and r["values"]["violating_points"] > 0
    assert {f["properties"]["role"] for f in r["overlay"]["features"]} == {
        "axis",
        "violation",
        "closest",
    }


def test_spatial_queries(owner):
    ids = [add(owner, f"P{i}", (i * 10, 0), z=100) for i in range(6)]
    area = S.polygon((-1, -1), (21, -1), (21, 1), (-1, 1))
    assert run(owner, "spatial_select", geometry=area)["values"]["count"] == 3
    r = run(owner, "proximity", asset_id=ids[0], distance_m=20.5)
    assert [t["name"] for t in r["table"]] == ["P1", "P2"]
    assert r["table"][0]["distance_m"] == pytest.approx(10, abs=0.005)
    assert r["overlay"]["features"][0]["properties"]["role"] == "buffer"
    r = run(owner, "nearest", asset_id=ids[5], k=2)
    assert [t["name"] for t in r["table"]] == ["P4", "P3"]
    lo, hi = S.lonlat((-1, -5), (11, 5))
    assert run(owner, "bbox_select", bbox=[*lo[:2], *hi[:2]])["values"]["count"] == 2
    assert (
        run(owner, "bbox_select", bbox=[*lo[:2], *hi[:2]], min_height_m=101)["values"]["count"] == 0
    )
    high = add(owner, "H", (0, 3), z=104)
    r = run(owner, "asset_clearance", asset_id=ids[0], other_id=high, required_m=6)
    assert (
        r["values"]["distance_3d_m"] == pytest.approx(5, abs=1e-6) and not r["values"]["compliant"]
    )


def test_nearest_ranks_by_metres_not_degrees(owner):
    ref = {"type": "Point", "coordinates": [13.7, 60.0]}
    for code, dlon, dlat in (("east", 0.0015, 0), ("north", 0, 0.001)):  # ~84 m and ~111 m
        owner.post(
            f"{owner.p}/assets",
            json={
                "code": code,
                "name": code,
                "geometry": {"type": "Point", "coordinates": [13.7 + dlon, 60 + dlat]},
            },
        )
    assert run(owner, "nearest", geometry=ref, k=2)["table"][0]["name"] == "east"


def test_attribute_queries_are_typed_and_injection_proof(owner):
    for i, v in enumerate([5, 50, "text", None]):
        add(owner, f"Q{i}", (i, 0), attributes={"depth": v} if v is not None else {})
    q = lambda **c: run(owner, "attribute_query", conditions=[c])["values"]["count"]  # noqa: E731
    assert q(field="depth", op="gt", value=10) == 1
    assert q(field="depth", op="exists") == 3
    assert q(field="depth", op="ne", value=5) == 1
    assert q(field="code", op="contains", value="q") == 4
    assert q(field="x' OR '1'='1", op="eq", value="a") == 0
    assert q(field="depth", op="eq", value="' OR 1=1 --") == 0
    bad = owner.post(
        f"{owner.p}/analysis/attribute_query",
        json={"params": {"conditions": [{"field": "a", "op": "; DROP", "value": 1}]}},
    )
    assert bad.status_code == 422


def test_connectivity_uses_recorded_links_only(owner):
    a, b, c, d = (add(owner, x, (i, 0)) for i, x in enumerate("ABCD"))
    for s, t in ((a, b), (b, c)):
        owner.post(f"{owner.p}/assets/{s}/relationships", json={"target_id": t})
    r = run(owner, "connectivity", asset_id=a)
    assert [(t["name"], t["depth"]) for t in r["table"]] == [("A", 0), ("B", 1), ("C", 2)]
    assert (
        run(owner, "connectivity", asset_id=c, direction="upstream")["values"]["connected_assets"]
        == 2
    )
    e = owner.post(f"{owner.p}/analysis/connectivity", json={"params": {"asset_id": d}})
    assert e.status_code == 422 and "never inferred" in e.text


def test_unsuitable_requests_are_refused(owner, two_dems):
    u = f"{owner.p}/analysis"
    las = upload(owner, "a.las", S.las(S.terrain(500)))
    assert (
        "does not support"
        in run(
            owner,
            "volume",
            expect="failed",
            dataset_id=las["id"],
            area=S.polygon((0, 0), (9, 0), (9, 9)),
        )["error"]
    )
    assert owner.post(f"{u}/nope", json={"params": {}}).status_code == 404
    assert owner.post(f"{u}/profile", json={"params": {"dataset_ids": []}}).status_code == 422
    assert (
        owner.post(
            f"{u}/profile", json={"params": {"dataset_ids": [las["id"]], "line": {}, "surprise": 1}}
        ).status_code
        == 422
    )
    p = owner.post("/api/projects", json={"org_id": owner.org, "name": "No CRS"}).json()
    r = owner.post(
        f"/api/projects/{p['id']}/analysis/profile",
        json={"params": {"dataset_ids": [las["id"]], "line": {}}},
    )
    assert r.status_code == 422 and "no engineering CRS" in r.text
    listed = {
        t["key"]: t["available"]
        for t in owner.get(f"/api/projects/{p['id']}/analysis/tools").json()
    }
    assert listed["nearest"] and not listed["volume"]


def test_results_are_reproducible_and_finite(owner, two_dems):
    a, b = two_dems
    one, two = (run(owner, "dem_diff", before_id=a, after_id=b) for _ in range(2))
    assert one["values"] == two["values"]
    json.dumps(one, allow_nan=False)
    rep = owner.post(f"{owner.p}/reports", json={"kind": "analysis", "entity_id": one["id"]})
    assert rep.status_code == 201, rep.text
    assert owner.delete(f"{owner.p}/results/{one['id']}").status_code == 204
