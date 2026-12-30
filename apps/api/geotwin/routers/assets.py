"""Asset inventory: types, assets, relationships, attachments, bulk edits and exports."""

import csv
import io
import json
import uuid
from datetime import date
from typing import Annotated, Any, Literal, cast

from fastapi import APIRouter, HTTPException, Query, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import Field, field_validator
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..audit import audit, patch
from ..config import get_settings
from ..fields import FieldDef, unique_keys, validate_values
from ..geometry import collection, feature, from_db, to_db
from ..jobs import current_version
from ..models import (
    Asset,
    AssetRelationship,
    AssetType,
    Attachment,
    AuditEvent,
    Dataset,
    Defect,
    Feature,
    Inspection,
    MaintenanceTask,
    Site,
    User,
)
from ..security import Access, Db, Editor, Inspector, Viewer, check_ref, get_in_project
from ..storage import project_dir, safe_filename, sha256_file, version_dir
from .accounts import Body
from .datasets import component_index, component_position

router = APIRouter(prefix="/projects/{pid}")
Condition = Literal["unknown", "good", "fair", "poor", "critical"]
Criticality = Literal["unknown", "low", "medium", "high"]
Color = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]


class TypeIn(Body):
    name: str = Field(min_length=1, max_length=200)
    color: Color = "#4f8cff"
    fields: list[FieldDef] = Field(default_factory=list, max_length=200)
    _unique = field_validator("fields")(unique_keys)


def _type(t: AssetType) -> dict[str, Any]:
    return {"id": t.id, "name": t.name, "color": t.color, "fields": t.fields}


@router.get("/asset-types")
def types(a: Viewer, db: Db) -> list[dict[str, Any]]:
    return [
        _type(t)
        for t in db.scalars(
            select(AssetType).where(AssetType.project_id == a.project.id).order_by(AssetType.name)
        )
    ]


def _unique_name(db: Session, what: str) -> None:
    try:
        db.flush()
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(409, f"{what} already exists in this project") from e


@router.post("/asset-types", status_code=201)
def add_type(a: Editor, body: TypeIn, db: Db) -> dict[str, Any]:
    t = AssetType(project_id=a.project.id, **body.model_dump())
    db.add(t)
    _unique_name(db, "An asset type with this name")
    audit(db, a.user, "create", "asset_type", t.id, a.project, name=t.name)
    db.commit()
    return _type(t)


@router.put("/asset-types/{tid}")
def update_type(a: Editor, tid: uuid.UUID, body: TypeIn, db: Db) -> dict[str, Any]:
    t = get_in_project(db, AssetType, tid, a, "Asset type")
    diff = patch(t, body.model_dump())
    _unique_name(db, "An asset type with this name")
    audit(db, a.user, "update", "asset_type", t.id, a.project, changes=diff)
    db.commit()
    return _type(t)


@router.delete("/asset-types/{tid}", status_code=204)
def delete_type(a: Editor, tid: uuid.UUID, db: Db) -> None:
    t = get_in_project(db, AssetType, tid, a, "Asset type")
    if db.scalar(select(Asset.id).where(Asset.type_id == t.id).limit(1)):
        raise HTTPException(409, "Assets still use this type")
    db.delete(t)
    audit(db, a.user, "delete", "asset_type", tid, a.project, name=t.name)
    db.commit()


class AssetIn(Body):
    code: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=300)
    description: str = Field(default="", max_length=10_000)
    type_id: uuid.UUID | None = None
    site_id: uuid.UUID | None = None
    parent_id: uuid.UUID | None = None
    condition: Condition = "unknown"
    criticality: Criticality = "unknown"
    maintenance_status: Literal["none", "planned", "in_progress", "overdue", "out_of_service"] = (
        "none"
    )
    attributes: dict[str, Any] = Field(default_factory=dict)
    geometry: dict[str, Any] | None = None
    dataset_id: uuid.UUID | None = None
    component_id: str | None = Field(default=None, max_length=200)
    next_inspection_on: date | None = None


