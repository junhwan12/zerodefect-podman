"""Conservative per-file retention. CLI defaults to inspection only."""
import argparse
import hashlib
import json
import os
import stat
from collections import Counter, defaultdict
from contextlib import contextmanager, ExitStack, nullcontext
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

from psycopg.rows import dict_row
from api_config import MAX_FILE_SIZE
from image_storage import ImageIntegrityError, image_relative_path, save_image, storage_root

TTL = {'normal': timedelta(minutes=10), 'defect': timedelta(minutes=120)}
DIR_FLAGS = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY


def copy_root():
    root = storage_root(os.environ["INSPECTION_IMAGE_ROOT"])
    if root.resolve(strict=True) != root:
        raise ValueError("Unsafe copy root")
    source = os.getenv("FOLDER_INPUT_ROOT")
    if source:
        path = Path(source).resolve()
        if root.is_relative_to(path) or path.is_relative_to(root):
            raise ValueError("Image storage must be separate from folder input")
    return root


def store_copy(db, conn, request_id, data):
    root = copy_root()
    with (nullcontext(conn) if conn is not None else db.connect_db()) as tx:
        _, digest = save_image(root, request_id, data)
        tx.execute("INSERT INTO inspection_images(request_id,content_sha256) VALUES (%s,%s)",
                   (request_id, digest))


def sweep(conn, apply_ids=()):
    if not apply_ids:
        return [item['id'] for item in report(conn)['copy']['candidates']]
    return [key for key in sorted(set(apply_ids)) if apply_one(conn, 'copy', key)]


def roots():
    copies = Path(os.environ['INSPECTION_IMAGE_ROOT'])
    source = os.getenv('FOLDER_INPUT_ROOT')
    source = Path(source) if source else None
    for path in (copies, source):
        if path is not None and (not path.is_absolute() or path == Path('/') or
                                 path.resolve(strict=True) != path or not path.is_dir()):
            raise ValueError('invalid or symbolic storage root')
    if source and (copies.is_relative_to(source) or source.is_relative_to(copies)
                   or copies.samefile(source)):
        raise ValueError('overlapping roots')
    return copies, source


@contextmanager
def directory(path):
    with ExitStack() as stack:
        fd = None
        for part in path.parts:
            fd = os.open(part, DIR_FLAGS, dir_fd=fd)
            stack.callback(os.close, fd)
        yield fd


def signature(st):
    return (st.st_dev, st.st_ino, st.st_size, st.st_ctime_ns, st.st_nlink)


def verify(parent, name, digest):
    if not name or name in ('.', '..') or Path(name).name != name:
        raise ValueError('invalid file name')
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    with os.fdopen(fd, 'rb') as f:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not 0 < info.st_size <= MAX_FILE_SIZE:
            raise ImageIntegrityError('shared or invalid file')
        if hashlib.sha256(f.read(MAX_FILE_SIZE + 1)).hexdigest() != digest:
            raise ImageIntegrityError('digest mismatch')
        if signature(info) != signature(os.fstat(fd)):
            raise ImageIntegrityError('file changed')
        return signature(info)


def decision(row, job, now):
    if job and job.get('busy'):
        return 'processing', None
    if row['retraining_target']:
        return 'training', None
    if row['queued'] or row['review_status'] == 'pending':
        return 'cancelled' if row['cancelled_at'] else 'pending', None
    if job and job['status'] == 'FAILED':
        if job['attempts'] < 5 or job['next_retry_at'] is not None:
            return 'retry', None
        if row['result_id'] or job['id'] != row['request_id'] or job['failure_copy'] != str(job['id']) or job.get('ref'):
            return 'unverified_failure', None
        deadline = job['updated_at'] + timedelta(hours=24)
    elif row['review_status'] == 'finalized' and row['reviewed_at'] and row['reviewed_label'] in TTL:
        deadline = row['reviewed_at'] + TTL[row['reviewed_label']]
    elif (row['review_status'] == 'not_required' and row['prediction'] in TTL
          and not row['reviewed_at'] and not row['reviewed_label']):
        completed = row['created_at']
        if job:
            completed = max(completed, job['updated_at'])
        deadline = completed + TTL[row['prediction']]
    else:
        return 'unknown', None
    return ('eligible' if now >= deadline else 'not_expired'), deadline


