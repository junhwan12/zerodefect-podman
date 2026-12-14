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

    def test_timeout(self):
        import subprocess
        with patch.object(mod.shutil, 'which', return_value='/bin/kubectl'), patch.object(mod.Path, 'is_file', return_value=True), patch.dict(os.environ, {'ZD_CONSOLE_KUBECONFIG': '/test', 'ZD_CONSOLE_CONTEXT':'test'}), patch.object(mod.subprocess, 'run', side_effect=subprocess.TimeoutExpired('kubectl', 8)):
            self.assertEqual(self.client.get('/admin/workspaces/lab/status').status_code, 504)

if __name__ == '__main__':
    unittest.main()
