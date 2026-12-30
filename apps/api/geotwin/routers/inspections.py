"""Inspection lifecycle: templates, inspections, defects, maintenance tasks."""

import uuid
from datetime import date, timedelta
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import Field, field_validator
from sqlalchemy import case, select

from ..audit import audit, patch
from ..fields import FieldDef, unique_keys, validate_values
from ..geometry import from_db, to_db
from ..models import Asset, Defect, Inspection, InspectionTemplate, MaintenanceTask, Survey
from ..security import (
    Access,
    Db,
    Editor,
    Inspector,
    Viewer,
    check_member,
    check_ref,
    get_in_project,
)
from .accounts import Body
from .assets import Condition, _unique_name

router = APIRouter(prefix="/projects/{pid}")
Severity = Literal["low", "medium", "high", "critical"]

INSPECTION_FLOW = {
    "draft": ("in_progress", "cancelled"),
    "in_progress": ("completed", "cancelled"),
    "completed": ("approved", "in_progress"),
    "approved": (),
    "cancelled": ("draft",),
}
DEFECT_FLOW = {
    "open": ("confirmed", "rejected"),
    "confirmed": ("in_repair", "rejected"),
    "in_repair": ("resolved", "confirmed"),
    "resolved": ("verified", "in_repair"),
    "verified": ("open",),
    "rejected": ("open",),
}
TASK_FLOW = {
    "open": ("assigned", "in_progress", "cancelled"),
    "assigned": ("in_progress", "open", "cancelled"),
    "in_progress": ("resolved", "assigned", "cancelled"),
    "resolved": ("verified", "in_progress"),
    "verified": (),
    "cancelled": ("open",),
}


def step(flow: dict[str, tuple[str, ...]], old: str, new: str) -> None:
    if new != old and new not in flow[old]:
        allowed = ", ".join(flow[old]) or "nothing (final)"
        raise HTTPException(409, f"Cannot go from '{old}' to '{new}'. Allowed: {allowed}")


@router.get("/workflow")
def workflow(a: Viewer) -> dict[str, Any]:
    return {"inspection": INSPECTION_FLOW, "defect": DEFECT_FLOW, "task": TASK_FLOW}


# --- Templates -----------------------------------------------------------------------------------


class TemplateIn(Body):
    name: str = Field(min_length=1, max_length=200)
    fields: list[FieldDef] = Field(default_factory=list, max_length=200)
    defect_classes: list[str] = Field(default_factory=list, max_length=200)
    interval_days: int | None = Field(default=None, ge=1, le=36500)
    _unique = field_validator("fields")(unique_keys)


def _template(t: InspectionTemplate) -> dict[str, Any]:
    return {
        "id": t.id,
        "name": t.name,
        "fields": t.fields,
        "defect_classes": t.defect_classes,
        "interval_days": t.interval_days,
    }


@router.get("/inspection-templates")
def templates(a: Viewer, db: Db) -> list[dict[str, Any]]:
    return [
        _template(t)
        for t in db.scalars(
            select(InspectionTemplate)
            .where(InspectionTemplate.project_id == a.project.id)
            .order_by(InspectionTemplate.name)
        )
    ]


@router.post("/inspection-templates", status_code=201)
def add_template(a: Editor, body: TemplateIn, db: Db) -> dict[str, Any]:
    t = InspectionTemplate(project_id=a.project.id, **body.model_dump())
    db.add(t)
    _unique_name(db, "A template with this name")
    audit(db, a.user, "create", "inspection_template", t.id, a.project, name=t.name)
    db.commit()
    return _template(t)


@router.put("/inspection-templates/{tid}")
def update_template(a: Editor, tid: uuid.UUID, body: TemplateIn, db: Db) -> dict[str, Any]:
    t = get_in_project(db, InspectionTemplate, tid, a, "Template")
    diff = patch(t, body.model_dump())
    _unique_name(db, "A template with this name")
    audit(db, a.user, "update", "inspection_template", t.id, a.project, changes=diff)
    db.commit()
    return _template(t)


# --- Inspections ---------------------------------------------------------------------------------


class InspectionIn(Body):
    asset_id: uuid.UUID
    title: str = Field(min_length=1, max_length=300)
    template_id: uuid.UUID | None = None
    survey_id: uuid.UUID | None = None
    inspector_id: uuid.UUID | None = None
    notes: str = Field(default="", max_length=20_000)


class InspectionPatch(Body):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    survey_id: uuid.UUID | None = None
    inspector_id: uuid.UUID | None = None
    status: Literal["draft", "in_progress", "completed", "approved", "cancelled"] | None = None
    inspected_on: date | None = None
    condition: Condition | None = None
    notes: str | None = Field(default=None, max_length=20_000)
    answers: dict[str, Any] | None = None


