"""HTTP/transaction contract tests; no real PostgreSQL or NFS."""
import copy
import hashlib
import os
import unittest
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from automation import install_automation_routes


class Cursor:
    def __init__(self, row=None):
        self.row = row

    def fetchone(self):
        return self.row


class DB:
    def __init__(self):
        self.rows = {}
        self.outbox = set()
        self.locked = True
        self.role = "worker"
        self.fail_outbox = False
        self.fail_commit = False
        self.lose_commit_reply = False
        self.rollbacks = 0

    def connect_db(self):
        return Connection(self)


class Connection:
    def __init__(self, db):
        self.db = db
        self.rows = copy.deepcopy(db.rows)
        self.outbox = set(db.outbox)
        self.dirty = False

    def __enter__(self):
        return self

    def __exit__(self, typ, exc, tb):
        if typ is not None:
            self.db.rollbacks += 1
        elif self.dirty:
            if self.db.fail_commit:
                self.db.rollbacks += 1
                raise RuntimeError("commit failed")
            self.db.rows = self.rows
            self.db.outbox = self.outbox
            if self.db.lose_commit_reply:
                raise RuntimeError("commit outcome unknown to client")

    def execute(self, sql, args=()):
        if sql.startswith("SELECT id, role"):
            return Cursor((args[0], self.db.role))
        if "pg_try_advisory_xact_lock" in sql:
            assert args[0].startswith("zerodefect-automation:")
            return Cursor((self.db.locked,))
        if sql.startswith("SELECT user_id"):
            row = self.rows.get(args[0])
            if len(args) == 2 and row and (row[0] != args[1] or row[4] != "async"):
                row = None
            return Cursor(row)
        if sql.startswith("INSERT INTO inspection_jobs"):
            job, user, filename, digest, model, image_path = args
            assert job not in self.rows
            assert image_path == f"images/{job}-{digest}.img"
            now = datetime.now(timezone.utc)
            row = (user, filename, digest, model, "async", "PENDING", 0, 3,
                   now, now, None, None, None)
            self.rows[job] = row
            self.dirty = True
            return Cursor(row)
        if sql.startswith("INSERT INTO inspection_outbox"):
            if self.db.fail_outbox:
                raise RuntimeError("outbox failed")
            assert args[0] in self.rows
            assert (args[0], 1) not in self.outbox
            self.outbox.add((args[0], 1))
            self.dirty = True
            return Cursor()
        raise AssertionError(sql)


