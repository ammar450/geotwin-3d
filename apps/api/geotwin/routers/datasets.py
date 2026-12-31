"""Uploads, datasets, georeferencing, layers, surveys and the tile/file endpoints."""

import math
import os
import shutil
import uuid
from collections.abc import Callable
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal

import numpy as np
from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import Field

# Imported here, not on first use: two first map tiles at once would break the import.
from rio_tiler.colormap import cmap
from rio_tiler.errors import TileOutsideBounds
from rio_tiler.io import Reader
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from .. import rendering
from ..audit import audit, patch
from ..config import get_settings
from ..geo import qmesh
from ..geo import transform as tf
from ..geo.crs import describe, is_real, parse_crs, suggest_metric_epsg, vertical_name
from ..geometry import collection, feature, from_db, to_db
from ..importers import REGISTRY, UNSUPPORTED, ImportFailed, detect
from ..importers.base import Format
from ..jobs import create_job, current_version, note
from ..models import (
    AnalysisJob,
    AnalysisResult,
    Dataset,
    DatasetVersion,
    Feature,
    Layer,
    Project,
    Site,
    Survey,
    UploadSession,
    User,
)
from ..security import Db, Editor, Viewer, check_ref, get_in_project
from ..storage import (
    StorageError,
    project_dir,
    resolve_inside,
    safe_filename,
    sha256_file,
    version_dir,
)
from .accounts import Body

router = APIRouter(prefix="/projects/{pid}")
catalog = APIRouter()


@catalog.get("/formats")
def formats() -> dict[str, Any]:
    return {
        "supported": [
            {
                "key": f.key,
                "label": f.label,
                "kind": f.kind,
                "extensions": f.extensions,
                "note": f.note,
            }
            for f in REGISTRY.values()
        ],
        "unsupported": [{"extension": k, "reason": v} for k, v in UNSUPPORTED.items()],
    }


@catalog.get("/crs/search")
def crs_search(q: Annotated[str, Query(min_length=2, max_length=100)]) -> list[dict[str, Any]]:
    """Search the EPSG registry bundled with PROJ by code or name."""
    if q.replace("EPSG:", "").replace("+", "").isdigit():
        try:
            c = parse_crs(q.replace("EPSG:", ""))
            return [
                {
                    "code": q.replace("EPSG:", ""),
                    "name": c.name,
                    "projected": c.is_projected,
                    "area": c.area_of_use.name if c.area_of_use else None,
                }
            ]
        except ValueError:
            return []
    words = q.lower().split()
    hits = [c for c in _all_crs() if all(w in f"{c['name']} {c['area']}".lower() for w in words)]
    return hits[:30]


@lru_cache(maxsize=1)
def _all_crs() -> list[dict[str, Any]]:
    from pyproj.database import query_crs_info

    return [
        {
            "code": c.code,
            "name": c.name,
            "projected": "PROJECTED" in c.type.name,
            "area": c.area_of_use.name if c.area_of_use else None,
        }
        for c in query_crs_info(auth_name="EPSG", pj_types=None)
        if any(k in c.type.name for k in ("PROJECTED", "GEOGRAPHIC_2D", "COMPOUND"))
    ]


# --- Uploads -------------------------------------------------------------------------------------


class UploadIn(Body):
    filename: str = Field(min_length=1, max_length=300)
    size_bytes: int = Field(gt=0)
    sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


def _part(u: UploadSession) -> Path:
    return project_dir(u.project_id) / "uploads" / f"{u.id}.part"


def _upload_out(u: UploadSession) -> dict[str, Any]:
    return {
        "id": u.id,
        "received_bytes": u.received_bytes,
        "size_bytes": u.size_bytes,
        "chunk_bytes": min(8 * 1024**2, get_settings().max_chunk_bytes),
    }


@router.post("/uploads", status_code=201)
def start_upload(a: Editor, body: UploadIn, db: Db) -> dict[str, Any]:
    if body.size_bytes > get_settings().max_upload_bytes:
        raise HTTPException(
            413, f"Files may be at most {get_settings().max_upload_bytes / 1024**3:.0f} GB"
        )
    root = project_dir(a.project.id)
    root.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(root).free < body.size_bytes * 4:
        raise HTTPException(
            507, "There is not enough storage for this file and its processed copies"
        )
    u = UploadSession(
        project_id=a.project.id,
        user_id=a.user.id,
        filename=safe_filename(body.filename),
        size_bytes=body.size_bytes,
        sha256=body.sha256,
    )
    db.add(u)
    db.flush()
    p = _part(u)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.touch()
    db.commit()
    return _upload_out(u)


def _own_upload(db: Db, a: Any, upload_id: uuid.UUID, lock: bool = False) -> UploadSession:
    q = select(UploadSession).where(
        UploadSession.id == upload_id,
        UploadSession.project_id == a.project.id,
        UploadSession.user_id == a.user.id,
    )
    u = db.scalar(q.with_for_update() if lock else q)
    if u is None:
        raise HTTPException(404, "Upload not found")
    return u