def inspection_out(x: Inspection) -> dict[str, Any]:
    keys = (
        "id",
        "asset_id",
        "template_id",
        "survey_id",
        "inspector_id",
        "title",
        "status",
        "inspected_on",
        "condition",
        "notes",
        "answers",
        "created_at",
        "updated_at",
    )
    return {k: getattr(x, k) for k in keys}


@router.get("/inspections")
def inspections(
    a: Viewer,
    db: Db,
    asset_id: uuid.UUID | None = None,
    status: str | None = None,
    limit: int = 200,
    offset: int = 0,
) -> list[dict[str, Any]]:
    q = (
        select(Inspection, Asset.name)
        .join(Asset, Asset.id == Inspection.asset_id)
        .where(Inspection.project_id == a.project.id)
    )
    if asset_id:
        q = q.where(Inspection.asset_id == asset_id)
    if status:
        q = q.where(Inspection.status == status)
    q = (
        q.order_by(Inspection.created_at.desc())
        .limit(min(max(limit, 1), 1000))
        .offset(max(offset, 0))
    )
    return [inspection_out(x) | {"asset_name": n} for x, n in db.execute(q)]


@router.post("/inspections", status_code=201)
def create_inspection(a: Inspector, body: InspectionIn, db: Db) -> dict[str, Any]:
    check_ref(db, Asset, body.asset_id, a, "The asset")
    check_ref(db, InspectionTemplate, body.template_id, a, "The template")
    check_ref(db, Survey, body.survey_id, a, "The survey")
    check_member(db, body.inspector_id, a)
    x = Inspection(
        project_id=a.project.id,
        **(body.model_dump() | {"inspector_id": body.inspector_id or a.user.id}),
    )
    db.add(x)
    db.flush()
    audit(db, a.user, "create", "inspection", x.id, a.project, title=x.title, asset=x.asset_id)
    db.commit()
    db.refresh(x)
    return inspection_out(x)


@router.get("/inspections/{iid}")
def get_inspection(a: Viewer, iid: uuid.UUID, db: Db) -> dict[str, Any]:
    x = get_in_project(db, Inspection, iid, a, "Inspection")
    ds = db.scalars(select(Defect).where(Defect.inspection_id == x.id).order_by(Defect.created_at))
    return inspection_out(x) | {"defects": [defect_out(d) for d in ds]}


@router.patch("/inspections/{iid}")
def update_inspection(
    a: Inspector, iid: uuid.UUID, body: InspectionPatch, db: Db
) -> dict[str, Any]:
    x = get_in_project(db, Inspection, iid, a, "Inspection")
    v = body.model_dump(exclude_unset=True)
    new = v.get("status", x.status)
    if x.status == "approved":
        raise HTTPException(409, "Approved inspections cannot be changed")
    if x.status == "completed" and new == "completed" and v:
        raise HTTPException(409, "Reopen the inspection before changing it")
    step(INSPECTION_FLOW, x.status, new)
    check_ref(db, Survey, v.get("survey_id"), a, "The survey")
    check_member(db, v.get("inspector_id"), a)
    t = db.get(InspectionTemplate, x.template_id) if x.template_id else None
    answers = v.get("answers", x.answers) or {}
    validate_values(
        t.fields if t else [], answers, complete=new == "completed" and x.status != "completed"
    )
    if new == "completed" and x.status != "completed":
        if not v.get("condition", x.condition):
            raise HTTPException(422, "Rate the condition before completing the inspection")
        v["inspected_on"] = v.get("inspected_on") or x.inspected_on or date.today()
        if v["inspected_on"] > date.today():
            raise HTTPException(422, "The inspection date is in the future")
    if new == "approved":
        a.require("editor")
    moved = new != x.status
    diff = patch(
        x, {k: val for k, val in v.items() if val is not None or k in ("survey_id", "inspector_id")}
    )
    if moved and new == "approved":
        # Only reviewed results change the asset record.
        asset = db.get_one(Asset, x.asset_id)
        change: dict[str, Any] = {"condition": x.condition}
        if t and t.interval_days and x.inspected_on:
            change["next_inspection_on"] = x.inspected_on + timedelta(days=t.interval_days)
        effect = patch(asset, change)
        if effect:
            asset.revision += 1
            audit(
                db, a.user, "update", "asset", asset.id, a.project, changes=effect, inspection=x.id
            )
    if diff:
        audit(
            db, a.user, "status" if moved else "update", "inspection", x.id, a.project, changes=diff
        )
    db.commit()
    db.refresh(x)
    return inspection_out(x)


# --- Defects -------------------------------------------------------------------------------------


