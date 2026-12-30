"""Sign-in, organisations, members, workspaces and projects."""

import logging
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy import func, or_, select

from ..audit import audit, patch
from ..config import get_settings
from ..example import add_example
from ..geo.crs import require_metric, suggest_metric_epsg
from ..models import (
    Asset,
    AuditEvent,
    Dataset,
    Defect,
    MaintenanceTask,
    Membership,
    Organization,
    Project,
    ProjectMember,
    User,
    Workspace,
)
from ..security import (
    COOKIE,
    Admin,
    CurrentUser,
    Db,
    Viewer,
    client_ip,
    end_session,
    hash_password,
    limiter,
    project_role,
    rank,
    require_org,
    start_session,
    verify_password,
)

log = logging.getLogger("geotwin.accounts")
router = APIRouter()
Name = Annotated[str, Field(min_length=1, max_length=200)]
Role = Literal["viewer", "inspector", "editor", "admin", "owner"]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Register(Body):
    email: EmailStr
    name: Name
    password: str = Field(min_length=10, max_length=200)
    organization: Name


class Login(Body):
    email: EmailStr
    password: str = Field(max_length=200)


def _user(u: User) -> dict[str, Any]:
    return {"id": u.id, "email": u.email, "name": u.name}


def _cookie(response: Response, token: str) -> None:
    s = get_settings()
    response.set_cookie(
        COOKIE,
        token,
        max_age=s.session_hours * 3600,
        httponly=True,
        secure=s.cookie_secure,
        samesite="lax",
        path="/",
    )


@router.post("/auth/register", status_code=201)
def register(body: Register, response: Response, request: Request, db: Db) -> dict[str, Any]:
    if not get_settings().allow_registration:
        raise HTTPException(403, "Registration is closed. Ask an administrator for an account.")
    if not limiter.hit(f"register:{client_ip(request)}", get_settings().login_attempts_per_minute):
        raise HTTPException(429, "Too many attempts. Wait a minute and try again.")
    email = body.email.lower()
    if db.scalar(select(User.id).where(User.email == email)):
        raise HTTPException(409, "An account with this email already exists")
    user = User(email=email, name=body.name, password_hash=hash_password(body.password))
    org = Organization(name=body.organization)
    db.add_all([user, org])
    db.flush()
    db.add_all(
        [
            Membership(org_id=org.id, user_id=user.id, role="owner"),
            Workspace(org_id=org.id, name="Default"),
        ]
    )
    audit(db, user, "register", "user", user.id, org_id=org.id)
    _cookie(response, start_session(db, user))
    db.commit()
    if get_settings().example_project:
        try:
            add_example(db, org.id, user)
        except Exception:  # an account without the example is better than no account
            db.rollback()
            log.exception("The example project could not be created")
    return _user(user)


@router.post("/auth/login")
def login(body: Login, response: Response, request: Request, db: Db) -> dict[str, Any]:
    email, limit = body.email.lower(), get_settings().login_attempts_per_minute
    if not limiter.hit(f"login:{client_ip(request)}", limit * 5) or not limiter.hit(
        f"login:{email}", limit
    ):
        raise HTTPException(429, "Too many attempts. Wait a minute and try again.")
    user = db.scalar(select(User).where(User.email == email, User.is_active))
    if not verify_password(user.password_hash if user else None, body.password) or user is None:
        raise HTTPException(401, "Email or password is wrong")
    _cookie(response, start_session(db, user))
    audit(db, user, "login", "user", user.id)
    db.commit()
    return _user(user)


@router.post("/auth/logout", status_code=204)
def logout(request: Request, response: Response, db: Db) -> None:
    end_session(db, request.cookies.get(COOKIE))
    db.commit()
    response.delete_cookie(COOKIE, path="/")


@router.get("/auth/me")
def me(user: CurrentUser, db: Db) -> dict[str, Any]:
    rows = db.execute(
        select(Organization, Membership.role)
        .join(Membership, Membership.org_id == Organization.id)
        .where(Membership.user_id == user.id)
        .order_by(Organization.name)
    ).all()
    return _user(user) | {
        "organizations": [{"id": o.id, "name": o.name, "role": r} for o, r in rows]
    }


# --- Members -------------------------------------------------------------------------------------


class MemberIn(Body):
    email: EmailStr
    name: Name
    role: Role = "viewer"
    # Sets the initial password when the account does not exist yet.
    password: str | None = Field(default=None, min_length=10, max_length=200)


