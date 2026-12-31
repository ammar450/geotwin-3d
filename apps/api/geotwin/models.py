"""Domain model. Geometry columns are EPSG:4326 with Z; source coordinates stay in the files."""

import uuid
from datetime import date, datetime
from typing import Any

from geoalchemy2 import Geometry
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

ROLES = ("viewer", "inspector", "editor", "admin", "owner")
CONDITIONS = ("unknown", "good", "fair", "poor", "critical")
CRITICALITIES = ("unknown", "low", "medium", "high")
SEVERITIES = ("low", "medium", "high", "critical")


def one_of(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s",
            "pk": "pk_%(table_name)s",
        }
    )
    type_annotation_map = {
        dict[str, Any]: JSONB,
        list[Any]: JSONB,
        datetime: DateTime(timezone=True),
    }

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


def fk(target: str, ondelete: str = "CASCADE", **kw: Any) -> Any:
    return mapped_column(ForeignKey(target, ondelete=ondelete), index=True, **kw)


class Organization(Base):
    __tablename__ = "organization"
    name: Mapped[str] = mapped_column(String(200))


class User(Base):
    __tablename__ = "app_user"
    email: Mapped[str] = mapped_column(String(320), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    password_hash: Mapped[str] = mapped_column(String(300))
    is_active: Mapped[bool] = mapped_column(default=True)


class AuthSession(Base):
    __tablename__ = "auth_session"
    user_id: Mapped[uuid.UUID] = fk("app_user.id")
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime]


class AccessKey(Base):
    """Lets a GIS program read one project in the name of a person. Only the hash is kept."""

    __tablename__ = "access_key"
    project_id: Mapped[uuid.UUID] = fk("project.id")
    user_id: Mapped[uuid.UUID] = fk("app_user.id")
    name: Mapped[str] = mapped_column(String(100))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime]
    last_used_at: Mapped[datetime | None]


class AccountLink(Base):
    """A link that works once: to join an organisation (email, role) or to set a new password."""

    __tablename__ = "account_link"
    __table_args__ = (CheckConstraint(one_of("role", ROLES), name="role"),)
    org_id: Mapped[uuid.UUID] = fk("organization.id")
    created_by: Mapped[uuid.UUID] = fk("app_user.id")
    # Set for a new password, empty for an invitation.
    user_id: Mapped[uuid.UUID | None] = fk("app_user.id")
    email: Mapped[str] = mapped_column(String(320))
    name: Mapped[str] = mapped_column(String(200))
    role: Mapped[str | None] = mapped_column(String(20))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime]


class Membership(Base):
    __tablename__ = "membership"
    __table_args__ = (
        UniqueConstraint("org_id", "user_id"),
        CheckConstraint(one_of("role", ROLES), name="role"),
    )
    org_id: Mapped[uuid.UUID] = fk("organization.id")
    user_id: Mapped[uuid.UUID] = fk("app_user.id")
    role: Mapped[str] = mapped_column(String(20))


class Workspace(Base):
    __tablename__ = "workspace"
    __table_args__ = (UniqueConstraint("org_id", "name"),)
    org_id: Mapped[uuid.UUID] = fk("organization.id")
    name: Mapped[str] = mapped_column(String(200))


class Project(Base):
    __tablename__ = "project"
    org_id: Mapped[uuid.UUID] = fk("organization.id")
    workspace_id: Mapped[uuid.UUID] = fk("workspace.id")
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    # Projected CRS in which engineering measurements are made. Never guessed.
    metric_epsg: Mapped[int | None]
    vertical_datum: Mapped[str] = mapped_column(String(200), default="unknown")
    # Restricted projects are visible to org admins and explicit project members only.
    restricted: Mapped[bool] = mapped_column(default=False)
    settings: Mapped[dict[str, Any]] = mapped_column(default=dict)


class ProjectMember(Base):
    __tablename__ = "project_member"
    __table_args__ = (
        UniqueConstraint("project_id", "user_id"),
        CheckConstraint(one_of("role", ROLES), name="role"),
    )
    project_id: Mapped[uuid.UUID] = fk("project.id")
    user_id: Mapped[uuid.UUID] = fk("app_user.id")
    role: Mapped[str] = mapped_column(String(20))


class Site(Base):
    __tablename__ = "site"
    project_id: Mapped[uuid.UUID] = fk("project.id")
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    geom: Mapped[Any | None] = mapped_column(Geometry("GEOMETRYZ", 4326, dimension=3))


