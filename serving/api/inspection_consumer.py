"""Async inspection consumer and expired-lease recovery, with DB fencing."""
import json
import logging
import os
import random
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from uuid import UUID, uuid4

from image_storage import ImageIntegrityError, image_relative_path, read_image, storage_root
from inference_service import ImageInputError, run_inference, validate_image

logger = logging.getLogger(__name__)
MAX_FILE_SIZE = 5 * 1024 * 1024


@dataclass(frozen=True)
class Claim:
    job_id: UUID
    attempt_no: int
    token: UUID
    user_id: int
    filename: str
    digest: str
    image_path: str
    model_choice: str
    max_attempts: int


class LostClaim(Exception):
    pass


def decode_message(body):
    if len(body) > 4096:
        raise ValueError('Oversized message')
    obj = json.loads(body)
    if not isinstance(obj, dict) or set(obj) != {'job_id', 'attempt_no'}:
        raise ValueError('Invalid message fields')
    attempt = obj['attempt_no']
    if type(attempt) is not int or not 1 <= attempt <= 2147483647:
        raise ValueError('Invalid attempt number')
    if not isinstance(obj['job_id'], str):
        raise ValueError('Invalid job ID')
    return UUID(obj['job_id']), attempt


def claim_job(db, job_id, attempt_no, lease_seconds):
    if not 1 <= lease_seconds <= 86400:
        raise ValueError('Invalid lease duration')
    with db.connect_db() as conn:
        # No status predicate: wait for Publisher to commit QUEUED first.
        row = conn.execute(
            'SELECT execution_mode, status, attempt_count, max_attempts, '
            'user_id, filename, content_sha256, image_path, model_choice '
            'FROM inspection_jobs WHERE job_id = %s FOR UPDATE', (job_id,),
        ).fetchone()
        if row is None or row[0:2] != ('async', 'QUEUED'):
            return None
        if attempt_no != row[2] + 1 or attempt_no > row[3]:
            return None
        token = uuid4()
        changed = conn.execute(
            "UPDATE inspection_jobs SET status='RUNNING', attempt_count=%s, "
            "claim_token=%s, started_at=clock_timestamp(), updated_at=clock_timestamp(), "
            "lease_until=clock_timestamp() + (%s * interval '1 second') "
            "WHERE job_id=%s AND status='QUEUED' AND attempt_count+1=%s",
            (attempt_no, token, lease_seconds, job_id, attempt_no),
        )
        if changed.rowcount != 1:
            raise LostClaim('Claim changed')
        return Claim(job_id, attempt_no, token, *row[4:9], row[3])


# All final writes are fenced by token, attempt, state and database time.
OWNED = ("job_id=%s AND execution_mode='async' AND status='RUNNING' "
         "AND attempt_count=%s AND claim_token=%s "
         "AND lease_until > clock_timestamp()")


def ownership_args(claim):
    return claim.job_id, claim.attempt_no, claim.token


def complete_job(db, claim, record, response):
    if record['id'] != str(claim.job_id) or record['user_id'] != claim.user_id:
        raise ValueError('Result identity mismatch')
    if response['id'] != str(claim.job_id):
        raise ValueError('Response identity mismatch')
    with db.connect_db() as conn:
        row = conn.execute('SELECT job_id FROM inspection_jobs WHERE ' + OWNED +
                           ' FOR UPDATE', ownership_args(claim)).fetchone()
        if row is None:
            return False
        db.persist_automatic_inference(conn, record, response['review_required'])
        changed = conn.execute(
            "UPDATE inspection_jobs SET status='COMPLETED', response=%s::jsonb, "
            "completed_at=clock_timestamp(), updated_at=clock_timestamp(), "
            "claim_token=NULL, lease_until=NULL, last_error=NULL WHERE " + OWNED,
            (json.dumps(response, allow_nan=False), *ownership_args(claim)),
        )
        if changed.rowcount != 1:
            # Roll back the inference/review insert too, if lease expired mid-write.
            raise LostClaim('Lease expired during result persistence')
        return True


