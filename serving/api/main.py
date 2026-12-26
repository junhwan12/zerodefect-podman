"""Application composition and process lifecycle for the DefectCatch API."""

import asyncio
import logging
import os
import platform
from pathlib import Path
from contextlib import asynccontextmanager
from functools import partial

from fastapi import FastAPI

import db
from admin_management import install_admin_routes, require_platform
from ai_assistant import install_ai_routes
from api_config import MODEL_SETS
from deps import get_current_user
from folder_ingestion import install_folder_routes
from lot_management import install_lot_routes
from metrics import record_predict_metrics, router as metrics_router
from model_state import load_in_background
from prediction_service import perform_prediction as _perform_prediction
from production_line_console import install_line_routes
from routes import auth, history, inspection, invite, models, system, training
from workspace_console import install_workspace_routes

logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def configure_cpu():
    # Torch 2.11 CPU may dispatch MKL sqrt to AVX-512 on AVX-only DEV VMs.
    if platform.machine() != "x86_64":
        return
    try:
        lines = Path("/proc/cpuinfo").read_text().splitlines()
    except OSError:
        return
    flags = next((line.split() for line in lines if line.startswith("flags")), [])
    if "avx" not in flags or "avx2" in flags:
        return

    os.environ.update(
        ATEN_CPU_CAPABILITY="default", ONEDNN_MAX_CPU_ISA="SSE41",
        MKL_NUM_THREADS="1", OMP_NUM_THREADS="1",
    )
    import torch
    torch.set_num_threads(1)
    torch.backends.mkldnn.enabled = False
    logging.getLogger(__name__).warning("AVX-only CPU: using single-threaded Torch compatibility mode")


@asynccontextmanager
async def lifespan(app: FastAPI):

    configure_cpu()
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


app = FastAPI(title="DefectCatch API", lifespan=lifespan)
perform_prediction = partial(_perform_prediction, app)

app.include_router(auth.router)
install_admin_routes(app, db, get_current_user)
install_workspace_routes(app, db, get_current_user, require_platform)
install_lot_routes(app, db, get_current_user)
install_line_routes(app, db, get_current_user)
install_ai_routes(app, db, get_current_user, require_platform)
app.include_router(training.router)
app.include_router(invite.router)
app.include_router(history.router)
app.middleware("http")(record_predict_metrics)
app.include_router(metrics_router)
app.include_router(system.router)
app.include_router(models.router)
app.include_router(inspection.router)
install_folder_routes(app, db, get_current_user)
