"""Job lifecycle: creation, execution with progress/cancellation, and the import pipeline."""

import logging
import time
import traceback
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from geoalchemy2.shape import from_shape
from shapely import force_3d, make_valid
from shapely.geometry import box
from shapely.ops import transform as shapely_transform
from sqlalchemy import delete, func, insert, select
from sqlalchemy.orm import Session

from . import rendering
from .config import get_settings
from .db import SessionLocal
from .geo.crs import describe, is_real, parse_crs, vertical_name
from .importers import Cancelled, Ctx, ImportFailed, detect
from .importers.vector import iter_features, vector_source
from .models import AnalysisJob, Dataset, DatasetVersion, Feature, Layer, Project, User
from .storage import StorageError, reset_dir, version_dir

log = logging.getLogger("geotwin.jobs")
MAX_ATTEMPTS = 3
FINAL = ("succeeded", "failed", "cancelled")
Handler = Callable[["Run"], None]
HANDLERS: dict[str, Handler] = {}


def handler(kind: str) -> Callable[[Handler], Handler]:
    def deco(fn: Handler) -> Handler:
        HANDLERS[kind] = fn
        return fn

    return deco


class Run:
    """Execution context handed to job handlers."""

    def __init__(self, db: Session, job: AnalysisJob) -> None:
        self.db, self.job = db, job
        self.project = db.get_one(Project, job.project_id)
        self._last = 0.0

    def progress(self, value: float, message: str = "") -> None:
        now = time.monotonic()
        if now - self._last < 0.5:
            return
        self._last = now
        self.job.progress = float(min(max(value, 0.0), 1.0))
        self.job.message = message
        self.db.commit()
        if self.db.scalar(
            select(AnalysisJob.cancel_requested).where(AnalysisJob.id == self.job.id)
        ):
            raise Cancelled

    def part(self, start: float, end: float) -> Callable[[float, str], None]:
        def scaled(p: float, m: str = "") -> None:
            self.progress(start + (end - start) * p, m)

        return scaled


def enqueue(job_id: uuid.UUID) -> None:
    if get_settings().jobs_eager:
        run_job(job_id)
    else:
        from .worker import run_job_task

        run_job_task.delay(str(job_id))


def create_job(
    db: Session,
    project: Project,
    user: User | None,
    kind: str,
    params: dict[str, Any],
    dataset: Dataset | None = None,
) -> AnalysisJob:
    job = AnalysisJob(
        project_id=project.id,
        dataset_id=dataset.id if dataset else None,
        created_by=user.id if user else None,
        kind=kind,
        params=params,
    )
    db.add(job)
    db.commit()
    enqueue(job.id)
    db.refresh(job)
    return job


def run_job(job_id: uuid.UUID) -> str:
    """Run one job. Safe to call twice: finished jobs are skipped, outputs are rebuilt."""
    with SessionLocal() as db:
        job = db.scalar(select(AnalysisJob).where(AnalysisJob.id == job_id).with_for_update())
        if job is None or job.status in FINAL:
            return "skipped"
        if job.attempts >= MAX_ATTEMPTS:
            # Redelivered after killing workers (typically out of memory). Stop the loop.
            _finish(db, job, "failed", "The worker stopped repeatedly while running this job.")
            return "failed"
        if job.cancel_requested:
            _finish(db, job, "cancelled")
            return "cancelled"
        job.status, job.attempts = "running", job.attempts + 1
        job.started_at, job.error = datetime.now(UTC), None
        db.commit()
        log.info("job started", extra={"job": str(job.id), "kind": job.kind})
        try:
            key = job.kind.split(":")[0]
            HANDLERS[key](Run(db, job))
            job.progress = 1.0
            _finish(db, job, "succeeded")
        except Cancelled:
            db.rollback()
            _finish(db, job, "cancelled")
        except (ImportFailed, StorageError, ValueError) as e:
            db.rollback()
            _finish(db, job, "failed", str(e))
        except Exception as e:
            db.rollback()
            log.error("job crashed: %s", traceback.format_exc(), extra={"job": str(job_id)})
            _finish(db, job, "failed", f"Internal error ({type(e).__name__}). See the worker log.")
        return job.status


def _finish(db: Session, job: AnalysisJob, status: str, error: str | None = None) -> None:
    job.status, job.error, job.finished_at = status, error, datetime.now(UTC)
    if status != "succeeded" and job.dataset_id and job.kind in ("import", "render"):
        ds = db.get(Dataset, job.dataset_id)
        if ds:
            ds.status, ds.error = status, error or "Cancelled by the user"
    db.commit()
    log.info("job finished", extra={"job": str(job.id), "kind": job.kind, "status": status})


def current_version(db: Session, ds: Dataset) -> DatasetVersion:
    return db.scalars(
        select(DatasetVersion).where(
            DatasetVersion.dataset_id == ds.id, DatasetVersion.number == ds.current_version
        )
    ).one()


def note(v: DatasetVersion, step: str, **detail: Any) -> None:
    from . import __version__

    entry = {
        "step": step,
        "at": datetime.now(UTC).isoformat(),
        "software": f"geotwin {__version__}",
    }
    v.provenance = [*v.provenance, entry | detail]


