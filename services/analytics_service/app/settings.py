import os


QUEUE_NAME = "analytics_jobs"
DLQ_NAME = "analytics_jobs_dlq"
MAX_ATTEMPTS = 3
RETRY_DELAYS = (5, 15)
JOB_LEASE_SECONDS = 90
CACHE_TTL = 3600
CACHE_VERSION = os.getenv("ANALYTICS_CACHE_VERSION", "v1")
REDIS_DEADLINE = 1.0


def retry_delay(attempt: int) -> int:
    return RETRY_DELAYS[min(max(attempt - 1, 0), len(RETRY_DELAYS) - 1)]
