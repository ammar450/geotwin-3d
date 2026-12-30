import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy.orm import Session

from .models import AuditEvent, Project, User


def _json(v: Any) -> Any:
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    if isinstance(v, dict):
        return {k: _json(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_json(x) for x in v]
    return v


def audit(
    db: Session,
    user: User | None,
    action: str,
    entity_type: str,
    entity_id: uuid.UUID | None,
    project: Project | None = None,
    org_id: uuid.UUID | None = None,
    **detail: Any,
) -> None:
    db.add(
        AuditEvent(
            org_id=project.org_id if project else org_id,
            project_id=project.id if project else None,
            user_id=user.id if user else None,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            detail=_json(detail),
        )
    )


def patch(obj: Any, values: dict[str, Any]) -> dict[str, list[Any]]:
    """Assign attributes and return {field: [old, new]} for those that changed."""
    diff = {}
    for k, new in values.items():
        old = getattr(obj, k)
        if old != new:
            setattr(obj, k, new)
            diff[k] = [_json(old), _json(new)]
    return diff
