"""Model loading, registry discovery and per-application model state."""

import asyncio
import logging
import re
import time

from fastapi import FastAPI, HTTPException
from mlflow import MlflowClient
from starlette.concurrency import run_in_threadpool

from api_config import MLFLOW_TRACKING_URI, MODEL_SETS
from model_service import load_model

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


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


async def prepare_model(app: FastAPI, model_choice: str):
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
