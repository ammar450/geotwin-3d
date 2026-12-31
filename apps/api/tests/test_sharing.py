"""OGC API Features, access keys, invitation and password links, project overview, KMZ."""

import json
import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
import samples as S
from conftest import upload

BASE = "/api/ogc"
POINT = {"type": "Point", "coordinates": [13.7337, 51.0531, 110.6]}


def asset(c, code, **kw):
    r = c.post(f"{c.p}/assets", json={"code": code, "name": code, "geometry": POINT, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def key(c, **kw):
    r = c.post(f"{c.p}/access-keys", json={"name": "QGIS", **kw})
    assert r.status_code == 201, r.text
    return r.json()


def test_ogc_features_with_a_key(owner, new_client):
    asset(owner, "A-1", attributes={"material": "steel", "name": "inner"}, condition="poor")
    lines = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"n": i, "tags": {"a": 1}},
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[13 + i, 51, 5], [13.5 + i, 51, 6]],
                },
            }
            for i in range(3)
        ],
    }
    d = upload(owner, "lines.geojson", json.dumps(lines).encode())
    assert d["status"] == "ready", d["error"]
    k = key(owner)
    gis = new_client()  # no cookie: only the key, sent the way QGIS sends it
    gis.headers.pop("X-GeoTwin")
    gis.auth = ("anything", k["key"])
    base = f"{BASE}/{owner.pid}"

    land = gis.get(base).json()
    links = {x["rel"]: x["href"] for x in land["links"]}
    assert {"self", "service-desc", "conformance", "data"} <= set(links)
    assert any("conf/geojson" in x for x in gis.get(links["conformance"]).json()["conformsTo"])
    cols = {c["id"]: c for c in gis.get(links["data"]).json()["collections"]}
    assert set(cols) == {"assets", "defects", d["id"]}
    assert cols["assets"]["extent"]["spatial"]["bbox"][0] == pytest.approx([13.7337, 51.0531] * 2)
    assert "extent" not in cols["defects"]

    r = gis.get(f"{base}/collections/assets/items")
    assert r.headers["content-type"].startswith("application/geo+json")
    f = r.json()["features"][0]
    # The height belongs to the vertical datum of the project, so it is no third coordinate.
    assert f["geometry"]["coordinates"] == pytest.approx([13.7337, 51.0531])
    assert f["properties"]["height_m"] == 110.6 and f["properties"]["material"] == "steel"
    assert f["properties"]["name"] == "A-1" and f["properties"]["attribute_name"] == "inner"
    one = gis.get(f"{base}/collections/assets/items/{f['id']}").json()
    assert one["id"] == f["id"] and one["links"]

    # Paging through every feature exactly once by following the links.
    url, seen = f"{base}/collections/{d['id']}/items?limit=2", []
    while url:
        page = gis.get(url).json()
        assert page["numberMatched"] == 3 and page["numberReturned"] == len(page["features"])
        seen += [x["properties"]["n"] for x in page["features"]]
        url = next((x["href"] for x in page["links"] if x["rel"] == "next"), None)
    assert seen == [0, 1, 2]
    items = f"{base}/collections/{d['id']}/items"
    assert gis.get(f"{items}?bbox=14.1,50,14.2,52").json()["numberMatched"] == 1
    assert gis.get(f"{items}?bbox=170,50,-170,52").json()["numberMatched"] == 0  # date line
    assert gis.get(f"{items}?bbox=14.9,50,-170,52").json()["numberMatched"] == 1
    for bad in ("bbox=1,2,3", "bbox=a,b,c,d", "bbox=0,80,1,20", "limit=0", "limit=x", "lmit=5"):
        assert gis.get(f"{items}?{bad}").status_code == 400, bad
    assert gis.get(f"{base}/collections/{uuid.uuid4()}").status_code == 404
    assert gis.get(f"{base}/collections/nonsense/items").status_code == 404
    assert gis.get(f"{items}/nonsense").status_code == 404