def snapshot(conn):
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("""SELECT i.*, r.id AS result_id, r.prediction,r.reviewed_label,r.reviewed_at,
                       r.review_status,r.created_at,r.user_id,r.lot_id,r.filename,
                       q.request_id IS NOT NULL AS queued,q.cancelled_at
                       FROM inspection_images i
                       LEFT JOIN inference_requests r ON r.id=i.request_id
                       LEFT JOIN inference_review_queue q ON q.request_id=i.request_id
                       WHERE i.deleted_at IS NULL""")
        images = cur.fetchall()
        cur.execute("""SELECT j.id,j.source_id,j.filename,j.content_sha256,j.status,j.attempts,
                       j.next_retry_at,j.updated_at,s.lot_id,s.user_id,
                       j.response->>'id' AS ref, j.response->>'filename' AS result_name,
                       j.response->>'lot_id' AS result_lot,
                       j.response->>'failure_copy_id' AS failure_copy,
                       EXISTS (
                         SELECT FROM pg_locks l WHERE l.locktype='advisory' AND l.granted
                         AND l.pid <> pg_backend_pid() AND l.objsubid=1
                         AND ((l.classid::bigint << 32) | l.objid::bigint) =
                             hashtextextended(j.source_id::text||':'||j.filename||':'||j.content_sha256,0)
                       ) AS busy
                       FROM folder_jobs j JOIN folder_sources s ON j.source_id=s.id""")
        jobs = cur.fetchall()
        cur.execute("SELECT identity FROM image_retention_events WHERE kind='input'")
        removed = {item['identity'] for item in cur}
    return images, jobs, removed


def classify(conn):
    now = conn.execute('SELECT statement_timestamp()').fetchone()[0]
    images, jobs, removed = snapshot(conn)
    links, paths = defaultdict(list), defaultdict(list)
    holds = set()
    for j in jobs:
        paths[j['source_id'], j['filename']].append(j)
        links[j['ref'] or j['failure_copy']].append(j)
    by_id = {}
    for row in images:
        refs = links[str(row['request_id'])]
        job = refs[0] if len(refs) == 1 else None
        reason, deadline = decision(row, job, now)
        if len(refs) > 1:
            reason = 'ambiguous_job'
        if job:
            if job['status'] != 'FAILED' and job['failure_copy']:
                reason = 'result_link_mismatch'
            elif job['content_sha256'] != row['content_sha256']:
                reason = 'digest_link_mismatch'
            elif job['status'] != 'FAILED' and row['result_id'] and (
                job['status'] not in ('COMPLETED', 'REVIEW') or job['next_retry_at'] is not None or
                job['filename'] != row['filename'] or job['result_name'] != row['filename'] or
                job['lot_id'] != row['lot_id'] or job['result_lot'] != str(row['lot_id']) or
                job['user_id'] != row['user_id']):
                reason = 'result_link_mismatch'
        row.update(reason=reason, deadline=deadline, job=job)
        by_id[str(row['request_id'])] = row
        if reason != 'eligible':
            holds.add(row['content_sha256'])
    for j in jobs:
        if j['id'] in removed:
            continue
        row = by_id.get(j['ref'] or j['failure_copy'])
        if j['busy']:
            reason = 'processing'
        elif j['status'] == 'FAILED' and (j['attempts'] < 5 or j['next_retry_at']):
            reason = 'retry'
        elif not row or row['job'] is not j:
            reason = 'missing_verified_copy'
        elif len(paths[j['source_id'], j['filename']]) != 1:
            reason = 'shared_path'
        elif Path(j['filename']).suffix.lower() not in ('.png','.jpg','.jpeg'):
            reason = 'invalid_path'
        else:
            reason = row['reason']
        if reason != 'eligible':
            holds.add(j['content_sha256'])
        j.update(reason=reason, image=row)
    for row in images:
        if row['job'] and row['job']['id'] not in removed and row['reason'] == 'eligible':
            # The input must be checked against a live, verified copy first.
            row['reason'] = 'input_first'
    for j in jobs:
        if j['id'] not in removed and j['reason'] == 'eligible' and j['content_sha256'] in holds:
            j['reason'] = 'shared_hold'
    return now, images, [j for j in jobs if j['id'] not in removed]