def schedule_failure(conn, job_id, attempt_no, token, max_attempts, error,
                     permanent, expired, jitter):
    guard = ("job_id=%s AND execution_mode='async' AND status='RUNNING' "
             "AND attempt_count=%s AND claim_token=%s AND lease_until " +
             ('<= clock_timestamp()' if expired else '> clock_timestamp()'))
    args = (job_id, attempt_no, token)
    if permanent or attempt_no >= max_attempts:
        changed = conn.execute(
            "UPDATE inspection_jobs SET status='FAILED', last_error=%s, "
            "claim_token=NULL, lease_until=NULL, updated_at=clock_timestamp() WHERE " + guard,
            (error, *args),
        )
        return 'failed' if changed.rowcount == 1 else 'stale'
    delay = min(300, 10 * 2 ** min(attempt_no - 1, 5) + jitter())
    row = conn.execute(
        "UPDATE inspection_jobs SET status='RETRY_WAIT', last_error=%s, "
        "next_retry_at=clock_timestamp() + (%s * interval '1 second'), "
        "claim_token=NULL, lease_until=NULL, updated_at=clock_timestamp() WHERE " + guard +
        ' RETURNING next_retry_at', (error, delay, *args),
    ).fetchone()
    if row is None:
        return 'stale'
    conn.execute('INSERT INTO inspection_outbox (job_id, attempt_no, available_at) '
                 'VALUES (%s,%s,%s)', (job_id, attempt_no + 1, row[0]))
    return 'retry'


def fail_job(db, claim, error, permanent=False, jitter=random.random):
    with db.connect_db() as conn:
        return schedule_failure(conn, claim.job_id, claim.attempt_no, claim.token,
                                claim.max_attempts, error, permanent, False, jitter)


def recover_one(db, jitter=random.random):
    with db.connect_db() as conn:
        row = conn.execute(
            "SELECT job_id, attempt_count, claim_token, max_attempts FROM inspection_jobs "
            "WHERE execution_mode='async' AND status='RUNNING' "
            "AND lease_until <= clock_timestamp() ORDER BY lease_until, job_id "
            "LIMIT 1 FOR UPDATE SKIP LOCKED"
        ).fetchone()
        if row is None:
            return 'idle'
        return schedule_failure(conn, *row, 'LeaseExpired', False, True, jitter)


def process_message(db, body, infer, lease_seconds=300):
    """Return ack/reject only after durable decisions. DB errors propagate."""
    try:
        job_id, attempt = decode_message(body)
    except (ValueError, TypeError, UnicodeError, RecursionError):
        logger.warning('Rejecting invalid inspection message')
        return 'reject'
    claim = claim_job(db, job_id, attempt, lease_seconds)
    if claim is None:
        # PENDING/RETRY_WAIT still have a durable outbox; RUNNING has a lease.
        # Recovery MUST be active before consumption is enabled.
        return 'ack'
    try:
        record, response = infer(claim)
    except (ImageIntegrityError, ImageInputError) as exc:
        fail_job(db, claim, type(exc).__name__, permanent=True)
    except Exception as exc:
        # Missing file/NFS errors and model failures are bounded retries.
        logger.warning('Inspection inference failed: %s', type(exc).__name__)
        fail_job(db, claim, type(exc).__name__)
    else:
        try:
            complete_job(db, claim, record, response)
        except LostClaim:
            # Inference writes rolled back; expired lease is recovered separately.
            pass
    return 'ack'