def test_keys_open_one_project_for_reading_only(owner, member, new_client):
    asset(owner, "SECRET-1")
    k = key(owner)
    gis = new_client()
    base = f"{BASE}/{owner.pid}"
    r = gis.get(base)
    assert r.status_code == 401 and r.headers["www-authenticate"].startswith("Basic")
    for wrong in ("gtk_wrong", "", k["key"][:-1]):
        assert gis.get(base, auth=("x", wrong)).status_code == 401
    assert gis.get(base, headers={"Authorization": "Basic %%%"}).status_code == 401
    bearer = {"Authorization": f"Bearer {k['key']}"}
    assert gis.get(base, headers=bearer).status_code == 200
    # Nothing but the OGC service takes a key, and it knows one project only.
    assert gis.get(f"{owner.p}/assets", headers=bearer).status_code == 401
    assert gis.post(f"{owner.p}/assets", headers=bearer, json={}).status_code == 401
    other = owner.post("/api/projects", json={"org_id": owner.org, "name": "Other"}).json()["id"]
    assert gis.get(f"{BASE}/{other}", headers=bearer).status_code == 404
    listed = owner.get(f"{owner.p}/access-keys").json()
    assert listed[0]["last_used_at"] and k["key"] not in json.dumps(listed)

    from geotwin.db import SessionLocal
    from geotwin.models import AccessKey

    with SessionLocal() as db:
        row = db.get(AccessKey, uuid.UUID(k["id"]))
        assert row.token_hash not in k["key"] and len(row.token_hash) == 64
        row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        db.commit()
    assert gis.get(base, headers=bearer).status_code == 401

    viewer = member("viewer")
    mine = viewer.post(f"{owner.p}/access-keys", json={"name": "mine"}).json()
    assert [x["name"] for x in viewer.get(f"{owner.p}/access-keys").json()] == ["mine"]
    assert viewer.delete(f"{owner.p}/access-keys/{k['id']}").status_code == 404
    theirs = {"Authorization": f"Bearer {mine['key']}"}
    assert gis.get(base, headers=theirs).status_code == 200
    me = viewer.get("/api/auth/me").json()["id"]
    owner.delete(f"/api/orgs/{owner.org}/members/{me}")
    assert gis.get(base, headers=theirs).status_code == 404  # ends with the membership
    assert owner.delete(f"{owner.p}/access-keys/{mine['id']}").status_code == 204
    assert gis.get(base, headers=theirs).status_code == 401


def test_ogc_rejects_strangers_with_a_session(owner, new_client):
    stranger = new_client()
    mail = f"{uuid.uuid4().hex[:10]}@example.com"
    stranger.post(
        "/api/auth/register",
        json={"email": mail, "name": "S", "password": "correct horse 9", "organization": "S"},
    )
    for path in ("", "/conformance", "/collections", "/collections/assets/items"):
        assert stranger.get(f"{BASE}/{owner.pid}{path}").status_code == 404
        assert owner.get(f"{BASE}/{owner.pid}{path}").status_code == 200


def test_invitation(owner, member, new_client):
    mail = f"{uuid.uuid4().hex[:10]}@example.com"
    url = f"/api/orgs/{owner.org}/invitations"
    body = {"email": mail, "name": "New Person", "role": "editor"}
    assert member("editor").post(url, json=body).status_code == 403
    admin = member("admin")
    assert admin.post(url, json=body | {"role": "owner"}).status_code == 403
    old = admin.post(url, json=body).json()["token"]
    token = admin.post(url, json=body).json()["token"]
    c = new_client()
    assert c.post("/api/auth/link", json={"token": old}).status_code == 404  # replaced
    info = c.post("/api/auth/link", json={"token": token}).json()
    assert info == {
        "kind": "invitation",
        "email": mail,
        "name": "New Person",
        "organization": "Org",
    }
    use = {"token": token, "password": "a brand new one"}
    assert c.post("/api/auth/link/use", json=use | {"password": "short"}).status_code == 422
    assert c.post("/api/auth/link/use", json=use).status_code == 200
    assert c.get("/api/auth/me").json()["organizations"][0]["role"] == "editor"
    assert new_client().post("/api/auth/link/use", json=use).status_code == 404  # works once
    assert admin.post(url, json=body).status_code == 409

    body["email"] = f"{uuid.uuid4().hex[:10]}@example.com"
    token = admin.post(url, json=body).json()["token"]
    me = admin.get("/api/auth/me").json()["id"]
    owner.patch(f"/api/orgs/{owner.org}/members/{me}", json={"role": "viewer"})
    r = c.post("/api/auth/link/use", json={"token": token, "password": "a brand new one"})
    assert r.status_code == 404  # the sender is no administrator any more


