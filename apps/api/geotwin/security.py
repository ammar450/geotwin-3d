"""Passwords, sessions, authorisation and rate limiting."""

import hashlib
import secrets
import threading
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, InvalidHashError
from fastapi import Depends, HTTPException, Request
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .config import get_settings
from .db import get_db
from .models import ROLES, AuthSession, Membership, Project, ProjectMember, User

COOKIE = "geotwin_session"
_hasher = PasswordHasher()
# Verified when the account does not exist, so response time does not reveal which emails do.
_DUMMY = _hasher.hash(secrets.token_hex(16))
Db = Annotated[Session, Depends(get_db)]


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(stored: str | None, password: str) -> bool:
    try:
        _hasher.verify(stored or _DUMMY, password)
        return stored is not None
    except (Argon2Error, InvalidHashError):
        return False


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_token() -> str:
    return secrets.token_urlsafe(32)


def start_session(db: Session, user: User) -> str:
    """Only the hash is stored: a leaked database does not leak usable sessions."""
    token = new_token()
    now = datetime.now(UTC)
    db.execute(delete(AuthSession).where(AuthSession.expires_at < now))
    db.add(
        AuthSession(
            user_id=user.id,
            token_hash=digest(token),
            expires_at=now + timedelta(hours=get_settings().session_hours),
        )
    )
    return token


def end_session(db: Session, token: str | None) -> None:
    if token:
        db.execute(delete(AuthSession).where(AuthSession.token_hash == digest(token)))


def current_user(request: Request, db: Db) -> User:
    token = request.cookies.get(COOKIE)
    user = None
    if token:
        user = db.scalar(
            select(User)
            .join(AuthSession, AuthSession.user_id == User.id)
            .where(
                AuthSession.token_hash == digest(token),
                AuthSession.expires_at > datetime.now(UTC),
                User.is_active,
            )
        )
    if user is None:
        raise HTTPException(401, "Sign in to continue")
    return user


CurrentUser = Annotated[User, Depends(current_user)]


def rank(role: str | None) -> int:
    return ROLES.index(role) if role in ROLES else -1


def org_role(db: Session, org_id: uuid.UUID, user: User) -> str | None:
    return db.scalar(
        select(Membership.role).where(Membership.org_id == org_id, Membership.user_id == user.id)
    )


def require_org(db: Session, org_id: uuid.UUID, user: User, minimum: str) -> str:
    role = org_role(db, org_id, user)
    if role is None:
        raise HTTPException(404, "Organization not found")
    if rank(role) < rank(minimum):
        raise HTTPException(403, f"This needs the {minimum} role")
    return role


def project_role(db: Session, project: Project, user: User) -> str | None:
    """Organisation role, raised by a project grant. Restricted projects need a grant or admin."""
    base = org_role(db, project.org_id, user)
    if base is None:
        return None
    if rank(base) >= rank("admin"):
        return base
    grant = db.scalar(
        select(ProjectMember.role).where(
            ProjectMember.project_id == project.id, ProjectMember.user_id == user.id
        )
    )
    if project.restricted:
        return grant
    return max((base, grant), key=rank)


class Access:
    def __init__(self, project: Project, user: User, role: str) -> None:
        self.project, self.user, self.role = project, user, role

    def require(self, minimum: str) -> None:
        if rank(self.role) < rank(minimum):
            raise HTTPException(403, f"This needs the {minimum} role")


def project_access(minimum: str) -> Callable[..., Access]:
    """Dependency for every /projects/{pid} route. Outsiders get 404, so IDs reveal nothing."""

    def dep(pid: uuid.UUID, db: Db, user: CurrentUser) -> Access:
        project = db.get(Project, pid)
        role = project_role(db, project, user) if project else None
        if project is None or role is None:
            raise HTTPException(404, "Project not found")
        access = Access(project, user, role)
        access.require(minimum)
        return access

    return dep


Viewer = Annotated[Access, Depends(project_access("viewer"))]
Inspector = Annotated[Access, Depends(project_access("inspector"))]
Editor = Annotated[Access, Depends(project_access("editor"))]
Admin = Annotated[Access, Depends(project_access("admin"))]


def get_in_project(
    db: Session, model: Any, entity_id: uuid.UUID, access: Access, label: str
) -> Any:
    """Load a row and prove it belongs to the project in the URL. The tenant boundary."""
    row = db.get(model, entity_id)
    if row is None or row.project_id != access.project.id:
        raise HTTPException(404, f"{label} not found")
    return row


def check_ref(
    db: Session, model: Any, entity_id: uuid.UUID | None, access: Access, label: str
) -> None:
    """Reject references in request bodies that point into other projects."""
    if entity_id is not None:
        row = db.get(model, entity_id)
        if row is None or row.project_id != access.project.id:
            raise HTTPException(422, f"{label} does not exist in this project")


def check_member(db: Session, user_id: uuid.UUID | None, access: Access) -> None:
    if user_id is not None:
        user = db.get(User, user_id)
        if user is None or project_role(db, access.project, user) is None:
            raise HTTPException(422, "The person is not a member of this project")


class RateLimiter:
    """Fixed one-minute windows in Valkey; falls back to process memory if it is unreachable."""

    def __init__(self) -> None:
        self._local: dict[str, tuple[int, int]] = {}
        self._lock = threading.Lock()
        self._client: Any = None
        self._retry_at = 0.0

    def hit(self, key: str, limit: int) -> bool:
        window = int(time.time() // 60)
        if get_settings().env != "test" and time.monotonic() >= self._retry_at:
            try:
                if self._client is None:
                    import redis

                    self._client = redis.Redis.from_url(
                        get_settings().broker_url, socket_timeout=0.3, socket_connect_timeout=0.3
                    )
                k = f"rl:{key}:{window}"
                pipe = self._client.pipeline()
                pipe.incr(k)
                pipe.expire(k, 70)
                return int(pipe.execute()[0]) <= limit
            except Exception:
                self._retry_at = time.monotonic() + 10
        with self._lock:
            if len(self._local) > 50_000:
                self._local.clear()
            w, n = self._local.get(key, (window, 0))
            n = n + 1 if w == window else 1
            self._local[key] = (window, n)
            return n <= limit

    def reset(self) -> None:
        self._local.clear()


limiter = RateLimiter()


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"
