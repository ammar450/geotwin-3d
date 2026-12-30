import os
import uuid

os.environ.setdefault(
    "GEOTWIN_DATABASE_URL", "postgresql+psycopg://geotwin:geotwin@localhost:55432/geotwin_test"
)
# Parallel suites each get their own database, so they never see each other's rows.
if suffix := os.environ.get("GEOTWIN_TEST_DB_SUFFIX"):
    os.environ["GEOTWIN_DATABASE_URL"] += suffix
os.environ["GEOTWIN_ENV"] = "test"
os.environ["GEOTWIN_JOBS_EAGER"] = "true"
os.environ["GEOTWIN_EXAMPLE_PROJECT"] = "false"
os.environ["GEOTWIN_LOGIN_ATTEMPTS_PER_MINUTE"] = "100000"

import pytest  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(__file__))


@pytest.fixture(scope="session")
def database():
    """A fresh database built by the real migrations, not by metadata.create_all."""
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    url = make_url(os.environ["GEOTWIN_DATABASE_URL"])
    assert "test" in url.database, "refusing to recreate a database that is not a test database"
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE IF EXISTS "{url.database}" WITH (FORCE)'))
        c.execute(text(f'CREATE DATABASE "{url.database}"'))
    command.upgrade(Config(os.path.join(ROOT, "alembic.ini")), "head")
    yield
    from geotwin.db import engine

    engine.dispose()


@pytest.fixture(scope="session", autouse=True)
def storage(tmp_path_factory):
    from geotwin.config import get_settings

    get_settings().storage_root = tmp_path_factory.mktemp("storage")


@pytest.fixture
def new_client(database):
    from fastapi.testclient import TestClient

    from geotwin.main import app

    def make():
        return TestClient(app, headers={"X-GeoTwin": "1"})

    return make


@pytest.fixture
def owner(new_client):
    """A signed-in owner of a brand-new organisation, with one project in UTM 33N."""
    c = new_client()
    mail = f"{uuid.uuid4().hex[:10]}@example.com"
    r = c.post(
        "/api/auth/register",
        json={"email": mail, "name": "Owner", "password": "correct horse 1", "organization": "Org"},
    )
    assert r.status_code == 201, r.text
    c.org = c.get("/api/auth/me").json()["organizations"][0]["id"]
    c.email = mail
    p = c.post("/api/projects", json={"org_id": c.org, "name": "Test", "metric_epsg": 25833})
    assert p.status_code == 201, p.text
    c.pid = p.json()["id"]
    c.p = f"/api/projects/{c.pid}"
    return c


@pytest.fixture
def member(owner, new_client):
    """Factory for members of the owner's organisation with a given role."""

    def make(role):
        mail = f"{uuid.uuid4().hex[:10]}@example.com"
        r = owner.post(
            f"/api/orgs/{owner.org}/members",
            json={"email": mail, "name": role, "role": role, "password": "correct horse 2"},
        )
        assert r.status_code == 201, r.text
        c = new_client()
        assert (
            c.post(
                "/api/auth/login", json={"email": mail, "password": "correct horse 2"}
            ).status_code
            == 200
        )
        c.p, c.pid, c.org, c.uid = owner.p, owner.pid, owner.org, r.json()["id"]
        return c

    return make


def upload(c, name, data, expect=201, chunk=1_000_000, **body):
    r = c.post(f"{c.p}/uploads", json={"filename": name, "size_bytes": len(data)})
    assert r.status_code == 201, r.text
    uid = r.json()["id"]
    for i in range(0, len(data), chunk):
        r = c.put(f"{c.p}/uploads/{uid}?offset={i}", content=data[i : i + chunk])
        assert r.status_code == 200, r.text
    r = c.post(f"{c.p}/uploads/{uid}/complete", json=body)
    assert r.status_code == expect, r.text
    return c.get(f"{c.p}/datasets/{r.json()['id']}").json() if expect == 201 else r.json()


def run(c, tool, expect="succeeded", **params):
    """Run an analysis and return its result, whichever way the tool executes."""
    r = c.post(f"{c.p}/analysis/{tool}", json={"params": params})
    assert r.status_code in (200, 202), r.text
    if "result" in r.json():
        return r.json()["result"]
    job = c.get(f"{c.p}/jobs/{r.json()['job']['id']}").json()
    assert job["status"] == expect, job
    return c.get(f"{c.p}/results/{job['result_id']}").json() if expect == "succeeded" else job