@router.get("/uploads/{upload_id}")
def upload_status(a: Editor, upload_id: uuid.UUID, db: Db) -> dict[str, Any]:
    return _upload_out(_own_upload(db, a, upload_id))


@router.put("/uploads/{upload_id}")
async def upload_chunk(
    a: Editor, upload_id: uuid.UUID, request: Request, db: Db, offset: Annotated[int, Query(ge=0)]
) -> dict[str, Any]:
    """Append a chunk. Repeating the last chunk is harmless; a gap answers 409 with the offset."""
    limit = get_settings().max_chunk_bytes
    data = bytearray()
    async for block in request.stream():
        data += block
        if len(data) > limit:
            raise HTTPException(413, "The chunk is too large")
    return await run_in_threadpool(_append, a, upload_id, bytes(data), offset, db)


def _append(a: Any, upload_id: uuid.UUID, data: bytes, offset: int, db: Any) -> dict[str, Any]:
    u = _own_upload(db, a, upload_id, lock=True)
    if u.completed:
        raise HTTPException(409, "The upload is already complete")
    if offset != u.received_bytes:
        raise HTTPException(
            409, {"message": "Unexpected offset", "received_bytes": u.received_bytes}
        )
    if offset + len(data) > u.size_bytes:
        raise HTTPException(413, "More data than announced")
    with _part(u).open("r+b") as f:
        f.seek(offset)
        f.write(data)
        f.truncate()
        f.flush()
        os.fsync(f.fileno())
    u.received_bytes = offset + len(data)
    db.commit()
    return _upload_out(u)


class CompleteIn(Body):
    name: str | None = Field(default=None, max_length=300)
    survey_id: uuid.UUID | None = None
    license: str = Field(default="", max_length=300)
    attribution: str = Field(default="", max_length=500)
    synthetic: bool = False
    options: dict[str, str | float] = Field(default_factory=dict, max_length=20)
    # Adds a new version to this dataset instead of creating one.
    dataset_id: uuid.UUID | None = None
    allow_duplicate: bool = False


@router.post("/uploads/{upload_id}/complete", status_code=201)
def complete_upload(a: Editor, upload_id: uuid.UUID, body: CompleteIn, db: Db) -> dict[str, Any]:
    u = _own_upload(db, a, upload_id, lock=True)
    if u.completed:
        raise HTTPException(409, "The upload is already complete")
    if u.received_bytes != u.size_bytes:
        raise HTTPException(
            409, {"message": "The upload is incomplete", "received_bytes": u.received_bytes}
        )
    check_ref(db, Survey, body.survey_id, a, "The survey")
    part = _part(u)
    digest = sha256_file(part)
    if u.sha256 and u.sha256 != digest:
        raise HTTPException(422, "The checksum does not match; the file was damaged on the way")
    twin = db.scalar(
        select(Dataset)
        .join(DatasetVersion, DatasetVersion.dataset_id == Dataset.id)
        .where(
            Dataset.project_id == a.project.id,
            DatasetVersion.sha256 == digest,
            Dataset.status != "failed",
        )
        .limit(1)
    )
    if twin and not body.allow_duplicate:
        raise HTTPException(
            409,
            {
                "message": f"This file was already imported as '{twin.name}'",
                "duplicate_of": str(twin.id),
            },
        )
    try:
        fmt = detect(part, u.filename)
    except ImportFailed as e:
        raise HTTPException(422, str(e)) from e
    ds = get_in_project(db, Dataset, body.dataset_id, a, "Dataset") if body.dataset_id else None
    u.completed = True  # saved together with the dataset
    return store_file(
        db,
        a.project,
        a.user,
        u.filename,
        u.size_bytes,
        digest,
        fmt,
        body,
        lambda target: os.replace(part, target),
        ds,
    )


