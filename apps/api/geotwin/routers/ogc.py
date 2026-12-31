"""OGC API Features (Part 1, Core and GeoJSON): read-only access for QGIS, ArcGIS and scripts."""

import base64
import binascii
import json
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import Field
from sqlalchemy import func, or_, select

from ..audit import audit
from ..geometry import from_db
from ..models import AccessKey, Asset, AssetType, Dataset, Defect, Feature, User
from ..security import (
    COOKIE,
    Access,
    Db,
    Viewer,
    client_ip,
    current_user,
    digest,
    limiter,
    new_token,
    project_access,
    rank,
)
from .accounts import Body

keys = APIRouter(prefix="/projects/{pid}/access-keys")
router = APIRouter(prefix="/ogc/{pid}")
CRS84 = "http://www.opengis.net/def/crs/OGC/1.3/CRS84"
CONFORMS = [
    "http://www.opengis.net/spec/ogcapi-features-1/1.0/conf/core",
    "http://www.opengis.net/spec/ogcapi-features-1/1.0/conf/geojson",
]
GEOJSON = "application/geo+json"
PREFIX = "gtk_"


# --- Access keys ---------------------------------------------------------------------------------


class KeyIn(Body):
    name: str = Field(min_length=1, max_length=100)
    days: int = Field(default=365, ge=1, le=1095)


def _key(k: AccessKey, person: str) -> dict[str, Any]:
    return {
        "id": k.id,
        "name": k.name,
        "person": person,
        "expires_at": k.expires_at,
        "last_used_at": k.last_used_at,
        "created_at": k.created_at,
    }


@keys.get("")
def list_keys(a: Viewer, db: Db) -> list[dict[str, Any]]:
    """Your own keys. Administrators see everybody's."""
    where = [AccessKey.project_id == a.project.id]
    if rank(a.role) < rank("admin"):
        where.append(AccessKey.user_id == a.user.id)
    rows = db.execute(
        select(AccessKey, User.name)
        .join(User, User.id == AccessKey.user_id)
        .where(*where)
        .order_by(AccessKey.created_at.desc())
    )
    return [_key(k, n) for k, n in rows]


@keys.post("", status_code=201)
def create_key(a: Viewer, body: KeyIn, db: Db) -> dict[str, Any]:
    token = PREFIX + new_token()
    k = AccessKey(
        project_id=a.project.id,
        user_id=a.user.id,
        name=body.name,
        token_hash=digest(token),
        expires_at=datetime.now(UTC) + timedelta(days=body.days),
    )
    db.add(k)
    db.flush()
    audit(db, a.user, "create", "access_key", k.id, a.project, name=k.name)
    db.commit()
    # The only time the key itself is shown. Just its hash is stored.
    return _key(k, a.user.name) | {"key": token}


@keys.delete("/{kid}", status_code=204)
def delete_key(a: Viewer, kid: uuid.UUID, db: Db) -> None:
    k = db.get(AccessKey, kid)
    mine = k is not None and (k.user_id == a.user.id or rank(a.role) >= rank("admin"))
    if k is None or k.project_id != a.project.id or not mine:
        raise HTTPException(404, "Access key not found")
    audit(db, a.user, "delete", "access_key", k.id, a.project, name=k.name)
    db.delete(k)
    db.commit()


def _sent_key(request: Request) -> str | None:
    """From `Bearer <key>`, or from Basic with the key as password, which GIS programs offer."""
    scheme, _, value = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() == "bearer":
        return value.strip()
    if scheme.lower() == "basic":
        try:
            return base64.b64decode(value, validate=True).decode().partition(":")[2]
        except (binascii.Error, UnicodeDecodeError):
            return ""
    return None


def reader(pid: uuid.UUID, request: Request, db: Db) -> Access:
    """A key acts for its owner in one project, so it ends when the owner loses access."""
    sent = _sent_key(request)
    if sent is None and request.cookies.get(COOKIE):
        return project_access("viewer")(pid, db, current_user(request, db))
    login = {"WWW-Authenticate": 'Basic realm="GeoTwin 3D access key"'}
    if not sent:
        raise HTTPException(401, "Send an access key of this project as the password", login)
    now = datetime.now(UTC)
    row = db.execute(
        select(AccessKey, User)
        .join(User, User.id == AccessKey.user_id)
        .where(AccessKey.token_hash == digest(sent), AccessKey.expires_at > now, User.is_active)
    ).one_or_none()
    if row is None:
        if not limiter.hit(f"key:{client_ip(request)}", 60):
            raise HTTPException(429, "Too many attempts. Wait a minute and try again.")
        raise HTTPException(401, "The access key is wrong or has expired", login)
    k, user = row
    if k.project_id != pid:
        raise HTTPException(404, "Project not found")
    access = project_access("viewer")(pid, db, user)
    if k.last_used_at is None or now - k.last_used_at > timedelta(minutes=5):
        k.last_used_at = now
        db.commit()
    return access


Reader = Annotated[Access, Depends(reader)]


# --- The service ---------------------------------------------------------------------------------


def _base(request: Request) -> str:
    return f"{request.url.scheme}://{request.url.netloc}/api/ogc/{request.path_params['pid']}"


