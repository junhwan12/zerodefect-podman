import os
import time
import uuid
import asyncio
import logging
import math
import re
import json
from urllib.error import HTTPError as TrainingHTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request as TrainingRequest, build_opener

from datetime import date, datetime, time as midnight, timedelta
from typing import Literal
from zoneinfo import ZoneInfo
from uuid import UUID
from contextlib import asynccontextmanager


from fastapi import (
    BackgroundTasks,
    FastAPI,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
)
from fastapi.responses import Response

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    Counter,
    Histogram,
    generate_latest,
)

from starlette.concurrency import run_in_threadpool

from mlflow import MlflowClient

import db
from model_service import load_model
from inference_service import (
    ImageInputError, PredictionError, validate_content_type,
    validate_image, run_inference,
)
from fastapi import Cookie, Depends, HTTPException, Response
from pydantic import BaseModel, Field, StrictInt
from auth import (
    authenticate_user,
    create_invitation,
    create_session,
    get_session_user,
    hash_password,
    register_worker,
    revoke_session
)
from psycopg.errors import UniqueViolation

logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

MLFLOW_TRACKING_URI = os.getenv(
    "MLFLOW_TRACKING_URI",
    "http://mlflow:5000"
)

MODEL_URI = os.getenv("MODEL_URI", "").strip()

# 결함 종류 분류 모델은 선택 사항이다. 비어 있거나 로드에 실패하면 종류 없이 동작한다.
CLASSIFIER_MODEL_URI = os.getenv("CLASSIFIER_MODEL_URI", "").strip()

# 신규 모델은 운영 모델과 나란히 올려 두고 고를 수 있게 한다. 비어 있으면 선택지에 나오지 않는다.
CHALLENGER_MODEL_URI = os.getenv("CHALLENGER_MODEL_URI", "").strip()
CHALLENGER_CLASSIFIER_MODEL_URI = os.getenv(
    "CHALLENGER_CLASSIFIER_MODEL_URI",
    ""
).strip()

# 신규 모델은 분류까지 올라와야 선택할 수 있고, 운영 모델은 분류 없이도 동작한다.
MODEL_SETS = {
    "champion": {
        "label": "운영 모델",
        "detector_uri": MODEL_URI,
        "classifier_uri": CLASSIFIER_MODEL_URI,
        "require_classifier": False,
    },
}

if CHALLENGER_MODEL_URI:
    MODEL_SETS["challenger"] = {
        "label": "신규 모델",
        "detector_uri": CHALLENGER_MODEL_URI,
        "classifier_uri": CHALLENGER_CLASSIFIER_MODEL_URI,
        "require_classifier": True,
    }

MAX_FILE_SIZE = 5 * 1024 * 1024



def set_status(app: FastAPI, key: str):
    spec = MODEL_SETS[key]
    state = app.state.sets[key]

    if state["detector"] is not None:
        needs_classifier = spec["require_classifier"] and spec["classifier_uri"]

        if not needs_classifier or state["classifier"] is not None:
            return "ready"

    return "failed" if state["failed"] else "loading"


async def load_part(app: FastAPI, key: str, role: str, uri: str):
    started = time.perf_counter()

    try:
        app.state.sets[key][role] = await run_in_threadpool(
            load_model,
            MLFLOW_TRACKING_URI,
            uri
        )

        logger.info(
            "Model loaded: %s %s %s (%.0fs)",
            key,
            role,
            uri,
            time.perf_counter() - started
        )

    except Exception:
        app.state.sets[key]["failed"] = True
        logger.exception("Model loading failed: %s %s %s", key, role, uri)


# 한 번에 하나씩 올려 다운로드와 메모리 사용이 겹치지 않게 한다.
async def load_in_background(app: FastAPI):
    for key, spec in MODEL_SETS.items():
        for role in ("detector", "classifier"):
            uri = spec[f"{role}_uri"]
            state = app.state.sets[key]

            if uri and state[role] is None and not state["failed"]:
                await load_part(app, key, role, uri)


