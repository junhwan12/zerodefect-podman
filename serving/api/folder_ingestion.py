"""NFS/로컬 폴더 폴링. 입력을 삭제하지 않으며 DB에서 재시작·다중 API 중복을 방지한다."""
import asyncio
from datetime import datetime, timezone
import hashlib
import io
import logging
import os
import stat
import time
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import BackgroundTasks, Depends, HTTPException, UploadFile
from pydantic import BaseModel
from psycopg.types.json import Jsonb
from starlette.datastructures import Headers
from lot_management import one, many, require_lot

log = logging.getLogger(__name__)
log.setLevel(logging.INFO)
MAX_BYTES = 5 * 1024 * 1024


def root_path():
    value = os.getenv('FOLDER_INPUT_ROOT', '').strip()
    if not value:
        raise HTTPException(503, '서버 입력 폴더가 설정되지 않았습니다.')
    root = Path(value)
    if not root.is_absolute() or not root.is_dir():
        raise HTTPException(503, '서버 입력 폴더 마운트를 확인하세요.')
    return root.resolve()


def sources(db):
    with db.connect_db() as conn:
        return many(conn, 'SELECT s.*,u.role FROM folder_sources s JOIN users u ON u.id=s.user_id '
                    "JOIN production_lots l ON l.id=s.lot_id WHERE s.enabled AND l.state='OPEN' "
                    "AND l.shipment<>'RELEASED' AND l.line_id=s.line_id")


def candidates(root, rows, seen, now, settle=5):
    result=[];current=set()
    for source in rows:
        folder=root/str(source['id'])
        if folder.is_symlink() or not folder.is_dir():continue
        # flat source folder: no recursive walk into user-controlled subdirectories
        with os.scandir(folder) as entries:
            for entry in entries:
                if not entry.is_file(follow_symlinks=False) or Path(entry.name).suffix.lower() not in ('.png','.jpg','.jpeg'):continue
                info=entry.stat(follow_symlinks=False)
                if info.st_size > MAX_BYTES or info.st_size == 0:continue
                key=(str(source['id']),entry.name);current.add(key)
                signature=(info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)
                previous=seen.get(key)
                if previous is None or previous[0]!=signature:
                    seen[key]=(signature,now);continue
                if now-previous[1] >= settle:
                    result.append((source,entry.name,signature))
    for key in list(seen):
        if key not in current:del seen[key]
    return result


def read_stable(root, source_id, filename, expected):
    # Open directories and file relative to descriptors so symlinks cannot escape root.
    root_fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY)
    try:
        folder_fd=os.open(str(source_id),os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=root_fd)
        try:
            fd=os.open(filename,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=folder_fd)
            try:
                first=os.fstat(fd)
                signature=lambda s:(s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)
                if not stat.S_ISREG(first.st_mode) or signature(first)!=expected:raise ValueError('파일이 변경되었습니다.')
                with os.fdopen(fd,'rb',closefd=False) as stream:data=stream.read(MAX_BYTES+1)
                if len(data)>MAX_BYTES or signature(os.fstat(fd))!=expected:raise ValueError('저장 중인 파일입니다.')
                return data
            finally:os.close(fd)
        finally:os.close(folder_fd)
    finally:os.close(root_fd)