class Survey(Base):
    __tablename__ = "survey"
    project_id: Mapped[uuid.UUID] = fk("project.id")
    site_id: Mapped[uuid.UUID | None] = fk("site.id", "SET NULL")
    name: Mapped[str] = mapped_column(String(200))
    captured_on: Mapped[date] = mapped_column(Date, index=True)
    method: Mapped[str] = mapped_column(String(100), default="")
    # Stated 1-sigma accuracy in metres when the supplier provides one.
    accuracy_m: Mapped[float | None]
    notes: Mapped[str] = mapped_column(Text, default="")


class Dataset(Base):
    __tablename__ = "dataset"
    project_id: Mapped[uuid.UUID] = fk("project.id")
    survey_id: Mapped[uuid.UUID | None] = fk("survey.id", "SET NULL")
    name: Mapped[str] = mapped_column(String(300))
    kind: Mapped[str] = mapped_column(String(30))
    format: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    error: Mapped[str | None] = mapped_column(Text)
    current_version: Mapped[int] = mapped_column(default=1)
    license: Mapped[str] = mapped_column(String(300), default="")
    attribution: Mapped[str] = mapped_column(String(500), default="")
    synthetic: Mapped[bool] = mapped_column(default=False)
    capabilities: Mapped[list[Any]] = mapped_column(default=list)


class DatasetVersion(Base):
    __tablename__ = "dataset_version"
    __table_args__ = (UniqueConstraint("dataset_id", "number"),)
    dataset_id: Mapped[uuid.UUID] = fk("dataset.id")
    number: Mapped[int]
    filename: Mapped[str] = mapped_column(String(300))
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    # CRS as declared by the file, and the CRS in force (declared or assigned by a user).
    source_crs_wkt: Mapped[str | None] = mapped_column(Text)
    crs_wkt: Mapped[str | None] = mapped_column(Text)
    crs_origin: Mapped[str] = mapped_column(String(20), default="none")
    vertical_datum: Mapped[str] = mapped_column(String(200), default="unknown")
    # Metres added to source heights to approximate ellipsoidal heights. User supplied.
    vertical_offset_m: Mapped[float] = mapped_column(Float, default=0.0)
    # Row-major 4x4 applied to source coordinates before the CRS is interpreted.
    transform: Mapped[list[Any] | None]
    meta: Mapped[dict[str, Any]] = mapped_column(default=dict)
    render: Mapped[dict[str, Any]] = mapped_column(default=dict)
    provenance: Mapped[list[Any]] = mapped_column(default=list)
    footprint: Mapped[Any | None] = mapped_column(Geometry("POLYGON", 4326))


class Feature(Base):
    """Normalised vector feature belonging to a dataset version."""

    __tablename__ = "feature"
    dataset_id: Mapped[uuid.UUID] = fk("dataset.id")
    version: Mapped[int] = mapped_column(Integer, default=1)
    fid: Mapped[int] = mapped_column(BigInteger)
    name: Mapped[str | None] = mapped_column(String(300))
    props: Mapped[dict[str, Any]] = mapped_column(default=dict)
    geom: Mapped[Any] = mapped_column(Geometry("GEOMETRYZ", 4326, dimension=3))


class Layer(Base):
    __tablename__ = "map_layer"  # "layer" belongs to postgis_topology
    project_id: Mapped[uuid.UUID] = fk("project.id")
    dataset_id: Mapped[uuid.UUID | None] = fk("dataset.id")
    result_id: Mapped[uuid.UUID | None] = fk("analysis_result.id")
    name: Mapped[str] = mapped_column(String(300))
    visible: Mapped[bool] = mapped_column(default=True)
    opacity: Mapped[float] = mapped_column(default=1.0)
    position: Mapped[int] = mapped_column(default=0)
    style: Mapped[dict[str, Any]] = mapped_column(default=dict)


class AssetType(Base):
    __tablename__ = "asset_type"
    __table_args__ = (UniqueConstraint("project_id", "name"),)
    project_id: Mapped[uuid.UUID] = fk("project.id")
    name: Mapped[str] = mapped_column(String(200))
    color: Mapped[str] = mapped_column(String(9), default="#4f8cff")
    fields: Mapped[list[Any]] = mapped_column(default=list)


