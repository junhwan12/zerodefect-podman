"""Inspection history and worker filtering."""

import math
import os
from datetime import date, datetime, time as midnight, timedelta
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from pydantic import BaseModel, StrictBool

from api_config import MAX_FILE_SIZE
from image_retention import copy_root
from image_storage import ImageIntegrityError, read_image
import db
from deps import get_current_user
from lot_management import require_lot

router = APIRouter()


@router.get("/inference/history/workers")
def read_history_workers(
    response: Response,
    user: tuple[int, str] = Depends(get_current_user),
):
    _, role = user
    if role != "admin":
        raise HTTPException(status_code=403, detail="관리자 권한이 필요합니다.")

    with db.connect_db() as conn:
        workers = db.list_history_workers(conn)

    response.headers["Cache-Control"] = "no-store"
    return {"workers": workers}

@router.get("/inference/history")
def read_inference_history(
    response: Response,
    user: tuple[int, str] = Depends(get_current_user),
    filename: str | None = Query(default=None, max_length=255),
    prediction: Literal["normal", "defect"] | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    page: int = Query(default=1, ge=1, le=1_000_000),
    worker_id: int | None = Query(default=None, ge=1, le=2**63 - 1),
    reviewed: Literal["normal", "defect", "unreviewed"] | None = None,
    anomaly_min: float | None = None,
    anomaly_max: float | None = None,
    lot_id: UUID | None = None,
    request_id: UUID | None = None,
    confidence_min: float | None = Query(default=None, ge=0, le=1),
    confidence_max: float | None = Query(default=None, ge=0, le=1),
):
    if date_from and date_to and date_from > date_to:
        raise HTTPException(422, "시작일은 종료일보다 늦을 수 없습니다.")
    if date_to == date.max:
        raise HTTPException(422, "종료일 범위를 확인해 주세요.")
    for lower, upper in ((anomaly_min, anomaly_max), (confidence_min, confidence_max)):
        if any(value is not None and not math.isfinite(value) for value in (lower, upper)):
            raise HTTPException(422, "점수 범위에는 유한한 숫자를 입력해 주세요.")
        if lower is not None and upper is not None and lower > upper:
            raise HTTPException(422, "최솟값은 최댓값보다 클 수 없습니다.")

    timezone = ZoneInfo("Asia/Seoul")
    start = datetime.combine(date_from, midnight.min, timezone) if date_from else None
    end = datetime.combine(date_to + timedelta(days=1), midnight.min, timezone) if date_to else None
    user_id, role = user
    if worker_id is not None and role != "admin":
        raise HTTPException(
            status_code=403,
            detail="관리자만 작업자를 지정할 수 있습니다.",
        )
    page_size = 50
    with db.connect_db() as conn:
        if lot_id is not None:
            require_lot(conn, lot_id, user_id)
        records, total = db.list_inference_requests(
            conn, user_id, role, filename=filename, prediction=prediction,
            start=start, end=end, offset=(page - 1) * page_size, limit=page_size,
            worker_id=worker_id,
            lot_id=lot_id, request_id=request_id, reviewed=reviewed, anomaly_min=anomaly_min, anomaly_max=anomaly_max,
            confidence_min=confidence_min, confidence_max=confidence_max,
        )

    response.headers["Cache-Control"] = "no-store"
    total_pages = (total + page_size - 1) // page_size
    return {"records": records, "page": page, "has_next": page < total_pages,
            "total": total, "total_pages": total_pages}


def _image_access(conn, request_id, user, *, manage=False):
    user_id, role = user
    if manage and role != "admin":
        raise HTTPException(403, "관리자 권한이 필요합니다.")
    row = conn.execute("""
        SELECT user_id,lot_id FROM inference_requests
         WHERE id=%s AND review_status <> 'cancelled'
        UNION ALL
        SELECT user_id,lot_id FROM inference_review_queue
         WHERE request_id=%s AND cancelled_at IS NULL
    """, (request_id, request_id)).fetchone()
    if not row or (role != "admin" and row[0] != user_id):
        raise HTTPException(404, "검사 이미지를 찾을 수 없습니다.")
    if row[1] is not None:
        require_lot(conn, row[1], user_id, manage=manage)


@router.get("/inference/{request_id}/image", response_class=Response)
def inspection_image(request_id: UUID, user=Depends(get_current_user)):
    if not os.getenv("INSPECTION_IMAGE_ROOT"):
        raise HTTPException(503, "이미지 보관 경로가 설정되지 않았습니다.")
    with db.connect_db() as conn:
        _image_access(conn, request_id, user)
        row = conn.execute("""
            SELECT content_sha256,retraining_target FROM inspection_images
            WHERE request_id=%s AND deleted_at IS NULL FOR SHARE
        """, (request_id,)).fetchone()
        if not row:
            raise HTTPException(404, "보관된 이미지가 없습니다.")
        try:
            data = read_image(copy_root(), request_id, row[0], MAX_FILE_SIZE)
        except (ImageIntegrityError, OSError, ValueError):
            raise HTTPException(503, "이미지 무결성 또는 저장소를 확인하세요.") from None
    mime = "image/png" if data.startswith(b"\x89PNG\r\n\x1a\n") else "image/jpeg"
    return Response(data, media_type=mime, headers={
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
        "X-Retraining-Target": str(row[1]).lower(),
    })


class RetrainingTarget(BaseModel):
    enabled: StrictBool


@router.put("/inference/{request_id}/retraining-target")
def select_retraining_target(request_id: UUID, payload: RetrainingTarget,
                             user=Depends(get_current_user)):
    if not os.getenv("INSPECTION_IMAGE_ROOT"):
        raise HTTPException(503, "이미지 보관 경로가 설정되지 않았습니다.")
    with db.connect_db() as conn:
        _image_access(conn, request_id, user, manage=True)
        row = conn.execute("""
            UPDATE inspection_images SET retraining_target=%s
            WHERE request_id=%s AND deleted_at IS NULL RETURNING retraining_target
        """, (payload.enabled, request_id)).fetchone()
        if not row:
            raise HTTPException(404, "보관된 이미지가 없습니다.")
        return {"request_id": request_id, "retraining_target": row[0]}
