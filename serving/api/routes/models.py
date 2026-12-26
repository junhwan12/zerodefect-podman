"""Model registry and model preparation endpoints."""

import logging

from fastapi import APIRouter, Depends, Request
from mlflow import MlflowClient

from api_config import MLFLOW_TRACKING_URI, MODEL_SETS
from deps import get_current_user
from model_state import prepare_model as prepare_registry_model
from model_state import ready_model_versions, registry_model_options, set_status

router = APIRouter()
logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


@router.get("/models/versions")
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


@router.get("/models")
def list_models(request: Request):
    models = [
        {
            "id": key,
            "label": spec["label"],
            "model_name": spec["detector_uri"],
            "classifier_name": spec["classifier_uri"] or None,
            "status": set_status(request.app, key),
        }
        for key, spec in MODEL_SETS.items()
    ]

    try:
        models.extend(registry_model_options())
    except Exception:
        logger.exception("MLflow 모델 목록 조회 실패")

    return {"models": models}


@router.post("/models/{model_choice}/prepare")
async def prepare_model(
    model_choice: str,
    request: Request,
    user: tuple[int, str] = Depends(get_current_user),
):
    return await prepare_registry_model(request.app, model_choice)