class AssetPatch(Body):
    code: str | None = Field(default=None, min_length=1, max_length=100)
    name: str | None = Field(default=None, min_length=1, max_length=300)
    description: str | None = Field(default=None, max_length=10_000)
    type_id: uuid.UUID | None = None
    site_id: uuid.UUID | None = None
    parent_id: uuid.UUID | None = None
    condition: Condition | None = None
    criticality: Criticality | None = None
    maintenance_status: (
        Literal["none", "planned", "in_progress", "overdue", "out_of_service"] | None
    ) = None
    attributes: dict[str, Any] | None = None
    geometry: dict[str, Any] | None = None
    next_inspection_on: date | None = None
    # Send the revision you edited to detect concurrent changes.
    revision: int | None = None


NULLABLE = {"type_id", "site_id", "parent_id", "geometry", "next_inspection_on"}


def asset_out(x: Asset) -> dict[str, Any]:
    return {
        "id": x.id,
        "code": x.code,
        "name": x.name,
        "description": x.description,
        "type_id": x.type_id,
        "site_id": x.site_id,
        "parent_id": x.parent_id,
        "condition": x.condition,
        "criticality": x.criticality,
        "maintenance_status": x.maintenance_status,
        "attributes": x.attributes,
        "dataset_id": x.dataset_id,
        "component_id": x.component_id,
        "next_inspection_on": x.next_inspection_on,
        "revision": x.revision,
        "geometry": from_db(x.geom),
        "created_at": x.created_at,
        "updated_at": x.updated_at,
    }


def _validate(db: Session, a: Access, v: dict[str, Any], self_id: uuid.UUID | None = None) -> None:
    check_ref(db, AssetType, v.get("type_id"), a, "The asset type")
    check_ref(db, Site, v.get("site_id"), a, "The site")
    check_ref(db, Asset, v.get("parent_id"), a, "The parent asset")
    check_ref(db, Dataset, v.get("dataset_id"), a, "The dataset")
    parent = v.get("parent_id")
    for _ in range(1000):
        if parent is None:
            break
        if parent == self_id:
            raise HTTPException(422, "This parent would create a loop in the hierarchy")
        parent = db.scalar(select(Asset.parent_id).where(Asset.id == parent))


def _attributes(db: Session, type_id: uuid.UUID | None, values: dict[str, Any]) -> dict[str, Any]:
    t = db.get(AssetType, type_id) if type_id else None
    return validate_values(t.fields if t else [], values)


def _filters(
    a: Access,
    q: str | None,
    type_id: uuid.UUID | None,
    condition: str | None,
    criticality: str | None,
    bbox: str | None,
    parent_id: uuid.UUID | None,
    dataset_id: uuid.UUID | None,
    overdue: bool,
) -> list[Any]:
    where: list[Any] = [Asset.project_id == a.project.id]
    if q:
        where.append(
            or_(
                Asset.name.icontains(q, autoescape=True),
                Asset.code.icontains(q, autoescape=True),
                Asset.description.icontains(q, autoescape=True),
            )
        )
    for col, val in (
        (Asset.type_id, type_id),
        (Asset.condition, condition),
        (Asset.criticality, criticality),
        (Asset.parent_id, parent_id),
        (Asset.dataset_id, dataset_id),
    ):
        if val is not None:
            where.append(col == val)
    if overdue:
        where.append(Asset.next_inspection_on < date.today())
    if bbox:
        try:
            w, s, e, n = (float(x) for x in bbox.split(","))
        except ValueError as err:
            raise HTTPException(422, "bbox must be west,south,east,north") from err
        where.append(Asset.geom.op("&&")(func.ST_MakeEnvelope(w, s, e, n, 4326)))
    return where


Sort = Literal["name", "code", "condition", "criticality", "updated_at", "next_inspection_on"]


