"""Startup configuration for model selection and upload limits."""

import os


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