class DefectIn(Body):
    asset_id: uuid.UUID
    inspection_id: uuid.UUID | None = None
    title: str = Field(min_length=1, max_length=300)
    classification: str = Field(default="", max_length=100)
    severity: Severity = "medium"
    description: str = Field(default="", max_length=20_000)
    dimensions: dict[str, float | str] = Field(default_factory=dict, max_length=50)
    geometry: dict[str, Any] | None = None


class DefectPatch(Body):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    classification: str | None = Field(default=None, max_length=100)
    severity: Severity | None = None
    status: Literal["open", "confirmed", "in_repair", "resolved", "verified", "rejected"] | None = (
        None
    )
    description: str | None = Field(default=None, max_length=20_000)
    dimensions: dict[str, float | str] | None = None
    geometry: dict[str, Any] | None = None


def defect_out(d: Defect) -> dict[str, Any]:
    keys = (
        "id",
        "asset_id",
        "inspection_id",
        "title",
        "classification",
        "severity",
        "status",
        "description",
        "dimensions",
        "created_at",
        "updated_at",
    )
    return {k: getattr(d, k) for k in keys} | {"geometry": from_db(d.geom)}


SEVERITY_ORDER = case({"critical": 0, "high": 1, "medium": 2, "low": 3}, value=Defect.severity)


@router.get("/defects")
def defects(
    a: Viewer,
    db: Db,
    asset_id: uuid.UUID | None = None,
    status: str | None = None,
    limit: int = 500,
    offset: int = 0,
) -> list[dict[str, Any]]:
    q = (
        select(Defect, Asset.name)
        .join(Asset, Asset.id == Defect.asset_id)
        .where(Defect.project_id == a.project.id)
    )
    if asset_id:
        q = q.where(Defect.asset_id == asset_id)
    if status:
        q = q.where(Defect.status == status)
    q = (
        q.order_by(SEVERITY_ORDER, Defect.created_at.desc())
        .limit(min(max(limit, 1), 2000))
        .offset(max(offset, 0))
    )
    return [defect_out(d) | {"asset_name": n} for d, n in db.execute(q)]


@router.post("/defects", status_code=201)
def create_defect(a: Inspector, body: DefectIn, db: Db) -> dict[str, Any]:
    check_ref(db, Asset, body.asset_id, a, "The asset")
    check_ref(db, Inspection, body.inspection_id, a, "The inspection")
    if body.inspection_id:
        i = db.get_one(Inspection, body.inspection_id)
        if i.asset_id != body.asset_id:
            raise HTTPException(422, "The inspection belongs to another asset")
        if i.status in ("approved", "cancelled"):
            raise HTTPException(
                409, f"The inspection is {i.status}; defects can no longer be added"
            )
    v = body.model_dump()
    d = Defect(project_id=a.project.id, geom=to_db(v.pop("geometry")), **v)
    db.add(d)
    db.flush()
    audit(
        db,
        a.user,
        "create",
        "defect",
        d.id,
        a.project,
        title=d.title,
        severity=d.severity,
        asset=d.asset_id,
    )
    db.commit()
    db.refresh(d)
    return defect_out(d)


@router.patch("/defects/{did}")
def update_defect(a: Inspector, did: uuid.UUID, body: DefectPatch, db: Db) -> dict[str, Any]:
    d = get_in_project(db, Defect, did, a, "Defect")
    v = body.model_dump(exclude_none=True)
    step(DEFECT_FLOW, d.status, v.get("status", d.status))
    moved = v.get("status", d.status) != d.status
    diff: dict[str, Any] = {}
    if "geometry" in v:
        diff["geometry"] = [from_db(d.geom), v["geometry"]]
        d.geom = to_db(v.pop("geometry"))
    diff |= patch(d, v)
    if diff:
        audit(db, a.user, "status" if moved else "update", "defect", d.id, a.project, changes=diff)
    db.commit()
    db.refresh(d)
    return defect_out(d)


# --- Maintenance tasks ---------------------------------------------------------------------------


class TaskIn(Body):
    asset_id: uuid.UUID
    defect_id: uuid.UUID | None = None
    title: str = Field(min_length=1, max_length=300)
    description: str = Field(default="", max_length=20_000)
    priority: Severity = "medium"
    assignee_id: uuid.UUID | None = None
    due_on: date | None = None


class TaskPatch(Body):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    description: str | None = Field(default=None, max_length=20_000)
    priority: Severity | None = None
    assignee_id: uuid.UUID | None = None
    due_on: date | None = None
    status: (
        Literal["open", "assigned", "in_progress", "resolved", "verified", "cancelled"] | None
    ) = None
    resolution: str | None = Field(default=None, max_length=20_000)


OPEN_TASK = ("open", "assigned", "in_progress")


