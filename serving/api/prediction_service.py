"""Shared prediction and persistence for HTTP and folder workers."""

import os
import time

from fastapi import BackgroundTasks, FastAPI, Depends, File, Form, HTTPException, UploadFile
from starlette.concurrency import run_in_threadpool

import db
from api_config import MAX_FILE_SIZE, MODEL_SETS
from deps import get_current_user
from inference_service import ImageInputError, PredictionError, validate_content_type, validate_image, run_inference
from lot_management import require_lot, persist_lot_prediction
from model_state import set_status


async def perform_prediction(
    app: FastAPI,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    model_choice: str = Form("champion"),
    user: tuple[int, str] = Depends(get_current_user),
    *,
    automation_conn=None,
    lot_id=None,
):
    user_id, _ = user
    started_at = time.perf_counter()
    if lot_id is not None:
        if not db.ENABLED:
            raise HTTPException(503, "Lot 검사는 DB 연결이 필요합니다.")
        def check_lot():
            if automation_conn is not None:
                require_lot(automation_conn, lot_id, user_id, writable=True)
            else:
                with db.connect_db() as conn:
                    require_lot(conn, lot_id, user_id, writable=True)
        await run_in_threadpool(check_lot)

    registry_pair = app.state.registry_models.get(model_choice)

    if model_choice not in MODEL_SETS and registry_pair is None:
        if model_choice.startswith("registry-"):
            raise HTTPException(409, "선택한 모델을 먼저 준비해 주세요.")
        raise HTTPException(422, "지원하지 않는 모델 선택값입니다.")

    try:
        validate_content_type(file.content_type)
        data = await file.read(MAX_FILE_SIZE + 1)
        width, height = validate_image(data, MAX_FILE_SIZE)
    except ImageInputError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=str(exc),
        ) from exc

    status = (
        registry_pair["status"]
        if registry_pair is not None
        else set_status(app, model_choice)
    )

    if status == "loading":
        raise HTTPException(
            status_code=503,
            detail="모델을 불러오는 중입니다. 잠시 후 다시 시도해 주세요.",
            headers={"Retry-After": "30"},
        )

    if status != "ready":
        raise HTTPException(
            status_code=503,
            detail="선택한 모델을 불러오지 못했습니다."
        )

    if registry_pair is not None:
        state = registry_pair
        selected_model_name = registry_pair["model_name"]
        classifier_name = registry_pair["classifier_name"]
    else:
        spec = MODEL_SETS[model_choice]
        state = app.state.sets[model_choice]
        selected_model_name = spec["detector_uri"]
        classifier_name = spec["classifier_uri"]

    selected_model = state["detector"]
    classifier = state["classifier"]

    try:
        record, response = await run_in_threadpool(
            run_inference,
            data=data,
            width=width,
            height=height,
            selected_model=selected_model,
            classifier=classifier,
            selected_model_name=selected_model_name,
            classifier_name=classifier_name,
            model_choice="challenger" if registry_pair is not None else model_choice,
            user_id=user_id,
            filename=file.filename,
            started_at=started_at,
        )
    except PredictionError as exc:
        raise HTTPException(500, str(exc)) from exc

    review_required = response["review_required"]
    if os.getenv("INSPECTION_IMAGE_ROOT"):
        if not db.ENABLED:
            raise HTTPException(503, "이미지 저장에는 DB 연결이 필요합니다.")
        from image_retention import store_copy
        await run_in_threadpool(store_copy, db, automation_conn, record["id"], data)

    if lot_id is not None:
        record["lot_id"] = str(lot_id)
        if automation_conn is not None:
            def persist_folder_result():
                require_lot(automation_conn, lot_id, user_id, writable=True)
                if review_required:
                    from psycopg.types.json import Jsonb
                    automation_conn.execute(
                        "INSERT INTO inference_review_queue(request_id,user_id,payload,lot_id) VALUES(%s,%s,%s,%s)",
                        (record["id"], user_id, Jsonb(record), lot_id))
                else:
                    db.insert_inference(automation_conn, record)
            await run_in_threadpool(persist_folder_result)
        else:
            await run_in_threadpool(persist_lot_prediction, db, record, review_required)
        response["lot_id"] = str(lot_id)
    elif review_required:
        # The browser can finalize or cancel as soon as it receives the request ID.
        if not db.ENABLED or not await run_in_threadpool(db.stage_inference_review, record):
            raise HTTPException(503, "재검토 대기 기록을 저장할 수 없습니다.")
    elif db.ENABLED:
        background_tasks.add_task(db.save_inference, record)

    return response