@router.get("/assets")
def list_assets(
    a: Viewer,
    db: Db,
    q: str | None = None,
    type_id: uuid.UUID | None = None,
    condition: Condition | None = None,
    criticality: Criticality | None = None,
    bbox: str | None = None,
    parent_id: uuid.UUID | None = None,
    dataset_id: uuid.UUID | None = None,
    overdue: bool = False,
    sort: Sort = "name",
    descending: bool = False,
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    where = _filters(a, q, type_id, condition, criticality, bbox, parent_id, dataset_id, overdue)
    col = getattr(Asset, sort)
    rows = db.scalars(
        select(Asset)
        .where(*where)
        .order_by(col.desc() if descending else col, Asset.id)
        .limit(limit)
        .offset(offset)
    )
    items = [asset_out(x) for x in rows]
    total = db.scalar(select(func.count()).select_from(Asset).where(*where)) or 0
    return {"total": total, "items": items}


@router.get("/assets.geojson")
def assets_geojson(
    a: Viewer,
    db: Db,
    bbox: str | None = None,
    limit: Annotated[int, Query(ge=1, le=20_000)] = 10_000,
) -> dict[str, Any]:
    """Compact geometry feed for the map views."""
    where = [*_filters(a, None, None, None, None, bbox, None, None, False), Asset.geom.is_not(None)]
    rows = db.execute(
        select(
            Asset.id,
            Asset.name,
            Asset.code,
            Asset.condition,
            Asset.component_id,
            Asset.dataset_id,
            AssetType.color,
            Asset.geom,
        )
        .outerjoin(AssetType, AssetType.id == Asset.type_id)
        .where(*where)
        .limit(limit)
    )
    return collection(
        [
            feature(
                from_db(r.geom),
                id=str(r.id),
                name=r.name,
                code=r.code,
                condition=r.condition,
                color=r.color or "#4f8cff",
                component_id=r.component_id,
                dataset_id=str(r.dataset_id) if r.dataset_id else None,
            )
            for r in rows
        ]
    )


@router.post("/assets", status_code=201)
def create_asset(a: Editor, body: AssetIn, db: Db) -> dict[str, Any]:
    v = body.model_dump()
    _validate(db, a, v)
    v["attributes"] = _attributes(db, body.type_id, body.attributes)
    geometry = v.pop("geometry")
    if body.component_id:
        if not body.dataset_id:
            raise HTTPException(422, "Name the dataset the component belongs to")
        ds = db.get_one(Dataset, body.dataset_id)
        c = next(
            (
                c
                for c in component_index(
                    version_dir(a.project.id, ds.id, ds.current_version) / "normalized"
                )
                if c["id"] == body.component_id
            ),
            None,
        )
        if c is None:
            raise HTTPException(422, "The component does not exist in this dataset")
        pos = component_position(current_version(db, ds), c)
        geometry = geometry or (pos and {"type": "Point", "coordinates": pos})
    x = Asset(project_id=a.project.id, geom=to_db(geometry), **v)
    db.add(x)
    _unique_name(db, "An asset with this code (or for this component)")
    audit(db, a.user, "create", "asset", x.id, a.project, code=x.code, name=x.name)
    db.commit()
    db.refresh(x)
    return asset_out(x)


class RegisterIn(Body):
    """Turn model components or vector features into assets."""

    ids: list[str] | None = Field(default=None, max_length=20_000)
    type_id: uuid.UUID | None = None
    code_prefix: str = Field(default="", max_length=40)


@router.post("/datasets/{did}/register-assets", status_code=201)
def register_assets(a: Editor, did: uuid.UUID, body: RegisterIn, db: Db) -> dict[str, Any]:
    ds = get_in_project(db, Dataset, did, a, "Dataset")
    check_ref(db, AssetType, body.type_id, a, "The asset type")
    if ds.status != "ready":
        raise HTTPException(409, "The dataset is not ready")
    done = set(db.scalars(select(Asset.component_id).where(Asset.dataset_id == ds.id)))
    codes = set(db.scalars(select(Asset.code).where(Asset.project_id == a.project.id)))
    wanted = set(body.ids) if body.ids is not None else None
    v = current_version(db, ds)
    new: list[Asset] = []

    def add(cid: str, name: str, attributes: dict[str, Any], geom: Any) -> None:
        if cid in done or (wanted is not None and cid not in wanted):
            return
        if len(new) >= 20_000:
            raise HTTPException(
                422, "At most 20,000 assets can be registered at once. Select fewer."
            )
        base = code = f"{body.code_prefix}{cid}"[:90]
        i = 2
        while code in codes:
            code, i = f"{base}-{i}", i + 1
        codes.add(code)
        new.append(
            Asset(
                project_id=a.project.id,
                type_id=body.type_id,
                dataset_id=ds.id,
                component_id=cid,
                code=code,
                name=name[:300] or code,
                attributes=attributes,
                geom=geom,
            )
        )

    if "components" in ds.capabilities:
        for c in component_index(version_dir(a.project.id, ds.id, v.number) / "normalized"):
            if wanted is None or c["id"] in wanted:
                pos = component_position(v, c)
                props = {
                    k: x
                    for k, x in c["props"].items()
                    if not isinstance(x, (dict, list)) and x is not None
                }
                add(
                    c["id"],
                    c["name"],
                    props | {"component_type": c["type"]},
                    to_db({"type": "Point", "coordinates": pos}) if pos else None,
                )
    elif "features" in ds.capabilities:
        for f in db.scalars(
            select(Feature)
            .where(Feature.dataset_id == ds.id, Feature.version == v.number)
            .order_by(Feature.fid)
        ):
            add(str(f.id), f.name or f"{ds.name} {f.fid}", f.props, f.geom)
    else:
        raise HTTPException(422, "This dataset has neither components nor features")
    db.add_all(new)
    audit(db, a.user, "register_assets", "dataset", ds.id, a.project, count=len(new))
    db.commit()
    return {"created": len(new), "skipped_existing": len(done)}


class BulkIn(Body):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=5000)
    type_id: uuid.UUID | None = None
    condition: Condition | None = None
    criticality: Criticality | None = None
    maintenance_status: (
        Literal["none", "planned", "in_progress", "overdue", "out_of_service"] | None
    ) = None
    next_inspection_on: date | None = None
    attributes: dict[str, Any] | None = None