async def process_file(db, predict, root, source, filename, signature):
    data=await asyncio.to_thread(read_stable,root,source['id'],filename,signature)
    digest=hashlib.sha256(data).hexdigest()
    key=f"{source['id']}:{filename}:{digest}"
    with db.connect_db() as conn:
        # Session advisory lock spans inference and commit; a crash releases it.
        if not conn.execute('SELECT pg_try_advisory_lock(hashtextextended(%s,0))',(key,)).fetchone()[0]:return
        conn.commit()
        try:
            row=one(conn,'SELECT * FROM folder_jobs WHERE source_id=%s AND filename=%s AND content_sha256=%s',
                    (source['id'],filename,digest))
            if row and (row['status']!='FAILED' or row['attempts']>=5 or
                        (row['next_retry_at'] and row['next_retry_at'].timestamp()>time.time())):
                conn.rollback()
                if row['status'] != 'FAILED':
                    log.info('폴더 검사 중복 제외: source=%s job=%s state=%s',
                             source['id'], row['id'], row['status'])
                    return True
                return False
            job_id=row['id'] if row else uuid4()
            attempts=(row['attempts'] if row else 0)+1
            conn.rollback()
            try:
                # Do not lock source before Lot: management routes use Lot -> source order.
                check=one(conn,'SELECT s.*,u.role FROM folder_sources s JOIN users u ON u.id=s.user_id WHERE s.id=%s', (source['id'],))
                if not check or not check['enabled']:return
                lot=require_lot(conn,check['lot_id'],check['user_id'],writable=True)
                if lot['line_id'] != check['line_id']:
                    raise HTTPException(409,'Lot 생산 라인이 변경되었습니다. 현재 라인에 입력 폴더를 다시 등록하세요.')
                check=one(conn,'SELECT * FROM folder_sources WHERE id=%s FOR UPDATE',(source['id'],))
                if not check['enabled']:return
                upload=UploadFile(file=io.BytesIO(data),filename=filename,
                    headers=Headers({'content-type':'image/png' if filename.lower().endswith('.png') else 'image/jpeg'}))
                result=await predict(BackgroundTasks(),upload,'champion',(source['user_id'],source['role']),
                    automation_conn=conn,lot_id=source['lot_id'])
                state='REVIEW' if result.get('review_required') else 'COMPLETED'
                conn.execute('INSERT INTO folder_jobs(id,source_id,filename,content_sha256,status,attempts,response) '
                    'VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(source_id,filename,content_sha256) DO UPDATE '
                    'SET status=excluded.status,attempts=excluded.attempts,response=excluded.response,error=NULL,next_retry_at=NULL,updated_at=clock_timestamp()',
                    (job_id,source['id'],filename,digest,state,attempts,Jsonb(result)))
                conn.commit()
                log.info('폴더 검사 저장: source=%s job=%s state=%s inspection=%s',source['id'],job_id,state,result.get('id'))
                return True
            except Exception as exc:
                conn.rollback()
                message=str(exc.detail) if isinstance(exc,HTTPException) else '검사 처리 실패. API 로그를 확인하세요.'
                log.exception('폴더 검사 실패: source=%s job=%s',source['id'],job_id)
                # A terminal failure has no inference request. Use the job UUID
                # for its own independently verifiable failure copy.
                failure_copy = None
                conn.execute('SELECT 1')  # outer transaction, inner savepoint for copy errors
                if attempts >= 5 and os.getenv('INSPECTION_IMAGE_ROOT'):
                    try:
                        from retention_policy import store_copy
                        with conn.transaction():
                            prior = one(conn, 'SELECT content_sha256, deleted_at FROM inspection_images '
                                        'WHERE request_id=%s FOR UPDATE', (job_id,))
                            if prior is None:
                                store_copy(db, conn, job_id, data)
                            elif prior['content_sha256'] != digest or prior['deleted_at']:
                                raise ValueError('failure copy mismatch')
                            failure_copy = Jsonb({'failure_copy_id': str(job_id)})
                    except Exception:
                        log.exception('최종 실패 사본 저장 불가 · 원본 보호 job=%s', job_id)
                conn.execute('INSERT INTO folder_jobs(id,source_id,filename,content_sha256,status,attempts,error,next_retry_at,response) '
                    "VALUES(%s,%s,%s,%s,'FAILED',%s,%s,CASE WHEN %s < 5 THEN clock_timestamp()+interval '30 seconds' END,%s) "
                    'ON CONFLICT(source_id,filename,content_sha256) DO UPDATE SET attempts=excluded.attempts,error=excluded.error,'
                    'next_retry_at=excluded.next_retry_at,response=excluded.response,updated_at=clock_timestamp()',
                    (job_id,source['id'],filename,digest,attempts,message[:400],attempts,failure_copy))
                conn.commit()
        finally:
            conn.rollback()
            conn.execute('SELECT pg_advisory_unlock(hashtextextended(%s,0))',(key,))
            conn.commit()


async def run_folder_worker(app,db,predict):
    if os.getenv('FOLDER_WATCH_ENABLED','').lower()!='true':return
    seen={}
    while True:
        try:
            if app.state.sets['champion']['detector'] is not None:
                root=root_path()
                rows=await asyncio.to_thread(sources,db)
                batch=await asyncio.to_thread(candidates,root,rows,seen,time.monotonic())
                app.state.folder_scan_at = datetime.now(timezone.utc)
                app.state.folder_scan_error = None
                for source,name,signature in batch:
                    try:
                        completed=await process_file(db,predict,root,source,name,signature)
                        if completed:seen[(str(source['id']),name)]=(signature,float('inf'))
                    except asyncio.CancelledError:raise
                    except (OSError,ValueError):
                        log.warning('입력 파일이 변경되었거나 접근할 수 없음: source=%s',source['id'])
        except asyncio.CancelledError:raise
        except Exception:
            app.state.folder_scan_error = '자동 검사 오류 · 입력 마운트와 DB 및 API 로그를 확인하세요.'
            log.exception('폴더 검사 워커: 설정·DB·마운트 확인 필요')
        await asyncio.sleep(2)


