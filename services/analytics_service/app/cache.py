import asyncio
import json
import logging
import os

from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import RedisError

from .settings import CACHE_TTL, CACHE_VERSION, REDIS_DEADLINE


log = logging.getLogger(__name__)


def result_key(team: str, season: str) -> str:
    return f"analytics:result:{CACHE_VERSION}:{season}:{team.strip().casefold()}"


async def command(name: str, *args):
    # This deadline includes async DNS resolution as well as connection and socket IO.
    async with asyncio.timeout(REDIS_DEADLINE):
        async with Redis(
            host=os.getenv("REDIS_HOST", "redis"), port=6379,
            decode_responses=True, socket_connect_timeout=0.4, socket_timeout=0.4,
            retry=Retry(NoBackoff(), 0),
        ) as client:
            return await getattr(client, name)(*args)


async def read_result(key: str) -> tuple[dict | None, str]:
    try:
        raw = await command("get", key)
        if raw is None:
            return None, "miss"
        result = json.loads(raw)
        if not isinstance(result, dict) or not {"team", "season", "rain", "dry"} <= result.keys():
            raise ValueError("Invalid cached result")
        return result, "hit"
    except (RedisError, OSError, TimeoutError, ValueError):
        log.warning("Result cache unavailable or corrupt: %s", key)
        return None, "unavailable"


async def write_result(key: str, result: dict) -> bool:
    try:
        await command("setex", key, CACHE_TTL, json.dumps(result, allow_nan=False))
        return True
    except (RedisError, OSError, TimeoutError):
        log.warning("Result cache write unavailable: %s", key)
        return False