@router.post("/assets/bulk")
def bulk(a: Editor, body: BulkIn, db: Db) -> dict[str, int]:
    values = body.model_dump(exclude_none=True, exclude={"ids", "attributes"})
    if not values and not body.attributes:
        raise HTTPException(422, "Choose at least one change")
    check_ref(db, AssetType, body.type_id, a, "The asset type")
    rows = db.scalars(
        select(Asset)
        .where(Asset.project_id == a.project.id, Asset.id.in_(body.ids))
        .with_for_update()
    ).all()
    if len(rows) != len(set(body.ids)):
        raise HTTPException(404, "Some assets were not found; nothing was changed")
    changed = 0
    for x in rows:
        new = dict(values)
        if body.attributes or body.type_id:
            new["attributes"] = _attributes(
                db, body.type_id or x.type_id, x.attributes | (body.attributes or {})
            )
        diff = patch(x, new)
        if diff:
            x.revision += 1
            changed += 1
            audit(db, a.user, "bulk_update", "asset", x.id, a.project, changes=diff)
    db.commit()
    return {"changed": changed}


def _import_rows(name: str, data: bytes) -> list[dict[str, Any]]:
    """Rows of {fields..., geometry} from CSV (lon/lat/height) or GeoJSON."""
    try:
        text = data.decode("utf-8-sig")
        if name.lower().endswith((".geojson", ".json")):
            fc = json.loads(text)
            return [
                {**(f.get("properties") or {}), "geometry": f.get("geometry")}
                for f in fc["features"]
            ]
        out = []
        for r in csv.DictReader(io.StringIO(text)):
            r = {k.strip(): v for k, v in r.items() if k and v not in (None, "")}
            lon, lat = r.pop("lon", None), r.pop("lat", None)
            h = r.pop("height", 0)
            geo = (
                {"type": "Point", "coordinates": [float(lon), float(lat), float(h)]}
                if lon and lat
                else None
            )
            out.append(r | {"geometry": geo})
        return out
    except (UnicodeDecodeError, ValueError, KeyError, TypeError, AttributeError) as e:
        raise HTTPException(422, f"The file could not be read: {e}") from e


