"""Measurements, analyses, jobs, results, reports and bookmarks."""

import csv
import io
import json
import shutil
import uuid
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Response
from fastapi.responses import FileResponse
from geoalchemy2.shape import to_shape
from pydantic import Field, ValidationError
from sqlalchemy import select

from .. import reports
from ..analysis import TOOLS, execute
from ..audit import audit, patch
from ..geo import measure as ms
from ..geo.crs import require_metric
from ..geometry import from_db, to_db
from ..jobs import FINAL, create_job, enqueue
from ..models import (
    AnalysisJob,
    AnalysisResult,
    Asset,
    AssetType,
    Attachment,
    Bookmark,
    Defect,
    Inspection,
    InspectionTemplate,
    MaintenanceTask,
    Measurement,
    Report,
    Survey,
    User,
)
from ..security import Access, Db, Editor, Inspector, Viewer, check_ref, get_in_project
from ..storage import project_dir
from .accounts import Body
from .assets import csv_safe
from .inspections import defect_out

router = APIRouter(prefix="/projects/{pid}")


# --- Measurements --------------------------------------------------------------------------------


class MeasureIn(Body):
    kind: Literal["distance", "area", "height"]
    coordinates: list[list[float]] = Field(min_length=2, max_length=5000)


class MeasurementIn(MeasureIn):
    name: str = Field(min_length=1, max_length=300)
    asset_id: uuid.UUID | None = None
    inspection_id: uuid.UUID | None = None


def _measure(a: Access, body: MeasureIn) -> dict[str, Any]:
    crs = require_metric(a.project.metric_epsg) if a.project.metric_epsg else None
    fn = {"distance": ms.distance, "area": ms.area, "height": ms.height}[body.kind]
    out = fn(body.coordinates, crs)
    out["engineering_epsg"] = a.project.metric_epsg
    return out


@router.post("/measure")
def measure(a: Viewer, body: MeasureIn) -> dict[str, Any]:
    return _measure(a, body)


def _measurement(m: Measurement) -> dict[str, Any]:
    return {
        "id": m.id,
        "name": m.name,
        "kind": m.kind,
        "result": m.result,
        "asset_id": m.asset_id,
        "inspection_id": m.inspection_id,
        "geometry": from_db(m.geom),
        "created_at": m.created_at,
    }


@router.get("/measurements")
def measurements(a: Viewer, db: Db) -> list[dict[str, Any]]:
    return [
        _measurement(m)
        for m in db.scalars(
            select(Measurement)
            .where(Measurement.project_id == a.project.id)
            .order_by(Measurement.created_at.desc())
            .limit(1000)
        )
    ]


@router.post("/measurements", status_code=201)
def save_measurement(a: Inspector, body: MeasurementIn, db: Db) -> dict[str, Any]:
    """The server recomputes the value, so a stored result always matches its geometry."""
    check_ref(db, Asset, body.asset_id, a, "The asset")
    check_ref(db, Inspection, body.inspection_id, a, "The inspection")
    c = [[*p, 0.0][:3] for p in body.coordinates]
    ring = c if c[0] == c[-1] else [*c, c[0]]
    geo = (
        {"type": "Polygon", "coordinates": [ring]}
        if body.kind == "area"
        else {"type": "LineString", "coordinates": c}
    )
    m = Measurement(
        project_id=a.project.id,
        created_by=a.user.id,
        name=body.name,
        kind=body.kind,
        asset_id=body.asset_id,
        inspection_id=body.inspection_id,
        result=_measure(a, body),
        geom=to_db(geo),
    )
    db.add(m)
    db.flush()
    audit(db, a.user, "create", "measurement", m.id, a.project, name=m.name)
    db.commit()
    db.refresh(m)
    return _measurement(m)


@router.delete("/measurements/{mid}", status_code=204)
def delete_measurement(a: Inspector, mid: uuid.UUID, db: Db) -> None:
    m = get_in_project(db, Measurement, mid, a, "Measurement")
    if m.created_by != a.user.id:
        a.require("editor")
    audit(db, a.user, "delete", "measurement", m.id, a.project, name=m.name)
    db.delete(m)
    db.commit()


# --- Analyses ------------------------------------------------------------------------------------


@router.get("/analysis/tools")
def tools(a: Viewer) -> list[dict[str, Any]]:
    return [
        {
            "key": t.key,
            "label": t.label,
            "description": t.description,
            "interactive": t.sync,
            "needs_metric_crs": t.needs_metric_crs,
            "available": bool(a.project.metric_epsg) or not t.needs_metric_crs,
            "capability": t.capability,
            "schema": t.params.model_json_schema(),
        }
        for t in TOOLS.values()
    ]


