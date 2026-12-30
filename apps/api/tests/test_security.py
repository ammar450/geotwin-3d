"""Authentication, roles, tenant isolation and request hardening."""

import re
import uuid

import pytest
import samples as S
from conftest import run, upload

from geotwin.config import get_settings


def signup(c, name="Other"):
    mail = f"{uuid.uuid4().hex[:10]}@example.com"
    r = c.post(
        "/api/auth/register",
        json={"email": mail, "name": name, "password": "correct horse 9", "organization": name},
    )
    assert r.status_code == 201
    return mail


def test_sessions(new_client):
    c = new_client()
    assert c.get("/api/auth/me").status_code == 401
    mail = signup(c)
    cookie = c.post(
        "/api/auth/login", json={"email": mail.upper(), "password": "correct horse 9"}
    ).headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie
    token = c.cookies["geotwin_session"]
    assert c.get("/api/auth/me").json()["email"] == mail
    assert c.post("/api/auth/logout").status_code == 204
    c.cookies.set("geotwin_session", token)
    assert c.get("/api/auth/me").status_code == 401  # really ended, not just forgotten
    from geotwin.db import SessionLocal
    from geotwin.models import AuthSession, User

    with SessionLocal() as db:
        assert token not in str([s.token_hash for s in db.query(AuthSession)])
        assert db.query(User).filter_by(email=mail).one().password_hash.startswith("$argon2id$")


def test_login_failures_look_alike(new_client):
    c = new_client()
    mail = signup(c)
    a = c.post("/api/auth/login", json={"email": mail, "password": "wrong"})
    b = c.post("/api/auth/login", json={"email": "nobody@example.com", "password": "wrong"})
    assert a.status_code == b.status_code == 401 and a.json() == b.json()
    assert (
        c.post(
            "/api/auth/register",
            json={"email": "x@example.com", "name": "x", "password": "short", "organization": "x"},
        ).status_code
        == 422
    )


def test_login_is_rate_limited(new_client, monkeypatch):
    from geotwin.security import limiter

    limiter.reset()
    monkeypatch.setattr(get_settings(), "login_attempts_per_minute", 3)
    c = new_client()
    codes = [
        c.post("/api/auth/login", json={"email": "v@example.com", "password": "x"}).status_code
        for _ in range(5)
    ]
    limiter.reset()
    assert codes[:3] == [401] * 3 and 429 in codes[3:]


def test_csrf_header_is_required(owner):
    r = owner.post(
        "/api/projects", json={"org_id": owner.org, "name": "x"}, headers={"X-GeoTwin": ""}
    )
    assert r.status_code == 403


ROLE_CASES = [
    ("viewer", "post", "/assets", {"code": "n", "name": "n"}, 403),
    ("viewer", "post", "/bookmarks", {"name": "b", "camera": {}}, 403),
    ("viewer", "post", "/reports", {"kind": "inventory"}, 403),
    ("viewer", "post", "/analysis/profile", {"params": {}}, 403),
    ("inspector", "post", "/assets", {"code": "n", "name": "n"}, 403),
    ("inspector", "post", "/uploads", {"filename": "a.las", "size_bytes": 5}, 403),
    ("inspector", "post", "/bookmarks", {"name": "b", "camera": {}}, 201),
    ("editor", "post", "/assets", {"code": "n", "name": "n"}, 201),
    ("editor", "patch", "", {"name": "n"}, 403),
    ("editor", "delete", "", None, 403),
    ("admin", "patch", "", {"name": "n"}, 200),
]


def test_role_matrix(owner, member):
    who = {}
    for role, method, path, body, want in ROLE_CASES:
        c = who.setdefault(role, None) or member(role)
        who[role] = c
        r = c.request(method, owner.p + path, json=body)
        assert r.status_code == want, (role, method, path, r.text)
    assert who["viewer"].get(f"{owner.p}/assets").status_code == 200


def test_every_project_route_rejects_strangers_and_guests(owner, new_client):
    """Generated from the route table, so a new endpoint cannot be forgotten."""
    from geotwin.main import app

    stranger, guest = new_client(), new_client()
    signup(stranger)
    checked = 0
    for path, methods in app.openapi()["paths"].items():
        if not path.startswith("/api/projects/{pid}"):
            continue
        url = path.replace("{pid}", owner.pid)
        for p in re.findall(r"{(\w+)}", url):
            url = url.replace(
                f"{{{p}}}", "1" if p in ("number", "z", "x", "y") else str(uuid.uuid4())
            )
        for m in methods:
            a, b = stranger.request(m, url), guest.request(m, url)
            # 422 means parameters were checked first; no project data is involved then.
            assert a.status_code in (404, 422), (m, path, a.status_code)
            assert b.status_code in (401, 422), (m, path, b.status_code)
            assert "Test" not in a.text
            checked += 1
    assert checked > 70


