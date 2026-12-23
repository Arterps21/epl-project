import logging

import psycopg
from fastapi import APIRouter, HTTPException, Path

from . import store
from .schemas import JobRequest


log = logging.getLogger(__name__)
router = APIRouter(prefix="/analytics/jobs", tags=["jobs"])


@router.post("", status_code=202)
def create_job(request: JobRequest):
    try:
        job_id = store.create_job(request)
    except psycopg.Error as exc:
        log.exception("Could not durably accept job")
        raise HTTPException(status_code=503, detail="Job storage unavailable") from exc
    # 202 means durably accepted, not necessarily already published to RabbitMQ.
    return {"job_id": job_id, "status": "queued"}


@router.get("/{job_id}")
def get_job(job_id: str = Path(pattern=r"^[0-9a-f]{32}$")):
    try:
        job = store.read_job(job_id)
    except psycopg.Error as exc:
        raise HTTPException(status_code=503, detail="Job storage unavailable") from exc
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return job