@router.post("/assets/import")
def import_assets(a: Editor, file: UploadFile, db: Db) -> dict[str, Any]:
    """Create or update assets by code. Any bad row rejects the whole file with a report."""
    data = file.file.read(20 * 1024**2 + 1)
    if len(data) > 20 * 1024**2:
        raise HTTPException(413, "Asset files may be at most 20 MB")
    rows = _import_rows(file.filename or "", data)
    by_name = {
        t.name.lower(): t
        for t in db.scalars(select(AssetType).where(AssetType.project_id == a.project.id))
    }
    known = {x.code: x for x in db.scalars(select(Asset).where(Asset.project_id == a.project.id))}
    errors, created, updated, seen = [], 0, 0, set()
    plain = {
        "code",
        "name",
        "description",
        "condition",
        "criticality",
        "maintenance_status",
        "next_inspection_on",
        "geometry",
    }
    for i, r in enumerate(rows, start=1):
        try:
            t = None
            if r.get("type"):
                t = by_name.get(str(r["type"]).lower())
                if t is None:
                    raise ValueError(f"unknown asset type '{r['type']}'")
            attrs = {k: v for k, v in r.items() if k not in plain | {"type", "id"}}
            for f in t.fields if t else []:
                if f["type"] == "number" and isinstance(attrs.get(f["key"]), str):
                    attrs[f["key"]] = float(attrs[f["key"]])
                if f["type"] == "boolean" and isinstance(attrs.get(f["key"]), str):
                    attrs[f["key"]] = attrs[f["key"]].strip().lower() in ("true", "yes", "1")
            body = AssetIn.model_validate(
                {k: v for k, v in r.items() if k in plain and v is not None}
                | {"attributes": attrs, "type_id": t.id if t else None}
            )
            if body.code in seen:
                raise ValueError(f"code '{body.code}' appears twice")
            seen.add(body.code)
            old = known.get(body.code)
            merged = (old.attributes if old else {}) | attrs
            values = body.model_dump(
                exclude={"geometry", "dataset_id", "component_id", "site_id", "parent_id"},
                exclude_unset=True,
            )
            values["attributes"] = validate_values(t.fields if t else [], merged)
            if not t:
                values.pop("type_id", None)
            geom = to_db(body.geometry)
            if old:
                diff = patch(old, values)
                if geom is not None:
                    old.geom = geom
                old.revision += 1
                audit(db, a.user, "import_update", "asset", old.id, a.project, changes=diff)
                updated += 1
            else:
                x = Asset(project_id=a.project.id, id=uuid.uuid4(), geom=geom, **values)
                db.add(x)
                audit(db, a.user, "create", "asset", x.id, a.project, code=x.code, source="file")
                created += 1
        except ValueError as e:
            msg = e.errors()[0]["msg"] if hasattr(e, "errors") else str(e)
            errors.append(f"Row {i}: {msg}")
    if errors:
        db.rollback()
        raise HTTPException(
            422,
            {
                "message": f"{len(errors)} rows are invalid; nothing was imported",
                "errors": errors[:50],
            },
        )
    db.commit()
    return {"created": created, "updated": updated}


def csv_safe(v: Any) -> Any:
    """Spreadsheets execute cells starting with these characters as formulas."""
    s = json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v
    return f"'{s}" if isinstance(s, str) and s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