class AnalysisIn(Body):
    params: dict[str, Any]
    name: str | None = Field(default=None, max_length=300)
    save: bool = True


@router.post("/analysis/{key}")
def analyse(a: Viewer, key: str, body: AnalysisIn, db: Db, response: Response) -> dict[str, Any]:
    t = TOOLS.get(key)
    if t is None:
        raise HTTPException(404, "Unknown analysis")
    save = body.save and a.role != "viewer"
    if not t.sync:
        a.require("editor")
    try:
        parsed = t.params.model_validate(body.params)
        if t.needs_metric_crs:
            require_metric(a.project.metric_epsg)
        if t.sync:
            result, _ = execute(db, a.project, key, body.params, body.name, save=save)
            db.commit()
            return {"result": result_out(result)}
    except ValidationError as e:
        errors = [f"{'.'.join(str(p) for p in x['loc'])}: {x['msg']}" for x in e.errors()]
        raise HTTPException(422, "; ".join(errors)) from e
    job = create_job(
        db,
        a.project,
        a.user,
        f"analysis:{key}",
        {"params": parsed.model_dump(mode="json"), "name": body.name},
    )
    response.status_code = 202
    return {"job": job_out(job)}


def result_out(r: AnalysisResult, full: bool = True) -> dict[str, Any]:
    out = {
        "id": r.id,
        "tool": r.tool,
        "name": r.name,
        "job_id": r.job_id,
        "created_at": r.created_at,
    }
    if full:
        return out | {"params": r.params, **r.payload}
    return out | {
        "artifacts": r.payload.get("artifacts", {}),
        "warnings": len(r.payload.get("warnings", [])),
    }


