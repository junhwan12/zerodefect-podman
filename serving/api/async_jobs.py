"""Durable async job registration. No inference or broker calls here."""

import hashlib
import logging
import os
from uuid import UUID

from fastapi import Depends, File, Form, HTTPException, Response, UploadFile
from starlette.concurrency import run_in_threadpool

from image_storage import ImageIntegrityError, save_image
from inference_service import ImageInputError, validate_content_type, validate_image

logger = logging.getLogger(__name__)

JOB_COLUMNS = (
    "user_id, filename, content_sha256, model_choice, execution_mode, "
    "status, attempt_count, max_attempts, created_at, updated_at, "
    "completed_at, next_retry_at, response"
)
TERMINAL = {"COMPLETED", "FAILED"}


def job_response(job_id, row):
    return {
        "job_id": str(job_id),
        "status": row[5],
        "attempt_count": row[6],
        "max_attempts": row[7],
        "created_at": row[8],
        "updated_at": row[9],
        "completed_at": row[10],
        "next_retry_at": row[11],
        "result": row[12],
    }


def register_job(db, lock_job, root, job_id, user_id, filename, data, model_choice):
    digest = hashlib.sha256(data).hexdigest()
    with db.connect_db() as conn:
        lock_job(conn, job_id)
        row = conn.execute(
            f"SELECT {JOB_COLUMNS} FROM inspection_jobs WHERE job_id = %s",
            (job_id,),
        ).fetchone()
        if row is not None:
            if tuple(row[:5]) != (user_id, filename, digest, model_choice, "async"):
                raise HTTPException(409, "작업 ID가 다른 입력 또는 검사 방식에 이미 사용됐습니다.")
        else:
            if not root:
                raise HTTPException(503, "검사 이미지 저장소가 설정되지 않았습니다.")
            try:
                image_path, stored_digest = save_image(root, job_id, data)
            except (OSError, ValueError, ImageIntegrityError):
                logger.exception("Inspection image storage failed for job %s", job_id)
                raise HTTPException(503, "검사 이미지 저장 실패") from None
            if stored_digest != digest:
                raise HTTPException(503, "검사 이미지 무결성 확인 실패")
            row = conn.execute(
                "INSERT INTO inspection_jobs "
                "(job_id, user_id, filename, content_sha256, model_choice, "
                "execution_mode, status, image_path) "
                "VALUES (%s,%s,%s,%s,%s,'async','PENDING',%s) "
                f"RETURNING {JOB_COLUMNS}",
                (job_id, user_id, filename, digest, model_choice, image_path),
            ).fetchone()
            conn.execute(
                "INSERT INTO inspection_outbox (job_id, attempt_no) VALUES (%s,1)",
                (job_id,),
            )
        result = job_response(job_id, row)
    # psycopg connection context commits on successful exit, rolls back on
    # exception, and closes. Do not return an acceptance before that exit.
    # Never delete an image on DB failure: commit outcome can be ambiguous.
    return result


def get_job(db, job_id, user_id):
    with db.connect_db() as conn:
        row = conn.execute(
            f"SELECT {JOB_COLUMNS} FROM inspection_jobs "
            "WHERE job_id = %s AND user_id = %s AND execution_mode = 'async'",
            (job_id, user_id),
        ).fetchone()
        if row is None:
            raise HTTPException(404, "검사 작업을 찾을 수 없습니다.")
        return job_response(job_id, row)


def install_async_routes(app, db, automation_user, lock_job, max_file_size):
    @app.post("/automation/jobs/{job_id}/submit", status_code=202)
    async def submit_job(
        job_id: UUID,
        response: Response,
        file: UploadFile = File(...),
        model_choice: str = Form("champion"),
        user: tuple[int, str] = Depends(automation_user),
    ):
        if model_choice != "champion":
            raise HTTPException(422, "자동 검사는 champion 모델만 지원합니다.")
        try:
            validate_content_type(file.content_type)
            data = await file.read(max_file_size + 1)
            await run_in_threadpool(validate_image, data, max_file_size)
        except ImageInputError as exc:
            raise HTTPException(exc.status_code, str(exc)) from None
        result = await run_in_threadpool(
            register_job, db, lock_job, os.getenv("INSPECTION_STORAGE_DIR", "").strip(),
            job_id, user[0], file.filename or "", data, model_choice,
        )
        if result["status"] in TERMINAL:
            response.status_code = 200
        return result

    @app.get("/automation/jobs/{job_id}")
    async def inspection_status(
        job_id: UUID, user: tuple[int, str] = Depends(automation_user),
    ):
        return await run_in_threadpool(get_job, db, job_id, user[0])