@asynccontextmanager
async def lifespan(app: FastAPI):

    app.state.sets = {
        key: {"detector": None, "classifier": None, "failed": False}
        for key in MODEL_SETS
    }
    app.state.registry_models = {}
    app.state.registry_load_task = None
    app.state.registry_prepare_lock = asyncio.Lock()

    # API를 먼저 시작하고 탐지·분류 모델은 순서대로 준비한다.
    loading_task = asyncio.create_task(load_in_background(app))

    from folder_ingestion import run_folder_worker
    folder_task = asyncio.create_task(run_folder_worker(app, db, perform_prediction))
    try:
        yield
    finally:
        folder_task.cancel()
        try:
            await folder_task
        except asyncio.CancelledError:
            pass

    loading_task.cancel()
    if app.state.registry_load_task is not None:
        app.state.registry_load_task.cancel()
    app.state.sets = {}


app = FastAPI(
    title="DefectCatch API",
    lifespan=lifespan
)

class LoginRequest(BaseModel):
    email: str
    password: str


@app.post("/auth/login")
def login(payload: LoginRequest, response: Response):
    with db.connect_db() as conn:
        user_id = authenticate_user(conn, payload.email, payload.password)
        if user_id is None:
            raise HTTPException(
                status_code=401,
                detail="이메일 또는 비밀번호가 올바르지 않습니다.",
            )

        session_token = create_session(conn, user_id)

    response.set_cookie(
        key="defectcatch_session",
        value=session_token,
        max_age=8 * 60 * 60,
        httponly=True,
        secure=True,
        samesite="lax",
        path="/",
    )
    return {"ok": True}

def get_current_user(
    defectcatch_session: str | None = Cookie(default=None),
) -> tuple[int, str]:
    if defectcatch_session is None:
        raise HTTPException(status_code=401, detail="로그인이 필요합니다.")

    with db.connect_db() as conn:
        user = get_session_user(conn, defectcatch_session)

    if user is None:
        raise HTTPException(status_code=401, detail="로그인이 필요합니다.")

    return user

from admin_management import install_admin_routes

install_admin_routes(app, db, get_current_user)

from admin_management import require_platform
from workspace_console import install_workspace_routes
install_workspace_routes(app, db, get_current_user, require_platform)

from lot_management import install_lot_routes, require_lot, persist_lot_prediction
install_lot_routes(app, db, get_current_user)

from production_line_console import install_line_routes
install_line_routes(app, db, get_current_user)
from ai_assistant import install_ai_routes
install_ai_routes(app, db, get_current_user, require_platform)


class TrainingJobPayload(BaseModel):
    model: Literal["anomaly", "classifier", "both"]
    fold: Literal[0, 1, 2, 3, 4, 5, 6, 7, 8, 9] | None = None
    register_model: bool = False


class RejectTrainingRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


training_opener = build_opener(ProxyHandler({}), RejectTrainingRedirects())
training_job_id = re.compile(r"[0-9]{20}_(anomaly|classifier)_[0-9a-f]{12}")


def require_training_admin(user: tuple[int, str] = Depends(get_current_user)) -> None:
    if user[1] != "admin":
        raise HTTPException(status_code=403, detail="관리자 권한이 필요합니다.")


def training_job_path(job_id: str) -> str:
    if not training_job_id.fullmatch(job_id):
        raise HTTPException(status_code=404, detail="학습 작업을 찾을 수 없습니다.")
    return f"/jobs/{job_id}"


def call_training_gpu(method: str, path: str, payload: dict | None = None):
    base_url = os.getenv("GPU_TRAINING_URL", "").strip().rstrip("/")
    token = os.getenv("GPU_TRAINING_TOKEN", "").strip()
    try:
        target = urlsplit(base_url)
    except ValueError:
        target = None
    if (
        not token
        or target is None
        or target.scheme not in {"https", "http"}
        or not target.hostname
        or target.username is not None
        or target.path
        or target.query
        or target.fragment
    ):
        raise HTTPException(status_code=503, detail="GPU 학습 서비스 설정을 확인하세요.")

    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload).encode("utf-8")
    request = TrainingRequest(base_url + path, data=body, headers=headers, method=method)

    try:
        with training_opener.open(request, timeout=5) as response:
            return json.load(response)
    except TrainingHTTPError as error:
        error.close()
        code = error.code
        messages = {
            404: "학습 작업을 찾을 수 없습니다.",
            409: "다른 학습이 실행 중이거나 작업 상태가 바뀌었습니다.",
            422: "학습 설정을 확인하세요.",
            503: "GPU 학습 서비스를 사용할 수 없습니다.",
        }
        if code in messages:
            raise HTTPException(status_code=code, detail=messages[code]) from None
        raise HTTPException(status_code=502, detail="GPU 학습 요청 처리에 실패했습니다.") from None
    except (URLError, TimeoutError, OSError, ValueError):
        raise HTTPException(status_code=502, detail="GPU 학습 서비스의 응답을 확인하세요.") from None


