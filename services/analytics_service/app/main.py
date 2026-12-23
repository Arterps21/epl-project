import httpx
import psycopg
from fastapi import FastAPI, HTTPException, Depends
from redis.exceptions import RedisError

from . import cache, store
from .auth import current_user
from .jobs import router as jobs_router
from .saved_analyses import router as saved_analyses_router


app = FastAPI(title="EPL Weather Analytics - Analytics Service", version="0.2.0")
app.include_router(jobs_router, dependencies=[Depends(current_user)])
app.include_router(saved_analyses_router, dependencies=[Depends(current_user)])


@app.get("/health")
def health():
    return {"status": "ok", "service": "analytics-service"}


@app.get("/health/db")
def database_health():
    try:
        with store.connect() as conn:
            conn.execute("SELECT 1 FROM analytics_jobs LIMIT 1")
    except psycopg.Error as exc:
        raise HTTPException(status_code=503, detail="Job storage unavailable") from exc
    return {"status": "ok", "database": "postgresql"}


@app.get("/health/redis")
async def redis_health():
    try:
        await cache.command("ping")
    except (RedisError, OSError, TimeoutError) as exc:
        raise HTTPException(status_code=503, detail="Redis unavailable") from exc
    return {"status": "ok", "cache": "redis"}


@app.get("/teams", response_model=list[str], tags=["teams"])
def list_teams(user=Depends(current_user)) -> list[str]:
    """Expose the team directory without direct access to the match database."""
    try:
        with httpx.Client(timeout=httpx.Timeout(5.0, connect=2.0), trust_env=False) as client:
            response = client.get("http://match-service:8001/teams")
            response.raise_for_status()
            names = response.json()
            if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
                raise ValueError("Invalid team directory")
            return names
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(status_code=503, detail="Список команд временно недоступен") from exc


# Prometheus metrics
from time import perf_counter
from fastapi import Request, Response
from prometheus_client import (
    Counter, Histogram, Gauge,
    generate_latest, CONTENT_TYPE_LATEST,
)

HTTP_REQUESTS = Counter(
    "epl_http_requests_total",
    "Total HTTP requests",
    ["method", "path", "status"],
)

HTTP_DURATION = Histogram(
    "epl_http_request_duration_seconds",
    "HTTP request duration",
    ["method", "path"],
)

HTTP_ACTIVE = Gauge(
    "epl_http_requests_in_progress",
    "Active HTTP requests",
)


@app.middleware("http")
async def prometheus_middleware(request: Request, call_next):
    if request.url.path == "/metrics":
        return await call_next(request)

    started = perf_counter()
    status = 500
    HTTP_ACTIVE.inc()

    try:
        response = await call_next(request)
        status = response.status_code
        return response

    finally:
        route = request.scope.get("route")
        path = getattr(route, "path", "unmatched")

        HTTP_REQUESTS.labels(
            request.method, path, status
        ).inc()

        HTTP_DURATION.labels(
            request.method, path
        ).observe(perf_counter() - started)

        HTTP_ACTIVE.dec()


@app.get("/metrics", include_in_schema=False)
def prometheus_metrics():
    return Response(
        content=generate_latest(),
        headers={"Content-Type": CONTENT_TYPE_LATEST},
    )
