"""Health and readiness endpoints."""

from fastapi import APIRouter, HTTPException, Request

router = APIRouter()


@router.get("/health")
def health(request: Request):

    champion = request.app.state.sets["champion"]
    loaded = champion["detector"] is not None

    return {
        "status": "ok" if loaded else "degraded",
        "model_loaded": loaded,
        "classifier_loaded": champion["classifier"] is not None
    }

@router.get("/ready")
def ready(request: Request):
    if request.app.state.sets["champion"]["detector"] is None:
        raise HTTPException(
            status_code=503,
            detail="Model not ready"
        )

    return {"status": "ready"}
