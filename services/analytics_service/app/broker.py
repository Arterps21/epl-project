import os

import pika

from .settings import DLQ_NAME, QUEUE_NAME


def connect() -> pika.BlockingConnection:
    return pika.BlockingConnection(pika.ConnectionParameters(
        host=os.getenv("RABBITMQ_HOST", "rabbitmq-ha"),
        credentials=pika.PlainCredentials(
            os.environ["RABBITMQ_USER"], os.environ["RABBITMQ_PASSWORD"],
        ),
        connection_attempts=1, socket_timeout=3, stack_timeout=5,
        heartbeat=30, blocked_connection_timeout=5,
    ))


def prepare(channel) -> None:
    channel.queue_declare(queue=QUEUE_NAME, durable=True, arguments={"x-queue-type": "quorum"})
    channel.queue_declare(queue=DLQ_NAME, durable=True, arguments={"x-queue-type": "quorum"})


def publish(channel, destination: str, body: bytes, message_id: str) -> None:
    channel.basic_publish(
        exchange="", routing_key=destination, body=body, mandatory=True,
        properties=pika.BasicProperties(
            content_type="application/json", delivery_mode=2, message_id=message_id,
        ),
    )
