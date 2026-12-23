"""PostgreSQL owns job state and outgoing messages; Redis is optional."""
import hashlib
import os
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .schemas import JobMessage, JobRequest
from .settings import DLQ_NAME, JOB_LEASE_SECONDS, MAX_ATTEMPTS, QUEUE_NAME, retry_delay


def connect() -> psycopg.Connection:
    return psycopg.connect(
        host=os.getenv("ANALYTICS_DB_HOST", "analytics-db"),
        port=5432,
        dbname=os.environ["ANALYTICS_DB_NAME"],
        user=os.environ["ANALYTICS_DB_USER"],
        password=os.environ["ANALYTICS_DB_PASSWORD"],
        connect_timeout=3,
        options="-c statement_timeout=3000 -c lock_timeout=1500",
        row_factory=dict_row,
    )


def enqueue(conn, job: dict, *, delay: int = 0, dead: bool = False, reason: str = "") -> None:
    payload = {
        "job_id": job["job_id"], "team": job["team"], "season": job["season"],
        "attempt": job["attempts"] + (0 if dead else 1),
    }
    if dead:
        payload["error"] = reason
    conn.execute(
        """INSERT INTO analytics_outbox(job_id, destination, payload, available_at)
           VALUES (%s, %s, %s, now() + %s * interval '1 second')""",
        (job["job_id"], DLQ_NAME if dead else QUEUE_NAME, Jsonb(payload), delay),
    )


def create_job(request: JobRequest) -> str:
    job_id = uuid4().hex
    with connect() as conn:
        job = conn.execute(
            """INSERT INTO analytics_jobs(job_id, team, season, status)
               VALUES (%s, %s, %s, 'queued') RETURNING *""",
            (job_id, request.team, request.season),
        ).fetchone()
        enqueue(conn, job)
    return job_id


def read_job(job_id: str) -> dict | None:
    with connect() as conn:
        job = conn.execute(
            """SELECT job_id, team, season, status, attempts, result, error
               FROM analytics_jobs WHERE job_id = %s""", (job_id,),
        ).fetchone()
    return job


def claim_job(message: JobMessage) -> str:
    with connect() as conn:
        job = conn.execute(
            "SELECT * FROM analytics_jobs WHERE job_id = %s FOR UPDATE", (message.job_id,),
        ).fetchone()
        if job is None:
            return "unknown"
        if (job["team"], job["season"]) != (message.team, message.season):
            return "invalid"
        if job["status"] != "queued" or message.attempt != job["attempts"] + 1:
            return "duplicate"
        conn.execute(
            """UPDATE analytics_jobs SET status = 'running', attempts = %s,
               lease_until = now() + %s * interval '1 second', updated_at = now(), error = NULL
               WHERE job_id = %s""", (message.attempt, JOB_LEASE_SECONDS, message.job_id),
        )
    return "claimed"


def finish_job(message: JobMessage, result: dict) -> None:
    with connect() as conn:
        # Attempt number fences off workers whose lease has expired.
        conn.execute(
            """UPDATE analytics_jobs SET status = 'done', result = %s, error = NULL,
               lease_until = NULL, updated_at = now()
               WHERE job_id = %s AND status = 'running' AND attempts = %s""",
            (Jsonb(result), message.job_id, message.attempt),
        )


def fail_or_retry(conn, job: dict, reason: str, *, temporary: bool) -> None:
    retry = temporary and job["attempts"] < MAX_ATTEMPTS
    conn.execute(
        """UPDATE analytics_jobs SET status = %s, error = %s, lease_until = NULL,
           updated_at = now() WHERE job_id = %s""",
        ("queued" if retry else "failed", reason, job["job_id"]),
    )
    enqueue(conn, job, delay=retry_delay(job["attempts"]) if retry else 0,
            dead=not retry, reason=reason)


def fail_job(message: JobMessage, reason: str, *, temporary: bool) -> None:
    with connect() as conn:
        job = conn.execute(
            "SELECT * FROM analytics_jobs WHERE job_id = %s FOR UPDATE", (message.job_id,),
        ).fetchone()
        if job and job["status"] == "running" and job["attempts"] == message.attempt:
            fail_or_retry(conn, job, reason, temporary=temporary)


def defer_busy_job(message: JobMessage) -> None:
    """Another worker is calculating the same query; defer without spending a try."""
    with connect() as conn:
        job = conn.execute(
            "SELECT * FROM analytics_jobs WHERE job_id = %s FOR UPDATE", (message.job_id,),
        ).fetchone()
        if job and job["status"] == "running" and job["attempts"] == message.attempt:
            job["attempts"] -= 1
            conn.execute(
                """UPDATE analytics_jobs SET status = 'queued', attempts = %s,
                   lease_until = NULL, updated_at = now() WHERE job_id = %s""",
                (job["attempts"], message.job_id),
            )
            enqueue(conn, job, delay=5)


def query_lock_key(key: str) -> int:
    return int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "big", signed=True)


def dead_letter_invalid(body: bytes, reason: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO analytics_outbox(destination, payload) VALUES (%s, %s)",
            (DLQ_NAME, Jsonb({"error": reason, "raw": body[:4096].decode("utf-8", errors="replace")})),
        )


def recover_stale_jobs() -> int:
    with connect() as conn:
        jobs = conn.execute(
            """SELECT * FROM analytics_jobs WHERE status = 'running' AND lease_until < now()
               ORDER BY lease_until LIMIT 20 FOR UPDATE SKIP LOCKED""",
        ).fetchall()
        for job in jobs:
            fail_or_retry(conn, job, "Worker lease expired", temporary=True)
        # Recover a confirmed publication that was lost or never picked up.
        queued = conn.execute(
            """SELECT * FROM analytics_jobs j WHERE status = 'queued'
               AND updated_at < now() - interval '120 seconds'
               AND NOT EXISTS (SELECT 1 FROM analytics_outbox o
                               WHERE o.job_id = j.job_id AND o.published_at IS NULL)
               ORDER BY updated_at LIMIT 20 FOR UPDATE SKIP LOCKED""",
        ).fetchall()
        for job in queued:
            enqueue(conn, job)
            conn.execute("UPDATE analytics_jobs SET updated_at = now() WHERE job_id = %s",
                         (job["job_id"],))
    return len(jobs) + len(queued)