def target(kind, item):
    copies, source = roots()
    if kind == 'input':
        if not source:
            raise ValueError('missing input root')
        return source / str(UUID(str(item['source_id']))), item['filename']
    path = copies / image_relative_path(item['request_id'], item['content_sha256'])
    return path.parent, path.name


def checked(kind, item):
    if kind == 'input':
        checked('copy', item['image'])
    path, name = target(kind, item)
    with directory(path) as parent:
        return verify(parent, name, item['content_sha256'])


def report(conn):
    now, copies, inputs = classify(conn)
    result = {'observed_at': now, 'mode': 'dry-run'}
    for kind, items in [('input', inputs), ('copy', copies)]:
        candidates, reasons = [], Counter()
        for item in items:
            reason = item['reason']
            if reason == 'eligible':
                try:
                    size = checked(kind, item)[2]
                except (OSError, ImageIntegrityError, ValueError, KeyError):
                    reason = 'unsafe_missing_or_mismatched'
                else:
                    candidates.append({'id': item['id' if kind == 'input' else 'request_id'],
                                       'bytes': size,
                                       'expired_at': (item['image'] if kind=='input' else item)['deadline']})
            if reason != 'eligible':
                reasons[reason] += 1
        result[kind] = {'candidates': candidates, 'count': len(candidates),
                        'bytes': sum(c['bytes'] for c in candidates), 'held': dict(reasons)}
    return result


def apply_one(conn, kind, identity):
    if conn.autocommit:
        raise ValueError('explicit transaction required')
    if kind not in ('copy', 'input'):
        raise ValueError('unknown kind')
    # Explicit one-item operations only. Never wait behind running inspections.
    conn.execute("""LOCK TABLE inspection_images, inference_requests, inference_review_queue,
                  folder_jobs, folder_sources, image_retention_events IN SHARE ROW EXCLUSIVE MODE NOWAIT""")
    _, copies, inputs = classify(conn)
    item = next((r for r in (copies if kind == 'copy' else inputs)
                 if r['request_id' if kind == 'copy' else 'id'] == identity), None)
    if not item or item['reason'] != 'eligible':
        return False
    job = item if kind == 'input' else item['job']
    if job:
        key = f"{job['source_id']}:{job['filename']}:{job['content_sha256']}"
        if not conn.execute('SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0))', (key,)).fetchone()[0]:
            return False
    sig = checked(kind, item)
    image = item if kind == 'copy' else item['image']
    path, name = target(kind, item)
    with directory(path) as parent:
        # Pin the exact directory entry under a unique, non-ingestible name.
        if signature(os.stat(name, dir_fd=parent, follow_symlinks=False)) != sig:
            return False
        scratch = '.retention-' + uuid4().hex
        os.rename(name, scratch, src_dir_fd=parent, dst_dir_fd=parent)
        try:
            after = verify(parent, scratch, item['content_sha256'])
            if after[:3] != sig[:3]:
                raise ImageIntegrityError('identity changed')
            if kind == 'copy':
                if conn.execute("""UPDATE inspection_images SET deleted_at=clock_timestamp()
                                WHERE request_id=%s AND NOT retraining_target AND deleted_at IS NULL""",
                                (identity,)).rowcount != 1:
                    raise ValueError('copy protection changed')
            conn.execute("""INSERT INTO image_retention_events
                          (kind,identity,request_id,content_sha256,bytes,expired_at)
                          VALUES(%s,%s,%s,%s,%s,%s)""",
                         (kind,identity,image['request_id'],item['content_sha256'],sig[2],image['deadline']))
            if signature(os.stat(scratch, dir_fd=parent, follow_symlinks=False)) != after:
                raise ImageIntegrityError('file changed')
            os.unlink(scratch, dir_fd=parent)
        except BaseException:
            # Never overwrite a replacement that arrived during the operation.
            try:
                os.stat(name, dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError:
                os.rename(scratch, name, src_dir_fd=parent, dst_dir_fd=parent)
            raise
    return True


def main():
    import db
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--apply-copy', type=UUID)
    group.add_argument('--apply-input', type=UUID)
    args = parser.parse_args()
    with db.connect_db() as conn:
        if args.apply_copy or args.apply_input:
            result = {'removed': apply_one(conn, 'input' if args.apply_input else 'copy',
                                           args.apply_input or args.apply_copy)}
        else:
            conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            result = report(conn)
    print(json.dumps(result, default=str))


if __name__ == '__main__':
    main()
