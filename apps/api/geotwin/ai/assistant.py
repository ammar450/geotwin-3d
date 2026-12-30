"""Question answering over project data through a fixed set of read-only tools.

Flow: choose tool -> validate arguments -> run a parameterised query in the user's project ->
state the facts. Rules choose the tool; a configured model is consulted only when no rule matches.
There is no generated SQL and no write access, so a hostile prompt or file name can at worst
select the wrong read-only query. Answers are templates over returned rows.
"""

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from ..analysis import execute
from ..models import (
    AnalysisResult,
    Asset,
    Dataset,
    Defect,
    Inspection,
    MaintenanceTask,
    Project,
    Survey,
)
from .providers import configured_provider

log = logging.getLogger("geotwin.ai")
OPEN_DEFECT, OPEN_TASK = ("open", "confirmed", "in_repair"), ("open", "assigned", "in_progress")
LIMIT = 100


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


@dataclass
class Answer:
    text: str
    references: list[dict[str, Any]]
    total: int
    action: dict[str, Any] | None = None


def _refs(kind: str, rows: list[Any], detail: Callable[[Any], str]) -> list[dict[str, Any]]:
    return [
        {
            "type": kind,
            "id": str(r.id),
            "label": getattr(r, "name", None) or r.title,
            "detail": detail(r),
        }
        for r in rows
    ]


def _more(total: int) -> str:
    return f" The first {LIMIT} are listed." if total > LIMIT else ""


def _page(db: Session, q: Any, order: Any) -> tuple[list[Any], int]:
    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    return list(db.scalars(q.order_by(order).limit(LIMIT))), total


class NoArgs(Args):
    pass


def overdue_inspections(db: Session, p: Project, _: NoArgs) -> Answer:
    q = select(Asset).where(Asset.project_id == p.id, Asset.next_inspection_on < date.today())
    rows, n = _page(db, q, Asset.next_inspection_on)
    unknown = (
        db.scalar(
            select(func.count())
            .select_from(Asset)
            .where(Asset.project_id == p.id, Asset.next_inspection_on.is_(None))
        )
        or 0
    )
    return Answer(
        f"{n} assets have an overdue inspection.{_more(n)} {unknown} assets have no inspection date, so they are not counted.",
        _refs("asset", rows, lambda a: f"due {a.next_inspection_on}"),
        n,
    )


def needs_maintenance(db: Session, p: Project, _: NoArgs) -> Answer:
    busy = select(MaintenanceTask.asset_id).where(
        MaintenanceTask.project_id == p.id, MaintenanceTask.status.in_(OPEN_TASK)
    )
    broken = select(Defect.asset_id).where(
        Defect.project_id == p.id, Defect.status.in_(OPEN_DEFECT)
    )
    q = select(Asset).where(
        Asset.project_id == p.id,
        or_(Asset.condition.in_(("poor", "critical")), Asset.id.in_(busy), Asset.id.in_(broken)),
    )
    rows, n = _page(db, q, case({"critical": 0, "poor": 1}, value=Asset.condition, else_=2))
    return Answer(
        f"{n} assets need attention: rated poor or critical, or with an open defect or task.{_more(n)}",
        _refs("asset", rows, lambda a: f"condition {a.condition}"),
        n,
    )


class AreaArgs(Args):
    boundary: dict[str, Any] | None = None


def assets_in_area(db: Session, p: Project, a: AreaArgs) -> Answer:
    if not a.boundary:
        return Answer(
            "Draw a boundary on the map first, then ask again.", [], 0, {"type": "draw_polygon"}
        )
    r, _ = execute(db, p, "spatial_select", {"geometry": a.boundary}, save=False)
    n = r.payload["values"]["count"]
    refs = [
        {
            "type": "asset",
            "id": t["id"],
            "label": t["name"],
            "detail": f"condition {t['condition']}",
        }
        for t in r.payload["table"][:LIMIT]
    ]
    return Answer(f"{n} assets meet the selected boundary.{_more(n)}", refs, n)


