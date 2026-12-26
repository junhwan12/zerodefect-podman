from pathlib import Path
from functools import partial
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from threading import Thread
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright, expect

web = Path("serving/web").resolve()

server = ThreadingHTTPServer(
    ("127.0.0.1", 0),
    partial(SimpleHTTPRequestHandler, directory=str(web))
)

Thread(target=server.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{server.server_port}"

errors = []
state = {"unauthorized": None}

def route_request(route):
    req = route.request
    path = urlsplit(req.url).path

    if not req.url.startswith(base + "/"):
        return route.abort()

    if path == "/api/auth/me":
        return route.fulfill(json={
            "id": 1,
            "account_name": "test-admin",
            "role": "admin",
            "platform_admin": True
        })

    if path == "/api/admin/user-overview":
        return route.fulfill(json={"active_sessions": 3, "items": [
            {"email": role+"@example.invalid", "role": role, "organizations": ["QA"], "lines": []}
            for role in ("admin", "worker")
        ]})

    if path == "/api/admin/storage":
        return route.fulfill(json={"input": {"total": 2147483648, "available": 1073741824},
                                   "copies": {"error": "마운트 확인 필요"}})

    if path == "/api/admin/workspaces":
        if state["unauthorized"] == "list":
            return route.fulfill(status=401, json={})

        return route.fulfill(json={
            "items": [
                {"id": "test-a", "namespace": "test-a"},
                {"id": "test-b", "namespace": "test-b"}
            ]
        })

    if path == "/api/admin/workspaces/test-a/status":
        if state["unauthorized"] == "status":
            return route.fulfill(status=401, json={})

        return route.fulfill(json={
            "resources": {
                "deployments": [
                    {"name": "test-api", "ready": 1, "desired": 1}
                ],
                "pods": [],
                "services": [],
                "persistentvolumeclaims": []
            }
        })

    if path == "/api/admin/workspaces/test-b/status":
        return route.fulfill(status=504, json={})

    if path.startswith("/api/"):
        return route.abort()

    if req.resource_type == "script":
        if Path(path).name not in (
            "api-client.js", "session.js"
        ):
            return route.abort()

    route.continue_()


try:
    with sync_playwright() as p:
        browser = p.chromium.launch()

        page = browser.new_page(
            viewport={"width": 1920, "height": 1080}
        )

        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/*", route_request)
        page.route(
            "**/assets/zerodefect-ui/training.js",
            lambda route: route.continue_()
        )

        page.route(
            "**/assets/zerodefect-ui/workspaces.js",
            lambda route: route.continue_()
        )

        page.route(
            "**/assets/zerodefect-ui/history.js",
            lambda route: route.continue_()
        )

        page.goto(base + "/zerodefect-ui.html")

        expect(page.locator("#account-name")).to_have_text(
            "test-admin"
        )

        page.locator('[data-tab="invite"]').click()
        expect(page.locator("#user-rows tr")).to_have_count(2)
        page.select_option("#user-role", label="작업자")
        expect(page.locator("#user-rows tr")).to_have_count(1)
        page.fill("#user-search", "admin")
        expect(page.locator("#user-rows tr")).to_have_count(0)
        page.locator('[data-tab="workspaces"]').click()

        resources = page.locator("#workspace-resources")

        expect(resources).to_contain_text("test-api")
        expect(page.locator("#storage-metrics")).to_contain_text("1.00 GiB / 2.00 GiB")
        expect(page.locator("#storage-metrics")).to_contain_text("마운트 확인 필요")
        expect(resources).to_contain_text(
            "연결 시간 초과 (HTTP 504)"
        )

        expect(page.locator("#workspace-status")).to_have_text(
            "전체 2개 · 성공 1 · 실패 1"
        )

        print("PASS: Workspace resource lookup")
        print("PASS: Partial failure and HTTP 504 feedback")

        page.locator(
            ".workspace-resource-select"
        ).first.click()

        expect(
            page.locator("#workspace-detail-fields")
        ).to_contain_text("test-api")

        page.select_option("#resource-filter", label="Ready")
        page.fill("#resource-search", "missing")
        expect(resources).to_contain_text("조건에 맞는 리소스가 없습니다.")
        page.fill("#resource-search", "test-api")
        expect(resources.locator(".workspace-resource-select")).to_have_count(1)
        print("PASS: Workspace resource detail")

        page.locator('[data-tab="inspect"]').click()

        page.evaluate("""
            window.__workspaceExpired = 0;
            window.__workspaceReady = 0;

            window.addEventListener(
                'inspection-session-expired',
                () => window.__workspaceExpired++
            );

            window.addEventListener(
                'session-ready',
                () => window.__workspaceReady++
            );
        """)

        for index, mode in enumerate(("list", "status"), 1):
            state["unauthorized"] = mode

            page.locator('[data-tab="workspaces"]').click()

            page.wait_for_function(
                "(n) => window.__workspaceReady >= n",
                arg=index
            )

            assert page.evaluate(
                "window.__workspaceExpired"
            ) == index

            expect(
                page.locator("#panel-inspect")
            ).to_be_visible()

            print(f"PASS: Workspace {mode} HTTP 401 handling")

        state["unauthorized"] = None

        page.locator('[data-tab="inspect"]').click()

        page.evaluate("""
            () => {
                const original = window.fetch;

                window.fetch = function(url, options) {
                    if (url === '/api/admin/workspaces') {
                        window.__workspaceSignal = options.signal;

                        return new Promise((resolve, reject) => {
                            options.signal.addEventListener(
                                'abort',
                                () => reject(options.signal.reason),
                                {once: true}
                            );
                        });
                    }

                    return original.call(this, url, options);
                };
            }
        """)

        page.locator('[data-tab="workspaces"]').click()

        page.wait_for_function(
            "() => Boolean(window.__workspaceSignal)"
        )

        page.locator('[data-tab="inspect"]').click()

        assert page.evaluate(
            "window.__workspaceSignal.aborted"
        )

        expect(resources.locator(".infrastructure-card")).to_have_count(0)

        print("PASS: Workspace request cancelled on tab change")
        print("PASS: Workspace UI reset")

        assert not errors, errors

        page.unroute_all(behavior="wait")
        browser.close()

finally:
    server.shutdown()
    server.server_close()

print("WORKSPACE TEST PASSED")
