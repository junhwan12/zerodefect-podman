import os
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import patch
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import workspace_console as mod

class ConsoleTests(unittest.TestCase):
    def setUp(self):
        self.uid = 1
        app = FastAPI()
        conn = SimpleNamespace(transaction=lambda: nullcontext())
        db = SimpleNamespace(connect_db=lambda: nullcontext(conn))
        def current_user():
            return self.uid, 'admin'
        def require(conn, uid):
            if uid != 1:
                raise HTTPException(403, 'denied')
        mod.install_workspace_routes(app, db, current_user, require)
        self.client = TestClient(app)
        self.env = patch.dict(os.environ, {'ZD_CONSOLE_WORKSPACES': '{"lab":"zerodefect"}'})
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_storage_independent_of_kubernetes(self):
        with patch.dict(os.environ, FOLDER_INPUT_ROOT="/tmp", INSPECTION_IMAGE_ROOT=""):
            result = self.client.get("/admin/storage")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.headers["cache-control"], "no-store")
        self.assertGreater(result.json()["input"]["total"], 0)
        self.assertIn("error", result.json()["copies"])
        self.uid = 2
        self.assertEqual(self.client.get("/admin/storage").status_code, 403)

    def test_registered_list(self):
        r = self.client.get('/admin/workspaces')
        self.assertEqual(r.json()['items'], [{'id': 'lab', 'namespace': 'zerodefect'}])
        self.assertEqual(r.headers['cache-control'], 'no-store')

    def test_legacy_admin_denied(self):
        self.uid = 2
        with patch.object(mod, 'collect_status') as collect:
            self.assertEqual(self.client.get('/admin/workspaces/lab/status').status_code, 403)
            collect.assert_not_called()

    def test_unregistered_denied(self):
        with patch.object(mod, 'collect_status') as collect:
            self.assertEqual(self.client.get('/admin/workspaces/other/status').status_code, 404)
            collect.assert_not_called()

    def test_namespace_from_server(self):
        with patch.object(mod, 'collect_status', return_value={}) as collect:
            self.assertEqual(self.client.get('/admin/workspaces/lab/status?namespace=kube-system').status_code, 200)
            collect.assert_called_once_with('zerodefect')

    def test_connection_unconfigured(self):
        with patch.dict(os.environ, {'ZD_CONSOLE_KUBECONFIG': '', 'ZD_CONSOLE_CONTEXT': ''}):
            self.assertEqual(self.client.get('/admin/workspaces/lab/status').status_code, 503)

    def test_invalid_catalog(self):
        with patch.dict(os.environ, {'ZD_CONSOLE_WORKSPACES': '{"lab":"--all-namespaces"}'}):
            self.assertEqual(self.client.get('/admin/workspaces').status_code, 503)

    def test_kubernetes_errors(self):
        with patch.object(mod.shutil, "which", return_value="kubectl"), \
             patch.object(mod.Path, "is_file", return_value=True), \
             patch.dict(os.environ, ZD_CONSOLE_CONTEXT="console", ZD_CONSOLE_KUBECONFIG="/test"), \
             patch.object(mod.subprocess, "run") as run:
            for error, code in [("Unauthorized", 502), ("Forbidden", 403)]:
                run.return_value = SimpleNamespace(returncode=1, stderr=error + " private")
                response = self.client.get("/admin/workspaces/lab/status")
                self.assertEqual(response.status_code, code)
                self.assertNotIn("private", response.text)
            empty = SimpleNamespace(returncode=0, stdout='{"items":[]}')
            forbidden = SimpleNamespace(returncode=1, stderr="Forbidden")
            run.side_effect = [empty] * 4 + [forbidden, forbidden]
            result = mod.collect_status("zerodefect")
            self.assertIsNone(result["nodes"])
            self.assertEqual(result["pods"], [])

    def test_details(self):
        def response(*items):
            return SimpleNamespace(returncode=0, stdout=mod.json.dumps({"items": items}))

        pod = {"metadata": {"name": "api", "uid": "a"},
               "spec": {"nodeName": "n1", "containers": [{"image": "app:v1"}]},
               "status": {"containerStatuses": [{"ready": True, "restartCount": 2}]}}
        event = {"metadata": {"name": "event"}, "reason": "Started",
                 "involvedObject": {"uid": "a"}}
        node = {"metadata": {"name": "n1"},
                "status": {"conditions": [{"type": "Ready", "status": "True"}]}}
        with patch.object(mod.shutil, "which", return_value="kubectl"), \
             patch.object(mod.Path, "is_file", return_value=True), \
             patch.dict(os.environ, ZD_CONSOLE_CONTEXT="console", ZD_CONSOLE_KUBECONFIG="/test"), \
             patch.object(mod.subprocess, "run", side_effect=[
                 response(), response(pod), response(), response(), response(node), response(event)]):
            data = mod.collect_status("zerodefect")
        self.assertEqual(data["nodes"][0]["phase"], "Ready")
        row = data["pods"][0]
        self.assertEqual((row["node"], row["images"], row["restarts"]), ("n1", ["app:v1"], 2))
        self.assertEqual(row["events"][0]["reason"], "Started")

    def test_timeout(self):
        import subprocess
        with patch.object(mod.shutil, 'which', return_value='/bin/kubectl'), patch.object(mod.Path, 'is_file', return_value=True), patch.dict(os.environ, {'ZD_CONSOLE_KUBECONFIG': '/test', 'ZD_CONSOLE_CONTEXT':'test'}), patch.object(mod.subprocess, 'run', side_effect=subprocess.TimeoutExpired('kubectl', 8)):
            self.assertEqual(self.client.get('/admin/workspaces/lab/status').status_code, 504)

if __name__ == '__main__':
    unittest.main()
