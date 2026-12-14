"""Authenticated, idempotent prediction endpoint for a single inspection source.

PostgreSQL transaction/advisory lock covers prediction persistence and response
storage. A failed request can recompute inference, but cannot commit two results
for one job ID. Async registration shares the advisory lock namespace.
"""
import hashlib
import hmac
import os
from uuid import UUID

from fastapi import Depends, File, Form, Header, HTTPException, UploadFile
from starlette.concurrency import run_in_threadpool


def check_token(authorization, expected_hash):
    if not expected_hash or len(expected_hash) != 64:
        raise HTTPException(503, "자동 검사 인증이 설정되지 않았습니다.")
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "자동 검사 인증이 필요합니다.")
    supplied = hashlib.sha256(authorization[7:].encode()).hexdigest()
    if not hmac.compare_digest(supplied, expected_hash.lower()):
        raise HTTPException(401, "자동 검사 인증이 올바르지 않습니다.")


def lock_job(conn, job_id):
    # try-lock avoids tying up API workers while another request runs inference.
    locked = conn.execute(
        "SELECT pg_try_advisory_xact_lock(hashtextextended(%s, 0))",
        ("zerodefect-automation:" + str(job_id),),
    ).fetchone()[0]
    if not locked:
        raise HTTPException(409, "동일 작업이 처리 중입니다.", headers={"Retry-After": "2"})


def reserve_job(conn, job_id, user_id, filename, content_hash, model_choice):
    lock_job(conn, job_id)
    row = conn.execute(
        "SELECT user_id, filename, content_sha256, model_choice, response, execution_mode "
        "FROM inspection_jobs WHERE job_id = %s", (job_id,),
    ).fetchone()
    if row is not None:
        if tuple(row[:4]) != (user_id, filename, content_hash, model_choice):
            raise HTTPException(409, "작업 ID가 다른 입력에 이미 사용됐습니다.")
        if row[5] != "sync":
            raise HTTPException(409, "비동기 검사에 등록된 작업 ID입니다.")
        return row[4]
    conn.execute(
        "INSERT INTO inspection_jobs "
        "(job_id, user_id, filename, content_sha256, model_choice) VALUES (%s,%s,%s,%s,%s)",
        (job_id, user_id, filename, content_hash, model_choice),
    )
    return None


def install_automation_routes(app, db, predictor, max_file_size):
    def automation_user(authorization: str | None = Header(default=None)):
        check_token(authorization, os.getenv("AUTOMATION_TOKEN_SHA256", "").strip())
        try:
            user_id = int(os.getenv("AUTOMATION_USER_ID", ""))
            if user_id <= 0:
                raise ValueError
        except ValueError:
            raise HTTPException(503, "자동 검사 계정이 설정되지 않았습니다.")
        with db.connect_db() as conn:
            row = conn.execute("SELECT id, role FROM users WHERE id = %s", (user_id,)).fetchone()
        # Use an ordinary worker account; the machine token grants prediction only.
        if row is None or row[1] != "worker":
            raise HTTPException(503, "자동 검사 전용 worker 계정이 필요합니다.")
        return row

    from async_jobs import install_async_routes

    install_async_routes(app, db, automation_user, lock_job, max_file_size)

    @app.post("/automation/jobs/{job_id}/predict")
    async def automatic_predict(
        job_id: UUID,
        file: UploadFile = File(...),
        model_choice: str = Form("champion"),
        user: tuple[int, str] = Depends(automation_user),
    ):
        # Restrict first rollout to a model loaded automatically on API startup.
        if model_choice != "champion":
            raise HTTPException(422, "자동 검사는 champion 모델만 지원합니다.")
        data = await file.read(max_file_size + 1)
        if not data:
            raise HTTPException(400, "빈 파일입니다.")
        if len(data) > max_file_size:
            raise HTTPException(413, "파일 크기 초과")
        content_hash = hashlib.sha256(data).hexdigest()
        await file.seek(0)
        conn = await run_in_threadpool(db.connect_db)
        try:
            cached = await run_in_threadpool(
                reserve_job, conn, job_id, user[0], file.filename or "", content_hash, model_choice,
            )
            if cached is not None:
                # End the read transaction and release the advisory lock.
                await run_in_threadpool(conn.commit)
                return cached
            response = await predictor(
                None, file, model_choice, user,
                automation_conn=conn, automation_job_id=job_id,
            )
            from psycopg.types.json import Jsonb
            await run_in_threadpool(
                conn.execute,
                "UPDATE inspection_jobs SET response = %s, completed_at = now() WHERE job_id = %s",
                (Jsonb(response), job_id),
            )
            await run_in_threadpool(conn.commit)
            return response
        except BaseException:
            await run_in_threadpool(conn.rollback)
            raise
        finally:
            await run_in_threadpool(conn.close)
