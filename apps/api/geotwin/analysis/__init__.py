"""Analysis execution, shared by the API (interactive tools) and the workers."""

import uuid
from typing import Any

from sqlalchemy.orm import Session

from ..jobs import Run, handler
from ..models import AnalysisJob, AnalysisResult, Dataset, Project, User
from . import spatial, surface  # noqa: F401 - importing registers the tools
from .base import TOOLS, Env, Output, provenance
from .surface import dump


def execute(
    db: Session,
    project: Project,
    key: str,
    params: dict[str, Any],
    name: str | None = None,
    job: AnalysisJob | None = None,
    progress: Any = lambda p, m="": None,
    save: bool = True,
) -> tuple[AnalysisResult, Output]:
    t = TOOLS[key]
    parsed = t.params.model_validate(params)
    env = Env(db, project, uuid.uuid4(), progress)
    if t.needs_metric_crs:
        env.crs  # noqa: B018 - raises a clear error early
    out = t.run(env, parsed)
    clean = parsed.model_dump(mode="json")
    payload = dump(out) | {"provenance": provenance(env, key, clean, out.datasets)}
    result = AnalysisResult(
        id=env.result_id,
        project_id=project.id,
        job_id=job.id if job else None,
        tool=key,
        name=(name or t.label)[:300],
        payload=payload,
        params=clean,
    )
    if save:
        db.add(result)
    return result, out


@handler("analysis")
def run_analysis(run: Run) -> None:
    key = run.job.kind.split(":", 1)[1]
    _, out = execute(
        run.db,
        run.project,
        key,
        run.job.params["params"],
        run.job.params.get("name"),
        run.job,
        run.progress,
    )
    run.db.commit()
    derived = out.artifacts.get("derived_dataset_id")
    if derived:
        # A derived dataset takes the normal import path, so it behaves like any upload.
        from ..jobs import create_job

        ds = run.db.get_one(Dataset, uuid.UUID(derived))
        user = run.db.get(User, run.job.created_by) if run.job.created_by else None
        create_job(run.db, run.project, user, "import", {"options": {"role": "dem"}}, ds)