class RoleIn(Body):
    role: Role


@router.get("/orgs/{org_id}/members")
def members(org_id: uuid.UUID, user: CurrentUser, db: Db) -> list[dict[str, Any]]:
    require_org(db, org_id, user, "viewer")
    rows = db.execute(
        select(User, Membership.role)
        .join(Membership, Membership.user_id == User.id)
        .where(Membership.org_id == org_id)
        .order_by(User.name)
    ).all()
    return [_user(u) | {"role": r} for u, r in rows]


@router.post("/orgs/{org_id}/members", status_code=201)
def add_member(org_id: uuid.UUID, body: MemberIn, user: CurrentUser, db: Db) -> dict[str, Any]:
    mine = require_org(db, org_id, user, "admin")
    if rank(body.role) > rank(mine):
        raise HTTPException(403, "You cannot grant a role above your own")
    email = body.email.lower()
    person = db.scalar(select(User).where(User.email == email))
    if person is None:
        if not body.password:
            raise HTTPException(422, "Set an initial password for the new account")
        person = User(email=email, name=body.name, password_hash=hash_password(body.password))
        db.add(person)
        db.flush()
    if db.scalar(
        select(Membership.id).where(Membership.org_id == org_id, Membership.user_id == person.id)
    ):
        raise HTTPException(409, "This person is already a member")
    db.add(Membership(org_id=org_id, user_id=person.id, role=body.role))
    audit(db, user, "add_member", "user", person.id, org_id=org_id, role=body.role)
    db.commit()
    return _user(person) | {"role": body.role}


def _membership(db: Db, org_id: uuid.UUID, user_id: uuid.UUID, mine: str) -> Membership:
    m = db.scalar(
        select(Membership).where(Membership.org_id == org_id, Membership.user_id == user_id)
    )
    if m is None:
        raise HTTPException(404, "Member not found")
    if rank(m.role) > rank(mine):
        raise HTTPException(403, "You cannot change someone with a higher role")
    return m


def _keep_owner(db: Db, m: Membership) -> None:
    owners = (
        select(func.count())
        .select_from(Membership)
        .where(Membership.org_id == m.org_id, Membership.role == "owner")
    )
    if m.role == "owner" and (db.scalar(owners) or 0) <= 1:
        raise HTTPException(409, "The organization needs at least one owner")


@router.patch("/orgs/{org_id}/members/{user_id}")
def change_role(
    org_id: uuid.UUID, user_id: uuid.UUID, body: RoleIn, user: CurrentUser, db: Db
) -> dict[str, str]:
    mine = require_org(db, org_id, user, "admin")
    m = _membership(db, org_id, user_id, mine)
    if rank(body.role) > rank(mine):
        raise HTTPException(403, "You cannot grant a role above your own")
    if body.role != "owner":
        _keep_owner(db, m)
    audit(db, user, "change_role", "user", user_id, org_id=org_id, role=[m.role, body.role])
    m.role = body.role
    db.commit()
    return {"role": m.role}


@router.delete("/orgs/{org_id}/members/{user_id}", status_code=204)
def remove_member(org_id: uuid.UUID, user_id: uuid.UUID, user: CurrentUser, db: Db) -> None:
    m = _membership(db, org_id, user_id, require_org(db, org_id, user, "admin"))
    _keep_owner(db, m)
    for pm in db.scalars(
        select(ProjectMember)
        .join(Project)
        .where(Project.org_id == org_id, ProjectMember.user_id == user_id)
    ):
        db.delete(pm)
    db.delete(m)
    audit(db, user, "remove_member", "user", user_id, org_id=org_id)
    db.commit()


# --- Workspaces and projects ---------------------------------------------------------------------


class WorkspaceIn(Body):
    name: Name


@router.get("/orgs/{org_id}/workspaces")
def workspaces(org_id: uuid.UUID, user: CurrentUser, db: Db) -> list[dict[str, Any]]:
    require_org(db, org_id, user, "viewer")
    rows = db.scalars(select(Workspace).where(Workspace.org_id == org_id).order_by(Workspace.name))
    return [{"id": w.id, "name": w.name} for w in rows]