def test_password_link_and_change(owner, member, new_client):
    person, admin = member("inspector"), member("admin")
    me = person.get("/api/auth/me").json()
    boss = owner.get("/api/auth/me").json()["id"]
    url = f"/api/orgs/{owner.org}/members/{{}}/password-link"
    assert person.post(url.format(boss)).status_code == 403
    assert admin.post(url.format(boss)).status_code == 403  # a higher role
    token = admin.post(url.format(me["id"])).json()["token"]
    c = new_client()
    assert c.post("/api/auth/link", json={"token": token}).json()["kind"] == "password"
    use = {"token": token, "password": "changed by link"}
    assert c.post("/api/auth/link/use", json=use).status_code == 200
    assert person.get("/api/auth/me").status_code == 401  # old sessions end
    login = {"email": me["email"], "password": "correct horse 2"}
    assert new_client().post("/api/auth/login", json=login).status_code == 401

    new = {"current": "wrong", "password": "changed by hand"}
    assert c.post("/api/auth/password", json=new).status_code == 403
    assert c.post("/api/auth/password", json=new | {"current": use["password"]}).status_code == 204
    assert c.get("/api/auth/me").status_code == 200
    login["password"] = "changed by hand"
    assert new_client().post("/api/auth/login", json=login).status_code == 200


def test_password_link_cannot_reach_another_organization(owner, new_client):
    """An administrator who adds someone must not be able to take over their account."""
    victim = new_client()
    mail = f"{uuid.uuid4().hex[:10]}@example.com"
    victim.post(
        "/api/auth/register",
        json={"email": mail, "name": "V", "password": "correct horse 9", "organization": "V"},
    )
    v = victim.get("/api/auth/me").json()["id"]
    url = f"/api/orgs/{owner.org}/members/{v}/password-link"
    assert owner.post(url).status_code == 404
    owner.post(f"/api/orgs/{owner.org}/members", json={"email": mail, "name": "V"})
    assert owner.post(url).status_code == 409


def test_overview_counts(owner):
    past = (date.today() - timedelta(days=3)).isoformat()
    a = asset(owner, "O-1", condition="poor", next_inspection_on=past)
    asset(owner, "O-2", condition="good")
    ds = {"asset_id": a["id"], "title": "Crack", "severity": "critical"}
    assert owner.post(f"{owner.p}/defects", json=ds).status_code == 201
    owner.post(f"{owner.p}/defects", json=ds | {"title": "Dirt", "severity": "low"})
    t = {"asset_id": a["id"], "title": "Repair", "due_on": past}
    assert owner.post(f"{owner.p}/tasks", json=t).status_code == 201
    o = owner.get(f"{owner.p}/overview").json()
    assert o["conditions"] == {"poor": 1, "good": 1}
    assert o["defects"] == {"critical": 1, "low": 1}
    assert o["overdue_inspections"] == 1 and o["overdue_tasks"] == 1
    assert [x["title"] for x in o["next"]["defects"]] == ["Crack"]
    assert o["next"]["tasks"][0]["asset_name"] == "O-1"
    assert o["next"]["inspections"][0]["asset_id"] == a["id"]


KML = (
    b'<?xml version="1.0"?><kml xmlns="http://www.opengis.net/kml/2.2"><Document><Placemark>'
    b"<name>%s</name><Point><coordinates>13.7,51.05,5</coordinates></Point></Placemark></Document></kml>"
)


def test_kmz(owner):
    files = {"files/other.kml": KML % b"wrong", "doc.kml": KML % b"right", "files/a.png": b"x"}
    d = upload(owner, "k.kmz", S.zipped(files))
    assert d["status"] == "ready" and d["format"] == "kmz", d["error"]
    f = owner.get(f"{owner.p}/datasets/{d['id']}/features").json()["features"]
    assert [x["properties"]["name"] for x in f] == ["right"]
    assert upload(owner, "e.kmz", S.zipped({"a.txt": b"x"}))["status"] == "failed"
    bad = b'<!DOCTYPE x [<!ENTITY a "b">]>' + KML % b"x"
    d = upload(owner, "x.kmz", S.zipped({"doc.kml": bad}))
    assert d["status"] == "failed" and "entity" in d["error"]