def compare_latest(db: Session, p: Project, _: NoArgs) -> Answer:
    rows = db.execute(
        select(Dataset, Survey)
        .join(Survey, Survey.id == Dataset.survey_id)
        .where(Dataset.project_id == p.id, Dataset.kind == "pointcloud", Dataset.status == "ready")
        .order_by(Survey.captured_on.desc(), Dataset.created_at.desc())
    ).all()
    epochs: list[Any] = []
    for d, s in rows:
        if s.id not in [e[1].id for e in epochs]:
            epochs.append((d, s))
    if len(epochs) < 2:
        return Answer("Two surveys with a ready point cloud are needed for a comparison.", [], 0)
    (new, s2), (old, s1) = epochs[:2]
    refs = [
        {
            "type": "dataset",
            "id": str(d.id),
            "label": d.name,
            "detail": f"{s.name}, {s.captured_on}",
        }
        for d, s in epochs[:2]
    ]
    done = db.scalars(
        select(AnalysisResult)
        .where(
            AnalysisResult.project_id == p.id,
            AnalysisResult.tool == "cloud_change",
            AnalysisResult.params["before_id"].astext == str(old.id),
            AnalysisResult.params["after_id"].astext == str(new.id),
        )
        .order_by(AnalysisResult.created_at.desc())
    ).first()
    if done is None:
        return Answer(
            f"'{s1.name}' and '{s2.name}' have not been compared yet. Start the comparison to get figures.",
            refs,
            0,
            {
                "type": "run_analysis",
                "tool": "cloud_change",
                "params": {"before_id": str(old.id), "after_id": str(new.id)},
            },
        )
    v = done.payload["values"]
    refs.append(
        {
            "type": "result",
            "id": str(done.id),
            "label": done.name,
            "detail": f"confidence {v['confidence']}",
        }
    )
    return Answer(
        f"Between {s1.captured_on} and {s2.captured_on}, {v['changed_ratio']:.1%} of the rated points moved more than {v['threshold_m']:.3f} m "
        f"(median {v['distances']['median_m']:+.3f} m). Confidence: {v['confidence']}. This describes geometry, not damage.",
        refs,
        1,
    )


class SummaryArgs(Args):
    asset: str | None = Field(default=None, max_length=200)


def summarize_inspections(db: Session, p: Project, a: SummaryArgs) -> Answer:
    q = select(Inspection).where(Inspection.project_id == p.id)
    dq = select(Defect.severity, func.count()).where(
        Defect.project_id == p.id, Defect.status.in_(OPEN_DEFECT)
    )
    who = ""
    if a.asset:
        ids = select(Asset.id).where(
            Asset.project_id == p.id,
            or_(Asset.code.ilike(a.asset), Asset.name.icontains(a.asset, autoescape=True)),
        )
        if not db.scalar(ids.limit(1)):
            return Answer(f"There is no asset matching '{a.asset}'.", [], 0)
        q, dq, who = (
            q.where(Inspection.asset_id.in_(ids)),
            dq.where(Defect.asset_id.in_(ids)),
            f" for '{a.asset}'",
        )
    rows, n = _page(db, q, Inspection.created_at.desc())
    by = dict(db.execute(select(q.subquery().c.status, func.count()).group_by("status")).all())
    sev = dict(db.execute(dq.group_by(Defect.severity)).all())
    states = ", ".join(f"{c} {s.replace('_', ' ')}" for s, c in sorted(by.items())) or "none"
    defects = (
        ", ".join(f"{sev[s]} {s}" for s in ("critical", "high", "medium", "low") if s in sev)
        or "none"
    )
    return Answer(
        f"{n} inspections{who}: {states}. Open defects by severity: {defects}.{_more(n)}",
        _refs("inspection", rows, lambda i: f"{i.status}, condition {i.condition or 'not rated'}"),
        n,
    )


class FindArgs(Args):
    text: str | None = Field(default=None, max_length=200)
    condition: Literal["unknown", "good", "fair", "poor", "critical"] | None = None
    criticality: Literal["unknown", "low", "medium", "high"] | None = None


def find_assets(db: Session, p: Project, a: FindArgs) -> Answer:
    q = select(Asset).where(Asset.project_id == p.id)
    if a.text:
        q = q.where(
            or_(
                Asset.name.icontains(a.text, autoescape=True),
                Asset.code.icontains(a.text, autoescape=True),
            )
        )
    if a.condition:
        q = q.where(Asset.condition == a.condition)
    if a.criticality:
        q = q.where(Asset.criticality == a.criticality)
    rows, n = _page(db, q, Asset.name)
    what = (
        ", ".join(f"{k} = {v}" for k, v in a.model_dump(exclude_none=True).items()) or "no filter"
    )
    return Answer(
        f"{n} assets match ({what}).{_more(n)}",
        _refs("asset", rows, lambda x: f"{x.code}, condition {x.condition}"),
        n,
    )


class TaskArgs(Args):
    overdue: bool = False


def open_tasks(db: Session, p: Project, a: TaskArgs) -> Answer:
    q = select(MaintenanceTask).where(
        MaintenanceTask.project_id == p.id, MaintenanceTask.status.in_(OPEN_TASK)
    )
    if a.overdue:
        q = q.where(MaintenanceTask.due_on < date.today())
    rows, n = _page(db, q, MaintenanceTask.due_on.nulls_last())
    return Answer(
        f"{n} maintenance tasks are {'overdue' if a.overdue else 'open'}.{_more(n)}",
        _refs("task", rows, lambda t: f"{t.priority}, due {t.due_on or 'not set'}"),
        n,
    )