def test_ids_from_other_tenants_are_useless(owner, new_client):
    d = upload(owner, "a.las", S.las(S.terrain(500)))
    a = owner.post(
        f"{owner.p}/assets",
        json={
            "code": "S",
            "name": "secret",
            "geometry": {"type": "Point", "coordinates": [13.7, 51.0]},
        },
    ).json()
    res = run(owner, "nearest", geometry={"type": "Point", "coordinates": [13.7, 51.0]})
    owner.post(
        f"{owner.p}/attachments?entity_type=asset&entity_id={a['id']}",
        files={"file": ("p.jpg", S.photo())},
    )
    x = new_client()
    signup(x)
    org = x.get("/api/auth/me").json()["organizations"][0]["id"]
    p = x.post("/api/projects", json={"org_id": org, "name": "Mine", "metric_epsg": 25833}).json()[
        "id"
    ]
    mine = f"/api/projects/{p}"
    for url in (
        f"/datasets/{d['id']}",
        f"/datasets/{d['id']}/v1/files/tiles/tileset.json",
        f"/datasets/{d['id']}/download",
        f"/assets/{a['id']}",
        f"/assets/{a['id']}/history",
        f"/results/{res['id']}",
        f"/results/{res['id']}/export",
    ):
        r = x.get(mine + url)
        assert r.status_code == 404 and "secret" not in r.text, url
    assert x.get(f"{mine}/attachments?entity_type=asset&entity_id={a['id']}").json() == []
    for body in ({"parent_id": a["id"]}, {"dataset_id": d["id"]}):
        assert x.post(f"{mine}/assets", json={"code": "z", "name": "z", **body}).status_code == 422
    assert (
        x.post(f"{mine}/inspections", json={"asset_id": a["id"], "title": "t"}).status_code == 422
    )
    uid = owner.get("/api/auth/me").json()["id"]
    mineasset = x.post(f"{mine}/assets", json={"code": "m", "name": "m"}).json()["id"]
    assert (
        x.post(
            f"{mine}/tasks", json={"asset_id": mineasset, "title": "t", "assignee_id": uid}
        ).status_code
        == 422
    )
    for tool, params in (
        ("nearest", {"asset_id": a["id"]}),
        ("connectivity", {"asset_id": a["id"]}),
        ("spatial_select", {"dataset_id": d["id"], "geometry": S.polygon((0, 0), (9, 0), (9, 9))}),
    ):
        r = x.post(f"{mine}/analysis/{tool}", json={"params": params})
        assert r.status_code == 422 and "secret" not in r.text
    assert x.get(f"/api/orgs/{owner.org}/members").status_code == 404
    assert (
        x.post("/api/projects", json={"org_id": owner.org, "name": "intruder"}).status_code == 404
    )
    assert [q["name"] for q in x.get("/api/projects").json()] == ["Mine"]


def test_restricted_projects_need_a_grant(owner, member):
    v = member("viewer")
    owner.patch(owner.p, json={"restricted": True})
    assert v.get(owner.p).status_code == 404 and v.get("/api/projects").json() == []
    assert owner.put(f"{owner.p}/members/{v.uid}", json={"role": "editor"}).status_code == 200
    assert v.get(owner.p).json()["role"] == "editor"
    assert owner.delete(f"{owner.p}/members/{v.uid}").status_code == 204
    assert v.get(owner.p).status_code == 404


def test_roles_cannot_be_escalated(owner, member):
    admin, editor = member("admin"), member("editor")
    me = owner.get("/api/auth/me").json()["id"]
    u = f"/api/orgs/{owner.org}/members"
    assert admin.patch(f"{u}/{admin.uid}", json={"role": "owner"}).status_code == 403
    assert admin.delete(f"{u}/{me}").status_code == 403
    assert editor.patch(f"{u}/{editor.uid}", json={"role": "admin"}).status_code == 403
    assert owner.patch(f"{u}/{me}", json={"role": "viewer"}).status_code == 409  # last owner
    assert admin.delete(f"{u}/{editor.uid}").status_code == 204
    assert editor.get(owner.p).status_code == 404


@pytest.mark.parametrize(
    "path",
    [
        "../../../raw/a.las",
        "..%2f..%2fraw%2fa.las",
        "%2e%2e/%2e%2e/raw/a.las",
        "/etc/passwd",
        "tiles/../../../x",
        "a%00b",
    ],
)
def test_path_traversal(owner, path):
    d = upload(owner, "a.las", S.las(S.terrain(300)))
    r = owner.get(f"{owner.p}/datasets/{d['id']}/v1/files/{path}")
    assert r.status_code == 404 and b"LASF" not in r.content


def test_limits(owner, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "max_upload_bytes", 1000)
    assert (
        owner.post(f"{owner.p}/uploads", json={"filename": "a.las", "size_bytes": 1001}).status_code
        == 413
    )
    monkeypatch.setattr(s, "max_chunk_bytes", 10)
    u = owner.post(f"{owner.p}/uploads", json={"filename": "a.las", "size_bytes": 900}).json()["id"]
    assert owner.put(f"{owner.p}/uploads/{u}?offset=0", content=b"x" * 11).status_code == 413
    monkeypatch.setattr(s, "max_attachment_bytes", 100)
    a = owner.post(f"{owner.p}/assets", json={"code": "a", "name": "a"}).json()["id"]
    assert (
        owner.post(
            f"{owner.p}/attachments?entity_type=asset&entity_id={a}",
            files={"file": ("p.jpg", S.photo())},
        ).status_code
        == 413
    )
    monkeypatch.setattr(s, "max_points", 100)
    monkeypatch.setattr(s, "max_upload_bytes", 10**9)
    monkeypatch.setattr(s, "max_chunk_bytes", 10**8)
    assert "configured limit" in upload(owner, "a.las", S.las(S.terrain(200)))["error"]


def test_headers_health_and_metrics(owner):
    r = owner.get("/api/health/live", headers={"X-Request-ID": "abc"})
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-request-id"] == "abc"
    assert "default-src 'none'" in r.headers["content-security-policy"]
    ready = owner.get("/api/health/ready").json()["checks"]
    assert ready["database"] == "ok" and ready["storage"] == "ok"
    assert "geotwin_requests_total" in owner.get("/metrics").text


def test_migrations_match_models_and_reverse(database):
    import os

    from alembic import command
    from alembic.config import Config
    from conftest import ROOT

    cfg = Config(os.path.join(ROOT, "alembic.ini"))
    command.check(cfg)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
