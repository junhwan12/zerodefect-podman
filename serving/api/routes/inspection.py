"""Interactive prediction and final review endpoints."""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field, StrictInt

import db
from deps import get_current_user
from prediction_service import perform_prediction

router = APIRouter()


DefectType = Literal["brown", "black", "blue", "surface"]
REVIEW_IMAGE_WIDTH = 184
REVIEW_IMAGE_HEIGHT = 597


class ReviewBox(BaseModel):
    x: StrictInt = Field(ge=0)
    y: StrictInt = Field(ge=0)
    w: StrictInt = Field(gt=0)
    h: StrictInt = Field(gt=0)


class FinalReview(BaseModel):
    label: Literal["normal", "defect", "cancelled"]
    defect_type: DefectType | None = None
    boxes: list[ReviewBox] = Field(default_factory=list)


@router.put("/inference/{request_id}/review")
def save_final_review(
    request_id: UUID,
    review: FinalReview,
    user: tuple[int, str] = Depends(get_current_user),
):
    if review.label == "defect":
        if not review.defect_type:
            raise HTTPException(422, "최종 불량에는 결함 유형이 필요합니다.")
        if any(box.x + box.w > REVIEW_IMAGE_WIDTH or box.y + box.h > REVIEW_IMAGE_HEIGHT
               for box in review.boxes):
            raise HTTPException(422, "박스는 184×597 이미지 범위 안에 있어야 합니다.")
    elif review.defect_type or review.boxes:
        raise HTTPException(422, "결함 유형과 박스는 최종 불량에만 입력할 수 있습니다.")

    user_id, _ = user
    boxes = [box.model_dump() for box in review.boxes]
    record = db.finalize_inference_review(request_id, user_id, review.label, review.defect_type, boxes)
    if record is None:
        raise HTTPException(404, "검사 기록을 찾을 수 없습니다.")
    cancelled = review.label == "cancelled" and record["review_status"] == "cancelled"
    finalized = record["review_status"] == "finalized" and (
        record["reviewed_label"], record["reviewed_defect_type"], record["reviewed_boxes"]
    ) == (review.label, review.defect_type, boxes)
    if not (cancelled or finalized):
        raise HTTPException(409, "이미 처리된 판정이거나 재검토 대상이 아닙니다.")
    return {"id": request_id, **record}


@router.post("/predict")
async def predict(
    background_tasks: BackgroundTasks,
    request: Request,
    file: UploadFile = File(...),
    model_choice: str = Form("champion"),
    user: tuple[int, str] = Depends(get_current_user),
    lot_id: UUID | None = Form(default=None),
):
    return await perform_prediction(request.app, background_tasks, file, model_choice, user, lot_id=lot_id)