@router.get("/results")
def results(a: Viewer, db: Db, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
    q = (
        select(AnalysisResult)
        .where(AnalysisResult.project_id == a.project.id)
        .order_by(AnalysisResult.created_at.desc())
    )
    return [
        result_out(r, False)
        for r in db.scalars(q.limit(min(max(limit, 1), 500)).offset(max(offset, 0)))
    ]


@router.get("/results/{rid}")
def result(a: Viewer, rid: uuid.UUID, db: Db) -> dict[str, Any]:
    return result_out(get_in_project(db, AnalysisResult, rid, a, "Result"))


@router.delete("/results/{rid}", status_code=204)
def delete_result(a: Editor, rid: uuid.UUID, db: Db) -> None:
    r = get_in_project(db, AnalysisResult, rid, a, "Result")
    audit(db, a.user, "delete", "result", r.id, a.project, name=r.name)
    db.delete(r)
    db.commit()
    shutil.rmtree(project_dir(a.project.id) / "results" / str(rid), ignore_errors=True)


@router.get("/results/{rid}/export")
def export_result(
    a: Viewer, rid: uuid.UUID, db: Db, format: Literal["json", "csv", "geojson"] = "json"
) -> Response:
    r = get_in_project(db, AnalysisResult, rid, a, "Result")
    head = {"Content-Disposition": f'attachment; filename="{r.tool}-{str(r.id)[:8]}.{format}"'}
    if format == "json":
        return Response(
            json.dumps(result_out(r), default=str, ensure_ascii=False, indent=2),
            media_type="application/json",
            headers=head,
        )
    if format == "geojson":
        if not r.payload.get("overlay"):
            raise HTTPException(422, "This result has no geometry")
        return Response(
            json.dumps(r.payload["overlay"], ensure_ascii=False),
            media_type="application/geo+json",
            headers=head,
        )
    buf = io.StringIO()
    w = csv.writer(buf)
    table, series = r.payload.get("table"), r.payload.get("series")
    if table:
        keys = list(dict.fromkeys(k for row in table for k in row))
        w.writerow(keys)
        w.writerows([[csv_safe(row.get(k)) for k in keys] for row in table])
    elif series and series["kind"] == "histogram":
        w.writerow(["from", "to", "count"])
        w.writerows(zip(series["edges"][:-1], series["edges"][1:], series["counts"], strict=True))
    elif series:
        w.writerow(["series", series["x_label"], series["y_label"]])
        for s in series["lines"]:
            w.writerows([csv_safe(s["name"]), x, y] for x, y in zip(s["x"], s["y"], strict=True))
    else:
        w.writerow(["quantity", "value"])
        w.writerows(reports.flatten(r.payload["values"]))
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8", headers=head)


# --- Jobs ----------------------------------------------------------------------------------------


def job_out(j: AnalysisJob) -> dict[str, Any]:
    keys = (
        "id",
        "kind",
        "status",
        "progress",
        "message",
        "error",
        "dataset_id",
        "attempts",
        "created_at",
        "started_at",
        "finished_at",
    )
    return {k: getattr(j, k) for k in keys}


@router.get("/jobs")
def jobs(a: Viewer, db: Db, limit: int = 50) -> list[dict[str, Any]]:
    q = (
        select(AnalysisJob, AnalysisResult.id)
        .outerjoin(AnalysisResult, AnalysisResult.job_id == AnalysisJob.id)
        .where(AnalysisJob.project_id == a.project.id)
    )
    return [
        job_out(j) | {"result_id": r}
        for j, r in db.execute(
            q.order_by(AnalysisJob.created_at.desc()).limit(min(max(limit, 1), 200))
        )
    ]


@router.get("/jobs/{jid}")
def job(a: Viewer, jid: uuid.UUID, db: Db) -> dict[str, Any]:
    j = get_in_project(db, AnalysisJob, jid, a, "Job")
    return job_out(j) | {
        "result_id": db.scalar(select(AnalysisResult.id).where(AnalysisResult.job_id == j.id))
    }


@router.post("/jobs/{jid}/cancel")
def cancel(a: Editor, jid: uuid.UUID, db: Db) -> dict[str, Any]:
    get_in_project(db, AnalysisJob, jid, a, "Job")
    j = db.scalars(
        select(AnalysisJob)
        .where(AnalysisJob.id == jid)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one()
    if j.status in FINAL:
        raise HTTPException(409, f"The job is already {j.status}")
    j.cancel_requested = True
    audit(db, a.user, "cancel", "job", j.id, a.project, kind=j.kind)
    db.commit()
    return job_out(j)


@router.post("/jobs/{jid}/retry")
def retry(a: Editor, jid: uuid.UUID, db: Db) -> dict[str, Any]:
    get_in_project(db, AnalysisJob, jid, a, "Job")
    j = db.scalars(
        select(AnalysisJob)
        .where(AnalysisJob.id == jid)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one()
    if j.status not in ("failed", "cancelled"):
        raise HTTPException(409, "Only failed or cancelled jobs can be retried")
    j.status, j.cancel_requested, j.error, j.progress, j.attempts, j.message = (
        "queued",
        False,
        None,
        0.0,
        0,
        "",
    )
    audit(db, a.user, "retry", "job", j.id, a.project, kind=j.kind)
    db.commit()
    enqueue(j.id)
    db.refresh(j)
    return job_out(j)


# --- Reports -------------------------------------------------------------------------------------


class ReportIn(Body):
    kind: Literal["inspection", "analysis", "inventory"]
    entity_id: uuid.UUID | None = None


def _pos(geom: Any) -> str | None:
    if geom is None:
        return None
    from shapely import get_coordinates

    c = get_coordinates(to_shape(geom), include_z=True).mean(0)
    return f"{c[0]:.7f}, {c[1]:.7f}, {c[2]:.2f} m"


def _photos(db: Db, a: Access, entity: str, eid: uuid.UUID) -> list[Any]:
    q = select(Attachment).where(
        Attachment.project_id == a.project.id,
        Attachment.entity_type == entity,
        Attachment.entity_id == eid,
        Attachment.content_type.like("image/%"),
    )
    return [(project_dir(a.project.id) / x.path, x.filename) for x in db.scalars(q.limit(20))]


@router.post("/reports", status_code=201)
def create_report(a: Inspector, body: ReportIn, db: Db) -> dict[str, Any]:
    rid = uuid.uuid4()
    path = project_dir(a.project.id) / "reports" / f"{rid}.pdf"
    subtitle = f"Project: {a.project.name}"
    types = {
        t.id: t.name
        for t in db.scalars(select(AssetType).where(AssetType.project_id == a.project.id))
    }
    if body.kind != "inventory" and body.entity_id is None:
        raise HTTPException(422, "Choose what to report on")
    target = body.entity_id or a.project.id  # inventories cover the whole project
    if body.kind == "inspection":
        i = get_in_project(db, Inspection, target, a, "Inspection")
        asset = db.get_one(Asset, i.asset_id)
        t = db.get(InspectionTemplate, i.template_id) if i.template_id else None
        labels = {
            f["key"]: f"{f['label']}{' (' + f['unit'] + ')' if f.get('unit') else ''}"
            for f in (t.fields if t else [])
        }
        found = db.scalars(
            select(Defect).where(Defect.inspection_id == i.id).order_by(Defect.created_at)
        ).all()
        work = (
            db.scalars(
                select(MaintenanceTask).where(MaintenanceTask.defect_id.in_([d.id for d in found]))
            ).all()
            if found
            else []
        )
        inspector = db.get(User, i.inspector_id) if i.inspector_id else None
        survey = db.get(Survey, i.survey_id) if i.survey_id else None
        yes = lambda v: {True: "yes", False: "no"}.get(v, v) if isinstance(v, bool) else v  # noqa: E731
        title = f"Inspection report: {i.title}"
        story = reports.inspection_story(
            {
                "inspection": i,
                "asset": asset,
                "type_name": types.get(asset.type_id) if asset.type_id else None,
                "position": _pos(asset.geom),
                "inspector": inspector and inspector.name,
                "survey": survey and f"{survey.name} ({survey.captured_on})",
                "answers": [[labels.get(k, k), yes(v)] for k, v in i.answers.items()],
                "defects": [
                    defect_out(d)
                    | {"position": _pos(d.geom), "photos": _photos(db, a, "defect", d.id)}
                    for d in found
                ],
                "tasks": [[w.title, w.priority, w.due_on, w.status, w.resolution] for w in work],
                "photos": _photos(db, a, "inspection", i.id),
            }
        )
    elif body.kind == "analysis":
        r = get_in_project(db, AnalysisResult, target, a, "Result")
        title, story = f"Analysis report: {r.name}", reports.analysis_story(r)
    else:
        rows = list(
            db.scalars(
                select(Asset)
                .where(Asset.project_id == a.project.id)
                .order_by(Asset.code)
                .limit(5001)
            )
        )
        if len(rows) > 5000:
            raise HTTPException(
                422, "The PDF inventory is limited to 5,000 assets. Use the CSV export."
            )
        title, story = "Asset inventory", reports.inventory_story(rows, types)
    reports.build(path, title, subtitle, story)
    rep = Report(
        id=rid,
        project_id=a.project.id,
        created_by=a.user.id,
        kind=body.kind,
        entity_id=body.entity_id,
        title=title[:300],
        path=f"reports/{rid}.pdf",
    )
    db.add(rep)
    audit(db, a.user, "create", "report", rid, a.project, title=title)
    db.commit()
    db.refresh(rep)
    return {"id": rep.id, "kind": rep.kind, "title": rep.title, "created_at": rep.created_at}


@router.get("/reports")
def list_reports(a: Viewer, db: Db) -> list[dict[str, Any]]:
    q = (
        select(Report)
        .where(Report.project_id == a.project.id)
        .order_by(Report.created_at.desc())
        .limit(200)
    )
    return [
        {"id": r.id, "kind": r.kind, "title": r.title, "created_at": r.created_at}
        for r in db.scalars(q)
    ]


@router.get("/reports/{rid}")
def report_file(a: Viewer, rid: uuid.UUID, db: Db) -> FileResponse:
    r = get_in_project(db, Report, rid, a, "Report")
    return FileResponse(
        project_dir(a.project.id) / r.path,
        media_type="application/pdf",
        filename=f"{r.kind}-{str(r.id)[:8]}.pdf",
    )


# --- Bookmarks -----------------------------------------------------------------------------------


class BookmarkIn(Body):
    name: str = Field(min_length=1, max_length=200)
    camera: dict[str, float] = Field(max_length=20)


@router.get("/bookmarks")
def bookmarks(a: Viewer, db: Db) -> list[dict[str, Any]]:
    q = select(Bookmark).where(Bookmark.project_id == a.project.id).order_by(Bookmark.name)
    return [{"id": b.id, "name": b.name, "camera": b.camera} for b in db.scalars(q)]


@router.post("/bookmarks", status_code=201)
def add_bookmark(a: Inspector, body: BookmarkIn, db: Db) -> dict[str, Any]:
    b = Bookmark(project_id=a.project.id, **body.model_dump())
    db.add(b)
    db.commit()
    return {"id": b.id, "name": b.name, "camera": b.camera}


@router.patch("/bookmarks/{bid}")
def rename_bookmark(a: Inspector, bid: uuid.UUID, body: BookmarkIn, db: Db) -> dict[str, Any]:
    b = get_in_project(db, Bookmark, bid, a, "Bookmark")
    patch(b, body.model_dump())
    db.commit()
    return {"id": b.id, "name": b.name, "camera": b.camera}


@router.delete("/bookmarks/{bid}", status_code=204)
def delete_bookmark(a: Inspector, bid: uuid.UUID, db: Db) -> None:
    db.delete(get_in_project(db, Bookmark, bid, a, "Bookmark"))
    db.commit()
