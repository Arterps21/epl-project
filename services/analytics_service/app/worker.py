import asyncio
import logging
import time

import httpx
import pika
import psycopg
from pydantic import ValidationError

from . import broker, cache, store
from .analytics import calculate_team_weather
from .schemas import JobMessage
from .settings import QUEUE_NAME


log = logging.getLogger(__name__)


def temporary_error(exc: Exception) -> bool:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in {408, 429} or exc.response.status_code >= 500
    return isinstance(exc, (httpx.TransportError, psycopg.OperationalError))


def error_message(exc: Exception) -> str:
    if isinstance(exc, ValueError) and str(exc) == "No matches found":
        return "No matches found for this team and season"
    if isinstance(exc, httpx.HTTPError):
        return "Source services unavailable" if temporary_error(exc) else "Source request rejected"
    return "Job processing failed"


def run_calculation(message: JobMessage, loop: asyncio.AbstractEventLoop) -> dict | None:
    key = cache.result_key(message.team, message.season)
    # Released on transaction end, including connection loss. Other queries use other locks.
    with store.connect() as conn:
        locked = conn.execute("SELECT pg_try_advisory_xact_lock(%s) AS locked",
                              (store.query_lock_key(key),)).fetchone()["locked"]
        if not locked:
            return None
        result, cache_status = loop.run_until_complete(cache.read_result(key))
        if result is None:
            result = calculate_team_weather(message.team, message.season)
            saved = loop.run_until_complete(cache.write_result(key, result))
            if not saved:
                cache_status = "unavailable"
        log.info("Cache %s job=%s team=%s season=%s", cache_status, message.job_id,
                 message.team, message.season)
        return {**result, "cache": cache_status}


def process_job(channel, method, properties, body, *, loop) -> None:
    try:
        message = JobMessage.model_validate_json(body)
    except ValidationError:
        store.dead_letter_invalid(body, "Malformed job message")
        channel.basic_ack(method.delivery_tag)
        log.warning("Malformed message saved to DLQ outbox")
        return

    claim = store.claim_job(message)
    if claim in {"unknown", "invalid"}:
        store.dead_letter_invalid(body, "Unknown job or mismatched parameters")
    elif claim == "claimed":
        log.info("Running job=%s attempt=%s", message.job_id, message.attempt)
        try:
            result = run_calculation(message, loop)
            if result is None:
                store.defer_busy_job(message)
            else:
                store.finish_job(message, result)
        except psycopg.Error:
            # Close/requeue unacked delivery; durable lease recovers running jobs.
            raise
        except Exception as exc:
            log.exception("Job=%s attempt=%s temporary=%s", message.job_id,
                          message.attempt, temporary_error(exc))
            store.fail_job(message, error_message(exc), temporary=temporary_error(exc))
    else:
        log.info("Duplicate/stale delivery job=%s attempt=%s", message.job_id, message.attempt)

    # State + retry/DLQ outbox commit before acknowledging the original message.
    channel.basic_ack(method.delivery_tag)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    # Keep one loop alive: canceling slow DNS never waits for executor shutdown per job.
    loop = asyncio.new_event_loop()
    try:
        while True:
            connection = None
            try:
                connection = broker.connect()
                channel = connection.channel()
                broker.prepare(channel)
                channel.basic_qos(prefetch_count=1)
                channel.basic_consume(
                    queue=QUEUE_NAME, auto_ack=False,
                    on_message_callback=lambda ch, method, props, body: process_job(
                        ch, method, props, body, loop=loop,
                    ),
                )
                log.info("Analytics worker started")
                channel.start_consuming()
            except (pika.exceptions.AMQPError, psycopg.Error, OSError):
                log.exception("Worker dependency unavailable; reconnect in 3s")
            finally:
                if connection and connection.is_open:
                    try:
                        connection.close()
                    except pika.exceptions.AMQPError:
                        pass
            time.sleep(3)
    finally:
        loop.close()


if __name__ == "__main__":
    main()