def _link(href: str, rel: str, title: str, kind: str = "application/json") -> dict[str, str]:
    return {"href": href, "rel": rel, "type": kind, "title": title}


def _only(request: Request, *known: str) -> None:
    """The standard wants a 400 for unknown parameters, so typing errors do not pass unseen."""
    unknown = sorted(set(request.query_params) - set(known))
    if unknown:
        raise HTTPException(400, f"Unknown parameter: {', '.join(unknown)}")


@router.get("")
def landing(a: Reader, request: Request) -> dict[str, Any]:
    _only(request, "f")
    base = _base(request)
    root = base.split("/api/ogc/")[0]
    return {
        "title": a.project.name,
        "description": a.project.description,
        "links": [
            _link(base, "self", "This document"),
            _link(
                f"{root}/api/openapi.json",
                "service-desc",
                "API definition",
                "application/vnd.oai.openapi+json;version=3.1",
            ),
            _link(f"{root}/api/docs", "service-doc", "API documentation", "text/html"),
            _link(f"{base}/conformance", "conformance", "Supported parts of the standard"),
            _link(f"{base}/collections", "data", "Layers"),
        ],
    }


@router.get("/conformance")
def conformance(a: Reader, request: Request) -> dict[str, Any]:
    _only(request, "f")
    return {"conformsTo": CONFORMS}


def _vector(db: Db, a: Access, cid: str) -> Dataset | None:
    try:
        ds = db.get(Dataset, uuid.UUID(cid))
    except ValueError:
        return None
    ok = ds is not None and ds.project_id == a.project.id and ds.kind == "vector"
    return ds if ok and ds is not None and ds.status == "ready" else None


def _source(db: Db, a: Access, cid: str) -> tuple[Any, list[Any], str, str, str]:
    """Model, conditions, title, description and credit of a collection."""
    pid = a.project.id
    if cid == "assets":
        return Asset, [Asset.project_id == pid], "Assets", "Asset register", ""
    if cid == "defects":
        return Defect, [Defect.project_id == pid], "Defects", "Defects from inspections", ""
    ds = _vector(db, a, cid)
    if ds is None:
        raise HTTPException(404, "Collection not found")
    where = [Feature.dataset_id == ds.id, Feature.version == ds.current_version]
    return Feature, where, ds.name, "Imported vector data", ds.attribution or ""


def _collection(db: Db, a: Access, cid: str, base: str) -> dict[str, Any]:
    model, where, title, text, credit = _source(db, a, cid)
    box = func.ST_Extent(model.geom)
    w, s, e, n = db.execute(
        select(func.ST_XMin(box), func.ST_YMin(box), func.ST_XMax(box), func.ST_YMax(box)).where(
            *where
        )
    ).one()
    url = f"{base}/collections/{cid}"
    height = (
        f"Points carry their height in metres as height_m. Vertical datum: "
        f"{a.project.vertical_datum}."
    )
    out: dict[str, Any] = {
        "id": cid,
        "title": title,
        "description": f"{text}. {height}",
        "itemType": "feature",
        "crs": [CRS84],
        "links": [
            _link(url, "self", title),
            _link(f"{url}/items", "items", title, GEOJSON),
        ],
    }
    if credit:
        out["attribution"] = credit
    if w is not None:
        out["extent"] = {"spatial": {"bbox": [[w, s, e, n]], "crs": CRS84}}
    return out


@router.get("/collections")
def collections(a: Reader, request: Request, db: Db) -> dict[str, Any]:
    _only(request, "f")
    base = _base(request)
    rows = db.scalars(
        select(Dataset.id)
        .where(
            Dataset.project_id == a.project.id, Dataset.kind == "vector", Dataset.status == "ready"
        )
        .order_by(Dataset.name)
    )
    ids = ["assets", "defects", *(str(i) for i in rows)]
    return {
        "links": [_link(f"{base}/collections", "self", "Layers")],
        "collections": [_collection(db, a, i, base) for i in ids],
    }


@router.get("/collections/{cid}")
def collection(a: Reader, cid: str, request: Request, db: Db) -> dict[str, Any]:
    _only(request, "f")
    return _collection(db, a, cid, _base(request))