@app.get("/training/jobs", dependencies=[Depends(require_training_admin)])
def list_training_jobs():
    return call_training_gpu("GET", "/jobs")


@app.post("/training/jobs", status_code=202, dependencies=[Depends(require_training_admin)])
def start_training_job(payload: TrainingJobPayload):
    if payload.model == "anomaly" and payload.fold is not None:
        raise HTTPException(status_code=422, detail="Fold는 결함 분류 모델만 지정할 수 있습니다.")
    return call_training_gpu(
        "POST",
        "/jobs",
        {
            "model": payload.model,
            "fold": payload.fold,
            "register_model": payload.register_model,
        },
    )


@app.get("/training/jobs/{job_id}/log", dependencies=[Depends(require_training_admin)])
def read_training_log(job_id: str):
    return call_training_gpu("GET", training_job_path(job_id) + "/log")


@app.post("/training/jobs/{job_id}/stop", status_code=202, dependencies=[Depends(require_training_admin)])
def stop_training_job(job_id: str):
    return call_training_gpu("POST", training_job_path(job_id) + "/stop")


@app.get("/auth/grafana-proxy", include_in_schema=False)
def authorize_grafana(
    user: tuple[int, str] = Depends(get_current_user),
) -> Response:
    user_id, role = user
    if role not in {"admin", "worker"}:
        raise HTTPException(status_code=403, detail="Grafana 접근 권한이 없습니다.")
    return Response(
        status_code=204,
        headers={"X-DefectCatch-User": f"defectcatch-{user_id}"},
    )


@app.get("/auth/me")
def read_current_user(
    user: tuple[int, str] = Depends(get_current_user),
):
    user_id, role = user

    with db.connect_db() as conn:
        row = conn.execute(
            "SELECT u.email, EXISTS ("
            "SELECT 1 FROM platform_admins p "
            "WHERE p.user_id = u.id AND p.is_active"
            ") FROM users u WHERE u.id = %s",
            (user_id,),
        ).fetchone()

    if row is None:
        raise HTTPException(401, "로그인이 필요합니다.")

    return {
        "id": user_id,
        "role": role,
        "account_name": row[0].split("@", 1)[0],
        "platform_admin": bool(row[1]),
    }

@app.post("/auth/logout")
def logout(
    response: Response,
    defectcatch_session: str | None = Cookie(default=None),
):
    if defectcatch_session is not None:
        with db.connect_db() as conn:
            revoke_session(conn, defectcatch_session)

    response.delete_cookie(
        key="defectcatch_session",
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )
    return {"ok": True}

class InvitationRequest(BaseModel):
    email: str


@app.post("/auth/invitations", status_code=201)
def issue_invitation(
    payload: InvitationRequest,
    response: Response,
    user: tuple[int, str] = Depends(get_current_user),
):
    user_id, role = user
    if role != "admin":
        raise HTTPException(status_code=403, detail="관리자 권한이 필요합니다.")

    email = payload.email.strip()
    local_part, _, domain = email.partition("@")
    if (
        not local_part
        or not domain
        or "@" in domain
        or len(email) > 254
        or any(char.isspace() for char in email)
    ):
        raise HTTPException(status_code=422, detail="이메일 형식을 확인하세요.")

    with db.connect_db() as conn:
        token = create_invitation(conn, user_id, email)

    if token is None:
        raise HTTPException(status_code=403, detail="관리자 권한이 필요합니다.")

    response.headers["Cache-Control"] = "no-store"
    return {"invite_token": token}

class RegisterRequest(BaseModel):
    invite_token: str
    password: str