@router.get("/assets/export")
def export_assets(a: Viewer, db: Db, format: Literal["csv", "geojson", "gpkg"] = "csv") -> Response:
    rows = db.scalars(
        select(Asset).where(Asset.project_id == a.project.id).order_by(Asset.code)
    ).all()
    names = {
        t.id: t.name
        for t in db.scalars(select(AssetType).where(AssetType.project_id == a.project.id))
    }
    base = [
        {
            "code": x.code,
            "name": x.name,
            "type": names.get(x.type_id) if x.type_id else None,
            "condition": x.condition,
            "criticality": x.criticality,
            "maintenance_status": x.maintenance_status,
            "next_inspection_on": x.next_inspection_on.isoformat()
            if x.next_inspection_on
            else None,
            "description": x.description,
        }
        for x in rows
    ]
    head = lambda ext: {"Content-Disposition": f'attachment; filename="assets.{ext}"'}  # noqa: E731
    if format == "csv":
        keys = sorted({k for x in rows for k in x.attributes})
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow([*(base[0] if base else ["code", "name"]), "lon", "lat", "height", *keys])
        for x, b in zip(rows, base, strict=True):
            g = from_db(x.geom)
            pos = ["", "", ""]
            if g:
                from geoalchemy2.shape import to_shape

                c = to_shape(cast(Any, x.geom)).centroid
                z = g["coordinates"][2] if g["type"] == "Point" else ""
                pos = [c.x, c.y, z]
            w.writerow(
                [
                    *(csv_safe(v) for v in b.values()),
                    *pos,
                    *(csv_safe(x.attributes.get(k, "")) for k in keys),
                ]
            )
        return Response(
            "\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8", headers=head("csv")
        )
    fc = collection(
        [feature(from_db(x.geom), **{**x.attributes, **b}) for x, b in zip(rows, base, strict=True)]
    )
    if format == "geojson":
        return Response(
            json.dumps(fc, ensure_ascii=False),
            media_type="application/geo+json",
            headers=head("geojson"),
        )
    import tempfile
    from pathlib import Path

    import geopandas as gpd

    if not any(f["geometry"] for f in fc["features"]):
        raise HTTPException(422, "No asset has a geometry to export")
    for f in fc["features"]:
        f["properties"] = {
            k: json.dumps(v) if isinstance(v, (dict, list)) else v
            for k, v in f["properties"].items()
            if k.lower() not in ("fid", "geom")
        }
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "assets.gpkg"
        gpd.GeoDataFrame.from_features(fc, crs="EPSG:4326").to_file(
            p, driver="GPKG", layer="assets"
        )
        return Response(
            p.read_bytes(), media_type="application/geopackage+sqlite3", headers=head("gpkg")
        )


@router.get("/assets/{aid}")
def get_asset(a: Viewer, aid: uuid.UUID, db: Db) -> dict[str, Any]:
    x = get_in_project(db, Asset, aid, a, "Asset")
    brief = lambda q: [{"id": c.id, "code": c.code, "name": c.name} for c in db.scalars(q)]  # noqa: E731
    rel = db.execute(
        select(AssetRelationship, Asset.id, Asset.name, Asset.code)
        .join(
            Asset,
            or_(
                (Asset.id == AssetRelationship.target_id) & (AssetRelationship.source_id == x.id),
                (Asset.id == AssetRelationship.source_id) & (AssetRelationship.target_id == x.id),
            ),
        )
        .where(or_(AssetRelationship.source_id == x.id, AssetRelationship.target_id == x.id))
    )
    return asset_out(x) | {
        "children": brief(select(Asset).where(Asset.parent_id == x.id).order_by(Asset.name)),
        "relationships": [
            {
                "id": r.id,
                "kind": r.kind,
                "direction": "out" if r.source_id == x.id else "in",
                "asset": {"id": i, "name": n, "code": c},
            }
            for r, i, n, c in rel
        ],
    }


