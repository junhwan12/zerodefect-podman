"""Shared inference logic for API and consumers."""

from io import BytesIO

from PIL import Image, UnidentifiedImageError


class ImageInputError(Exception):
    def __init__(self, status_code, detail):
        super().__init__(detail)
        self.status_code = status_code


def validate_content_type(content_type):
    if content_type not in ("image/jpeg", "image/png"):
        raise ImageInputError(415, "JPEG 또는 PNG만 지원합니다.")


def validate_image(data, max_file_size):
    if not data:
        raise ImageInputError(400, "빈 파일입니다.")

    if len(data) > max_file_size:
        raise ImageInputError(413, "파일 크기 초과")

    try:
        with Image.open(BytesIO(data)) as image:
            if image.format not in ("JPEG", "PNG"):
                raise ValueError("지원하지 않는 이미지 형식")

            image.verify()
            width, height = image.size

            if image.size != (184, 597):
                raise ImageInputError(
                    422,
                    "이미지 크기가 맞지 않습니다. "
                    "필요 크기: 가로 184px × 세로 597px, "
                    f"입력 크기: 가로 {width}px × 세로 {height}px",
                )

    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        Image.DecompressionBombError,
    ):
        raise ImageInputError(400, "올바른 이미지가 아닙니다.")

    return width, height


import logging
import time
import uuid

logger = logging.getLogger(__name__)

DETECTOR_CONTRACT = "tensor_v1"
CLASSIFIER_CONTRACT = "classifier_v1"
DEFECT_TYPES = {"brown", "black", "blue", "surface"}


class PredictionError(Exception):
    pass


def run_inference(
    *,
    data,
    width,
    height,
    selected_model,
    classifier,
    selected_model_name,
    classifier_name,
    model_choice,
    user_id,
    filename,
    started_at,
    automation_job_id=None,
):
    from model_service import build_boxes, run_model

    detector_started = time.perf_counter()

    try:
        result = run_model(
            selected_model,
            DETECTOR_CONTRACT,
            data,
        )
    except Exception:
        logger.exception("Prediction failed")

        raise PredictionError("모델 추론 실패")

    detector_ms = round((time.perf_counter() - detector_started) * 1000)

    prediction = (
        "defect"
        if result["is_anomaly"]
        else "normal"
    )

    # 분류가 실패해도 판정 결과는 그대로 반환한다.
    defect = {
        "defect_type": None,
        "defect_subtype": None,
        "confidence": None,
        "regions": [],
    }
    classified = False
    classifier_ms = None

    if result["is_anomaly"] and classifier is not None:
        classifier_started = time.perf_counter()

        try:
            defect = run_model(
                classifier,
                CLASSIFIER_CONTRACT,
                data,
            )
            classified = True
            classifier_ms = round(
                (time.perf_counter() - classifier_started) * 1000
            )
        except Exception:
            logger.exception("Defect classification failed")

    request_id = str(automation_job_id or uuid.uuid4())

    boxes = build_boxes(defect["regions"], width, height)
    review_required = prediction == "defect" and (
        not boxes or defect["defect_type"] not in DEFECT_TYPES
    )
    record = {
        "id": request_id,
        "user_id": user_id,
        "filename": filename or "",
        "model_choice": model_choice,
        "prediction": prediction,
        "total_latency_ms": round((time.perf_counter() - started_at) * 1000),
        "detector": {
            "model_name": selected_model_name,
            "anomaly_score": result["anomaly_score"],
            "threshold": result["threshold"],
            "is_defect": result["is_anomaly"],
            "latency_ms": detector_ms,
        },
        "classifier": {
            "model_name": classifier_name,
            "defect_type": defect["defect_type"],
            "confidence": defect["confidence"],
            "regions": defect["regions"],
            "latency_ms": classifier_ms,
        } if classified else None,
    }
    response = {
        "id": request_id,
        "filename": filename,
        "model_name": selected_model_name,
        "prediction": prediction,
        "anomaly_score": result["anomaly_score"],
        "threshold": result["threshold"],
        "is_anomaly": result["is_anomaly"],
        "defect_type": defect["defect_type"],
        "defect_subtype": defect["defect_subtype"],
        "classifier_name": classifier_name if classified else None,
        "confidence": defect["confidence"],
        "boxes": boxes,
        "review_required": review_required,
    }

    return record, response