def task_out(t: MaintenanceTask) -> dict[str, Any]:
    keys = (
        "id",
        "asset_id",
        "defect_id",
        "assignee_id",
        "title",
        "description",
        "priority",
        "status",
        "due_on",
        "resolution",
        "resolved_by",
        "verified_by",
        "created_at",
        "updated_at",
    )
    return {k: getattr(t, k) for k in keys} | {
        "overdue": bool(t.due_on and t.due_on < date.today() and t.status in OPEN_TASK)
    }


@router.get("/tasks")
def tasks(
    a: Viewer,
    db: Db,
    asset_id: uuid.UUID | None = None,
    status: str | None = None,
    mine: bool = False,
    overdue: bool = False,
    limit: int = 500,
    offset: int = 0,
) -> list[dict[str, Any]]:
    q = (
        select(MaintenanceTask, Asset.name)
        .join(Asset, Asset.id == MaintenanceTask.asset_id)
        .where(MaintenanceTask.project_id == a.project.id)
    )
    if asset_id:
        q = q.where(MaintenanceTask.asset_id == asset_id)
    if status:
        q = q.where(MaintenanceTask.status == status)
    if mine:
        q = q.where(MaintenanceTask.assignee_id == a.user.id)
    if overdue:
        q = q.where(MaintenanceTask.due_on < date.today(), MaintenanceTask.status.in_(OPEN_TASK))
    q = (
        q.order_by(MaintenanceTask.due_on.nulls_last(), MaintenanceTask.created_at)
        .limit(min(max(limit, 1), 2000))
        .offset(max(offset, 0))
    )
    return [task_out(t) | {"asset_name": n} for t, n in db.execute(q)]


@router.post("/tasks", status_code=201)
def create_task(a: Inspector, body: TaskIn, db: Db) -> dict[str, Any]:
    check_ref(db, Asset, body.asset_id, a, "The asset")
    check_ref(db, Defect, body.defect_id, a, "The defect")
    check_member(db, body.assignee_id, a)
    if body.defect_id and db.get_one(Defect, body.defect_id).asset_id != body.asset_id:
        raise HTTPException(422, "The defect belongs to another asset")
    t = MaintenanceTask(
        project_id=a.project.id,
        status="assigned" if body.assignee_id else "open",
        **body.model_dump(),
    )
    db.add(t)
    db.flush()
    audit(
        db,
        a.user,
        "create",
        "task",
        t.id,
        a.project,
        title=t.title,
        asset=t.asset_id,
        assignee=t.assignee_id,
    )
    db.commit()
    db.refresh(t)
    return task_out(t)


# Task progress moves the linked defect along, as far as the defect workflow allows it.
FOLLOW = {
    "in_progress": ("open", "confirmed", "in_repair"),
    "resolved": ("in_repair", "resolved"),
    "verified": ("resolved", "verified"),
}


def _follow(db: Any, a: Access, t: MaintenanceTask) -> None:
    path = FOLLOW.get(t.status)
    d = db.get(Defect, t.defect_id) if t.defect_id else None
    if d is None or path is None or d.status not in path:
        return
    if t.status in ("resolved", "verified"):
        others = select(MaintenanceTask.id).where(
            MaintenanceTask.defect_id == d.id,
            MaintenanceTask.id != t.id,
            MaintenanceTask.status.in_(
                (*OPEN_TASK, *(("resolved",) if t.status == "verified" else ()))
            ),
        )
        if db.scalar(others.limit(1)):
            return
    diff = patch(d, {"status": path[-1]})
    if diff:
        audit(db, a.user, "status", "defect", d.id, a.project, changes=diff, task=t.id)


@router.patch("/tasks/{tid}")
def update_task(a: Inspector, tid: uuid.UUID, body: TaskPatch, db: Db) -> dict[str, Any]:
    t = get_in_project(db, MaintenanceTask, tid, a, "Task")
    v = body.model_dump(exclude_unset=True)
    new = v.get("status") or t.status
    if t.status == "verified":
        raise HTTPException(409, "Verified tasks cannot be changed")
    step(TASK_FLOW, t.status, new)
    check_member(db, v.get("assignee_id"), a)
    if new == "assigned" and not v.get("assignee_id", t.assignee_id):
        raise HTTPException(422, "Choose who the task is assigned to")
    if new == "resolved" and not (v.get("resolution") or t.resolution).strip():
        raise HTTPException(422, "Describe what was done before resolving the task")
    if new == "verified" and t.resolved_by == a.user.id:
        a.require("editor")
    moved = new != t.status
    diff = patch(
        t, {k: val for k, val in v.items() if val is not None or k in ("assignee_id", "due_on")}
    )
    if moved and new == "resolved":
        t.resolved_by = a.user.id
    if moved and new == "verified":
        t.verified_by = a.user.id
    if moved:
        _follow(db, a, t)
    if diff:
        audit(db, a.user, "status" if moved else "update", "task", t.id, a.project, changes=diff)
    db.commit()
    db.refresh(t)
    return task_out(t)
