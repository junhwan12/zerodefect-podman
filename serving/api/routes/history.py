"""Inspection history and worker filtering."""

import math
from datetime import date, datetime, time as midnight, timedelta
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Response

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
            lot_id=lot_id, reviewed=reviewed, anomaly_min=anomaly_min, anomaly_max=anomaly_max,
            confidence_min=confidence_min, confidence_max=confidence_max,
        )

    response.headers["Cache-Control"] = "no-store"
    total_pages = (total + page_size - 1) // page_size
    return {"records": records, "page": page, "has_next": page < total_pages,
            "total": total, "total_pages": total_pages}
