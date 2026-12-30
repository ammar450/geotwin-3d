"""Celery entry point: celery -A geotwin.worker worker"""

import uuid

from celery import Celery
from celery.signals import setup_logging
from sqlalchemy.exc import OperationalError

from .config import get_settings
from .logs import configure_logging

settings = get_settings()
app = Celery("geotwin", broker=settings.broker_url)
app.conf.update(
    task_ignore_result=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    worker_max_tasks_per_child=20,
    task_soft_time_limit=settings.job_soft_time_limit,
    task_time_limit=settings.job_soft_time_limit + 120,
    broker_connection_retry_on_startup=True,
    broker_transport_options={"visibility_timeout": settings.job_soft_time_limit + 600},
    accept_content=["json"],
)


@setup_logging.connect
def _logging(**_: object) -> None:
    configure_logging()


@app.task(
    name="geotwin.run_job", autoretry_for=(OperationalError,), retry_backoff=True, max_retries=5
)
def run_job_task(job_id: str) -> None:
    from . import analysis  # noqa: F401 - registers the analysis handlers
    from .jobs import run_job

    run_job(uuid.UUID(job_id))
