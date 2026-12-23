"""Publish the durable outbox, including delayed retries and dead letters."""
import json
import logging
import time

import pika
import psycopg

from . import broker, store


log = logging.getLogger(__name__)


def dispatch_one() -> bool:
    with store.connect() as conn:
        event = conn.execute(
            """SELECT * FROM analytics_outbox WHERE published_at IS NULL AND available_at <= now()
               ORDER BY available_at, id LIMIT 1 FOR UPDATE SKIP LOCKED""",
        ).fetchone()
        if event is None:
            return False
        try:
            with broker.connect() as connection:
                channel = connection.channel()
                broker.prepare(channel)
                channel.confirm_delivery()
                broker.publish(channel, event["destination"],
                               json.dumps(event["payload"]).encode(), str(event["id"]))
            # Confirm first, commit second. A crash here can duplicate delivery.
            conn.execute(
                """UPDATE analytics_outbox SET published_at = now(),
                   publish_attempts = publish_attempts + 1, last_error = NULL WHERE id = %s""",
                (event["id"],),
            )
            log.info("Published event=%s job=%s queue=%s", event["id"], event["job_id"],
                     event["destination"])
        except (pika.exceptions.AMQPError, OSError) as exc:
            delay = min(30, 2 ** min(event["publish_attempts"] + 1, 5))
            conn.execute(
                """UPDATE analytics_outbox SET publish_attempts = publish_attempts + 1,
                   available_at = now() + %s * interval '1 second', last_error = %s WHERE id = %s""",
                (delay, type(exc).__name__, event["id"]),
            )
            log.warning("Publication delayed event=%s delay=%ss reason=%s", event["id"], delay,
                        type(exc).__name__)
    return True


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    next_recovery = 0.0
    while True:
        try:
            if time.monotonic() >= next_recovery:
                recovered = store.recover_stale_jobs()
                if recovered:
                    log.warning("Recovered %s stalled jobs", recovered)
                next_recovery = time.monotonic() + 10
            if not dispatch_one():
                time.sleep(1)
        except (psycopg.Error, OSError):
            log.exception("Outbox database unavailable; retry in 3s")
            time.sleep(3)


if __name__ == "__main__":
    main()