class Switch(BaseModel):
    enabled: bool


def install_folder_routes(app,db,get_current_user):
    def describe(row):
        return {**row,'input_directory':str(root_path()/str(row['id']))}

    @app.get('/lots/{lot_id}/folder-sources')
    def list_sources(lot_id:UUID,user=Depends(get_current_user)):
        with db.connect_db() as conn:
            lot=require_lot(conn,lot_id,user[0])
            rows=many(conn,'SELECT * FROM folder_sources WHERE lot_id=%s ORDER BY created_at',(lot_id,)) if lot['can_manage'] else many(conn,'SELECT * FROM folder_sources WHERE lot_id=%s AND user_id=%s AND line_id=%s',(lot_id,user[0],lot['line_id']))
            result=[]
            for row in rows:
                jobs = many(conn, """
                    SELECT id, filename, status, attempts, error, updated_at,
                           response->>'id' AS request_id,
                           count(*) FILTER (WHERE status='COMPLETED') OVER () AS completed,
                           count(*) FILTER (WHERE status='FAILED') OVER () AS failed,
                           count(*) FILTER (WHERE status='REVIEW') OVER () AS review
                    FROM folder_jobs WHERE source_id=%s
                    ORDER BY updated_at DESC, id DESC LIMIT 20
                """, (row['id'],))
                counts = {key: jobs[0][key] if jobs else 0 for key in ('completed','failed','review')}
                for job in jobs:
                    for key in counts:
                        del job[key]
                source = describe(row)
                folder = Path(source['input_directory'])
                result.append({**source, 'jobs': jobs, 'counts': counts,
                               'directory_present': not folder.is_symlink() and folder.is_dir(),
                               'last_processed_at': jobs[0]['updated_at'] if jobs else None})
            return {'worker_enabled': os.getenv('FOLDER_WATCH_ENABLED','').lower() == 'true',
                    'last_scan_at': getattr(app.state, 'folder_scan_at', None),
                    'scan_error': getattr(app.state, 'folder_scan_error', None),
                    'items': result}

    @app.post('/lots/{lot_id}/folder-sources',status_code=201)
    def create_source(lot_id:UUID,user=Depends(get_current_user)):
        root=root_path()
        with db.connect_db() as conn:
            lot=require_lot(conn,lot_id,user[0],manage=True,writable=True)
            if not lot['line_id']:raise HTTPException(409,'먼저 Lot에 생산 라인을 연결하세요.')
            row=one(conn,'SELECT * FROM folder_sources WHERE lot_id=%s AND user_id=%s AND line_id=%s',(lot_id,user[0],lot['line_id']))
            identity=row['id'] if row else uuid4()
            folder=root/str(identity)
            try:
                if folder.is_symlink():raise OSError('symlink')
                folder.mkdir(mode=0o770,exist_ok=True)
            except OSError:raise HTTPException(503,'입력 폴더 생성 권한을 확인하세요.') from None
            if not row:
                row=one(conn,'INSERT INTO folder_sources(id,lot_id,user_id,line_id) VALUES(%s,%s,%s,%s) RETURNING *',(identity,lot_id,user[0],lot['line_id']))
            return describe(row)

    @app.patch('/lots/{lot_id}/folder-sources/{source_id}')
    def change_source(lot_id:UUID,source_id:UUID,payload:Switch,user=Depends(get_current_user)):
        with db.connect_db() as conn:
            require_lot(conn,lot_id,user[0],manage=True,writable=payload.enabled)
            row=one(conn,'UPDATE folder_sources SET enabled=%s WHERE id=%s AND lot_id=%s RETURNING *',(payload.enabled,source_id,lot_id))
            if not row:raise HTTPException(404,'입력 폴더가 없습니다.')
            return describe(row)

    @app.post('/lots/{lot_id}/folder-sources/{source_id}/retry')
    def retry(lot_id:UUID,source_id:UUID,user=Depends(get_current_user)):
        with db.connect_db() as conn:
            require_lot(conn,lot_id,user[0],manage=True,writable=True)
            if not one(conn,'SELECT id FROM folder_sources WHERE id=%s AND lot_id=%s',(source_id,lot_id)):raise HTTPException(404,'입력 폴더가 없습니다.')
            conn.execute("UPDATE folder_jobs SET attempts=0,next_retry_at=now() WHERE source_id=%s AND status='FAILED'",(source_id,))
            return {'ok':True}
