"""Independent durable outbox publisher. PostgreSQL is the source of truth."""
import json
import logging
import os
import random
import time

logger = logging.getLogger(__name__)

SELECT_EVENT = """
SELECT o.id, o.job_id, o.attempt_no, o.publish_attempts
FROM inspection_outbox o
JOIN inspection_jobs j ON j.job_id = o.job_id
WHERE o.published_at IS NULL AND o.available_at <= now()
  AND j.execution_mode = 'async'
  AND o.attempt_no = j.attempt_count + 1
  AND (j.status = 'PENDING'
       OR (j.status = 'RETRY_WAIT' AND j.next_retry_at <= now()))
ORDER BY o.available_at, o.id
LIMIT 1 FOR UPDATE OF o, j SKIP LOCKED
"""


def publish_one(db, publish, jitter=random.random):
    """Commit a confirmed delivery or defer the event; return after commit.

    Consumer must SELECT the job by ID FOR UPDATE (without a status filter)
    before checking state and claiming. A conditional UPDATE alone can skip
    the not-yet-QUEUED row without waiting. Lock spans publish and DB commit.
    """
    with db.connect_db() as conn:
        conn.execute("SET LOCAL idle_in_transaction_session_timeout = '60s'")
        row = conn.execute(SELECT_EVENT).fetchone()
        if row is None:
            return 'idle'
        event_id, job_id, attempt_no, previous = row
        try:
            publish(job_id, attempt_no)
        except Exception as exc:
            # Store only the exception class, never connection strings/secrets.
            delay = min(300, 2 ** min(previous + 1, 8) + jitter())
            conn.execute(
                "UPDATE inspection_outbox SET publish_attempts = publish_attempts + 1, "
                "available_at = clock_timestamp() + (%s * interval '1 second'), last_error = %s "
                "WHERE id = %s", (delay, type(exc).__name__, event_id),
            )
            result = 'deferred'
        else:
            changed = conn.execute(
                "UPDATE inspection_jobs SET status = 'QUEUED', next_retry_at = NULL, "
                "updated_at = clock_timestamp() WHERE job_id = %s "
                "AND execution_mode = 'async' AND status IN ('PENDING','RETRY_WAIT') "
                "AND attempt_count + 1 = %s", (job_id, attempt_no),
            )
            if changed.rowcount != 1:
                raise RuntimeError('Outbox job state changed unexpectedly')
            changed = conn.execute(
                "UPDATE inspection_outbox SET published_at = clock_timestamp(), "
                "publish_attempts = publish_attempts + 1, last_error = NULL "
                "WHERE id = %s AND published_at IS NULL", (event_id,),
            )
            if changed.rowcount != 1:
                raise RuntimeError('Outbox event changed unexpectedly')
            result = 'published'
    return result


class RabbitPublisher:
    def __init__(self, pika, url, exchange, queue, routing_key, queue_type):
        if not url or not all((exchange, queue, routing_key)):
            raise ValueError('RabbitMQ URL and topology must be configured')
        if queue_type not in ('classic', 'quorum'):
            raise ValueError('Invalid queue type')
        self.pika = pika
        self.url = url
        self.exchange = exchange
        self.queue = queue
        self.routing_key = routing_key
        self.queue_type = queue_type
        self.connection = None
        self.channel = None

    def close(self):
        connection = self.connection
        self.connection = self.channel = None
        if connection is not None:
            try:
                if connection.is_open:
                    connection.close()
            except Exception:
                logger.warning('RabbitMQ connection close failed')

    def connect(self):
        p = self.pika.URLParameters(self.url)
        p.heartbeat = 30
        p.socket_timeout = 5
        p.stack_timeout = 15
        p.blocked_connection_timeout = 15
        p.connection_attempts = 1
        self.connection = self.pika.BlockingConnection(p)
        self.channel = self.connection.channel()
        self.channel.exchange_declare(exchange=self.exchange, exchange_type='direct', durable=True)
        self.channel.queue_declare(queue=self.queue, durable=True,
                                   arguments={'x-queue-type': self.queue_type})
        self.channel.queue_bind(exchange=self.exchange, queue=self.queue, routing_key=self.routing_key)
        self.channel.confirm_delivery()

    def publish(self, job_id, attempt_no):
        try:
            if self.channel is None or not self.channel.is_open:
                self.close()
                self.connect()
            payload = {'job_id': str(job_id), 'attempt_no': attempt_no}
            self.channel.basic_publish(
                exchange=self.exchange, routing_key=self.routing_key,
                body=json.dumps(payload).encode('utf-8'), mandatory=True,
                properties=self.pika.BasicProperties(
                    content_type='application/json', delivery_mode=2,
                    message_id=f'{job_id}:{attempt_no}',
                ),
            )
        except Exception:
            self.close()
            raise

    def idle(self, seconds):
        # Service heartbeats during idle periods, without busy polling.
        if self.connection is None:
            time.sleep(seconds)
        else:
            try:
                self.connection.sleep(seconds)
            except Exception:
                self.close()


def main():
    import db
    import pika

    logging.basicConfig(level=logging.INFO)
    publisher = RabbitPublisher(
        pika, os.environ.get('RABBITMQ_URL', ''),
        os.getenv('INSPECTION_EXCHANGE', 'zerodefect.inspection'),
        os.getenv('INSPECTION_QUEUE', 'zerodefect.inspection.jobs'),
        os.getenv('INSPECTION_ROUTING_KEY', 'inspection.run'),
        os.getenv('INSPECTION_QUEUE_TYPE', 'classic'),
    )
    try:
        while True:
            try:
                result = publish_one(db, publisher.publish)
                if result == 'published':
                    logger.info('Inspection outbox published')
                    publisher.idle(0)
                else:
                    if result == 'deferred':
                        logger.warning('Inspection outbox deferred')
                    publisher.idle(1)
            except Exception as exc:
                logger.error('Outbox transaction failed: %s', type(exc).__name__)
                publisher.close()
                time.sleep(2)
    finally:
        publisher.close()


if __name__ == '__main__':
    main()