@handler("import")
def import_dataset(run: Run) -> None:
    db = run.db
    ds = db.get_one(Dataset, run.job.dataset_id)
    v = current_version(db, ds)
    base = version_dir(ds.project_id, ds.id, v.number)
    src = base / "raw" / v.filename
    ds.status, ds.error = "processing", None
    db.commit()
    fmt = detect(src, v.filename)
    options = run.job.params.get("options", {})
    ctx = Ctx(
        src,
        v.filename,
        reset_dir(base / "normalized"),
        reset_dir(base / "render"),
        options,
        run.part(0, 0.5),
    )
    out = fmt.run(ctx)
    ds.kind, ds.format, ds.capabilities = fmt.kind, fmt.key, out.capabilities
    crs = parse_crs(out.crs) if out.crs else None
    v.source_crs_wkt = crs.to_wkt() if crs else None
    warnings = list(out.warnings)
    if crs is not None and is_real(crs):
        v.crs_wkt, v.crs_origin = crs.to_wkt(), "file"
        v.vertical_datum = vertical_name(crs) or "unknown"
        if v.vertical_datum == "unknown" and fmt.kind in ("pointcloud", "mesh", "splat"):
            warnings.append(
                "The file does not say which vertical datum its heights use. They are shown as "
                "ellipsoidal heights until you set a height correction."
            )
    elif crs is not None:
        warnings.append(
            f"The file declares a local system ('{crs.name}') without a position on Earth."
        )
    v.transform = out.transform
    v.meta = out.meta | {"warnings": warnings, "crs_suggestion": out.crs_suggestion}
    note(
        v,
        "import",
        format=fmt.key,
        options=options,
        sha256=v.sha256,
        crs=describe(v.source_crs_wkt),
        transform=out.transform,
    )
    if v.crs_wkt is None:
        ds.status = "needs_crs"
        db.commit()
        return
    db.commit()
    prepare(run, ds, v, run.part(0.5, 1.0))


@handler("render")
def render_dataset(run: Run) -> None:
    ds = run.db.get_one(Dataset, run.job.dataset_id)
    ds.status, ds.error = "processing", None
    run.db.commit()
    prepare(run, ds, current_version(run.db, ds), run.part(0, 1))


def prepare(run: Run, ds: Dataset, v: DatasetVersion, progress: Callable[..., None]) -> None:
    """Build render artefacts and database features for the CRS and transform in force."""
    db = run.db
    if not v.crs_wkt:
        raise ValueError("The dataset has no CRS")
    base = version_dir(ds.project_id, ds.id, v.number)
    norm, out = base / "normalized", base / "render"
    info = rendering.render(
        ds.kind, norm, out, v.meta, v.crs_wkt, v.transform, v.vertical_offset_m, progress
    )
    if ds.kind in ("vector", "imagery"):
        info |= load_features(run, ds, v, vector_source(base / "raw" / v.filename, norm), progress)
    v.render = info
    b = info.get("bounds")
    v.footprint = from_shape(box(b[0], b[1], b[3], b[4]), 4326) if b else None
    note(
        v,
        "render",
        crs=describe(v.crs_wkt),
        crs_origin=v.crs_origin,
        transform=v.transform,
        vertical_offset_m=v.vertical_offset_m,
        operation=info.get("operation"),
    )
    ds.status = "ready"
    if not db.scalar(select(Layer.id).where(Layer.dataset_id == ds.id)):
        top = db.scalar(select(func.max(Layer.position)).where(Layer.project_id == ds.project_id))
        db.add(
            Layer(project_id=ds.project_id, dataset_id=ds.id, name=ds.name, position=(top or 0) + 1)
        )
    db.commit()


def load_features(
    run: Run, ds: Dataset, v: DatasetVersion, path: Any, progress: Callable[..., None]
) -> dict[str, Any]:
    db = run.db
    assert v.crs_wkt
    place = rendering.Placement(v.crs_wkt, v.transform, v.vertical_offset_m)
    db.execute(delete(Feature).where(Feature.dataset_id == ds.id, Feature.version == v.number))
    total, done, empty, repaired = int(v.meta["features"]), 0, 0, 0

    def move(x: Any, y: Any, z: Any) -> Any:
        import numpy as np

        llh = place(np.column_stack([x, y, z]))
        return llh[:, 0], llh[:, 1], llh[:, 2]

    for batch in iter_features(path, v.meta.get("layer"), total):
        rows = []
        for fid, geom, props in batch:
            if geom is None or geom.is_empty:
                empty += 1
                continue
            if not geom.is_valid:
                geom = make_valid(geom)
                repaired += 1
            name = next(
                (str(props[k]) for k in ("name", "Name", "NAME", "id") if props.get(k)), None
            )
            rows.append(
                {
                    "id": uuid.uuid4(),
                    "dataset_id": ds.id,
                    "version": v.number,
                    "fid": fid,
                    "name": name[:300] if name else None,
                    "props": props,
                    "geom": from_shape(shapely_transform(move, force_3d(geom)), 4326),
                }
            )
        if rows:
            db.execute(insert(Feature), rows)
        done += len(batch)
        progress(done / total, f"Loaded {done:,} of {total:,} features")
    return {
        "features_loaded": done - empty,
        "features_empty": empty,
        "geometries_repaired": repaired,
    }