def _flat(own: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    """Attribute tables of GIS programs are flat. Own columns win over fields of the same name."""
    out = {k: v.isoformat() if isinstance(v, (date, datetime)) else v for k, v in own.items()}
    for k, v in extra.items():
        name = f"attribute_{k}" if k in out else k
        out[name] = json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v
    return out


def _level(c: Any) -> Any:
    if c and isinstance(c[0], (int, float)):
        return list(c[:2])
    return [_level(x) for x in c]


def _geometry(g: dict[str, Any] | None) -> tuple[dict[str, Any] | None, dict[str, float]]:
    """In this standard a third coordinate means a height above the ellipsoid. Ours refer to the
    project's vertical datum, so they are sent as a named value and never as a coordinate."""
    if g is None:
        return None, {}
    if g["type"] == "GeometryCollection":
        return {"type": g["type"], "geometries": [_geometry(x)[0] for x in g["coordinates"]]}, {}
    c = g["coordinates"]
    height = {"height_m": round(c[2], 4)} if g["type"] == "Point" and len(c) > 2 else {}
    return {"type": g["type"], "coordinates": _level(c)}, height


def _items(db: Db, model: Any, rows: list[Any]) -> list[dict[str, Any]]:
    kinds: dict[Any, str] = {}
    codes: dict[Any, str] = {}
    if model is Asset:
        ids = {x.type_id for x in rows if x.type_id}
        kinds = dict(
            db.execute(select(AssetType.id, AssetType.name).where(AssetType.id.in_(ids)))
            .tuples()
            .all()
        )
    if model is Defect:
        ids = {x.asset_id for x in rows}
        codes = dict(
            db.execute(select(Asset.id, Asset.code).where(Asset.id.in_(ids))).tuples().all()
        )
    out = []
    for x in rows:
        geometry, height = _geometry(from_db(x.geom))
        if model is Asset:
            own = {
                "code": x.code,
                "name": x.name,
                "description": x.description,
                "type": kinds.get(x.type_id),
                "condition": x.condition,
                "criticality": x.criticality,
                "maintenance_status": x.maintenance_status,
                "next_inspection_on": x.next_inspection_on,
                "updated_at": x.updated_at,
            }
            extra = x.attributes
        elif model is Defect:
            own = {
                "title": x.title,
                "asset": codes.get(x.asset_id),
                "classification": x.classification,
                "severity": x.severity,
                "status": x.status,
                "description": x.description,
                "created_at": x.created_at,
            }
            extra = x.dimensions
        else:
            own, extra = {"name": x.name}, x.props
        out.append(
            {
                "type": "Feature",
                "id": str(x.id),
                "geometry": geometry,
                "properties": _flat(own | height, extra),
            }
        )
    return out


def _boxes(bbox: str) -> list[Any]:
    try:
        v = [float(x) for x in bbox.split(",")]
    except ValueError as error:
        raise HTTPException(400, "bbox needs numbers: west,south,east,north") from error
    if len(v) == 6:
        v = [v[0], v[1], v[3], v[4]]
    ok = len(v) == 4 and all(-180 <= x <= 180 for x in v[::2]) and -90 <= v[1] <= v[3] <= 90
    if not ok:
        raise HTTPException(400, "bbox must be west,south,east,north in degrees")
    w, s, e, n = v
    # West of the date line to east of it.
    parts = [(w, e)] if w <= e else [(w, 180.0), (-180.0, e)]
    return [func.ST_MakeEnvelope(x0, s, x1, n, 4326) for x0, x1 in parts]


@router.get("/collections/{cid}/items")
def items(
    a: Reader,
    cid: str,
    request: Request,
    db: Db,
    bbox: str | None = None,
    limit: Annotated[int, Query(ge=1)] = 1000,
    offset: Annotated[int, Query(ge=0)] = 0,
    datetime: Annotated[
        str | None, Query(description="Accepted. These layers have no time of their own.")
    ] = None,
) -> JSONResponse:
    _only(request, "f", "bbox", "limit", "offset", "datetime")
    model, where, title, _, _ = _source(db, a, cid)
    limit = min(limit, 10_000)
    if bbox:
        where.append(or_(*(func.ST_Intersects(model.geom, box) for box in _boxes(bbox))))
    total = db.scalar(select(func.count()).select_from(model).where(*where)) or 0
    order = (Feature.fid, Feature.id) if model is Feature else (model.created_at, model.id)
    rows = list(
        db.scalars(select(model).where(*where).order_by(*order).limit(limit).offset(offset))
    )
    here = request.url.replace(scheme=request.url.scheme, netloc=request.url.netloc)
    links = [_link(str(here), "self", title, GEOJSON)]
    if offset + len(rows) < total and rows:
        more = here.include_query_params(limit=limit, offset=offset + limit)
        links.append(_link(str(more), "next", "Next page", GEOJSON))
    if offset:
        less = here.include_query_params(limit=limit, offset=max(0, offset - limit))
        links.append(_link(str(less), "prev", "Previous page", GEOJSON))
    links.append(_link(f"{_base(request)}/collections/{cid}", "collection", title))
    return JSONResponse(
        {
            "type": "FeatureCollection",
            "features": _items(db, model, rows),
            "links": links,
            "timeStamp": _now(),
            "numberMatched": total,
            "numberReturned": len(rows),
        },
        media_type=GEOJSON,
    )


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@router.get("/collections/{cid}/items/{fid}")
def item(a: Reader, cid: str, fid: str, request: Request, db: Db) -> JSONResponse:
    _only(request, "f")
    model, where, title, _, _ = _source(db, a, cid)
    try:
        row = db.scalar(select(model).where(*where, model.id == uuid.UUID(fid)))
    except ValueError:
        row = None
    if row is None:
        raise HTTPException(404, "Feature not found")
    url = f"{_base(request)}/collections/{cid}"
    links = [
        _link(f"{url}/items/{fid}", "self", title, GEOJSON),
        _link(url, "collection", title),
    ]
    return JSONResponse(_items(db, model, [row])[0] | {"links": links}, media_type=GEOJSON)