def png(color="white", size=(184, 597)):
    buffer = BytesIO()
    Image.new("RGB", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


class AsyncJobTests(unittest.TestCase):
    def setUp(self):
        self.root = TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.db = DB()
        self.job = uuid4()
        self.data = png()
        self.env = patch.dict(os.environ, {
            "AUTOMATION_USER_ID": "7",
            "AUTOMATION_TOKEN_SHA256": hashlib.sha256(b"test-token").hexdigest(),
            "INSPECTION_STORAGE_DIR": self.root.name,
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        app = FastAPI()

        async def predictor(*args, **kwargs):
            raise AssertionError("Producer must not perform inference")

        install_automation_routes(app, self.db, predictor, 4096)
        self.client = TestClient(app, raise_server_exceptions=False)
        self.addCleanup(self.client.close)

    def submit(self, data=None, filename="image.png", mime="image/png",
               model="champion", token="test-token"):
        return self.client.post(
            f"/automation/jobs/{self.job}/submit",
            headers={"Authorization": "Bearer " + token},
            files={"file": (filename, self.data if data is None else data, mime)},
            data={"model_choice": model},
        )

    def get(self, token="test-token"):
        return self.client.get(
            f"/automation/jobs/{self.job}",
            headers={"Authorization": "Bearer " + token},
        )

    def files(self):
        return list(Path(self.root.name).glob("images/*"))

    def test_submit_and_get(self):
        response = self.submit()
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(response.json()["status"], "PENDING")
        self.assertEqual(response.json()["attempt_count"], 0)
        self.assertEqual(self.db.outbox, {(self.job, 1)})
        self.assertEqual(self.files()[0].read_bytes(), self.data)
        self.assertEqual(self.get().json(), response.json())
        self.assertNotIn("image_path", response.json())

    def test_duplicate(self):
        first = self.submit()
        with patch("async_jobs.save_image", side_effect=AssertionError("duplicate write")):
            second = self.submit()
        self.assertEqual(second.status_code, 202)
        self.assertEqual(first.json(), second.json())
        self.assertEqual(len(self.db.rows), 1)
        self.assertEqual(len(self.db.outbox), 1)
        self.assertEqual(len(self.files()), 1)

    def test_completed_duplicate(self):
        self.submit()
        row = list(self.db.rows[self.job])
        row[5] = "COMPLETED"
        row[6] = 1
        row[10] = datetime.now(timezone.utc)
        row[12] = {"prediction": "normal"}
        self.db.rows[self.job] = tuple(row)
        response = self.submit()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["result"], {"prediction": "normal"})

    def test_failed_duplicate(self):
        self.submit()
        row = list(self.db.rows[self.job])
        row[5] = "FAILED"
        self.db.rows[self.job] = tuple(row)
        self.assertEqual(self.submit().status_code, 200)
        self.assertEqual(len(self.db.outbox), 1)

    def test_input_conflict(self):
        self.submit()
        self.assertEqual(self.submit(data=png("black")).status_code, 409)
        self.assertEqual(self.submit(filename="other.png").status_code, 409)
        self.assertEqual(len(self.files()), 1)

    def test_sync_conflict(self):
        self.submit()
        row = list(self.db.rows[self.job])
        row[4] = "sync"
        self.db.rows[self.job] = tuple(row)
        self.assertEqual(self.submit().status_code, 409)
        self.assertEqual(self.get().status_code, 404)

    def test_owner_and_auth(self):
        self.assertEqual(self.submit(token="wrong").status_code, 401)
        self.assertEqual(self.get(token="wrong").status_code, 401)
        self.assertEqual(self.get().status_code, 404)
        self.db.role = "admin"
        self.assertEqual(self.submit().status_code, 503)
        self.db.role = "worker"
        self.assertEqual(self.submit().status_code, 202)
        os.environ["AUTOMATION_USER_ID"] = "8"
        self.assertEqual(self.get().status_code, 404)
        self.assertEqual(self.submit().status_code, 409)

    def test_invalid_input(self):
        for kwargs, code in [({"mime": "text/plain"}, 415),
                             ({"data": b""}, 400),
                             ({"data": b"bad"}, 400),
                             ({"data": b"x" * 4097}, 413),
                             ({"data": png(size=(10, 10))}, 422),
                             ({"model": "challenger"}, 422)]:
            with self.subTest(kwargs=kwargs.keys(), code=code):
                self.assertEqual(self.submit(**kwargs).status_code, code)
        self.assertFalse(self.files())
        self.assertFalse(self.db.rows)
        self.assertFalse(self.db.outbox)

    def test_busy(self):
        self.db.locked = False
        response = self.submit()
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.headers["retry-after"], "2")
        self.assertFalse(self.files())

    def test_storage_failure(self):
        os.environ.pop("INSPECTION_STORAGE_DIR")
        self.assertEqual(self.submit().status_code, 503)
        os.environ["INSPECTION_STORAGE_DIR"] = self.root.name
        with patch("async_jobs.save_image", side_effect=OSError("failed")):
            self.assertEqual(self.submit().status_code, 503)
        self.assertFalse(self.db.rows)
        self.assertFalse(self.db.outbox)

    def test_outbox_rollback(self):
        self.db.fail_outbox = True
        self.assertEqual(self.submit().status_code, 500)
        self.assertFalse(self.db.rows)
        self.assertFalse(self.db.outbox)
        self.assertEqual(len(self.files()), 1)
        self.db.fail_outbox = False
        self.assertEqual(self.submit().status_code, 202)
        self.assertEqual(len(self.files()), 1)

    def test_commit_failure(self):
        self.db.fail_commit = True
        self.assertEqual(self.submit().status_code, 500)
        self.assertFalse(self.db.rows)
        self.assertFalse(self.db.outbox)
        self.assertEqual(len(self.files()), 1)
        self.db.fail_commit = False
        self.assertEqual(self.submit().status_code, 202)

    def test_commit_reply_lost(self):
        self.db.lose_commit_reply = True
        self.assertEqual(self.submit().status_code, 500)
        self.assertEqual(len(self.db.rows), 1)
        self.assertEqual(len(self.db.outbox), 1)
        self.assertEqual(len(self.files()), 1)
        self.db.lose_commit_reply = False
        self.assertEqual(self.submit().status_code, 202)
        self.assertEqual(len(self.db.outbox), 1)
        self.assertEqual(len(self.files()), 1)


if __name__ == "__main__":
    unittest.main()