def store_file(
    db: Session,
    project: Project,
    user: User,
    filename: str,
    size: int,
    digest: str,
    fmt: Format,
    body: CompleteIn,
    place: Callable[[Path], Any],
    ds: Dataset | None = None,
    style: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Records a checked file as a new dataset, or as a new version of one, and starts its import."""
    if ds:
        if ds.kind != fmt.kind:
            raise HTTPException(422, f"The new version must also be a {ds.kind} dataset")
        ds.current_version += 1
        ds.status = "pending"
    else:
        ds = Dataset(
            project_id=project.id,
            survey_id=body.survey_id,
            name=body.name or Path(filename).stem,
            kind=fmt.kind,
            format=fmt.key,
            license=body.license,
            attribution=body.attribution,
            synthetic=body.synthetic,
        )
        db.add(ds)
        db.flush()
    if style:
        db.add(
            Layer(project_id=project.id, dataset_id=ds.id, name=ds.name, position=1, style=style)
        )
    raw = version_dir(project.id, ds.id, ds.current_version) / "raw"
    raw.mkdir(parents=True)
    place(raw / filename)
    v = DatasetVersion(
        dataset_id=ds.id,
        number=ds.current_version,
        filename=filename,
        sha256=digest,
        size_bytes=size,
        provenance=[],
    )
    note(
        v,
        "upload",
        filename=filename,
        sha256=digest,
        size_bytes=size,
        user=str(user.id),
    )
    db.add(v)
    audit(
        db,
        user,
        "import",
        "dataset",
        ds.id,
        project,
        name=ds.name,
        version=ds.current_version,
        sha256=digest,
    )
    job = create_job(db, project, user, "import", {"options": body.options}, ds)
    db.refresh(ds)
    return dataset_out(ds, current_version(db, ds)) | {"job_id": job.id}


# --- Datasets ------------------------------------------------------------------------------------


def dataset_out(ds: Dataset, v: DatasetVersion, full: bool = True) -> dict[str, Any]:
    out = {
        "id": ds.id,
        "name": ds.name,
        "kind": ds.kind,
        "format": ds.format,
        "status": ds.status,
        "error": ds.error,
        "version": v.number,
        "survey_id": ds.survey_id,
        "license": ds.license,
        "attribution": ds.attribution,
        "synthetic": ds.synthetic,
        "capabilities": ds.capabilities,
        "size_bytes": v.size_bytes,
        "crs": describe(v.crs_wkt),
        "crs_origin": v.crs_origin,
        "vertical_datum": v.vertical_datum,
        "vertical_offset_m": v.vertical_offset_m,
        "transform": v.transform,
        "render": v.render,
        "meta": v.meta,
        "created_at": ds.created_at,
    }
    if full:
        out |= {
            "filename": v.filename,
            "sha256": v.sha256,
            "provenance": v.provenance,
            "source_crs": describe(v.source_crs_wkt),
        }
    return out


@router.get("/datasets")
def list_datasets(a: Viewer, db: Db) -> list[dict[str, Any]]:
    rows = db.execute(
        select(Dataset, DatasetVersion)
        .join(
            DatasetVersion,
            (DatasetVersion.dataset_id == Dataset.id)
            & (DatasetVersion.number == Dataset.current_version),
        )
        .where(Dataset.project_id == a.project.id)
        .order_by(Dataset.created_at)
    )
    return [dataset_out(d, v, False) for d, v in rows]


@router.get("/datasets/{did}")
def get_dataset(a: Viewer, did: uuid.UUID, db: Db) -> dict[str, Any]:
    ds = get_in_project(db, Dataset, did, a, "Dataset")
    versions = db.scalars(
        select(DatasetVersion)
        .where(DatasetVersion.dataset_id == ds.id)
        .order_by(DatasetVersion.number)
    ).all()
    return dataset_out(ds, current_version(db, ds)) | {
        "versions": [
            {
                "number": v.number,
                "filename": v.filename,
                "sha256": v.sha256,
                "size_bytes": v.size_bytes,
                "created_at": v.created_at,
            }
            for v in versions
        ]
    }


class DatasetPatch(Body):
    name: str | None = Field(default=None, min_length=1, max_length=300)
    survey_id: uuid.UUID | None = None
    license: str | None = Field(default=None, max_length=300)
    attribution: str | None = Field(default=None, max_length=500)


@router.patch("/datasets/{did}")
def update_dataset(a: Editor, did: uuid.UUID, body: DatasetPatch, db: Db) -> dict[str, Any]:
    ds = get_in_project(db, Dataset, did, a, "Dataset")
    values = body.model_dump(exclude_unset=True)
    check_ref(db, Survey, values.get("survey_id"), a, "The survey")
    diff = patch(ds, {k: v for k, v in values.items() if v is not None or k == "survey_id"})
    if diff:
        audit(db, a.user, "update", "dataset", ds.id, a.project, changes=diff)
    db.commit()
    return dataset_out(ds, current_version(db, ds))


@router.delete("/datasets/{did}", status_code=204)
def delete_dataset(a: Editor, did: uuid.UUID, db: Db) -> None:
    ds = get_in_project(db, Dataset, did, a, "Dataset")
    busy = db.scalar(
        select(AnalysisJob.id).where(
            AnalysisJob.dataset_id == ds.id, AnalysisJob.status == "running"
        )
    )
    if busy:
        raise HTTPException(409, "The dataset is being processed. Cancel the job first.")
    audit(db, a.user, "delete", "dataset", ds.id, a.project, name=ds.name)
    folder = project_dir(a.project.id) / str(ds.id)
    db.delete(ds)
    db.commit()
    shutil.rmtree(folder, ignore_errors=True)


@router.post("/datasets/{did}/versions/{number}/activate", status_code=202)
def activate_version(a: Editor, did: uuid.UUID, number: int, db: Db) -> dict[str, Any]:
    """Return to an earlier version, for example after a faulty upload."""
    ds = get_in_project(db, Dataset, did, a, "Dataset")
    v = db.scalar(
        select(DatasetVersion).where(
            DatasetVersion.dataset_id == ds.id, DatasetVersion.number == number
        )
    )
    if v is None:
        raise HTTPException(404, "Version not found")
    if ds.status in ("pending", "processing"):
        raise HTTPException(409, "The dataset is being processed")
    audit(
        db,
        a.user,
        "activate_version",
        "dataset",
        ds.id,
        a.project,
        version=[ds.current_version, number],
    )
    ds.current_version, ds.status, ds.error = number, "ready" if v.render else "needs_crs", None
    db.commit()
    return dataset_out(ds, v)


class GeorefIn(Body):
    # EPSG code or compound such as '25833+7837'. Omit to keep the current CRS.
    crs: str | None = Field(default=None, max_length=5000)
    vertical_datum: str | None = Field(default=None, max_length=200)
    vertical_offset_m: float | None = Field(default=None, ge=-12000, le=12000)
    transform: list[list[float]] | None = None
    clear_transform: bool = False
    # Describes how a transform was obtained; stored as provenance.
    method: Literal["manual", "control_points", "registration", "crs_only"] = "manual"
    quality: dict[str, Any] | None = None


@router.post("/datasets/{did}/georeference", status_code=202)
def georeference(a: Editor, did: uuid.UUID, body: GeorefIn, db: Db) -> dict[str, Any]:
    """Assign CRS, height correction and transform, then rebuild the render artefacts."""
    ds = get_in_project(db, Dataset, did, a, "Dataset")
    if (
        ds.status not in ("ready", "needs_crs", "failed", "cancelled")
        or not (v := current_version(db, ds)).meta
    ):
        raise HTTPException(409, f"The dataset cannot be georeferenced while it is {ds.status}")
    if ds.kind == "tiles3d":
        raise HTTPException(
            422, "3D Tiles carry their own position and cannot be georeferenced here"
        )
    before = {
        "crs": describe(v.crs_wkt),
        "transform": v.transform,
        "vertical_offset_m": v.vertical_offset_m,
    }
    try:
        if body.crs:
            crs = parse_crs(body.crs)
            if not is_real(crs):
                raise ValueError("Choose a CRS with a position on Earth")
            v.crs_wkt = crs.to_wkt()
            v.crs_origin = "user"
            v.vertical_datum = vertical_name(crs) or v.vertical_datum
        if body.transform is not None:
            if ds.kind == "raster":
                raise ValueError(
                    "Rasters cannot be moved with a 3D transform. Re-export them instead."
                )
            v.transform = tf.validate(body.transform).tolist()
        elif body.clear_transform:
            v.transform = None
        if body.vertical_datum is not None:
            v.vertical_datum = body.vertical_datum
        if body.vertical_offset_m is not None:
            v.vertical_offset_m = body.vertical_offset_m
        if not v.crs_wkt:
            raise ValueError("Choose a CRS")
        if v.meta.get("bounds"):
            # Fail before queueing if the data cannot lie in this CRS.
            rendering.Placement(v.crs_wkt, v.transform, v.vertical_offset_m).bounds(
                v.meta["bounds"]
            )
    except ValueError as e:
        db.rollback()
        raise HTTPException(422, str(e)) from e
    after = {
        "crs": describe(v.crs_wkt),
        "transform": v.transform,
        "vertical_offset_m": v.vertical_offset_m,
    }
    note(
        v,
        "georeference",
        method=body.method,
        quality=body.quality,
        before=before,
        after=after,
        user=str(a.user.id),
    )
    audit(
        db,
        a.user,
        "georeference",
        "dataset",
        ds.id,
        a.project,
        method=body.method,
        before=before,
        after=after,
    )
    ds.status = "pending"
    job = create_job(db, a.project, a.user, "render", {}, ds)
    db.refresh(ds)
    return dataset_out(ds, current_version(db, ds)) | {"job_id": job.id}


class ControlPoint(Body):
    source: Annotated[list[float], Field(min_length=3, max_length=3)]
    target: Annotated[list[float], Field(min_length=3, max_length=3)]


class SolveIn(Body):
    points: list[ControlPoint] = Field(min_length=3, max_length=500)
    with_scale: bool = True


@router.post("/georeference/solve")
def solve(a: Viewer, body: SolveIn) -> dict[str, Any]:
    """Fit a transform to control points. Nothing is stored; the user reviews the residuals."""
    return tf.solve_control_points(
        [p.source for p in body.points], [p.target for p in body.points], body.with_scale
    )


class ComposeIn(Body):
    translation: Annotated[list[float], Field(min_length=3, max_length=3)] = [0, 0, 0]
    rotation_deg: Annotated[list[float], Field(min_length=3, max_length=3)] = [0, 0, 0]
    scale: float = Field(default=1, gt=0, le=1e6)
    pivot: Annotated[list[float], Field(min_length=3, max_length=3)] = [0, 0, 0]


@router.post("/georeference/compose")
def compose(a: Viewer, body: ComposeIn) -> dict[str, Any]:
    return {
        "matrix": tf.compose(body.translation, body.rotation_deg, body.scale, body.pivot).tolist()
    }


@router.get("/datasets/{did}/components")
def components(
    a: Viewer, did: uuid.UUID, db: Db, q: str = "", limit: int = 100, offset: int = 0
) -> dict[str, Any]:
    ds = get_in_project(db, Dataset, did, a, "Dataset")
    if "components" not in ds.capabilities:
        raise HTTPException(422, "This dataset has no components")
    rows = component_index(version_dir(a.project.id, ds.id, ds.current_version) / "normalized")
    n = q.lower()
    hits = (
        [
            c
            for c in rows
            if n in c["name"].lower() or n in c["id"].lower() or n in c["type"].lower()
        ]
        if n
        else rows
    )
    limit = min(max(limit, 1), 1000)
    return {
        "total": len(hits),
        "items": [
            {k: c[k] for k in ("id", "name", "type")} for c in hits[max(offset, 0) :][:limit]
        ],
    }


def component_index(norm: Path) -> list[dict[str, Any]]:
    p = norm / "components.json"
    return _components(str(norm), p.stat().st_mtime_ns) if p.exists() else []


@lru_cache(maxsize=8)
def _components(norm: str, _mtime: int) -> list[dict[str, Any]]:
    return rendering.load_components(Path(norm))


@router.get("/datasets/{did}/components/{cid}")
def component(a: Viewer, did: uuid.UUID, cid: str, db: Db) -> dict[str, Any]:
    ds = get_in_project(db, Dataset, did, a, "Dataset")
    rows = component_index(version_dir(a.project.id, ds.id, ds.current_version) / "normalized")
    c = next((c for c in rows if c["id"] == cid), None)
    if c is None:
        raise HTTPException(404, "Component not found")
    return c | {"position": component_position(current_version(db, ds), c)}


def component_position(v: DatasetVersion, c: dict[str, Any]) -> list[float] | None:
    if not v.crs_wkt:
        return None
    b = np.array(c["bounds"])
    return rendering.Placement(v.crs_wkt, v.transform, v.vertical_offset_m)(
        (b[:3] + b[3:])[None] / 2
    )[0].tolist()


@router.get("/datasets/{did}/features")
def features(
    a: Viewer,
    did: uuid.UUID,
    db: Db,
    bbox: str | None = None,
    q: str | None = None,
    limit: int = 1000,
    offset: int = 0,
) -> dict[str, Any]:
    ds = get_in_project(db, Dataset, did, a, "Dataset")
    where = [Feature.dataset_id == ds.id, Feature.version == ds.current_version]
    if bbox:
        try:
            w, s, e, n = (float(x) for x in bbox.split(","))
        except ValueError as err:
            raise HTTPException(422, "bbox must be west,south,east,north") from err
        where.append(Feature.geom.op("&&")(func.ST_MakeEnvelope(w, s, e, n, 4326)))
    if q:
        where.append(Feature.name.icontains(q, autoescape=True))
    total = db.scalar(select(func.count()).select_from(Feature).where(*where)) or 0
    rows = db.scalars(
        select(Feature)
        .where(*where)
        .order_by(Feature.fid)
        .limit(min(max(limit, 1), 5000))
        .offset(max(offset, 0))
    )
    fc = collection(
        [
            feature(from_db(f.geom), id=str(f.id), name=f.name, **{"attributes": f.props})
            for f in rows
        ]
    )
    return fc | {"total": total}


@router.get("/datasets/{did}/features/{fid}")
def one_feature(a: Viewer, did: uuid.UUID, fid: uuid.UUID, db: Db) -> dict[str, Any]:
    ds = get_in_project(db, Dataset, did, a, "Dataset")
    f = db.get(Feature, fid)
    if f is None or f.dataset_id != ds.id:
        raise HTTPException(404, "Feature not found")
    return feature(from_db(f.geom), id=str(f.id), name=f.name, attributes=f.props)


# --- Tiles and files -----------------------------------------------------------------------------

CACHE = {"Cache-Control": "private, max-age=300"}
Z = Annotated[int, Field(ge=0, le=24)]


@router.get("/datasets/{did}/v{number}/mvt/{z}/{x}/{y}.pbf")
def mvt(a: Viewer, did: uuid.UUID, number: int, z: Z, x: int, y: int, db: Db) -> Response:
    ds = get_in_project(db, Dataset, did, a, "Dataset")
    if not (0 <= x < 2**z and 0 <= y < 2**z):
        raise HTTPException(404, "Tile outside the grid")
    data = db.scalar(
        text(
            """
            WITH b AS (SELECT ST_TileEnvelope(:z, :x, :y) AS e),
            t AS (
              SELECT f.id::text AS id, f.name,
                     ST_AsMVTGeom(ST_Transform(ST_Force2D(f.geom), 3857), b.e) AS geom
              FROM feature f, b
              WHERE f.dataset_id = :d AND f.version = :v
                AND f.geom && ST_Transform(ST_Expand(b.e, (ST_XMax(b.e) - ST_XMin(b.e)) * 0.02), 4326)
              LIMIT 50000
            )
            SELECT ST_AsMVT(t, 'features') FROM t WHERE geom IS NOT NULL
            """
        ),
        {"z": z, "x": x, "y": y, "d": ds.id, "v": number},
    )
    return Response(
        bytes(data or b""), media_type="application/vnd.mapbox-vector-tile", headers=CACHE
    )


def _raster(a: Any, did: uuid.UUID, db: Db) -> tuple[Dataset, DatasetVersion, Path]:
    ds = get_in_project(db, Dataset, did, a, "Dataset")
    if ds.kind != "raster" or ds.status != "ready":
        raise HTTPException(404, "No raster available")
    return (
        ds,
        current_version(db, ds),
        version_dir(a.project.id, ds.id, ds.current_version) / "normalized" / "raster.tif",
    )


def _empty_png() -> bytes:
    from io import BytesIO

    from PIL import Image

    buf = BytesIO()
    Image.new("RGBA", (1, 1), (0, 0, 0, 0)).save(buf, "PNG")
    return buf.getvalue()


EMPTY_PNG = _empty_png()


def _tile(
    path: Path,
    z: int,
    x: int,
    y: int,
    style: str,
    lo: float,
    hi: float,
    palette: str,
    size: int = 256,
) -> Response:

    with Reader(str(path)) as r:
        try:
            single = r.dataset.count < 3
            indexed = r.dataset.colorinterp[0].name == "palette"
            img = r.tile(
                x,
                y,
                z,
                tilesize=size,
                indexes=1 if single else (1, 2, 3),
                buffer=1 if style == "hillshade" else None,
                resampling_method="nearest" if indexed else "bilinear",
            )
        except TileOutsideBounds:
            return Response(EMPTY_PNG, media_type="image/png", headers=CACHE)
        if img.array.mask.any() and not indexed:
            # Interpolation mixed the outermost pixels with nothing, which drew a dark outline.
            from scipy.ndimage import binary_dilation

            gone = binary_dilation(np.ma.getmaskarray(img.array).any(0), iterations=1)
            img.array = np.ma.MaskedArray(img.array.data, np.broadcast_to(gone, img.array.shape))
        if indexed:
            return Response(img.render(colormap=r.colormap), media_type="image/png", headers=CACHE)
        eight_bit = r.dataset.dtypes[0] == "uint8"
    if style == "hillshade":
        # Ground size of a Web Mercator pixel at this latitude.
        lat = math.atan(math.sinh(math.pi * (1 - 2 * (y + 0.5) / 2**z)))
        cell = 40075016.68 * math.cos(lat) / (size * 2**z)
        band = img.array[0].astype("f8").filled(np.nan)
        dy, dx = np.gradient(band, cell)
        slope, aspect = np.arctan(np.hypot(dx, dy)), np.arctan2(dy, -dx)
        az, alt = np.radians(360 - 315 + 90), np.radians(45)
        shade = np.sin(alt) * np.cos(slope) + np.cos(alt) * np.sin(slope) * np.cos(az - aspect)
        shade = shade[1:-1, 1:-1]
        from io import BytesIO

        from PIL import Image

        g = (np.nan_to_num(shade).clip(0, 1) * 255).astype("u1")
        buf = BytesIO()
        Image.fromarray(
            np.dstack([g, np.where(np.isfinite(shade), 255, 0).astype("u1")]), "LA"
        ).save(buf, "PNG")
        return Response(buf.getvalue(), media_type="image/png", headers=CACHE)
    if single or not eight_bit:
        img.rescale(((lo, hi if hi > lo else lo + 1),))
    if eight_bit and not single and not np.ma.getmaskarray(img.array).any():
        # Photos: five times smaller and faster than PNG. The stored file keeps every pixel.
        jpeg = img.render(img_format="JPEG", add_mask=False, quality=92, subsampling=0)
        return Response(jpeg, media_type="image/jpeg", headers=CACHE)
    return Response(
        img.render(colormap=cmap.get(palette) if single else None),
        media_type="image/png",
        headers=CACHE,
    )


@router.get("/datasets/{did}/v{number}/tiles/{z}/{x}/{y}.png")
def raster_tile(
    a: Viewer,
    did: uuid.UUID,
    number: int,
    z: Z,
    x: int,
    y: int,
    db: Db,
    style: Literal["color", "hillshade"] = "color",
    large: bool = False,
) -> Response:
    """Map tile of 256 pixels, or 512 with `large`: as sharp as the next level, in fewer requests."""
    _, v, path = _raster(a, did, db)
    palette = "viridis" if v.meta["role"] == "dem" else "gray"
    return _tile(
        path,
        z,
        x,
        y,
        style if v.meta["role"] == "dem" else "color",
        v.meta["p02"],
        v.meta["p98"],
        palette,
        512 if large else 256,
    )


def _dem(a: Any, did: uuid.UUID, db: Db) -> tuple[DatasetVersion, Path]:
    ds, v, path = _raster(a, did, db)
    if "terrain" not in ds.capabilities:
        raise HTTPException(422, "Only elevation models can be used as terrain")
    return v, path


@router.get("/datasets/{did}/v{number}/terrain/layer.json")
def terrain_layer(a: Viewer, did: uuid.UUID, number: int, db: Db) -> dict[str, Any]:
    """Describes the elevation model to CesiumTerrainProvider."""
    v, _ = _dem(a, did, db)
    b = v.render["bounds"]
    degrees = (b[3] - b[0]) * math.cos(math.radians((b[1] + b[4]) / 2))
    finest = qmesh.finest_level(degrees * 111_320 / v.meta["width"])
    ds = db.get_one(Dataset, did)
    return {
        "tilejson": "2.1.0",
        "format": "quantized-mesh-1.0",
        "version": f"{number}.0.0",
        "scheme": "tms",
        "projection": "EPSG:4326",
        "attribution": ds.attribution or "",
        # The query changes with the height correction, so old tiles are not reused.
        "tiles": ["{z}/{x}/{y}.terrain?h=" + str(v.vertical_offset_m)],
        "bounds": [-180, -90, 180, 90],
        "extensions": ["octvertexnormals"],
        "available": qmesh.available(b, finest),
    }


@router.get("/datasets/{did}/v{number}/terrain/{z}/{x}/{y}.terrain")
def terrain(a: Viewer, did: uuid.UUID, number: int, z: Z, x: int, y: int, db: Db) -> Response:
    """Quantized-mesh tile with normals. Outside the model the ground is flat at its lowest height."""
    v, path = _dem(a, did, db)
    if not (0 <= x < 2 ** (z + 1) and 0 <= y < 2**z):
        raise HTTPException(404, "No such tile")
    n, size = qmesh.POSTS + 2, 180 / 2**z
    step = size / (qmesh.POSTS - 1)
    west, south = -180 + x * size, -90 + y * size
    b = v.render["bounds"]
    grid = np.full((n, n), b[2], dtype="f8")
    if west < b[3] and west + size > b[0] and south < b[4] and south + size > b[1]:
        # Heights belong to grid posts, so the box reaches half a spacing beyond the outer ones.
        h = 1.5 * step
        box = (west - h, max(south - h, -90), west + size + h, min(south + size + h, 90))
        with Reader(str(path)) as r:
            img = r.part(
                box,
                dst_crs="EPSG:4326",
                bounds_crs="EPSG:4326",
                width=n,
                height=n,
                indexes=1,
                resampling_method="bilinear",
            )
        heights = np.ma.masked_invalid(img.array[0].astype("f8")) + v.vertical_offset_m
        grid = heights.filled(b[2])[::-1]
    return Response(
        qmesh.encode(grid, west, south, size),
        media_type="application/vnd.quantized-mesh",
        headers=CACHE,
    )


MEDIA = {
    ".json": "application/json",
    ".pnts": "application/octet-stream",
    ".b3dm": "application/octet-stream",
    ".glb": "model/gltf-binary",
    ".jpg": "image/jpeg",
    ".png": "image/png",
    ".bin": "application/octet-stream",
}


def serve(base: Path, path: str) -> FileResponse:
    try:
        f = resolve_inside(base, path)
    except StorageError as e:
        raise HTTPException(404, "File not found") from e
    if not f.is_file():
        raise HTTPException(404, "File not found")
    # Everything unknown is an opaque download: uploaded packages may contain HTML or SVG.
    return FileResponse(
        f, media_type=MEDIA.get(f.suffix.lower(), "application/octet-stream"), headers=CACHE
    )


@router.get("/datasets/{did}/v{number}/files/{path:path}")
def dataset_file(a: Viewer, did: uuid.UUID, number: int, path: str, db: Db) -> FileResponse:
    ds = get_in_project(db, Dataset, did, a, "Dataset")
    return serve(version_dir(a.project.id, ds.id, number) / "render", path)


@router.get("/datasets/{did}/download")
def download(a: Viewer, did: uuid.UUID, db: Db) -> FileResponse:
    ds = get_in_project(db, Dataset, did, a, "Dataset")
    v = current_version(db, ds)
    f = version_dir(a.project.id, ds.id, v.number) / "raw" / v.filename
    if not f.is_file():
        raise HTTPException(404, "File not found")
    return FileResponse(f, media_type="application/octet-stream", filename=v.filename)


@router.get("/results/{rid}/files/{path:path}")
def result_file(a: Viewer, rid: uuid.UUID, path: str, db: Db) -> FileResponse:
    r = get_in_project(db, AnalysisResult, rid, a, "Result")
    return serve(project_dir(a.project.id) / "results" / str(r.id), path)


@router.get("/results/{rid}/tiles/{z}/{x}/{y}.png")
def result_tile(a: Viewer, rid: uuid.UUID, z: Z, x: int, y: int, db: Db) -> Response:
    r = get_in_project(db, AnalysisResult, rid, a, "Result")
    info = r.payload.get("artifacts", {}).get("raster")
    if not info:
        raise HTTPException(404, "The result has no raster")
    lo, hi = info["range"]
    return _tile(
        project_dir(a.project.id) / "results" / str(r.id) / info["path"],
        z,
        x,
        y,
        "color",
        lo,
        hi,
        "rdbu",
    )


# --- Layers, surveys, sites ----------------------------------------------------------------------


class LayerPatch(Body):
    name: str | None = Field(default=None, min_length=1, max_length=300)
    visible: bool | None = None
    opacity: float | None = Field(default=None, ge=0, le=1)
    position: int | None = Field(default=None, ge=0, le=100_000)
    style: dict[str, Any] | None = Field(default=None, max_length=50)


def _layer(x: Layer) -> dict[str, Any]:
    return {
        "id": x.id,
        "dataset_id": x.dataset_id,
        "result_id": x.result_id,
        "name": x.name,
        "visible": x.visible,
        "opacity": x.opacity,
        "position": x.position,
        "style": x.style,
    }


@router.get("/layers")
def layers(a: Viewer, db: Db) -> list[dict[str, Any]]:
    return [
        _layer(x)
        for x in db.scalars(
            select(Layer).where(Layer.project_id == a.project.id).order_by(Layer.position)
        )
    ]


@router.patch("/layers/{lid}")
def update_layer(a: Editor, lid: uuid.UUID, body: LayerPatch, db: Db) -> dict[str, Any]:
    x = get_in_project(db, Layer, lid, a, "Layer")
    patch(x, body.model_dump(exclude_none=True))
    db.commit()
    return _layer(x)


class SurveyIn(Body):
    name: str = Field(min_length=1, max_length=200)
    captured_on: date
    site_id: uuid.UUID | None = None
    method: str = Field(default="", max_length=100)
    accuracy_m: float | None = Field(default=None, gt=0, le=1000)
    notes: str = Field(default="", max_length=5000)


def _survey(s: Survey) -> dict[str, Any]:
    return {
        "id": s.id,
        "name": s.name,
        "captured_on": s.captured_on,
        "site_id": s.site_id,
        "method": s.method,
        "accuracy_m": s.accuracy_m,
        "notes": s.notes,
    }


class SiteIn(Body):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=5000)
    geometry: dict[str, Any] | None = None


def _site(s: Site) -> dict[str, Any]:
    return {
        "id": str(s.id),
        "name": s.name,
        "description": s.description,
        "geometry": from_db(s.geom),
    }


@router.get("/sites")
def sites(a: Viewer, db: Db) -> list[dict[str, Any]]:
    rows = db.scalars(select(Site).where(Site.project_id == a.project.id).order_by(Site.name))
    return [_site(s) for s in rows]


@router.post("/sites", status_code=201)
def add_site(a: Editor, body: SiteIn, db: Db) -> dict[str, Any]:
    s = Site(
        project_id=a.project.id,
        name=body.name,
        description=body.description,
        geom=to_db(body.geometry),
    )
    db.add(s)
    db.flush()
    audit(db, a.user, "create", "site", s.id, a.project, name=s.name)
    db.commit()
    return _site(s)


@router.put("/sites/{sid}")
def update_site(a: Editor, sid: uuid.UUID, body: SiteIn, db: Db) -> dict[str, Any]:
    s = get_in_project(db, Site, sid, a, "Site")
    changes = patch(s, {"name": body.name, "description": body.description})
    s.geom = to_db(body.geometry)
    audit(db, a.user, "update", "site", s.id, a.project, changes=changes)
    db.commit()
    return _site(s)


@router.delete("/sites/{sid}", status_code=204)
def delete_site(a: Editor, sid: uuid.UUID, db: Db) -> None:
    """Assets and surveys at the site stay; they only lose the reference."""
    s = get_in_project(db, Site, sid, a, "Site")
    audit(db, a.user, "delete", "site", s.id, a.project, name=s.name)
    db.delete(s)
    db.commit()


@router.get("/surveys")
def surveys(a: Viewer, db: Db) -> list[dict[str, Any]]:
    return [
        _survey(s)
        for s in db.scalars(
            select(Survey).where(Survey.project_id == a.project.id).order_by(Survey.captured_on)
        )
    ]


@router.post("/surveys", status_code=201)
def add_survey(a: Editor, body: SurveyIn, db: Db) -> dict[str, Any]:
    check_ref(db, Site, body.site_id, a, "The site")
    s = Survey(project_id=a.project.id, **body.model_dump())
    db.add(s)
    db.flush()
    audit(db, a.user, "create", "survey", s.id, a.project, name=s.name)
    db.commit()
    return _survey(s)


@router.put("/surveys/{sid}")
def update_survey(a: Editor, sid: uuid.UUID, body: SurveyIn, db: Db) -> dict[str, Any]:
    s = get_in_project(db, Survey, sid, a, "Survey")
    check_ref(db, Site, body.site_id, a, "The site")
    audit(db, a.user, "update", "survey", s.id, a.project, changes=patch(s, body.model_dump()))
    db.commit()
    return _survey(s)


@router.delete("/surveys/{sid}", status_code=204)
def delete_survey(a: Editor, sid: uuid.UUID, db: Db) -> None:
    s = get_in_project(db, Survey, sid, a, "Survey")
    audit(db, a.user, "delete", "survey", s.id, a.project, name=s.name)
    db.delete(s)
    db.commit()


@router.get("/suggest-crs")
def suggest(
    a: Viewer,
    lon: Annotated[float, Query(ge=-180, le=180)],
    lat: Annotated[float, Query(ge=-84, le=84)],
) -> dict[str, Any]:
    epsg = suggest_metric_epsg(lon, lat)
    return {"epsg": epsg, "name": parse_crs(str(epsg)).name}