TOOLS: dict[str, tuple[str, type[Args], Callable[..., Answer]]] = {
    "overdue_inspections": (
        "Assets whose next inspection date has passed",
        NoArgs,
        overdue_inspections,
    ),
    "needs_maintenance": (
        "Assets in poor condition or with open defects or tasks",
        NoArgs,
        needs_maintenance,
    ),
    "assets_in_area": ("Assets inside the boundary the user has drawn", AreaArgs, assets_in_area),
    "compare_latest": ("Compare the two most recent point cloud surveys", NoArgs, compare_latest),
    "summarize_inspections": (
        "Counts of inspections and open defects, optionally for one asset",
        SummaryArgs,
        summarize_inspections,
    ),
    "find_assets": ("Search assets by text, condition or criticality", FindArgs, find_assets),
    "open_tasks": ("Open or overdue maintenance tasks", TaskArgs, open_tasks),
}


def match_rule(question: str) -> tuple[str, dict[str, Any]] | None:
    q = question.lower()
    has = lambda *w: any(re.search(rf"\b{x}", q) for x in w)  # noqa: E731
    if has("overdue", "late", "missed") and has("task", "work"):
        return "open_tasks", {"overdue": True}
    if has("overdue", "late", "missed") and has("inspect"):
        return "overdue_inspections", {}
    if has("compar", "differ", "chang") and has("survey", "scan", "epoch", "latest"):
        return "compare_latest", {}
    if has("boundary", "polygon", "within the", "inside", "selected area", "drawn"):
        return "assets_in_area", {}
    if has("summar", "overview") and has("inspect"):
        m = re.search(
            r"\b(?:for|of|on)\s+(?:asset\s+)?[\"']?([\w][\w \-./]*?)[\"']?\s*[?.!]?$",
            question,
            re.IGNORECASE,
        )
        name = m.group(1).strip() if m else None
        generic = name is None or re.search(
            r"\b(inspections?|results?|assets?|project)\b", name, re.IGNORECASE
        )
        return "summarize_inspections", {} if generic else {"asset": name}
    if has("open task", "tasks"):
        return "open_tasks", {}
    if has("maintenance", "repair", "attention"):
        return "needs_maintenance", {}
    if has("asset", "find", "show", "list"):
        args: dict[str, Any] = {}
        m = re.search(r"\b(good|fair|poor|critical)\b(?:\s+condition)?", q)
        if m and has("condition", "critical condition", "poor", "fair", "good"):
            args["condition"] = m.group(1)
        m = re.search(r"\b(low|medium|high)[ -]critical", q)
        if m:
            args["criticality"] = m.group(1)
        m = re.search(
            r"\b(?:named|called|containing|matching)\s+[\"']?([^\"'?]+)", question, re.IGNORECASE
        )
        if m:
            args["text"] = m.group(1).strip()
        return (
            ("find_assets", args)
            if args or has("all assets", "list assets", "show assets")
            else None
        )
    return None


def ask(
    db: Session, project: Project, question: str, boundary: dict[str, Any] | None
) -> dict[str, Any]:
    source, choice = "rules", match_rule(question)
    provider = configured_provider()
    if choice is None and provider is not None:
        source = f"model:{provider.name}"
        try:
            choice = provider.choose(
                question,
                [
                    {"name": k, "description": d, "parameters": a.model_json_schema()}
                    for k, (d, a, _) in TOOLS.items()
                ],
            )
        except Exception as e:
            log.warning("language model unavailable: %s", e)
    if choice is None or choice[0] not in TOOLS:
        return {
            "understood": False,
            "source": source,
            "references": [],
            "total": 0,
            "tool": None,
            "action": None,
            "text": "I cannot answer that from the project data. I can report on: "
            + "; ".join(d.lower() for d, _, _ in TOOLS.values())
            + ".",
        }
    key, args = choice
    if key == "assets_in_area":
        args = {"boundary": boundary}  # only the shape the user drew, never one a model made up
    _, schema, fn = TOOLS[key]
    try:
        parsed = schema.model_validate(args)
    except ValidationError:
        return {
            "understood": False,
            "source": source,
            "references": [],
            "total": 0,
            "tool": key,
            "action": None,
            "text": "The request could not be turned into a valid query. Try rephrasing it.",
        }
    a = fn(db, project, parsed)
    return {
        "understood": True,
        "source": source,
        "tool": key,
        "arguments": parsed.model_dump(exclude_none=True),
        "text": a.text,
        "references": a.references,
        "total": a.total,
        "action": a.action,
        # Rules are exact; a model's reading of the question deserves a check by the user.
        "confidence": "exact query"
        if source == "rules"
        else "check that the question was understood correctly",
    }


__all__ = ["TOOLS", "ask", "match_rule"]