class Asset(Base):
    __tablename__ = "asset"
    __table_args__ = (
        UniqueConstraint("project_id", "code"),
        CheckConstraint(one_of("condition", CONDITIONS), name="condition"),
        CheckConstraint(one_of("criticality", CRITICALITIES), name="criticality"),
        CheckConstraint("parent_id IS NULL OR parent_id <> id", name="not_own_parent"),
        Index("ix_asset_attributes", "attributes", postgresql_using="gin"),
        Index("uq_asset_component", "dataset_id", "component_id", unique=True),
    )
    project_id: Mapped[uuid.UUID] = fk("project.id")
    site_id: Mapped[uuid.UUID | None] = fk("site.id", "SET NULL")
    type_id: Mapped[uuid.UUID | None] = fk("asset_type.id", "SET NULL")
    parent_id: Mapped[uuid.UUID | None] = fk("asset.id", "SET NULL")
    code: Mapped[str] = mapped_column(String(100))
    name: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text, default="")
    condition: Mapped[str] = mapped_column(String(20), default="unknown", index=True)
    criticality: Mapped[str] = mapped_column(String(20), default="unknown")
    maintenance_status: Mapped[str] = mapped_column(String(30), default="none")
    attributes: Mapped[dict[str, Any]] = mapped_column(default=dict)
    # Traceability to the model component or feature the asset was registered from.
    dataset_id: Mapped[uuid.UUID | None] = fk("dataset.id", "SET NULL")
    component_id: Mapped[str | None] = mapped_column(String(200))
    next_inspection_on: Mapped[date | None] = mapped_column(Date, index=True)
    revision: Mapped[int] = mapped_column(default=1)
    geom: Mapped[Any | None] = mapped_column(Geometry("GEOMETRYZ", 4326, dimension=3))


class AssetRelationship(Base):
    __tablename__ = "asset_relationship"
    __table_args__ = (
        UniqueConstraint("source_id", "target_id", "kind"),
        CheckConstraint("source_id <> target_id", name="distinct"),
    )
    project_id: Mapped[uuid.UUID] = fk("project.id")
    source_id: Mapped[uuid.UUID] = fk("asset.id")
    target_id: Mapped[uuid.UUID] = fk("asset.id")
    kind: Mapped[str] = mapped_column(String(50), default="connected_to")


class InspectionTemplate(Base):
    __tablename__ = "inspection_template"
    __table_args__ = (UniqueConstraint("project_id", "name"),)
    project_id: Mapped[uuid.UUID] = fk("project.id")
    name: Mapped[str] = mapped_column(String(200))
    fields: Mapped[list[Any]] = mapped_column(default=list)
    defect_classes: Mapped[list[Any]] = mapped_column(default=list)
    interval_days: Mapped[int | None]


class Inspection(Base):
    __tablename__ = "inspection"
    project_id: Mapped[uuid.UUID] = fk("project.id")
    asset_id: Mapped[uuid.UUID] = fk("asset.id")
    template_id: Mapped[uuid.UUID | None] = fk("inspection_template.id", "SET NULL")
    survey_id: Mapped[uuid.UUID | None] = fk("survey.id", "SET NULL")
    inspector_id: Mapped[uuid.UUID | None] = fk("app_user.id", "SET NULL")
    title: Mapped[str] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    inspected_on: Mapped[date | None] = mapped_column(Date)
    condition: Mapped[str | None] = mapped_column(String(20))
    notes: Mapped[str] = mapped_column(Text, default="")
    answers: Mapped[dict[str, Any]] = mapped_column(default=dict)


class Defect(Base):
    __tablename__ = "defect"
    __table_args__ = (CheckConstraint(one_of("severity", SEVERITIES), name="severity"),)
    project_id: Mapped[uuid.UUID] = fk("project.id")
    asset_id: Mapped[uuid.UUID] = fk("asset.id")
    inspection_id: Mapped[uuid.UUID | None] = fk("inspection.id", "SET NULL")
    title: Mapped[str] = mapped_column(String(300))
    classification: Mapped[str] = mapped_column(String(100), default="")
    severity: Mapped[str] = mapped_column(String(20), default="medium")
    status: Mapped[str] = mapped_column(String(20), default="open", index=True)
    description: Mapped[str] = mapped_column(Text, default="")
    dimensions: Mapped[dict[str, Any]] = mapped_column(default=dict)
    geom: Mapped[Any | None] = mapped_column(Geometry("GEOMETRYZ", 4326, dimension=3))


class MaintenanceTask(Base):
    __tablename__ = "maintenance_task"
    __table_args__ = (CheckConstraint(one_of("priority", SEVERITIES), name="priority"),)
    project_id: Mapped[uuid.UUID] = fk("project.id")
    asset_id: Mapped[uuid.UUID] = fk("asset.id")
    defect_id: Mapped[uuid.UUID | None] = fk("defect.id", "SET NULL")
    assignee_id: Mapped[uuid.UUID | None] = fk("app_user.id", "SET NULL")
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text, default="")
    priority: Mapped[str] = mapped_column(String(20), default="medium")
    status: Mapped[str] = mapped_column(String(20), default="open", index=True)
    due_on: Mapped[date | None] = mapped_column(Date, index=True)
    resolution: Mapped[str] = mapped_column(Text, default="")
    resolved_by: Mapped[uuid.UUID | None] = fk("app_user.id", "SET NULL")
    verified_by: Mapped[uuid.UUID | None] = fk("app_user.id", "SET NULL")