@router.patch("/assets/{aid}")
def update_asset(a: Editor, aid: uuid.UUID, body: AssetPatch, db: Db) -> dict[str, Any]:
    x = db.scalar(
        select(Asset).where(Asset.id == aid, Asset.project_id == a.project.id).with_for_update()
    )
    if x is None:
        raise HTTPException(404, "Asset not found")
    if body.revision is not None and body.revision != x.revision:
        raise HTTPException(
            409, "Someone else changed this asset. Reload it and apply your change again."
        )
    v = {
        k: val
        for k, val in body.model_dump(exclude_unset=True, exclude={"revision"}).items()
        if val is not None or k in NULLABLE
    }
    _validate(db, a, v, x.id)
    if "attributes" in v or "type_id" in v:
        v["attributes"] = _attributes(
            db, v.get("type_id", x.type_id), v.get("attributes", x.attributes)
        )
    diff: dict[str, Any] = {}
    if "geometry" in v:
        old, new = from_db(x.geom), v.pop("geometry")
        x.geom = to_db(new)
        diff["geometry"] = [old, new]
    diff |= patch(x, v)
    if diff:
        x.revision += 1
        _unique_name(db, "An asset with this code")
        audit(db, a.user, "update", "asset", x.id, a.project, changes=diff)
    db.commit()
    db.refresh(x)
    return asset_out(x)


@router.delete("/assets/{aid}", status_code=204)
def delete_asset(a: Editor, aid: uuid.UUID, db: Db) -> None:
    x = get_in_project(db, Asset, aid, a, "Asset")
    if db.scalar(
        select(Inspection.id)
        .where(Inspection.asset_id == x.id, Inspection.status == "approved")
        .limit(1)
    ):
        raise HTTPException(
            409,
            "The asset has approved inspections, which must be kept. Mark it out of service instead.",
        )
    audit(
        db,
        a.user,
        "delete",
        "asset",
        x.id,
        a.project,
        code=x.code,
        name=x.name,
        snapshot=json.loads(json.dumps(asset_out(x), default=str)),
    )
    db.delete(x)
    db.commit()


@router.get("/assets/{aid}/history")
def history(a: Viewer, aid: uuid.UUID, db: Db) -> list[dict[str, Any]]:
    """Everything that happened to an asset: edits, inspections, defects and tasks."""
    get_in_project(db, Asset, aid, a, "Asset")
    ids = {aid: "asset"}
    for m, label in ((Inspection, "inspection"), (Defect, "defect"), (MaintenanceTask, "task")):
        ids |= dict.fromkeys(db.scalars(select(m.id).where(m.asset_id == aid)), label)
    rows = db.execute(
        select(AuditEvent, User.name)
        .outerjoin(User, User.id == AuditEvent.user_id)
        .where(AuditEvent.project_id == a.project.id, AuditEvent.entity_id.in_(ids))
        .order_by(AuditEvent.created_at.desc())
        .limit(500)
    )
    return [
        {
            "id": e.id,
            "at": e.created_at,
            "user": n,
            "action": e.action,
            "entity_type": e.entity_type,
            "entity_id": e.entity_id,
            "detail": e.detail,
        }
        for e, n in rows
    ]


class RelationIn(Body):
    target_id: uuid.UUID
    kind: str = Field(
        default="connected_to", min_length=1, max_length=50, pattern=r"^[a-z][a-z0-9_]*$"
    )


@router.post("/assets/{aid}/relationships", status_code=201)
def relate(a: Editor, aid: uuid.UUID, body: RelationIn, db: Db) -> dict[str, Any]:
    get_in_project(db, Asset, aid, a, "Asset")
    check_ref(db, Asset, body.target_id, a, "The related asset")
    if aid == body.target_id:
        raise HTTPException(422, "An asset cannot be related to itself")
    r = AssetRelationship(
        project_id=a.project.id, source_id=aid, target_id=body.target_id, kind=body.kind
    )
    db.add(r)
    _unique_name(db, "This relationship")
    audit(db, a.user, "relate", "asset", aid, a.project, target=body.target_id, kind=body.kind)
    db.commit()
    return {"id": r.id, "kind": r.kind}


@router.delete("/relationships/{rid}", status_code=204)
def unrelate(a: Editor, rid: uuid.UUID, db: Db) -> None:
    r = get_in_project(db, AssetRelationship, rid, a, "Relationship")
    audit(db, a.user, "unrelate", "asset", r.source_id, a.project, target=r.target_id, kind=r.kind)
    db.delete(r)
    db.commit()