class ModelRunner:
    def __init__(self, root, tracking_uri, detector_uri, classifier_uri):
        from model_service import load_model
        from db import model_version
        self.root = storage_root(root)
        model_version(detector_uri)  # current result schema requires numeric versions
        self.detector_uri = detector_uri
        self.classifier_uri = classifier_uri
        self.detector = load_model(tracking_uri, detector_uri)
        self.classifier = None
        if classifier_uri:
            model_version(classifier_uri)
            try:
                self.classifier = load_model(tracking_uri, classifier_uri)
            except Exception as exc:
                logger.warning('Optional classifier unavailable: %s', type(exc).__name__)

    def __call__(self, claim):
        started = time.perf_counter()
        if claim.image_path != image_relative_path(claim.job_id, claim.digest):
            raise ImageIntegrityError('Stored path mismatch')
        data = read_image(self.root, claim.job_id, claim.digest, MAX_FILE_SIZE)
        width, height = validate_image(data, MAX_FILE_SIZE)
        return run_inference(data=data, width=width, height=height,
                             selected_model=self.detector, classifier=self.classifier,
                             selected_model_name=self.detector_uri,
                             classifier_name=self.classifier_uri,
                             model_choice=claim.model_choice, user_id=claim.user_id,
                             filename=claim.filename, started_at=started,
                             automation_job_id=claim.job_id)


def handle_delivery(db, connection, channel, method, body, infer, lease_seconds, pool):
    future = pool.submit(process_message, db, body, infer, lease_seconds)
    try:
        while not future.done():
            connection.process_data_events(time_limit=0.25)
    finally:
        # If the channel dies, don't accept another message until the old
        # inference thread ends; any committed result stays.
        decision = future.result()
    if decision == 'ack':
        channel.basic_ack(delivery_tag=method.delivery_tag)
    else:
        channel.basic_reject(delivery_tag=method.delivery_tag, requeue=False)


def consume(db, pika, infer, lease_seconds):
    url = os.environ.get('RABBITMQ_URL', '')
    queue = os.getenv('INSPECTION_QUEUE', 'zerodefect.inspection.jobs')
    if not url or not queue:
        raise ValueError('RabbitMQ URL and queue must be configured')
    # Only Publisher declares topology; Consumer waits until it exists.
    # basic_get fetches one message at a time, one in-flight inference/process.
    with ThreadPoolExecutor(max_workers=1) as pool:
        while True:
            connection = None
            try:
                p = pika.URLParameters(url)
                p.heartbeat = 30
                p.socket_timeout = 5
                p.stack_timeout = 15
                p.blocked_connection_timeout = 15
                p.connection_attempts = 1
                connection = pika.BlockingConnection(p)
                channel = connection.channel()
                channel.queue_declare(queue=queue, passive=True)
                while True:
                    method, _, body = channel.basic_get(queue=queue, auto_ack=False)
                    if method is None:
                        connection.sleep(0.5)
                        continue
                    handle_delivery(db, connection, channel, method, body,
                                    infer, lease_seconds, pool)
            except Exception as exc:
                # No ACK on DB/transport errors. Closing requeues unacked work.
                logger.warning('Consumer connection or processing failed: %s', type(exc).__name__)
            finally:
                if connection is not None and connection.is_open:
                    try:
                        connection.close()
                    except Exception:
                        logger.warning('Consumer connection close failed')
            time.sleep(2)


def main():
    import argparse
    import db
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser()
    parser.add_argument('--recover', action='store_true')
    args = parser.parse_args()
    if args.recover:
        while True:
            try:
                result = recover_one(db)
                if result == 'idle':
                    time.sleep(1)
                else:
                    logger.info('Expired inspection lease: %s', result)
            except Exception as exc:
                logger.warning('Recovery transaction failed: %s', type(exc).__name__)
                time.sleep(2)
    else:
        import pika
        lease = int(os.getenv('INSPECTION_LEASE_SECONDS', '300'))
        if not 1 <= lease <= 86400:
            raise ValueError('Invalid lease duration')
        root = os.environ.get('INSPECTION_STORAGE_DIR', '').strip()
        infer = ModelRunner(root, os.getenv('MLFLOW_TRACKING_URI', 'http://mlflow:5000'),
                            os.getenv('MODEL_URI', '').strip(),
                            os.getenv('CLASSIFIER_MODEL_URI', '').strip())
        consume(db, pika, infer, lease)


if __name__ == '__main__':
    main()