class Measurement(Base):
    __tablename__ = "measurement"
    project_id: Mapped[uuid.UUID] = fk("project.id")
    asset_id: Mapped[uuid.UUID | None] = fk("asset.id", "SET NULL")
    inspection_id: Mapped[uuid.UUID | None] = fk("inspection.id", "SET NULL")
    created_by: Mapped[uuid.UUID | None] = fk("app_user.id", "SET NULL")
    name: Mapped[str] = mapped_column(String(300))
    kind: Mapped[str] = mapped_column(String(30))
    result: Mapped[dict[str, Any]] = mapped_column(default=dict)
    geom: Mapped[Any] = mapped_column(Geometry("GEOMETRYZ", 4326, dimension=3))


class AnalysisJob(Base):
    """Any background job: imports, rendering, registration and analyses."""

    __tablename__ = "analysis_job"
    project_id: Mapped[uuid.UUID] = fk("project.id")
    dataset_id: Mapped[uuid.UUID | None] = fk("dataset.id")
    created_by: Mapped[uuid.UUID | None] = fk("app_user.id", "SET NULL")
    kind: Mapped[str] = mapped_column(String(50))
    params: Mapped[dict[str, Any]] = mapped_column(default=dict)
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    progress: Mapped[float] = mapped_column(default=0.0)
    message: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str | None] = mapped_column(Text)
    cancel_requested: Mapped[bool] = mapped_column(default=False)
    attempts: Mapped[int] = mapped_column(default=0)
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]


class AnalysisResult(Base):
    __tablename__ = "analysis_result"
    project_id: Mapped[uuid.UUID] = fk("project.id")
    job_id: Mapped[uuid.UUID | None] = fk("analysis_job.id", "SET NULL")
    tool: Mapped[str] = mapped_column(String(50))
    name: Mapped[str] = mapped_column(String(300))
    # {values, units, warnings, provenance, overlay, series, artifacts}
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)
    params: Mapped[dict[str, Any]] = mapped_column(default=dict)


class Attachment(Base):
    __tablename__ = "attachment"
    project_id: Mapped[uuid.UUID] = fk("project.id")
    entity_type: Mapped[str] = mapped_column(String(30))
    entity_id: Mapped[uuid.UUID] = mapped_column(index=True)
    uploaded_by: Mapped[uuid.UUID | None] = fk("app_user.id", "SET NULL")
    filename: Mapped[str] = mapped_column(String(300))
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    path: Mapped[str] = mapped_column(String(500))


class Report(Base):
    __tablename__ = "report"
    project_id: Mapped[uuid.UUID] = fk("project.id")
    created_by: Mapped[uuid.UUID | None] = fk("app_user.id", "SET NULL")
    kind: Mapped[str] = mapped_column(String(30))
    entity_id: Mapped[uuid.UUID | None]
    title: Mapped[str] = mapped_column(String(300))
    path: Mapped[str] = mapped_column(String(500))


class Bookmark(Base):
    __tablename__ = "bookmark"
    project_id: Mapped[uuid.UUID] = fk("project.id")
    name: Mapped[str] = mapped_column(String(200))
    camera: Mapped[dict[str, Any]] = mapped_column(default=dict)


class UploadSession(Base):
    __tablename__ = "upload_session"
    project_id: Mapped[uuid.UUID] = fk("project.id")
    user_id: Mapped[uuid.UUID] = fk("app_user.id")
    filename: Mapped[str] = mapped_column(String(300))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    received_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    sha256: Mapped[str | None] = mapped_column(String(64))
    completed: Mapped[bool] = mapped_column(default=False)


class AuditEvent(Base):
    __tablename__ = "audit_event"
    __table_args__ = (Index("ix_audit_event_entity", "entity_type", "entity_id"),)
    org_id: Mapped[uuid.UUID | None] = fk("organization.id")
    # No FK: the trail must survive deletion of the project it describes.
    project_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    user_id: Mapped[uuid.UUID | None] = fk("app_user.id", "SET NULL")
    action: Mapped[str] = mapped_column(String(50))
    entity_type: Mapped[str] = mapped_column(String(50))
    entity_id: Mapped[uuid.UUID | None]
    detail: Mapped[dict[str, Any]] = mapped_column(default=dict)