# --- Attachments ---------------------------------------------------------------------------------

OWNERS: dict[str, Any] = {
    "asset": Asset,
    "inspection": Inspection,
    "defect": Defect,
    "task": MaintenanceTask,
}
SAFE_TYPES = {
    b"\xff\xd8\xff": "image/jpeg",
    b"\x89PNG\r\n\x1a\n": "image/png",
    b"%PDF-": "application/pdf",
}
OTHER_TYPES = (".txt", ".csv", ".docx", ".xlsx", ".zip")


def _attachment(x: Attachment) -> dict[str, Any]:
    return {
        "id": x.id,
        "filename": x.filename,
        "content_type": x.content_type,
        "size_bytes": x.size_bytes,
        "created_at": x.created_at,
    }


@router.get("/attachments")
def attachments(
    a: Viewer,
    db: Db,
    entity_type: Literal["asset", "inspection", "defect", "task"],
    entity_id: uuid.UUID,
) -> list[dict[str, Any]]:
    q = select(Attachment).where(
        Attachment.project_id == a.project.id,
        Attachment.entity_type == entity_type,
        Attachment.entity_id == entity_id,
    )
    return [_attachment(x) for x in db.scalars(q.order_by(Attachment.created_at))]


@router.post("/attachments", status_code=201)
def attach(
    a: Inspector,
    db: Db,
    file: UploadFile,
    entity_type: Literal["asset", "inspection", "defect", "task"],
    entity_id: uuid.UUID,
) -> dict[str, Any]:
    get_in_project(db, OWNERS[entity_type], entity_id, a, "Record")
    name = safe_filename(file.filename or "file")
    head = file.file.read(8)
    kind = next((t for magic, t in SAFE_TYPES.items() if head.startswith(magic)), None)
    if kind is None:
        if not name.lower().endswith(OTHER_TYPES):
            raise HTTPException(422, f"Attach JPEG, PNG, PDF or {', '.join(OTHER_TYPES)} files")
        kind = "application/octet-stream"
    file.file.seek(0)
    folder = project_dir(a.project.id) / "attachments"
    folder.mkdir(parents=True, exist_ok=True)
    aid = uuid.uuid4()
    path, size = folder / str(aid), 0
    with path.open("wb") as f:
        while block := file.file.read(1024 * 1024):
            size += len(block)
            if size > get_settings().max_attachment_bytes:
                f.close()
                path.unlink()
                raise HTTPException(
                    413,
                    f"Attachments may be at most {get_settings().max_attachment_bytes // 1024**2} MB",
                )
            f.write(block)
    x = Attachment(
        id=aid,
        project_id=a.project.id,
        entity_type=entity_type,
        entity_id=entity_id,
        uploaded_by=a.user.id,
        filename=name,
        content_type=kind,
        size_bytes=size,
        sha256=sha256_file(path),
        path=f"attachments/{aid}",
    )
    db.add(x)
    audit(db, a.user, "attach", entity_type, entity_id, a.project, filename=name)
    db.commit()
    db.refresh(x)
    return _attachment(x)


@router.get("/attachments/{xid}")
def attachment_file(a: Viewer, xid: uuid.UUID, db: Db) -> FileResponse:
    x = get_in_project(db, Attachment, xid, a, "Attachment")
    inline = x.content_type.startswith("image/")
    return FileResponse(
        project_dir(a.project.id) / x.path,
        media_type=x.content_type,
        filename=x.filename,
        content_disposition_type="inline" if inline else "attachment",
    )


@router.delete("/attachments/{xid}", status_code=204)
def delete_attachment(a: Editor, xid: uuid.UUID, db: Db) -> None:
    x = get_in_project(db, Attachment, xid, a, "Attachment")
    path = project_dir(a.project.id) / x.path
    audit(db, a.user, "detach", x.entity_type, x.entity_id, a.project, filename=x.filename)
    db.delete(x)
    db.commit()
    path.unlink(missing_ok=True)