@app.post("/auth/register", status_code=201)
def register(payload: RegisterRequest):
    if not 15 <= len(payload.password) <= 128:
        raise HTTPException(
            status_code=422,
            detail="비밀번호는 15~128자로 입력하세요.",
        )

    password_hash = hash_password(payload.password)

    try:
        with db.connect_db() as conn:
            user_id = register_worker(conn, payload.invite_token, password_hash)
    except UniqueViolation as exc:
        raise HTTPException(
            status_code=409,
            detail="이미 등록된 계정입니다.",
        ) from exc

    if user_id is None:
        raise HTTPException(
            status_code=400,
            detail="유효하지 않거나 이미 사용된 초대입니다.",
        )

    return {"id": user_id}

@app.get("/inference/history/workers")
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

@app.get("/inference/history")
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


@app.put("/inference/{request_id}/review")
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


predict_requests = Counter(
    "defectcatch_predict_requests_total",
    "Number of HTTP responses for prediction requests",
    ["status_code"],
)

predict_duration = Histogram(
    "defectcatch_predict_request_duration_seconds",
    "Time spent handling prediction requests in seconds",
)


@app.middleware("http")
async def record_predict_metrics(
    request: Request,
    call_next
):

    if request.url.path != "/predict":
        return await call_next(request)

    start_time = time.perf_counter()
    status_code = 500

    try:
        response = await call_next(request)

        status_code = response.status_code

        return response

    finally:
        duration = time.perf_counter() - start_time

        predict_requests.labels(
            status_code=str(status_code)
        ).inc()

        predict_duration.observe(duration)


@app.get("/metrics")
def metrics():

    return Response(
        content=generate_latest(),
        headers={
            "Content-Type": CONTENT_TYPE_LATEST
        },
    )


@app.get("/health")
def health():

    champion = app.state.sets["champion"]
    loaded = champion["detector"] is not None

    return {
        "status": "ok" if loaded else "degraded",
        "model_loaded": loaded,
        "classifier_loaded": champion["classifier"] is not None
    }

@app.get("/ready")
def ready():
    if app.state.sets["champion"]["detector"] is None:
        raise HTTPException(
            status_code=503,
            detail="Model not ready"
        )

    return {"status": "ready"}

def ready_model_versions(client, model_name, *, ready_only=True):
    versions = {}
    page_token = None

    while True:
        page = client.search_model_versions(
            filter_string=f"name = '{model_name}'",
            max_results=100,
            page_token=page_token,
        )

        for model in page:
            if not ready_only or model.status == "READY":
                versions[model.version] = model

        page_token = page.token
        if not page_token:
            return versions

@app.get("/models/versions")
def list_model_versions():
    client = MlflowClient(
        tracking_uri=MLFLOW_TRACKING_URI,
        registry_uri=MLFLOW_TRACKING_URI,
    )

    def options(model_name):
        versions = ready_model_versions(client, model_name, ready_only=False)
        return [
            {"version": version, "status": versions[version].status}
            for version in sorted(versions, key=int, reverse=True)
        ]

    return {
        "detectors": options("Zero-Defects"),
        "classifiers": options("Zero-Defects-Classifier"),
    }

def registry_model_options():
    client = MlflowClient(
        tracking_uri=MLFLOW_TRACKING_URI,
        registry_uri=MLFLOW_TRACKING_URI,
    )
    detectors = ready_model_versions(client, "Zero-Defects")
    classifiers = ready_model_versions(client, "Zero-Defects-Classifier")
    configured_pairs = {
        (spec["detector_uri"], spec["classifier_uri"])
        for spec in MODEL_SETS.values()
    }

    options = []
    for detector_version in sorted(detectors, key=int, reverse=True):
        tags = detectors[detector_version].tags
        classifier_version = tags.get("classifier_version")
        if tags.get("ui_selectable") != "true" or classifier_version not in classifiers:
            continue

        detector_uri = f"models:/Zero-Defects/{detector_version}"
        classifier_uri = f"models:/Zero-Defects-Classifier/{classifier_version}"
        if (detector_uri, classifier_uri) in configured_pairs:
            continue

        options.append({
            "id": f"registry-d{detector_version}-c{classifier_version}",
            "label": f"Detector v{detector_version} + Classifier v{classifier_version}",
            "model_name": detector_uri,
            "classifier_name": classifier_uri,
            "status": "available",
        })

    return options