@router.post("/orgs/{org_id}/workspaces", status_code=201)
def add_workspace(
    org_id: uuid.UUID, body: WorkspaceIn, user: CurrentUser, db: Db
) -> dict[str, Any]:
    require_org(db, org_id, user, "admin")
    if db.scalar(
        select(Workspace.id).where(Workspace.org_id == org_id, Workspace.name == body.name)
    ):
        raise HTTPException(409, "A workspace with this name already exists")
    w = Workspace(org_id=org_id, name=body.name)
    db.add(w)
    db.flush()
    audit(db, user, "create", "workspace", w.id, org_id=org_id, name=w.name)
    db.commit()
    return {"id": w.id, "name": w.name}


class ProjectIn(Body):
    org_id: uuid.UUID
    workspace_id: uuid.UUID | None = None
    name: Name
    description: str = Field(default="", max_length=5000)
    metric_epsg: int | None = None
    vertical_datum: str = Field(default="unknown", max_length=200)
    restricted: bool = False


class ProjectPatch(Body):
    name: Name | None = None
    description: str | None = Field(default=None, max_length=5000)
    metric_epsg: int | None = None
    vertical_datum: str | None = Field(default=None, max_length=200)
    restricted: bool | None = None


def _check_epsg(epsg: int | None) -> None:
    if epsg is not None:
        try:
            require_metric(epsg)
        except ValueError as e:
            raise HTTPException(422, str(e)) from e


def project_out(p: Project, role: str | None) -> dict[str, Any]:
    crs = None
    if p.metric_epsg:
        c = require_metric(p.metric_epsg)
        crs = {"epsg": p.metric_epsg, "name": c.name}
    return {
        "id": p.id,
        "org_id": p.org_id,
        "workspace_id": p.workspace_id,
        "name": p.name,
        "description": p.description,
        "metric_epsg": p.metric_epsg,
        "metric_crs": crs,
        "vertical_datum": p.vertical_datum,
        "restricted": p.restricted,
        "role": role,
        "created_at": p.created_at,
    }


@router.get("/projects")
def projects(user: CurrentUser, db: Db) -> list[dict[str, Any]]:
    rows = db.execute(
        select(Project, Membership.role, ProjectMember.role)
        .join(Membership, Membership.org_id == Project.org_id)
        .outerjoin(
            ProjectMember,
            (ProjectMember.project_id == Project.id) & (ProjectMember.user_id == user.id),
        )
        .where(
            Membership.user_id == user.id,
            or_(
                ~Project.restricted,
                Membership.role.in_(["admin", "owner"]),
                ProjectMember.id.is_not(None),
            ),
        )
        .order_by(Project.name)
    ).all()
    return [project_out(p, project_role(db, p, user)) for p, _, _ in rows]


@router.post("/projects", status_code=201)
def create_project(body: ProjectIn, user: CurrentUser, db: Db) -> dict[str, Any]:
    role = require_org(db, body.org_id, user, "editor")
    _check_epsg(body.metric_epsg)
    q = select(Workspace).where(Workspace.org_id == body.org_id)
    if body.workspace_id:
        q = q.where(Workspace.id == body.workspace_id)
    ws = db.scalars(q.order_by(Workspace.created_at)).first()
    if ws is None:
        raise HTTPException(422, "The workspace does not exist in this organization")
    p = Project(**body.model_dump(exclude={"workspace_id"}), workspace_id=ws.id)
    db.add(p)
    db.flush()
    if rank(role) < rank("admin"):
        db.add(ProjectMember(project_id=p.id, user_id=user.id, role="admin"))
        role = "admin"
    audit(db, user, "create", "project", p.id, p, name=p.name)
    db.commit()
    return project_out(p, role)


class ExampleIn(Body):
    org_id: uuid.UUID


@router.post("/projects/example", status_code=201)
def create_example(body: ExampleIn, user: CurrentUser, db: Db) -> dict[str, Any]:
    role = require_org(db, body.org_id, user, "editor")
    p = add_example(db, body.org_id, user)
    if rank(role) < rank("admin"):
        db.add(ProjectMember(project_id=p.id, user_id=user.id, role="admin"))
        db.commit()
        role = "admin"
    return project_out(p, role)


@router.get("/projects/{pid}")
def get_project(a: Viewer) -> dict[str, Any]:
    return project_out(a.project, a.role)


@router.patch("/projects/{pid}")
def update_project(a: Admin, body: ProjectPatch, db: Db) -> dict[str, Any]:
    values = body.model_dump(exclude_unset=True)
    _check_epsg(values.get("metric_epsg"))
    nullable = {"metric_epsg"}
    diff = patch(a.project, {k: v for k, v in values.items() if v is not None or k in nullable})
    if diff:
        audit(db, a.user, "update", "project", a.project.id, a.project, changes=diff)
    db.commit()
    return project_out(a.project, a.role)


