"""Local contract tests. PostgreSQL locking/rollback requires integration tests."""
import copy
import hashlib
import importlib.util
import os
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

spec = importlib.util.spec_from_file_location(
    "automation", Path(__file__).parents[1] / "serving/api/automation.py",
)
automation = importlib.util.module_from_spec(spec)
spec.loader.exec_module(automation)


class Cursor:
    def __init__(self, row): self.row = row
    def fetchone(self): return self.row


class Connection:
    def __init__(self, db):
        self.db = db
        self.rows = copy.deepcopy(db.rows)
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def execute(self, sql, args=()):
        if sql.startswith("SELECT id, role"):
            return Cursor((7, self.db.role))
        if "pg_try_advisory_xact_lock" in sql:
            return Cursor((self.db.lock_available,))
        if sql.startswith("SELECT user_id"):
            return Cursor(self.rows.get(str(args[0])))
        if sql.startswith("INSERT INTO inspection_jobs"):
            job, user, filename, digest, model = args
            self.rows[str(job)] = (user, filename, digest, model, None, "sync")
        elif sql.startswith("UPDATE inspection_jobs"):
            response, job = args
            self.rows[str(job)] = (*self.rows[str(job)][:4], response, self.rows[str(job)][5])
        return Cursor(None)
    def commit(self): self.db.rows = self.rows
    def rollback(self): self.db.rollbacks += 1
    def close(self): pass


class Database:
    def __init__(self):
        self.rows = {}
        self.role = "worker"
        self.lock_available = True
        self.rollbacks = 0
    def connect_db(self): return Connection(self)


class AutomationTests(unittest.TestCase):
    def setUp(self):
        self.db = Database()
        self.calls = 0
        self.fail = False
        async def predictor(*args, **kwargs):
            self.calls += 1
            if self.fail:
                raise RuntimeError("simulated inference/storage failure")
            return {"id": str(kwargs["automation_job_id"]), "review_required": False}
        app = FastAPI()
        automation.install_automation_routes(app, self.db, predictor, 10)
        self.client = TestClient(app, raise_server_exceptions=False)
        self.env = patch.dict(os.environ, {
            "AUTOMATION_USER_ID": "7",
            "AUTOMATION_TOKEN_SHA256": hashlib.sha256(b"test-token").hexdigest(),
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        # Stub JSON adapter only; no claim of actual PostgreSQL testing.
        self.modules = patch.dict(sys.modules, {
            "psycopg.types.json": types.SimpleNamespace(Jsonb=lambda x: x),
        })
        self.modules.start()
        self.addCleanup(self.modules.stop)
        self.job = uuid4()
    def post(self, data=b"png", token="test-token", model="champion"):
        return self.client.post(
            f"/automation/jobs/{self.job}/predict",
            headers={"Authorization": "Bearer " + token},
            files={"file": ("image.png", data, "image/png")},
            data={"model_choice": model},
        )
    def test_repeat_returns_original_without_inference(self):
        first = self.post()
        self.assertEqual(first.status_code, 200)
        self.assertEqual(self.post().json(), first.json())
        self.assertEqual(self.calls, 1)
    def test_same_job_different_input_is_rejected(self):
        self.post()
        self.assertEqual(self.post(b"other").status_code, 409)
        self.assertEqual(self.calls, 1)
    def test_busy_job_retries_later(self):
        self.db.lock_available = False
        response = self.post()
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.headers["retry-after"], "2")
        self.assertEqual(self.calls, 0)
    def test_failure_rolls_back_and_allows_retry(self):
        self.fail = True
        self.assertEqual(self.post().status_code, 500)
        self.assertEqual(self.db.rows, {})
        self.assertEqual(self.db.rollbacks, 1)
        self.fail = False
        self.assertEqual(self.post().status_code, 200)
    def test_bad_token_does_not_predict(self):
        self.assertEqual(self.post(token="wrong").status_code, 401)
        self.assertEqual(self.calls, 0)
    def test_admin_cannot_be_machine_account(self):
        self.db.role = "admin"
        self.assertEqual(self.post().status_code, 503)
        self.assertEqual(self.calls, 0)
    def test_empty_oversized_and_nonchampion_rejected(self):
        self.assertEqual(self.post(b"").status_code, 400)
        self.assertEqual(self.post(b"x" * 11).status_code, 413)
        self.assertEqual(self.post(model="challenger").status_code, 422)
        self.assertEqual(self.calls, 0)
    def test_disabled_without_token_configuration(self):
        os.environ.pop("AUTOMATION_TOKEN_SHA256")
        self.assertEqual(self.post().status_code, 503)


    def test_async_job_rejected(self):
        for cached in (None, {"id": str(self.job)}):
            with self.subTest(cached=cached):
                self.db.rows[str(self.job)] = (
                    7, "image.png",
                    hashlib.sha256(b"png").hexdigest(),
                    "champion", cached, "async",
                )
                response = self.post()
                self.assertEqual(response.status_code, 409)
                self.assertEqual(self.calls, 0)



if __name__ == "__main__":
    unittest.main()