@app.get("/models")
def list_models():
    models = [
        {
            "id": key,
            "label": spec["label"],
            "model_name": spec["detector_uri"],
            "classifier_name": spec["classifier_uri"] or None,
            "status": set_status(app, key),
        }
        for key, spec in MODEL_SETS.items()
    ]

    try:
        models.extend(registry_model_options())
    except Exception:
        logger.exception("MLflow 모델 목록 조회 실패")

    return {"models": models}

async def load_registry_pair(selection):
    try:
        selection["detector"] = await run_in_threadpool(
            load_model, MLFLOW_TRACKING_URI, selection["model_name"]
        )
        selection["classifier"] = await run_in_threadpool(
            load_model, MLFLOW_TRACKING_URI, selection["classifier_name"]
        )
        selection["status"] = "ready"
    except Exception:
        selection["status"] = "failed"
        selection["retry_at"] = time.monotonic() + 30
        logger.exception("선택 모델 로드 실패: %s", selection["id"])


@app.post("/models/{model_choice}/prepare")
async def prepare_model(
    model_choice: str,
    user: tuple[int, str] = Depends(get_current_user),
):
    async with app.state.registry_prepare_lock:
        prepared = app.state.registry_models
        current = prepared.get(model_choice)
        if current is not None and (
            current["status"] != "failed" or time.monotonic() < current["retry_at"]
        ):
            return {"status": current["status"]}

        task = app.state.registry_load_task
        if task is not None and not task.done():
            return {"status": "busy"}

        match = re.fullmatch(r"registry-d([1-9][0-9]*)-c([1-9][0-9]*)", model_choice)
        if match is None:
            raise HTTPException(422, "모델 선택값 형식이 올바르지 않습니다.")

        detector_version, classifier_version = match.groups()
        client = MlflowClient(
            tracking_uri=MLFLOW_TRACKING_URI,
            registry_uri=MLFLOW_TRACKING_URI,
        )

        try:
            detectors = await run_in_threadpool(
                ready_model_versions, client, "Zero-Defects"
            )
            classifiers = await run_in_threadpool(
                ready_model_versions, client, "Zero-Defects-Classifier"
            )
        except Exception as exc:
            logger.exception("MLflow 모델 버전 조회 실패")
            raise HTTPException(503, "모델 버전을 확인하지 못했습니다.") from exc

        if detector_version not in detectors or classifier_version not in classifiers:
            raise HTTPException(409, "선택한 모델 버전이 없거나 아직 준비되지 않았습니다.")

        option = {
            "id": model_choice,
            "model_name": f"models:/Zero-Defects/{detector_version}",
            "classifier_name": f"models:/Zero-Defects-Classifier/{classifier_version}",
        }

        prepared.pop(model_choice, None)
        if len(prepared) >= 2:
            del prepared[next(iter(prepared))]

        selection = {**option, "status": "loading"}
        prepared[model_choice] = selection
        app.state.registry_load_task = asyncio.create_task(load_registry_pair(selection))
        return {"status": "loading"}

async def perform_prediction(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    model_choice: str = Form("champion"),
    user: tuple[int, str] = Depends(get_current_user),
    *,
    automation_conn=None,
    automation_job_id=None,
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
            automation_job_id=automation_job_id,
        )
    except PredictionError as exc:
        raise HTTPException(500, str(exc)) from exc

    review_required = response["review_required"]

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
    elif automation_conn is not None:
        await run_in_threadpool(db.persist_automatic_inference, automation_conn, record, review_required)
    elif review_required:
        # The browser can finalize or cancel as soon as it receives the request ID.
        if not db.ENABLED or not await run_in_threadpool(db.stage_inference_review, record):
            raise HTTPException(503, "재검토 대기 기록을 저장할 수 없습니다.")
    elif db.ENABLED:
        background_tasks.add_task(db.save_inference, record)

    return response







@app.post("/predict")
async def predict(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    model_choice: str = Form("champion"),
    user: tuple[int, str] = Depends(get_current_user),
    lot_id: UUID | None = Form(default=None),
):
    return await perform_prediction(background_tasks, file, model_choice, user, lot_id=lot_id)


from automation import install_automation_routes
install_automation_routes(app, db, perform_prediction, MAX_FILE_SIZE)

from folder_ingestion import install_folder_routes
install_folder_routes(app, db, get_current_user)