@router.delete("/projects/{pid}", status_code=204)
def delete_project(a: Admin, db: Db) -> None:
    import shutil

    from ..storage import project_dir

    directory = project_dir(a.project.id)
    audit(db, a.user, "delete", "project", a.project.id, a.project, name=a.project.name)
    db.delete(a.project)
    db.commit()
    shutil.rmtree(directory, ignore_errors=True)


@router.get("/projects/{pid}/summary")
def summary(a: Viewer, db: Db) -> dict[str, Any]:
    from datetime import date

    def count(model: Any, *where: Any) -> int:
        return (
            db.scalar(
                select(func.count())
                .select_from(model)
                .where(model.project_id == a.project.id, *where)
            )
            or 0
        )

    today = date.today()
    lon, lat = db.execute(
        select(
            func.ST_X(func.ST_Centroid(func.ST_Extent(Asset.geom))),
            func.ST_Y(func.ST_Centroid(func.ST_Extent(Asset.geom))),
        ).where(Asset.project_id == a.project.id)
    ).one()
    return {
        "datasets": count(Dataset),
        "assets": count(Asset),
        "open_defects": count(Defect, Defect.status.in_(["open", "confirmed", "in_repair"])),
        "open_tasks": count(
            MaintenanceTask, MaintenanceTask.status.in_(["open", "assigned", "in_progress"])
        ),
        "overdue_tasks": count(
            MaintenanceTask,
            MaintenanceTask.status.in_(["open", "assigned", "in_progress"]),
            MaintenanceTask.due_on < today,
        ),
        "overdue_inspections": count(Asset, Asset.next_inspection_on < today),
        "suggested_epsg": suggest_metric_epsg(lon, lat) if lon is not None else None,
    }


@router.get("/projects/{pid}/people")
def people(a: Viewer, db: Db) -> list[dict[str, Any]]:
    users = db.scalars(
        select(User)
        .join(Membership, Membership.user_id == User.id)
        .where(Membership.org_id == a.project.org_id)
        .order_by(User.name)
    ).all()
    return [_user(u) | {"role": r} for u in users if (r := project_role(db, a.project, u))]


@router.put("/projects/{pid}/members/{user_id}")
def set_project_member(a: Admin, user_id: uuid.UUID, body: RoleIn, db: Db) -> dict[str, str]:
    if body.role == "owner":
        raise HTTPException(422, "Owner is an organization role")
    if not db.scalar(
        select(Membership.id).where(
            Membership.org_id == a.project.org_id, Membership.user_id == user_id
        )
    ):
        raise HTTPException(404, "Member not found in the organization")
    m = db.scalar(
        select(ProjectMember).where(
            ProjectMember.project_id == a.project.id, ProjectMember.user_id == user_id
        )
    )
    if m is None:
        db.add(ProjectMember(project_id=a.project.id, user_id=user_id, role=body.role))
    else:
        m.role = body.role
    audit(db, a.user, "grant", "user", user_id, a.project, role=body.role)
    db.commit()
    return {"role": body.role}


@router.delete("/projects/{pid}/members/{user_id}", status_code=204)
def remove_project_member(a: Admin, user_id: uuid.UUID, db: Db) -> None:
    m = db.scalar(
        select(ProjectMember).where(
            ProjectMember.project_id == a.project.id, ProjectMember.user_id == user_id
        )
    )
    if m is None:
        raise HTTPException(404, "This person has no project grant")
    db.delete(m)
    audit(db, a.user, "revoke", "user", user_id, a.project)
    db.commit()


@router.get("/projects/{pid}/audit")
def audit_trail(
    a: Viewer,
    db: Db,
    entity_type: str | None = None,
    entity_id: uuid.UUID | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[dict[str, Any]]:
    q = (
        select(AuditEvent, User.name)
        .outerjoin(User, User.id == AuditEvent.user_id)
        .where(AuditEvent.project_id == a.project.id)
    )
    if entity_type:
        q = q.where(AuditEvent.entity_type == entity_type)
    if entity_id:
        q = q.where(AuditEvent.entity_id == entity_id)
    q = (
        q.order_by(AuditEvent.created_at.desc())
        .limit(min(max(limit, 1), 500))
        .offset(max(offset, 0))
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
        for e, n in db.execute(q)
    ]
